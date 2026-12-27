"""Blender 4.2 写实材质库（v2.1）：加入 AO 墙角脏迹、Z 高度潮湿渐变、深青凿面石与自然细节材质。

严格遵守 Blender 4.2 LTS 节点规范：
- 噪声节点统一使用 ShaderNodeTexNoise；
- 混合节点统一使用 ShaderNodeMix + data_type='RGBA'，并按 socket type 选取；
- Principled BSDF 仅通过 set_bsdf_input 安全赋值 4.2 合法接口名。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def set_bsdf_input(bsdf: Any, name: str, value: Any) -> bool:
    """安全设置 Principled BSDF 输入值，避免 socket 名称变化导致的运行时崩溃。"""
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
    """创建 Blender 4.2 兼容的颜色混合节点。

    返回: (node, fac_input, a_rgba_input, b_rgba_input, rgba_output)
    """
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
    distance: float = 0.45,
    factor: float = 0.55,
    dark_tint: Tuple[float, float, float, float] = (0.30, 0.29, 0.27, 1.0),
    location: Tuple[float, float] = (160, 260),
) -> Any:
    """在墙角、砖缝与接触处叠加真实 AO 环境遮蔽暗影，去除一尘不染 CG 感。"""
    ao = nodes.new(type="ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.location = (location[0] - 320, location[1] + 220)
    ao.inputs["Distance"].default_value = distance

    ao_ramp = nodes.new(type="ShaderNodeValToRGB")
    ao_ramp.location = (location[0] - 120, location[1] + 220)
    ao_ramp.color_ramp.elements[0].position = 0.12
    ao_ramp.color_ramp.elements[0].color = dark_tint
    ao_ramp.color_ramp.elements[1].position = 0.88
    ao_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    links.new(ao.outputs["AO"], ao_ramp.inputs["Fac"])

    _, _, mix_a, mix_b, mix_out = create_mix_color(nodes, "MULTIPLY", factor, location=location)
    links.new(color_out, mix_a)
    links.new(ao_ramp.outputs["Color"], mix_b)
    return mix_out


def _apply_z_dampness(
    nodes: Any,
    links: Any,
    color_out: Any,
    z_max: float = 0.65,
    bottom_brightness: float = 0.64,
    factor: float = 0.40,
    location: Tuple[float, float] = (280, 180),
) -> Any:
    """基于世界高度 Z 叠加墙根/水缸底部自然潮湿暗化渐变。"""
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (location[0] - 540, location[1] + 380)
    sep = nodes.new(type="ShaderNodeSeparateXYZ")
    sep.location = (location[0] - 340, location[1] + 380)
    links.new(geom.outputs["Position"], sep.inputs["Vector"])

    mr = nodes.new(type="ShaderNodeMapRange")
    mr.clamp = True
    mr.location = (location[0] - 140, location[1] + 380)
    mr.inputs["From Min"].default_value = 0.0
    mr.inputs["From Max"].default_value = z_max
    mr.inputs["To Min"].default_value = bottom_brightness
    mr.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Z"], mr.inputs["Value"])

    _, _, mix_a, mix_b, mix_out = create_mix_color(nodes, "MULTIPLY", factor, location=location)
    links.new(color_out, mix_a)
    links.new(mr.outputs["Result"], mix_b)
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
    output.location = (920, 0)
    bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    bsdf.location = (560, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat, nodes, links, bsdf, output


def _add_object_mapping(
    nodes: Any,
    links: Any,
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    location: Tuple[float, float] = (-1180, 0),
) -> Any:
    """创建基于 Object 坐标的纹理映射节点。"""
    tex_coord = nodes.new(type="ShaderNodeTexCoord")
    tex_coord.location = (location[0], location[1])
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (location[0] + 200, location[1])
    mapping.inputs["Scale"].default_value = scale
    links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
    return mapping


def _load_image(path: Path, colorspace: str) -> Any:
    import bpy

    img = bpy.data.images.load(str(path), check_existing=True)
    try:
        img.colorspace_settings.name = colorspace
    except Exception:
        pass
    return img


def _build_pbr_material(
    name: str,
    tex_paths: Dict[str, Path],
    mapping_scale: Tuple[float, float, float],
    tint_rgba: Tuple[float, float, float, float],
    tint_factor: float,
    rough_range: Tuple[float, float],
    normal_strength: float,
    specular_ior: float = 0.35,
    weather_strength: float = 0.22,
    ao_distance: float = 0.45,
    ao_factor: float = 0.55,
    z_damp_max: float = 0.0,
    z_damp_factor: float = 0.38,
    subtle_moss: bool = False,
) -> Any:
    """基于 BOX 投影构建真实 PBR 贴图材质，叠加 AO 脏迹与可选墙根潮湿/微苔。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    mapping = _add_object_mapping(nodes, links, scale=mapping_scale, location=(-1280, 0))

    diff_node = nodes.new(type="ShaderNodeTexImage")
    diff_node.location = (-780, 260)
    diff_node.projection = "BOX"
    diff_node.projection_blend = 0.25
    diff_node.image = _load_image(tex_paths["diff"], "sRGB")
    links.new(mapping.outputs["Vector"], diff_node.inputs["Vector"])

    _, _, tint_a, tint_b, tint_out = create_mix_color(nodes, "MULTIPLY", tint_factor, location=(-460, 260))
    links.new(diff_node.outputs["Color"], tint_a)
    tint_b.default_value = tint_rgba

    weather_noise = nodes.new(type="ShaderNodeTexNoise")
    weather_noise.location = (-780, -40)
    weather_noise.inputs["Scale"].default_value = 0.9
    weather_noise.inputs["Detail"].default_value = 6.0
    weather_noise.inputs["Roughness"].default_value = 0.68
    links.new(mapping.outputs["Vector"], weather_noise.inputs["Vector"])

    weather_ramp = nodes.new(type="ShaderNodeValToRGB")
    weather_ramp.location = (-460, -40)
    weather_ramp.color_ramp.elements[0].position = 0.26
    weather_ramp.color_ramp.elements[0].color = (0.64, 0.63, 0.60, 1.0)
    weather_ramp.color_ramp.elements[1].position = 0.78
    weather_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    links.new(weather_noise.outputs["Fac"], weather_ramp.inputs["Fac"])

    _, _, col_a, col_b, col_out = create_mix_color(nodes, "MULTIPLY", weather_strength, location=(-160, 220))
    links.new(tint_out, col_a)
    links.new(weather_ramp.outputs["Color"], col_b)

    # 极克制的暗青苔斑点（仅用于凿面石，绝不铺成大块抹茶绿）
    if subtle_moss:
        moss_noise = nodes.new(type="ShaderNodeTexNoise")
        moss_noise.location = (-520, 480)
        moss_noise.inputs["Scale"].default_value = 3.8
        moss_noise.inputs["Detail"].default_value = 8.0
        moss_noise.inputs["Roughness"].default_value = 0.72
        links.new(mapping.outputs["Vector"], moss_noise.inputs["Vector"])

        moss_ramp = nodes.new(type="ShaderNodeValToRGB")
        moss_ramp.location = (-260, 480)
        moss_ramp.color_ramp.elements[0].position = 0.68
        moss_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        moss_ramp.color_ramp.elements[1].position = 0.82
        moss_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        links.new(moss_noise.outputs["Fac"], moss_ramp.inputs["Fac"])

        _, m_fac, ma, mb, col_out_moss = create_mix_color(nodes, "MIX", 0.0, location=(20, 260))
        links.new(moss_ramp.outputs["Color"], m_fac)
        links.new(col_out, ma)
        mb.default_value = (0.075, 0.098, 0.062, 1.0)
        col_out = col_out_moss

    # 叠合 AO 环境光遮蔽暗角
    col_out = _apply_ao_crevice(
        nodes,
        links,
        col_out,
        distance=ao_distance,
        factor=ao_factor,
        location=(190, 220),
    )

    # 可选墙根潮湿暗化
    if z_damp_max > 0.0:
        col_out = _apply_z_dampness(
            nodes,
            links,
            col_out,
            z_max=z_damp_max,
            bottom_brightness=0.62,
            factor=z_damp_factor,
            location=(360, 200),
        )

    links.new(col_out, bsdf.inputs["Base Color"])

    if "rough" in tex_paths:
        rough_node = nodes.new(type="ShaderNodeTexImage")
        rough_node.location = (-780, -340)
        rough_node.projection = "BOX"
        rough_node.projection_blend = 0.25
        rough_node.image = _load_image(tex_paths["rough"], "Non-Color")
        links.new(mapping.outputs["Vector"], rough_node.inputs["Vector"])

        mr = nodes.new(type="ShaderNodeMapRange")
        mr.location = (-260, -280)
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.0
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = rough_range[0]
        mr.inputs["To Max"].default_value = rough_range[1]
        links.new(rough_node.outputs["Color"], mr.inputs["Value"])
        links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])
    else:
        set_bsdf_input(bsdf, "Roughness", sum(rough_range) * 0.5)

    if "nor_gl" in tex_paths:
        nor_node = nodes.new(type="ShaderNodeTexImage")
        nor_node.location = (-780, -640)
        nor_node.projection = "BOX"
        nor_node.projection_blend = 0.25
        nor_node.image = _load_image(tex_paths["nor_gl"], "Non-Color")
        links.new(mapping.outputs["Vector"], nor_node.inputs["Vector"])

        normal_map = nodes.new(type="ShaderNodeNormalMap")
        normal_map.location = (-260, -560)
        normal_map.inputs["Strength"].default_value = normal_strength
        links.new(nor_node.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", specular_ior)
    return mat


def _create_white_wall_proc() -> Any:
    """回退用精调江南粉白墙（叠加 AO 脏迹与墙根潮湿）。"""
    mat, nodes, links, bsdf, _ = _reset_material("white_wall")
    mapping = _add_object_mapping(nodes, links, scale=(0.8, 0.8, 0.8), location=(-1150, 0))
    noise_macro = nodes.new(type="ShaderNodeTexNoise")
    noise_macro.location = (-700, 220)
    noise_macro.inputs["Scale"].default_value = 1.5
    noise_macro.inputs["Detail"].default_value = 6.0
    noise_macro.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], noise_macro.inputs["Vector"])

    noise_fine = nodes.new(type="ShaderNodeTexNoise")
    noise_fine.location = (-700, -120)
    noise_fine.inputs["Scale"].default_value = 28.0
    noise_fine.inputs["Detail"].default_value = 8.0
    noise_fine.inputs["Roughness"].default_value = 0.72
    links.new(mapping.outputs["Vector"], noise_fine.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-360, 220)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.46, 0.43, 0.39, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.70, 0.67, 0.61, 1.0)
    links.new(noise_macro.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.55, factor=0.55, location=(-40, 200))
    col_out = _apply_z_dampness(nodes, links, col_out, z_max=0.75, factor=0.42, location=(220, 200))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.89)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (180, -240)
    bump.inputs["Strength"].default_value = 0.26
    bump.inputs["Distance"].default_value = 0.015
    links.new(noise_fine.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.24)
    return mat


