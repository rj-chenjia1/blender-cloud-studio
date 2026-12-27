"""Blender 4.2 现代单身公寓写实材质库（v3 专业 PBR 升级版）：全套 Poly Haven 2K 室内扫描贴图 + 实拍裁剪贴图。

核心升级：
- 地板、墙面、大理石、纯棉床品、亚麻窗帘/沙发、拉丝金属全面升级为 Poly Haven 2K 真实扫描 PBR（Diffuse + Roughness + Normal）；
- 自动精准映射 projects/my_bedroom/inputs/ 中的实拍贴图（screen_laptop.jpg / mousepad_kirby.jpg / window_view.jpg / tex_wall_tile.jpg）；
- 严格遵守 Blender 4.2 LTS 节点规范（仅用 ShaderNodeTexNoise 与 ShaderNodeMix RGBA）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.scene_utils import get_drive_paths, load_config


def set_bsdf_input(bsdf: Any, name: str, value: Any) -> bool:
    """安全设置 Principled BSDF 输入值。"""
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
    factor: float = 0.48,
    dark_tint: Tuple[float, float, float, float] = (0.34, 0.34, 0.36, 1.0),
    location: Tuple[float, float] = (200, 220),
) -> Any:
    """在墙角、家具接触缝与布料褶皱处叠加真实 AO 环境光遮蔽。"""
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
    output.location = (980, 0)
    bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    bsdf.location = (560, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat, nodes, links, bsdf, output


def _add_world_mapping(
    nodes: Any,
    links: Any,
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    rotation: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    location: Tuple[float, float] = (-1320, 0),
) -> Any:
    """基于世界坐标 (Position) 创建稳定比例映射，不受不同对象缩放影响。"""
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (location[0], location[1])
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (location[0] + 200, location[1])
    mapping.inputs["Scale"].default_value = scale
    mapping.inputs["Rotation"].default_value = rotation
    links.new(geom.outputs["Position"], mapping.inputs["Vector"])
    return mapping


def _add_wall_planar_vector(
    nodes: Any,
    links: Any,
    location: Tuple[float, float] = (-1460, 0),
) -> Tuple[Any, Any]:
    """构建世界空间竖墙 2D 平面坐标 (U = X + Y, V = Z, 0)。"""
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
    """扫描当前项目 inputs/ 目录中的实拍裁剪贴图。"""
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


def _build_pbr_box(
    name: str,
    tex_paths: Dict[str, Path],
    mapping_scale: Tuple[float, float, float],
    tint_rgba: Tuple[float, float, float, float],
    tint_mode: str = "MULTIPLY",
    tint_factor: float = 0.85,
    rough_range: Tuple[float, float] = (0.45, 0.85),
    normal_strength: float = 0.45,
    desaturate: float = 0.0,
    brightness_mult: float = 1.0,
    specular_ior: float = 0.30,
    sheen_weight: float = 0.0,
    metallic: float = 0.0,
    coat_weight: float = 0.0,
    ao_distance: float = 0.40,
    ao_factor: float = 0.48,
    rotation: Tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> Any:
    """基于世界空间 BOX 投影构建真实 2K Poly Haven PBR 材质（含真实粗糙度、法线与 AO）。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    mapping = _add_world_mapping(nodes, links, scale=mapping_scale, rotation=rotation, location=(-1320, 0))

    diff_node = nodes.new(type="ShaderNodeTexImage")
    diff_node.location = (-860, 260)
    diff_node.projection = "BOX"
    diff_node.projection_blend = 0.18
    diff_node.image = _load_image(tex_paths["diff"], "sRGB")
    links.new(mapping.outputs["Vector"], diff_node.inputs["Vector"])

    color_sock = diff_node.outputs["Color"]

    if desaturate > 0.0 or abs(brightness_mult - 1.0) > 1e-3:
        hsv = nodes.new(type="ShaderNodeHueSaturation")
        hsv.location = (-580, 260)
        hsv.inputs["Saturation"].default_value = max(0.0, 1.0 - desaturate)
        hsv.inputs["Value"].default_value = brightness_mult
        links.new(color_sock, hsv.inputs["Color"])
        color_sock = hsv.outputs["Color"]

    _, _, tint_a, tint_b, col_out = create_mix_color(nodes, tint_mode, tint_factor, location=(-320, 260))
    links.new(color_sock, tint_a)
    tint_b.default_value = tint_rgba

    col_out = _apply_ao_crevice(nodes, links, col_out, distance=ao_distance, factor=ao_factor, location=(140, 220))
    links.new(col_out, bsdf.inputs["Base Color"])

    if "rough" in tex_paths:
        rough_node = nodes.new(type="ShaderNodeTexImage")
        rough_node.location = (-860, -240)
        rough_node.projection = "BOX"
        rough_node.projection_blend = 0.18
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
        nor_node.projection_blend = 0.18
        nor_node.image = _load_image(tex_paths["nor_gl"], "Non-Color")
        links.new(mapping.outputs["Vector"], nor_node.inputs["Vector"])

        normal_map = nodes.new(type="ShaderNodeNormalMap")
        normal_map.location = (-360, -500)
        normal_map.inputs["Strength"].default_value = normal_strength
        links.new(nor_node.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Metallic", metallic)
    set_bsdf_input(bsdf, "Specular IOR Level", specular_ior)
    if sheen_weight > 0.0:
        set_bsdf_input(bsdf, "Sheen Weight", sheen_weight)
        set_bsdf_input(bsdf, "Sheen Roughness", 0.58)
    if coat_weight > 0.0:
        set_bsdf_input(bsdf, "Coat Weight", coat_weight)
        set_bsdf_input(bsdf, "Coat Roughness", 0.14)
    return mat


def _create_wall_white(cache: Dict[str, Dict[str, Path]]) -> Any:
    """室内哑光乳胶漆墙面（v4 微暖色温与更深墙角 AO）。"""
    tex = cache.get("plaster_indoor") or cache.get("white_wall")
    if tex:
        return _build_pbr_box(
            "wall_white",
            tex,
            mapping_scale=(0.55, 0.55, 0.55),
            tint_rgba=(0.74, 0.735, 0.715, 1.0),
            tint_mode="MIX",
            tint_factor=0.78,
            rough_range=(0.86, 0.95),
            normal_strength=0.14,
            desaturate=0.80,
            brightness_mult=1.08,
            specular_ior=0.15,
            ao_distance=0.65,
            ao_factor=0.60,
        )
    return _create_matte_cabinet("wall_white", (0.74, 0.735, 0.715, 1.0), roughness=0.90, specular=0.15, ao_factor=0.60)


def _create_ceiling_oneway(name: str = "ceiling_oneway", emissive_strength: float = 0.0) -> Any:
    """单向可见哑光白吊顶/灯罩：室内仰视实体（或发光）且物理遮光；顶部俯视透明直视室内。"""
    mat, nodes, links, bsdf, output = _reset_material(name)
    mat.use_backface_culling = True

    rgb = nodes.new(type="ShaderNodeRGB")
    rgb.location = (-280, 220)
    rgb.outputs[0].default_value = (0.74, 0.745, 0.75, 1.0)

    col_out = _apply_ao_crevice(nodes, links, rgb.outputs[0], distance=0.45, factor=0.42, location=(140, 220))
    links.new(col_out, bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.90 if emissive_strength <= 0.0 else 0.24)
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


def _create_floor_wood(cache: Dict[str, Dict[str, Path]]) -> Any:
    """卧室浅冷灰橡木复合地板（v4 定量压深底色并增强油润反光层次）。"""
    tex = cache.get("laminate_floor") or cache.get("old_wood")
    if tex:
        return _build_pbr_box(
            "floor_wood",
            tex,
            mapping_scale=(0.52, 0.52, 0.52),
            tint_rgba=(0.24, 0.23, 0.215, 1.0),
            tint_mode="MULTIPLY",
            tint_factor=0.84,
            rough_range=(0.18, 0.36),
            normal_strength=0.44,
            desaturate=0.82,
            brightness_mult=0.95,
            specular_ior=0.50,
            coat_weight=0.26,
            ao_distance=0.55,
            ao_factor=0.66,
        )
    return _create_matte_cabinet("floor_wood", (0.20, 0.195, 0.185, 1.0), roughness=0.30, ao_factor=0.62)


def _create_tile_surface(
    name: str,
    cache: Dict[str, Dict[str, Path]],
    inputs_tex: Dict[str, Path],
    base_rgba: Tuple[float, float, float, float],
    mortar_rgba: Tuple[float, float, float, float],
    rough_range: Tuple[float, float],
    brick_w: float,
    row_h: float,
    vertical_wall: bool = False,
    coat_weight: float = 0.16,
    use_real_wall_photo: bool = False,
) -> Any:
    """厨卫大理石瓷砖（融合实拍 tex_wall_tile.jpg 或 Poly Haven 2K marble_01 PBR + 规整 2D 砖缝与微凹法线）。"""
    mat, nodes, links, bsdf, _ = _reset_material(name)
    if vertical_wall:
        pos_3d, tile_vec = _add_wall_planar_vector(nodes, links, location=(-1520, 0))
    else:
        geom = nodes.new(type="ShaderNodeNewGeometry")
        geom.location = (-1380, 0)
        pos_3d = geom.outputs["Position"]
        tile_vec = geom.outputs["Position"]

    # 1. 基础大理石云雾肌理（优先用实拍裁切瓷砖或 Poly Haven 2K marble_01）
    photo_path = inputs_tex.get("tex_wall_tile") if use_real_wall_photo else None
    marble_pbr = cache.get("marble_indoor")

    if photo_path is not None:
        map_img = nodes.new(type="ShaderNodeMapping")
        map_img.location = (-1040, 260)
        map_img.inputs["Scale"].default_value = (0.75, 0.75, 0.75)
        links.new(tile_vec, map_img.inputs["Vector"])

        tex_img = nodes.new(type="ShaderNodeTexImage")
        tex_img.location = (-800, 260)
        tex_img.image = _load_image(photo_path, "sRGB")
        links.new(map_img.outputs["Vector"], tex_img.inputs["Vector"])

        hsv = nodes.new(type="ShaderNodeHueSaturation")
        hsv.location = (-540, 260)
        hsv.inputs["Saturation"].default_value = 0.25
        hsv.inputs["Value"].default_value = 1.06
        links.new(tex_img.outputs["Color"], hsv.inputs["Color"])
        stone_col = hsv.outputs["Color"]
    elif marble_pbr is not None:
        map_img = nodes.new(type="ShaderNodeMapping")
        map_img.location = (-1040, 260)
        map_img.inputs["Scale"].default_value = (0.55, 0.55, 0.55)
        links.new(pos_3d, map_img.inputs["Vector"])

        tex_img = nodes.new(type="ShaderNodeTexImage")
        tex_img.location = (-800, 260)
        tex_img.projection = "BOX"
        tex_img.projection_blend = 0.20
        tex_img.image = _load_image(marble_pbr["diff"], "sRGB")
        links.new(map_img.outputs["Vector"], tex_img.inputs["Vector"])

        hsv = nodes.new(type="ShaderNodeHueSaturation")
        hsv.location = (-560, 260)
        hsv.inputs["Saturation"].default_value = 0.15
        hsv.inputs["Value"].default_value = 1.0
        links.new(tex_img.outputs["Color"], hsv.inputs["Color"])

        _, _, ta, tb, stone_col = create_mix_color(nodes, "MULTIPLY", 0.88, location=(-360, 260))
        links.new(hsv.outputs["Color"], ta)
        tb.default_value = base_rgba
    else:
        noise = nodes.new(type="ShaderNodeTexNoise")
        noise.location = (-820, 260)
        noise.inputs["Scale"].default_value = 2.6
        noise.inputs["Detail"].default_value = 8.0
        noise.inputs["Distortion"].default_value = 1.8
        links.new(pos_3d, noise.inputs["Vector"])
        ramp = nodes.new(type="ShaderNodeValToRGB")
        ramp.location = (-540, 260)
        ramp.color_ramp.elements[0].position = 0.28
        ramp.color_ramp.elements[0].color = (base_rgba[0] * 0.72, base_rgba[1] * 0.72, base_rgba[2] * 0.72, 1.0)
        ramp.color_ramp.elements[1].position = 0.75
        ramp.color_ramp.elements[1].color = base_rgba
        links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        stone_col = ramp.outputs["Color"]

    # 2. 精确 2D 瓷砖缝叠加
    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-820, -120)
    brick.offset = 0.0
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.0035
    brick.inputs["Mortar Smooth"].default_value = 0.15
    brick.inputs["Brick Width"].default_value = brick_w
    brick.inputs["Row Height"].default_value = row_h
    brick.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
    brick.inputs["Color2"].default_value = (0.965, 0.97, 0.975, 1.0)
    brick.inputs["Mortar"].default_value = mortar_rgba
    links.new(tile_vec, brick.inputs["Vector"])

    _, _, ma, mb, col_out = create_mix_color(nodes, "MULTIPLY", 0.88, location=(-140, 220))
    links.new(stone_col, ma)
    links.new(brick.outputs["Color"], mb)

    col_out = _apply_ao_crevice(nodes, links, col_out, distance=0.46, factor=0.56, location=(180, 220))
    links.new(col_out, bsdf.inputs["Base Color"])

    # 粗糙度（若有 marble_01 rough 贴图则接入）
    if marble_pbr is not None and "rough" in marble_pbr:
        r_map = nodes.new(type="ShaderNodeMapping")
        r_map.location = (-1040, -340)
        r_map.inputs["Scale"].default_value = (0.55, 0.55, 0.55)
        links.new(pos_3d, r_map.inputs["Vector"])
        r_img = nodes.new(type="ShaderNodeTexImage")
        r_img.location = (-800, -340)
        r_img.projection = "BOX"
        r_img.image = _load_image(marble_pbr["rough"], "Non-Color")
        links.new(r_map.outputs["Vector"], r_img.inputs["Vector"])
        mr = nodes.new(type="ShaderNodeMapRange")
        mr.location = (-340, -300)
        mr.clamp = True
        mr.inputs["To Min"].default_value = rough_range[0]
        mr.inputs["To Max"].default_value = rough_range[1]
        links.new(r_img.outputs["Color"], mr.inputs["Value"])
        links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])
    else:
        set_bsdf_input(bsdf, "Roughness", sum(rough_range) * 0.5)

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (220, -320)
    bump.invert = True
    bump.inputs["Strength"].default_value = 0.20
    bump.inputs["Distance"].default_value = 0.004
    links.new(brick.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Specular IOR Level", 0.55)
    set_bsdf_input(bsdf, "Coat Weight", coat_weight)
    set_bsdf_input(bsdf, "Coat Roughness", 0.07)
    return mat


def _create_pbr_fabric(
    name: str,
    cache: Dict[str, Dict[str, Path]],
    pbr_key: str,
    tint_rgba: Tuple[float, float, float, float],
    scale: float = 2.6,
    rough_range: Tuple[float, float] = (0.86, 0.96),
    normal_strength: float = 0.55,
    sheen: float = 0.46,
    ao_dist: float = 0.28,
    ao_factor: float = 0.58,
) -> Any:
    """使用 Poly Haven 2K 真实针织纯棉/粗亚麻 PBR 贴图（零塑料反光，真实纤维凹凸与柔光）。"""
    tex = cache.get(pbr_key) or cache.get("fabric_cotton") or cache.get("fabric_linen")
    if tex:
        return _build_pbr_box(
            name,
            tex,
            mapping_scale=(scale, scale, scale),
            tint_rgba=tint_rgba,
            tint_mode="MULTIPLY",
            tint_factor=0.92,
            rough_range=rough_range,
            normal_strength=normal_strength,
            desaturate=0.88,
            brightness_mult=1.35,
            specular_ior=0.06,
            sheen_weight=sheen,
            ao_distance=ao_dist,
            ao_factor=ao_factor,
        )

    # 回退程序化高密度哑光织物
    mat, nodes, links, bsdf, _ = _reset_material(name)
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1160, 0)
    weave = nodes.new(type="ShaderNodeTexNoise")
    weave.location = (-740, -100)
    weave.inputs["Scale"].default_value = 140.0
    weave.inputs["Detail"].default_value = 8.0
    links.new(geom.outputs["Position"], weave.inputs["Vector"])

    rgb = nodes.new(type="ShaderNodeRGB")
    rgb.location = (-400, 200)
    rgb.outputs[0].default_value = tint_rgba
    col_out = _apply_ao_crevice(nodes, links, rgb.outputs[0], distance=ao_dist, factor=ao_factor, location=(100, 200))
    links.new(col_out, bsdf.inputs["Base Color"])

    set_bsdf_input(bsdf, "Roughness", sum(rough_range) * 0.5)
    set_bsdf_input(bsdf, "Sheen Weight", sheen)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.06)
    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (200, -180)
    bump.inputs["Strength"].default_value = 0.14
    bump.inputs["Distance"].default_value = 0.003
    links.new(weave.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _create_pbr_metal(
    name: str,
    cache: Dict[str, Dict[str, Path]],
    rgba: Tuple[float, float, float, float],
    metallic: float = 0.92,
    rough_range: Tuple[float, float] = (0.20, 0.36),
    normal_strength: float = 0.15,
) -> Any:
    tex = cache.get("metal_brushed")
    if tex and normal_strength > 0.0:
        return _build_pbr_box(
            name,
            tex,
            mapping_scale=(1.4, 1.4, 1.4),
            tint_rgba=rgba,
            tint_mode="MIX",
            tint_factor=0.72,
            rough_range=rough_range,
            normal_strength=normal_strength,
            desaturate=0.90,
            brightness_mult=1.15,
            metallic=metallic,
            specular_ior=0.50,
            ao_distance=0.25,
            ao_factor=0.32,
        )
    mat, _, _, bsdf, _ = _reset_material(name)
    set_bsdf_input(bsdf, "Base Color", rgba)
    set_bsdf_input(bsdf, "Metallic", metallic)
    set_bsdf_input(bsdf, "Roughness", sum(rough_range) * 0.5)
    return mat


def _create_matte_cabinet(
    name: str,
    rgba: Tuple[float, float, float, float],
    roughness: float = 0.42,
    specular: float = 0.34,
    ao_factor: float = 0.45,
) -> Any:
    mat, nodes, links, bsdf, _ = _reset_material(name)
    rgb = nodes.new(type="ShaderNodeRGB")
    rgb.location = (-280, 220)
    rgb.outputs[0].default_value = rgba
    col_out = _apply_ao_crevice(nodes, links, rgb.outputs[0], distance=0.32, factor=ao_factor, location=(120, 220))
    links.new(col_out, bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", roughness)
    set_bsdf_input(bsdf, "Specular IOR Level", specular)
    return mat


def _create_quartz_countertop() -> Any:
    mat, nodes, links, bsdf, _ = _reset_material("countertop_quartz")
    mapping = _add_world_mapping(nodes, links, scale=(8.0, 8.0, 8.0), location=(-1200, 0))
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


def _create_desk_marble(cache: Dict[str, Dict[str, Path]]) -> Any:
    """电脑桌浅冷灰大理石纹台面（使用 Poly Haven 2K marble_01 PBR 扫描纹）。"""
    tex = cache.get("marble_indoor")
    if tex:
        return _build_pbr_box(
            "desk_marble_grey",
            tex,
            mapping_scale=(1.25, 1.25, 1.25),
            tint_rgba=(0.64, 0.66, 0.68, 1.0),
            tint_mode="MULTIPLY",
            tint_factor=0.72,
            rough_range=(0.18, 0.32),
            normal_strength=0.14,
            desaturate=0.75,
            brightness_mult=0.95,
            specular_ior=0.48,
            coat_weight=0.16,
            ao_distance=0.24,
            ao_factor=0.48,
            rotation=(0.0, 0.0, 0.45),
        )
    return _create_matte_cabinet("desk_marble_grey", (0.52, 0.54, 0.55, 1.0), roughness=0.22)


def _create_arch_glass() -> Any:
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
    mat, _, _, bsdf, _ = _reset_material("glass_dark_smoke")
    set_bsdf_input(bsdf, "Base Color", (0.04, 0.045, 0.05, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.08)
    set_bsdf_input(bsdf, "Transmission Weight", 0.45)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.65)
    return mat


def _create_polka_mat() -> Any:
    mat, nodes, links, bsdf, _ = _reset_material("mat_polka_red")
    mapping = _add_world_mapping(nodes, links, scale=(13.0, 13.0, 13.0), location=(-1200, 160))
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
    set_bsdf_input(bsdf, "Specular IOR Level", 0.06)
    return mat


def _create_wood_tone(name: str, col_dark: Tuple[float, float, float, float], col_light: Tuple[float, float, float, float], roughness: float = 0.48) -> Any:
    mat, nodes, links, bsdf, _ = _reset_material(name)
    mapping = _add_world_mapping(nodes, links, scale=(6.0, 1.6, 1.6), location=(-1150, 0))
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


def _create_emissive(name: str, rgba: Tuple[float, float, float, float], strength: float, base_rgba: Tuple[float, float, float, float] = (0.9, 0.9, 0.9, 1.0)) -> Any:
    mat, _, _, bsdf, _ = _reset_material(name)
    set_bsdf_input(bsdf, "Base Color", base_rgba)
    set_bsdf_input(bsdf, "Roughness", 0.20)
    set_bsdf_input(bsdf, "Emission Color", rgba)
    set_bsdf_input(bsdf, "Emission Strength", strength)
    return mat


def _create_laptop_screen(inputs_tex: Dict[str, Path]) -> Any:
    """笔记本屏幕：按世界 (Y, Z) 精准映射实拍透视校正图 screen_laptop.jpg（缺失时回退横向暗黑 UI）。"""
    mat, nodes, links, bsdf, _ = _reset_material("laptop_screen_glow")

    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1380, 120)
    sep = nodes.new(type="ShaderNodeSeparateXYZ")
    sep.location = (-1180, 120)
    links.new(geom.outputs["Position"], sep.inputs["Vector"])

    mr_u = nodes.new(type="ShaderNodeMapRange")
    mr_u.clamp = True
    mr_u.location = (-960, 220)
    mr_u.inputs["From Min"].default_value = 4.888
    mr_u.inputs["From Max"].default_value = 5.212
    mr_u.inputs["To Min"].default_value = 0.0
    mr_u.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Y"], mr_u.inputs["Value"])

    mr_v = nodes.new(type="ShaderNodeMapRange")
    mr_v.clamp = True
    mr_v.location = (-960, -20)
    mr_v.inputs["From Min"].default_value = 0.792
    mr_v.inputs["From Max"].default_value = 0.996
    mr_v.inputs["To Min"].default_value = 0.0
    mr_v.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Z"], mr_v.inputs["Value"])

    comb = nodes.new(type="ShaderNodeCombineXYZ")
    comb.location = (-740, 100)
    links.new(mr_u.outputs["Result"], comb.inputs["X"])
    links.new(mr_v.outputs["Result"], comb.inputs["Y"])

    tex_path = inputs_tex.get("screen_laptop") or inputs_tex.get("detail_laptop")
    if tex_path is not None:
        tex = nodes.new(type="ShaderNodeTexImage")
        tex.location = (-440, 120)
        tex.extension = "EXTEND"
        tex.image = _load_image(tex_path, "sRGB")
        links.new(comb.outputs["Vector"], tex.inputs["Vector"])
        links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        if bsdf.inputs.get("Emission Color") is not None:
            links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
        set_bsdf_input(bsdf, "Emission Strength", 1.15)
        set_bsdf_input(bsdf, "Roughness", 0.09)
        return mat

    # 程序化回退（横向深色编辑器）
    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-480, 140)
    brick.offset = 0.35
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.012
    brick.inputs["Brick Width"].default_value = 0.22
    brick.inputs["Row Height"].default_value = 0.036
    brick.inputs["Color1"].default_value = (0.045, 0.052, 0.068, 1.0)
    brick.inputs["Color2"].default_value = (0.15, 0.175, 0.22, 1.0)
    brick.inputs["Mortar"].default_value = (0.016, 0.019, 0.026, 1.0)
    links.new(comb.outputs["Vector"], brick.inputs["Vector"])
    links.new(brick.outputs["Color"], bsdf.inputs["Base Color"])
    if bsdf.inputs.get("Emission Color") is not None:
        links.new(brick.outputs["Color"], bsdf.inputs["Emission Color"])
    set_bsdf_input(bsdf, "Emission Strength", 1.35)
    set_bsdf_input(bsdf, "Roughness", 0.10)
    return mat


