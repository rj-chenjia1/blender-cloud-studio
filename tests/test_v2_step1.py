"""blender-cloud-studio V2 步骤 1/3 本地单元测试套件（零外网、临时目录隔离）。"""

from __future__ import annotations

import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import yaml
from PIL import Image, ImageDraw

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab import init_project as init_mod
from colab import preprocess_capture as pre_mod
from colab import setup_v2 as setup_mod
from colab import validators as val_mod
from colab import workspace_utils as wu


def _make_synthetic_multiview_image(path: Path, size: tuple[int, int] = (400, 500), bg=(65, 72, 80)) -> None:
    """生成深灰底 + 居中粉色“兔耳主体”测试图，并附带一处角落噪点。"""
    img = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(img)
    w, h = size
    # 主体轮廓（偏粉白）
    draw.ellipse([w * 0.30, h * 0.16, w * 0.70, h * 0.44], fill=(245, 195, 210))
    draw.rectangle([w * 0.34, h * 0.40, w * 0.66, h * 0.76], fill=(238, 232, 236))
    # 细发丝条与琥珀发环
    draw.line([(w * 0.30, h * 0.25), (w * 0.20, h * 0.56)], fill=(242, 180, 200), width=4)
    draw.line([(w * 0.70, h * 0.25), (w * 0.80, h * 0.56)], fill=(242, 180, 200), width=4)
    draw.ellipse([w * 0.72, h * 0.28, w * 0.78, h * 0.34], fill=(220, 165, 70))
    # 底座
    draw.ellipse([w * 0.28, h * 0.78, w * 0.72, h * 0.90], fill=(240, 240, 240))
    # 左上角孤立噪点
    draw.rectangle([0, 0, 10, 10], fill=(250, 250, 250))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="JPEG", quality=92)


def _mock_rembg_remove(rgb_img: Image.Image, session: object = None) -> Image.Image:
    """模拟 rembg 抠图：基于与深灰背景色差生成含半透明边缘带的 RGBA。"""
    arr = np.array(rgb_img.convert("RGB"), dtype=np.float32)
    bg = np.array([65.0, 72.0, 80.0], dtype=np.float32)
    dist = np.linalg.norm(arr - bg[None, None, :], axis=2)
    alpha = np.clip((dist - 12.0) * 6.0, 0.0, 255.0).astype(np.uint8)
    rgba = np.dstack([arr.astype(np.uint8), alpha])
    return Image.fromarray(rgba, mode="RGBA")


