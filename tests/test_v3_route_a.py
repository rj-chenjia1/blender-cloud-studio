"""Unit and Blender 5.3 integration tests for V3 Route A lookdev and real-scene pipeline."""

from __future__ import annotations

import ast
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
BLENDER_BIN = Path("/home/antigravity/.cache/blender_5_3/blender")
MAT_LIB_PATH = REPO_ROOT / "colab" / "v3_material_library.yaml"
PRESETS_PATH = REPO_ROOT / "colab" / "v3_scene_presets.yaml"
LOOKDEV_PY = REPO_ROOT / "colab" / "v3_lookdev_materials.py"
SCENE_PY = REPO_ROOT / "colab" / "v3_scene_builder.py"
NOTEBOOK_PATH = REPO_ROOT / "colab" / "V3_Realistic_Render.ipynb"
PLAYBOOK_PATH = REPO_ROOT / "docs" / "STUDIO_PLAYBOOK.md"
RULE_PATH = REPO_ROOT / ".agent" / "rules" / "v3_studio_playbook.md"

from colab.v3_lookdev_materials import load_yaml_standalone
from colab.v3_scene_builder import compute_highlight_metrics


class TestV3ConfigsAndStaticGuards(unittest.TestCase):
    def test_standalone_yaml_loader_matches_pyyaml(self) -> None:
        # Force ImportError on yaml to verify the pure-stdlib fallback used inside Blender 5.3
        real_import = __import__

        def _block_yaml(name, *args, **kwargs):
            if name == "yaml":
                raise ImportError("blocked for fallback test")
            return real_import(name, *args, **kwargs)

        for path in (MAT_LIB_PATH, PRESETS_PATH):
            expected = yaml.safe_load(path.read_text(encoding="utf-8"))
            with mock.patch("builtins.__import__", side_effect=_block_yaml):
                actual = load_yaml_standalone(path)
            self.assertEqual(actual, expected, msg=f"Fallback YAML mismatch for {path.name}")

    def test_material_library_physical_invariants(self) -> None:
        lib = yaml.safe_load(MAT_LIB_PATH.read_text(encoding="utf-8"))
        mats = lib["materials"]
        for key in ("amber_resin", "skin_sss", "eye_gloss", "fabric_matte", "pink_hair", "acrylic_base"):
            self.assertIn(key, mats)

        amber = mats["amber_resin"]
        self.assertAlmostEqual(amber["transmission_weight"], 0.85)
        self.assertAlmostEqual(amber["ior"], 1.54)
        self.assertAlmostEqual(amber["roughness"], 0.10)

        skin = mats["skin_sss"]
        self.assertEqual(skin["subsurface_method"], "RANDOM_WALK")
        self.assertAlmostEqual(skin["subsurface_weight"], 0.14)
        self.assertAlmostEqual(skin["subsurface_scale"], 0.0025)
        self.assertTrue(0.42 <= skin["roughness"] <= 0.52)
        self.assertAlmostEqual(skin["coat_weight"], 0.12)
        self.assertAlmostEqual(skin["coat_roughness"], 0.32)

        self.assertGreaterEqual(skin["legs_band"]["z_max_m"], 0.128)

        eye = mats["eye_gloss"]
        self.assertAlmostEqual(eye["coat_weight"], 0.90)
        self.assertAlmostEqual(eye["coat_roughness"], 0.05)

        fab = mats["fabric_matte"]
        self.assertGreaterEqual(fab["diffuse_roughness"], 0.7)
        self.assertTrue(0.84 <= fab["roughness"] <= 0.96)
        self.assertLessEqual(fab["specular_ior_level"], 0.20)
        self.assertGreaterEqual(fab["sheen_weight"], 0.5)
        self.assertGreaterEqual(fab["micro_bump_strength"], 0.12)

        hair = mats["pink_hair"]
        self.assertEqual(hair["coat_weight"], 0.0)
        self.assertGreaterEqual(hair["anisotropic"], 0.5)
        self.assertGreaterEqual(hair["strand_bump_strength"], 0.12)
        self.assertTrue(0.36 <= hair["roughness"] <= 0.46)
        self.assertIn("bangs_abs_x_max_m", hair["mask"])
        self.assertIn("right_sweep_x_min_m", hair["mask"])

        base = mats["acrylic_base"]
        self.assertAlmostEqual(base["roughness"], 0.22)
        self.assertAlmostEqual(base["coat_weight"], 0.55)

    def test_scene_preset_invariants(self) -> None:
        data = yaml.safe_load(PRESETS_PATH.read_text(encoding="utf-8"))
        preset = data["presets"]["sunlit_walnut_desk"]
        sun = preset["lighting"]["sun"]
        self.assertAlmostEqual(sun["temperature_k"], 4800.0)
        self.assertAlmostEqual(sun["angle_deg"], 1.6)

        atm = preset["atmosphere"]
        self.assertTrue(0.004 <= atm["volume_density"] <= 0.007)
        self.assertAlmostEqual(atm["anisotropy"], 0.65)
        # Ensure neither camera sits inside the volume box
        for cam_name, cam in preset["cameras"].items():
            self.assertLess(cam["location"][1], atm["y_min_m"], msg=f"Camera {cam_name} inside volume Y bounds")

        ren = preset["render"]
        self.assertGreaterEqual(ren["max_bounces"], 8)
        self.assertGreaterEqual(ren["transmission_bounces"], 8)
        self.assertAlmostEqual(ren["highlight_threshold_250_max_pct"], 2.0)

        hero = preset["cameras"]["hero"]
        self.assertEqual((hero["res_x"], hero["res_y"]), (1440, 1800))
        self.assertAlmostEqual(hero["lens_mm"], 85.0)
        self.assertAlmostEqual(hero["fstop"], 2.0)

        macro = preset["cameras"]["macro"]
        self.assertEqual((macro["res_x"], macro["res_y"]), (1440, 1440))
        self.assertAlmostEqual(macro["lens_mm"], 105.0)
        self.assertAlmostEqual(macro["fstop"], 2.8)

        vid = preset["video"]
        self.assertEqual(vid["output_name"], "showcase_v3.mp4")
        self.assertIn(vid["mode"], ("cinematic_arc", "turntable_360"))
        self.assertGreater(vid["frames_final"], 24)
        self.assertGreaterEqual(vid["fps"], 24)

    def test_zero_pil_in_blender_scripts(self) -> None:
        for script in (LOOKDEV_PY, SCENE_PY):
            tree = ast.parse(script.read_text(encoding="utf-8"), filename=str(script))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(alias.name.split(".")[0], "PIL", msg=f"PIL import in {script.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotEqual(node.module.split(".")[0], "PIL", msg=f"PIL import in {script.name}")

    def test_colab_notebook_structure_and_gpu_lock(self) -> None:
        nb = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
        self.assertEqual(nb["nbformat"], 4)
        self.assertEqual(nb["metadata"]["accelerator"], "GPU")
        code_cells = [cell for cell in nb["cells"] if cell.get("cell_type") == "code"]
        self.assertEqual(len(code_cells), 1, msg="Colab notebook must be merged into 1 single one-click code cell")
        self.assertEqual(code_cells[0].get("metadata", {}).get("cellView"), "form")
        all_code = "\n".join("".join(cell.get("source", [])) for cell in code_cells)
        self.assertIn("nvidia-smi", all_code)
        self.assertIn("v3_scene_builder.py", all_code)
        self.assertIn("os.sync()", all_code)
        self.assertIn("setup_blender_53", all_code)
        self.assertIn("RENDER_MODE", all_code)
        self.assertIn("SAVE_BLEND", all_code)
        self.assertIn("--save-blend", all_code)
        self.assertNotIn("--allow-cpu", all_code)

    def test_playbooks_present_and_complete(self) -> None:
        for p in (PLAYBOOK_PATH, RULE_PATH):
            txt = p.read_text(encoding="utf-8")
            self.assertIn("sunlit_walnut_desk", txt)
            self.assertIn("窗光再斜一点", txt)
            self.assertIn("雾气减半", txt)
            self.assertIn("发环再透亮些", txt)
            self.assertIn("皮肤压暗一点", txt)
            self.assertIn("0.0025", txt)
            self.assertIn("V3_Realistic_Render.ipynb", txt)

    def test_highlight_metrics(self) -> None:
        img = np.full((10, 10, 3), 100, dtype=np.uint8)
        img[0, 0] = (255, 255, 255)
        img[0, 1] = (252, 200, 180)
        img[9, 9] = (0, 0, 0)
        m = compute_highlight_metrics(img)
        self.assertAlmostEqual(m["pct_max_gt_250"], 2.0)
        self.assertAlmostEqual(m["pct_luma_gt_250"], 1.0)
        self.assertAlmostEqual(m["pct_black_lt_5"], 1.0)


@unittest.skipUnless(BLENDER_BIN.is_file(), "Blender 5.3 not installed")
class TestV3LookdevBlenderIntegration(unittest.TestCase):
    def test_path_b_fallback_and_path_a_per_part_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            driver_code = f"""
import bpy, json, sys, numpy as np
from pathlib import Path

sys.path.insert(0, {str(REPO_ROOT)!r})
from colab.v3_lookdev_materials import inspect_and_load_figurine, apply_hybrid_lookdev, load_material_library

tmp = Path({tmp!r})
gen_dir = tmp / "03_generated"
bld_dir = tmp / "04_blender"
gen_dir.mkdir(parents=True)
bld_dir.mkdir(parents=True)

def make_tex_mat(name, rgba):
    mat = bpy.data.materials.new(name)
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    img = bpy.data.images.new(name + "_img", width=4, height=4, alpha=True)
    arr = np.tile(np.array(rgba, dtype=np.float32), (16, 1)).ravel()
    img.pixels.foreach_set(arr)
    img.pack()
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat

# 1) Create untextured multi-part GLB (no UV, no image)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))
c1 = bpy.context.active_object
c1.name = "part_0"
bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0, 0, 0.9))
c2 = bpy.context.active_object
c2.name = "part_1"
parts_untex = gen_dir / "bunny_parts_v1.glb"
bpy.ops.export_scene.gltf(filepath=str(parts_untex), export_format="GLB", export_yup=True)

# 2) Create textured fallback prop_final.glb (0.23m tall)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=0.23, location=(0, 0, 0.115))
fb = bpy.context.active_object
fb.name = "Mesh_0"
fb.data.materials.append(make_tex_mat("Material_0", [0.8, 0.6, 0.5, 1.0]))
prop_final = bld_dir / "prop_final.glb"
bpy.ops.export_scene.gltf(filepath=str(prop_final), export_format="GLB", export_yup=True)

# 3) Test fallback -> Path B
bpy.ops.wm.read_factory_settings(use_empty=True)
lib = load_material_library()
meshes_b, load_b = inspect_and_load_figurine(tmp, target_height_m=0.23)
look_b = apply_hybrid_lookdev(meshes_b, lib)
assert load_b["source_mode"] == "fallback_prop_final", load_b
assert load_b["parts_inspection"]["fallback_reason"] in ("missing_uv_layers", "missing_image_textures"), load_b
assert look_b["mode"] == "single_mesh_hsv_height_masks", look_b
mat_b = meshes_b[0].material_slots[0].material
node_names = {{n.name for n in mat_b.node_tree.nodes}}
assert "V3_AmberResinBSDF" in node_names
assert "V3_FabricMicroBump" in node_names
assert "V3_HairStrandBump" in node_names
assert "V3_ObjectTexCoord" in node_names
bsdfs = [n for n in mat_b.node_tree.nodes if n.type == "BSDF_PRINCIPLED"]
assert any(abs(n.inputs["Subsurface Scale"].default_value - 0.0025) < 1e-6 for n in bsdfs)
main_bsdf = next(n for n in bsdfs if n.name != "V3_AmberResinBSDF")
assert main_bsdf.inputs["Diffuse Roughness"].is_linked
assert main_bsdf.inputs["Anisotropic"].is_linked
amber_node = mat_b.node_tree.nodes["V3_AmberResinBSDF"]
assert abs(amber_node.inputs["Transmission Weight"].default_value - 0.85) < 1e-5

# 4) Create textured multi-part GLB -> test Path A
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=0.1, location=(0, 0, 0.2))
a_obj = bpy.context.active_object
a_obj.name = "amber_hair_ring"
a_obj.data.materials.append(make_tex_mat("MatAmber", [0.9, 0.5, 0.1, 1.0]))
bpy.ops.mesh.primitive_cube_add(size=0.15, location=(0, 0, 0.1))
s_obj = bpy.context.active_object
s_obj.name = "skin_face_mesh"
s_obj.data.materials.append(make_tex_mat("MatSkin", [0.85, 0.72, 0.65, 1.0]))
parts_tex = gen_dir / "textured_parts.glb"
bpy.ops.export_scene.gltf(filepath=str(parts_tex), export_format="GLB", export_yup=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
meshes_a, load_a = inspect_and_load_figurine(tmp, target_height_m=0.23, parts_rel_path="03_generated/textured_parts.glb")
look_a = apply_hybrid_lookdev(meshes_a, lib)
assert load_a["source_mode"] == "parts_glb", load_a
assert look_a["mode"] == "per_part_mesh_binding", look_a
am_mat = bpy.data.materials["MatAmber"]
am_bsdf = next(n for n in am_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
assert abs(am_bsdf.inputs["Transmission Weight"].default_value - 0.85) < 1e-5
assert any(n.type == "VOLUME_ABSORPTION" for n in am_mat.node_tree.nodes)
sk_mat = bpy.data.materials["MatSkin"]
sk_bsdf = next(n for n in sk_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
assert abs(sk_bsdf.inputs["Subsurface Scale"].default_value - 0.0025) < 1e-6
assert sk_bsdf.subsurface_method == "RANDOM_WALK"
print("BLENDER_V3_INTEGRATION_OK")
"""
            res = subprocess.run(
                [str(BLENDER_BIN), "--background", "--factory-startup", "--python-expr", driver_code],
                text=True,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(res.returncode, 0, msg=f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIn("BLENDER_V3_INTEGRATION_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