def _create_kirby_mousepad(inputs_tex: Dict[str, Path]) -> Any:
    """卡比鼠标垫：按世界 (Y, X) 精准正立映射实拍 mousepad_kirby.jpg（完整清晰显示卡比与汉字）。"""
    mat, nodes, links, bsdf, _ = _reset_material("mousepad_kirby")

    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1380, 120)
    sep = nodes.new(type="ShaderNodeSeparateXYZ")
    sep.location = (-1180, 120)
    links.new(geom.outputs["Position"], sep.inputs["Vector"])

    # 从桌前 (+X 看向 -X)：Y 增方向为右 (U: 0->1)，X 减方向为上 (V: 0->1)
    mr_u = nodes.new(type="ShaderNodeMapRange")
    mr_u.clamp = True
    mr_u.location = (-960, 220)
    mr_u.inputs["From Min"].default_value = 5.28
    mr_u.inputs["From Max"].default_value = 5.56
    mr_u.inputs["To Min"].default_value = 0.0
    mr_u.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Y"], mr_u.inputs["Value"])

    mr_v = nodes.new(type="ShaderNodeMapRange")
    mr_v.clamp = True
    mr_v.location = (-960, -20)
    mr_v.inputs["From Min"].default_value = 0.57
    mr_v.inputs["From Max"].default_value = 0.33
    mr_v.inputs["To Min"].default_value = 0.0
    mr_v.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["X"], mr_v.inputs["Value"])

    comb = nodes.new(type="ShaderNodeCombineXYZ")
    comb.location = (-740, 100)
    links.new(mr_u.outputs["Result"], comb.inputs["X"])
    links.new(mr_v.outputs["Result"], comb.inputs["Y"])

    tex_path = inputs_tex.get("mousepad_kirby")
    if tex_path is not None:
        tex = nodes.new(type="ShaderNodeTexImage")
        tex.location = (-440, 120)
        tex.extension = "EXTEND"
        tex.image = _load_image(tex_path, "sRGB")
        links.new(comb.outputs["Vector"], tex.inputs["Vector"])
        col_out = _apply_ao_crevice(nodes, links, tex.outputs["Color"], distance=0.10, factor=0.32, location=(100, 120))
        links.new(col_out, bsdf.inputs["Base Color"])
        set_bsdf_input(bsdf, "Roughness", 0.86)
        set_bsdf_input(bsdf, "Specular IOR Level", 0.08)
        return mat

    # 程序化回退
    mapping = nodes.new(type="ShaderNodeMapping")
    mapping.location = (-1080, -220)
    mapping.vector_type = "TEXTURE"
    mapping.inputs["Location"].default_value = (0.44, 5.41, 0.74)
    mapping.inputs["Scale"].default_value = (0.11, 0.12, 0.12)
    links.new(geom.outputs["Position"], mapping.inputs["Vector"])
    grad = nodes.new(type="ShaderNodeTexGradient")
    grad.gradient_type = "SPHERICAL"
    grad.location = (-780, -220)
    links.new(mapping.outputs["Vector"], grad.inputs["Vector"])
    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-440, -220)
    ramp.color_ramp.elements[0].position = 0.24
    ramp.color_ramp.elements[0].color = (0.70, 0.63, 0.50, 1.0)
    ramp.color_ramp.elements[1].position = 0.32
    ramp.color_ramp.elements[1].color = (0.78, 0.42, 0.52, 1.0)
    links.new(grad.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.86)
    return mat