class TestWorkspaceUtils(unittest.TestCase):
    def test_validate_identifier_and_filename(self) -> None:
        self.assertEqual(wu.validate_identifier("prop_bunny_v2"), "prop_bunny_v2")
        self.assertEqual(wu.validate_filename("mv_front_left45.jpg"), "mv_front_left45.jpg")
        for bad in ("Prop_Bunny", "兔子手办", "prop bunny", "prop(1)", "prop-bunny", ""):
            with self.assertRaises(wu.NamingViolationError):
                wu.validate_identifier(bad)
        for bad_file in ("MV_front.jpg", "手办.jpg", "mv front.jpg", "mv_front(1).jpg", "mv_front.JPG", "a/b.jpg"):
            with self.assertRaises(wu.NamingViolationError):
                wu.validate_filename(bad_file)

    def test_scratchpad_stage_sync_and_raw_guardrail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            work_root = Path(tmp) / "work"
            wu.ensure_project_dirs(drive_root, "prop_test")
            paths = wu.get_v2_paths(drive_root, "prop_test")
            src_raw = paths["photos_multiview"] / "mv_front.jpg"
            src_raw.write_bytes(b"RAW_DATA")

            pad = wu.LocalScratchpad("prop_test", drive_root=drive_root, work_root=work_root)
            staged = pad.stage_in(["01_raw/photos_multiview"])
            self.assertTrue((staged["01_raw/photos_multiview"] / "mv_front.jpg").is_file())

            with self.assertRaises(ValueError):
                pad.sync_out(["01_raw"])
            with self.assertRaises(ValueError):
                pad.sync_out(["01_raw/photos_multiview/mv_front.jpg"])

            out_file = pad.local_path("02_preprocessed/sample.txt")
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text("hello", encoding="utf-8")
            synced = pad.sync_out(["02_preprocessed"])
            self.assertEqual(len(synced), 1)
            self.assertEqual((paths["preprocessed"] / "sample.txt").read_text(encoding="utf-8"), "hello")
            self.assertEqual(src_raw.read_bytes(), b"RAW_DATA")

    def test_stage_state_circuit_breaker_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp) / "prop_test"
            project_root.mkdir(parents=True)
            state_path = project_root / "stage_state.json"

            _, halted1 = wu.record_stage_failure(state_path, "prop_test", "s1", "boom error")
            self.assertFalse(halted1)
            wu.check_circuit_breaker(state_path, "s1")

            _, halted2 = wu.record_stage_failure(state_path, "prop_test", "s1", "boom error")
            self.assertTrue(halted2)
            with self.assertRaises(wu.CircuitBreakerError):
                wu.check_circuit_breaker(state_path, "s1")

            # 成功记录后熔断清零
            out_f = project_root / "02_preprocessed" / "ok.txt"
            out_f.parent.mkdir(parents=True)
            out_f.write_text("ok", encoding="utf-8")
            wu.record_stage_success(state_path, "prop_test", "s1", "hash123", {"ok": "02_preprocessed/ok.txt"})
            self.assertTrue(
                wu.is_stage_up_to_date(state_path, "s1", "hash123", project_root, ["02_preprocessed/ok.txt"])
            )
            self.assertFalse(
                wu.is_stage_up_to_date(state_path, "s1", "hash_other", project_root, ["02_preprocessed/ok.txt"])
            )

    def test_run_logged_subprocess_captures_full_log_and_tail_30(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "logs" / "fail.log"
            cmd = [sys.executable, "-c", "import sys; [print(f'line_{i}') for i in range(45)]; sys.exit(3)"]
            res = wu.run_logged_subprocess(cmd, log_path=log_path, stage="test_fail", tail_n=30)
            self.assertFalse(res.ok)
            self.assertEqual(res.returncode, 3)
            self.assertEqual(len(res.tail_lines), 30)
            self.assertEqual(res.tail_lines[-1], "line_44")
            full_log = log_path.read_text(encoding="utf-8")
            self.assertIn("line_0", full_log)
            self.assertIn("line_44", full_log)


class TestInitAndValidators(unittest.TestCase):
    def test_init_preserves_existing_raw_files_and_writes_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            mv_dir = drive_root / "projects" / "prop_bunny_v2" / "01_raw" / "photos_multiview"
            refs_dir = drive_root / "projects" / "prop_bunny_v2" / "01_raw" / "refs"
            mv_dir.mkdir(parents=True)
            refs_dir.mkdir(parents=True)

            mv_front = mv_dir / "mv_front.jpg"
            ref_main = refs_dir / "ref_main.jpg"
            mv_front.write_bytes(b"FRONT_BYTES_123")
            ref_main.write_bytes(b"REF_BYTES_456")

            summary = init_mod.init_project("prop_bunny_v2", "object_prop", drive_root=drive_root)
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["preserved_raw_files"], 2)
            self.assertEqual(mv_front.read_bytes(), b"FRONT_BYTES_123")
            self.assertEqual(ref_main.read_bytes(), b"REF_BYTES_456")

            for rel in wu.SHARED_SUBDIRS:
                self.assertTrue((drive_root / "00_shared" / rel).is_dir())
            for rel in wu.PROJECT_SUBDIRS:
                self.assertTrue((drive_root / "projects" / "prop_bunny_v2" / rel).is_dir())

            yaml_path = drive_root / "projects" / "prop_bunny_v2" / "project.yaml"
            cfg = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg["target_height_m"], 0.23)
            self.assertEqual(cfg["pipeline"]["min_roughness_floor"], 0.35)
            self.assertEqual(cfg["pipeline"]["default_hdri_id"], "studio_small_09")

            # 幂等重跑不覆盖 project.yaml
            second = init_mod.init_project("prop_bunny_v2", "object_prop", drive_root=drive_root)
            self.assertEqual(second["yaml_action"], "preserved")

    def test_validators_canonical_mapping_and_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            init_mod.init_project("prop_bunny_v2", "object_prop", drive_root=drive_root)
            mv_dir = drive_root / "projects" / "prop_bunny_v2" / "01_raw" / "photos_multiview"
            names = [
                "mv_right.jpg",
                "mv_front_left45.jpg",
                "mv_back.jpg",
                "mv_front.jpg",
                "mv_left.jpg",
                "mv_front_right45.jpg",
                "mv_back_left45.jpg",
                "mv_back_right45.jpg",
            ]
            for name in names:
                (mv_dir / name).write_bytes(b"img")

            res = val_mod.validate_project(drive_root, "prop_bunny_v2")
            expected_order = [
                "front",
                "front_right45",
                "right",
                "back_right45",
                "back",
                "back_left45",
                "left",
                "front_left45",
            ]
            self.assertEqual(list(res["view_map"].keys()), expected_order)
            self.assertEqual(res["multiview_mapping"]["mv_front"], "01_raw/photos_multiview/mv_front.jpg")

            # 非法中文命名拦截
            bad = mv_dir / "正面.jpg"
            bad.write_bytes(b"bad")
            with self.assertRaises(val_mod.ValidationError):
                val_mod.validate_project(drive_root, "prop_bunny_v2")
            bad.unlink()

            # 重复视角拦截
            dup = mv_dir / "mv_front.png"
            dup.write_bytes(b"dup")
            with self.assertRaises(val_mod.ValidationError):
                val_mod.validate_project(drive_root, "prop_bunny_v2")
            dup.unlink()

            # 缺少 mv_ 前缀拦截
            noprefix = mv_dir / "front.jpg"
            noprefix.write_bytes(b"np")
            with self.assertRaises(val_mod.ValidationError):
                val_mod.validate_project(drive_root, "prop_bunny_v2")


