"""blender-cloud-studio V3 真实微缩摄影棚与实景导演台（Route A 首秀：sunlit_walnut_desk）。

核心契约：
- 零 PIL 依赖、零强制 PyYAML 依赖（可在 Blender 5.3 内置 Python 中直接运行）。
- 严格解耦网页展台：只读引用 03_generated/bunny_parts_v1.glb（缺失或无 UV/贴图则回退只读 04_blender/prop_final.glb），
  绝不修改 04_blender/prop_final.glb 或 06_delivery/。
- 锁定 Cycles 渲染引擎（GPU 优先 OPTIX -> CUDA；容器排雷时显式传 --allow-cpu），禁用 EEVEE。
- 严格适配 Blender 5.3 Compositor 新节点树 API（scene.compositing_node_group + NodeGroupOutput + ShaderNodeMix）。
- 完整日志落盘 logs/v3_scene_builder.log，控制台仅打印精简 JSON 摘要与失败末 30 行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.v3_lookdev_materials import (
    DEFAULT_MATERIAL_LIB_PATH,
    apply_hybrid_lookdev,
    inspect_and_load_figurine,
    load_material_library,
    load_yaml_standalone,
)
from colab.workspace_utils import (
    DEFAULT_DRIVE_ROOT,
    LocalScratchpad,
    check_circuit_breaker,
    emit_json_summary,
    ensure_project_dirs,
    ensure_shared_dirs,
    get_v2_paths,
    now_iso,
    record_stage_failure,
    record_stage_success,
    resolve_drive_root,
    write_json_durable,
)

USER_AGENT = "blender-cloud-studio/3.0"
DEFAULT_PRESETS_PATH = Path(__file__).resolve().parent / "v3_scene_presets.yaml"
DEFAULT_PRESET_NAME = "sunlit_walnut_desk"
STAGE_NAME = "v3_scene_render"

# 极简 5x7 ASCII 位图字库（零 PIL 依赖渲染草图拼图标题与高光指标）
_FONT_5X7: Dict[str, Tuple[str, ...]] = {
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "/": ("00001", "00010", "00100", "01000", "10000", "00000", "00000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    ">": ("10000", "01000", "00100", "00010", "00100", "01000", "10000"),
    "<": ("00001", "00010", "00100", "01000", "00100", "00010", "00001"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
}


def _log_line(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {message}\n")
        fh.flush()


def _tail_lines(log_path: Path, n: int = 30) -> List[str]:
    if not log_path.is_file():
        return []
    return log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]


def _parse_cli_after_double_dash() -> List[str]:
    if "--" in sys.argv:
        return list(sys.argv[sys.argv.index("--") + 1 :])
    return list(sys.argv[1:])


def _ensure_mat_nodes(mat: Any) -> Any:
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        mat.use_nodes = True
        nt = mat.node_tree
    return nt


def _download_file(url: str, dst: Path, expected_md5: Optional[str] = None, timeout: int = 45) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    digest = hashlib.md5()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out_fh:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                out_fh.write(chunk)
                digest.update(chunk)
            out_fh.flush()
            os.fsync(out_fh.fileno())
        if tmp.stat().st_size < 256:
            raise RuntimeError(f"下载文件过小: {url}")
        if expected_md5 and digest.hexdigest().lower() != expected_md5.lower():
            raise RuntimeError(f"MD5 校验失败: {dst.name}")
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _ensure_polyhaven_pbr(
    drive_root: Path,
    asset_id: str,
    resolution: str,
    log_path: Path,
) -> Optional[Dict[str, Path]]:
    """缓存 Poly Haven PBR 至 00_shared/pbr/<asset_id>/（兼容复用既有 pbr_materials/ 缓存）。"""
    pbr_dir = drive_root / "00_shared" / "pbr" / asset_id
    legacy_dir = drive_root / "00_shared" / "pbr_materials" / asset_id
    expected = {
        "Diffuse": pbr_dir / "diff.jpg",
        "Rough": pbr_dir / "rough.jpg",
        "nor_gl": pbr_dir / "nor_gl.jpg",
    }
    if all(p.is_file() and p.stat().st_size > 4096 for p in expected.values()):
        _log_line(log_path, f"命中 PBR 缓存: {pbr_dir}")
        return expected

    # 若历史目录已有完整缓存，直接同步一份到标准 00_shared/pbr/ 避免重复联网
    legacy_expected = {
        "Diffuse": legacy_dir / "diff.jpg",
        "Rough": legacy_dir / "rough.jpg",
        "nor_gl": legacy_dir / "nor_gl.jpg",
    }
    if all(p.is_file() and p.stat().st_size > 4096 for p in legacy_expected.values()):
        pbr_dir.mkdir(parents=True, exist_ok=True)
        for key, src in legacy_expected.items():
            shutil.copy2(src, expected[key])
        _log_line(log_path, f"从既有 pbr_materials 复用并缓存至: {pbr_dir}")
        return expected

    api_url = f"https://api.polyhaven.com/files/{asset_id}"
    try:
        _log_line(log_path, f"请求 Poly Haven PBR API: {api_url}")
        req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        for map_key, dst in expected.items():
            if dst.is_file() and dst.stat().st_size > 4096:
                continue
            key_block = meta.get(map_key, {})
            res_block = key_block.get(resolution) or key_block.get("2k") or key_block.get("1k") or {}
            chosen = res_block.get("jpg") or res_block.get("png")
            if not isinstance(chosen, dict) or not chosen.get("url"):
                raise RuntimeError(f"{asset_id} 缺少 {resolution} {map_key} 贴图")
            _download_file(str(chosen["url"]), dst, expected_md5=chosen.get("md5"))
            _log_line(log_path, f"已缓存 PBR {asset_id}/{dst.name} ({dst.stat().st_size}B)")
        return expected
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError, RuntimeError) as exc:
        _log_line(log_path, f"WARN: Poly Haven PBR {asset_id} 拉取失败，启用程序化回退: {exc}")
        return None


def _ensure_polyhaven_prop_gltf(
    drive_root: Path,
    asset_id: str,
    resolution: str,
    log_path: Path,
) -> Optional[Path]:
    """下载并缓存 Poly Haven 免费 3D GLTF 道具及全部依赖（.bin + textures/）至 00_shared/props/<asset_id>/。"""
    prop_dir = drive_root / "00_shared" / "props" / asset_id
    gltf_path = prop_dir / f"{asset_id}_{resolution}.gltf"
    manifest_path = prop_dir / "asset_manifest.json"
    if gltf_path.is_file() and gltf_path.stat().st_size > 256 and manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            rel_files = manifest.get("files", [])
            if rel_files and all((prop_dir / rf).is_file() and (prop_dir / rf).stat().st_size > 0 for rf in rel_files):
                _log_line(log_path, f"命中 3D 道具缓存: {gltf_path}")
                return gltf_path
        except (OSError, json.JSONDecodeError):
            pass

    api_url = f"https://api.polyhaven.com/files/{asset_id}"
    try:
        _log_line(log_path, f"请求 Poly Haven 3D 模型 API: {api_url}")
        req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        gltf_root = meta.get("gltf", {})
        res_entry = gltf_root.get(resolution) or gltf_root.get("1k") or gltf_root.get("2k") or {}
        gltf_info = res_entry.get("gltf")
        if not isinstance(gltf_info, dict) or not gltf_info.get("url"):
            raise RuntimeError(f"{asset_id} 缺少 {resolution} gltf")

        actual_res = resolution if resolution in gltf_root else ("1k" if "1k" in gltf_root else "2k")
        gltf_path = prop_dir / f"{asset_id}_{actual_res}.gltf"
        _download_file(str(gltf_info["url"]), gltf_path, expected_md5=gltf_info.get("md5"), timeout=60)
        rel_files: List[str] = [gltf_path.name]

        includes = gltf_info.get("include", {})
        if isinstance(includes, dict):
            for rel_key, inc_info in includes.items():
                norm_rel = str(rel_key).replace("\\", "/").lstrip("/")
                if ".." in norm_rel.split("/"):
                    continue
                dst = prop_dir / norm_rel
                if not (dst.is_file() and dst.stat().st_size > 0):
                    _download_file(str(inc_info["url"]), dst, expected_md5=inc_info.get("md5"), timeout=60)
                rel_files.append(norm_rel)

        write_json_durable(
            manifest_path,
            {"asset_id": asset_id, "resolution": actual_res, "source": "polyhaven_api", "files": rel_files},
        )
        _log_line(log_path, f"已缓存 3D 道具 {asset_id} ({actual_res}, 共 {len(rel_files)} 个文件)")
        return gltf_path
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError, RuntimeError) as exc:
        _log_line(log_path, f"WARN: Poly Haven 3D 道具 {asset_id} 拉取失败，启用程序化回退: {exc}")
        return None


def _build_desk(cfg: Dict[str, Any], pbr_maps: Optional[Dict[str, Path]], log_path: Path) -> Any:
    import bpy

    w = float(cfg["width_m"])
    d = float(cfg["depth_m"])
    th = float(cfg["thickness_m"])
    cy = float(cfg["center_y_m"])

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, cy, -th * 0.5))
    desk = bpy.context.active_object
    desk.name = "V3_WalnutDesk"
    desk.scale = (w, d, th)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    bevel = desk.modifiers.new(name="DeskBevel", type="BEVEL")
    bevel.width = 0.004
    bevel.segments = 3
    bpy.ops.object.modifier_apply(modifier=bevel.name)

    mat = bpy.data.materials.new("V3_WalnutDeskMat")
    nt = _ensure_mat_nodes(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    bsdf.inputs["Coat Weight"].default_value = float(cfg.get("coat_weight", 0.34))
    bsdf.inputs["Coat Roughness"].default_value = float(cfg.get("coat_roughness", 0.14))
    bsdf.inputs["Specular IOR Level"].default_value = 0.48

    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    uv_scale = float(cfg.get("uv_scale", 3.4))
    mp.inputs["Scale"].default_value = (uv_scale, uv_scale, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    if pbr_maps is not None:
        diff_tex = nt.nodes.new("ShaderNodeTexImage")
        diff_tex.image = bpy.data.images.load(str(pbr_maps["Diffuse"]), check_existing=True)
        diff_tex.image.colorspace_settings.name = "sRGB"
        nt.links.new(mp.outputs["Vector"], diff_tex.inputs["Vector"])

        hsv = nt.nodes.new("ShaderNodeHueSaturation")
        hsv.inputs["Saturation"].default_value = float(cfg.get("albedo_saturation", 1.08))
        hsv.inputs["Value"].default_value = float(cfg.get("albedo_value", 0.26))
        nt.links.new(diff_tex.outputs["Color"], hsv.inputs["Color"])
        nt.links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])

        rough_tex = nt.nodes.new("ShaderNodeTexImage")
        rough_tex.image = bpy.data.images.load(str(pbr_maps["Rough"]), check_existing=True)
        rough_tex.image.colorspace_settings.name = "Non-Color"
        nt.links.new(mp.outputs["Vector"], rough_tex.inputs["Vector"])

        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.15
        mr.inputs["From Max"].default_value = 0.85
        mr.inputs["To Min"].default_value = float(cfg.get("roughness_min", 0.18))
        mr.inputs["To Max"].default_value = float(cfg.get("roughness_max", 0.36))
        nt.links.new(rough_tex.outputs["Color"], mr.inputs["Value"])
        nt.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

        nor_tex = nt.nodes.new("ShaderNodeTexImage")
        nor_tex.image = bpy.data.images.load(str(pbr_maps["nor_gl"]), check_existing=True)
        nor_tex.image.colorspace_settings.name = "Non-Color"
        nt.links.new(mp.outputs["Vector"], nor_tex.inputs["Vector"])

        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nmap.inputs["Strength"].default_value = float(cfg.get("normal_strength", 0.55))
        nt.links.new(nor_tex.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        _log_line(log_path, "桌面材质已绑定 Poly Haven 深胡桃木 PBR。")
    else:
        wave = nt.nodes.new("ShaderNodeTexWave")
        wave.wave_type = "BANDS"
        wave.bands_direction = "X"
        wave.inputs["Scale"].default_value = 8.5
        wave.inputs["Distortion"].default_value = 5.5
        wave.inputs["Detail"].default_value = 6.0
        nt.links.new(mp.outputs["Vector"], wave.inputs["Vector"])

        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 22.0
        noise.inputs["Detail"].default_value = 8.0
        nt.links.new(mp.outputs["Vector"], noise.inputs["Vector"])

        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.15
        ramp.color_ramp.elements[0].color = (0.025, 0.014, 0.008, 1.0)
        ramp.color_ramp.elements[1].position = 0.85
        ramp.color_ramp.elements[1].color = (0.095, 0.052, 0.030, 1.0)
        nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["To Min"].default_value = float(cfg.get("roughness_min", 0.18))
        mr.inputs["To Max"].default_value = float(cfg.get("roughness_max", 0.36))
        nt.links.new(noise.outputs["Fac"], mr.inputs["Value"])
        nt.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.09
        nt.links.new(wave.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        _log_line(log_path, "桌面材质已启用程序化深胡桃木回退。")

    desk.data.materials.append(mat)
    return desk


def _build_back_wall(cfg: Dict[str, Any], pbr_maps: Optional[Dict[str, Path]], log_path: Path) -> Any:
    import bpy

    wy = float(cfg["y_m"])
    ww = float(cfg["width_m"])
    wh = float(cfg["height_m"])

    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0.0, wy, wh * 0.5 - 0.04))
    wall = bpy.context.active_object
    wall.name = "V3_BackWall"
    wall.scale = (ww, wh, 1.0)
    wall.rotation_euler = (math.pi * 0.5, 0.0, 0.0)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)

    # 细微踢脚线增加建筑真实比例
    bb_h = float(cfg.get("baseboard_height_m", 0.055))
    bb_d = float(cfg.get("baseboard_depth_m", 0.016))
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, wy - bb_d * 0.5, bb_h * 0.5))
    bb = bpy.context.active_object
    bb.name = "V3_WallBaseboard"
    bb.scale = (ww, bb_d, bb_h)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bb_mat = bpy.data.materials.new("V3_BaseboardMat")
    bb_nt = _ensure_mat_nodes(bb_mat)
    bb_bsdf = next(n for n in bb_nt.nodes if n.type == "BSDF_PRINCIPLED")
    bb_bsdf.inputs["Base Color"].default_value = (0.045, 0.036, 0.030, 1.0)
    bb_bsdf.inputs["Roughness"].default_value = 0.48
    bb.data.materials.append(bb_mat)

    mat = bpy.data.materials.new("V3_PlasterWallMat")
    nt = _ensure_mat_nodes(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    uv_scale = float(cfg.get("uv_scale", 2.2))
    mp.inputs["Scale"].default_value = (uv_scale, uv_scale, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    tint = cfg.get("tint_rgb", [0.98, 0.96, 0.93])
    if pbr_maps is not None:
        diff_tex = nt.nodes.new("ShaderNodeTexImage")
        diff_tex.image = bpy.data.images.load(str(pbr_maps["Diffuse"]), check_existing=True)
        diff_tex.image.colorspace_settings.name = "sRGB"
        nt.links.new(mp.outputs["Vector"], diff_tex.inputs["Vector"])

        hsv = nt.nodes.new("ShaderNodeHueSaturation")
        hsv.inputs["Saturation"].default_value = float(cfg.get("albedo_saturation", 0.85))
        hsv.inputs["Value"].default_value = float(cfg.get("albedo_value", 0.22))
        nt.links.new(diff_tex.outputs["Color"], hsv.inputs["Color"])

        mul = nt.nodes.new("ShaderNodeMix")
        mul.data_type = "RGBA"
        mul.blend_type = "MULTIPLY"
        mul.inputs[0].default_value = 1.0
        nt.links.new(hsv.outputs["Color"], mul.inputs[6])
        mul.inputs[7].default_value = (float(tint[0]), float(tint[1]), float(tint[2]), 1.0)
        nt.links.new(mul.outputs[2], bsdf.inputs["Base Color"])

        rough_tex = nt.nodes.new("ShaderNodeTexImage")
        rough_tex.image = bpy.data.images.load(str(pbr_maps["Rough"]), check_existing=True)
        rough_tex.image.colorspace_settings.name = "Non-Color"
        nt.links.new(mp.outputs["Vector"], rough_tex.inputs["Vector"])

        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["To Min"].default_value = float(cfg.get("roughness_min", 0.72))
        mr.inputs["To Max"].default_value = float(cfg.get("roughness_max", 0.92))
        nt.links.new(rough_tex.outputs["Color"], mr.inputs["Value"])
        nt.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

        nor_tex = nt.nodes.new("ShaderNodeTexImage")
        nor_tex.image = bpy.data.images.load(str(pbr_maps["nor_gl"]), check_existing=True)
        nor_tex.image.colorspace_settings.name = "Non-Color"
        nt.links.new(mp.outputs["Vector"], nor_tex.inputs["Vector"])

        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nmap.inputs["Strength"].default_value = float(cfg.get("normal_strength", 0.42))
        nt.links.new(nor_tex.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        _log_line(log_path, "后墙材质已绑定 Poly Haven 微肌理墙面 PBR。")
    else:
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 14.0
        noise.inputs["Detail"].default_value = 8.0
        noise.inputs["Roughness"].default_value = 0.72
        nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])

        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.25
        ramp.color_ramp.elements[0].color = (0.068, 0.066, 0.064, 1.0)
        ramp.color_ramp.elements[1].position = 0.78
        ramp.color_ramp.elements[1].color = (0.115, 0.110, 0.105, 1.0)
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.85

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.10
        bump.inputs["Distance"].default_value = 0.002
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        _log_line(log_path, "后墙材质已启用程序化微水泥回退。")

    bsdf.inputs["Specular IOR Level"].default_value = 0.22
    wall.data.materials.append(mat)
    return wall


def _add_box(name: str, center: Tuple[float, float, float], size: Tuple[float, float, float], mat: Any, rot_x: float = 0.0) -> Any:
    import bpy

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=center)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = size
    if abs(rot_x) > 1e-6:
        obj.rotation_euler = (rot_x, 0.0, 0.0)
    obj.data.materials.append(mat)
    return obj


def _build_window_and_blinds(cfg: Dict[str, Any], log_path: Path) -> Dict[str, Any]:
    """在右侧建立真实物理窗墙、窗框与倾斜百叶窗叶片，用于投影自然斜向阳光条纹。"""
    import bpy

    wx = float(cfg["window_x_m"])
    cy = float(cfg["window_center_y_m"])
    cz = float(cfg["window_center_z_m"])
    oy = float(cfg["opening_width_y_m"])
    oz = float(cfg["opening_height_z_m"])
    ft = float(cfg.get("frame_thickness_m", 0.045))
    slat_w = float(cfg.get("slat_width_m", 0.042))
    slat_pitch = float(cfg.get("slat_pitch_m", 0.046))
    slat_tilt_deg = float(cfg.get("slat_tilt_deg", 24.0))
    slat_z_off = float(cfg.get("slat_z_offset_m", 0.014))
    slat_th = float(cfg.get("slat_thickness_m", 0.0022))

    # 窗墙与百叶材质
    wall_mat = bpy.data.materials.new("V3_WindowWallMat")
    w_bsdf = next(n for n in _ensure_mat_nodes(wall_mat).nodes if n.type == "BSDF_PRINCIPLED")
    wc = cfg.get("wall_color", [0.09, 0.085, 0.08])
    w_bsdf.inputs["Base Color"].default_value = (float(wc[0]), float(wc[1]), float(wc[2]), 1.0)
    w_bsdf.inputs["Roughness"].default_value = 0.85

    slat_mat = bpy.data.materials.new("V3_BlindSlatMat")
    s_bsdf = next(n for n in _ensure_mat_nodes(slat_mat).nodes if n.type == "BSDF_PRINCIPLED")
    sc = cfg.get("slat_color", [0.22, 0.20, 0.18])
    s_bsdf.inputs["Base Color"].default_value = (float(sc[0]), float(sc[1]), float(sc[2]), 1.0)
    s_bsdf.inputs["Roughness"].default_value = float(cfg.get("slat_roughness", 0.48))

    # 窗洞周围 4 块实墙挡板（防外部直射阳光绕开百叶）
    wall_th = 0.06
    y_lo, y_hi = cy - oy * 0.5, cy + oy * 0.5
    z_lo, z_hi = cz - oz * 0.5, cz + oz * 0.5
    _add_box("V3_WinWall_Front", (wx, y_lo - 0.50, 0.48), (wall_th, 1.00, 1.25), wall_mat)
    _add_box("V3_WinWall_Back", (wx, y_hi + 0.50, 0.48), (wall_th, 1.00, 1.25), wall_mat)
    _add_box("V3_WinWall_Top", (wx, cy, z_hi + 0.40), (wall_th, oy + 0.08, 0.80), wall_mat)
    _add_box("V3_WinWall_Bottom", (wx, cy, z_lo - 0.30), (wall_th, oy + 0.08, 0.60), wall_mat)

    # 窗框与中挺
    _add_box("V3_WinFrame_Top", (wx - 0.015, cy, z_hi - ft * 0.5), (0.05, oy, ft), slat_mat)
    _add_box("V3_WinFrame_Bottom", (wx - 0.015, cy, z_lo + ft * 0.5), (0.05, oy, ft), slat_mat)
    _add_box("V3_WinFrame_Front", (wx - 0.015, y_lo + ft * 0.5, cz), (0.05, ft, oz), slat_mat)
    _add_box("V3_WinFrame_Back", (wx - 0.015, y_hi - ft * 0.5, cz), (0.05, ft, oz), slat_mat)

    # 倾斜百叶叶片（绕 Y 轴倾斜，让平行阳光沿 X->-X 方向切成柔和条纹）
    slat_count = 0
    z_cur = z_lo + ft + slat_pitch * 0.5 + slat_z_off
    tilt_rad = math.radians(slat_tilt_deg)
    while z_cur < z_hi - ft * 0.6:
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(wx, cy, z_cur))
        slat = bpy.context.active_object
        slat.name = f"V3_BlindSlat_{slat_count:02d}"
        slat.scale = (slat_w, oy - ft * 1.4, slat_th)
        slat.rotation_euler = (0.0, tilt_rad, 0.0)
        slat.data.materials.append(slat_mat)
        slat_count += 1
        z_cur += slat_pitch

    _log_line(
        log_path,
        f"物理百叶窗已就绪: x={wx}m, opening={oy:.2f}x{oz:.2f}m, slats={slat_count}, tilt={slat_tilt_deg}deg, pitch={slat_pitch}m",
    )
    return {"window_x_m": wx, "slat_count": slat_count, "slat_tilt_deg": slat_tilt_deg, "slat_pitch_m": slat_pitch}


def _place_procedural_glass_tumbler(cfg: Dict[str, Any], log_path: Path) -> Dict[str, Any]:
    """构建双壁厚底透明玻璃水杯与水面弯液面（折射午后阳光形成真实散景光斑）。"""
    import bmesh
    import bpy

    rb = float(cfg.get("radius_bottom_m", 0.030))
    rt = float(cfg.get("radius_top_m", 0.036))
    h = float(cfg.get("height_m", 0.105))
    wt = float(cfg.get("wall_thickness_m", 0.0038))
    base_th = 0.011
    water_ratio = float(cfg.get("water_fill_ratio", 0.62))
    loc = cfg.get("location", [0.185, 0.165, 0.0])

    # 旋转轮廓生成双壁光滑杯体（严格底面 Z=0）
    profile = [
        (0.0, 0.0),
        (rb, 0.0),
        (rb + 0.001, 0.004),
        (rt, h - 0.002),
        (rt - wt * 0.25, h),
        (rt - wt * 0.75, h),
        (rt - wt, h - 0.002),
        (rb - wt + 0.0015, base_th + 0.004),
        (rb - wt - 0.002, base_th),
        (0.0, base_th),
    ]
    mesh = bpy.data.meshes.new("V3_GlassTumblerMesh")
    bm = bmesh.new()
    segs = 48
    rings = []
    for r, z in profile:
        if r <= 1e-6:
            v = bm.verts.new((0.0, 0.0, z))
            rings.append([v])
        else:
            ring = []
            for i in range(segs):
                a = 2.0 * math.pi * i / segs
                ring.append(bm.verts.new((r * math.cos(a), r * math.sin(a), z)))
            rings.append(ring)

    for k in range(len(rings) - 1):
        r0, r1 = rings[k], rings[k + 1]
        if len(r0) == 1 and len(r1) > 1:
            for i in range(segs):
                bm.faces.new((r0[0], r1[(i + 1) % segs], r1[i]))
        elif len(r0) > 1 and len(r1) == 1:
            for i in range(segs):
                bm.faces.new((r0[i], r0[(i + 1) % segs], r1[0]))
        elif len(r0) > 1 and len(r1) > 1:
            for i in range(segs):
                ni = (i + 1) % segs
                bm.faces.new((r0[i], r0[ni], r1[ni], r1[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()

    cup = bpy.data.objects.new("V3_GlassTumbler", mesh)
    cup.location = (float(loc[0]), float(loc[1]), float(loc[2]))
    bpy.context.scene.collection.objects.link(cup)

    gmat = bpy.data.materials.new("V3_ClearGlassMat")
    nt = _ensure_mat_nodes(gmat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.96, 0.99, 0.98, 1.0)
    bsdf.inputs["Roughness"].default_value = float(cfg.get("roughness", 0.02))
    bsdf.inputs["IOR"].default_value = float(cfg.get("ior", 1.51))
    bsdf.inputs["Transmission Weight"].default_value = 1.0
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    cup.data.materials.append(gmat)

    # 水体圆柱（略小于内壁 0.3mm 避免共面闪烁）
    water_h = base_th + (h - base_th) * water_ratio
    t_bot = base_th / h
    t_top = water_h / h
    r_wb = (rb - wt) + ((rt - wt) - (rb - wt)) * t_bot - 0.0003
    r_wt = (rb - wt) + ((rt - wt) - (rb - wt)) * t_top - 0.0003
    bpy.ops.mesh.primitive_cone_add(
        vertices=40,
        radius1=r_wb,
        radius2=r_wt,
        depth=water_h - base_th - 0.0004,
        location=(float(loc[0]), float(loc[1]), float(loc[2]) + (water_h + base_th) * 0.5),
    )
    water = bpy.context.active_object
    water.name = "V3_GlassWater"
    water.data.polygons.foreach_set("use_smooth", [True] * len(water.data.polygons))
    wmat = bpy.data.materials.new("V3_WaterMat")
    wnt = _ensure_mat_nodes(wmat)
    wnt.nodes.clear()
    wout = wnt.nodes.new("ShaderNodeOutputMaterial")
    wbsdf = wnt.nodes.new("ShaderNodeBsdfPrincipled")
    wbsdf.inputs["Base Color"].default_value = (0.94, 0.98, 1.0, 1.0)
    wbsdf.inputs["Roughness"].default_value = 0.01
    wbsdf.inputs["IOR"].default_value = 1.333
    wbsdf.inputs["Transmission Weight"].default_value = 1.0
    wnt.links.new(wbsdf.outputs["BSDF"], wout.inputs["Surface"])
    water.data.materials.append(wmat)

    _log_line(log_path, f"已摆放程序化厚壁玻璃水杯: loc={loc}, h={h}m, water_ratio={water_ratio}")
    return {"name": "glass_tumbler", "source": "procedural_glass_tumbler", "location": list(loc), "height_m": h}


def _place_procedural_book_stack(cfg: Dict[str, Any], log_path: Path) -> Dict[str, Any]:
    import bpy

    loc = cfg.get("location", [-0.30, 0.46, 0.0])
    rot_z = math.radians(float(cfg.get("rotation_z_deg", -14.0)))
    specs = [
        ("V3_Book_01", (0.21, 0.145, 0.030), (0.14, 0.09, 0.07), 0.0),
        ("V3_Book_02", (0.19, 0.135, 0.026), (0.09, 0.11, 0.13), 0.10),
    ]
    z_acc = float(loc[2])
    for name, (sx, sy, sz), col, dz_rot in specs:
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(float(loc[0]), float(loc[1]), z_acc + sz * 0.5))
        b = bpy.context.active_object
        b.name = name
        b.scale = (sx, sy, sz)
        b.rotation_euler = (0.0, 0.0, rot_z + dz_rot)
        bmat = bpy.data.materials.new(f"{name}Mat")
        bsdf = next(n for n in _ensure_mat_nodes(bmat).nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = (col[0], col[1], col[2], 1.0)
        bsdf.inputs["Roughness"].default_value = 0.78
        b.data.materials.append(bmat)
        z_acc += sz
    _log_line(log_path, f"已摆放程序化精装书本回退: loc={loc}")
    return {"name": "book_set", "source": "procedural_fallback", "location": list(loc)}


def _place_procedural_plant(cfg: Dict[str, Any], log_path: Path) -> Dict[str, Any]:
    import bpy

    loc = cfg.get("location", [-0.26, 0.26, 0.0])
    bpy.ops.mesh.primitive_cone_add(vertices=28, radius1=0.042, radius2=0.052, depth=0.088, location=(float(loc[0]), float(loc[1]), 0.044))
    pot = bpy.context.active_object
    pot.name = "V3_PlantPot"
    pmat = bpy.data.materials.new("V3_PotMat")
    pbsdf = next(n for n in _ensure_mat_nodes(pmat).nodes if n.type == "BSDF_PRINCIPLED")
    pbsdf.inputs["Base Color"].default_value = (0.28, 0.16, 0.11, 1.0)
    pbsdf.inputs["Roughness"].default_value = 0.76
    pot.data.materials.append(pmat)

    lmat = bpy.data.materials.new("V3_LeafMat")
    lbsdf = next(n for n in _ensure_mat_nodes(lmat).nodes if n.type == "BSDF_PRINCIPLED")
    lbsdf.inputs["Base Color"].default_value = (0.09, 0.22, 0.08, 1.0)
    lbsdf.inputs["Roughness"].default_value = 0.45
    for i in range(7):
        ang = i * (2.0 * math.pi / 7.0)
        bpy.ops.mesh.primitive_uv_sphere_add(
            radius=0.024,
            location=(float(loc[0]) + 0.024 * math.cos(ang), float(loc[1]) + 0.024 * math.sin(ang), 0.105 + (i % 2) * 0.014),
        )
        lf = bpy.context.active_object
        lf.scale = (1.3, 0.55, 0.35)
        lf.rotation_euler = (0.35, -0.25, ang)
        lf.data.materials.append(lmat)
    _log_line(log_path, f"已摆放程序化绿植回退: loc={loc}")
    return {"name": "potted_plant", "source": "procedural_fallback", "location": list(loc)}


def _place_gltf_prop(
    label: str,
    gltf_path: Path,
    target_height_m: float,
    location: Tuple[float, float, float],
    rotation_z_deg: float,
    log_path: Path,
) -> Dict[str, Any]:
    import bpy
    from mathutils import Vector

    before = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(gltf_path))
    new_objs = [o for o in bpy.context.scene.objects if o not in before]
    meshes = [o for o in new_objs if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"导入道具 {gltf_path.name} 后未检测到 MESH。")

    gmin = [float("inf"), float("inf"), float("inf")]
    gmax = [float("-inf"), float("-inf"), float("-inf")]
    for obj in meshes:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            for k in range(3):
                gmin[k] = min(gmin[k], float(wc[k]))
                gmax[k] = max(gmax[k], float(wc[k]))

    height = max(1e-6, gmax[2] - gmin[2])
    scale = float(target_height_m) / height
    cx = 0.5 * (gmin[0] + gmax[0])
    cy = 0.5 * (gmin[1] + gmax[1])
    min_z = gmin[2]

    pivot = bpy.data.objects.new(f"V3_Prop_{label}", None)
    bpy.context.scene.collection.objects.link(pivot)
    top = [o for o in new_objs if o.parent is None]
    for o in top:
        o.parent = pivot

    # 先按自身中心缩放并接地，再平移旋转到目标书桌位置
    rot_rad = math.radians(float(rotation_z_deg))
    cos_r, sin_r = math.cos(rot_rad), math.sin(rot_rad)
    ox = -cx * scale
    oy = -cy * scale
    rx = ox * cos_r - oy * sin_r
    ry = ox * sin_r + oy * cos_r
    pivot.scale = (scale, scale, scale)
    pivot.rotation_euler = (0.0, 0.0, rot_rad)
    pivot.location = Vector((float(location[0]) + rx, float(location[1]) + ry, float(location[2]) - min_z * scale))

    _log_line(
        log_path,
        f"已摆放 Poly Haven 扫描道具 [{label}]: file={gltf_path.name}, orig_h={height:.3f}m -> {target_height_m:.3f}m, loc={list(location)}",
    )
    return {
        "name": label,
        "source": f"polyhaven:{gltf_path.parent.name}",
        "location": list(location),
        "target_height_m": float(target_height_m),
        "mesh_count": len(meshes),
    }


def _build_props(drive_root: Path, props_cfg: Dict[str, Any], log_path: Path) -> List[Dict[str, Any]]:
    placed: List[Dict[str, Any]] = []
    for key in ("potted_plant", "book_set"):
        pcfg = props_cfg.get(key)
        if not isinstance(pcfg, dict):
            continue
        asset_id = str(pcfg.get("asset_id", "")).strip()
        res = str(pcfg.get("resolution", "1k"))
        gltf_path = _ensure_polyhaven_prop_gltf(drive_root, asset_id, res, log_path) if asset_id else None
        if gltf_path is not None:
            try:
                loc = tuple(float(v) for v in pcfg.get("location", [0.0, 0.3, 0.0]))
                placed.append(
                    _place_gltf_prop(
                        key,
                        gltf_path,
                        float(pcfg.get("target_height_m", 0.16)),
                        (loc[0], loc[1], loc[2]),
                        float(pcfg.get("rotation_z_deg", 0.0)),
                        log_path,
                    )
                )
                continue
            except Exception as exc:
                _log_line(log_path, f"WARN: 导入道具 {asset_id} 失败，启用程序化回退: {exc}")
        if key == "potted_plant":
            placed.append(_place_procedural_plant(pcfg, log_path))
        else:
            placed.append(_place_procedural_book_stack(pcfg, log_path))

    glass_cfg = props_cfg.get("glass_tumbler")
    if isinstance(glass_cfg, dict):
        placed.append(_place_procedural_glass_tumbler(glass_cfg, log_path))
    return placed


def _build_atmosphere_volume(cfg: Dict[str, Any], log_path: Path) -> Optional[Dict[str, Any]]:
    if not cfg.get("enabled", True):
        return None
    import bpy

    x0, x1 = float(cfg["x_min_m"]), float(cfg["x_max_m"])
    y0, y1 = float(cfg["y_min_m"]), float(cfg["y_max_m"])
    z0, z1 = float(cfg["z_min_m"]), float(cfg["z_max_m"])
    cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
    sx, sy, sz = x1 - x0, y1 - y0, z1 - z0

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(cx, cy, cz))
    box = bpy.context.active_object
    box.name = "V3_AtmosphereVolume"
    box.scale = (sx, sy, sz)
    box.display_type = "WIRE"

    vmat = bpy.data.materials.new("V3_DustVolumeMat")
    nt = _ensure_mat_nodes(vmat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    vol = nt.nodes.new("ShaderNodeVolumePrincipled")
    c = cfg.get("color", [1.0, 0.94, 0.85])
    vol.inputs["Color"].default_value = (float(c[0]), float(c[1]), float(c[2]), 1.0)
    vol.inputs["Density"].default_value = float(cfg.get("volume_density", 0.0055))
    vol.inputs["Anisotropy"].default_value = float(cfg.get("anisotropy", 0.65))
    nt.links.new(vol.outputs["Volume"], out.inputs["Volume"])
    box.data.materials.append(vmat)

    info = {
        "density": float(cfg.get("volume_density", 0.0055)),
        "anisotropy": float(cfg.get("anisotropy", 0.65)),
        "bounds_y": [y0, y1],
    }
    _log_line(log_path, f"限域空气微尘雾盒已创建: {json.dumps(info, ensure_ascii=False)}")
    return info


def _add_area_light(
    name: str,
    location: Tuple[float, float, float],
    target: Tuple[float, float, float],
    energy: float,
    color: Tuple[float, float, float],
    size_x: float,
    size_y: float,
    spread_deg: float,
) -> Any:
    import bpy
    from mathutils import Vector

    ldata = bpy.data.lights.new(name=name, type="AREA")
    ldata.shape = "RECTANGLE"
    ldata.size = float(size_x)
    ldata.size_y = float(size_y)
    ldata.energy = float(energy)
    ldata.color = (float(color[0]), float(color[1]), float(color[2]))
    if hasattr(ldata, "spread"):
        ldata.spread = math.radians(float(spread_deg))
    lobj = bpy.data.objects.new(name, ldata)
    lobj.location = Vector(location)
    lobj.rotation_euler = (Vector(target) - lobj.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(lobj)
    return lobj


def _setup_lighting(scene: Any, cfg: Dict[str, Any], log_path: Path) -> Dict[str, Any]:
    import bpy
    from mathutils import Vector

    world = bpy.data.worlds.new("V3_IndoorWorld")
    scene.world = world
    nt = _ensure_mat_nodes(world)
    nt.nodes.clear()
    bg = nt.nodes.new("ShaderNodeBackground")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    wc = cfg.get("world_color", [0.025, 0.032, 0.046])
    bg.inputs["Color"].default_value = (float(wc[0]), float(wc[1]), float(wc[2]), 1.0)
    bg.inputs["Strength"].default_value = float(cfg.get("world_strength", 0.18))
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    sun_cfg = cfg["sun"]
    el = math.radians(float(sun_cfg.get("elevation_deg", 24.0)))
    az = math.radians(float(sun_cfg.get("azimuth_deg", 66.0)))
    # 指向太阳来源的方向向量（az=66° 时来自 +X 略偏 -Y 前右方向，穿过百叶窗投射到后墙与左前桌面）
    to_sun = Vector((math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el)))
    sun_dir = (-to_sun).normalized()

    sdata = bpy.data.lights.new(name="V3_AfternoonSun", type="SUN")
    sdata.energy = float(sun_cfg.get("energy", 3.1))
    sdata.angle = math.radians(float(sun_cfg.get("angle_deg", 1.6)))
    if hasattr(sdata, "use_temperature"):
        sdata.use_temperature = True
        sdata.temperature = float(sun_cfg.get("temperature_k", 4800.0))
        sdata.color = (1.0, 1.0, 1.0)
    else:
        sdata.color = (1.0, 0.90, 0.78)
    sobj = bpy.data.objects.new("V3_AfternoonSun", sdata)
    sobj.location = to_sun * 2.0
    sobj.rotation_euler = sun_dir.to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(sobj)

    sky = cfg["window_sky_area"]
    _add_area_light(
        "V3_WindowSkyFill",
        tuple(sky["location"]),
        tuple(sky["target"]),
        float(sky["energy"]),
        tuple(sky["color"]),
        float(sky["size_x"]),
        float(sky["size_y"]),
        float(sky["spread_deg"]),
    )

    bounce = cfg["room_bounce_area"]
    _add_area_light(
        "V3_RoomBounceFill",
        tuple(bounce["location"]),
        tuple(bounce["target"]),
        float(bounce["energy"]),
        tuple(bounce["color"]),
        float(bounce["size_x"]),
        float(bounce["size_y"]),
        float(bounce["spread_deg"]),
    )

    info = {
        "sun_temperature_k": float(sun_cfg.get("temperature_k", 4800.0)),
        "sun_angle_deg": float(sun_cfg.get("angle_deg", 1.6)),
        "sun_energy": float(sun_cfg.get("energy", 3.1)),
        "sun_elevation_deg": float(sun_cfg.get("elevation_deg", 24.0)),
        "sun_azimuth_deg": float(sun_cfg.get("azimuth_deg", 66.0)),
        "window_sky_energy": float(sky["energy"]),
        "room_bounce_energy": float(bounce["energy"]),
    }
    _log_line(log_path, f"午后百叶窗光影已配置: {json.dumps(info, ensure_ascii=False)}")
    return info


def _setup_blender53_compositor(scene: Any, cfg: Dict[str, Any], res_x: int, res_y: int, log_path: Path) -> None:
    if not cfg.get("enabled", True):
        scene.render.use_compositing = False
        return
    import bpy

    scene.render.use_compositing = True
    if hasattr(scene.render, "compositor_device"):
        scene.render.compositor_device = "CPU"
    old_ng = getattr(scene, "compositing_node_group", None)
    if old_ng is not None:
        scene.compositing_node_group = None
        if old_ng.users == 0:
            bpy.data.node_groups.remove(old_ng)

    ng = bpy.data.node_groups.new(f"V3Compositor_{res_x}x{res_y}", "CompositorNodeTree")
    scene.compositing_node_group = ng
    ng.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")

    rl = ng.nodes.new("CompositorNodeRLayers")
    glare = ng.nodes.new("CompositorNodeGlare")
    glare.inputs[1].default_value = "Fog Glow"
    glare.inputs[2].default_value = "High"
    glare.inputs[3].default_value = float(cfg.get("glare_threshold", 2.40))
    glare.inputs[7].default_value = float(cfg.get("glare_strength", 0.10))
    glare.inputs[10].default_value = float(cfg.get("glare_size", 0.50))

    cb = ng.nodes.new("CompositorNodeColorBalance")
    cb.inputs[1].default_value = float(cfg.get("color_balance_factor", 0.35))
    cb.inputs[2].default_value = "Lift/Gamma/Gain"
    lift = cfg.get("lift", [0.985, 0.992, 1.010])
    gamma = cfg.get("gamma", [1.0, 1.0, 1.0])
    gain = cfg.get("gain", [1.018, 1.004, 0.982])
    cb.inputs[4].default_value = (float(lift[0]), float(lift[1]), float(lift[2]), 1.0)
    cb.inputs[6].default_value = (float(gamma[0]), float(gamma[1]), float(gamma[2]), 1.0)
    cb.inputs[8].default_value = (float(gain[0]), float(gain[1]), float(gain[2]), 1.0)

    emask = ng.nodes.new("CompositorNodeEllipseMask")
    emask.inputs[3].default_value = (0.5, 0.5)
    emask.inputs[4].default_value = (0.95, 0.95)

    blur = ng.nodes.new("CompositorNodeBlur")
    blur.inputs[1].default_value = (float(res_x) * 0.22, float(res_y) * 0.22)
    blur.inputs[2].default_value = "Gaussian"

    mix = ng.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = float(cfg.get("vignette_strength", 0.12))

    out = ng.nodes.new("NodeGroupOutput")

    ng.links.new(rl.outputs["Image"], glare.inputs[0])
    ng.links.new(glare.outputs["Image"], cb.inputs[0])
    ng.links.new(emask.outputs["Mask"], blur.inputs[0])
    ng.links.new(cb.outputs["Image"], mix.inputs[6])
    ng.links.new(blur.outputs["Image"], mix.inputs[7])
    ng.links.new(mix.outputs[2], out.inputs[0])
    _log_line(log_path, f"Blender 5.3 Compositor 已配置 ({res_x}x{res_y})。")


def _configure_cycles(scene: Any, render_cfg: Dict[str, Any], samples: int, allow_cpu: bool) -> Dict[str, Any]:
    import bpy

    scene.render.engine = "CYCLES"
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15

    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = float(render_cfg.get("adaptive_threshold", 0.015))
    scene.cycles.max_bounces = max(8, int(render_cfg.get("max_bounces", 12)))
    scene.cycles.diffuse_bounces = int(render_cfg.get("diffuse_bounces", 4))
    scene.cycles.glossy_bounces = int(render_cfg.get("glossy_bounces", 6))
    scene.cycles.transmission_bounces = max(8, int(render_cfg.get("transmission_bounces", 10)))
    scene.cycles.volume_bounces = int(render_cfg.get("volume_bounces", 2))
    scene.cycles.transparent_max_bounces = int(render_cfg.get("transparent_max_bounces", 8))
    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass

    scene.view_settings.view_transform = str(render_cfg.get("view_transform", "AgX"))
    look = str(render_cfg.get("look", "AgX - Medium High Contrast"))
    try:
        scene.view_settings.look = look
    except Exception:
        scene.view_settings.look = "None"
    scene.view_settings.exposure = float(render_cfg.get("exposure", -0.15))
    scene.view_settings.gamma = float(render_cfg.get("gamma", 1.0))

    cycles_addon = bpy.context.preferences.addons.get("cycles")
    if cycles_addon is None:
        try:
            bpy.ops.preferences.addon_enable(module="cycles")
            cycles_addon = bpy.context.preferences.addons.get("cycles")
        except Exception:
            cycles_addon = None

    backend: Optional[str] = None
    gpus: List[str] = []
    if cycles_addon is not None:
        prefs = cycles_addon.preferences
        for candidate in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = candidate
                prefs.refresh_devices()
            except Exception:
                continue
            matched = [d.name for d in prefs.devices if d.type == candidate]
            for d in prefs.devices:
                d.use = (d.type == candidate)
            if matched:
                backend = candidate
                gpus = matched
                break

    if backend is not None:
        scene.cycles.device = "GPU"
        dev_info: Dict[str, Any] = {"device": "GPU", "backend": backend, "gpus": gpus}
    elif allow_cpu:
        scene.cycles.device = "CPU"
        if cycles_addon is not None:
            try:
                cycles_addon.preferences.compute_device_type = "NONE"
            except Exception:
                pass
        dev_info = {"device": "CPU", "backend": "CPU", "gpus": []}
    else:
        raise RuntimeError("未检测到 Cycles GPU（OPTIX/CUDA），请切换 Colab GPU 运行时或传 --allow-cpu。")

    dev_info.update(
        {
            "samples": int(samples),
            "max_bounces": int(scene.cycles.max_bounces),
            "transmission_bounces": int(scene.cycles.transmission_bounces),
            "view_transform": scene.view_settings.view_transform,
            "look": scene.view_settings.look,
            "exposure": float(scene.view_settings.exposure),
        }
    )
    return dev_info


def _create_camera(scene: Any, name: str, cam_cfg: Dict[str, Any]) -> Any:
    import bpy
    from mathutils import Vector

    cdata = bpy.data.cameras.new(name)
    cdata.lens = float(cam_cfg["lens_mm"])
    cdata.sensor_width = 36.0
    cdata.sensor_fit = "AUTO"
    cdata.clip_start = 0.01
    cdata.clip_end = 25.0

    focus_empty = bpy.data.objects.new(f"{name}_Focus", None)
    focus_empty.location = Vector(tuple(float(v) for v in cam_cfg["focus"]))
    scene.collection.objects.link(focus_empty)

    cdata.dof.use_dof = True
    cdata.dof.focus_object = focus_empty
    cdata.dof.aperture_fstop = float(cam_cfg["fstop"])
    cdata.dof.aperture_blades = int(cam_cfg.get("aperture_blades", 7))

    cobj = bpy.data.objects.new(name, cdata)
    cobj.location = Vector(tuple(float(v) for v in cam_cfg["location"]))
    target = Vector(tuple(float(v) for v in cam_cfg["target"]))
    cobj.rotation_euler = (target - cobj.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cobj)
    return cobj


def _load_png_raw_rgb_u8(png_path: Path) -> Any:
    """用 Blender 原生图像加载器读取 PNG 原始 0..255 sRGB uint8 数组（shape=(H,W,3), top-to-bottom）。"""
    import bpy
    import numpy as np

    img = bpy.data.images.load(str(png_path), check_existing=False)
    try:
        # 设为 Non-Color 防止像素读回时做二次线性化
        img.colorspace_settings.name = "Non-Color"
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = buf.reshape(h, w, 4)[::-1, :, :3]
        return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
    finally:
        bpy.data.images.remove(img)


def compute_highlight_metrics(rgb_u8: Any) -> Dict[str, Any]:
    """统计纯白过曝（>250）像素占比与亮度分布。"""
    import numpy as np

    arr = np.asarray(rgb_u8, dtype=np.float32)
    max_ch = np.max(arr, axis=2)
    luma = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
    pct_max_gt_250 = float(np.mean(max_ch > 250.0) * 100.0)
    pct_luma_gt_250 = float(np.mean(luma > 250.0) * 100.0)
    pct_black_lt_5 = float(np.mean(max_ch < 5.0) * 100.0)
    return {
        "pct_max_gt_250": round(pct_max_gt_250, 3),
        "pct_luma_gt_250": round(pct_luma_gt_250, 3),
        "pct_black_lt_5": round(pct_black_lt_5, 3),
        "mean_luma": round(float(np.mean(luma)), 2),
        "p99_max": round(float(np.percentile(max_ch, 99)), 2),
    }


def _draw_text_u8(canvas: Any, text: str, x0: int, y0: int, scale: int, color: Tuple[int, int, int]) -> None:
    h, w = canvas.shape[0], canvas.shape[1]
    cx = x0
    for ch in text.upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for ry, row in enumerate(glyph):
            for rx, bit in enumerate(row):
                if bit == "1":
                    py0 = y0 + ry * scale
                    px0 = cx + rx * scale
                    py1 = min(h, py0 + scale)
                    px1 = min(w, px0 + scale)
                    if py0 >= 0 and px0 >= 0 and py0 < h and px0 < w:
                        canvas[py0:py1, px0:px1, 0] = color[0]
                        canvas[py0:py1, px0:px1, 1] = color[1]
                        canvas[py0:py1, px0:px1, 2] = color[2]
        cx += 6 * scale


def _save_jpeg_via_blender(rgb_u8_topdown: Any, out_path: Path, quality: int = 85) -> None:
    import bpy
    import numpy as np

    h, w = rgb_u8_topdown.shape[0], rgb_u8_topdown.shape[1]
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[:, :, :3] = rgb_u8_topdown[::-1, :, :].astype(np.float32) / 255.0
    img = bpy.data.images.new("V3_PreviewGrid", width=w, height=h, alpha=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(rgba.ravel())
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.filepath_raw = str(out_path)
        img.file_format = "JPEG"
        # 用独立 scene render settings 保证 JPEG 压缩质量生效且不受 AgX 二次影调映射影响
        prev_vt = bpy.context.scene.view_settings.view_transform
        prev_look = bpy.context.scene.view_settings.look
        prev_exp = bpy.context.scene.view_settings.exposure
        prev_fmt = bpy.context.scene.render.image_settings.file_format
        prev_q = bpy.context.scene.render.image_settings.quality
        try:
            bpy.context.scene.view_settings.view_transform = "Raw"
            bpy.context.scene.view_settings.look = "None"
            bpy.context.scene.view_settings.exposure = 0.0
            bpy.context.scene.render.image_settings.file_format = "JPEG"
            bpy.context.scene.render.image_settings.quality = int(quality)
            img.save_render(str(out_path), scene=bpy.context.scene)
        finally:
            bpy.context.scene.view_settings.view_transform = prev_vt
            bpy.context.scene.view_settings.look = prev_look
            bpy.context.scene.view_settings.exposure = prev_exp
            bpy.context.scene.render.image_settings.file_format = prev_fmt
            bpy.context.scene.render.image_settings.quality = prev_q
    finally:
        bpy.data.images.remove(img)


def _compose_draft_grid(
    panels: List[Tuple[str, Any, Dict[str, Any]]],
    out_path: Path,
    jpeg_quality: int = 85,
) -> Tuple[int, int]:
    """将双机位草图拼为单张带指标标题栏的 JPEG（零 PIL）。"""
    import numpy as np

    pad = 24
    header_h = 46
    target_h = max(arr.shape[0] for _, arr, _ in panels)
    total_w = pad + sum(arr.shape[1] + pad for _, arr, _ in panels)
    total_h = header_h + target_h + pad
    canvas = np.full((total_h, total_w, 3), 26, dtype=np.uint8)

    x_cur = pad
    for label, arr, metrics in panels:
        ph, pw = arr.shape[0], arr.shape[1]
        y_img = header_h + (target_h - ph) // 2
        canvas[y_img : y_img + ph, x_cur : x_cur + pw, :] = arr
        caption = f"{label} | >250:{metrics['pct_max_gt_250']:.2f}% LUMA:{metrics['mean_luma']:.0f}"
        _draw_text_u8(canvas, caption, x_cur, 14, scale=2, color=(235, 224, 205))
        x_cur += pw + pad

    _save_jpeg_via_blender(canvas, out_path, quality=jpeg_quality)
    return int(total_w), int(total_h)


def _scale_resolution(res_x: int, res_y: int, max_dim: int) -> Tuple[int, int]:
    m = max(res_x, res_y)
    if m <= max_dim:
        return int(res_x), int(res_y)
    ratio = float(max_dim) / float(m)
    nx = max(64, int(round((res_x * ratio) / 2.0)) * 2)
    ny = max(64, int(round((res_y * ratio) / 2.0)) * 2)
    return nx, ny


def _save_packed_blend(scene: Any, active_cam: Any, out_path: Path, log_path: Path) -> Dict[str, Any]:
    """打包全部贴图/HDR/PBR 为自包含压缩 .blend，供用户在本地 Blender 5.3 中实时旋转预览与二次精调。"""
    import bpy

    if active_cam is not None:
        scene.camera = active_cam
    scene.frame_set(1)
    # 设为默认 JPEG/PNG 静帧格式，方便用户在 Blender 里直接 F12 预览
    scene.render.image_settings.file_format = "PNG"
    bpy.ops.file.pack_all()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_path), compress=True)
    size_bytes = int(out_path.stat().st_size)
    size_mb = round(size_bytes / (1024.0 * 1024.0), 3)
    _log_line(log_path, f"已导出自包含压缩场景工程: {out_path.name} ({size_mb:.2f} MB)")
    return {"output_name": out_path.name, "output_path": f"05_renders_qc/{out_path.name}", "size_bytes": size_bytes, "size_mb": size_mb}


def _set_action_interpolation_linear(anim_obj: Any) -> None:
    ad = getattr(anim_obj, "animation_data", None)
    action = getattr(ad, "action", None) if ad is not None else None
    if action is None:
        return
    try:
        # 兼容 Blender 4.x/5.x legacy fcurves
        if hasattr(action, "fcurves"):
            for fc in action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
            return
        # 兼容 Blender 5.x slotted action layers/strips/channelbags
        for layer in getattr(action, "layers", []):
            for strip in getattr(layer, "strips", []):
                for cbag in getattr(strip, "channelbags", []):
                    for fc in getattr(cbag, "fcurves", []):
                        for kp in fc.keyframe_points:
                            kp.interpolation = "LINEAR"
    except Exception:
        pass


def _render_showcase_video(
    scene: Any,
    fig_meshes: List[Any],
    hero_cam: Optional[Any],
    hero_cam_cfg: Dict[str, Any],
    video_cfg: Dict[str, Any],
    comp_cfg: Dict[str, Any],
    out_path: Path,
    mode: str,
    frames: int,
    samples: int,
    res_x: int,
    res_y: int,
    log_path: Path,
) -> Dict[str, Any]:
    """使用 Blender 5.3 内置 FFMPEG (MPEG4 / H264) 渲染展示短视频（零外部 ffmpeg 依赖）。"""
    import bpy
    from mathutils import Vector

    fps = int(video_cfg.get("fps", 24))
    frames = max(2, int(frames))
    scene.frame_start = 1
    scene.frame_end = frames
    scene.render.fps = fps
    scene.render.fps_base = 1.0
    scene.render.resolution_x = int(res_x)
    scene.render.resolution_y = int(res_y)
    scene.cycles.samples = int(samples)
    _setup_blender53_compositor(scene, comp_cfg, int(res_x), int(res_y), log_path)

    if mode == "turntable_360":
        pivot = bpy.data.objects.new("V3_TurntablePivot", None)
        pivot.location = Vector((0.0, 0.0, 0.0))
        scene.collection.objects.link(pivot)
        fig_set = set(fig_meshes)
        roots = []
        for obj in fig_meshes:
            cur = obj
            while cur.parent is not None and (cur.parent in fig_set or cur.parent.name.startswith("V3_FigurineNormRoot")):
                cur = cur.parent
            if cur not in roots and cur != pivot:
                roots.append(cur)
        for r in roots:
            if r.parent is None:
                r.parent = pivot
        pivot.rotation_euler = (0.0, 0.0, 0.0)
        pivot.keyframe_insert(data_path="rotation_euler", frame=1)
        end_angle = 2.0 * math.pi * float(frames - 1) / float(frames)
        pivot.rotation_euler = (0.0, 0.0, end_angle)
        pivot.keyframe_insert(data_path="rotation_euler", frame=frames)
        _set_action_interpolation_linear(pivot)
        scene.camera = hero_cam if hero_cam is not None else _create_camera(scene, "V3_VideoHeroCam", hero_cam_cfg)
    else:
        target = Vector(tuple(float(v) for v in video_cfg.get("target", [0.0, 0.01, 0.116])))
        focus = Vector(tuple(float(v) for v in video_cfg.get("focus", [0.0, -0.016, 0.181])))
        cdata = bpy.data.cameras.new("V3_VideoArcCam")
        cdata.lens = float(video_cfg.get("lens_mm", 85.0))
        cdata.sensor_width = 36.0
        cdata.sensor_fit = "AUTO"
        cdata.clip_start = 0.01
        cdata.clip_end = 25.0
        focus_empty = bpy.data.objects.new("V3_VideoFocus", None)
        focus_empty.location = focus
        scene.collection.objects.link(focus_empty)
        cdata.dof.use_dof = True
        cdata.dof.focus_object = focus_empty
        cdata.dof.aperture_fstop = float(video_cfg.get("fstop", 2.2))
        cdata.dof.aperture_blades = int(video_cfg.get("aperture_blades", 7))
        vcam = bpy.data.objects.new("V3_VideoArcCam", cdata)
        scene.collection.objects.link(vcam)

        az0 = float(video_cfg.get("arc_start_az_deg", -24.0))
        az1 = float(video_cfg.get("arc_end_az_deg", 36.0))
        r0 = float(video_cfg.get("arc_radius_m", 0.71))
        z0 = float(video_cfg.get("arc_z_start_m", 0.125))
        z1 = float(video_cfg.get("arc_z_end_m", 0.112))
        dolly_end = float(video_cfg.get("arc_dolly_scale_end", 0.92))

        for fr in range(1, frames + 1):
            t_lin = float(fr - 1) / float(frames - 1)
            # 平滑余弦缓入缓出
            t = 0.5 - 0.5 * math.cos(math.pi * t_lin)
            az = math.radians(az0 + (az1 - az0) * t)
            rad = r0 * (1.0 + (dolly_end - 1.0) * t)
            z = z0 + (z1 - z0) * t
            pos = Vector((rad * math.sin(az), -rad * math.cos(az), z))
            vcam.location = pos
            vcam.rotation_euler = (target - pos).to_track_quat("-Z", "Y").to_euler()
            vcam.keyframe_insert(data_path="location", frame=fr)
            vcam.keyframe_insert(data_path="rotation_euler", frame=fr)
        scene.camera = vcam

    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "VIDEO"
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    scene.render.ffmpeg.ffmpeg_preset = "GOOD"
    scene.render.ffmpeg.audio_codec = "NONE"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(out_path)
    t_vid = time.monotonic()
    bpy.ops.render.render(animation=True)
    vid_sec = round(time.monotonic() - t_vid, 3)

    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError(f"视频渲染输出为空: {out_path}")
    size_bytes = int(out_path.stat().st_size)
    size_mb = round(size_bytes / (1024.0 * 1024.0), 3)
    _log_line(
        log_path,
        f"视频渲染完成 [{mode}]: {out_path.name} {res_x}x{res_y} {frames}f@{fps}fps "
        f"{samples}spp ({size_mb:.2f} MB, {vid_sec}s)",
    )
    return {
        "output_name": out_path.name,
        "output_path": f"05_renders_qc/{out_path.name}",
        "mode": mode,
        "resolution": [int(res_x), int(res_y)],
        "fps": fps,
        "frames": frames,
        "duration_sec": round(float(frames) / float(fps), 2),
        "samples": int(samples),
        "size_bytes": size_bytes,
        "size_mb": size_mb,
        "elapsed_sec": vid_sec,
    }


def run_v3_scene(args: argparse.Namespace) -> Dict[str, Any]:
    import bpy

    root = resolve_drive_root(args.drive_root)
    ensure_shared_dirs(root)
    ensure_project_dirs(root, args.project)
    paths = get_v2_paths(root, args.project)

    check_circuit_breaker(paths["stage_state"], STAGE_NAME)

    presets_all = load_yaml_standalone(Path(args.presets_file))
    presets_map = presets_all.get("presets", {})
    if args.preset not in presets_map:
        raise KeyError(f"未找到实景预设 {args.preset!r}，可选: {sorted(presets_map.keys())}")
    preset_cfg = presets_map[args.preset]
    mat_lib = load_material_library(Path(args.material_lib))

    proj_cfg = load_yaml_standalone(paths["project_yaml"]) if paths["project_yaml"].is_file() else {}
    target_height_m = float(proj_cfg.get("target_height_m", 0.23))

    want_video = bool(args.video or args.video_only)
    want_stills = not bool(args.video_only)
    want_blend = bool(args.save_blend)

    scratchpad = LocalScratchpad(project_id=args.project, drive_root=root, work_root=args.work_root)
    local_log = scratchpad.local_path("logs/v3_scene_builder.log")
    local_qc_dir = scratchpad.local_path("05_renders_qc")
    local_log.parent.mkdir(parents=True, exist_ok=True)
    local_qc_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    try:
        _log_line(
            local_log,
            f"开始 v3_scene_builder | blender={bpy.app.version_string} | project={args.project} "
            f"| preset={args.preset} | draft={args.draft} | stills={want_stills} | video={want_video} "
            f"| save_blend={want_blend} | cams={args.cams}",
        )

        # 只读暂存输入资产（绝不写入 03_generated 或 04_blender）
        fallback_rel = "04_blender/prop_final.glb"
        parts_rel = str(args.parts_glb)
        scratchpad.stage_in([fallback_rel], required=True)
        scratchpad.stage_in([parts_rel], required=False)

        # 缓存 Poly Haven PBR（先在项目外共享库准备好）
        desk_cfg = preset_cfg["desk"]
        wall_cfg = preset_cfg["wall"]
        desk_pbr = _ensure_polyhaven_pbr(root, str(desk_cfg["pbr_id"]), str(desk_cfg.get("pbr_resolution", "2k")), local_log)
        wall_pbr = _ensure_polyhaven_pbr(root, str(wall_cfg["pbr_id"]), str(wall_cfg.get("pbr_resolution", "2k")), local_log)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene

        # 1) 优先检测拆分模型并回退只读 prop_final.glb
        def log_fn(msg: str) -> None:
            _log_line(local_log, msg)

        fig_meshes, load_report = inspect_and_load_figurine(
            project_root=scratchpad.local_root,
            target_height_m=target_height_m,
            parts_rel_path=parts_rel,
            fallback_rel_path=fallback_rel,
            log_fn=log_fn,
        )

        # 2) 应用 V3 混合式物理材质精修（Object 空间防转台滑动）
        lookdev_report = apply_hybrid_lookdev(fig_meshes, mat_lib, log_fn=log_fn)

        # 3) 搭建实景书桌、微肌理墙面、物理百叶窗、扫描道具与限域空气微尘雾盒
        _build_desk(desk_cfg, desk_pbr, local_log)
        _build_back_wall(wall_cfg, wall_pbr, local_log)
        blinds_info = _build_window_and_blinds(preset_cfg["blinds"], local_log)
        props_info = _build_props(root, preset_cfg.get("props", {}), local_log)
        volume_info = _build_atmosphere_volume(preset_cfg.get("atmosphere", {}), local_log)
        light_info = _setup_lighting(scene, preset_cfg["lighting"], local_log)

        render_cfg = preset_cfg["render"]
        samples = int(args.samples) if args.samples is not None else int(
            render_cfg["samples_draft"] if args.draft else render_cfg["samples_final"]
        )
        dev_info = _configure_cycles(scene, render_cfg, samples=samples, allow_cpu=bool(args.allow_cpu))

        cam_keys = [c.strip() for c in str(args.cams).split(",") if c.strip()]
        cams_cfg = preset_cfg["cameras"]
        for ck in cam_keys:
            if ck not in cams_cfg:
                raise KeyError(f"预设 {args.preset} 不存在机位 {ck!r}，可选: {sorted(cams_cfg.keys())}")

        draft_max_dim = int(render_cfg.get("draft_max_dim", 640))
        max_white_pct = float(render_cfg.get("highlight_threshold_250_max_pct", 2.0))
        comp_cfg = preset_cfg.get("compositor", {})

        render_records: Dict[str, Any] = {}
        draft_panels: List[Tuple[str, Any, Dict[str, Any]]] = []
        sync_list: List[str] = ["logs/v3_scene_builder.log", "05_renders_qc/v3_render_meta.json"]
        created_cams: Dict[str, Any] = {}

        # 预先建立全部所需静态机位，确保保存 .blend 时打开即为干净的 Hero 视角（无视频关键帧）
        for ck in cam_keys:
            created_cams[ck] = _create_camera(scene, f"V3_Cam_{ck}", cams_cfg[ck])
        hero_cam = created_cams.get("hero")
        if hero_cam is None and "hero" in cams_cfg and (want_blend or want_video):
            hero_cam = _create_camera(scene, "V3_Cam_hero", cams_cfg["hero"])
            created_cams["hero"] = hero_cam

        blend_record: Optional[Dict[str, Any]] = None
        if want_blend:
            blend_name = f"v3_scene_{args.preset}.blend"
            blend_cam = hero_cam or next(iter(created_cams.values()), None)
            if blend_cam is not None:
                hc = cams_cfg.get("hero", cams_cfg[cam_keys[0]])
                scene.render.resolution_x = int(hc["res_x"])
                scene.render.resolution_y = int(hc["res_y"])
                _setup_blender53_compositor(scene, comp_cfg, int(hc["res_x"]), int(hc["res_y"]), local_log)
            blend_record = _save_packed_blend(scene, blend_cam, local_qc_dir / blend_name, local_log)
            sync_list.append(blend_record["output_path"])

        if want_stills:
            for ck in cam_keys:
                ccfg = cams_cfg[ck]
                scene.camera = created_cams[ck]

                full_rx, full_ry = int(ccfg["res_x"]), int(ccfg["res_y"])
                rx, ry = _scale_resolution(full_rx, full_ry, draft_max_dim) if args.draft else (full_rx, full_ry)
                scene.render.resolution_x = rx
                scene.render.resolution_y = ry
                scene.render.image_settings.file_format = "PNG"
                scene.render.image_settings.color_mode = "RGB"
                scene.render.image_settings.color_depth = "8"
                scene.cycles.samples = samples
                _setup_blender53_compositor(scene, comp_cfg, rx, ry, local_log)

                out_name = f"v3_draft_{ck}.png" if args.draft else str(ccfg["output_name"])
                out_path = local_qc_dir / out_name
                scene.render.filepath = str(out_path)
                t_cam = time.monotonic()
                bpy.ops.render.render(write_still=True)
                cam_sec = round(time.monotonic() - t_cam, 3)

                if not out_path.is_file() or out_path.stat().st_size == 0:
                    raise RuntimeError(f"机位 {ck} 渲染输出为空: {out_path}")

                rgb_u8 = _load_png_raw_rgb_u8(out_path)
                metrics = compute_highlight_metrics(rgb_u8)
                within_limit = metrics["pct_max_gt_250"] < max_white_pct
                _log_line(
                    local_log,
                    f"机位 [{ck}] 完成: {out_name} {rx}x{ry} @ {samples}spp ({cam_sec}s) | "
                    f">250={metrics['pct_max_gt_250']}% (limit<{max_white_pct}%) | mean_luma={metrics['mean_luma']}",
                )
                render_records[ck] = {
                    "output_name": out_name,
                    "output_path": None if args.draft else f"05_renders_qc/{out_name}",
                    "resolution": [rx, ry],
                    "lens_mm": float(ccfg["lens_mm"]),
                    "fstop": float(ccfg["fstop"]),
                    "samples": samples,
                    "elapsed_sec": cam_sec,
                    "metrics": metrics,
                    "highlight_pass": within_limit,
                }
                if args.draft:
                    draft_panels.append((str(ccfg.get("label", ck.upper())), rgb_u8, metrics))
                else:
                    sync_list.append(f"05_renders_qc/{out_name}")

        draft_preview_rel: Optional[str] = None
        if args.draft and draft_panels:
            draft_preview_rel = "05_renders_qc/v3_draft_preview.jpg"
            preview_path = scratchpad.local_path(draft_preview_rel)
            gw, gh = _compose_draft_grid(
                draft_panels,
                preview_path,
                jpeg_quality=int(render_cfg.get("draft_jpeg_quality", 85)),
            )
            _log_line(local_log, f"草图双机位拼图已保存: {draft_preview_rel} ({gw}x{gh}, {preview_path.stat().st_size}B)")
            sync_list.append(draft_preview_rel)

        video_record: Optional[Dict[str, Any]] = None
        if want_video:
            vcfg = preset_cfg.get("video", {})
            vmode = str(args.video_mode or vcfg.get("mode", "cinematic_arc"))
            vframes = int(args.video_frames) if args.video_frames is not None else int(
                vcfg.get("frames_draft", 12) if args.draft else vcfg.get("frames_final", 120)
            )
            vsamples = int(args.video_samples) if args.video_samples is not None else int(
                vcfg.get("samples_draft", 12) if args.draft else vcfg.get("samples_final", 64)
            )
            vrx = int(vcfg.get("draft_res_x", 360) if args.draft else vcfg.get("res_x", 1080))
            vry = int(vcfg.get("draft_res_y", 450) if args.draft else vcfg.get("res_y", 1350))
            vname = "v3_draft_video.mp4" if args.draft else str(vcfg.get("output_name", "showcase_v3.mp4"))
            video_record = _render_showcase_video(
                scene=scene,
                fig_meshes=fig_meshes,
                hero_cam=hero_cam,
                hero_cam_cfg=cams_cfg.get("hero", cams_cfg[cam_keys[0]]),
                video_cfg=vcfg,
                comp_cfg=comp_cfg,
                out_path=local_qc_dir / vname,
                mode=vmode,
                frames=vframes,
                samples=vsamples,
                res_x=vrx,
                res_y=vry,
                log_path=local_log,
            )
            sync_list.append(video_record["output_path"])

        all_hl_pass = all(bool(rec["highlight_pass"]) for rec in render_records.values()) if render_records else True
        elapsed_total = round(time.monotonic() - t0, 3)

        meta_payload: Dict[str, Any] = {
            "schema_version": "3.1",
            "generated_at": now_iso(),
            "project_id": args.project,
            "preset": args.preset,
            "draft_mode": bool(args.draft),
            "cycles": dev_info,
            "asset_load": load_report,
            "lookdev": lookdev_report,
            "desk_pbr": str(desk_cfg["pbr_id"]) if desk_pbr else "procedural_fallback",
            "wall_pbr": str(wall_cfg["pbr_id"]) if wall_pbr else "procedural_fallback",
            "blinds": blinds_info,
            "props": props_info,
            "atmosphere": volume_info,
            "lighting": light_info,
            "renders": render_records,
            "video": video_record,
            "blend_scene": blend_record,
            "highlight_threshold_250_max_pct": max_white_pct,
            "all_highlights_pass": all_hl_pass,
            "draft_preview_path": draft_preview_rel,
            "elapsed_total_sec": elapsed_total,
            "log_path": "logs/v3_scene_builder.log",
        }
        write_json_durable(scratchpad.local_path("05_renders_qc/v3_render_meta.json"), meta_payload)
        scratchpad.sync_out(sync_list)

        outputs_summary: Dict[str, Any] = {
            "v3_render_meta": "05_renders_qc/v3_render_meta.json",
            "log_path": "logs/v3_scene_builder.log",
        }
        if draft_preview_rel:
            outputs_summary["draft_preview"] = draft_preview_rel
        for ck, rec in render_records.items():
            if rec.get("output_path"):
                outputs_summary[ck] = rec["output_path"]
        if video_record:
            outputs_summary["video"] = video_record["output_path"]
        if blend_record:
            outputs_summary["blend_scene"] = blend_record["output_path"]

        record_stage_success(
            state_path=paths["stage_state"],
            project_id=args.project,
            stage=STAGE_NAME,
            inputs_hash=hashlib.sha256(
                f"{args.preset}:{args.draft}:{samples}:{','.join(cam_keys)}:{want_video}:{want_blend}".encode("utf-8")
            ).hexdigest(),
            outputs=outputs_summary,
            meta={
                "preset": args.preset,
                "draft_mode": bool(args.draft),
                "source_mode": load_report["source_mode"],
                "parts_fallback_reason": load_report["parts_inspection"].get("fallback_reason"),
                "device": dev_info["backend"],
                "samples": samples,
                "all_highlights_pass": all_hl_pass,
                "highlight_pcts": {k: v["metrics"]["pct_max_gt_250"] for k, v in render_records.items()},
                "video_mode": video_record["mode"] if video_record else None,
                "blend_mb": blend_record["size_mb"] if blend_record else None,
                "elapsed_total_sec": elapsed_total,
            },
        )

        return {
            "ok": True,
            "stage": STAGE_NAME,
            "project_id": args.project,
            "preset": args.preset,
            "draft_mode": bool(args.draft),
            "source_mode": load_report["source_mode"],
            "parts_fallback_reason": load_report["parts_inspection"].get("fallback_reason"),
            "parts_mesh_count": load_report["parts_inspection"].get("mesh_count", 0),
            "parts_has_textures": load_report["parts_inspection"].get("has_textures", False),
            "lookdev_mode": lookdev_report["mode"],
            "desk_pbr": meta_payload["desk_pbr"],
            "wall_pbr": meta_payload["wall_pbr"],
            "props_sources": [p["source"] for p in props_info],
            "cycles": dev_info,
            "highlights_pct_gt_250": {k: v["metrics"]["pct_max_gt_250"] for k, v in render_records.items()},
            "all_highlights_pass": all_hl_pass,
            "draft_preview_path": draft_preview_rel,
            "video": video_record,
            "blend_scene": blend_record,
            "outputs": {k: v.get("output_path") for k, v in render_records.items() if v.get("output_path")},
            "elapsed_total_sec": elapsed_total,
            "log_path": "logs/v3_scene_builder.log",
        }
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        _log_line(local_log, f"FATAL: {err_msg}\n{traceback.format_exc()}")
        try:
            scratchpad.sync_out(["logs/v3_scene_builder.log"])
        except Exception:
            pass
        _, halted = record_stage_failure(
            state_path=paths["stage_state"],
            project_id=args.project,
            stage=STAGE_NAME,
            error_msg=err_msg,
        )
        raise _V3Failure(err_msg, tail_lines=_tail_lines(local_log, 30), halted=halted) from exc
    finally:
        scratchpad.cleanup()


class _V3Failure(RuntimeError):
    def __init__(self, message: str, tail_lines: List[str], halted: bool) -> None:
        super().__init__(message)
        self.tail_lines = tail_lines
        self.halted = halted


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V3 实景导演台渲染脚本")
    parser.add_argument("--project", required=True, help="项目 ID（如 prop_bunny_v2）")
    parser.add_argument("--drive-root", default=DEFAULT_DRIVE_ROOT, help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）")
    parser.add_argument("--work-root", default=None, help="覆盖本地高速暂存根目录")
    parser.add_argument("--preset", default=DEFAULT_PRESET_NAME, help="实景预设名（默认 sunlit_walnut_desk）")
    parser.add_argument("--material-lib", default=str(DEFAULT_MATERIAL_LIB_PATH), help="V3 材质库 YAML 路径")
    parser.add_argument("--presets-file", default=str(DEFAULT_PRESETS_PATH), help="V3 实景预设 YAML 路径")
    parser.add_argument("--parts-glb", default="03_generated/bunny_parts_v1.glb", help="优先检测的拆分模型相对路径")
    parser.add_argument("--samples", type=int, default=None, help="覆盖 Cycles 静帧采样数")
    parser.add_argument("--cams", default="hero,macro", help="要渲染的机位列表（逗号分隔，如 hero,macro）")
    parser.add_argument("--draft", action="store_true", help="快速草图模式（640px, 24spp, 输出 2 合 1 拼图）")
    parser.add_argument("--video", action="store_true", help="同时渲染展示视频（H.264 MP4）")
    parser.add_argument("--video-only", action="store_true", help="仅渲染展示视频（跳过静态图）")
    parser.add_argument("--video-mode", choices=["cinematic_arc", "turntable_360"], default=None, help="视频运镜模式")
    parser.add_argument("--video-frames", type=int, default=None, help="覆盖视频总帧数")
    parser.add_argument("--video-samples", type=int, default=None, help="覆盖视频单帧采样数")
    parser.add_argument("--save-blend", action="store_true", help="导出自包含压缩 .blend 工程供本地 Blender 实时旋转预览")
    parser.add_argument("--allow-cpu", action="store_true", help="仅限容器排雷：无 GPU 时允许回退 CPU")
    parser.add_argument("--force", action="store_true", help="预留参数")
    return parser.parse_args(_parse_cli_after_double_dash() if argv is None else argv)


def main() -> int:
    args = _parse_args()
    try:
        summary = run_v3_scene(args)
        emit_json_summary(summary)
        return 0
    except _V3Failure as exc:
        emit_json_summary(
            {
                "ok": False,
                "stage": STAGE_NAME,
                "project_id": args.project,
                "error": str(exc),
                "halted_for_human": exc.halted,
                "tail_lines": exc.tail_lines,
            },
            stream=sys.stderr,
        )
        return 2
    except Exception as exc:
        emit_json_summary(
            {
                "ok": False,
                "stage": STAGE_NAME,
                "project_id": args.project,
                "error": f"{type(exc).__name__}: {exc}",
            },
            stream=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
