"""Blender 4.2 现代单身公寓写实材质库（v2 精修版）：修复竖墙砖缝、去塑料反光、精调木纹/织物/屏幕/窗景。

严格遵守 Blender 4.2 LTS 节点规范：
- 噪声节点统一使用 ShaderNodeTexNoise（严禁 ShaderNodeNoiseTexture / ShaderNodeMusgraveTexture）；
- 混合节点统一使用 ShaderNodeMix + data_type='RGBA'，并按 socket type 选取（严禁 ShaderNodeMixRGB）；
- Principled BSDF 仅通过 set_bsdf_input 安全赋值 4.2 合法接口名；
- 支持自动读取 projects/<project_name>/inputs/ 中用户上传的实拍贴图（如 screen_laptop.jpg / mousepad_kirby.jpg）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.scene_utils import get_drive_paths, load_config


def set_bsdf_input(bsdf: Any, name: str, value: Any) -> bool:
    """安全设置 Principled BSDF 输入值，避免 Blender 4.2 socket 名称差异导致异常。"""
    sock = bsdf.inputs.get(name)
    if sock is None:
        return False
    sock.default_value = value
    return True


def create_mix_color(
    nodes: Any,
    blend_type: str = "MIX",
    factor: float = 0.5,
    location: Tuple[float, float] = (0.0, 0.0),
) -> Tuple[Any, Any, Any, Any, Any]:
    """创建 Blender 4.2 兼容的颜色混合节点（ShaderNodeMix / RGBA）。"""
    node = nodes.new(type="ShaderNodeMix")
    node.data_type = "RGBA"
    node.blend_type = blend_type
    node.clamp_factor = True
    node.location = location

    fac_sock = next(s for s in node.inputs if s.type == "VALUE")
    rgba_inputs = [s for s in node.inputs if s.type == "RGBA"]
    a_sock, b_sock = rgba_inputs[0], rgba_inputs[1]
    out_sock = next(s for s in node.outputs if s.type == "RGBA")
    fac_sock.default_value = factor
    return node, fac_sock, a_sock, b_sock, out_sock


def _apply_ao_crevice(
    nodes: Any,
    links: Any,
    color_out: Any,
    distance: float = 0.38,
    factor: float = 0.45,
    dark_tint: Tuple[float, float, float, float] = (0.36, 0.36, 0.38, 1.0),
    location: Tuple[float, float] = (200, 220),
) -> Any:
    """在墙角、家具接触缝与织物褶皱凹陷处叠加自然 AO 环境光遮蔽。"""
    ao = nodes.new(type="ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.location = (location[0] - 320, location[1] + 220)
    ao.inputs["Distance"].default_value = distance

    ao_ramp = nodes.new(type="ShaderNodeValToRGB")
    ao_ramp.location = (location[0] - 120, location[1] + 220)
    ao_ramp.color_ramp.elements[0].position = 0.08
    ao_ramp.color_ramp.elements[0].color = dark_tint
    ao_ramp.color_ramp.elements[1].position = 0.90
    ao_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    links.new(ao.outputs["AO"], ao_ramp.inputs["Fac"])

    _, _, mix_a, mix_b, mix_out = create_mix_color(nodes, "MULTIPLY", factor, location=location)
    links.new(color_out, mix_a)
    links.new(ao_ramp.outputs["Color"], mix_b)
    return mix_out


def _reset_material(name: str) -> Tuple[Any, Any, Any, Any, Any]:
    """幂等创建/重置节点材质并返回 (mat, nodes, links, bsdf, output)。"""
    import bpy

    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    tree = mat.node_tree
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    output = nodes.new(type="ShaderNodeOutputMaterial")
    output.location = (960, 0)
    bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    bsdf.location = (560, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat, nodes, links, bsdf, output


def _add_object_mapping(
    nodes: Any,
    links: Any,
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    rotation: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    location: Tuple[float, float] = (-1180, 0),
) -> Any:
    """创建基于 Object 坐标的纹理映射节点。"""
    tex_coord = nodes.new(type="ShaderNodeTexCoord")
    tex_coord.location = (location[0], location[1])
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (location[0] + 200, location[1])
    mapping.inputs["Location"].default_value = offset
    mapping.inputs["Scale"].default_value = scale
    mapping.inputs["Rotation"].default_value = rotation
    links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
    return mapping


def _add_wall_planar_vector(
    nodes: Any,
    links: Any,
    location: Tuple[float, float] = (-1260, 0),
) -> Tuple[Any, Any]:
    """构建世界空间竖墙 2D 平面坐标 (U = X + Y, V = Z, 0)，使东西/南北竖墙均有完整横竖砖缝。"""
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (location[0], location[1])
    sep = nodes.new(type="ShaderNodeSeparateXYZ")
    sep.location = (location[0] + 180, location[1])
    links.new(geom.outputs["Position"], sep.inputs["Vector"])

    add_xy = nodes.new(type="ShaderNodeMath")
    add_xy.operation = "ADD"
    add_xy.location = (location[0] + 360, location[1] + 80)
    links.new(sep.outputs["X"], add_xy.inputs[0])
    links.new(sep.outputs["Y"], add_xy.inputs[1])

    comb = nodes.new(type="ShaderNodeCombineXYZ")
    comb.location = (location[0] + 540, location[1])
    links.new(add_xy.outputs["Value"], comb.inputs["X"])
    links.new(sep.outputs["Z"], comb.inputs["Y"])
    return geom.outputs["Position"], comb.outputs["Vector"]


def _load_image(path: Path, colorspace: str) -> Any:
    import bpy

    img = bpy.data.images.load(str(path), check_existing=True)
    try:
        img.colorspace_settings.name = colorspace
    except Exception:
        pass
    return img


def _discover_inputs_textures() -> Dict[str, Path]:
    """自动扫描当前项目 inputs/ 目录中的实拍贴图（如 screen_laptop.jpg / mousepad_kirby.jpg）。"""
    found: Dict[str, Path] = {}
    try:
        cfg = load_config()
        paths = get_drive_paths(cfg)
        inputs_dir = paths["inputs"]
        if not inputs_dir.is_dir():
            return found
        for p in sorted(inputs_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                found[p.stem.lower()] = p
    except Exception:
        pass
    return found


def _build_pbr_tinted(
    name: str,
    tex_paths: Dict[str, Path],
    mapping_scale: Tuple[float, float, float],
    tint_rgba: Tuple[float, float, float, float],
    tint_factor: float,
    rough_range: Tuple[float, float],
    normal_strength: float,
    desaturate: float = 0.0,
    brightness_mult: float = 1.0,
    specular_ior: float = 0.25,
    ao_distance: float = 0.45,
    ao_factor: float = 0.46,
) -> Any:
    """复用 Poly Haven PBR 贴图（BOX 投影），支持去饱和调色、AO 暗角与物理粗糙度映射。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    mapping = _add_object_mapping(nodes, links, scale=mapping_scale, location=(-1300, 0))

    diff_node = nodes.new(type="ShaderNodeTexImage")
    diff_node.location = (-860, 260)
    diff_node.projection = "BOX"
    diff_node.projection_blend = 0.20
    diff_node.image = _load_image(tex_paths["diff"], "sRGB")
    links.new(mapping.outputs["Vector"], diff_node.inputs["Vector"])

    color_sock = diff_node.outputs["Color"]

    if desaturate > 0.0 or abs(brightness_mult - 1.0) > 1e-3:
        hsv = nodes.new(type="ShaderNodeHueSaturation")
        hsv.location = (-600, 260)
        hsv.inputs["Saturation"].default_value = max(0.0, 1.0 - desaturate)
        hsv.inputs["Value"].default_value = brightness_mult
        links.new(color_sock, hsv.inputs["Color"])
        color_sock = hsv.outputs["Color"]

    _, _, tint_a, tint_b, col_out = create_mix_color(nodes, "MIX", tint_factor, location=(-340, 260))
    links.new(color_sock, tint_a)
    tint_b.default_value = tint_rgba

    col_out = _apply_ao_crevice(
        nodes,
        links,
        col_out,
        distance=ao_distance,
        factor=ao_factor,
        location=(140, 220),
    )
    links.new(col_out, bsdf.inputs["Base Color"])

    if "rough" in tex_paths:
        rough_node = nodes.new(type="ShaderNodeTexImage")
        rough_node.location = (-860, -240)
        rough_node.projection = "BOX"
        rough_node.projection_blend = 0.20
        rough_node.image = _load_image(tex_paths["rough"], "Non-Color")
        links.new(mapping.outputs["Vector"], rough_node.inputs["Vector"])

        mr = nodes.new(type="ShaderNodeMapRange")
        mr.location = (-360, -220)
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.0
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = rough_range[0]
        mr.inputs["To Max"].default_value = rough_range[1]
        links.new(rough_node.outputs["Color"], mr.inputs["Value"])
        links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])
    else:
        set_bsdf_input(bsdf, "Roughness", sum(rough_range) * 0.5)

    if "nor_gl" in tex_paths and normal_strength > 0.0:
        nor_node = nodes.new(type="ShaderNodeTexImage")
        nor_node.location = (-860, -540)
        nor_node.projection = "BOX"
        nor_node.projection_blend = 0.20
        nor_node.image = _load_image(tex_paths["nor_gl"], "Non-Color")
        links.new(mapping.outputs["Vector"], nor_node.inputs["Vector"])

        normal_map = nodes.new(type="ShaderNodeNormalMap")
        normal_map.location = (-360, -500)
        normal_map.inputs["Strength"].default_value = normal_strength
        links.new(nor_node.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", specular_ior)
    return mat


def _create_wall_white(pbr_cache: Dict[str, Dict[str, Path]]) -> Any:
    """现代室内哑光微暖白乳胶漆墙面（带微细滚涂质感与墙角 AO）。"""
    if "white_wall" in pbr_cache:
        return _build_pbr_tinted(
            "wall_white",
            pbr_cache["white_wall"],
            mapping_scale=(0.55, 0.55, 0.55),
            tint_rgba=(0.75, 0.755, 0.755, 1.0),
            tint_factor=0.76,
            rough_range=(0.86, 0.95),
            normal_strength=0.10,
            desaturate=0.75,
            brightness_mult=1.06,
            specular_ior=0.16,
            ao_distance=0.55,
            ao_factor=0.50,
        )

    mat, nodes, links, bsdf, _ = _reset_material("wall_white")
    mapping = _add_object_mapping(nodes, links, scale=(1.5, 1.5, 1.5), location=(-1080, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-680, 120)
    noise.inputs["Scale"].default_value = 38.0
    noise.inputs["Detail"].default_value = 6.0
    noise.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-340, 180)
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[0].color = (0.70, 0.705, 0.71, 1.0)
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = (0.76, 0.765, 0.768, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.55, factor=0.50, location=(80, 180))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.90)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.16)

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (180, -220)
    bump.inputs["Strength"].default_value = 0.04
    bump.inputs["Distance"].default_value = 0.003
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _create_ceiling_oneway(name: str = "ceiling_oneway", emissive_strength: float = 0.0) -> Any:
    """单向可见哑光白吊顶/灯罩：室内仰视实体（或发光）且物理遮光；顶部俯视（cam_top）透明直视室内。"""
    mat, nodes, links, bsdf, output = _reset_material(name)
    mat.use_backface_culling = True

    rgb = nodes.new(type="ShaderNodeRGB")
    rgb.location = (-280, 220)
    rgb.outputs[0].default_value = (0.74, 0.745, 0.75, 1.0)

    col_out = _apply_ao_crevice(nodes, links, rgb.outputs[0], distance=0.45, factor=0.40, location=(140, 220))
    links.new(col_out, bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.90 if emissive_strength <= 0.0 else 0.25)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.16)
    if emissive_strength > 0.0:
        set_bsdf_input(bsdf, "Emission Color", (0.95, 0.97, 1.0, 1.0))
        set_bsdf_input(bsdf, "Emission Strength", emissive_strength)

    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (180, -260)
    lp = nodes.new(type="ShaderNodeLightPath")
    lp.location = (180, -440)

    math_mul = nodes.new(type="ShaderNodeMath")
    math_mul.operation = "MULTIPLY"
    math_mul.location = (440, -320)
    links.new(geom.outputs["Backfacing"], math_mul.inputs[0])
    links.new(lp.outputs["Is Camera Ray"], math_mul.inputs[1])

    transp = nodes.new(type="ShaderNodeBsdfTransparent")
    transp.location = (560, -220)

    mix_shader = nodes.new(type="ShaderNodeMixShader")
    mix_shader.location = (780, 0)
    links.new(math_mul.outputs["Value"], mix_shader.inputs["Fac"])
    links.new(bsdf.outputs["BSDF"], mix_shader.inputs[1])
    links.new(transp.outputs["BSDF"], mix_shader.inputs[2])
    links.new(mix_shader.outputs["Shader"], output.inputs["Surface"])
    return mat


