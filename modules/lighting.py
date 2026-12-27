"""灯光与环境模块（my_bedroom）：自然窗光（Nishita 天空 + 窗口柔和面光）叠加厨房/玄关/卫浴室内顶灯。

针对 scene_utils.py 中的 AgX - Medium High Contrast + exposure=-0.35 严格校准功率与色温，
确保白墙不过曝洗白、自然窗光与室内中性白 LED 形成真实冷暖与明暗层次。
"""

from __future__ import annotations

import math
from typing import Any, Tuple

from modules.scene_utils import clear_collection, get_or_create_collection


def _add_area_light(
    name: str,
    location: Tuple[float, float, float],
    rot_xyz_deg: Tuple[float, float, float],
    energy: float,
    color: Tuple[float, float, float],
    shape: str,
    size: float,
    size_y: float,
    spread_deg: float,
    collection: Any,
) -> Any:
    """创建 Blender 4.2 兼容的不可见相机面光（避免镜面/玻璃中出现白色方片遮挡）。"""
    import bpy

    light_data = bpy.data.lights.new(name=name, type="AREA")
    light_data.energy = energy
    light_data.color = color
    light_data.shape = shape
    light_data.size = size
    if shape == "RECTANGLE":
        light_data.size_y = size_y
    try:
        light_data.spread = math.radians(spread_deg)
    except Exception:
        pass

    obj = bpy.data.objects.new(name=name, object_data=light_data)
    obj.location = location
    obj.rotation_euler = tuple(math.radians(a) for a in rot_xyz_deg)
    obj.visible_camera = False
    collection.objects.link(obj)
    return obj


def setup_lighting(scene: Any) -> Any:
    """幂等重建全屋 Nishita 自然窗光与室内多分区照明。"""
    import bpy

    clear_collection("Lighting")
    light_col = get_or_create_collection("Lighting")

    # 1. 世界环境：白天清朗城市自然光（Nishita 物理天空，透过北侧落地窗射入）
    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("Bedroom_World")
        scene.world = world

    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()

    out_node = nodes.new(type="ShaderNodeOutputWorld")
    out_node.location = (420, 0)

    bg_node = nodes.new(type="ShaderNodeBackground")
    bg_node.location = (140, 0)
    bg_node.inputs["Strength"].default_value = 0.28

    sky_node = nodes.new(type="ShaderNodeTexSky")
    sky_node.location = (-220, 0)
    sky_node.sky_type = "NISHITA"
    sky_node.sun_disc = True
    sky_node.sun_size = math.radians(2.2)
    sky_node.sun_intensity = 0.85
    sky_node.sun_elevation = math.radians(34.0)
    sky_node.sun_rotation = math.radians(162.0)
    sky_node.altitude = 80.0
    sky_node.air_density = 1.2
    sky_node.dust_density = 1.6
    sky_node.ozone_density = 1.2

    links.new(sky_node.outputs["Color"], bg_node.inputs["Color"])
    links.new(bg_node.outputs["Background"], out_node.inputs["Surface"])

    # 2. 落地窗主天光柔和面光（沿 -Y 射入卧室并微向下倾 12°，确保 64 spp 低噪点与真实方向阴影）
    _add_area_light(
        name="Light_Window_Daylight",
        location=(1.60, 8.32, 1.32),
        rot_xyz_deg=(-78.0, 0.0, 0.0),
        energy=165.0,
        color=(0.94, 0.97, 1.0),
        shape="RECTANGLE",
        size=2.20,
        size_y=2.00,
        spread_deg=115.0,
        collection=light_col,
    )

    # 3. 卧室中段极柔和吸顶补光（保持窗光主导方向感，同时避免书桌与床底死黑）
    _add_area_light(
        name="Light_Bedroom_SoftFill",
        location=(1.60, 5.50, 2.56),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=32.0,
        color=(1.0, 0.96, 0.91),
        shape="DISK",
        size=0.58,
        size_y=0.58,
        spread_deg=135.0,
        collection=light_col,
    )

    # 4. 开放式厨房中性白吸顶主灯（5000K，还原 IMG20261227133511 / 133603 明亮干净的厨区光线）
    _add_area_light(
        name="Light_Kitchen_Ceiling",
        location=(1.10, 2.80, 2.42),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=72.0,
        color=(0.96, 0.98, 1.0),
        shape="DISK",
        size=0.38,
        size_y=0.38,
        spread_deg=130.0,
        collection=light_col,
    )

    # 5. 玄关与干区洗手台走廊双筒灯（还原 IMG20261227133511 / 133523 走廊纵深照明）
    _add_area_light(
        name="Light_Corridor_Downlight_1",
        location=(2.06, 2.20, 2.60),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=28.0,
        color=(0.97, 0.975, 1.0),
        shape="DISK",
        size=0.18,
        size_y=0.18,
        spread_deg=115.0,
        collection=light_col,
    )
    _add_area_light(
        name="Light_Corridor_Downlight_2",
        location=(2.06, 0.85, 2.60),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=44.0,
        color=(0.97, 0.98, 1.0),
        shape="DISK",
        size=0.24,
        size_y=0.24,
        spread_deg=120.0,
        collection=light_col,
    )

    # 6. 湿区淋浴/卫生间内顶灯（略压暗形成与走廊亮度的自然过渡，还原 IMG20261227133548）
    _add_area_light(
        name="Light_Bathroom_Ceiling",
        location=(0.82, 0.82, 2.58),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=26.0,
        color=(0.95, 0.97, 1.0),
        shape="DISK",
        size=0.24,
        size_y=0.24,
        spread_deg=120.0,
        collection=light_col,
    )

    print(f"[lighting] my_bedroom 光照系统配置完成（Nishita 天空 + {len(light_col.objects)} 盏分区面光）")
    return world