def _create_bluestone_proc(name: str = "bluestone", dark_mult: float = 1.0) -> Any:
    """回退用沉郁冷灰青石板。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    mapping = _add_object_mapping(nodes, links, scale=(0.95, 0.95, 0.95), location=(-1200, 0))
    noise_warp = nodes.new(type="ShaderNodeTexNoise")
    noise_warp.location = (-900, -180)
    noise_warp.inputs["Scale"].default_value = 6.2
    noise_warp.inputs["Detail"].default_value = 6.0
    links.new(mapping.outputs["Vector"], noise_warp.inputs["Vector"])

    _, _, vec_a, vec_b, vec_out = create_mix_color(nodes, "LINEAR_LIGHT", 0.03, location=(-680, 120))
    links.new(mapping.outputs["Vector"], vec_a)
    links.new(noise_warp.outputs["Color"], vec_b)

    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-440, 160)
    brick.offset = 0.5
    brick.inputs["Scale"].default_value = 1.8
    brick.inputs["Mortar Size"].default_value = 0.018
    brick.inputs["Mortar Smooth"].default_value = 0.2
    brick.inputs["Brick Width"].default_value = 0.95
    brick.inputs["Row Height"].default_value = 0.48
    brick.inputs["Color1"].default_value = (0.075 * dark_mult, 0.088 * dark_mult, 0.098 * dark_mult, 1.0)
    brick.inputs["Color2"].default_value = (0.125 * dark_mult, 0.140 * dark_mult, 0.148 * dark_mult, 1.0)
    brick.inputs["Mortar"].default_value = (0.035, 0.038, 0.036, 1.0)
    links.new(vec_out, brick.inputs["Vector"])

    col_out = _apply_ao_crevice(nodes, links, brick.outputs["Color"], distance=0.45, factor=0.60, location=(-60, 180))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.72)
    bump_mortar = nodes.new(type="ShaderNodeBump")
    bump_mortar.location = (180, -240)
    bump_mortar.invert = True
    bump_mortar.inputs["Strength"].default_value = 0.65
    bump_mortar.inputs["Distance"].default_value = 0.025
    links.new(brick.outputs["Fac"], bump_mortar.inputs["Height"])
    links.new(bump_mortar.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.40)
    return mat


def _create_old_wood_proc() -> Any:
    """回退用深胡桃旧木。"""
    mat, nodes, links, bsdf, _ = _reset_material("old_wood")
    mapping = _add_object_mapping(nodes, links, scale=(4.5, 1.4, 0.9), location=(-1100, 0))
    noise_grain = nodes.new(type="ShaderNodeTexNoise")
    noise_grain.location = (-660, 160)
    noise_grain.inputs["Scale"].default_value = 3.8
    noise_grain.inputs["Detail"].default_value = 10.0
    noise_grain.inputs["Roughness"].default_value = 0.62
    noise_grain.inputs["Distortion"].default_value = 1.6
    links.new(mapping.outputs["Vector"], noise_grain.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-340, 180)
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.032, 0.018, 0.011, 1.0)
    elem_mid = ramp.color_ramp.elements.new(0.55)
    elem_mid.color = (0.075, 0.042, 0.024, 1.0)
    ramp.color_ramp.elements[2].position = 0.85
    ramp.color_ramp.elements[2].color = (0.14, 0.085, 0.048, 1.0)
    links.new(noise_grain.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.30, factor=0.55, location=(0, 180))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.74)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (180, -240)
    bump.inputs["Strength"].default_value = 0.40
    bump.inputs["Distance"].default_value = 0.012
    links.new(noise_grain.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.34)
    return mat


def _create_dark_tile_proc() -> Any:
    """回退用深冷灰黛瓦。"""
    mat, nodes, links, bsdf, _ = _reset_material("dark_tile")
    mapping = _add_object_mapping(nodes, links, scale=(2.4, 2.4, 2.4), location=(-1100, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-660, 140)
    noise.inputs["Scale"].default_value = 4.5
    noise.inputs["Detail"].default_value = 7.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-340, 160)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.018, 0.022, 0.028, 1.0)
    elem_mid = ramp.color_ramp.elements.new(0.62)
    elem_mid.color = (0.042, 0.050, 0.058, 1.0)
    ramp.color_ramp.elements[2].position = 0.88
    ramp.color_ramp.elements[2].color = (0.072, 0.080, 0.078, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.25, factor=0.60, location=(0, 160))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.54)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (180, -240)
    bump.inputs["Strength"].default_value = 0.24
    bump.inputs["Distance"].default_value = 0.01
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.50)
    return mat


def _create_terracotta() -> Any:
    """深沉暗赤褐粗陶（告别浅粉/橘色塑料罐感），带 Z 高度潮湿与 AO 积灰。"""
    mat, nodes, links, bsdf, _ = _reset_material("terracotta")
    mapping = _add_object_mapping(nodes, links, scale=(2.8, 2.8, 2.8), location=(-1150, 0))

    noise_macro = nodes.new(type="ShaderNodeTexNoise")
    noise_macro.location = (-720, 180)
    noise_macro.inputs["Scale"].default_value = 3.8
    noise_macro.inputs["Detail"].default_value = 7.0
    noise_macro.inputs["Roughness"].default_value = 0.70
    links.new(mapping.outputs["Vector"], noise_macro.inputs["Vector"])

    noise_grit = nodes.new(type="ShaderNodeTexNoise")
    noise_grit.location = (-720, -120)
    noise_grit.inputs["Scale"].default_value = 48.0
    noise_grit.inputs["Detail"].default_value = 10.0
    noise_grit.inputs["Roughness"].default_value = 0.80
    links.new(mapping.outputs["Vector"], noise_grit.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-400, 180)
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.065, 0.026, 0.016, 1.0)  # 深褐窑斑
    elem_mid = ramp.color_ramp.elements.new(0.55)
    elem_mid.color = (0.145, 0.056, 0.032, 1.0)  # 古朴暗赤陶
    ramp.color_ramp.elements[2].position = 0.88
    ramp.color_ramp.elements[2].color = (0.215, 0.088, 0.048, 1.0)
    links.new(noise_macro.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.32, factor=0.60, location=(-80, 180))
    col_out = _apply_z_dampness(nodes, links, col_out, z_max=0.35, bottom_brightness=0.55, factor=0.55, location=(200, 180))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.80)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (180, -240)
    bump.inputs["Strength"].default_value = 0.36
    bump.inputs["Distance"].default_value = 0.012
    links.new(noise_grit.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.32)
    return mat


def _create_dark_bronze() -> Any:
    mat, _, _, bsdf, _ = _reset_material("dark_bronze")
    set_bsdf_input(bsdf, "Base Color", (0.15, 0.108, 0.062, 1.0))
    set_bsdf_input(bsdf, "Metallic", 0.88)
    set_bsdf_input(bsdf, "Roughness", 0.40)
    return mat


def _create_still_water() -> Any:
    mat, nodes, links, bsdf, _ = _reset_material("still_water")
    mapping = _add_object_mapping(nodes, links, scale=(4.0, 4.0, 4.0), location=(-950, -140))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-480, -140)
    noise.inputs["Scale"].default_value = 6.5
    noise.inputs["Detail"].default_value = 3.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (100, -140)
    bump.inputs["Strength"].default_value = 0.03
    bump.inputs["Distance"].default_value = 0.005
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Base Color", (0.015, 0.042, 0.046, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.04)
    set_bsdf_input(bsdf, "IOR", 1.333)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.65)
    return mat


def _create_interior_shadow() -> Any:
    mat, _, _, bsdf, _ = _reset_material("interior_shadow")
    set_bsdf_input(bsdf, "Base Color", (0.015, 0.014, 0.012, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.96)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.08)
    return mat


def _create_window_paper() -> Any:
    """花窗内衬暖灰宣纸/暗窗纱，避免西墙花窗看起来像死黑贴纸。"""
    mat, nodes, links, bsdf, _ = _reset_material("window_paper")
    mapping = _add_object_mapping(nodes, links, scale=(4.0, 4.0, 4.0), location=(-960, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-520, 80)
    noise.inputs["Scale"].default_value = 14.0
    noise.inputs["Detail"].default_value = 6.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-220, 80)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.095, 0.088, 0.075, 1.0)
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = (0.165, 0.152, 0.128, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.92)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.18)
    return mat


def _create_bamboo_green() -> Any:
    mat, nodes, links, bsdf, _ = _reset_material("bamboo_green")
    mapping = _add_object_mapping(nodes, links, scale=(3.0, 3.0, 1.5), location=(-950, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-520, 80)
    noise.inputs["Scale"].default_value = 5.5
    noise.inputs["Detail"].default_value = 4.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-220, 80)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.055, 0.105, 0.045, 1.0)
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = (0.115, 0.185, 0.075, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.34)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.45)
    return mat


def _create_leaf_green() -> Any:
    mat, _, _, bsdf, _ = _reset_material("leaf_green")
    set_bsdf_input(bsdf, "Base Color", (0.048, 0.108, 0.038, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.44)
    set_bsdf_input(bsdf, "Subsurface Weight", 0.18)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.38)
    return mat


def _create_soil_dark() -> Any:
    """花池内深湿泥土。"""
    mat, nodes, links, bsdf, _ = _reset_material("soil_dark")
    mapping = _add_object_mapping(nodes, links, scale=(6.0, 6.0, 6.0), location=(-950, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-520, 0)
    noise.inputs["Scale"].default_value = 18.0
    noise.inputs["Detail"].default_value = 8.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    set_bsdf_input(bsdf, "Base Color", (0.035, 0.028, 0.022, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.94)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -140)
    bump.inputs["Strength"].default_value = 0.48
    bump.inputs["Distance"].default_value = 0.02
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _create_fallen_leaf() -> Any:
    """庭院枯黄/深褐落叶。"""
    mat, nodes, links, bsdf, _ = _reset_material("fallen_leaf")
    mapping = _add_object_mapping(nodes, links, scale=(4.5, 4.5, 4.5), location=(-950, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-520, 80)
    noise.inputs["Scale"].default_value = 3.2
    noise.inputs["Detail"].default_value = 5.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-220, 80)
    ramp.color_ramp.elements[0].position = 0.28
    ramp.color_ramp.elements[0].color = (0.11, 0.068, 0.028, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.28, 0.175, 0.065, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.72)
    return mat


def _create_pebble_stone() -> Any:
    """墙根深灰碎石/鹅卵石。"""
    mat, _, _, bsdf, _ = _reset_material("pebble_stone")
    set_bsdf_input(bsdf, "Base Color", (0.095, 0.102, 0.108, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.78)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.35)
    return mat


def _create_grass_blade() -> Any:
    """石缝低矮暗橄榄绿杂草。"""
    mat, _, _, bsdf, _ = _reset_material("grass_blade")
    set_bsdf_input(bsdf, "Base Color", (0.055, 0.092, 0.036, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.56)
    set_bsdf_input(bsdf, "Subsurface Weight", 0.10)
    return mat


def build_material_library(pbr_cache: Optional[Dict[str, Dict[str, Path]]] = None) -> Dict[str, Any]:
    """构建并返回全部材质字典（优先启用 Poly Haven PBR 贴图 + AO/潮湿细节）。"""
    cache = pbr_cache or {}
    used_pbr = []

    if "white_wall" in cache:
        white_wall = _build_pbr_material(
            "white_wall",
            cache["white_wall"],
            mapping_scale=(0.45, 0.45, 0.45),
            tint_rgba=(0.82, 0.79, 0.73, 1.0),
            tint_factor=0.68,
            rough_range=(0.80, 0.95),
            normal_strength=0.68,
            specular_ior=0.24,
            weather_strength=0.22,
            ao_distance=0.60,
            ao_factor=0.58,
            z_damp_max=0.72,
            z_damp_factor=0.44,
        )
        used_pbr.append("white_wall")
    else:
        white_wall = _create_white_wall_proc()

    if "bluestone" in cache:
        bluestone = _build_pbr_material(
            "bluestone",
            cache["bluestone"],
            mapping_scale=(0.48, 0.48, 0.48),
            tint_rgba=(0.32, 0.36, 0.39, 1.0),
            tint_factor=0.88,
            rough_range=(0.56, 0.86),
            normal_strength=1.05,
            specular_ior=0.42,
            weather_strength=0.26,
            ao_distance=0.50,
            ao_factor=0.62,
        )
        # 深冷凿面青石（彻底替代原本刺眼的绿色豆腐块，兼容键名 moss_stone）
        chiseled_stone = _build_pbr_material(
            "moss_stone",
            cache["bluestone"],
            mapping_scale=(0.68, 0.68, 0.68),
            tint_rgba=(0.24, 0.27, 0.29, 1.0),
            tint_factor=0.92,
            rough_range=(0.62, 0.88),
            normal_strength=1.18,
            specular_ior=0.38,
            weather_strength=0.28,
            ao_distance=0.40,
            ao_factor=0.65,
            subtle_moss=True,
        )
        used_pbr.append("bluestone")
    else:
        bluestone = _create_bluestone_proc("bluestone", dark_mult=1.0)
        chiseled_stone = _create_bluestone_proc("moss_stone", dark_mult=0.72)

    if "old_wood" in cache:
        old_wood = _build_pbr_material(
            "old_wood",
            cache["old_wood"],
            mapping_scale=(0.38, 0.38, 0.38),
            tint_rgba=(0.38, 0.28, 0.20, 1.0),
            tint_factor=0.86,
            rough_range=(0.60, 0.86),
            normal_strength=0.92,
            specular_ior=0.35,
            weather_strength=0.18,
            ao_distance=0.35,
            ao_factor=0.58,
        )
        used_pbr.append("old_wood")
    else:
        old_wood = _create_old_wood_proc()

    if "dark_tile" in cache:
        dark_tile = _build_pbr_material(
            "dark_tile",
            cache["dark_tile"],
            mapping_scale=(1.05, 1.05, 1.05),
            tint_rgba=(0.12, 0.145, 0.175, 1.0),
            tint_factor=0.96,
            rough_range=(0.44, 0.70),
            normal_strength=0.88,
            specular_ior=0.48,
            weather_strength=0.20,
            ao_distance=0.28,
            ao_factor=0.60,
        )
        used_pbr.append("dark_tile")
    else:
        dark_tile = _create_dark_tile_proc()

    print(f"[materials] PBR 真实贴图生效 ({len(used_pbr)}/4): {', '.join(used_pbr) if used_pbr else '无（全部程序化）'}")

    return {
        "white_wall": white_wall,
        "bluestone": bluestone,
        "moss_stone": chiseled_stone,
        "old_wood": old_wood,
        "dark_tile": dark_tile,
        "terracotta": _create_terracotta(),
        "dark_bronze": _create_dark_bronze(),
        "still_water": _create_still_water(),
        "interior_shadow": _create_interior_shadow(),
        "window_paper": _create_window_paper(),
        "bamboo_green": _create_bamboo_green(),
        "leaf_green": _create_leaf_green(),
        "soil_dark": _create_soil_dark(),
        "fallen_leaf": _create_fallen_leaf(),
        "pebble_stone": _create_pebble_stone(),
        "grass_blade": _create_grass_blade(),
    }
