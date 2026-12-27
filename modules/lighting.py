"""灯光与环境模块（v2.0）：精调 Nishita 物理天空与午后黄金斜阳，彻底解决过曝洗白。"""

from __future__ import annotations

import math
from typing import Any

from modules.scene_utils import clear_collection, get_or_create_collection


def setup_lighting(scene: Any) -> Any:
    """幂等配置 World Nishita 物理天空节点。

    参数说明：
    - sun_elevation = 22°：黄金午后低斜阳，投影修长立体。
    - sun_rotation = 138°：从东南偏南开阔院角斜照北墙、旧木门、陶土水缸与青石地面。
    - bg Strength = 0.14：配合 AgX - Medium High Contrast 与 exposure = -0.35，消除过曝洗白。
    """
    import bpy

    clear_collection("Lighting")
    get_or_create_collection("Lighting")

    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("Courtyard_World")
        scene.world = world

    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()

    out_node = nodes.new(type="ShaderNodeOutputWorld")
    out_node.location = (400, 0)

    bg_node = nodes.new(type="ShaderNodeBackground")
    bg_node.location = (120, 0)
    bg_node.inputs["Strength"].default_value = 0.14

    sky_node = nodes.new(type="ShaderNodeTexSky")
    sky_node.location = (-220, 0)
    sky_node.sky_type = "NISHITA"
    sky_node.sun_disc = True
    sky_node.sun_size = math.radians(1.5)
    sky_node.sun_intensity = 0.85
    sky_node.sun_elevation = math.radians(22.0)
    sky_node.sun_rotation = math.radians(138.0)
    sky_node.altitude = 120.0
    sky_node.air_density = 1.4
    sky_node.dust_density = 2.4
    sky_node.ozone_density = 1.6

    links.new(sky_node.outputs["Color"], bg_node.inputs["Color"])
    links.new(bg_node.outputs["Background"], out_node.inputs["Surface"])
    return world
