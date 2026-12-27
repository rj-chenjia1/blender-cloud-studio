"""建筑结构与固定硬装模块（my_bedroom）：四墙真开口、地板瓷砖分区、开放式 L 型厨房、干湿分离卫浴与落地窗。

世界坐标系（单位：米，地面 Z = 0.0，净层高 Z = 2.68）：
- X ∈ [0.00, 3.20]：西墙（床头/书桌/厨房灶台） -> 东墙（布衣柜/定制衣柜/入户门/洗衣区）
- Y ∈ [0.00, 8.40]：南侧卫浴洗漱区 (0.00~1.70) -> 开放式厨房玄关 (1.70~3.55) -> 卧室主区 (3.55~7.65) -> 落地窗飘窗区 (7.65~8.40)
- 全部门窗采用多段实体真开口，严禁 Boolean 运算；天花板采用单向透明背面着色 + Shadow_Caster 命名以兼顾室内 Cycles 渲染、cam_top 俯视图与 WebGL 自由漫游。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

from modules.scene_utils import get_or_create_collection, set_smooth_shading


def _link_object(obj: Any, collection: Any) -> Any:
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    return obj


def _assign_material(obj: Any, mat: Any) -> None:
    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)


def _create_box(
    name: str,
    x_range: Tuple[float, float],
    y_range: Tuple[float, float],
    z_range: Tuple[float, float],
    mat: Any,
    collection: Any,
    bevel_width: float = 0.0,
    rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> Any:
    """按精确世界边界框创建实体网格对象。"""
    import bmesh
    import bpy

    dx = x_range[1] - x_range[0]
    dy = y_range[1] - y_range[0]
    dz = z_range[1] - z_range[0]
    cx = (x_range[0] + x_range[1]) * 0.5
    cy = (y_range[0] + y_range[1]) * 0.5
    cz = (z_range[0] + z_range[1]) * 0.5

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= dx
        v.co.y *= dy
        v.co.z *= dz
    if bevel_width > 0.0:
        bmesh.ops.bevel(
            bm,
            geom=list(bm.edges),
            offset=bevel_width,
            segments=2,
            affect="EDGES",
            clamp_overlap=True,
        )
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = (cx, cy, cz)
    if any(abs(a) > 1e-4 for a in rot_xyz_deg):
        obj.rotation_euler = tuple(math.radians(a) for a in rot_xyz_deg)
    _assign_material(obj, mat)
    if bevel_width >= 0.005:
        set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _create_cylinder(
    name: str,
    radius: float,
    depth: float,
    location: Tuple[float, float, float],
    mat: Any,
    collection: Any,
    rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    segments: int = 24,
) -> Any:
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=radius,
        radius2=radius,
        depth=depth,
    )
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    if any(abs(a) > 1e-4 for a in rot_xyz_deg):
        obj.rotation_euler = tuple(math.radians(a) for a in rot_xyz_deg)
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _create_downward_plane(
    name: str,
    x_range: Tuple[float, float],
    y_range: Tuple[float, float],
    z_height: float,
    mat: Any,
    collection: Any,
) -> Any:
    """创建法线严格朝下 (-Z) 的单面吊顶板，配合 ceiling_oneway 实现仰视实体、俯视透明。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    x0, x1 = x_range
    y0, y1 = y_range
    # 顺时针顶点序 -> 法线指向 -Z（室内方向）
    v0 = bm.verts.new((x0, y0, z_height))
    v1 = bm.verts.new((x0, y1, z_height))
    v2 = bm.verts.new((x1, y1, z_height))
    v3 = bm.verts.new((x1, y0, z_height))
    bm.faces.new((v0, v1, v2, v3))
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    _assign_material(obj, mat)
    return _link_object(obj, collection)


