"""blender-cloud-studio V2 步骤 3/3 单元测试（离线展台打包、机位转换、VRAM 估算与启动器校验）。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import trimesh
from PIL import Image

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab import init_project as init_mod
from colab import package_delivery as pkg_mod


def _seed_fake_vendor(vendor_dir: Path) -> None:
    three_dir = vendor_dir / "three"
    files = [
        "build/three.module.js",
        "build/three.core.js",
        "examples/jsm/controls/OrbitControls.js",
        "examples/jsm/environments/RoomEnvironment.js",
        "examples/jsm/loaders/GLTFLoader.js",
        "examples/jsm/loaders/DRACOLoader.js",
        "examples/jsm/loaders/HDRLoader.js",
        "examples/jsm/utils/BufferGeometryUtils.js",
        "examples/jsm/libs/draco/gltf/draco_decoder.wasm",
        "examples/jsm/libs/draco/gltf/draco_wasm_wrapper.js",
    ]
    records = []
    for rel in files:
        p = three_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"FAKE_CONTENT_" + rel.encode("utf-8"))
        records.append({"path": f"three/{rel}", "size_bytes": p.stat().st_size, "sha256": "0" * 64})
    manifest = {
        "schema_version": "2.0",
        "three_version": "0.188.0",
        "import_map": {
            "imports": {
                "three": "./vendor/three/build/three.module.js",
                "three/addons/": "./vendor/three/examples/jsm/",
            }
        },
        "hdr_loader": {
            "specifier": "three/addons/loaders/HDRLoader.js",
            "export_name": "HDRLoader",
            "file": "three/examples/jsm/loaders/HDRLoader.js",
        },
        "draco_decoder_path": "./vendor/three/examples/jsm/libs/draco/gltf/",
        "total_files": len(records),
        "total_bytes": sum(r["size_bytes"] for r in records),
        "files": records,
    }
    (vendor_dir / "vendor_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _seed_project_step2_artifacts(drive_root: Path, hard_passed: bool = True) -> None:
    init_mod.init_project("prop_test", "object_prop", drive_root=drive_root)
    proj = drive_root / "projects" / "prop_test"
    blender_dir = proj / "04_blender"
    blender_dir.mkdir(parents=True, exist_ok=True)
    hdri_dir = drive_root / "00_shared" / "hdri"
    hdri_dir.mkdir(parents=True, exist_ok=True)
    (hdri_dir / "studio_small_09_2k.hdr").write_bytes(b"#?RADIANCE\n" + b"H" * 12000)

    # 创建带 512x512 贴图的测试 GLB
    tex_img = Image.new("RGB", (512, 512), (220, 170, 190))
    mesh = trimesh.creation.box(extents=[0.11, 0.23, 0.10])
    mesh.visual = trimesh.visual.TextureVisuals(
        material=trimesh.visual.material.SimpleMaterial(image=tex_img)
    )
    mesh.export(str(blender_dir / "prop_final.glb"))

    meta = {
        "normalized_bounds": {
            "dimensions": [0.1135, 0.1034, 0.23],
            "vertices": 24,
            "triangles": 12,
        },
        "cameras": [
            {"name": "cam_overview_45", "label": "OVERVIEW 45", "location": [0.538, -0.6886, 0.2737], "target": [0.0, 0.0, 0.1196]},
            {"name": "cam_front", "label": "FRONT (-Y)", "location": [0.0, -0.88735, 0.1242], "target": [0.0, 0.0, 0.1196]},
            {"name": "cam_back", "label": "BACK (+Y)", "location": [0.0, 0.88735, 0.1242], "target": [0.0, 0.0, 0.1196]},
            {"name": "cam_side", "label": "SIDE (+X)", "location": [0.88735, 0.0, 0.1242], "target": [0.0, 0.0, 0.1196]},
            {"name": "cam_face_closeup", "label": "FACE CLOSEUP", "location": [0.022, -0.3904, 0.184], "target": [0.0, 0.0, 0.1771]},
        ],
    }
    (blender_dir / "pipeline_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    hard_qc = {"overall_status": "PASS" if hard_passed else "FAIL", "hard_passed": hard_passed}
    (blender_dir / "hard_qc.json").write_text(json.dumps(hard_qc), encoding="utf-8")


class TestStep3Packaging(unittest.TestCase):
    def test_camera_conversion_and_framing_scale(self) -> None:
        meta = {
            "normalized_bounds": {"dimensions": [0.1135, 0.1034, 0.23]},
            "cameras": [
                {"name": "cam_front", "location": [0.0, -0.88735, 0.1242], "target": [0.0, 0.0, 0.1196]},
                {"name": "cam_face_closeup", "location": [0.022, -0.3904, 0.184], "target": [0.0, 0.0, 0.1771]},
            ],
        }
        cams = pkg_mod.build_viewer_camera_presets(meta, full_body_dist_scale=0.58, fov_deg=36.0)
        front = cams[0]
        # Blender -Y -> Three.js +Z，距离约 0.88735 * 0.58 ≈ 0.5147
        self.assertGreater(front["position"][2], 0.50)
        self.assertAlmostEqual(front["distance_m"], 0.5147, delta=0.005)
        self.assertTrue(0.65 <= front["estimated_height_fill"] <= 0.72)

        close = cams[1]
        self.assertAlmostEqual(close["target"][1], 0.76 * 0.23, delta=0.001)
        self.assertLess(close["distance_m"], 0.25)

    def test_inspect_glb_textures_estimates_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            _seed_project_step2_artifacts(drive_root, hard_passed=True)
            glb = drive_root / "projects" / "prop_test" / "04_blender" / "prop_final.glb"
            info = pkg_mod.inspect_glb_textures(glb)
            self.assertGreaterEqual(info["texture_count"], 1)
            self.assertEqual(info["max_dimension"], 512)
            self.assertAlmostEqual(info["total_decoded_rgba_mb"], 1.0, delta=0.05)
            self.assertAlmostEqual(info["estimated_vram_with_mipmaps_mb"], 1.33, delta=0.05)

    def test_blocks_packaging_when_hard_qc_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp)
            _seed_project_step2_artifacts(drive_root, hard_passed=False)
            with self.assertRaises(RuntimeError):
                pkg_mod.package_delivery("prop_test", drive_root=drive_root)

    def test_end_to_end_bundle_and_verifier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            work_root = Path(tmp) / "work"
            _seed_project_step2_artifacts(drive_root, hard_passed=True)
            _seed_fake_vendor(drive_root / "00_shared" / "tools" / "web_vendor")

            summary = pkg_mod.package_delivery(
                "prop_test",
                drive_root=drive_root,
                work_root=work_root,
                three_version="0.188.0",
            )
            self.assertTrue(summary["ok"])
            self.assertTrue(summary["verify"]["passed"])
            self.assertTrue(summary["verify"]["import_map_ok"])
            delivery = drive_root / "projects" / "prop_test" / "06_delivery"
            self.assertTrue((delivery / "serve.ps1").read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertIn(b"Microsoft\\WindowsApps", (delivery / "start_viewer.bat").read_bytes())

    def test_verifier_catches_cdn_and_spark_violations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            _seed_project_step2_artifacts(drive_root, hard_passed=True)
            _seed_fake_vendor(drive_root / "00_shared" / "tools" / "web_vendor")
            pkg_mod.package_delivery("prop_test", drive_root=drive_root, three_version="0.188.0")
            delivery = drive_root / "projects" / "prop_test" / "06_delivery"
            html = (delivery / "index.html").read_text(encoding="utf-8")
            (delivery / "index.html").write_text(
                html + "\n<!-- https://cdn.example.com @sparkjsdev/spark -->\n",
                encoding="utf-8",
            )
            bad = pkg_mod.verify_delivery_bundle(delivery)
            self.assertFalse(bad["passed"])
            self.assertTrue(any("http://" in e or "https://" in e for e in bad["errors"]))
            self.assertTrue(any("Spark" in e for e in bad["errors"]))


if __name__ == "__main__":
    unittest.main()
