"""Blender 4.2 混合材质库（v2.0）：优先加载 Poly Haven CC0 PBR 贴图，缺失时回退精调程序化材质。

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
    output.location = (760, 0)
    bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    bsdf.location = (420, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat, nodes, links, bsdf, output


def _add_object_mapping(
    nodes: Any,
    links: Any,
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    location: Tuple[float, float] = (-980, 0),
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
    weather_strength: float = 0.16,
) -> Any:
    """基于 BOX 投影构建免手展 UV 的真实 PBR 贴图材质，并叠加江南风化色差。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    mapping = _add_object_mapping(nodes, links, scale=mapping_scale, location=(-1180, 0))

    # 1. Diffuse (sRGB)
    diff_node = nodes.new(type="ShaderNodeTexImage")
    diff_node.location = (-680, 260)
    diff_node.projection = "BOX"
    diff_node.projection_blend = 0.22
    diff_node.image = _load_image(tex_paths["diff"], "sRGB")
    links.new(mapping.outputs["Vector"], diff_node.inputs["Vector"])

    # 色调校准
    _, _, tint_a, tint_b, tint_out = create_mix_color(nodes, "MULTIPLY", tint_factor, location=(-340, 260))
    links.new(diff_node.outputs["Color"], tint_a)
    tint_b.default_value = tint_rgba

    # 温和的大尺度水渍/风化明暗
    weather_noise = nodes.new(type="ShaderNodeTexNoise")
    weather_noise.location = (-680, -40)
    weather_noise.inputs["Scale"].default_value = 0.85
    weather_noise.inputs["Detail"].default_value = 5.0
    weather_noise.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], weather_noise.inputs["Vector"])

    weather_ramp = nodes.new(type="ShaderNodeValToRGB")
    weather_ramp.location = (-360, -20)
    weather_ramp.color_ramp.elements[0].position = 0.28
    weather_ramp.color_ramp.elements[0].color = (0.72, 0.70, 0.66, 1.0)
    weather_ramp.color_ramp.elements[1].position = 0.76
    weather_ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    links.new(weather_noise.outputs["Fac"], weather_ramp.inputs["Fac"])

    _, _, col_a, col_b, col_out = create_mix_color(nodes, "MULTIPLY", weather_strength, location=(60, 220))
    links.new(tint_out, col_a)
    links.new(weather_ramp.outputs["Color"], col_b)
    links.new(col_out, bsdf.inputs["Base Color"])

    # 2. Roughness (Non-Color)
    if "rough" in tex_paths:
        rough_node = nodes.new(type="ShaderNodeTexImage")
        rough_node.location = (-680, -340)
        rough_node.projection = "BOX"
        rough_node.projection_blend = 0.22
        rough_node.image = _load_image(tex_paths["rough"], "Non-Color")
        links.new(mapping.outputs["Vector"], rough_node.inputs["Vector"])

        mr = nodes.new(type="ShaderNodeMapRange")
        mr.location = (-220, -280)
        mr.clamp = True
        mr.inputs["From Min"].default_value = 0.0
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = rough_range[0]
        mr.inputs["To Max"].default_value = rough_range[1]
        links.new(rough_node.outputs["Color"], mr.inputs["Value"])
        links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])
    else:
        set_bsdf_input(bsdf, "Roughness", sum(rough_range) * 0.5)

    # 3. Normal Map (Non-Color, OpenGL)
    if "nor_gl" in tex_paths:
        nor_node = nodes.new(type="ShaderNodeTexImage")
        nor_node.location = (-680, -640)
        nor_node.projection = "BOX"
        nor_node.projection_blend = 0.22
        nor_node.image = _load_image(tex_paths["nor_gl"], "Non-Color")
        links.new(mapping.outputs["Vector"], nor_node.inputs["Vector"])

        normal_map = nodes.new(type="ShaderNodeNormalMap")
        normal_map.location = (-220, -560)
        normal_map.inputs["Strength"].default_value = normal_strength
        links.new(nor_node.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", specular_ior)
    return mat


def _create_white_wall_proc() -> Any:
    """回退用精调江南粉白墙（温润米灰，不过白）。"""
    mat, nodes, links, bsdf, _ = _reset_material("white_wall")
    mapping = _add_object_mapping(nodes, links, scale=(0.9, 0.9, 0.9), location=(-1050, 0))

    noise_macro = nodes.new(type="ShaderNodeTexNoise")
    noise_macro.location = (-600, 220)
    noise_macro.inputs["Scale"].default_value = 1.6
    noise_macro.inputs["Detail"].default_value = 6.0
    noise_macro.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], noise_macro.inputs["Vector"])

    noise_fine = nodes.new(type="ShaderNodeTexNoise")
    noise_fine.location = (-600, -120)
    noise_fine.inputs["Scale"].default_value = 28.0
    noise_fine.inputs["Detail"].default_value = 8.0
    noise_fine.inputs["Roughness"].default_value = 0.72
    links.new(mapping.outputs["Vector"], noise_fine.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 220)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.48, 0.45, 0.41, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.72, 0.69, 0.63, 1.0)
    links.new(noise_macro.outputs["Fac"], ramp.inputs["Fac"])

    _, mix_fac, a_in, b_in, mix_out = create_mix_color(nodes, "MULTIPLY", 0.20, location=(40, 180))
    links.new(ramp.outputs["Color"], a_in)
    b_in.default_value = (0.86, 0.82, 0.75, 1.0)
    links.new(noise_fine.outputs["Fac"], mix_fac)
    links.new(mix_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.88)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.24
    bump.inputs["Distance"].default_value = 0.015
    links.new(noise_fine.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.25)
    return mat