def _create_exterior_city_building(inputs_tex: Dict[str, Path]) -> Any:
    """窗外对侧高层住宅实景（优先映射实拍 window_view.jpg，带来逼真的室外阳光建筑纵深）。"""
    mat, nodes, links, bsdf, _ = _reset_material("exterior_building")
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-1380, 140)
    sep = nodes.new(type="ShaderNodeSeparateXYZ")
    sep.location = (-1180, 140)
    links.new(geom.outputs["Position"], sep.inputs["Vector"])

    tex_path = inputs_tex.get("window_view")
    if tex_path is not None:
        mr_u = nodes.new(type="ShaderNodeMapRange")
        mr_u.location = (-960, 220)
        mr_u.inputs["From Min"].default_value = -1.5
        mr_u.inputs["From Max"].default_value = 4.5
        mr_u.inputs["To Min"].default_value = 0.0
        mr_u.inputs["To Max"].default_value = 1.0
        links.new(sep.outputs["X"], mr_u.inputs["Value"])

        mr_v = nodes.new(type="ShaderNodeMapRange")
        mr_v.location = (-960, -20)
        mr_v.inputs["From Min"].default_value = -1.0
        mr_v.inputs["From Max"].default_value = 5.5
        mr_v.inputs["To Min"].default_value = 0.0
        mr_v.inputs["To Max"].default_value = 1.0
        links.new(sep.outputs["Z"], mr_v.inputs["Value"])

        comb = nodes.new(type="ShaderNodeCombineXYZ")
        comb.location = (-740, 100)
        links.new(mr_u.outputs["Result"], comb.inputs["X"])
        links.new(mr_v.outputs["Result"], comb.inputs["Y"])

        tex = nodes.new(type="ShaderNodeTexImage")
        tex.location = (-440, 140)
        tex.image = _load_image(tex_path, "sRGB")
        links.new(comb.outputs["Vector"], tex.inputs["Vector"])
        links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        if bsdf.inputs.get("Emission Color") is not None:
            links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
        set_bsdf_input(bsdf, "Emission Strength", 1.65)
        set_bsdf_input(bsdf, "Roughness", 0.85)
        return mat

    # 程序化回退（多层窗格）
    comb = nodes.new(type="ShaderNodeCombineXYZ")
    comb.location = (-940, 140)
    links.new(sep.outputs["X"], comb.inputs["X"])
    links.new(sep.outputs["Z"], comb.inputs["Y"])
    brick = nodes.new(type="ShaderNodeTexBrick")
    brick.location = (-640, 160)
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.28
    brick.inputs["Brick Width"].default_value = 1.65
    brick.inputs["Row Height"].default_value = 1.45
    brick.inputs["Color1"].default_value = (0.14, 0.16, 0.19, 1.0)
    brick.inputs["Color2"].default_value = (0.28, 0.29, 0.30, 1.0)
    brick.inputs["Mortar"].default_value = (0.58, 0.54, 0.48, 1.0)
    links.new(comb.outputs["Vector"], brick.inputs["Vector"])
    links.new(brick.outputs["Color"], bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.76)
    return mat


