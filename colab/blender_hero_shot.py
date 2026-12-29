"""blender-cloud-studio V2 电影级棚拍静帧 Hero Render（Blender 5.3 Cycles 离线写实上限验证）。

契约与约束：
- 只读载入 04_blender/prop_final.glb（绝不修改导出物，仅在离线 Cycles 内存节点中重塑质感）。
- 零 PIL 依赖（仅使用 bpy、mathutils、numpy 与标准库）。
- 锁定 Cycles GPU（优先 OPTIX，自动降级 CUDA；无 GPU 调试时显式传 --allow-cpu），禁用 EEVEE。
- 严格适配 Blender 5.3 Compositor API（scene.compositing_node_group + NodeGroupOutput + ShaderNodeMix）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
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

from colab.workspace_utils import (
    CircuitBreakerError,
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
)

USER_AGENT = "blender-cloud-studio/2.4"
DEFAULT_WOOD_ID = "black_walnut_veneer_01"
DEFAULT_HDRI_ID = "studio_small_09"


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
        if tmp.stat().st_size < 1024:
            raise RuntimeError(f"下载文件过小: {url}")
        if expected_md5 and digest.hexdigest().lower() != expected_md5.lower():
            raise RuntimeError(f"MD5 不一致: {dst.name}")
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _ensure_polyhaven_wood_pbr(drive_root: Path, wood_id: str, log_path: Path) -> Optional[Dict[str, Path]]:
    """拉取并缓存 Poly Haven 2K 深色胡桃木 PBR（Diffuse / Rough / nor_gl）；失败返回 None 触发程序化回退。"""
    pbr_dir = drive_root / "00_shared" / "pbr_materials" / wood_id
    expected = {
        "Diffuse": pbr_dir / "diff.jpg",
        "Rough": pbr_dir / "rough.jpg",
        "nor_gl": pbr_dir / "nor_gl.jpg",
    }
    if all(p.is_file() and p.stat().st_size > 4096 for p in expected.values()):
        _log_line(log_path, f"命中胡桃木 PBR 缓存: {pbr_dir}")
        return expected

    api_url = f"https://api.polyhaven.com/files/{wood_id}"
    try:
        _log_line(log_path, f"请求 Poly Haven 木纹 PBR API: {api_url}")
        req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        for map_key, dst in expected.items():
            if dst.is_file() and dst.stat().st_size > 4096:
                continue
            block = meta.get(map_key, {}).get("2k", {})
            chosen = block.get("jpg") or block.get("png")
            if not isinstance(chosen, dict) or not chosen.get("url"):
                raise RuntimeError(f"{wood_id} 缺少 2K {map_key} 贴图")
            _download_file(str(chosen["url"]), dst, expected_md5=chosen.get("md5"))
            _log_line(log_path, f"已缓存 {map_key}: {dst.name} ({dst.stat().st_size}B)")
        return expected
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError, RuntimeError) as exc:
        _log_line(log_path, f"WARN: Poly Haven 木纹 PBR 拉取失败，回退程序化深胡桃木: {exc}")
        return None


def _resolve_hdri(drive_root: Path, hdri_id: str) -> Optional[Path]:
    hdri_dir = drive_root / "00_shared" / "hdri"
    for ext in (".hdr", ".exr"):
        cand = hdri_dir / f"{hdri_id}_2k{ext}"
        if cand.is_file() and cand.stat().st_size > 10240:
            return cand
    return None


def _build_walnut_table(pbr_maps: Optional[Dict[str, Path]], log_path: Path) -> Any:
    """在 Z=0 处构建带轻微倒角的深胡桃木桌面，顶面严格贴合 Z=0。"""
    import bpy

    # 宽 1.8m x 深 1.24m x 厚 0.04m，顶面 Z=0.0，前缘 y=-0.65，后缘 y=+0.59
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -0.03, -0.02))
    table = bpy.context.active_object
    table.name = "Hero_WalnutTable"
    table.scale = (1.8, 1.24, 0.04)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    bevel = table.modifiers.new(name="TableBevel", type="BEVEL")
    bevel.width = 0.004
    bevel.segments = 3
    bpy.ops.object.modifier_apply(modifier=bevel.name)

    mat = bpy.data.materials.new("Hero_WalnutMat")
    try:
        mat.use_nodes = True
    except Exception:
        pass
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # 细微清漆层，让手办底座与暖/冷轮廓光在木面上呈现克制柔和的倒影
    bsdf.inputs["Coat Weight"].default_value = 0.30
    bsdf.inputs["Coat Roughness"].default_value = 0.14
    bsdf.inputs["Specular IOR Level"].default_value = 0.45

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (4.5, 4.5, 1.0)
    nt.links.new(tex_coord.outputs["UV"], mapping.inputs["Vector"])

    if pbr_maps is not None:
        diff_tex = nt.nodes.new("ShaderNodeTexImage")
        diff_tex.image = bpy.data.images.load(str(pbr_maps["Diffuse"]), check_existing=True)
        diff_tex.image.colorspace_settings.name = "sRGB"
        nt.links.new(mapping.outputs["Vector"], diff_tex.inputs["Vector"])

        hsv = nt.nodes.new("ShaderNodeHueSaturation")
        hsv.inputs["Saturation"].default_value = 1.05
        hsv.inputs["Value"].default_value = 0.22
        nt.links.new(diff_tex.outputs["Color"], hsv.inputs["Color"])
        nt.links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])

        rough_tex = nt.nodes.new("ShaderNodeTexImage")
        rough_tex.image = bpy.data.images.load(str(pbr_maps["Rough"]), check_existing=True)
        rough_tex.image.colorspace_settings.name = "Non-Color"
        nt.links.new(mapping.outputs["Vector"], rough_tex.inputs["Vector"])

        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.15
        mr.inputs["From Max"].default_value = 0.85
        mr.inputs["To Min"].default_value = 0.16
        mr.inputs["To Max"].default_value = 0.34
        nt.links.new(rough_tex.outputs["Color"], mr.inputs["Value"])
        nt.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

        nor_tex = nt.nodes.new("ShaderNodeTexImage")
        nor_tex.image = bpy.data.images.load(str(pbr_maps["nor_gl"]), check_existing=True)
        nor_tex.image.colorspace_settings.name = "Non-Color"
        nt.links.new(mapping.outputs["Vector"], nor_tex.inputs["Vector"])

        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nmap.inputs["Strength"].default_value = 0.55
        nt.links.new(nor_tex.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        _log_line(log_path, "桌面材质已绑定 Poly Haven 2K 深胡桃木 PBR（含 Rough 映射 0.18-0.38 + Coat 0.30）。")
    else:
        # 程序化深胡桃木回退（Wave + Noise + ColorRamp + Bump）
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 18.0
        noise.inputs["Detail"].default_value = 8.0
        noise.inputs["Roughness"].default_value = 0.65
        nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

        wave = nt.nodes.new("ShaderNodeTexWave")
        wave.wave_type = "BANDS"
        wave.bands_direction = "X"
        wave.inputs["Scale"].default_value = 9.0
        wave.inputs["Distortion"].default_value = 5.5
        wave.inputs["Detail"].default_value = 6.0
        nt.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.15
        ramp.color_ramp.elements[0].color = (0.025, 0.015, 0.009, 1.0)
        ramp.color_ramp.elements[1].position = 0.85
        ramp.color_ramp.elements[1].color = (0.085, 0.048, 0.028, 1.0)
        nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.0
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = 0.22
        mr.inputs["To Max"].default_value = 0.38
        nt.links.new(noise.outputs["Fac"], mr.inputs["Value"])
        nt.links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.08
        nt.links.new(wave.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        _log_line(log_path, "桌面材质已启用程序化深胡桃木回退。")

    table.data.materials.append(mat)
    return table


def _build_curved_backdrop() -> Any:
    """构建带平滑弧度的深暖灰/暗蓝影棚背景幕（置于桌缘后方，零穿模）。"""
    import bpy

    half_w = 1.5
    profile: List[Tuple[float, float]] = [
        (0.62, -0.06),
        (0.62, 0.00),
    ]
    # 平滑圆弧过渡（radius=0.38m，从 y=0.62, z=0 弧至 y=1.00, z=0.38）
    radius = 0.38
    cx, cz = 0.62, radius
    steps = 16
    for i in range(1, steps + 1):
        ang = -math.pi * 0.5 + (math.pi * 0.5) * (i / steps)
        y = cx + radius * math.cos(ang)
        z = cz + radius * math.sin(ang)
        profile.append((y, z))
    profile.append((1.00, 1.55))

    verts: List[Tuple[float, float, float]] = []
    faces: List[Tuple[int, int, int, int]] = []
    for y, z in profile:
        verts.append((-half_w, y, z))
        verts.append((half_w, y, z))
    for i in range(len(profile) - 1):
        a = i * 2
        b = a + 1
        c = a + 3
        d = a + 2
        faces.append((a, b, c, d))

    mesh = bpy.data.meshes.new("Hero_BackdropMesh")
    mesh.from_pydata(verts, [], faces)
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()
    obj = bpy.data.objects.new("Hero_Backdrop", mesh)
    bpy.context.scene.collection.objects.link(obj)

    mat = bpy.data.materials.new("Hero_BackdropMat")
    try:
        mat.use_nodes = True
    except Exception:
        pass
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # 柔和暗暖灰/暗蓝渐变（中心微亮营造影棚聚光氛围）
    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value = (0.0, -0.82, -0.22)
    mapping.inputs["Scale"].default_value = (1.1, 1.0, 1.6)
    nt.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])

    grad = nt.nodes.new("ShaderNodeTexGradient")
    grad.gradient_type = "SPHERICAL"
    nt.links.new(mapping.outputs["Vector"], grad.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.018, 0.022, 0.032, 1.0)
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = (0.052, 0.058, 0.074, 1.0)
    nt.links.new(grad.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.90
    bsdf.inputs["Specular IOR Level"].default_value = 0.12
    obj.data.materials.append(mat)
    return obj


def _revive_pvc_material_offline(mesh_objs: List[Any], log_path: Path) -> List[Dict[str, Any]]:
    """仅在离线 Cycles 内存中重塑 PVC 漆面光泽层次（严禁回写导出 GLB）。"""
    seen = set()
    records: List[Dict[str, Any]] = []
    for obj in mesh_objs:
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or mat.name in seen:
                continue
            seen.add(mat.name)
            if not getattr(mat, "use_nodes", False) or mat.node_tree is None:
                continue
            nt = mat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue

            rough_inp = bsdf.inputs.get("Roughness")
            mapped_info = "none"
            if rough_inp is not None and rough_inp.is_linked:
                orig_sock = rough_inp.links[0].from_socket
                nt.links.remove(rough_inp.links[0])
                mr = nt.nodes.new("ShaderNodeMapRange")
                mr.name = "Hero_RoughnessMapRange"
                mr.clamp = True
                mr.inputs["From Min"].default_value = 0.60
                mr.inputs["From Max"].default_value = 0.76
                mr.inputs["To Min"].default_value = 0.38
                mr.inputs["To Max"].default_value = 0.78
                nt.links.new(orig_sock, mr.inputs["Value"])
                nt.links.new(mr.outputs["Result"], rough_inp)
                mapped_info = "MapRange[0.60..0.76 -> 0.38..0.78]"
            elif rough_inp is not None:
                rough_inp.default_value = 0.48
                mapped_info = "scalar=0.48"

            bsdf.inputs["Coat Weight"].default_value = 0.18
            bsdf.inputs["Coat Roughness"].default_value = 0.35
            bsdf.inputs["Coat IOR"].default_value = 1.50
            bsdf.inputs["Subsurface Weight"].default_value = 0.04
            bsdf.inputs["Subsurface Scale"].default_value = 0.004
            bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.45, 0.35)

            rec = {
                "material": mat.name,
                "roughness_map": mapped_info,
                "coat_weight": 0.18,
                "coat_roughness": 0.35,
                "subsurface_weight": 0.04,
                "subsurface_scale_m": 0.004,
            }
            records.append(rec)
            _log_line(log_path, f"离线材质救活 [{mat.name}]: {json.dumps(rec, ensure_ascii=False)}")
    return records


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
    ldata.size = size_x
    ldata.size_y = size_y
    ldata.energy = energy
    ldata.color = color
    if hasattr(ldata, "spread"):
        ldata.spread = math.radians(spread_deg)
    lobj = bpy.data.objects.new(name, ldata)
    lobj.location = Vector(location)
    direction = Vector(target) - lobj.location
    lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(lobj)
    return lobj


def _setup_lighting(scene: Any, hdri_path: Optional[Path], hdri_strength: float, log_path: Path) -> Dict[str, Any]:
    import bpy

    world = bpy.data.worlds.new("HeroWorld")
    scene.world = world
    try:
        world.use_nodes = True
    except Exception:
        pass
    nt = world.node_tree
    nt.nodes.clear()
    bg = nt.nodes.new("ShaderNodeBackground")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    if hdri_path is not None and hdri_path.is_file():
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(str(hdri_path), check_existing=True)
        bg.inputs["Strength"].default_value = float(hdri_strength)
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
        world_mode = f"hdri:{hdri_path.name}@{hdri_strength}"
    else:
        bg.inputs["Color"].default_value = (0.06, 0.07, 0.09, 1.0)
        bg.inputs["Strength"].default_value = float(hdri_strength)
        world_mode = f"solid_fallback@{hdri_strength}"

    # 1) 左侧前上方暖白柔和主光（偏窄 Spread 形成明暗立体对比）
    _add_area_light(
        "Hero_KeyLight",
        location=(-0.40, -0.38, 0.38),
        target=(0.0, 0.0, 0.135),
        energy=2.8,
        color=(1.0, 0.955, 0.90),
        size_x=0.42,
        size_y=0.56,
        spread_deg=60.0,
    )
    # 2) 右后方冷白/微青轮廓 Rim 光（勾亮双马尾发梢、兔耳、卫衣边缘与琥珀发环）
    _add_area_light(
        "Hero_RimLight",
        location=(0.36, 0.38, 0.32),
        target=(0.0, 0.0, 0.155),
        energy=7.5,
        color=(0.78, 0.91, 1.0),
        size_x=0.22,
        size_y=0.48,
        spread_deg=55.0,
    )
    # 3) 左前方微弱低位补光（帽檐下眉眼防死黑，不抹平立体阴影）
    _add_area_light(
        "Hero_FillLight",
        location=(-0.18, -0.52, 0.09),
        target=(0.0, -0.01, 0.175),
        energy=0.45,
        color=(1.0, 0.98, 0.96),
        size_x=0.55,
        size_y=0.30,
        spread_deg=110.0,
    )
    _log_line(log_path, f"三点戏剧光已就绪 | world={world_mode}")
    return {"world_mode": world_mode, "hdri_strength": float(hdri_strength)}


def _setup_hero_camera(lens_mm: float, fstop: float, log_path: Path) -> Dict[str, Any]:
    import bpy
    from mathutils import Vector

    cdata = bpy.data.cameras.new("Hero_Camera")
    cdata.lens = float(lens_mm)
    cdata.sensor_width = 36.0
    cdata.sensor_fit = "AUTO"
    cdata.clip_start = 0.01
    cdata.clip_end = 20.0

    # 锁定人物眉眼表面（经 Blender ray_cast 实测 prop_final.glb 为 (0.0, -0.016, 0.181)）
    focus_empty = bpy.data.objects.new("Hero_Focus_Eye", None)
    focus_empty.location = Vector((0.0, -0.016, 0.181))
    bpy.context.scene.collection.objects.link(focus_empty)

    cdata.dof.use_dof = True
    cdata.dof.focus_object = focus_empty
    cdata.dof.aperture_fstop = float(fstop)
    cdata.dof.aperture_blades = 7

    # 略带仰角的 3/4 英雄视角（主体约占竖幅高度 80%，完整收入圆底座与木面微倒影）
    cam_pos = (0.255, -0.630, 0.092)
    cam_target = (0.0, 0.0, 0.114)
    cobj = bpy.data.objects.new("Hero_Camera", cdata)
    cobj.location = Vector(cam_pos)
    cobj.rotation_euler = (Vector(cam_target) - cobj.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(cobj)
    bpy.context.scene.camera = cobj

    info = {
        "lens_mm": float(lens_mm),
        "fstop": float(fstop),
        "location": list(cam_pos),
        "target": list(cam_target),
        "focus_eye": [0.0, -0.016, 0.181],
    }
    _log_line(log_path, f"摄影机已配置: {json.dumps(info, ensure_ascii=False)}")
    return info


def _setup_blender53_compositor(scene: Any, res_x: int, res_y: int, log_path: Path) -> None:
    """严格使用 Blender 5.3 新合成器节点树 API（Glare Fog Glow + 轻微冷暗暖亮色平衡 + 极弱暗角）。"""
    import bpy

    scene.render.use_compositing = True
    ng = bpy.data.node_groups.new("HeroCompositor", "CompositorNodeTree")
    scene.compositing_node_group = ng
    ng.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")

    rl = ng.nodes.new("CompositorNodeRLayers")
    glare = ng.nodes.new("CompositorNodeGlare")
    glare.inputs[1].default_value = "Fog Glow"
    glare.inputs[2].default_value = "High"
    glare.inputs[3].default_value = 2.20  # Threshold
    glare.inputs[7].default_value = 0.14  # Strength（极轻空气感）
    glare.inputs[10].default_value = 0.55  # Size

    cb = ng.nodes.new("CompositorNodeColorBalance")
    cb.inputs[1].default_value = 0.45  # Factor
    cb.inputs[2].default_value = "Lift/Gamma/Gain"
    cb.inputs[4].default_value = (0.975, 0.990, 1.015, 1.0)  # Lift: 暗部略冷
    cb.inputs[6].default_value = (1.000, 1.000, 1.000, 1.0)  # Gamma
    cb.inputs[8].default_value = (1.022, 1.005, 0.978, 1.0)  # Gain: 亮部微暖

    emask = ng.nodes.new("CompositorNodeEllipseMask")
    emask.inputs[3].default_value = (0.5, 0.5)
    emask.inputs[4].default_value = (0.94, 0.94)

    blur = ng.nodes.new("CompositorNodeBlur")
    blur.inputs[1].default_value = (float(res_x) * 0.22, float(res_y) * 0.22)
    blur.inputs[2].default_value = "Gaussian"

    mix = ng.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 0.16  # 极微弱暗角强度

    out = ng.nodes.new("NodeGroupOutput")

    ng.links.new(rl.outputs["Image"], glare.inputs[0])
    ng.links.new(glare.outputs["Image"], cb.inputs[0])
    ng.links.new(emask.outputs["Mask"], blur.inputs[0])
    ng.links.new(cb.outputs["Image"], mix.inputs[6])
    ng.links.new(blur.outputs["Image"], mix.inputs[7])
    ng.links.new(mix.outputs[2], out.inputs[0])

    _log_line(log_path, "Blender 5.3 Compositor 已配置（Fog Glow + 冷暗暖亮色平衡 + 极弱暗角）。")


def _configure_cycles_hero(scene: Any, res_x: int, res_y: int, samples: int, allow_cpu: bool) -> Dict[str, Any]:
    import bpy

    scene.render.engine = "CYCLES"
    scene.render.resolution_x = int(res_x)
    scene.render.resolution_y = int(res_y)
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15

    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.015
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 4
    scene.cycles.transmission_bounces = 6
    scene.cycles.transparent_max_bounces = 6
    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass

    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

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
        dev_info = {"device": "GPU", "backend": backend, "gpus": gpus}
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

    dev_info["view_transform"] = scene.view_settings.view_transform
    dev_info["look"] = scene.view_settings.look
    dev_info["resolution"] = [int(res_x), int(res_y)]
    dev_info["samples"] = int(samples)
    return dev_info


def run_hero_shot(args: argparse.Namespace) -> Dict[str, Any]:
    import bpy

    root = resolve_drive_root(args.drive_root)
    ensure_shared_dirs(root)
    ensure_project_dirs(root, args.project)
    paths = get_v2_paths(root, args.project)

    check_circuit_breaker(paths["stage_state"], "blender_hero_shot")
    input_glb_rel = "04_blender/prop_final.glb"
    input_glb = paths["project_root"] / input_glb_rel
    if not input_glb.is_file() or input_glb.stat().st_size == 0:
        raise FileNotFoundError(f"未找到只读输入模型: {input_glb}")

    scratchpad = LocalScratchpad(project_id=args.project, drive_root=root, work_root=args.work_root)
    local_log = scratchpad.local_path("logs/blender_hero_shot.log")
    local_qc_dir = scratchpad.local_path("05_renders_qc")
    local_log.parent.mkdir(parents=True, exist_ok=True)
    local_qc_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    try:
        _log_line(local_log, f"开始 blender_hero_shot | blender={bpy.app.version_string} | out={args.out_name}")
        scratchpad.stage_in([input_glb_rel], required=True)
        local_glb = scratchpad.local_path(input_glb_rel)

        pbr_maps = _ensure_polyhaven_wood_pbr(root, args.wood_id, local_log)
        hdri_path = _resolve_hdri(root, DEFAULT_HDRI_ID)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene

        bpy.ops.import_scene.gltf(filepath=str(local_glb))
        mesh_objs = [o for o in scene.objects if o.type == "MESH"]
        if not mesh_objs:
            raise RuntimeError("导入 prop_final.glb 后未检测到 MESH。")

        revived = _revive_pvc_material_offline(mesh_objs, local_log)
        _build_walnut_table(pbr_maps, local_log)
        _build_curved_backdrop()
        world_info = _setup_lighting(scene, hdri_path, float(args.hdri_strength), local_log)
        cam_info = _setup_hero_camera(float(args.lens_mm), float(args.fstop), local_log)
        dev_info = _configure_cycles_hero(
            scene=scene,
            res_x=int(args.res_x),
            res_y=int(args.res_y),
            samples=int(args.samples),
            allow_cpu=bool(args.allow_cpu),
        )
        _setup_blender53_compositor(scene, int(args.res_x), int(args.res_y), local_log)

        out_path = local_qc_dir / args.out_name
        scene.render.filepath = str(out_path)
        t_ren = time.monotonic()
        bpy.ops.render.render(write_still=True)
        ren_sec = round(time.monotonic() - t_ren, 3)

        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise RuntimeError(f"Hero 渲染输出为空: {out_path}")

        size_bytes = int(out_path.stat().st_size)
        elapsed_total = round(time.monotonic() - t0, 3)
        _log_line(local_log, f"Hero 渲染完成: {out_path.name} ({size_bytes} bytes, render={ren_sec}s, total={elapsed_total}s)")

        scratchpad.sync_out([f"05_renders_qc/{args.out_name}", "logs/blender_hero_shot.log"])

        if args.out_name == "hero_shot_r1.png":
            record_stage_success(
                state_path=paths["stage_state"],
                project_id=args.project,
                stage="blender_hero_shot",
                inputs_hash=hashlib.sha256(
                    f"{args.res_x}x{args.res_y}:{args.samples}:{args.fstop}:{args.lens_mm}:{args.hdri_strength}".encode("utf-8")
                ).hexdigest(),
                outputs={
                    "hero_shot": f"05_renders_qc/{args.out_name}",
                    "log_path": "logs/blender_hero_shot.log",
                },
                meta={
                    "resolution": [int(args.res_x), int(args.res_y)],
                    "samples": int(args.samples),
                    "device": dev_info["backend"],
                    "look": dev_info["look"],
                    "wood_pbr": args.wood_id if pbr_maps else "procedural_fallback",
                    "elapsed_total_sec": elapsed_total,
                },
            )

        return {
            "ok": True,
            "stage": "blender_hero_shot",
            "project_id": args.project,
            "output_path": f"05_renders_qc/{args.out_name}",
            "size_bytes": size_bytes,
            "cycles": dev_info,
            "world": world_info,
            "camera": cam_info,
            "wood_pbr": args.wood_id if pbr_maps else "procedural_fallback",
            "material_revival": revived,
            "render_elapsed_sec": ren_sec,
            "elapsed_total_sec": elapsed_total,
            "log_path": "logs/blender_hero_shot.log",
        }
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        _log_line(local_log, f"FATAL: {err_msg}\n{traceback.format_exc()}")
        try:
            scratchpad.sync_out(["logs/blender_hero_shot.log"])
        except Exception:
            pass
        _, halted = record_stage_failure(
            state_path=paths["stage_state"],
            project_id=args.project,
            stage="blender_hero_shot",
            error_msg=err_msg,
        )
        raise _HeroFailure(err_msg, tail_lines=_tail_lines(local_log, 30), halted=halted) from exc
    finally:
        scratchpad.cleanup()


class _HeroFailure(RuntimeError):
    def __init__(self, message: str, tail_lines: List[str], halted: bool) -> None:
        super().__init__(message)
        self.tail_lines = tail_lines
        self.halted = halted


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 Blender 5.3 电影级棚拍静帧脚本")
    parser.add_argument("--project", required=True, help="项目 ID（如 prop_bunny_v2）")
    parser.add_argument("--drive-root", default=DEFAULT_DRIVE_ROOT, help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）")
    parser.add_argument("--work-root", default=None, help="覆盖本地高速暂存根目录")
    parser.add_argument("--res-x", type=int, default=1440, help="宽度（默认 1440）")
    parser.add_argument("--res-y", type=int, default=1800, help="高度（默认 1800）")
    parser.add_argument("--samples", type=int, default=112, help="Cycles 采样数（默认 112）")
    parser.add_argument("--fstop", type=float, default=2.4, help="光圈值（默认 f/2.4）")
    parser.add_argument("--lens-mm", type=float, default=85.0, help="焦段（默认 85mm）")
    parser.add_argument("--hdri-strength", type=float, default=0.28, help="暗部 HDRI 底光强度（默认 0.28）")
    parser.add_argument("--wood-id", default=DEFAULT_WOOD_ID, help="Poly Haven 深胡桃木 ID")
    parser.add_argument("--out-name", default="hero_shot_r1.png", help="输出文件名（写入 05_renders_qc/）")
    parser.add_argument("--allow-cpu", action="store_true", help="无 GPU 时允许回退 CPU")
    parser.add_argument("--force", action="store_true", help="预留参数")
    return parser.parse_args(_parse_cli_after_double_dash() if argv is None else argv)


def main() -> int:
    args = _parse_args()
    try:
        summary = run_hero_shot(args)
        emit_json_summary(summary)
        return 0
    except _HeroFailure as exc:
        emit_json_summary(
            {
                "ok": False,
                "stage": "blender_hero_shot",
                "error": str(exc),
                "halted_for_human": exc.halted,
                "tail_lines": exc.tail_lines,
            },
            stream=sys.stderr,
        )
        return 2 if exc.halted else 1
    except CircuitBreakerError as exc:
        emit_json_summary(
            {"ok": False, "stage": "blender_hero_shot", "error": str(exc), "halted_for_human": True},
            stream=sys.stderr,
        )
        return 2
    except Exception as exc:
        emit_json_summary({"ok": False, "stage": "blender_hero_shot", "error": str(exc)}, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