class TestSetupV2(unittest.TestCase):
    def test_dry_run_sets_u2net_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            res = setup_mod.run_setup(drive_root=drive_root, dry_run=True)
            expected_cache = str(drive_root / "00_shared" / "tools" / "models_cache")
            self.assertEqual(os.environ["U2NET_HOME"], expected_cache)
            self.assertEqual(res["u2net_home_rel"], "00_shared/tools/models_cache")

    def test_extracts_cached_blender_53_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            blender_dir = Path(tmp) / "blender"
            tools_dir = drive_root / "00_shared" / "tools"
            tools_dir.mkdir(parents=True)
            archive = tools_dir / "blender-5.3.1-linux-x64.tar.xz"
            with tarfile.open(archive, "w:xz") as tf:
                payload = b"#!/bin/sh\necho Blender 5.3.1\n"
                info = tarfile.TarInfo(name="blender-5.3.1-linux-x64/blender")
                info.size = len(payload)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(payload))

            res = setup_mod.run_setup(
                drive_root=drive_root,
                blender_dir=blender_dir,
                skip_pip=True,
            )
            self.assertEqual(res["blender"]["status"], "cached_archive")
            self.assertTrue((blender_dir / "blender").is_file())

    def test_failed_single_download_does_not_guess_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            blender_dir = Path(tmp) / "blender"
            with mock.patch("urllib.request.urlopen", side_effect=OSError("404 Not Found")) as m_open:
                with self.assertRaises(RuntimeError) as ctx:
                    setup_mod.run_setup(
                        drive_root=drive_root,
                        blender_dir=blender_dir,
                        blender_url="https://example.invalid/blender-5.3.1-linux-x64.tar.xz",
                        skip_pip=True,
                    )
                self.assertEqual(m_open.call_count, 1)
                self.assertIn("人工下载", str(ctx.exception))