def _create_bluestone_proc() -> Any:
    """回退用精调青石板（冷灰沉郁）。"""
    mat, nodes, links, bsdf, _ = _reset_material("bluestone")
    mapping = _add_object_mapping(nodes, links, scale=(1.0, 1.0, 1.0), location=(-1150, 0))

    noise_warp = nodes.new(type="ShaderNodeTexNoise")
    noise_warp.location = (-860, -180)
    noise_warp.inputs["Scale"].default_value = 6.5
    noise_warp.inputs["Detail"].default_value = 6.0
    noise_warp.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], noise_warp.inputs["Vector"])

    _, _, vec_a, vec_b, vec_out = create_mix_color(nodes, "LINEAR_LIGHT", 0.03, location=(-660, 120))
    links.new(mapping.outputs["Vector"], vec_a)
    links.new(noise_warp.outputs["Color"], vec_b)

    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-420, 160)
    brick.offset = 0.5
    brick.inputs["Scale"].default_value = 1.9
    brick.inputs["Mortar Size"].default_value = 0.018
    brick.inputs["Mortar Smooth"].default_value = 0.2
    brick.inputs["Brick Width"].default_value = 0.95
    brick.inputs["Row Height"].default_value = 0.48
    brick.inputs["Color1"].default_value = (0.12, 0.14, 0.155, 1.0)
    brick.inputs["Color2"].default_value = (0.20, 0.22, 0.23, 1.0)
    brick.inputs["Mortar"].default_value = (0.06, 0.065, 0.06, 1.0)
    links.new(vec_out, brick.inputs["Vector"])

    noise_stain = nodes.new(type="ShaderNodeTexNoise")
    noise_stain.location = (-420, -180)
    noise_stain.inputs["Scale"].default_value = 3.2
    noise_stain.inputs["Detail"].default_value = 7.0
    noise_stain.inputs["Roughness"].default_value = 0.68
    links.new(mapping.outputs["Vector"], noise_stain.inputs["Vector"])

    stain_ramp = nodes.new(type="ShaderNodeValToRGB")
    stain_ramp.location = (-160, -180)
    stain_ramp.color_ramp.elements[0].position = 0.3
    stain_ramp.color_ramp.elements[0].color = (0.60, 0.65, 0.62, 1.0)
    stain_ramp.color_ramp.elements[1].position = 0.75
    stain_ramp.color_ramp.elements[1].color = (0.98, 0.97, 0.94, 1.0)
    links.new(noise_stain.outputs["Fac"], stain_ramp.inputs["Fac"])

    _, _, mix_a, mix_b, mix_out = create_mix_color(nodes, "MULTIPLY", 0.72, location=(100, 140))
    links.new(brick.outputs["Color"], mix_a)
    links.new(stain_ramp.outputs["Color"], mix_b)
    links.new(mix_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.74)
    bump_mortar = nodes.new(type="ShaderNodeBump")
    bump_mortar.location = (160, -280)
    bump_mortar.invert = True
    bump_mortar.inputs["Strength"].default_value = 0.60
    bump_mortar.inputs["Distance"].default_value = 0.025
    links.new(brick.outputs["Fac"], bump_mortar.inputs["Height"])
    links.new(bump_mortar.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.40)
    return mat


