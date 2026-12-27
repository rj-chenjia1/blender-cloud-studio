"""灯光与环境模块（my_bedroom v3）：真实 Poly Haven 2K 白天城市 HDRI + 物理自然窗光 + 室内分区照明。

优先从 shared_assets/hdris/ 加载 2K 真实白天 HDRI（rooftop_day），大幅提升玻璃、金属、瓷砖与木地板的真实环境反射层次；
离线或下载失败时优雅回退至 Nishita 物理天空。功率按 AgX - Medium High Contrast + exposure=-0.35 精准校准。
"""

from __future__ import annotations

import math
from typing import Any, Tuple

from modules.assets_manager import ensure_hdri_cache
from modules.scene_utils import clear_collection, get_drive_paths, get_or_create_collection, load_config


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
    """创建 Blender 4.2 兼容的不可见相机面光。"""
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


def _try_get_hdri_path() -> Any:
    try:
        cfg = load_config()
        paths = get_drive_paths(cfg)
        hdri_dir = paths["shared_assets"] / "hdris"
        return ensure_hdri_cache(hdri_dir, asset_id="rooftop_day", resolution="2k")
    except Exception as exc:
        print(f"[lighting] HDRI 路径解析失败（回退 Nishita）: {exc}")
        return None


def setup_lighting(scene: Any) -> Any:
    """幂等重建全屋真实 HDRI 环境光（或 Nishita 回退）与室内多分区照明。"""
    import bpy

    clear_collection("Lighting")
    light_col = get_or_create_collection("Lighting")

    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("Bedroom_World")
        scene.world = world

    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()

    out_node = nodes.new(type="ShaderNodeOutputWorld")
    out_node.location = (520, 0)

    bg_node = nodes.new(type="ShaderNodeBackground")
    bg_node.location = (220, 0)

    hdri_path = _try_get_hdri_path()
    world_mode = "Nishita"
    if hdri_path is not None and hdri_path.is_file():
        tex_coord = nodes.new(type="ShaderNodeTexCoord")
        tex_coord.location = (-680, 0)
        mapping = nodes.new(type="ShaderNodeMapping")
        mapping.location = (-460, 0)
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(115.0))
        links.new(tex_coord.outputs["Generated"], mapping.inputs["Vector"])

        env_tex = nodes.new(type="ShaderNodeTexEnvironment")
        env_tex.location = (-160, 0)
        img = bpy.data.images.load(str(hdri_path), check_existing=True)
        env_tex.image = img
        links.new(mapping.outputs["Vector"], env_tex.inputs["Vector"])
        links.new(env_tex.outputs["Color"], bg_node.inputs["Color"])
        bg_node.inputs["Strength"].default_value = 1.15
        world_mode = f"HDRI({hdri_path.name})"
    else:
        sky_node = nodes.new(type="ShaderNodeTexSky")
        sky_node.location = (-220, 0)
        sky_node.sky_type = "NISHITA"
        sky_node.sun_disc = True
        sky_node.sun_size = math.radians(2.2)
        sky_node.sun_intensity = 0.90
        sky_node.sun_elevation = math.radians(31.0)
        sky_node.sun_rotation = math.radians(158.0)
        sky_node.altitude = 80.0
        sky_node.air_density = 1.2
        sky_node.dust_density = 1.6
        sky_node.ozone_density = 1.2
        links.new(sky_node.outputs["Color"], bg_node.inputs["Color"])
        bg_node.inputs["Strength"].default_value = 0.28

    links.new(bg_node.outputs["Background"], out_node.inputs["Surface"])

    # 1. 北侧落地窗主天光柔和面光（沿 -Y 微向下倾 12° 射入卧室，塑造柔和方向光与布料明暗）
    _add_area_light(
        name="Light_Window_Daylight",
        location=(1.60, 8.30, 1.32),
        rot_xyz_deg=(-78.0, 0.0, 0.0),
        energy=185.0,
        color=(0.95, 0.975, 1.0),
        shape="RECTANGLE",
        size=2.20,
        size_y=2.00,
        spread_deg=102.0,
        collection=light_col,
    )

    # 2. 落地窗斜射微弱日光条（增加室内自然光影层次与地毯/床单暖冷对比）
    sun_data = bpy.data.lights.new(name="Light_Window_SunKey", type="SUN")
    sun_data.energy = 1.35
    sun_data.color = (1.0, 0.96, 0.89)
    sun_data.angle = math.radians(3.5)
    sun_obj = bpy.data.objects.new(name="Light_Window_SunKey", object_data=sun_data)
    sun_obj.location = (1.60, 10.0, 5.0)
    sun_obj.rotation_euler = (math.radians(-58.0), 0.0, math.radians(-18.0))
    light_col.objects.link(sun_obj)

    # 3. 卧室极弱柔和补光（防暗角噪点同时保持强立体影调）
    _add_area_light(
        name="Light_Bedroom_SoftFill",
        location=(1.60, 5.50, 2.56),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=18.0,
        color=(1.0, 0.955, 0.90),
        shape="DISK",
        size=0.60,
        size_y=0.60,
        spread_deg=130.0,
        collection=light_col,
    )

    # 4. 开放式厨房中性白吸顶主灯（5000K）
    _add_area_light(
        name="Light_Kitchen_Ceiling",
        location=(1.10, 2.80, 2.42),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=72.0,
        color=(0.96, 0.98, 1.0),
        shape="DISK",
        size=0.38,
        size_y=0.38,
        spread_deg=128.0,
        collection=light_col,
    )

    # 5. 玄关与干区洗手台走廊双筒灯
    _add_area_light(
        name="Light_Corridor_Downlight_1",
        location=(2.06, 2.20, 2.60),
        rot_xyz_deg=(0.0, 0.0, 0.0),
        energy=26.0,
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

    # 6. 湿区淋浴/卫生间内顶灯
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

    print(f"[lighting] my_bedroom v3 光照配置完成（环境={world_mode} + {len(light_col.objects)} 盏分区灯光）")
    return world
