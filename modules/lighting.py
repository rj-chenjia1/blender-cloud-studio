"""灯光与环境模块：Nishita 物理天空与午后斜阳配置（幂等更新）。"""

from __future__ import annotations

import math
from typing import Any

from modules.scene_utils import clear_collection, get_or_create_collection


def setup_lighting(scene: Any) -> Any:
    """幂等配置 World Nishita 物理天空节点，营造午后斜阳与柔和天光。

    说明：
    - sun_elevation = 28°：低角度午后斜阳，可在白墙与青石地面形成修长阴影。
    - sun_rotation = 145°：配合院落朝向，从开放院角方向斜射入北墙、旧木门与陶土水缸。
    - bg Strength = 0.45：搭配 AgX 避免白墙高光过曝，保留材质颗粒层次。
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
    bg_node.inputs["Strength"].default_value = 0.45

    sky_node = nodes.new(type="ShaderNodeTexSky")
    sky_node.location = (-220, 0)
    sky_node.sky_type = "NISHITA"
    sky_node.sun_disc = True
    sky_node.sun_size = math.radians(1.2)
    sky_node.sun_intensity = 1.0
    sky_node.sun_elevation = math.radians(28.0)
    sky_node.sun_rotation = math.radians(145.0)
    sky_node.altitude = 120.0
    sky_node.air_density = 1.2
    sky_node.dust_density = 1.4
    sky_node.ozone_density = 1.2

    links.new(sky_node.outputs["Color"], bg_node.inputs["Color"])
    links.new(bg_node.outputs["Background"], out_node.inputs["Surface"])
    return world
