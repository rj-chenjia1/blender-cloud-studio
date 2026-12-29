"""blender-cloud-studio V2 Hero Render 冒烟集成测试（真实 Blender 5.3.1 无头验证）。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

_REPO_ROOT = Path(__file__).resolve().parent.parent
BLENDER_53_BIN = Path(os.environ.get("BLENDER_53_BIN", "/home/antigravity/.cache/blender_5_3/blender"))


@unittest.skipUnless(BLENDER_53_BIN.is_file(), "Blender 5.3 binary not installed")
class TestBlenderHeroShot(unittest.TestCase):
    def test_hero_shot_smoke_procedural_fallback_and_compositor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive_root = Path(tmp) / "drive"
            proj = drive_root / "projects" / "prop_hero_smoke"
            (proj / "04_blender").mkdir(parents=True)
            (proj / "project.yaml").write_text("project_id: prop_hero_smoke\nproject_type: object_prop\n", encoding="utf-8")

            # 创建 0.23m 高、贴地 Z=0 的合成模型
            mesh = trimesh.creation.box(extents=[0.10, 0.23, 0.09])
            mesh.apply_translation([0.0, 0.115, 0.0])
            mesh.visual = trimesh.visual.TextureVisuals(
                uv=np.tile([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], (len(mesh.vertices) // 4 + 1, 1))[: len(mesh.vertices)],
                material=trimesh.visual.material.PBRMaterial(
                    baseColorFactor=[230, 190, 205, 255],
                    roughnessFactor=0.68,
                    metallicFactor=0.0,
                ),
            )
            mesh.export(str(proj / "04_blender" / "prop_final.glb"))

            cmd = [
                str(BLENDER_53_BIN),
                "--background",
                "--python-exit-code",
                "1",
                "--python",
                str(_REPO_ROOT / "colab" / "blender_hero_shot.py"),
                "--",
                "--project",
                "prop_hero_smoke",
                "--drive-root",
                str(drive_root),
                "--wood-id",
                "nonexistent_wood_for_fallback_test",
                "--res-x",
                "240",
                "--res-y",
                "300",
                "--samples",
                "8",
                "--out-name",
                "hero_smoke.png",
                "--allow-cpu",
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, msg=f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

            out_png = proj / "05_renders_qc" / "hero_smoke.png"
            self.assertTrue(out_png.is_file() and out_png.stat().st_size > 1000)
            with Image.open(out_png) as im:
                self.assertEqual(im.size, (240, 300))
                self.assertEqual(im.mode, "RGB")
                arr = np.array(im)
                self.assertGreater(float(arr.mean()), 5.0)
                self.assertLess(float(arr.mean()), 245.0)


if __name__ == "__main__":
    unittest.main()