def _create_old_wood_proc() -> Any:
    """回退用深胡桃旧木。"""
    mat, nodes, links, bsdf, _ = _reset_material("old_wood")
    mapping = _add_object_mapping(nodes, links, scale=(10.0, 2.2, 1.4), location=(-1050, 0))

    noise_grain = nodes.new(type="ShaderNodeTexNoise")
    noise_grain.location = (-600, 160)
    noise_grain.inputs["Scale"].default_value = 4.5
    noise_grain.inputs["Detail"].default_value = 10.0
    noise_grain.inputs["Roughness"].default_value = 0.62
    noise_grain.inputs["Distortion"].default_value = 1.6
    links.new(mapping.outputs["Vector"], noise_grain.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 180)
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.045, 0.025, 0.015, 1.0)
    elem_mid = ramp.color_ramp.elements.new(0.55)
    elem_mid.color = (0.10, 0.058, 0.032, 1.0)
    ramp.color_ramp.elements[2].position = 0.85
    ramp.color_ramp.elements[2].color = (0.18, 0.11, 0.062, 1.0)
    links.new(noise_grain.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.74)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.38
    bump.inputs["Distance"].default_value = 0.012
    links.new(noise_grain.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.34)
    return mat


def _create_dark_tile_proc() -> Any:
    """回退用深青灰黛瓦。"""
    mat, nodes, links, bsdf, _ = _reset_material("dark_tile")
    mapping = _add_object_mapping(nodes, links, scale=(2.5, 2.5, 2.5), location=(-1050, 0))

    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-600, 140)
    noise.inputs["Scale"].default_value = 4.8
    noise.inputs["Detail"].default_value = 7.0
    noise.inputs["Roughness"].default_value = 0.64
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 160)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.025, 0.030, 0.036, 1.0)
    elem_mid = ramp.color_ramp.elements.new(0.62)
    elem_mid.color = (0.055, 0.064, 0.072, 1.0)
    ramp.color_ramp.elements[2].position = 0.88
    ramp.color_ramp.elements[2].color = (0.088, 0.098, 0.090, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.56)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.24
    bump.inputs["Distance"].default_value = 0.01
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.5)
    return mat


def _create_terracotta() -> Any:
    """深沉赤陶水缸/陶盆（压深色调避免曝光下泛粉）。"""
    mat, nodes, links, bsdf, _ = _reset_material("terracotta")
    mapping = _add_object_mapping(nodes, links, scale=(2.2, 2.2, 2.2), location=(-1050, 0))

    noise_macro = nodes.new(type="ShaderNodeTexNoise")
    noise_macro.location = (-600, 180)
    noise_macro.inputs["Scale"].default_value = 3.6
    noise_macro.inputs["Detail"].default_value = 6.0
    noise_macro.inputs["Roughness"].default_value = 0.66
    links.new(mapping.outputs["Vector"], noise_macro.inputs["Vector"])

    noise_grit = nodes.new(type="ShaderNodeTexNoise")
    noise_grit.location = (-600, -120)
    noise_grit.inputs["Scale"].default_value = 42.0
    noise_grit.inputs["Detail"].default_value = 9.0
    noise_grit.inputs["Roughness"].default_value = 0.78
    links.new(mapping.outputs["Vector"], noise_grit.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 180)
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[0].color = (0.14, 0.052, 0.028, 1.0)
    elem_mid = ramp.color_ramp.elements.new(0.55)
    elem_mid.color = (0.28, 0.105, 0.055, 1.0)
    ramp.color_ramp.elements[2].position = 0.88
    ramp.color_ramp.elements[2].color = (0.38, 0.155, 0.082, 1.0)
    links.new(noise_macro.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.78)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.28
    bump.inputs["Distance"].default_value = 0.01
    links.new(noise_grit.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    set_bsdf_input(bsdf, "Specular IOR Level", 0.34)
    return mat


def _create_dark_bronze() -> Any:
    """深古铜门环/五金件。"""
    mat, _, _, bsdf, _ = _reset_material("dark_bronze")
    set_bsdf_input(bsdf, "Base Color", (0.16, 0.115, 0.068, 1.0))
    set_bsdf_input(bsdf, "Metallic", 0.88)
    set_bsdf_input(bsdf, "Roughness", 0.42)
    return mat


def _create_still_water() -> Any:
    """水缸内平静水面。"""
    mat, nodes, links, bsdf, _ = _reset_material("still_water")
    mapping = _add_object_mapping(nodes, links, scale=(4.0, 4.0, 4.0), location=(-950, -140))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-480, -140)
    noise.inputs["Scale"].default_value = 6.5
    noise.inputs["Detail"].default_value = 3.0
    noise.inputs["Roughness"].default_value = 0.4
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (100, -140)
    bump.inputs["Strength"].default_value = 0.03
    bump.inputs["Distance"].default_value = 0.005
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Base Color", (0.02, 0.055, 0.060, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.04)
    set_bsdf_input(bsdf, "IOR", 1.333)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.65)
    return mat


def _create_interior_shadow() -> Any:
    """门洞及花窗后方深暗背板。"""
    mat, _, _, bsdf, _ = _reset_material("interior_shadow")
    set_bsdf_input(bsdf, "Base Color", (0.02, 0.018, 0.016, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.96)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.08)
    return mat