def _create_transparent_pet(
    name: str,
    rgba: Tuple[float, float, float, float],
    transmission: float = 0.82,
    roughness: float = 0.06,
    ior: float = 1.46,
) -> Any:
    """真实透明 PET / 亚克力材质（东鹏特饮瓶身、透明棉签盒）。"""
    mat, _, _, bsdf, _ = _reset_material(name)
    set_bsdf_input(bsdf, "Base Color", rgba)
    set_bsdf_input(bsdf, "Transmission Weight", transmission)
    set_bsdf_input(bsdf, "Roughness", roughness)
    set_bsdf_input(bsdf, "IOR", ior)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.60)
    set_bsdf_input(bsdf, "Coat Weight", 0.35)
    set_bsdf_input(bsdf, "Coat Roughness", 0.04)
    return mat


def _create_thin_film_bag(
    name: str,
    rgba: Tuple[float, float, float, float],
    transp_fac: float = 0.42,
    roughness: float = 0.22,
    bump_scale: float = 36.0,
) -> Any:
    """半透明褶皱 PE 塑料袋 / 粉红垃圾袋材质（细噪声折痕 + 薄膜透光）。"""
    mat, nodes, links, bsdf, output = _reset_material(name)
    geom = nodes.new(type="ShaderNodeNewGeometry")
    geom.location = (-960, -180)
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-680, -180)
    noise.inputs["Scale"].default_value = bump_scale
    noise.inputs["Detail"].default_value = 6.0
    noise.inputs["Roughness"].default_value = 0.62
    links.new(geom.outputs["Position"], noise.inputs["Vector"])

    bump = nodes.new(type="ShaderNodeBump")
    bump.location = (-260, -220)
    bump.inputs["Strength"].default_value = 0.28
    bump.inputs["Distance"].default_value = 0.008
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Base Color", rgba)
    set_bsdf_input(bsdf, "Roughness", roughness)
    set_bsdf_input(bsdf, "Transmission Weight", 0.50)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.55)
    set_bsdf_input(bsdf, "Coat Weight", 0.22)

    transp = nodes.new(type="ShaderNodeBsdfTransparent")
    transp.location = (560, -220)
    transp.inputs["Color"].default_value = (min(1.0, rgba[0] * 1.05), min(1.0, rgba[1] * 1.05), min(1.0, rgba[2] * 1.05), 1.0)

    mix_s = nodes.new(type="ShaderNodeMixShader")
    mix_s.location = (780, 0)
    mix_s.inputs["Fac"].default_value = transp_fac
    links.new(bsdf.outputs["BSDF"], mix_s.inputs[1])
    links.new(transp.outputs["BSDF"], mix_s.inputs[2])
    links.new(mix_s.outputs["Shader"], output.inputs["Surface"])
    return mat