def _create_floor_wood(pbr_cache: Dict[str, Dict[str, Path]]) -> Any:
    """卧室浅冷灰橡木复合地板（真实长条木板 1.25m × 0.195m、超细 V 槽拼缝与细腻木纹）。"""
    mat, nodes, links, bsdf, _ = _reset_material("floor_wood")
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1420, 160)

    # 长条木板拼缝（直接按世界米尺：长 1.25m、宽 0.195m、细缝 2.2mm）
    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-980, 320)
    brick.offset = 0.37
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.0022
    brick.inputs["Mortar Smooth"].default_value = 0.12
    brick.inputs["Brick Width"].default_value = 1.25
    brick.inputs["Row Height"].default_value = 0.195
    brick.inputs["Color1"].default_value = (0.315, 0.310, 0.300, 1.0)
    brick.inputs["Color2"].default_value = (0.385, 0.380, 0.368, 1.0)
    brick.inputs["Mortar"].default_value = (0.21, 0.205, 0.198, 1.0)
    links.new(geom.outputs["Position"], brick.inputs["Vector"])

    # 沿 X 轴方向拉长的细腻橡木直纹
    grain_map = nodes.new(type="ShaderNodeMapping")
    grain_map.location = (-1180, -40)
    grain_map.inputs["Scale"].default_value = (1.1, 16.0, 1.0)
    links.new(geom.outputs["Position"], grain_map.inputs["Vector"])

    grain_noise = nodes.new(type="ShaderNodeTexNoise")
    grain_noise.location = (-940, -40)
    grain_noise.inputs["Scale"].default_value = 3.6
    grain_noise.inputs["Detail"].default_value = 10.0
    grain_noise.inputs["Roughness"].default_value = 0.60
    grain_noise.inputs["Distortion"].default_value = 0.9
    links.new(grain_map.outputs["Vector"], grain_noise.inputs["Vector"])

    grain_ramp = nodes.new(type="ShaderNodeValToRGB")
    grain_ramp.location = (-660, -40)
    grain_ramp.color_ramp.elements[0].position = 0.22
    grain_ramp.color_ramp.elements[0].color = (0.78, 0.775, 0.765, 1.0)
    grain_ramp.color_ramp.elements[1].position = 0.80
    grain_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    links.new(grain_noise.outputs["Fac"], grain_ramp.inputs["Fac"])

    _, _, mix_a, mix_b, col_out = create_mix_color(nodes, "MULTIPLY", 0.58, location=(-360, 220))
    links.new(brick.outputs["Color"], mix_a)
    links.new(grain_ramp.outputs["Color"], mix_b)

    if "old_wood" in pbr_cache and "diff" in pbr_cache["old_wood"]:
        pbr_map = _add_object_mapping(nodes, links, scale=(0.45, 0.95, 0.45), location=(-1280, -340))
        diff_img = nodes.new(type="ShaderNodeTexImage")
        diff_img.location = (-880, -320)
        diff_img.projection = "BOX"
        diff_img.projection_blend = 0.15
        diff_img.image = _load_image(pbr_cache["old_wood"]["diff"], "sRGB")
        links.new(pbr_map.outputs["Vector"], diff_img.inputs["Vector"])

        hsv = nodes.new(type="ShaderNodeHueSaturation")
        hsv.location = (-600, -320)
        hsv.inputs["Saturation"].default_value = 0.14
        hsv.inputs["Value"].default_value = 1.40
        links.new(diff_img.outputs["Color"], hsv.inputs["Color"])

        prev_col = col_out
        _, _, pa, pb, col_out = create_mix_color(nodes, "MULTIPLY", 0.24, location=(-120, 220))
        links.new(prev_col, pa)
        links.new(hsv.outputs["Color"], pb)

    col_out = _apply_ao_crevice(nodes, links, col_out, distance=0.45, factor=0.52, location=(180, 220))
    links.new(col_out, bsdf.inputs["Base Color"])

    mr = nodes.new(type="ShaderNodeMapRange")
    mr.location = (80, -140)
    mr.clamp = True
    mr.inputs["From Min"].default_value = 0.2
    mr.inputs["From Max"].default_value = 0.8
    mr.inputs["To Min"].default_value = 0.38
    mr.inputs["To Max"].default_value = 0.54
    links.new(grain_noise.outputs["Fac"], mr.inputs["Value"])
    links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

    bump_grain = nodes.new(type="ShaderNodeBump")
    bump_grain.location = (80, -360)
    bump_grain.inputs["Strength"].default_value = 0.06
    bump_grain.inputs["Distance"].default_value = 0.003
    links.new(grain_noise.outputs["Fac"], bump_grain.inputs["Height"])

    bump_seam = nodes.new(type="ShaderNodeBump")
    bump_seam.location = (280, -360)
    bump_seam.invert = True
    bump_seam.inputs["Strength"].default_value = 0.16
    bump_seam.inputs["Distance"].default_value = 0.004
    links.new(brick.outputs["Fac"], bump_seam.inputs["Height"])
    links.new(bump_grain.outputs["Normal"], bump_seam.inputs["Normal"])
    links.new(bump_seam.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.36)
    return mat


