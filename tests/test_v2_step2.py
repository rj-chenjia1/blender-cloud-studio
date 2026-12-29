"""blender-cloud-studio V2 步骤 2/3 单元测试（含真实 Blender 5.3.1 无头集成测试）。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import trimesh
import yaml
from PIL import Image

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab import blender_prop_pipeline as pipe_mod
from colab import fetch_polyhaven_hdri as hdri_mod
from colab import init_project as init_mod
from colab import qc_hard_checks as qc_mod

BLENDER_53_BIN = Path(os.environ.get("BLENDER_53_BIN", "/home/antigravity/.cache/blender_5_3/blender"))


class _FakeHTTPResp:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._buf = io.BytesIO(body)
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeHTTPResp":
        return self

    def __exit__(self, *args: object) -> None:
        self._buf.close()


class TestFetchPolyHavenHdri(unittest.TestCase):
    def test_download_verifies_user_agent_and_md5_and_caches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            init_mod.init_project("prop_test", "object_prop", drive_root=drive_root)
            fake_hdr = b"#?RADIANCE\n" + (b"X" * 12000)
            expected_md5 = hashlib.md5(fake_hdr).hexdigest()
            api_payload = json.dumps(
                {
                    "hdri": {
                        "2k": {
                            "hdr": {
                                "url": "https://example.invalid/studio_small_09_2k.hdr",
                                "size": len(fake_hdr),
                                "md5": expected_md5,
                            }
                        }
                    }
                }
            ).encode("utf-8")

            seen_uas: list[str] = []

            def fake_urlopen(req, timeout=30):  # type: ignore[no-untyped-def]
                seen_uas.append(req.get_header("User-agent"))
                if "api.polyhaven.com" in req.full_url:
                    return _FakeHTTPResp(api_payload)
                return _FakeHTTPResp(fake_hdr)

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                res1 = hdri_mod.fetch_polyhaven_hdri(project_id="prop_test", drive_root=drive_root)
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["status"], "downloaded")
            self.assertFalse(res1["degraded"])
            self.assertTrue(all(ua == "blender-cloud-studio/2.4" for ua in seen_uas))
            cached_path = drive_root / "00_shared" / "hdri" / "studio_small_09_2k.hdr"
            self.assertEqual(cached_path.read_bytes(), fake_hdr)

            # 第二次命中缓存不再发起请求
            with mock.patch("urllib.request.urlopen", side_effect=AssertionError("should not download")):
                res2 = hdri_mod.fetch_polyhaven_hdri(project_id="prop_test", drive_root=drive_root)
            self.assertEqual(res2["status"], "cached")

    def test_network_failure_gracefully_degrades(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            init_mod.init_project("prop_test", "object_prop", drive_root=drive_root)
            with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
                res = hdri_mod.fetch_polyhaven_hdri(project_id="prop_test", drive_root=drive_root)
            self.assertTrue(res["ok"])
            self.assertTrue(res["degraded"])
            self.assertEqual(res["status"], "degraded_no_hdri")
            self.assertIsNone(res["hdri_rel"])


class TestPipelinePureHelpers(unittest.TestCase):
    def test_standalone_yaml_parser_matches_pyyaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            init_mod.init_project("prop_bunny_v2", "object_prop", drive_root=drive_root)
            yaml_path = drive_root / "projects" / "prop_bunny_v2" / "project.yaml"
            expected = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            actual = pipe_mod.load_project_yaml_standalone(yaml_path)
            self.assertEqual(actual, expected)

    def test_roughness_matte_skip_vs_oily_clamp(self) -> None:
        matte = np.full((32, 32), 0.71, dtype=np.float32)
        matte_stats = pipe_mod.compute_roughness_stats(matte, floor=0.35)
        action_m, _ = pipe_mod.decide_roughness_calibration(matte_stats, min_roughness_floor=0.35)
        self.assertEqual(action_m, "skipped_already_matte")

        oily = np.full((32, 32), 0.18, dtype=np.float32)
        oily_stats = pipe_mod.compute_roughness_stats(oily, floor=0.35)
        action_o, _ = pipe_mod.decide_roughness_calibration(oily_stats, min_roughness_floor=0.35)
        self.assertEqual(action_o, "clamped_texture_pixels")

    def test_pure_numpy_grid_and_exposure_metrics(self) -> None:
        rgba = np.zeros((100, 100, 4), dtype=np.float32)
        rgba[20:80, 20:80, :3] = 0.5
        rgba[20:80, 20:80, 3] = 1.0
        comp = pipe_mod.composite_rgba_on_neutral_gray(rgba)
        # 背景严格为 128/255
        self.assertAlmostEqual(float(comp[5, 5, 0]), 128.0 / 255.0, places=4)

        canvas = pipe_mod.build_qc_grid_canvas(
            tiles=[("FRONT", rgba)] * 5,
            header_text="PROP_TEST | 12 TRIS",
            summary_lines=["RAW: 1.0 MB", "OUT: 0.2 MB"],
        )
        self.assertLessEqual(canvas.shape[1], 1920)
        self.assertEqual(canvas.shape[2], 3)

        exp = qc_mod.compute_exposure_metrics_from_rgba(rgba)
        self.assertEqual(exp["overexposed_gt250_ratio"], 0.0)
        self.assertEqual(exp["underexposed_lt5_ratio"], 0.0)
        self.assertGreater(exp["foreground_pixels"], 0)


@unittest.skipUnless(BLENDER_53_BIN.is_file(), "Blender 5.3 binary not installed")
class TestBlender53Integration(unittest.TestCase):
    def test_end_to_end_pipeline_and_hard_checks_on_synthetic_glb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            init_mod.init_project("prop_smoke", "object_prop", drive_root=drive_root)
            gen_dir = drive_root / "projects" / "prop_smoke" / "03_generated"
            gen_dir.mkdir(parents=True, exist_ok=True)

            # 创建带光滑材质贴图的合成方块（高度 1.0，测试自动缩放至 0.23m、接地与 Draco+WebP 导出）
            mesh = trimesh.creation.box(extents=[0.5, 1.0, 0.5])
            mesh.visual = trimesh.visual.TextureVisuals(
                uv=np.tile([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], (len(mesh.vertices) // 4 + 1, 1))[: len(mesh.vertices)],
                material=trimesh.visual.material.PBRMaterial(
                    baseColorFactor=[220, 170, 185, 255],
                    metallicFactor=0.0,
                    roughnessFactor=0.65,
                ),
            )
            mesh.export(str(gen_dir / "bunny_raw_v1.glb"))

            p_cmd = [
                str(BLENDER_53_BIN),
                "--background",
                "--python-exit-code",
                "1",
                "--python",
                str(_REPO_ROOT / "colab" / "blender_prop_pipeline.py"),
                "--",
                "--project",
                "prop_smoke",
                "--drive-root",
                str(drive_root),
                "--allow-cpu",
                "--samples",
                "4",
                "--render-res",
                "256",
            ]
            p_res = subprocess.run(p_cmd, capture_output=True, text=True)
            self.assertEqual(p_res.returncode, 0, msg=f"STDOUT:\n{p_res.stdout}\nSTDERR:\n{p_res.stderr}")

            proj = drive_root / "projects" / "prop_smoke"
            final_glb = proj / "04_blender" / "prop_final.glb"
            grid_jpg = proj / "05_renders_qc" / "render_qc_r1.jpg"
            self.assertTrue(final_glb.is_file() and final_glb.stat().st_size > 0)
            self.assertTrue(grid_jpg.is_file() and grid_jpg.stat().st_size > 0)

            with Image.open(grid_jpg) as im:
                self.assertEqual(im.format, "JPEG")
                self.assertLessEqual(im.width, 1920)
                # 校验左上第一格边角像素接近中性灰 #808080 (128 ± 3)
                bg_px = im.getpixel((30, 80))
                for ch in bg_px:
                    self.assertTrue(125 <= ch <= 131, msg=f"Unexpected gray background pixel: {bg_px}")

            q_cmd = [
                str(BLENDER_53_BIN),
                "--background",
                "--python-exit-code",
                "1",
                "--python",
                str(_REPO_ROOT / "colab" / "qc_hard_checks.py"),
                "--",
                "--project",
                "prop_smoke",
                "--drive-root",
                str(drive_root),
            ]
            q_res = subprocess.run(q_cmd, capture_output=True, text=True)
            self.assertEqual(q_res.returncode, 0, msg=f"STDOUT:\n{q_res.stdout}\nSTDERR:\n{q_res.stderr}")

            hard_qc = json.loads((proj / "04_blender" / "hard_qc.json").read_text(encoding="utf-8"))
            self.assertIn(hard_qc["overall_status"], ("PASS", "PASS_WITH_WARNINGS"))
            self.assertTrue(hard_qc["checks"]["grounding_z0"]["passed"])
            self.assertTrue(hard_qc["checks"]["shadow_catcher_excluded"]["passed"])
            self.assertTrue(hard_qc["checks"]["camera_raycasts"]["passed"])


if __name__ == "__main__":
    unittest.main()