class TestPreprocessCapture(unittest.TestCase):
    def _seed_project(self, drive_root: Path, views: list[str]) -> None:
        init_mod.init_project("prop_bunny_v2", "object_prop", drive_root=drive_root)
        mv_dir = drive_root / "projects" / "prop_bunny_v2" / "01_raw" / "photos_multiview"
        for v in views:
            _make_synthetic_multiview_image(mv_dir / f"mv_{v}.jpg")

    def test_rejects_rmbg2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            self._seed_project(drive_root, ["front"])
            with self.assertRaises(ValueError):
                pre_mod.preprocess_object_multiview(
                    "prop_bunny_v2",
                    drive_root=drive_root,
                    preferred_model_override="RMBG-2.0",
                    dry_run=True,
                )

    def test_dry_run_and_full_object_multiview_and_resume_skip(self) -> None:
        views = ["front", "front_right45", "right", "back_right45", "back", "back_left45", "left", "front_left45"]
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            work_root = Path(tmp) / "work"
            self._seed_project(drive_root, views)

            dry = pre_mod.preprocess_object_multiview(
                "prop_bunny_v2",
                drive_root=drive_root,
                work_root=work_root,
                dry_run=True,
            )
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["view_count"], 8)

            with (
                mock.patch.object(pre_mod, "_create_rembg_session", return_value=("MOCK_SESS", ["CPUExecutionProvider"])),
                mock.patch("rembg.remove", side_effect=_mock_rembg_remove),
            ):
                res = pre_mod.preprocess_object_multiview(
                    "prop_bunny_v2",
                    drive_root=drive_root,
                    work_root=work_root,
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["model_used"], "birefnet-general")
            self.assertFalse(res["fallback_used"])
            self.assertEqual(res["view_count"], 8)

            pre_dir = drive_root / "projects" / "prop_bunny_v2" / "02_preprocessed"
            for v in views:
                out_png = pre_dir / f"mv_{v}.png"
                self.assertTrue(out_png.is_file())
                with Image.open(out_png) as im:
                    self.assertEqual(im.size, (1024, 1024))
                    self.assertEqual(im.mode, "RGB")
                    # 角落应为浅灰底（孤立噪点已被剔除）
                    self.assertEqual(im.getpixel((5, 5)), (232, 232, 232))

            grid_jpg = pre_dir / "multiview_grid.jpg"
            self.assertTrue(grid_jpg.is_file())
            with Image.open(grid_jpg) as g_im:
                self.assertEqual(g_im.format, "JPEG")
                self.assertLessEqual(g_im.width, 1920)

            qc = json.loads((pre_dir / "qc_report.json").read_text(encoding="utf-8"))
            self.assertEqual(qc["model_used"], "birefnet-general")
            self.assertEqual(qc["view_count"], 8)
            self.assertEqual(qc["u2net_home_rel"], "00_shared/tools/models_cache")
            for rep in qc["views"]:
                self.assertAlmostEqual(rep["fg_fill_ratio_output"], 0.75, delta=0.02)
                self.assertGreater(rep["defringe_pixels_adjusted"], 0)

            # 第二次相同输入应命中断点跳过
            skipped = pre_mod.preprocess_object_multiview(
                "prop_bunny_v2",
                drive_root=drive_root,
                work_root=work_root,
            )
            self.assertEqual(skipped["status"], "skipped_up_to_date")

    def test_auto_fallback_to_isnet_general_use(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            work_root = Path(tmp) / "work"
            self._seed_project(drive_root, ["front"])

            def fake_session(model_name: str, log_path: Path):
                if model_name == "birefnet-general":
                    raise RuntimeError("simulated birefnet load error")
                return ("MOCK_ISNET", ["CPUExecutionProvider"])

            with (
                mock.patch.object(pre_mod, "_create_rembg_session", side_effect=fake_session),
                mock.patch("rembg.remove", side_effect=_mock_rembg_remove),
            ):
                res = pre_mod.preprocess_object_multiview(
                    "prop_bunny_v2",
                    drive_root=drive_root,
                    work_root=work_root,
                )
            self.assertTrue(res["ok"])
            self.assertTrue(res["fallback_used"])
            self.assertEqual(res["model_used"], "isnet-general-use")

    def test_defringe_reduces_dark_fringe_spill(self) -> None:
        arr = np.zeros((40, 40, 4), dtype=np.uint8)
        # 内部纯粉红前景
        arr[10:30, 10:30, :3] = [240, 180, 200]
        arr[10:30, 10:30, 3] = 255
        # 紧邻边缘一圈被深灰背景污染的半透明像素
        arr[9, 12:28, :3] = [60, 62, 66]
        arr[9, 12:28, 3] = 90
        src = Image.fromarray(arr, mode="RGBA")
        out, adjusted = pre_mod._defringe_rgba(src)
        out_arr = np.array(out)
        self.assertGreater(adjusted, 0)
        self.assertGreater(int(out_arr[9, 20, 0]), int(arr[9, 20, 0]))
        # 内部不透明区域保持不变
        self.assertEqual(out_arr[20, 20, :3].tolist(), [240, 180, 200])

    def test_recover_consistent_base_mask_on_uniform_dark_backdrop(self) -> None:
        w, h = 300, 400
        rgb = np.full((h, w, 3), [65, 72, 80], dtype=np.uint8)
        rgba = np.zeros((h, w, 4), dtype=np.uint8)

        # 主体（已抠出）
        rgb[60:335, 120:180] = [235, 200, 210]
        rgba[60:335, 120:180, :3] = [235, 200, 210]
        rgba[60:335, 120:180, 3] = 255

        # 白色圆形底座（原图可见、alpha 故意漏抠）
        yy, xx = np.ogrid[:h, :w]
        base_circle = (((xx - 150) / 65.0) ** 2 + ((yy - 348) / 22.0) ** 2) <= 1.0
        rgb[base_circle] = [242, 240, 236]

        # 底部右侧不与主体连通的孤立亮斑（不应补回）
        rgb[355:385, 245:275] = [242, 240, 236]

        out_rgba, recovered_px = pre_mod._recover_consistent_base_mask(
            Image.fromarray(rgb, mode="RGB"),
            Image.fromarray(rgba, mode="RGBA"),
        )
        out_arr = np.array(out_rgba)
        self.assertGreater(recovered_px, 1000)
        # 底座左侧被补回且 RGB 为原始亮白色
        self.assertEqual(int(out_arr[348, 105, 3]), 255)
        self.assertGreater(int(out_arr[348, 105, 0]), 220)
        # 孤立亮斑仍为透明
        self.assertEqual(int(out_arr[370, 260, 3]), 0)

    def test_recover_consistent_base_mask_skips_cluttered_backdrop(self) -> None:
        rng = np.random.default_rng(42)
        w, h = 300, 400
        rgb = rng.integers(0, 255, size=(h, w, 3), dtype=np.uint8)
        rgba = np.zeros((h, w, 4), dtype=np.uint8)
        rgba[60:335, 120:180, :3] = rgb[60:335, 120:180]
        rgba[60:335, 120:180, 3] = 255

        out_rgba, recovered_px = pre_mod._recover_consistent_base_mask(
            Image.fromarray(rgb, mode="RGB"),
            Image.fromarray(rgba, mode="RGBA"),
        )
        self.assertEqual(recovered_px, 0)
        self.assertTrue(np.array_equal(np.array(out_rgba), rgba))


if __name__ == "__main__":
    unittest.main()
