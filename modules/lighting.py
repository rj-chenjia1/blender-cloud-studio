"""手办专业三点柔光摄影棚布光模块（bunny_figure，配合 AgX - Medium High Contrast）。"""

from __future__ import annotations

import math
from typing import Any, Tuple

from modules.scene_utils import clear_collection, get_or_create_collection


def _add_softbox(
    name: str,
    location: Tuple[float, float, float],
    target: Tuple[float, float, float],
    energy: float,
    color: Tuple[float, float, float],
    size_x: float,
    size_y: float,
    spread_deg: float,
    collection: Any,
) -> Any:
    import bpy
    import mathutils

    light_data = bpy.data.lights.new(name=name, type="AREA")
    light_data.energy = energy
    light_data.color = color
    light_data.shape = "RECTANGLE"
    light_data.size = size_x
    light_data.size_y = size_y
    if hasattr(light_data, "spread"):
        light_data.spread = math.radians(spread_deg)

    obj = bpy.data.objects.new(name=name, object_data=light_data)
    obj.location = location
    direction = mathutils.Vector(target) - mathutils.Vector(location)
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    collection.objects.link(obj)
    return obj


def setup_lighting(scene: Any) -> Any:
    """配置 PVC 动漫手办柔光三点布光 + 轻柔高光合成器。"""
    import bpy

    clear_collection("Lighting")
    light_col = get_or_create_collection("Lighting")

    world = scene.world or bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()

    bg = nodes.new(type="ShaderNodeBackground")
    bg.inputs["Color"].default_value = (0.78, 0.78, 0.80, 1.0)
    bg.inputs["Strength"].default_value = 0.28
    out = nodes.new(type="ShaderNodeOutputWorld")
    links.new(bg.outputs["Background"], out.inputs["Surface"])

    target = (0.0, 0.0, 0.12)

    # 1. 前左 45° 大柔光箱主灯（塑造柔和二次元面部与卫衣褶皱立体感）
    _add_softbox(
        "Light_Key_Softbox",
        location=(-0.48, -0.58, 0.56),
        target=target,
        energy=22.0,
        color=(1.0, 0.985, 0.965),
        size_x=0.55,
        size_y=0.65,
        spread_deg=78.0,
        collection=light_col,
    )

    # 2. 前右柔光补光灯（提亮暗面皮肤与双马尾内侧，不死黑）
    _add_softbox(
        "Light_Fill_Softbox",
        location=(0.56, -0.44, 0.34),
        target=target,
        energy=9.5,
        color=(0.95, 0.975, 1.0),
        size_x=0.60,
        size_y=0.55,
        spread_deg=95.0,
        collection=light_col,
    )

    # 3. 顶部柔光顶灯（照亮兔耳帽顶与双马尾发冠高光）
    _add_softbox(
        "Light_Top_Softbox",
        location=(0.0, -0.08, 0.85),
        target=target,
        energy=10.5,
        color=(1.0, 0.99, 0.98),
        size_x=0.50,
        size_y=0.50,
        spread_deg=85.0,
        collection=light_col,
    )

    # 4. 后侧微暖粉轮廓光（勾勒粉色卷发、金色光环与后背兔子挎包边缘）
    _add_softbox(
        "Light_Rim_BackLeft",
        location=(-0.38, 0.62, 0.42),
        target=target,
        energy=15.0,
        color=(1.0, 0.93, 0.95),
        size_x=0.40,
        size_y=0.55,
        spread_deg=72.0,
        collection=light_col,
    )
    _add_softbox(
        "Light_Rim_BackRight",
        location=(0.40, 0.60, 0.40),
        target=target,
        energy=12.5,
        color=(0.98, 0.95, 1.0),
        size_x=0.40,
        size_y=0.55,
        spread_deg=72.0,
        collection=light_col,
    )

    # 色彩管理与曝光控制
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        pass
    scene.view_settings.exposure = -0.15

    # 轻量柔光溢光后处理
    try:
        scene.use_nodes = True
        ct = scene.node_tree
        cn = ct.nodes
        cl = ct.links
        cn.clear()
        rl = cn.new(type="CompositorNodeRLayers")
        glare = cn.new(type="CompositorNodeGlare")
        glare.glare_type = "FOG_GLOW"
        glare.quality = "HIGH"
        glare.threshold = 1.35
        glare.mix = -0.88
        glare.size = 6
        comp = cn.new(type="CompositorNodeComposite")
        cl.new(rl.outputs["Image"], glare.inputs["Image"])
        cl.new(glare.outputs["Image"], comp.inputs["Image"])
    except Exception:
        pass

    print(f"[lighting] bunny_figure 棚拍三点柔光配置完成（灯光={len(light_col.objects)}）")
    return world