def _create_mattress_piping() -> Any:
    """高对比黑/米白锯齿滚边床垫包边纹理（还原实拍 IMG20261227133644 床框内侧锯齿滚边）。"""
    mat, nodes, links, bsdf, _ = _reset_material("mattress_piping_trim")
    mapping = _add_world_mapping(nodes, links, scale=(1.0, 1.0, 1.0), location=(-1180, 120))
    wave = nodes.new(type="ShaderNodeTexWave")
    wave.location = (-740, 120)
    wave.wave_type = "BANDS"
    wave.bands_direction = "DIAGONAL"
    wave.inputs["Scale"].default_value = 32.0
    wave.inputs["Distortion"].default_value = 0.0
    links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.location = (-400, 120)
    ramp.color_ramp.elements[0].position = 0.36
    ramp.color_ramp.elements[0].color = (0.045, 0.050, 0.060, 1.0)
    ramp.color_ramp.elements[1].position = 0.44
    ramp.color_ramp.elements[1].color = (0.76, 0.74, 0.69, 1.0)
    links.new(wave.outputs["Fac"], ramp.inputs["Fac"])

    col_out = _apply_ao_crevice(nodes, links, ramp.outputs["Color"], distance=0.22, factor=0.45, location=(100, 120))
    links.new(col_out, bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, "Roughness", 0.85)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.12)
    return mat