def _create_tile_marble(
    name: str,
    base_light: Tuple[float, float, float, float],
    base_vein: Tuple[float, float, float, float],
    mortar_rgba: Tuple[float, float, float, float],
    rough_range: Tuple[float, float],
    brick_w: float = 0.60,
    row_h: float = 0.60,
    vertical_wall: bool = False,
    coat_weight: float = 0.16,
) -> Any:
    """厨房/玄关/卫生间大理石纹瓷砖（竖墙采用 (X+Y, Z) 坐标映射确保横竖砖缝齐全）。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)

    if vertical_wall:
        pos_3d, tile_vec = _add_wall_planar_vector(nodes, links, location=(-1460, 0))
    else:
        geom = nodes.new(type="ShaderNodeNewGeometry")
        geom.location = (-1320, 0)
        pos_3d = geom.outputs["Position"]
        tile_vec = geom.outputs["Position"]

    vein_noise = nodes.new(type="ShaderNodeTexNoise")
    vein_noise.location = (-860, 260)
    vein_noise.inputs["Scale"].default_value = 2.4
    vein_noise.inputs["Detail"].default_value = 8.0
    vein_noise.inputs["Roughness"].default_value = 0.65
    vein_noise.inputs["Distortion"].default_value = 1.9
    links.new(pos_3d, vein_noise.inputs["Vector"])

    vein_ramp = nodes.new(type="ShaderNodeValToRGB")
    vein_ramp.location = (-560, 260)
    vein_ramp.color_ramp.elements[0].position = 0.30
    vein_ramp.color_ramp.elements[0].color = base_vein
    vein_ramp.color_ramp.elements[1].position = 0.72
    vein_ramp.color_ramp.elements[1].color = base_light
    links.new(vein_noise.outputs["Fac"], vein_ramp.inputs["Fac"])

    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-860, -120)
    brick.offset = 0.0
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.004
    brick.inputs["Mortar Smooth"].default_value = 0.12
    brick.inputs["Brick Width"].default_value = brick_w
    brick.inputs["Row Height"].default_value = row_h
    brick.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
    brick.inputs["Color2"].default_value = (0.96, 0.965, 0.97, 1.0)
    brick.inputs["Mortar"].default_value = mortar_rgba
    links.new(tile_vec, brick.inputs["Vector"])

    _, _, ma, mb, col_out = create_mix_color(nodes, "MULTIPLY", 0.90, location=(-240, 220))
    links.new(vein_ramp.outputs["Color"], ma)
    links.new(brick.outputs["Color"], mb)

    col_out = _apply_ao_crevice(nodes, links, col_out, distance=0.40, factor=0.46, location=(140, 220))
    links.new(col_out, bsdf.inputs["Base Color"])

    mr = nodes.new(type="ShaderNodeMapRange")
    mr.location = (60, -140)
    mr.clamp = True
    mr.inputs["From Min"].default_value = 0.0
    mr.inputs["From Max"].default_value = 1.0
    mr.inputs["To Min"].default_value = rough_range[0]
    mr.inputs["To Max"].default_value = rough_range[1]
    links.new(vein_noise.outputs["Fac"], mr.inputs["Value"])
    links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (220, -320)
    bump.invert = True
    bump.inputs["Strength"].default_value = 0.22
    bump.inputs["Distance"].default_value = 0.004
    links.new(brick.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.45)
    set_bsdf_input(bsdf, "Coat Weight", coat_weight)
    set_bsdf_input(bsdf, "Coat Roughness", 0.14)
    return mat


def _create_quartz_countertop() -> Any:
    """厨房浅白微颗粒石英石台面。"""
    mat, nodes, links, bsdf, _ = _reset_material("countertop_quartz")
    mapping = _add_object_mapping(nodes, links, scale=(8.0, 8.0, 8.0), location=(-1100, 0))

    speck = nodes.new(type="ShaderNodeTexNoise")
    speck.location = (-680, 160)
    speck.inputs["Scale"].default_value = 42.0
    speck.inputs["Detail"].default_value = 8.0
    speck.inputs["Roughness"].default_value = 0.72
    links.new(mapping.outputs["Vector"], speck.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-360, 160)
    ramp.color_ramp.elements[0].position = 0.36
    ramp.color_ramp.elements[0].color = (0.58, 0.59, 0.58, 1.0)
    ramp.color_ramp.elements[1].position = 0.68
    ramp.color_ramp.elements[1].color = (0.76, 0.765, 0.75, 1.0)
    links.new(speck.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.28, factor=0.46, location=(100, 160))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.16)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.50)
    set_bsdf_input(bsdf, "Coat Weight", 0.22)
    return mat


def _create_desk_marble() -> Any:
    """电脑桌浅冷灰大理石纹台面（还原 IMG20261227133633 斜向自然石纹）。"""
    mat, nodes, links, bsdf, _ = _reset_material("desk_marble_grey")
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1320, 0)
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (-1120, 0)
    mapping.inputs["Scale"].default_value = (2.4, 1.5, 2.4)
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, 0.42)
    links.new(geom.outputs["Position"], mapping.inputs["Vector"])

    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-740, 180)
    noise.inputs["Scale"].default_value = 3.4
    noise.inputs["Detail"].default_value = 10.0
    noise.inputs["Roughness"].default_value = 0.66
    noise.inputs["Distortion"].default_value = 2.6
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-400, 180)
    ramp.color_ramp.elements[0].position = 0.30
    ramp.color_ramp.elements[0].color = (0.28, 0.295, 0.305, 1.0)
    elem_mid = ramp.color_ramp.elements.new(0.54)
    elem_mid.color = (0.48, 0.50, 0.51, 1.0)
    ramp.color_ramp.elements[2].position = 0.78
    ramp.color_ramp.elements[2].color = (0.68, 0.69, 0.70, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.25, factor=0.48, location=(100, 180))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.24)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.45)
    set_bsdf_input(bsdf, "Coat Weight", 0.14)
    return mat


def _create_fabric(
    name: str,
    color_a: Tuple[float, float, float, float],
    color_b: Tuple[float, float, float, float],
    weave_scale: float = 130.0,
    roughness: float = 0.90,
    sheen: float = 0.42,
    bump_strength: float = 0.14,
    ao_dist: float = 0.28,
    ao_factor: float = 0.58,
) -> Any:
    """极低反光纯棉/绒布/遮光布室内织物材质（彻底杜绝塑料反光，强化褶皱 AO 与布面织纹）。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1240, 0)

    macro = nodes.new(type="ShaderNodeTexNoise")
    macro.location = (-760, 220)
    macro.inputs["Scale"].default_value = 4.2
    macro.inputs["Detail"].default_value = 6.0
    links.new(geom.outputs["Position"], macro.inputs["Vector"])

    weave = nodes.new(type="ShaderNodeTexNoise")
    weave.location = (-760, -100)
    weave.inputs["Scale"].default_value = weave_scale
    weave.inputs["Detail"].default_value = 8.0
    weave.inputs["Roughness"].default_value = 0.78
    links.new(geom.outputs["Position"], weave.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-440, 220)
    ramp.color_ramp.elements[0].position = 0.24
    ramp.color_ramp.elements[0].color = color_a
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = color_b
    links.new(macro.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=ao_dist, factor=ao_factor, location=(100, 220))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", roughness)
    set_bsdf_input(bsdf, "Sheen Weight", sheen)
    set_bsdf_input(bsdf, "Sheen Roughness", 0.62)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.06)

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (200, -200)
    bump.inputs["Strength"].default_value = bump_strength
    bump.inputs["Distance"].default_value = 0.003
    links.new(weave.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _create_matte_cabinet(
    name: str,
    rgba: Tuple[float, float, float, float],
    roughness: float = 0.42,
    specular: float = 0.34,
    ao_factor: float = 0.45,
) -> Any:
    """柜门/木门/床架哑光烤漆与三聚氰胺板材质（带 AO 接缝暗影）。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    rgb = nodes.new(type="ShaderNodeRGB")
    rgb.location = (-280, 220)
    rgb.outputs[0].default_value = rgba

    col_out = _apply_ao_crevice(nodes, links, rgb.outputs[0], distance=0.32, factor=ao_factor, location=(120, 220))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", roughness)
    set_bsdf_input(bsdf, "Specular IOR Level", specular)
    return mat


def _create_metal(
    name: str,
    rgba: Tuple[float, float, float, float],
    metallic: float = 0.92,
    roughness: float = 0.25,
) -> Any:
    mat, _, _, bsdf, _ = _reset_material(name)
    set_bsdf_input(bsdf, "Base Color", rgba)
    set_bsdf_input(bsdf, "Metallic", metallic)
    set_bsdf_input(bsdf, "Roughness", roughness)
    return mat


def _create_arch_glass() -> Any:
    """建筑清玻：相机可见微弱玻璃质感，对阴影和漫射天光完全透明无噪点。"""
    mat, nodes, links, bsdf, output = _reset_material("glass_window")
    set_bsdf_input(bsdf, "Base Color", (0.94, 0.97, 0.98, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.02)
    set_bsdf_input(bsdf, "IOR", 1.50)
    set_bsdf_input(bsdf, "Transmission Weight", 0.92)

    transp = nodes.new(type="ShaderNodeBsdfTransparent")
    transp.location = (560, -240)
    transp.inputs["Color"].default_value = (0.97, 0.985, 0.995, 1.0)

    lp = nodes.new(type="ShaderNodeLightPath")
    lp.location = (220, -340)

    math_max = nodes.new(type="ShaderNodeMath")
    math_max.operation = "MAXIMUM"
    math_max.location = (440, -340)
    links.new(lp.outputs["Is Shadow Ray"], math_max.inputs[0])
    links.new(lp.outputs["Is Diffuse Ray"], math_max.inputs[1])

    mix_s = nodes.new(type="ShaderNodeMixShader")
    mix_s.location = (780, 0)
    links.new(math_max.outputs["Value"], mix_s.inputs["Fac"])
    links.new(bsdf.outputs["BSDF"], mix_s.inputs[1])
    links.new(transp.outputs["BSDF"], mix_s.inputs[2])
    links.new(mix_s.outputs["Shader"], output.inputs["Surface"])
    return mat


def _create_frosted_glass() -> Any:
    mat, _, _, bsdf, _ = _reset_material("glass_frosted")
    set_bsdf_input(bsdf, "Base Color", (0.72, 0.78, 0.79, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.38)
    set_bsdf_input(bsdf, "Transmission Weight", 0.55)
    set_bsdf_input(bsdf, "IOR", 1.48)
    return mat


def _create_smoked_glass() -> Any:
    """炒锅玻璃盖与洗衣机半透茶黑上盖。"""
    mat, _, _, bsdf, _ = _reset_material("glass_dark_smoke")
    set_bsdf_input(bsdf, "Base Color", (0.04, 0.045, 0.05, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.08)
    set_bsdf_input(bsdf, "Transmission Weight", 0.45)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.65)
    return mat


def _create_polka_mat() -> Any:
    """卫生间门口红棕色白色波点地垫。"""
    mat, nodes, links, bsdf, _ = _reset_material("mat_polka_red")
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1260, 160)
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (-1040, 160)
    mapping.inputs["Scale"].default_value = (13.0, 13.0, 13.0)
    links.new(geom.outputs["Position"], mapping.inputs["Vector"])

    vor = nodes.new(type="ShaderNodeTexVoronoi")
    vor.location = (-740, 160)
    vor.inputs["Scale"].default_value = 1.0
    vor.inputs["Randomness"].default_value = 0.0
    links.new(mapping.outputs["Vector"], vor.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-400, 160)
    ramp.color_ramp.elements[0].position = 0.16
    ramp.color_ramp.elements[0].color = (0.78, 0.76, 0.72, 1.0)
    ramp.color_ramp.elements[1].position = 0.21
    ramp.color_ramp.elements[1].color = (0.31, 0.072, 0.040, 1.0)
    links.new(vor.outputs["Distance"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.20, factor=0.45, location=(100, 160))
    links.new(col_out, bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.92)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.08)
    return mat


def _create_wood_tone(name: str, col_dark: Tuple[float, float, float, float], col_light: Tuple[float, float, float, float], roughness: float = 0.50) -> Any:
    mat, nodes, links, bsdf, _ = _reset_material(name)
    mapping = _add_object_mapping(nodes, links, scale=(6.0, 1.6, 1.6), location=(-1050, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-660, 140)
    noise.inputs["Scale"].default_value = 4.0
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Distortion"].default_value = 1.2
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-340, 140)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = col_dark
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = col_light
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.22, factor=0.42, location=(100, 140))
    links.new(col_out, bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", roughness)
    return mat


def _create_emissive(
    name: str,
    rgba: Tuple[float, float, float, float],
    strength: float,
    base_rgba: Tuple[float, float, float, float] = (0.9, 0.9, 0.9, 1.0),
) -> Any:
    mat, _, _, bsdf, _ = _reset_material(name)
    set_bsdf_input(bsdf, "Base Color", base_rgba)
    set_bsdf_input(bsdf, "Roughness", 0.20)
    set_bsdf_input(bsdf, "Emission Color", rgba)
    set_bsdf_input(bsdf, "Emission Strength", strength)
    return mat


def _create_laptop_screen(inputs_tex: Dict[str, Path]) -> Any:
    """笔记本深色代码 IDE 屏幕（按 (Y, Z) 映射生成清晰横向深色编辑器与侧边栏，无竖条纹；支持 inputs/screen_laptop.*）。"""
    mat, nodes, links, bsdf, _ = _reset_material("laptop_screen_glow")
    tex_path = inputs_tex.get("screen_laptop") or inputs_tex.get("detail_laptop")
    if tex_path is not None:
        tex = nodes.new(type="ShaderNodeTexImage")
        tex.location = (-400, 100)
        tex.image = _load_image(tex_path, "sRGB")
        links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        if bsdf.inputs.get("Emission Color") is not None:
            links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
        set_bsdf_input(bsdf, "Emission Strength", 1.2)
        set_bsdf_input(bsdf, "Roughness", 0.10)
        return mat

    # 使用世界坐标 (Y, Z) 构建自然横向深色编辑器 UI（顶部标题栏 + 左侧文件树 + 主代码区行块）
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1380, 120)
    sep = nodes.new(type="ShaderNodeSeparateXYZ")
    sep.location = (-1180, 120)
    links.new(geom.outputs["Position"], sep.inputs["Vector"])

    # 将屏幕局部范围 Y ∈ [4.89, 5.21], Z ∈ [0.79, 0.99] 映射到 [0, 1]
    mr_u = nodes.new(type="ShaderNodeMapRange")
    mr_u.clamp = True
    mr_u.location = (-960, 220)
    mr_u.inputs["From Min"].default_value = 4.89
    mr_u.inputs["From Max"].default_value = 5.21
    mr_u.inputs["To Min"].default_value = 0.0
    mr_u.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Y"], mr_u.inputs["Value"])

    mr_v = nodes.new(type="ShaderNodeMapRange")
    mr_v.clamp = True
    mr_v.location = (-960, -20)
    mr_v.inputs["From Min"].default_value = 0.79
    mr_v.inputs["From Max"].default_value = 0.99
    mr_v.inputs["To Min"].default_value = 0.0
    mr_v.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Z"], mr_v.inputs["Value"])

    comb = nodes.new(type="ShaderNodeCombineXYZ")
    comb.location = (-740, 100)
    links.new(mr_u.outputs["Result"], comb.inputs["X"])
    links.new(mr_v.outputs["Result"], comb.inputs["Y"])

    # 横向文本行纹（细长水平条块，模拟暗黑主题文档与聊天输出）
    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-500, 140)
    brick.offset = 0.35
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.012
    brick.inputs["Mortar Smooth"].default_value = 0.25
    brick.inputs["Brick Width"].default_value = 0.22
    brick.inputs["Row Height"].default_value = 0.036
    brick.inputs["Color1"].default_value = (0.045, 0.052, 0.068, 1.0)
    brick.inputs["Color2"].default_value = (0.15, 0.175, 0.22, 1.0)
    brick.inputs["Mortar"].default_value = (0.016, 0.019, 0.026, 1.0)
    links.new(comb.outputs["Vector"], brick.inputs["Vector"])

    # 左侧暗色侧边栏遮罩 (U < 0.22)
    sidebar_ramp = nodes.new(type="ShaderNodeValToRGB")
    sidebar_ramp.location = (-500, -140)
    sidebar_ramp.color_ramp.elements[0].position = 0.21
    sidebar_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    sidebar_ramp.color_ramp.elements[1].position = 0.23
    sidebar_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    links.new(mr_u.outputs["Result"], sidebar_ramp.inputs["Fac"])

    _, mix_fac, ma, mb, ui_col = create_mix_color(nodes, "MIX", 0.5, location=(-180, 140))
    links.new(sidebar_ramp.outputs["Color"], mix_fac)
    ma.default_value = (0.022, 0.026, 0.034, 1.0)  # 左侧栏深灰蓝
    links.new(brick.outputs["Color"], mb)

    links.new(ui_col, bsdf.inputs["Base Color"])
    if bsdf.inputs.get("Emission Color") is not None:
        links.new(ui_col, bsdf.inputs["Emission Color"])
    set_bsdf_input(bsdf, "Emission Strength", 1.35)
    set_bsdf_input(bsdf, "Roughness", 0.10)
    return mat


def _create_kirby_mousepad(inputs_tex: Dict[str, Path]) -> Any:
    """电脑桌卡比鼠标垫（精确对齐世界坐标 (0.46, 5.42)，还原米底 + 粉色圆润卡比与深色文字条）。"""
    mat, nodes, links, bsdf, _ = _reset_material("mousepad_kirby")
    tex_path = inputs_tex.get("mousepad_kirby")
    if tex_path is not None:
        tex = nodes.new(type="ShaderNodeTexImage")
        tex.location = (-400, 120)
        tex.image = _load_image(tex_path, "sRGB")
        links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        set_bsdf_input(bsdf, "Roughness", 0.84)
        return mat

    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1320, 120)
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (-1080, 120)
    # 先平移再缩放：使用 POINT 类型将 (0.45, 5.41, 0.74) 映射为球心 (0, 0, 0)
    mapping.vector_type = "TEXTURE"
    mapping.inputs["Location"].default_value = (0.44, 5.41, 0.74)
    mapping.inputs["Scale"].default_value = (0.11, 0.12, 0.12)
    links.new(geom.outputs["Position"], mapping.inputs["Vector"])

    grad = nodes.new(type="ShaderNodeTexGradient")
    grad.gradient_type = "SPHERICAL"
    grad.location = (-780, 120)
    links.new(mapping.outputs["Vector"], grad.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-440, 120)
    ramp.color_ramp.elements[0].position = 0.24
    ramp.color_ramp.elements[0].color = (0.70, 0.63, 0.50, 1.0)  # 暖米底色
    ramp.color_ramp.elements[1].position = 0.32
    ramp.color_ramp.elements[1].color = (0.78, 0.42, 0.52, 1.0)  # 粉色卡比主体
    links.new(grad.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.10, factor=0.35, location=(100, 120))
    links.new(col_out, bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.86)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.10)
    return mat


def _create_exterior_city_building() -> Any:
    """窗外对侧城市高层住宅外立面（(X, Z) 竖向映射，呈现真实多层阳窗格与暖灰建筑立面）。"""
    mat, nodes, links, bsdf, _ = _reset_material("exterior_building")
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1360, 140)
    sep = nodes.new(type="ShaderNodeSeparateXYZ")
    sep.location = (-1160, 140)
    links.new(geom.outputs["Position"], sep.inputs["Vector"])

    comb = nodes.new(type="ShaderNodeCombineXYZ")
    comb.location = (-940, 140)
    links.new(sep.outputs["X"], comb.inputs["X"])
    links.new(sep.outputs["Z"], comb.inputs["Y"])

    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-640, 160)
    brick.offset = 0.0
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.28
    brick.inputs["Mortar Smooth"].default_value = 0.05
    brick.inputs["Brick Width"].default_value = 1.65
    brick.inputs["Row Height"].default_value = 1.45
    brick.inputs["Color1"].default_value = (0.14, 0.16, 0.19, 1.0)  # 深色住宅玻璃窗
    brick.inputs["Color2"].default_value = (0.28, 0.29, 0.30, 1.0)  # 百叶格栅/阳台
    brick.inputs["Mortar"].default_value = (0.58, 0.54, 0.48, 1.0)  # 暖米灰外墙梁柱
    links.new(comb.outputs["Vector"], brick.inputs["Vector"])

    links.new(brick.outputs["Color"], bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.76)
    return mat


def build_material_library(pbr_cache: Optional[Dict[str, Dict[str, Path]]] = None) -> Dict[str, Any]:
    """构建并返回现代单身公寓 v2 写实材质字典（兼容 v2.1 build_scene.py 签名）。"""
    cache = pbr_cache or {}
    inputs_tex = _discover_inputs_textures()
    if inputs_tex:
        print(f"[materials] 检测到项目 inputs/ 贴图 ({len(inputs_tex)}): {', '.join(sorted(inputs_tex.keys()))}")

    mats: Dict[str, Any] = {
        # 1. 建筑主体
        "wall_white": _create_wall_white(cache),
        "ceiling_oneway": _create_ceiling_oneway("ceiling_oneway", emissive_strength=0.0),
        "ceiling_lamp_oneway": _create_ceiling_oneway("ceiling_lamp_oneway", emissive_strength=3.0),
        "floor_wood": _create_floor_wood(cache),
        "baseboard_wood": _create_matte_cabinet("baseboard_wood", (0.35, 0.345, 0.335, 1.0), roughness=0.50),
        "tile_marble_light": _create_tile_marble(
            "tile_marble_light",
            base_light=(0.55, 0.56, 0.57, 1.0),
            base_vein=(0.40, 0.415, 0.43, 1.0),
            mortar_rgba=(0.32, 0.33, 0.34, 1.0),
            rough_range=(0.18, 0.28),
            brick_w=0.60,
            row_h=0.60,
            vertical_wall=False,
            coat_weight=0.16,
        ),
        "tile_wall_light": _create_tile_marble(
            "tile_wall_light",
            base_light=(0.60, 0.61, 0.62, 1.0),
            base_vein=(0.44, 0.455, 0.47, 1.0),
            mortar_rgba=(0.38, 0.39, 0.40, 1.0),
            rough_range=(0.20, 0.30),
            brick_w=0.60,
            row_h=0.30,
            vertical_wall=True,
            coat_weight=0.14,
        ),
        "tile_slate_dark": _create_tile_marble(
            "tile_slate_dark",
            base_light=(0.10, 0.108, 0.116, 1.0),
            base_vein=(0.052, 0.058, 0.064, 1.0),
            mortar_rgba=(0.038, 0.040, 0.044, 1.0),
            rough_range=(0.44, 0.60),
            brick_w=0.45,
            row_h=0.45,
            vertical_wall=False,
            coat_weight=0.0,
        ),
        "cabinet_dark_taupe": _create_matte_cabinet("cabinet_dark_taupe", (0.140, 0.125, 0.122, 1.0), roughness=0.46, ao_factor=0.54),
        "cabinet_cream_white": _create_matte_cabinet("cabinet_cream_white", (0.75, 0.745, 0.715, 1.0), roughness=0.40, ao_factor=0.44),
        "countertop_quartz": _create_quartz_countertop(),
        "wood_warm_oak": _create_wood_tone("wood_warm_oak", (0.34, 0.20, 0.10, 1.0), (0.56, 0.36, 0.19, 1.0), roughness=0.52),
        "wood_dark_walnut": _create_wood_tone("wood_dark_walnut", (0.048, 0.042, 0.038, 1.0), (0.105, 0.092, 0.084, 1.0), roughness=0.48),
        # 2. 金属与玻璃
        "metal_stainless": _create_metal("metal_stainless", (0.66, 0.67, 0.68, 1.0), metallic=0.92, roughness=0.26),
        "sink_dark_stainless": _create_metal("sink_dark_stainless", (0.32, 0.33, 0.34, 1.0), metallic=0.88, roughness=0.34),
        "metal_chrome": _create_metal("metal_chrome", (0.82, 0.83, 0.84, 1.0), metallic=0.98, roughness=0.09),
        "metal_dark_frame": _create_metal("metal_dark_frame", (0.042, 0.045, 0.050, 1.0), metallic=0.62, roughness=0.38),
        "metal_gold_trim": _create_metal("metal_gold_trim", (0.62, 0.47, 0.22, 1.0), metallic=0.90, roughness=0.28),
        "glass_window": _create_arch_glass(),
        "glass_frosted": _create_frosted_glass(),
        "glass_dark_smoke": _create_smoked_glass(),
        "glass_black_appliance": _create_matte_cabinet("glass_black_appliance", (0.012, 0.013, 0.016, 1.0), roughness=0.08, specular=0.62, ao_factor=0.25),
        "mirror_glass": _create_metal("mirror_glass", (0.88, 0.90, 0.90, 1.0), metallic=0.97, roughness=0.02),
        # 3. 卧室软装与纯哑光织物（彻底去塑料反光）
        "curtain_steel_blue": _create_fabric(
            "curtain_steel_blue",
            color_a=(0.082, 0.235, 0.355, 1.0),
            color_b=(0.140, 0.345, 0.485, 1.0),
            weave_scale=120.0,
            roughness=0.92,
            sheen=0.45,
            ao_dist=0.34,
            ao_factor=0.58,
        ),
        "bedsheet_slate_blue": _create_fabric(
            "bedsheet_slate_blue",
            color_a=(0.110, 0.172, 0.248, 1.0),
            color_b=(0.165, 0.242, 0.332, 1.0),
            weave_scale=160.0,
            roughness=0.90,
            sheen=0.36,
            bump_strength=0.12,
            ao_dist=0.26,
            ao_factor=0.58,
        ),
        "pillow_charcoal_grey": _create_fabric(
            "pillow_charcoal_grey",
            color_a=(0.082, 0.100, 0.130, 1.0),
            color_b=(0.128, 0.152, 0.188, 1.0),
            weave_scale=150.0,
            roughness=0.92,
            sheen=0.34,
        ),
        "cushion_cream_tufted": _create_fabric(
            "cushion_cream_tufted",
            color_a=(0.64, 0.58, 0.44, 1.0),
            color_b=(0.76, 0.71, 0.57, 1.0),
            weave_scale=130.0,
            roughness=0.93,
            sheen=0.42,
            ao_dist=0.22,
            ao_factor=0.60,
        ),
        "duvet_cream_white": _create_fabric(
            "duvet_cream_white",
            color_a=(0.67, 0.65, 0.60, 1.0),
            color_b=(0.77, 0.75, 0.70, 1.0),
            weave_scale=140.0,
            roughness=0.93,
            sheen=0.38,
            ao_dist=0.26,
            ao_factor=0.56,
        ),
        "blanket_sky_fleece": _create_fabric(
            "blanket_sky_fleece",
            color_a=(0.155, 0.295, 0.420, 1.0),
            color_b=(0.245, 0.405, 0.535, 1.0),
            weave_scale=95.0,
            roughness=0.95,
            sheen=0.52,
            bump_strength=0.22,
            ao_dist=0.26,
            ao_factor=0.58,
        ),
        "wardrobe_navy_fabric": _create_fabric(
            "wardrobe_navy_fabric",
            color_a=(0.032, 0.068, 0.132, 1.0),
            color_b=(0.052, 0.102, 0.185, 1.0),
            weave_scale=130.0,
            roughness=0.92,
            sheen=0.26,
        ),
        "sofa_dark_grey": _create_fabric(
            "sofa_dark_grey",
            color_a=(0.052, 0.056, 0.062, 1.0),
            color_b=(0.090, 0.095, 0.105, 1.0),
            weave_scale=90.0,
            roughness=0.93,
            sheen=0.30,
        ),
        "clothes_black": _create_fabric(
            "clothes_black",
            color_a=(0.022, 0.023, 0.026, 1.0),
            color_b=(0.040, 0.042, 0.046, 1.0),
            weave_scale=130.0,
            roughness=0.94,
            sheen=0.24,
        ),
        "mat_polka_red": _create_polka_mat(),
        "towel_mustard_yellow": _create_fabric(
            "towel_mustard_yellow",
            color_a=(0.64, 0.42, 0.032, 1.0),
            color_b=(0.76, 0.54, 0.055, 1.0),
            weave_scale=80.0,
            roughness=0.96,
            bump_strength=0.24,
        ),
        # 4. 书桌、家电与摆件
        "desk_marble_grey": _create_desk_marble(),
        "laptop_dark_aluminum": _create_metal("laptop_dark_aluminum", (0.14, 0.15, 0.165, 1.0), metallic=0.74, roughness=0.32),
        "laptop_screen_glow": _create_laptop_screen(inputs_tex),
        "mousepad_kirby": _create_kirby_mousepad(inputs_tex),
        "plastic_white_appliance": _create_matte_cabinet("plastic_white_appliance", (0.76, 0.765, 0.77, 1.0), roughness=0.26, specular=0.42, ao_factor=0.35),
        "ceramic_white": _create_matte_cabinet("ceramic_white", (0.80, 0.805, 0.81, 1.0), roughness=0.10, specular=0.58, ao_factor=0.30),
        "fridge_brushed_silver": _create_metal("fridge_brushed_silver", (0.36, 0.375, 0.39, 1.0), metallic=0.78, roughness=0.34),
        "plastic_blue": _create_matte_cabinet("plastic_blue", (0.045, 0.165, 0.46, 1.0), roughness=0.38, ao_factor=0.40),
        "plastic_beige": _create_matte_cabinet("plastic_beige", (0.62, 0.56, 0.44, 1.0), roughness=0.44, ao_factor=0.44),
        "figure_pink_pastel": _create_matte_cabinet("figure_pink_pastel", (0.78, 0.42, 0.54, 1.0), roughness=0.36, ao_factor=0.36),
        "anime_accent_magenta": _create_matte_cabinet("anime_accent_magenta", (0.66, 0.18, 0.36, 1.0), roughness=0.36, ao_factor=0.36),
        "figure_skin_ivory": _create_matte_cabinet("figure_skin_ivory", (0.80, 0.68, 0.62, 1.0), roughness=0.42, ao_factor=0.32),
        "cardboard_kraft": _create_matte_cabinet("cardboard_kraft", (0.38, 0.25, 0.14, 1.0), roughness=0.90, specular=0.12, ao_factor=0.50),
        "carton_red": _create_matte_cabinet("carton_red", (0.48, 0.085, 0.065, 1.0), roughness=0.60, ao_factor=0.44),
        "bottle_amber": _create_matte_cabinet("bottle_amber", (0.58, 0.30, 0.04, 1.0), roughness=0.16, specular=0.55, ao_factor=0.30),
        "bottle_pink": _create_matte_cabinet("bottle_pink", (0.72, 0.34, 0.44, 1.0), roughness=0.34, ao_factor=0.36),
        "bottle_green_pack": _create_matte_cabinet("bottle_green_pack", (0.08, 0.38, 0.18, 1.0), roughness=0.32, ao_factor=0.36),
        "suitcase_black_fabric": _create_fabric(
            "suitcase_black_fabric",
            color_a=(0.028, 0.030, 0.035, 1.0),
            color_b=(0.050, 0.054, 0.060, 1.0),
            weave_scale=120.0,
            roughness=0.84,
            sheen=0.18,
        ),
        "light_emissive_cool": _create_emissive("light_emissive_cool", (0.94, 0.96, 1.0, 1.0), strength=3.0),
        "display_led_glow": _create_emissive("display_led_glow", (0.85, 0.95, 1.0, 1.0), strength=2.6, base_rgba=(0.05, 0.06, 0.07, 1.0)),
        "exterior_building": _create_exterior_city_building(),
    }

    print(f"[materials] my_bedroom v2 精修材质库构建完成（共 {len(mats)} 个写实材质，Poly Haven 缓存命中={len(cache)}）")
    return mats