def _create_bamboo_green() -> Any:
    """清雅竹竿青绿，带轻微蜡质反光。"""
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
    ramp.color_ramp.elements[0].color = (0.085, 0.145, 0.065, 1.0)
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = (0.165, 0.245, 0.105, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.36)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.45)
    return mat


def _create_leaf_green() -> Any:
    """竹叶深青绿，带轻微次表面透光。"""
    mat, _, _, bsdf, _ = _reset_material("leaf_green")
    set_bsdf_input(bsdf, "Base Color", (0.068, 0.145, 0.052, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.46)
    set_bsdf_input(bsdf, "Subsurface Weight", 0.15)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.38)
    return mat


def _create_moss_stone() -> Any:
    """带青苔点缀的湿润青石（用于石阶、门墩与花池边缘）。"""
    mat, nodes, links, bsdf, _ = _reset_material("moss_stone")
    mapping = _add_object_mapping(nodes, links, scale=(2.4, 2.4, 2.4), location=(-980, 0))
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-560, 100)
    noise.inputs["Scale"].default_value = 4.2
    noise.inputs["Detail"].default_value = 7.0
    noise.inputs["Roughness"].default_value = 0.7
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-240, 100)
    ramp.color_ramp.elements[0].position = 0.35
    ramp.color_ramp.elements[0].color = (0.09, 0.11, 0.11, 1.0)
    ramp.color_ramp.elements[1].position = 0.72
    ramp.color_ramp.elements[1].color = (0.075, 0.125, 0.058, 1.0)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", 0.85)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -200)
    bump.inputs["Strength"].default_value = 0.34
    bump.inputs["Distance"].default_value = 0.015
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_material_library(pbr_cache: Optional[Dict[str, Dict[str, Path]]] = None) -> Dict[str, Any]:
    """构建并返回全部材质字典（优先启用 Poly Haven PBR 贴图）。"""
    cache = pbr_cache or {}
    used_pbr = []

    if "white_wall" in cache:
        white_wall = _build_pbr_material(
            "white_wall",
            cache["white_wall"],
            mapping_scale=(0.55, 0.55, 0.55),
            tint_rgba=(0.86, 0.83, 0.77, 1.0),
            tint_factor=0.65,
            rough_range=(0.78, 0.94),
            normal_strength=0.65,
            specular_ior=0.25,
            weather_strength=0.18,
        )
        used_pbr.append("white_wall")
    else:
        white_wall = _create_white_wall_proc()

    if "bluestone" in cache:
        bluestone = _build_pbr_material(
            "bluestone",
            cache["bluestone"],
            mapping_scale=(0.52, 0.52, 0.52),
            tint_rgba=(0.50, 0.56, 0.59, 1.0),
            tint_factor=0.82,
            rough_range=(0.58, 0.86),
            normal_strength=0.95,
            specular_ior=0.42,
            weather_strength=0.22,
        )
        used_pbr.append("bluestone")
    else:
        bluestone = _create_bluestone_proc()

    if "old_wood" in cache:
        old_wood = _build_pbr_material(
            "old_wood",
            cache["old_wood"],
            mapping_scale=(0.85, 0.85, 0.85),
            tint_rgba=(0.45, 0.34, 0.24, 1.0),
            tint_factor=0.82,
            rough_range=(0.62, 0.86),
            normal_strength=0.88,
            specular_ior=0.35,
            weather_strength=0.15,
        )
        used_pbr.append("old_wood")
    else:
        old_wood = _create_old_wood_proc()

    if "dark_tile" in cache:
        dark_tile = _build_pbr_material(
            "dark_tile",
            cache["dark_tile"],
            mapping_scale=(1.1, 1.1, 1.1),
            tint_rgba=(0.14, 0.17, 0.20, 1.0),
            tint_factor=0.95,
            rough_range=(0.45, 0.72),
            normal_strength=0.85,
            specular_ior=0.48,
            weather_strength=0.18,
        )
        used_pbr.append("dark_tile")
    else:
        dark_tile = _create_dark_tile_proc()

    print(f"[materials] PBR 真实贴图生效 ({len(used_pbr)}/4): {', '.join(used_pbr) if used_pbr else '无（全部程序化）'}")

    return {
        "white_wall": white_wall,
        "bluestone": bluestone,
        "old_wood": old_wood,
        "dark_tile": dark_tile,
        "terracotta": _create_terracotta(),
        "dark_bronze": _create_dark_bronze(),
        "still_water": _create_still_water(),
        "interior_shadow": _create_interior_shadow(),
        "bamboo_green": _create_bamboo_green(),
        "leaf_green": _create_leaf_green(),
        "moss_stone": _create_moss_stone(),
    }