def _create_uv_photo_mat(
    name: str,
    tex_path: Optional[Path],
    fallback_rgba: Tuple[float, float, float, float],
    roughness: float = 0.35,
    coat_weight: float = 0.0,
    alpha_cutout: bool = False,
) -> Any:
    """UV 映射实拍包装/键盘/立牌抠图材质（缺失贴图时优雅回退纯色材质）。"""
    mat, nodes, links, bsdf, output = _reset_material(name)
    set_bsdf_input(bsdf, "Roughness", roughness)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.42 if roughness < 0.30 else 0.25)
    if coat_weight > 0.0:
        set_bsdf_input(bsdf, "Coat Weight", coat_weight)
        set_bsdf_input(bsdf, "Coat Roughness", 0.08)

    if tex_path is None:
        set_bsdf_input(bsdf, "Base Color", fallback_rgba)
        return mat

    tc = nodes.new(type="ShaderNodeTexCoord")
    tc.location = (-780, 120)
    tex = nodes.new(type="ShaderNodeTexImage")
    tex.location = (-440, 120)
    tex.extension = "EXTEND" if not alpha_cutout else "CLIP"
    tex.image = _load_image(tex_path, "sRGB")
    links.new(tc.outputs["UV"], tex.inputs["Vector"])

    if alpha_cutout:
        links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        transp = nodes.new(type="ShaderNodeBsdfTransparent")
        transp.location = (560, -220)
        mix_s = nodes.new(type="ShaderNodeMixShader")
        mix_s.location = (780, 0)
        links.new(tex.outputs["Alpha"], mix_s.inputs["Fac"])
        links.new(transp.outputs["BSDF"], mix_s.inputs[1])
        links.new(bsdf.outputs["BSDF"], mix_s.inputs[2])
        links.new(mix_s.outputs["Shader"], output.inputs["Surface"])
    else:
        col_out = _apply_ao_crevice(nodes, links, tex.outputs["Color"], distance=0.16, factor=0.34, location=(100, 160))
        links.new(col_out, bsdf.inputs["Base Color"])
    return mat


def _create_glossy_appliance_black() -> Any:
    """黑晶钢化玻璃家电面板（侧吸油烟机、电磁炉、洗衣机触控屏）。"""
    mat, _, _, bsdf, _ = _reset_material("glass_black_appliance")
    set_bsdf_input(bsdf, "Base Color", (0.008, 0.009, 0.011, 1.0))
    set_bsdf_input(bsdf, "Roughness", 0.04)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.72)
    set_bsdf_input(bsdf, "Coat Weight", 0.75)
    set_bsdf_input(bsdf, "Coat Roughness", 0.03)
    return mat


