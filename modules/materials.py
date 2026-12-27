"""Blender 4.2 程序化材质库（白墙、青石、旧木、黛瓦、陶土、古铜、水面）。

严格遵守 Blender 4.2 LTS 节点规范：
- 禁止使用 ShaderNodeMusgraveTexture（统一使用 ShaderNodeNoiseTexture）；
- 禁止使用 ShaderNodeMixRGB（统一使用 ShaderNodeMix + data_type='RGBA'，并按 socket type 选取）；
- Principled BSDF 仅通过 set_bsdf_input 安全赋值 4.2 合法接口名。
"""

from __future__ import annotations

from typing import Any, Dict, Tuple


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
    output.location = (700, 0)
    bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    bsdf.location = (380, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat, nodes, links, bsdf, output


def _add_object_mapping(
    nodes: Any,
    links: Any,
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    location: Tuple[float, float] = (-900, 0),
) -> Any:
    """创建基于 Object 坐标的纹理映射节点。"""
    tex_coord = nodes.new(type="ShaderNodeTexCoord")
    tex_coord.location = (location[0], location[1])
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (location[0] + 200, location[1])
    mapping.inputs["Scale"].default_value = scale
    links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
    return mapping


def _create_white_wall() -> Any:
    """江南粉白墙：暖米白基底 + 多尺度灰泥肌理与泛黄水渍微斑。"""
    mat, nodes, links, bsdf, _ = _reset_material("white_wall")
    mapping = _add_object_mapping(nodes, links, scale=(0.9, 0.9, 0.9), location=(-1050, 0))

    noise_macro = nodes.new(type="ShaderNodeNoiseTexture")
    noise_macro.location = (-600, 220)
    noise_macro.inputs["Scale"].default_value = 1.6
    noise_macro.inputs["Detail"].default_value = 6.0
    noise_macro.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], noise_macro.inputs["Vector"])

    noise_fine = nodes.new(type="ShaderNodeNoiseTexture")
    noise_fine.location = (-600, -120)
    noise_fine.inputs["Scale"].default_value = 26.0
    noise_fine.inputs["Detail"].default_value = 8.0
    noise_fine.inputs["Roughness"].default_value = 0.72
    links.new(mapping.outputs["Vector"], noise_fine.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 220)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.64, 0.61, 0.56, 1.0)  # 浅灰暖渍
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.86, 0.83, 0.77, 1.0)  # 温润粉白
    links.new(noise_macro.outputs["Fac"], ramp.inputs["Fac"])

    _, mix_fac, a_in, b_in, mix_out = create_mix_color(nodes, "MULTIPLY", 0.16, location=(40, 180))
    links.new(ramp.outputs["Color"], a_in)
    b_in.default_value = (0.90, 0.86, 0.80, 1.0)
    links.new(noise_fine.outputs["Fac"], mix_fac)
    links.new(mix_out, bsdf.inputs["Base Color"])

    rough_ramp = nodes.new(type="ShaderNodeValToRGB")
    rough_ramp.location = (-40, -60)
    rough_ramp.color_ramp.elements[0].position = 0.2
    rough_ramp.color_ramp.elements[0].color = (0.82, 0.82, 0.82, 1.0)
    rough_ramp.color_ramp.elements[1].position = 0.85
    rough_ramp.color_ramp.elements[1].color = (0.93, 0.93, 0.93, 1.0)
    links.new(noise_macro.outputs["Fac"], rough_ramp.inputs["Fac"])
    links.new(rough_ramp.outputs["Color"], bsdf.inputs["Roughness"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.18
    bump.inputs["Distance"].default_value = 0.015
    links.new(noise_fine.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.28)
    return mat


def _create_bluestone() -> Any:
    """青石板/勒脚：错缝砖格 + 风化色差 + 砖缝粗糙度与凹凸变化。"""
    mat, nodes, links, bsdf, _ = _reset_material("bluestone")
    mapping = _add_object_mapping(nodes, links, scale=(1.0, 1.0, 1.0), location=(-1150, 0))

    noise_warp = nodes.new(type="ShaderNodeNoiseTexture")
    noise_warp.location = (-860, -180)
    noise_warp.inputs["Scale"].default_value = 6.5
    noise_warp.inputs["Detail"].default_value = 6.0
    noise_warp.inputs["Roughness"].default_value = 0.65
    links.new(mapping.outputs["Vector"], noise_warp.inputs["Vector"])

    # 轻微扰动砖缝避免过于机械
    _, _, vec_a, vec_b, vec_out = create_mix_color(nodes, "LINEAR_LIGHT", 0.03, location=(-660, 120))
    links.new(mapping.outputs["Vector"], vec_a)
    links.new(noise_warp.outputs["Color"], vec_b)

    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-420, 160)
    brick.offset = 0.5
    brick.inputs["Scale"].default_value = 1.9
    brick.inputs["Mortar Size"].default_value = 0.018
    brick.inputs["Mortar Smooth"].default_value = 0.2
    brick.inputs["Bias"].default_value = -0.1
    brick.inputs["Brick Width"].default_value = 0.95
    brick.inputs["Row Height"].default_value = 0.48
    brick.inputs["Color1"].default_value = (0.20, 0.23, 0.25, 1.0)
    brick.inputs["Color2"].default_value = (0.31, 0.34, 0.35, 1.0)
    brick.inputs["Mortar"].default_value = (0.11, 0.12, 0.11, 1.0)
    links.new(vec_out, brick.inputs["Vector"])

    noise_stain = nodes.new(type="ShaderNodeNoiseTexture")
    noise_stain.location = (-420, -180)
    noise_stain.inputs["Scale"].default_value = 3.2
    noise_stain.inputs["Detail"].default_value = 7.0
    noise_stain.inputs["Roughness"].default_value = 0.68
    links.new(mapping.outputs["Vector"], noise_stain.inputs["Vector"])

    stain_ramp = nodes.new(type="ShaderNodeValToRGB")
    stain_ramp.location = (-160, -180)
    stain_ramp.color_ramp.elements[0].position = 0.3
    stain_ramp.color_ramp.elements[0].color = (0.68, 0.72, 0.69, 1.0)
    stain_ramp.color_ramp.elements[1].position = 0.75
    stain_ramp.color_ramp.elements[1].color = (1.05, 1.04, 1.00, 1.0)
    links.new(noise_stain.outputs["Fac"], stain_ramp.inputs["Fac"])

    _, _, mix_a, mix_b, mix_out = create_mix_color(nodes, "MULTIPLY", 0.72, location=(100, 140))
    links.new(brick.outputs["Color"], mix_a)
    links.new(stain_ramp.outputs["Color"], mix_b)
    links.new(mix_out, bsdf.inputs["Base Color"])

    rough_ramp = nodes.new(type="ShaderNodeValToRGB")
    rough_ramp.location = (60, -60)
    rough_ramp.color_ramp.elements[0].position = 0.0
    rough_ramp.color_ramp.elements[0].color = (0.66, 0.66, 0.66, 1.0)
    rough_ramp.color_ramp.elements[1].position = 1.0
    rough_ramp.color_ramp.elements[1].color = (0.90, 0.90, 0.90, 1.0)
    links.new(brick.outputs["Fac"], rough_ramp.inputs["Fac"])
    links.new(rough_ramp.outputs["Color"], bsdf.inputs["Roughness"])

    bump_stone = nodes.new(type="ShaderNodeBump")
    bump_stone.location = (-40, -340)
    bump_stone.inputs["Strength"].default_value = 0.22
    bump_stone.inputs["Distance"].default_value = 0.015
    links.new(noise_stain.outputs["Fac"], bump_stone.inputs["Height"])

    bump_mortar = nodes.new(type="ShaderNodeBump")
    bump_mortar.location = (160, -280)
    bump_mortar.invert = True
    bump_mortar.inputs["Strength"].default_value = 0.55
    bump_mortar.inputs["Distance"].default_value = 0.025
    links.new(brick.outputs["Fac"], bump_mortar.inputs["Height"])
    links.new(bump_stone.outputs["Normal"], bump_mortar.inputs["Normal"])
    links.new(bump_mortar.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.42)
    return mat


def _create_old_wood() -> Any:
    """旧木门/椽木：竖向拉伸木纹 + 深褐风化层次。"""
    mat, nodes, links, bsdf, _ = _reset_material("old_wood")
    mapping = _add_object_mapping(nodes, links, scale=(10.0, 2.2, 1.4), location=(-1050, 0))

    noise_grain = nodes.new(type="ShaderNodeNoiseTexture")
    noise_grain.location = (-600, 160)
    noise_grain.inputs["Scale"].default_value = 4.2
    noise_grain.inputs["Detail"].default_value = 10.0
    noise_grain.inputs["Roughness"].default_value = 0.62
    noise_grain.inputs["Distortion"].default_value = 1.6
    links.new(mapping.outputs["Vector"], noise_grain.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 180)
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.09, 0.055, 0.032, 1.0)  # 深胡桃棕
    elem_mid = ramp.color_ramp.elements.new(0.55)
    elem_mid.color = (0.18, 0.11, 0.062, 1.0)
    ramp.color_ramp.elements[2].position = 0.85
    ramp.color_ramp.elements[2].color = (0.29, 0.19, 0.115, 1.0)  # 风化浅棕
    links.new(noise_grain.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    rough_ramp = nodes.new(type="ShaderNodeValToRGB")
    rough_ramp.location = (-40, -60)
    rough_ramp.color_ramp.elements[0].position = 0.2
    rough_ramp.color_ramp.elements[0].color = (0.68, 0.68, 0.68, 1.0)
    rough_ramp.color_ramp.elements[1].position = 0.85
    rough_ramp.color_ramp.elements[1].color = (0.86, 0.86, 0.86, 1.0)
    links.new(noise_grain.outputs["Fac"], rough_ramp.inputs["Fac"])
    links.new(rough_ramp.outputs["Color"], bsdf.inputs["Roughness"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.32
    bump.inputs["Distance"].default_value = 0.012
    links.new(noise_grain.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.35)
    return mat


def _create_dark_tile() -> Any:
    """黛瓦：深青灰炭黑基底 + 轻度风化苔痕与柔和釉面反光。"""
    mat, nodes, links, bsdf, _ = _reset_material("dark_tile")
    mapping = _add_object_mapping(nodes, links, scale=(2.5, 2.5, 2.5), location=(-1050, 0))

    noise = nodes.new(type="ShaderNodeNoiseTexture")
    noise.location = (-600, 140)
    noise.inputs["Scale"].default_value = 4.8
    noise.inputs["Detail"].default_value = 7.0
    noise.inputs["Roughness"].default_value = 0.64
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 160)
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.045, 0.052, 0.060, 1.0)  # 黛黑
    elem_mid = ramp.color_ramp.elements.new(0.62)
    elem_mid.color = (0.09, 0.105, 0.118, 1.0)  # 青灰
    ramp.color_ramp.elements[2].position = 0.88
    ramp.color_ramp.elements[2].color = (0.14, 0.155, 0.145, 1.0)  # 轻微风化灰绿
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    rough_ramp = nodes.new(type="ShaderNodeValToRGB")
    rough_ramp.location = (-40, -60)
    rough_ramp.color_ramp.elements[0].position = 0.2
    rough_ramp.color_ramp.elements[0].color = (0.48, 0.48, 0.48, 1.0)
    rough_ramp.color_ramp.elements[1].position = 0.85
    rough_ramp.color_ramp.elements[1].color = (0.68, 0.68, 0.68, 1.0)
    links.new(noise.outputs["Fac"], rough_ramp.inputs["Fac"])
    links.new(rough_ramp.outputs["Color"], bsdf.inputs["Roughness"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.20
    bump.inputs["Distance"].default_value = 0.01
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.5)
    return mat


def _create_terracotta() -> Any:
    """陶土水缸/陶盆：赤陶暖色基底 + 窑变明暗斑驳 + 粗陶颗粒感。"""
    mat, nodes, links, bsdf, _ = _reset_material("terracotta")
    mapping = _add_object_mapping(nodes, links, scale=(2.2, 2.2, 2.2), location=(-1050, 0))

    noise_macro = nodes.new(type="ShaderNodeNoiseTexture")
    noise_macro.location = (-600, 180)
    noise_macro.inputs["Scale"].default_value = 3.6
    noise_macro.inputs["Detail"].default_value = 6.0
    noise_macro.inputs["Roughness"].default_value = 0.66
    links.new(mapping.outputs["Vector"], noise_macro.inputs["Vector"])

    noise_grit = nodes.new(type="ShaderNodeNoiseTexture")
    noise_grit.location = (-600, -120)
    noise_grit.inputs["Scale"].default_value = 38.0
    noise_grit.inputs["Detail"].default_value = 9.0
    noise_grit.inputs["Roughness"].default_value = 0.78
    links.new(mapping.outputs["Vector"], noise_grit.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-280, 180)
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.28, 0.11, 0.068, 1.0)  # 深赤褐
    elem_mid = ramp.color_ramp.elements.new(0.55)
    elem_mid.color = (0.48, 0.21, 0.12, 1.0)  # 经典陶土橙褐
    ramp.color_ramp.elements[2].position = 0.85
    ramp.color_ramp.elements[2].color = (0.58, 0.28, 0.17, 1.0)
    links.new(noise_macro.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    rough_ramp = nodes.new(type="ShaderNodeValToRGB")
    rough_ramp.location = (-40, -60)
    rough_ramp.color_ramp.elements[0].position = 0.2
    rough_ramp.color_ramp.elements[0].color = (0.72, 0.72, 0.72, 1.0)
    rough_ramp.color_ramp.elements[1].position = 0.85
    rough_ramp.color_ramp.elements[1].color = (0.89, 0.89, 0.89, 1.0)
    links.new(noise_macro.outputs["Fac"], rough_ramp.inputs["Fac"])
    links.new(rough_ramp.outputs["Color"], bsdf.inputs["Roughness"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (120, -240)
    bump.inputs["Strength"].default_value = 0.24
    bump.inputs["Distance"].default_value = 0.01
    links.new(noise_grit.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.34)
    return mat


def _create_dark_bronze() -> Any:
    """古铜门环/五金件。"""
    mat, _, _, bsdf, _ = _reset_material("dark_bronze")
    set_bsdf_input(bsdf, "Base Color", (0.19, 0.14, 0.085, 1.0))
    set_bsdf_input(bsdf, "Metallic", 0.88)
    set_bsdf_input(bsdf, "Roughness", 0.45)
    return mat


def _create_still_water() -> Any:
    """水缸内平静水面（深青反光带微弱涟漪）。"""
    mat, nodes, links, bsdf, _ = _reset_material("still_water")
    mapping = _add_object_mapping(nodes, links, scale=(4.0, 4.0, 4.0), location=(-950, -140))

    noise = nodes.new(type="ShaderNodeNoiseTexture")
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

    set_bsdf_input(bsdf, "Base Color", (0.03, 0.07, 0.075, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.04)
    set_bsdf_input(bsdf, "IOR", 1.333)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.65)
    return mat


def _create_interior_shadow() -> Any:
    """门洞后方深暗背板，避免微开门缝漏出天空亮背景。"""
    mat, _, _, bsdf, _ = _reset_material("interior_shadow")
    set_bsdf_input(bsdf, "Base Color", (0.025, 0.022, 0.020, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.95)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.1)
    return mat


def build_material_library() -> Dict[str, Any]:
    """构建并返回全部程序化材质字典。"""
    return {
        "white_wall": _create_white_wall(),
        "bluestone": _create_bluestone(),
        "old_wood": _create_old_wood(),
        "dark_tile": _create_dark_tile(),
        "terracotta": _create_terracotta(),
        "dark_bronze": _create_dark_bronze(),
        "still_water": _create_still_water(),
        "interior_shadow": _create_interior_shadow(),
    }