def _build_floors_and_walls(mats: Dict[str, Any], col: Any) -> None:
    """搭建全屋地板分区、多段真开口四墙、卫浴隔墙、踢脚线与单向吊顶。"""
    # 1. 地面分区（互不重叠，严格贴合 Z = 0.0）
    _create_box("Floor_Bedroom_Wood", (0.00, 3.20), (3.55, 8.40), (-0.08, 0.00), mats["floor_wood"], col)
    _create_box("Floor_Kitchen_Foyer_Tile", (0.00, 2.52), (1.82, 3.55), (-0.08, 0.00), mats["tile_marble_light"], col)
    _create_box("Floor_Corridor_Vanity_Tile", (1.65, 3.20), (0.00, 1.82), (-0.08, 0.00), mats["tile_marble_light"], col)
    _create_box("Floor_Bathroom_Slate", (0.00, 1.65), (0.00, 1.70), (-0.08, 0.00), mats["tile_slate_dark"], col)
    # 木地板与玄关瓷砖之间的原木过渡压条
    _create_box("Floor_Threshold_Strip", (0.00, 2.52), (3.525, 3.575), (0.00, 0.008), mats["wood_warm_oak"], col, bevel_width=0.002)
    # 湿区淋浴挡水条
    _create_box("Bath_Water_Barrier", (0.00, 1.55), (0.86, 0.94), (0.00, 0.055), mats["tile_marble_light"], col, bevel_width=0.003)

    # 2. 西墙（Wall_West* 自动参与 audit.py 穿墙质检）
    _create_box("Wall_West_Bedroom", (-0.16, 0.00), (3.55, 8.40), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_West_Kitchen_Bath", (-0.16, 0.00), (0.00, 3.55), (0.00, 2.68), mats["tile_wall_light"], col)
    # 窗边西侧隐藏管道检修门（IMG20261227133658 / 133706）
    _create_box("Window_Alcove_Service_Door", (0.00, 0.012), (7.84, 8.30), (0.14, 1.68), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Window_Alcove_Service_Handle", (0.012, 0.022), (7.88, 7.90), (0.86, 0.98), mats["metal_stainless"], col)

    # 3. 北墙落地窗（Wall_North*，多段实体真开口 X ∈ [0.35, 2.85], Z ∈ [0.03, 2.42]）
    _create_box("Wall_North_Left", (-0.16, 0.35), (8.40, 8.56), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_North_Right", (2.85, 3.36), (8.40, 8.56), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_North_Lintel", (0.35, 2.85), (8.40, 8.56), (2.42, 2.68), mats["wall_white"], col)

    # 4. 东墙（卧室东墙 + 入户门凹进墙体真开口 + 洗衣凹槽东墙）
    _create_box("Wall_East_Bedroom", (3.20, 3.36), (3.55, 8.40), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Foyer_Return_N", (2.52, 3.36), (3.43, 3.55), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Foyer_Return_S_Out", (2.52, 3.36), (1.70, 1.78), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Foyer_Return_S_Tile", (2.52, 3.20), (1.65, 1.70), (0.00, 2.68), mats["tile_wall_light"], col)
    # 入户门墙体（真门洞 Y ∈ [2.15, 3.05], Z ∈ [0.00, 2.12]）
    _create_box("Wall_East_Entry_South", (2.52, 2.68), (1.78, 2.15), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Entry_North", (2.52, 2.68), (3.05, 3.43), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Entry_Lintel", (2.52, 2.68), (2.15, 3.05), (2.12, 2.68), mats["wall_white"], col)
    # 洗衣凹槽东侧瓷砖墙
    _create_box("Wall_East_Laundry", (3.20, 3.36), (0.00, 1.65), (0.00, 2.68), mats["tile_wall_light"], col)

    # 5. 南侧背景瓷砖墙（洗手台/迷你冰箱/卫浴背墙）
    _create_box("Wall_South", (-0.16, 3.36), (-0.16, 0.00), (0.00, 2.68), mats["tile_wall_light"], col)

    # 6. 卫生间内部隔墙（真门洞 Y ∈ [0.92, 1.64], Z ∈ [0.00, 2.10]）
    _create_box("Wall_Bath_North", (0.00, 1.65), (1.70, 1.82), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Wall_Bath_East_South", (1.55, 1.65), (0.00, 0.92), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Wall_Bath_East_North", (1.55, 1.65), (1.64, 1.70), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Wall_Bath_East_Lintel", (1.55, 1.65), (0.92, 1.64), (2.10, 2.68), mats["tile_wall_light"], col)

    # 7. 卧室浅灰木踢脚线（仅贴合非柜体区与窗台区，厚度 1.2cm）
    _create_box("Baseboard_West_Bedroom", (0.00, 0.012), (3.55, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_East_Bedroom", (3.188, 3.20), (3.55, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_North_Left", (0.00, 0.35), (8.388, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_North_Right", (2.85, 3.20), (8.388, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_Foyer_Return", (2.52, 3.20), (3.55, 3.562), (0.00, 0.08), mats["baseboard_wood"], col)

    # 8. 单向可见吊顶 + 厨房吊顶反檐 + 吸顶灯/筒灯/烟感（Shadow_Caster 命名自动在 WebGL 导出时剔除）
    _create_downward_plane("Ceiling_Main_Shadow_Caster", (-0.16, 3.36), (-0.16, 8.56), 2.68, mats["ceiling_oneway"], col)
    # 厨房局部吊顶下沿挡板（保留底面与前侧立面，使用单向白漆防遮挡俯视图）
    _create_downward_plane("Ceiling_Kitchen_Soffit_Bottom_Shadow_Caster", (0.00, 1.68), (1.82, 3.55), 2.50, mats["ceiling_oneway"], col)
    _create_box("Ceiling_Kitchen_Soffit_Front_Shadow_Caster", (0.00, 1.68), (3.52, 3.55), (2.50, 2.68), mats["wall_white"], col)
    _create_box("Ceiling_Kitchen_Soffit_Side_Shadow_Caster", (1.65, 1.68), (1.82, 3.55), (2.50, 2.68), mats["wall_white"], col)
    # 厨房圆形吸顶灯 + 走廊双筒灯 + 入户烟雾报警器
    _create_cylinder("Ceiling_Kitchen_Lamp_Shadow_Caster", 0.16, 0.045, (1.10, 2.80, 2.475), mats["light_emissive_cool"], col, segments=28)
    _create_cylinder("Ceiling_Corridor_Light_1_Shadow_Caster", 0.055, 0.015, (2.06, 2.20, 2.67), mats["light_emissive_cool"], col, segments=20)
    _create_cylinder("Ceiling_Corridor_Light_2_Shadow_Caster", 0.055, 0.015, (2.06, 0.85, 2.67), mats["light_emissive_cool"], col, segments=20)
    _create_cylinder("Ceiling_Bedroom_Lamp_Shadow_Caster", 0.20, 0.04, (1.60, 5.80, 2.655), mats["plastic_white_appliance"], col, segments=28)
    _create_cylinder("Ceiling_Smoke_Detector_Shadow_Caster", 0.055, 0.035, (2.92, 3.72, 2.66), mats["plastic_white_appliance"], col, segments=20)


def _build_pleated_curtain(
    name: str,
    x_range: Tuple[float, float],
    y_center: float,
    z_range: Tuple[float, float],
    mat: Any,
    collection: Any,
    folds: int = 7,
    amplitude: float = 0.045,
) -> Any:
    """生成带真实自然褶皱的厚重钢蓝色遮光窗帘曲面。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()

    nx = folds * 8
    nz = 14
    x0, x1 = x_range
    z0, z1 = z_range
    thickness = 0.008

    front_grid: List[List[Any]] = []
    back_grid: List[List[Any]] = []

    for iz in range(nz + 1):
        tz = iz / nz
        z = z0 + (z1 - z0) * tz
        # 底部褶皱略微自然舒展
        amp_z = amplitude * (1.12 - 0.28 * tz)
        row_f = []
        row_b = []
        for ix in range(nx + 1):
            tx = ix / nx
            x = x0 + (x1 - x0) * tx
            wave = math.sin(tx * folds * 2.0 * math.pi) * amp_z
            y = y_center + wave
            row_f.append(bm.verts.new((x, y - thickness * 0.5, z)))
            row_b.append(bm.verts.new((x, y + thickness * 0.5, z)))
        front_grid.append(row_f)
        back_grid.append(row_b)

    for iz in range(nz):
        for ix in range(nx):
            bm.faces.new((front_grid[iz][ix], front_grid[iz][ix + 1], front_grid[iz + 1][ix + 1], front_grid[iz + 1][ix]))
            bm.faces.new((back_grid[iz][ix + 1], back_grid[iz][ix], back_grid[iz + 1][ix], back_grid[iz + 1][ix + 1]))

    # 封合左右边缘与上下底边
    for iz in range(nz):
        bm.faces.new((back_grid[iz][0], front_grid[iz][0], front_grid[iz + 1][0], back_grid[iz + 1][0]))
        bm.faces.new((front_grid[iz][nx], back_grid[iz][nx], back_grid[iz + 1][nx], front_grid[iz + 1][nx]))
    for ix in range(nx):
        bm.faces.new((front_grid[0][ix + 1], front_grid[0][ix], back_grid[0][ix], back_grid[0][ix + 1]))
        bm.faces.new((front_grid[nz][ix], front_grid[nz][ix + 1], back_grid[nz][ix + 1], back_grid[nz][ix]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _build_north_window_and_curtains(mats: Dict[str, Any], col: Any) -> None:
    """北侧落地窗、深灰铝合金窗框、微开平开扇、不锈钢防护栏、钢蓝窗帘与晾衣杆。"""
    x0, x1 = 0.35, 2.85
    z0, z1 = 0.03, 2.42
    y_mid = 8.48

    # 深灰铝合金外框
    _create_box("Window_Frame_Bottom", (x0, x1), (8.42, 8.54), (0.00, z0 + 0.03), mats["metal_dark_frame"], col)
    _create_box("Window_Frame_Top", (x0, x1), (8.42, 8.54), (z1 - 0.04, z1), mats["metal_dark_frame"], col)
    _create_box("Window_Frame_Left", (x0, x0 + 0.055), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)
    _create_box("Window_Frame_Right", (x1 - 0.055, x1), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)
    # 两根竖向中梃（三等分落地窗）
    mullion_1 = 1.12
    mullion_2 = 1.98
    _create_box("Window_Mullion_1", (mullion_1 - 0.035, mullion_1 + 0.035), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)
    _create_box("Window_Mullion_2", (mullion_2 - 0.035, mullion_2 + 0.035), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)

    # 左侧微外开的平开窗扇框与把手（IMG20261227133644 / 133706）
    _create_box("Window_Casement_Frame_L", (x0 + 0.06, x0 + 0.11), (8.44, 8.52), (z0 + 0.04, z1 - 0.05), mats["metal_dark_frame"], col)
    _create_box("Window_Casement_Frame_R", (mullion_1 - 0.09, mullion_1 - 0.04), (8.44, 8.52), (z0 + 0.04, z1 - 0.05), mats["metal_dark_frame"], col)
    _create_box("Window_Casement_Handle", (mullion_1 - 0.10, mullion_1 - 0.07), (8.39, 8.44), (1.16, 1.30), mats["metal_dark_frame"], col)

    # 三扇建筑透光玻璃
    _create_box("Window_Glass_Left", (x0 + 0.06, mullion_1 - 0.04), (y_mid - 0.005, y_mid + 0.005), (z0 + 0.04, z1 - 0.04), mats["glass_window"], col)
    _create_box("Window_Glass_Mid", (mullion_1 + 0.035, mullion_2 - 0.035), (y_mid - 0.005, y_mid + 0.005), (z0 + 0.04, z1 - 0.04), mats["glass_window"], col)
    _create_box("Window_Glass_Right", (mullion_2 + 0.035, x1 - 0.055), (y_mid - 0.005, y_mid + 0.005), (z0 + 0.04, z1 - 0.04), mats["glass_window"], col)

    # 室内侧不锈钢安全防护栏网（Z ∈ [0.05, 1.12]）
    y_rail = 8.41
    for hz_idx, hz in enumerate((0.06, 0.42, 0.78, 1.12)):
        thick = 0.018 if hz_idx == 3 else 0.011
        _create_box(f"Window_Railing_H_{hz_idx}", (x0 + 0.04, x1 - 0.04), (y_rail - thick, y_rail + thick), (hz - thick, hz + thick), mats["metal_stainless"], col)
    bar_count = 14
    for i in range(1, bar_count):
        bx = x0 + 0.05 + (x1 - x0 - 0.10) * (i / bar_count)
        _create_box(f"Window_Railing_V_{i:02d}", (bx - 0.008, bx + 0.008), (y_rail - 0.008, y_rail + 0.008), (0.06, 1.12), mats["metal_stainless"], col)

    # 窗帘轨道 + 左右双开钢蓝色遮光褶皱窗帘（IMG20261227133644 / 133650 / 133706）
    _create_box("Curtain_Track", (0.03, 3.17), (7.65, 7.71), (2.63, 2.67), mats["plastic_white_appliance"], col)
    _build_pleated_curtain("Curtain_Left", (0.04, 0.74), 7.68, (0.03, 2.63), mats["curtain_steel_blue"], col, folds=6, amplitude=0.048)
    _build_pleated_curtain("Curtain_Right", (2.46, 3.16), 7.68, (0.03, 2.63), mats["curtain_steel_blue"], col, folds=6, amplitude=0.048)

    # 窗前吸顶晾衣杆 + 垂挂黑色短袖 T 恤与袜子晾衣架（IMG20261227133644 / 133658）
    _create_cylinder("Drying_Rod_Pole", 0.014, 2.20, (1.60, 7.98, 2.38), mats["metal_stainless"], col, rot_xyz_deg=(0.0, 90.0, 0.0), segments=16)
    _create_cylinder("Drying_Rod_Hang_L", 0.005, 0.30, (0.72, 7.98, 2.53), mats["metal_stainless"], col, segments=10)
    _create_cylinder("Drying_Rod_Hang_R", 0.005, 0.30, (2.48, 7.98, 2.53), mats["metal_stainless"], col, segments=10)
    # 挂晾黑色上衣（左侧）
    _create_box("Hanging_Black_Shirt", (0.96, 1.14), (7.94, 8.03), (1.58, 2.18), mats["clothes_black"], col, bevel_width=0.008)
    _create_box("Hanging_Grey_Top", (1.58, 1.78), (7.95, 8.02), (1.82, 2.20), mats["sofa_dark_grey"], col, bevel_width=0.006)
    # 挂晾折叠袜夹圆盘
    _create_cylinder("Hanging_Sock_Rack", 0.16, 0.015, (2.18, 7.98, 2.14), mats["metal_stainless"], col, segments=20)
    for s_idx, sx in enumerate((2.06, 2.14, 2.22, 2.30)):
        _create_box(f"Hanging_Sock_{s_idx}", (sx - 0.022, sx + 0.022), (7.96, 8.00), (1.92, 2.12), mats["clothes_black"], col, bevel_width=0.004)


def _build_doors(mats: Dict[str, Any], col: Any) -> None:
    """入户防盗木门（IMG20261227133625）与卫生间白色磨砂推拉门（IMG20261227133548）。"""
    # 1. 入户门（东侧玄关墙 X = 2.52, Y ∈ [2.15, 3.05], Z ∈ [0.00, 2.12]）
    _create_box("Entry_Door_Frame_S", (2.50, 2.66), (2.11, 2.17), (0.00, 2.14), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Entry_Door_Frame_N", (2.50, 2.66), (3.03, 3.09), (0.00, 2.14), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Entry_Door_Frame_Top", (2.50, 2.66), (2.11, 3.09), (2.09, 2.15), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Entry_Door_Leaf", (2.53, 2.59), (2.17, 3.03), (0.02, 2.09), mats["cabinet_cream_white"], col, bevel_width=0.003)
    # 门面竖向黑色装饰槽条 + 黑色执手锁 + 底部隔音挡条 + 墙面双联开关
    _create_box("Entry_Door_Black_Stripe", (2.522, 2.532), (2.72, 2.755), (0.18, 1.98), mats["metal_dark_frame"], col)
    _create_box("Entry_Door_Lock_Base", (2.51, 2.53), (2.90, 2.95), (0.94, 1.08), mats["metal_dark_frame"], col, bevel_width=0.003)
    _create_box("Entry_Door_Handle", (2.46, 2.515), (2.82, 2.94), (1.01, 1.035), mats["metal_dark_frame"], col, bevel_width=0.004)
    _create_cylinder("Entry_Door_Draft_Stopper", 0.016, 0.84, (2.515, 2.60, 0.016), mats["baseboard_wood"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=14)
    _create_box("Entry_Light_Switch", (2.508, 2.522), (3.16, 3.25), (1.28, 1.37), mats["plastic_white_appliance"], col, bevel_width=0.002)

    # 2. 卫生间白色金属框磨砂玻璃推拉门（X = 1.60, 开口 Y ∈ [0.92, 1.64]，半开启状）
    _create_box("Bath_Door_Frame_S", (1.54, 1.66), (0.90, 0.94), (0.00, 2.11), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Frame_N", (1.54, 1.66), (1.62, 1.66), (0.00, 2.11), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Track_Top", (1.54, 1.66), (0.90, 1.66), (2.06, 2.11), mats["plastic_white_appliance"], col)
    # 向南侧拉开的门扇（露出约 48cm 通道可望见马桶与淋浴暗灰地砖）
    py0, py1 = 0.42, 1.14
    _create_box("Bath_Door_Panel_Frame_L", (1.57, 1.61), (py0, py0 + 0.05), (0.01, 2.06), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Frame_R", (1.57, 1.61), (py1 - 0.05, py1), (0.01, 2.06), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Frame_B", (1.57, 1.61), (py0, py1), (0.01, 0.07), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Frame_T", (1.57, 1.61), (py0, py1), (2.00, 2.06), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Rail_Mid1", (1.575, 1.605), (py0 + 0.05, py1 - 0.05), (0.68, 0.72), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Rail_Mid2", (1.575, 1.605), (py0 + 0.05, py1 - 0.05), (1.16, 1.20), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Glass", (1.586, 1.594), (py0 + 0.05, py1 - 0.05), (0.07, 2.00), mats["glass_frosted"], col)
    _create_box("Bath_Door_Handle", (1.608, 1.622), (py1 - 0.045, py1 - 0.025), (0.92, 1.14), mats["metal_dark_frame"], col)
    # 门旁双开关面板
    _create_box("Bath_Wall_Switch", (1.65, 1.664), (1.66, 1.76), (1.28, 1.37), mats["plastic_white_appliance"], col, bevel_width=0.002)


def _build_open_kitchen(mats: Dict[str, Any], col: Any) -> None:
    """开放式 L 型现代橱柜、不锈钢水槽龙头、侧吸油烟机、白色吊柜与挂壁厨具（IMG20261227133511 / 133603）。"""
    # 1. 不锈钢踢脚板 (Z ∈ [0.00, 0.085])
    _create_box("Kitchen_Toekick_Sink", (0.02, 1.62), (1.84, 2.38), (0.00, 0.085), mats["metal_stainless"], col)
    _create_box("Kitchen_Toekick_Cook", (0.02, 0.56), (2.38, 3.50), (0.00, 0.085), mats["metal_stainless"], col)

    # 2. 深灰褐哑光地柜柜体 + 分缝门板 (Z ∈ [0.085, 0.78])
    _create_box("Kitchen_Base_Sink_Body", (0.00, 1.64), (1.82, 2.39), (0.085, 0.78), mats["cabinet_dark_taupe"], col)
    _create_box("Kitchen_Base_Cook_Body", (0.00, 0.58), (2.39, 3.52), (0.085, 0.78), mats["cabinet_dark_taupe"], col)
    # 地柜前门板（留 4mm 缝隙增强写实层次）
    _create_box("Kitchen_Door_Sink_1", (1.13, 1.635), (2.39, 2.415), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)
    _create_box("Kitchen_Door_Sink_2", (0.61, 1.124), (2.39, 2.415), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)
    _create_box("Kitchen_Door_Cook_1", (0.58, 0.605), (2.42, 2.95), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)
    _create_box("Kitchen_Door_Cook_2", (0.58, 0.605), (2.96, 3.515), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)

    # 3. 浅白石英石台面 + 后挡水条 (Z ∈ [0.78, 0.82])，水槽区采用四边拼框真开槽
    sx0, sx1 = 0.84, 1.44
    sy0, sy1 = 1.94, 2.33
    _create_box("Kitchen_Counter_Cook", (0.00, 0.62), (2.42, 3.54), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_L", (0.00, sx0), (1.82, 2.42), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_R", (sx1, 1.66), (1.82, 2.42), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_Back", (sx0, sx1), (1.82, sy0), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_Front", (sx0, sx1), (sy1, 2.42), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    # 靠墙石英石挡水条
    _create_box("Kitchen_Backsplash_Curb_S", (0.00, 1.66), (1.82, 1.85), (0.82, 0.865), mats["countertop_quartz"], col)
    _create_box("Kitchen_Backsplash_Curb_W", (0.00, 0.03), (1.85, 3.54), (0.82, 0.865), mats["countertop_quartz"], col)

    # 4. 不锈钢台下盆 + 高抛弯管水龙头
    _create_box("Kitchen_Sink_Bottom", (sx0, sx1), (sy0, sy1), (0.64, 0.66), mats["metal_stainless"], col)
    _create_box("Kitchen_Sink_Wall_L", (sx0, sx0 + 0.012), (sy0, sy1), (0.66, 0.79), mats["metal_stainless"], col)
    _create_box("Kitchen_Sink_Wall_R", (sx1 - 0.012, sx1), (sy0, sy1), (0.66, 0.79), mats["metal_stainless"], col)
    _create_box("Kitchen_Sink_Wall_B", (sx0, sx1), (sy0, sy0 + 0.012), (0.66, 0.79), mats["metal_stainless"], col)
    _create_box("Kitchen_Sink_Wall_F", (sx0, sx1), (sy1 - 0.012, sy1), (0.66, 0.79), mats["metal_stainless"], col)
    # 鹅颈高水龙头
    _create_cylinder("Kitchen_Faucet_Base", 0.022, 0.04, (0.96, 1.89, 0.84), mats["metal_chrome"], col, segments=16)
    _create_cylinder("Kitchen_Faucet_Stem", 0.010, 0.28, (0.96, 1.89, 1.00), mats["metal_chrome"], col, segments=16)
    _create_cylinder("Kitchen_Faucet_Arch", 0.010, 0.14, (0.96, 1.96, 1.14), mats["metal_chrome"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=16)
    _create_cylinder("Kitchen_Faucet_Nozzle", 0.010, 0.06, (0.96, 2.03, 1.11), mats["metal_chrome"], col, segments=16)

    # 5. 水槽上方挂墙汤勺、锅铲与米白色菜板（IMG20261227133603）
    _create_box("Kitchen_Cutting_Board", (0.86, 1.12), (1.825, 1.842), (1.30, 1.62), mats["cabinet_cream_white"], col, bevel_width=0.004, rot_xyz_deg=(0.0, 18.0, 0.0))
    _create_cylinder("Kitchen_Spatula_Handle", 0.008, 0.28, (1.22, 1.84, 1.48), mats["metal_stainless"], col, segments=12)
    _create_box("Kitchen_Spatula_Head", (1.18, 1.26), (1.835, 1.845), (1.27, 1.36), mats["metal_stainless"], col)
    _create_cylinder("Kitchen_Ladle_Handle", 0.007, 0.26, (1.40, 1.84, 1.50), mats["metal_stainless"], col, segments=12)
    _create_cylinder("Kitchen_Ladle_Bowl", 0.042, 0.03, (1.40, 1.855, 1.35), mats["metal_stainless"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=16)

    # 6. 奶白色上吊柜（转角吊柜 + 烟机上方吊柜，IMG20261227133511 / 133603）
    _create_box("Kitchen_Upper_Corner_Body", (0.00, 0.64), (1.82, 2.18), (1.58, 2.34), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Kitchen_Upper_Left_Body", (0.00, 0.34), (2.18, 2.60), (1.58, 2.34), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Kitchen_Upper_Hood_Top", (0.00, 0.36), (2.60, 3.52), (1.98, 2.36), mats["cabinet_cream_white"], col, bevel_width=0.003)
    # 吊柜门板分缝
    _create_box("Kitchen_Upper_Door_1", (0.34, 0.355), (2.185, 2.595), (1.585, 2.335), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Kitchen_Upper_Door_2", (0.36, 0.375), (2.605, 3.055), (1.985, 2.355), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Kitchen_Upper_Door_3", (0.36, 0.375), (3.065, 3.515), (1.985, 2.355), mats["cabinet_cream_white"], col, bevel_width=0.002)

    # 7. 黑色玻璃侧吸油烟机（IMG20261227133603）
    _create_box("Range_Hood_Rear_Box", (0.00, 0.24), (2.66, 3.44), (1.42, 1.98), mats["metal_stainless"], col)
    # 倾斜黑晶玻璃面板（下沿突出，上沿收拢）
    _create_box(
        "Range_Hood_Black_Glass",
        (0.24, 0.31),
        (2.64, 3.46),
        (1.36, 1.98),
        mats["glass_black_appliance"],
        col,
        bevel_width=0.004,
        rot_xyz_deg=(0.0, -24.0, 0.0),
    )
    _create_box(
        "Range_Hood_Intake_Grille",
        (0.29, 0.32),
        (2.74, 3.36),
        (1.52, 1.68),
        mats["metal_dark_frame"],
        col,
        rot_xyz_deg=(0.0, -24.0, 0.0),
    )
    _create_box("Range_Hood_Bottom_Trim", (0.02, 0.41), (2.64, 3.46), (1.35, 1.38), mats["metal_stainless"], col)


def _build_vanity_and_bath_fixtures(mats: Dict[str, Any], col: Any) -> None:
    """干区悬挂洗手台、镜柜（含右侧置物格）及湿区淋浴花洒、水龙头与置物角架（IMG20261227133523 / 133553）。"""
    # 1. 干区悬挂浴室柜（X ∈ [1.68, 2.44], Y ∈ [0.02, 0.48]）
    _create_box("Vanity_Cabinet_Body", (1.68, 2.44), (0.02, 0.46), (0.34, 0.78), mats["metal_dark_frame"], col)
    _create_box("Vanity_Door_Left", (1.70, 2.055), (0.46, 0.482), (0.35, 0.77), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Vanity_Door_Right", (2.065, 2.42), (0.46, 0.482), (0.35, 0.77), mats["cabinet_cream_white"], col, bevel_width=0.002)
    # 门板竖向金色装饰条 + 黑金小拉手
    _create_box("Vanity_Gold_Strip_L", (1.96, 1.972), (0.480, 0.486), (0.355, 0.765), mats["metal_gold_trim"], col)
    _create_box("Vanity_Gold_Strip_R", (2.148, 2.160), (0.480, 0.486), (0.355, 0.765), mats["metal_gold_trim"], col)
    _create_box("Vanity_Handle_L", (2.01, 2.03), (0.482, 0.502), (0.58, 0.65), mats["metal_dark_frame"], col)
    _create_box("Vanity_Handle_R", (2.09, 2.11), (0.482, 0.502), (0.58, 0.65), mats["metal_dark_frame"], col)

    # 一体陶瓷台盆（四边围框形成真实凹槽）
    _create_box("Vanity_Basin_Floor", (1.67, 2.45), (0.01, 0.49), (0.76, 0.78), mats["ceramic_white"], col)
    _create_box("Vanity_Basin_Rim_L", (1.67, 1.80), (0.01, 0.49), (0.78, 0.83), mats["ceramic_white"], col, bevel_width=0.004)
    _create_box("Vanity_Basin_Rim_R", (2.32, 2.45), (0.01, 0.49), (0.78, 0.83), mats["ceramic_white"], col, bevel_width=0.004)
    _create_box("Vanity_Basin_Rim_B", (1.80, 2.32), (0.01, 0.12), (0.78, 0.86), mats["ceramic_white"], col, bevel_width=0.004)
    _create_box("Vanity_Basin_Rim_F", (1.80, 2.32), (0.41, 0.49), (0.78, 0.83), mats["ceramic_white"], col, bevel_width=0.004)
    # 镀铬台盆龙头 + 明黄色擦手毛巾 + 粉色洗衣液瓶
    _create_cylinder("Vanity_Faucet_Body", 0.018, 0.14, (2.06, 0.09, 0.90), mats["metal_chrome"], col, segments=16)
    _create_cylinder("Vanity_Faucet_Spout", 0.012, 0.11, (2.06, 0.14, 0.94), mats["metal_chrome"], col, rot_xyz_deg=(75.0, 0.0, 0.0), segments=16)
    _create_box("Vanity_Yellow_Towel", (2.18, 2.30), (0.14, 0.22), (0.84, 1.15), mats["towel_mustard_yellow"], col, bevel_width=0.012)
    _create_box("Vanity_Pink_Detergent", (1.72, 1.84), (0.16, 0.26), (0.83, 1.03), mats["bottle_pink"], col, bevel_width=0.014)

    # 镜柜（左/中主镜面 + 右侧深木色三层置物格，IMG20261227133523）
    _create_box("Vanity_Mirror_Frame", (1.68, 2.44), (0.01, 0.14), (1.18, 1.88), mats["metal_dark_frame"], col)
    _create_box("Vanity_Mirror_Glass", (1.92, 2.41), (0.135, 0.148), (1.22, 1.85), mats["mirror_glass"], col)
    _create_cylinder("Vanity_Towel_Bar", 0.007, 0.48, (2.16, 0.17, 1.19), mats["metal_stainless"], col, rot_xyz_deg=(0.0, 90.0, 0.0), segments=12)
    # 左侧开放格（镜面靠浴墙一侧，IMG20261227133523 相机从右看在右侧，世界坐标靠近 X=1.68）
    for sz_idx, sz in enumerate((1.20, 1.43, 1.66, 1.86)):
        _create_box(f"Vanity_Shelf_{sz_idx}", (1.69, 1.91), (0.02, 0.15), (sz, sz + 0.018), mats["metal_dark_frame"], col)
    _create_cylinder("Vanity_Cup", 0.035, 0.09, (1.82, 0.08, 1.72), mats["bottle_green_pack"], col, segments=14)
    _create_cylinder("Vanity_Lotion_Bottle", 0.028, 0.13, (1.76, 0.08, 1.28), mats["plastic_white_appliance"], col, segments=14)

    # 2. 湿区淋浴花洒、混水阀与墙角置物蓝（IMG20261227133553）
    _create_cylinder("Shower_Mixer_Body", 0.022, 0.16, (0.06, 0.42, 1.02), mats["metal_chrome"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=16)
    _create_cylinder("Shower_Head_Disc", 0.055, 0.025, (0.55, 0.10, 1.78), mats["metal_chrome"], col, rot_xyz_deg=(65.0, 0.0, 0.0), segments=18)
    _create_cylinder("Shower_Head_Handle", 0.012, 0.16, (0.55, 0.06, 1.69), mats["metal_chrome"], col, rot_xyz_deg=(20.0, 0.0, 0.0), segments=12)
    _create_box("Shower_Corner_Caddy", (0.02, 0.24), (0.02, 0.24), (1.42, 1.47), mats["metal_dark_frame"], col)


def _build_fixed_wall_units(mats: Dict[str, Any], col: Any) -> None:
    """内置白色定制衣柜、西墙壁挂空调、洗衣区 TCL 壁挂电热水器及窗外城市楼景。"""
    # 1. 卧室东墙内置白色定制大衣柜（IMG20261227133511 / 133625，X ∈ [2.58, 3.19], Y ∈ [3.96, 5.26], Z ∈ [0.00, 2.48]）
    _create_box("BuiltIn_Wardrobe_Body", (2.60, 3.19), (3.96, 5.26), (0.00, 2.48), mats["cabinet_cream_white"], col)
    _create_box("BuiltIn_Wardrobe_Door_S", (2.575, 2.60), (3.965, 4.605), (0.02, 2.46), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("BuiltIn_Wardrobe_Door_N", (2.575, 2.60), (4.615, 5.255), (0.02, 2.46), mats["cabinet_cream_white"], col, bevel_width=0.003)
    # 标志性暖原木色竖向拉手（IMG20261227133511 / 133625）
    _create_box("BuiltIn_Wardrobe_Wood_Handle", (2.552, 2.578), (3.99, 4.022), (1.02, 1.18), mats["wood_warm_oak"], col, bevel_width=0.005)
    _create_box("BuiltIn_Wardrobe_Wood_Handle_2", (2.552, 2.578), (5.20, 5.232), (1.02, 1.18), mats["wood_warm_oak"], col, bevel_width=0.005)

    # 2. 西墙壁挂分体空调（床头右上方，IMG20261227133644）
    _create_box("Wall_AC_Unit_Body", (0.005, 0.22), (6.62, 7.46), (2.22, 2.52), mats["plastic_white_appliance"], col, bevel_width=0.018)
    _create_box("Wall_AC_Vent_Slot", (0.16, 0.225), (6.68, 7.40), (2.235, 2.26), mats["metal_dark_frame"], col)
    _create_box("Wall_AC_Energy_Label", (0.218, 0.224), (6.70, 6.76), (2.40, 2.48), mats["plastic_blue"], col)
    _create_box("Wall_AC_Outlet", (0.00, 0.015), (7.32, 7.41), (2.06, 2.15), mats["plastic_white_appliance"], col, bevel_width=0.002)

    # 3. 洗衣区上方 TCL 壁挂圆筒电热水器（IMG20261227133523 / 133532）
    _create_cylinder("TCL_Water_Heater_Tank", 0.21, 0.72, (2.92, 1.16, 2.16), mats["plastic_white_appliance"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=28)
    _create_box("TCL_Water_Heater_Display", (2.71, 2.77), (0.94, 1.38), (1.96, 2.06), mats["glass_black_appliance"], col, bevel_width=0.006)
    _create_box("TCL_Water_Heater_LED", (2.705, 2.712), (1.10, 1.22), (1.99, 2.035), mats["display_led_glow"], col)
    # 热水器下方冷热水角阀软管与双插座
    _create_cylinder("Heater_Pipe_1", 0.010, 0.26, (2.92, 1.10, 1.84), mats["metal_stainless"], col, segments=12)
    _create_cylinder("Heater_Pipe_2", 0.010, 0.26, (2.92, 1.22, 1.84), mats["metal_stainless"], col, segments=12)
    _create_box("Laundry_Wall_Outlets", (3.185, 3.20), (1.28, 1.46), (1.56, 1.65), mats["plastic_white_appliance"], col, bevel_width=0.002)

    # 4. 卧室床头与窗角墙面插座（IMG20261227133658 / 133713）
    _create_box("Bedside_Outlets", (0.00, 0.015), (7.34, 7.52), (0.64, 0.73), mats["plastic_white_appliance"], col, bevel_width=0.002)
    _create_box("East_Window_Outlets", (3.185, 3.20), (7.28, 7.46), (0.36, 0.45), mats["plastic_white_appliance"], col, bevel_width=0.002)

    # 5. 窗外城市高层住宅楼景（Shadow_Caster 命名确保仅在 Cycles 实景渲染中呈现，不撑大 WebGL 包围盒）
    _create_box("Exterior_City_Building_Main_Shadow_Caster", (-2.5, 5.5), (15.5, 17.5), (-4.0, 14.0), mats["exterior_building"], col)
    _create_box("Exterior_City_Building_Left_Shadow_Caster", (-7.0, -3.2), (14.5, 16.5), (-4.0, 13.0), mats["exterior_building"], col)


def build_architecture(mats: Dict[str, Any]) -> None:
    """组装现代单身公寓全部建筑结构与固定硬装并放入 Architecture 集合。"""
    col = get_or_create_collection("Architecture")
    _build_floors_and_walls(mats, col)
    _build_north_window_and_curtains(mats, col)
    _build_doors(mats, col)
    _build_open_kitchen(mats, col)
    _build_vanity_and_bath_fixtures(mats, col)
    _build_fixed_wall_units(mats, col)
    print(f"[architecture] my_bedroom 建筑与硬装构建完成（对象数={len(col.objects)}）")