def build_material_library(pbr_cache: Optional[Dict[str, Dict[str, Path]]] = None) -> Dict[str, Any]:
    """构建并返回现代单身公寓 v4 写实 PBR + 12 张实拍包装/抠图材质库。"""
    cache = pbr_cache or {}
    inputs_tex = _discover_inputs_textures()
    if inputs_tex:
        print(f"[materials] 加载项目 inputs/ 实拍贴图 ({len(inputs_tex)}): {', '.join(sorted(inputs_tex.keys()))}")

    mats: Dict[str, Any] = {
        # 1. 建筑主体（真实 2K PBR + 无瑕疵瓷砖釉面反光）
        "wall_white": _create_wall_white(cache),
        "ceiling_oneway": _create_ceiling_oneway("ceiling_oneway", emissive_strength=0.0),
        "ceiling_lamp_oneway": _create_ceiling_oneway("ceiling_lamp_oneway", emissive_strength=3.2),
        "floor_wood": _create_floor_wood(cache),
        "baseboard_wood": _create_matte_cabinet("baseboard_wood", (0.24, 0.23, 0.22, 1.0), roughness=0.45),
        "tile_marble_light": _create_tile_surface(
            "tile_marble_light",
            cache,
            inputs_tex,
            base_rgba=(0.56, 0.565, 0.56, 1.0),
            mortar_rgba=(0.30, 0.31, 0.32, 1.0),
            rough_range=(0.10, 0.20),
            brick_w=0.60,
            row_h=0.60,
            vertical_wall=False,
            coat_weight=0.52,
            use_real_wall_photo=True,
        ),
        "tile_wall_light": _create_tile_surface(
            "tile_wall_light",
            cache,
            inputs_tex,
            base_rgba=(0.58, 0.585, 0.58, 1.0),
            mortar_rgba=(0.34, 0.35, 0.36, 1.0),
            rough_range=(0.10, 0.20),
            brick_w=0.60,
            row_h=0.30,
            vertical_wall=True,
            coat_weight=0.52,
            use_real_wall_photo=True,
        ),
        "tile_slate_dark": _create_tile_surface(
            "tile_slate_dark",
            cache,
            inputs_tex,
            base_rgba=(0.08, 0.086, 0.092, 1.0),
            mortar_rgba=(0.032, 0.034, 0.038, 1.0),
            rough_range=(0.40, 0.56),
            brick_w=0.45,
            row_h=0.45,
            vertical_wall=False,
            coat_weight=0.0,
            use_real_wall_photo=False,
        ),
        "cabinet_dark_taupe": _create_matte_cabinet("cabinet_dark_taupe", (0.068, 0.058, 0.058, 1.0), roughness=0.34, specular=0.44, ao_factor=0.62),
        "cabinet_cream_white": _create_matte_cabinet("cabinet_cream_white", (0.75, 0.742, 0.710, 1.0), roughness=0.36, ao_factor=0.48),
        "countertop_quartz": _create_quartz_countertop(),
        "wood_warm_oak": _create_wood_tone("wood_warm_oak", (0.34, 0.20, 0.10, 1.0), (0.56, 0.36, 0.19, 1.0), roughness=0.50),
        "wood_dark_walnut": _create_wood_tone("wood_dark_walnut", (0.042, 0.036, 0.032, 1.0), (0.095, 0.082, 0.074, 1.0), roughness=0.44),
        # 2. 拉丝金属与高反光玻璃
        "metal_stainless": _create_pbr_metal("metal_stainless", cache, (0.68, 0.69, 0.70, 1.0), metallic=0.92, rough_range=(0.18, 0.32), normal_strength=0.14),
        "sink_dark_stainless": _create_pbr_metal("sink_dark_stainless", cache, (0.34, 0.35, 0.36, 1.0), metallic=0.88, rough_range=(0.24, 0.38), normal_strength=0.18),
        "metal_chrome": _create_pbr_metal("metal_chrome", cache, (0.86, 0.87, 0.88, 1.0), metallic=0.98, rough_range=(0.04, 0.10), normal_strength=0.0),
        "metal_dark_frame": _create_pbr_metal("metal_dark_frame", cache, (0.038, 0.040, 0.044, 1.0), metallic=0.64, rough_range=(0.30, 0.44), normal_strength=0.10),
        "metal_gold_trim": _create_pbr_metal("metal_gold_trim", cache, (0.64, 0.49, 0.22, 1.0), metallic=0.90, rough_range=(0.22, 0.32), normal_strength=0.08),
        "fridge_brushed_silver": _create_pbr_metal("fridge_brushed_silver", cache, (0.38, 0.395, 0.41, 1.0), metallic=0.82, rough_range=(0.24, 0.38), normal_strength=0.16),
        "glass_window": _create_arch_glass(),
        "glass_frosted": _create_frosted_glass(),
        "glass_dark_smoke": _create_smoked_glass(),
        "glass_black_appliance": _create_glossy_appliance_black(),
        "mirror_glass": _create_pbr_metal("mirror_glass", cache, (0.88, 0.90, 0.90, 1.0), metallic=0.97, rough_range=(0.01, 0.03), normal_strength=0.0),
        # 3. 真实 2K Poly Haven 纯棉 & 亚麻扫描织物 + 锯齿床垫滚边
        "curtain_steel_blue": _create_pbr_fabric("curtain_steel_blue", cache, "fabric_linen", (0.115, 0.305, 0.435, 1.0), scale=2.8, normal_strength=0.58, sheen=0.48),
        "bedsheet_slate_blue": _create_pbr_fabric("bedsheet_slate_blue", cache, "fabric_cotton", (0.140, 0.215, 0.302, 1.0), scale=3.6, normal_strength=0.48, sheen=0.45),
        "pillow_charcoal_grey": _create_pbr_fabric("pillow_charcoal_grey", cache, "fabric_cotton", (0.108, 0.130, 0.162, 1.0), scale=3.8, normal_strength=0.46, sheen=0.40),
        "cushion_cream_tufted": _create_pbr_fabric("cushion_cream_tufted", cache, "fabric_cotton", (0.72, 0.66, 0.51, 1.0), scale=3.4, normal_strength=0.50, sheen=0.48),
        "duvet_cream_white": _create_pbr_fabric("duvet_cream_white", cache, "fabric_cotton", (0.76, 0.74, 0.69, 1.0), scale=3.2, normal_strength=0.50, sheen=0.44),
        "blanket_sky_fleece": _create_pbr_fabric("blanket_sky_fleece", cache, "fabric_linen", (0.205, 0.355, 0.485, 1.0), scale=3.8, normal_strength=0.68, sheen=0.62),
        "blanket_grey_velvet": _create_pbr_fabric("blanket_grey_velvet", cache, "fabric_linen", (0.20, 0.21, 0.225, 1.0), scale=3.6, normal_strength=0.66, sheen=0.65),
        "mattress_piping_trim": _create_mattress_piping(),
        "wardrobe_navy_fabric": _create_pbr_fabric("wardrobe_navy_fabric", cache, "fabric_linen", (0.042, 0.088, 0.165, 1.0), scale=3.2, normal_strength=0.50, sheen=0.28),
        "sofa_dark_grey": _create_pbr_fabric("sofa_dark_grey", cache, "fabric_linen", (0.072, 0.076, 0.085, 1.0), scale=3.0, normal_strength=0.62, sheen=0.34),
        "clothes_black": _create_pbr_fabric("clothes_black", cache, "fabric_cotton", (0.028, 0.030, 0.034, 1.0), scale=4.0, normal_strength=0.48, sheen=0.28),
        "suitcase_black_fabric": _create_pbr_fabric("suitcase_black_fabric", cache, "fabric_linen", (0.036, 0.038, 0.044, 1.0), scale=3.8, normal_strength=0.52, sheen=0.20),
        "towel_mustard_yellow": _create_pbr_fabric("towel_mustard_yellow", cache, "fabric_linen", (0.72, 0.48, 0.045, 1.0), scale=4.5, normal_strength=0.72, sheen=0.40),
        "mat_polka_red": _create_polka_mat(),
        # 4. 书桌、实拍包装/键盘/立牌手办抠图、透明材质与日用杂物
        "desk_marble_grey": _create_desk_marble(cache),
        "laptop_dark_aluminum": _create_pbr_metal("laptop_dark_aluminum", cache, (0.14, 0.15, 0.165, 1.0), metallic=0.74, rough_range=(0.28, 0.38), normal_strength=0.06),
        "laptop_keyboard_deck": _create_uv_photo_mat("laptop_keyboard_deck", inputs_tex.get("laptop_keyboard"), (0.14, 0.15, 0.165, 1.0), roughness=0.34, coat_weight=0.10),
        "laptop_screen_glow": _create_laptop_screen(inputs_tex),
        "mousepad_kirby": _create_kirby_mousepad(inputs_tex),
        "bottle_dongpeng_label": _create_uv_photo_mat("bottle_dongpeng_label", inputs_tex.get("label_dongpeng"), (0.55, 0.10, 0.07, 1.0), roughness=0.14, coat_weight=0.40),
        "jar_peanuts_label": _create_uv_photo_mat("jar_peanuts_label", inputs_tex.get("label_peanuts"), (0.48, 0.28, 0.12, 1.0), roughness=0.10, coat_weight=0.55),
        "box_wogan_cardboard": _create_uv_photo_mat("box_wogan_cardboard", inputs_tex.get("label_wogan"), (0.58, 0.44, 0.30, 1.0), roughness=0.82),
        "bottle_liby_pink": _create_uv_photo_mat("bottle_liby_pink", inputs_tex.get("label_liby"), (0.72, 0.28, 0.40, 1.0), roughness=0.22, coat_weight=0.35),
        "box_nuofan_green": _create_uv_photo_mat("box_nuofan_green", inputs_tex.get("label_nuofan"), (0.06, 0.36, 0.16, 1.0), roughness=0.45),
        "carton_strawberry_red": _create_uv_photo_mat("carton_strawberry_red", inputs_tex.get("label_strawberry_carton"), (0.52, 0.09, 0.08, 1.0), roughness=0.52),
        "standee_anime_cutout": _create_uv_photo_mat("standee_anime_cutout", inputs_tex.get("standee_anime"), (0.78, 0.42, 0.54, 1.0), roughness=0.08, coat_weight=0.60, alpha_cutout=True),
        "figure_bunny_cutout": _create_uv_photo_mat("figure_bunny_cutout", inputs_tex.get("figure_bunny"), (0.80, 0.52, 0.62, 1.0), roughness=0.30, coat_weight=0.15, alpha_cutout=True),
        "plastic_bag_translucent": _create_thin_film_bag("plastic_bag_translucent", (0.90, 0.91, 0.90, 1.0), transp_fac=0.45, roughness=0.22, bump_scale=34.0),
        "trashbag_pink_translucent": _create_thin_film_bag("trashbag_pink_translucent", (0.86, 0.46, 0.48, 1.0), transp_fac=0.38, roughness=0.20, bump_scale=42.0),
        "cotton_box_clear": _create_transparent_pet("cotton_box_clear", (0.94, 0.96, 0.97, 1.0), transmission=0.78, roughness=0.07, ior=1.49),
        "cable_red": _create_matte_cabinet("cable_red", (0.58, 0.06, 0.07, 1.0), roughness=0.38, specular=0.35, ao_factor=0.30),
        "plastic_white_appliance": _create_matte_cabinet("plastic_white_appliance", (0.76, 0.765, 0.77, 1.0), roughness=0.24, specular=0.44, ao_factor=0.36),
        "ceramic_white": _create_matte_cabinet("ceramic_white", (0.82, 0.825, 0.82, 1.0), roughness=0.08, specular=0.62, ao_factor=0.30),
        "plastic_blue": _create_matte_cabinet("plastic_blue", (0.045, 0.165, 0.46, 1.0), roughness=0.34, ao_factor=0.42),
        "plastic_beige": _create_matte_cabinet("plastic_beige", (0.62, 0.56, 0.44, 1.0), roughness=0.42, ao_factor=0.46),
        "figure_pink_pastel": _create_matte_cabinet("figure_pink_pastel", (0.78, 0.42, 0.54, 1.0), roughness=0.36, ao_factor=0.36),
        "anime_accent_magenta": _create_matte_cabinet("anime_accent_magenta", (0.66, 0.18, 0.36, 1.0), roughness=0.36, ao_factor=0.36),
        "figure_skin_ivory": _create_matte_cabinet("figure_skin_ivory", (0.80, 0.68, 0.62, 1.0), roughness=0.42, ao_factor=0.32),
        "cardboard_kraft": _create_matte_cabinet("cardboard_kraft", (0.38, 0.25, 0.14, 1.0), roughness=0.90, specular=0.12, ao_factor=0.50),
        "carton_red": _create_matte_cabinet("carton_red", (0.48, 0.085, 0.065, 1.0), roughness=0.60, ao_factor=0.44),
        "bottle_amber": _create_transparent_pet("bottle_amber", (0.76, 0.42, 0.05, 1.0), transmission=0.82, roughness=0.06, ior=1.46),
        "bottle_pink": _create_matte_cabinet("bottle_pink", (0.72, 0.34, 0.44, 1.0), roughness=0.30, ao_factor=0.36),
        "bottle_green_pack": _create_matte_cabinet("bottle_green_pack", (0.08, 0.38, 0.18, 1.0), roughness=0.32, ao_factor=0.36),
        "light_emissive_cool": _create_emissive("light_emissive_cool", (0.94, 0.96, 1.0, 1.0), strength=3.2),
        "display_led_glow": _create_emissive("display_led_glow", (0.85, 0.95, 1.0, 1.0), strength=2.6, base_rgba=(0.05, 0.06, 0.07, 1.0)),
        "exterior_building": _create_exterior_city_building(inputs_tex),
    }

    pbr_used = sorted(k for k in ("laminate_floor", "marble_indoor", "fabric_linen", "fabric_cotton", "plaster_indoor", "metal_brushed") if k in cache)
    print(f"[materials] my_bedroom v4 材质库就绪 | 材质={len(mats)} | 2K 室内 PBR={len(pbr_used)}/6 ({', '.join(pbr_used)}) | 实拍贴图={len(inputs_tex)}")
    return mats
