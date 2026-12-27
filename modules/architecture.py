"""建筑结构与固定硬装模块（my_bedroom v2 精修版）：精确收口侧吸油烟机、深不锈钢水槽、空心镜柜置物格、垂挂折布毛巾与自然晾衣。

世界坐标系（单位：米，地面 Z = 0.0，净层高 Z = 2.68）：
- X ∈ [0.00, 3.20]：西墙（床头/书桌/厨房灶台） -> 东墙（布衣柜/定制衣柜/入户门/洗衣区）
- Y ∈ [0.00, 8.40]：南侧卫浴洗漱区 (0.00~1.70) -> 开放式厨房玄关 (1.70~3.55) -> 卧室主区 (3.55~7.65) -> 落地窗区 (7.65~8.40)
- 单向吊顶抬高 8mm (Z = 2.688) 消除俯视图墙顶阴影黑边，全部门窗均采用多段实体真开口（禁用 Boolean）。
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


def _create_downward_disc(
    name: str,
    center_xy: Tuple[float, float],
    z_height: float,
    radius: float,
    mat: Any,
    collection: Any,
    segments: int = 28,
) -> Any:
    """法线朝下的单面圆形灯盘，室内仰视发光，俯视自动透明不留黑点。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    cx, cy = center_xy
    # 顺时针排布使法线指向 -Z
    verts = [
        bm.verts.new((cx + math.cos(-2.0 * math.pi * i / segments) * radius, cy + math.sin(-2.0 * math.pi * i / segments) * radius, z_height))
        for i in range(segments)
    ]
    bm.faces.new(verts)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    _assign_material(obj, mat)
    return _link_object(obj, collection)


def _create_tube_path(
    name: str,
    points: List[Tuple[float, float, float]],
    radius: float,
    mat: Any,
    collection: Any,
    segments: int = 12,
) -> Any:
    """沿 3D 折线扫掠光滑金属圆管（用于鹅颈水龙头、淋浴软管等写实曲线件）。"""
    import bmesh
    import bpy
    import mathutils

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    rings: List[List[Any]] = []
    vecs = [mathutils.Vector(p) for p in points]

    for idx, pt in enumerate(vecs):
        if idx == 0:
            tangent = (vecs[1] - vecs[0]).normalized()
        elif idx == len(vecs) - 1:
            tangent = (vecs[-1] - vecs[-2]).normalized()
        else:
            tangent = (vecs[idx + 1] - vecs[idx - 1]).normalized()

        ref = mathutils.Vector((1.0, 0.0, 0.0)) if abs(tangent.x) < 0.85 else mathutils.Vector((0.0, 1.0, 0.0))
        u_axis = tangent.cross(ref).normalized()
        v_axis = tangent.cross(u_axis).normalized()

        ring = []
        for s in range(segments):
            ang = 2.0 * math.pi * (s / segments)
            p_ring = pt + (u_axis * math.cos(ang) + v_axis * math.sin(ang)) * radius
            ring.append(bm.verts.new(p_ring))
        rings.append(ring)

    for r_idx in range(len(rings) - 1):
        r0, r1 = rings[r_idx], rings[r_idx + 1]
        for s in range(segments):
            ns = (s + 1) % segments
            bm.faces.new((r0[s], r0[ns], r1[ns], r1[s]))

    bm.faces.new(list(reversed(rings[0])))
    bm.faces.new(rings[-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _build_floors_and_walls(mats: Dict[str, Any], col: Any) -> None:
    """搭建全屋地板分区、多段真开口四墙、卫浴隔墙、踢脚线与单向吊顶。"""
    # 1. 地面分区（互不重叠，严格贴合 Z = 0.0）
    _create_box("Floor_Bedroom_Wood", (0.00, 3.20), (3.55, 8.40), (-0.08, 0.00), mats["floor_wood"], col)
    _create_box("Floor_Kitchen_Foyer_Tile", (0.00, 2.52), (1.82, 3.55), (-0.08, 0.00), mats["tile_marble_light"], col)
    _create_box("Floor_Corridor_Vanity_Tile", (1.65, 3.20), (0.00, 1.82), (-0.08, 0.00), mats["tile_marble_light"], col)
    _create_box("Floor_Bathroom_Slate", (0.00, 1.65), (0.00, 1.70), (-0.08, 0.00), mats["tile_slate_dark"], col)
    _create_box("Floor_Threshold_Strip", (0.00, 2.52), (3.525, 3.575), (0.00, 0.008), mats["wood_warm_oak"], col, bevel_width=0.002)
    _create_box("Bath_Water_Barrier", (0.00, 1.55), (0.86, 0.94), (0.00, 0.055), mats["tile_marble_light"], col, bevel_width=0.003)

    # 2. 西墙（Wall_West* 自动参与 audit.py 穿墙质检）
    _create_box("Wall_West_Bedroom", (-0.16, 0.00), (3.55, 8.40), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_West_Kitchen_Bath", (-0.16, 0.00), (0.00, 3.55), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Window_Alcove_Service_Door", (0.00, 0.010), (7.84, 8.30), (0.14, 1.68), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Window_Alcove_Service_Handle", (0.010, 0.020), (7.88, 7.90), (0.86, 0.98), mats["metal_stainless"], col)

    # 3. 北墙落地窗（Wall_North*，多段实体真开口 X ∈ [0.35, 2.85], Z ∈ [0.03, 2.42]）
    _create_box("Wall_North_Left", (-0.16, 0.35), (8.40, 8.56), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_North_Right", (2.85, 3.36), (8.40, 8.56), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_North_Lintel", (0.35, 2.85), (8.40, 8.56), (2.42, 2.68), mats["wall_white"], col)

    # 4. 东墙（卧室东墙 + 入户门凹进墙体真开口 + 洗衣凹槽东墙）
    _create_box("Wall_East_Bedroom", (3.20, 3.36), (3.55, 8.40), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Foyer_Return_N", (2.52, 3.36), (3.43, 3.55), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Foyer_Return_S_Out", (2.52, 3.36), (1.70, 1.78), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Foyer_Return_S_Tile", (2.52, 3.20), (1.65, 1.70), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Wall_East_Entry_South", (2.52, 2.68), (1.78, 2.15), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Entry_North", (2.52, 2.68), (3.05, 3.43), (0.00, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Entry_Lintel", (2.52, 2.68), (2.15, 3.05), (2.12, 2.68), mats["wall_white"], col)
    _create_box("Wall_East_Laundry", (3.20, 3.36), (0.00, 1.65), (0.00, 2.68), mats["tile_wall_light"], col)

    # 5. 南侧背景瓷砖墙
    _create_box("Wall_South", (-0.16, 3.36), (-0.16, 0.00), (0.00, 2.68), mats["tile_wall_light"], col)

    # 6. 卫生间内部隔墙（真门洞 Y ∈ [0.92, 1.64], Z ∈ [0.00, 2.10]）
    _create_box("Wall_Bath_North", (0.00, 1.65), (1.70, 1.82), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Wall_Bath_East_South", (1.55, 1.65), (0.00, 0.92), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Wall_Bath_East_North", (1.55, 1.65), (1.64, 1.70), (0.00, 2.68), mats["tile_wall_light"], col)
    _create_box("Wall_Bath_East_Lintel", (1.55, 1.65), (0.92, 1.64), (2.10, 2.68), mats["tile_wall_light"], col)

    # 7. 卧室浅灰木踢脚线
    _create_box("Baseboard_West_Bedroom", (0.00, 0.012), (3.55, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_East_Bedroom", (3.188, 3.20), (3.55, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_North_Left", (0.00, 0.35), (8.388, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_North_Right", (2.85, 3.20), (8.388, 8.40), (0.00, 0.08), mats["baseboard_wood"], col)
    _create_box("Baseboard_Foyer_Return", (2.52, 3.20), (3.55, 3.562), (0.00, 0.08), mats["baseboard_wood"], col)

    # 8. 单向可见吊顶（抬高 8mm 避开墙顶共面黑边）+ 厨房吊顶反檐 + 单向吸顶灯盘
    _create_downward_plane("Ceiling_Main_Shadow_Caster", (-0.16, 3.36), (-0.16, 8.56), 2.688, mats["ceiling_oneway"], col)
    _create_downward_plane("Ceiling_Kitchen_Soffit_Bottom_Shadow_Caster", (0.00, 1.68), (1.82, 3.55), 2.50, mats["ceiling_oneway"], col)
    _create_box("Ceiling_Kitchen_Soffit_Front_Shadow_Caster", (0.00, 1.68), (3.52, 3.55), (2.50, 2.68), mats["wall_white"], col)
    _create_box("Ceiling_Kitchen_Soffit_Side_Shadow_Caster", (1.65, 1.68), (1.82, 3.55), (2.50, 2.68), mats["wall_white"], col)

    # 单向透明发光灯盘（室内仰视自然发亮，cam_top 俯视完全透明不留黑点）
    _create_downward_disc("Ceiling_Kitchen_Lamp_Shadow_Caster", (1.10, 2.80), 2.492, 0.16, mats["ceiling_lamp_oneway"], col)
    _create_downward_disc("Ceiling_Corridor_Light_1_Shadow_Caster", (2.06, 2.20), 2.678, 0.055, mats["ceiling_lamp_oneway"], col)
    _create_downward_disc("Ceiling_Corridor_Light_2_Shadow_Caster", (2.06, 0.85), 2.678, 0.055, mats["ceiling_lamp_oneway"], col)
    _create_downward_disc("Ceiling_Bedroom_Lamp_Shadow_Caster", (1.60, 5.80), 2.676, 0.20, mats["ceiling_oneway"], col)
    _create_cylinder("Ceiling_Smoke_Detector_Shadow_Caster", 0.052, 0.032, (2.92, 3.72, 2.662), mats["plastic_white_appliance"], col, segments=20)


def _build_pleated_curtain(
    name: str,
    x_range: Tuple[float, float],
    y_center: float,
    z_range: Tuple[float, float],
    mat: Any,
    collection: Any,
    folds: int = 8,
    amplitude: float = 0.044,
) -> Any:
    """生成高细分自然垂坠钢蓝色遮光窗帘曲面。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()

    nx = folds * 10
    nz = 16
    x0, x1 = x_range
    z0, z1 = z_range
    thickness = 0.007

    front_grid: List[List[Any]] = []
    back_grid: List[List[Any]] = []

    for iz in range(nz + 1):
        tz = iz / nz
        z = z0 + (z1 - z0) * tz
        amp_z = amplitude * (1.18 - 0.28 * tz)
        row_f = []
        row_b = []
        for ix in range(nx + 1):
            tx = ix / nx
            x = x0 + (x1 - x0) * tx
            wave = (
                math.sin(tx * folds * 2.0 * math.pi)
                + 0.30 * math.sin(tx * (folds * 1.37) * 2.0 * math.pi + 0.7)
                + 0.16 * math.cos(tx * folds * 4.0 * math.pi)
            ) * amp_z
            billow = 0.022 * math.sin(tx * 3.1 * math.pi + 0.4) * max(0.0, (0.25 - tz) / 0.25) ** 1.5
            y = y_center + wave + billow
            row_f.append(bm.verts.new((x, y - thickness * 0.5, z)))
            row_b.append(bm.verts.new((x, y + thickness * 0.5, z)))
        front_grid.append(row_f)
        back_grid.append(row_b)

    for iz in range(nz):
        for ix in range(nx):
            bm.faces.new((front_grid[iz][ix], front_grid[iz][ix + 1], front_grid[iz + 1][ix + 1], front_grid[iz + 1][ix]))
            bm.faces.new((back_grid[iz][ix + 1], back_grid[iz][ix], back_grid[iz + 1][ix], back_grid[iz + 1][ix + 1]))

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


def _build_hanging_tshirt(
    name: str,
    cx: float,
    cy: float,
    rod_z: float,
    width: float,
    length: float,
    mat_cloth: Any,
    mat_wire: Any,
    collection: Any,
) -> None:
    """构建带细衣架与自然垂坠褶皱的真实 T 恤廓形（替代僵硬黑方块）。"""
    import bmesh
    import bpy

    # 细钢丝衣架挂钩与三角肩撑
    _create_tube_path(
        f"{name}_Hanger",
        [
            (cx, cy, rod_z + 0.012),
            (cx, cy, rod_z - 0.055),
            (cx - width * 0.44, cy, rod_z - 0.135),
            (cx + width * 0.44, cy, rod_z - 0.135),
            (cx, cy, rod_z - 0.055),
        ],
        radius=0.003,
        mat=mat_wire,
        collection=collection,
        segments=8,
    )

    # 柔顺垂坠 T 恤身（带下摆微收与自然布纹波动）
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    nx, nz = 12, 12
    z_top = rod_z - 0.13
    z_bot = z_top - length
    front: List[List[Any]] = []
    back: List[List[Any]] = []

    for iz in range(nz + 1):
        tz = iz / nz
        z = z_bot + (z_top - z_bot) * tz
        # 上肩宽、中腰微收、下摆微敞
        half_w = width * (0.42 if tz < 0.72 else (0.42 + 0.14 * ((tz - 0.72) / 0.28)))
        thick = 0.016 + 0.012 * math.sin(tz * math.pi)
        row_f, row_b = [], []
        for ix in range(nx + 1):
            tx = ix / nx
            x = cx + (tx - 0.5) * 2.0 * half_w
            ripple = 0.008 * math.sin(tx * 4.0 * math.pi + tz * 1.5) * (1.0 - 0.5 * tz)
            row_f.append(bm.verts.new((x, cy - thick * 0.5 + ripple, z)))
            row_b.append(bm.verts.new((x, cy + thick * 0.5 + ripple, z)))
        front.append(row_f)
        back.append(row_b)

    for iz in range(nz):
        for ix in range(nx):
            bm.faces.new((front[iz][ix], front[iz][ix + 1], front[iz + 1][ix + 1], front[iz + 1][ix]))
            bm.faces.new((back[iz][ix + 1], back[iz][ix], back[iz + 1][ix], back[iz + 1][ix + 1]))
    for iz in range(nz):
        bm.faces.new((back[iz][0], front[iz][0], front[iz + 1][0], back[iz + 1][0]))
        bm.faces.new((front[iz][nx], back[iz][nx], back[iz + 1][nx], front[iz + 1][nx]))
    for ix in range(nx):
        bm.faces.new((front[0][ix + 1], front[0][ix], back[0][ix], back[0][ix + 1]))
        bm.faces.new((front[nz][ix], front[nz][ix + 1], back[nz][ix + 1], back[nz][ix]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    _assign_material(obj, mat_cloth)
    set_smooth_shading(obj, True)
    _link_object(obj, collection)


def _build_north_window_and_curtains(mats: Dict[str, Any], col: Any) -> None:
    """北侧落地窗、深灰铝合金窗框、不锈钢护栏、高细分钢蓝窗帘与自然垂挂衣物。"""
    x0, x1 = 0.35, 2.85
    z0, z1 = 0.03, 2.42
    y_mid = 8.48

    _create_box("Window_Frame_Bottom", (x0, x1), (8.42, 8.54), (0.00, z0 + 0.03), mats["metal_dark_frame"], col)
    _create_box("Window_Frame_Top", (x0, x1), (8.42, 8.54), (z1 - 0.04, z1), mats["metal_dark_frame"], col)
    _create_box("Window_Frame_Left", (x0, x0 + 0.055), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)
    _create_box("Window_Frame_Right", (x1 - 0.055, x1), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)

    mullion_1 = 1.12
    mullion_2 = 1.98
    _create_box("Window_Mullion_1", (mullion_1 - 0.035, mullion_1 + 0.035), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)
    _create_box("Window_Mullion_2", (mullion_2 - 0.035, mullion_2 + 0.035), (8.42, 8.54), (z0, z1), mats["metal_dark_frame"], col)

    _create_box("Window_Casement_Frame_L", (x0 + 0.06, x0 + 0.11), (8.44, 8.52), (z0 + 0.04, z1 - 0.05), mats["metal_dark_frame"], col)
    _create_box("Window_Casement_Frame_R", (mullion_1 - 0.09, mullion_1 - 0.04), (8.44, 8.52), (z0 + 0.04, z1 - 0.05), mats["metal_dark_frame"], col)
    _create_box("Window_Casement_Handle", (mullion_1 - 0.10, mullion_1 - 0.07), (8.39, 8.44), (1.16, 1.30), mats["metal_dark_frame"], col)

    _create_box("Window_Glass_Left", (x0 + 0.06, mullion_1 - 0.04), (y_mid - 0.004, y_mid + 0.004), (z0 + 0.04, z1 - 0.04), mats["glass_window"], col)
    _create_box("Window_Glass_Mid", (mullion_1 + 0.035, mullion_2 - 0.035), (y_mid - 0.004, y_mid + 0.004), (z0 + 0.04, z1 - 0.04), mats["glass_window"], col)
    _create_box("Window_Glass_Right", (mullion_2 + 0.035, x1 - 0.055), (y_mid - 0.004, y_mid + 0.004), (z0 + 0.04, z1 - 0.04), mats["glass_window"], col)

    # 室内不锈钢防护栏
    y_rail = 8.41
    for hz_idx, hz in enumerate((0.06, 0.42, 0.78, 1.12)):
        thick = 0.017 if hz_idx == 3 else 0.010
        _create_box(f"Window_Railing_H_{hz_idx}", (x0 + 0.04, x1 - 0.04), (y_rail - thick, y_rail + thick), (hz - thick, hz + thick), mats["metal_stainless"], col)
    bar_count = 14
    for i in range(1, bar_count):
        bx = x0 + 0.05 + (x1 - x0 - 0.10) * (i / bar_count)
        _create_box(f"Window_Railing_V_{i:02d}", (bx - 0.007, bx + 0.007), (y_rail - 0.007, y_rail + 0.007), (0.06, 1.12), mats["metal_stainless"], col)

    # 窗帘轨道 + 高细分 8 褶钢蓝窗帘
    _create_box("Curtain_Track", (0.03, 3.17), (7.65, 7.71), (2.63, 2.67), mats["plastic_white_appliance"], col)
    _build_pleated_curtain("Curtain_Left", (0.04, 0.74), 7.68, (0.005, 2.63), mats["curtain_steel_blue"], col, folds=8, amplitude=0.044)
    _build_pleated_curtain("Curtain_Right", (2.46, 3.16), 7.68, (0.005, 2.63), mats["curtain_steel_blue"], col, folds=8, amplitude=0.044)

    # 晾衣杆 + 自然垂挂黑色 T 恤（位于左侧窗边，与实拍 IMG20261227133644 一致，不遮挡中窗景观）
    _create_cylinder("Drying_Rod_Pole", 0.013, 2.24, (1.60, 7.98, 2.38), mats["metal_stainless"], col, rot_xyz_deg=(0.0, 90.0, 0.0), segments=16)
    _create_cylinder("Drying_Rod_Hang_L", 0.004, 0.30, (0.70, 7.98, 2.53), mats["metal_stainless"], col, segments=10)
    _create_cylinder("Drying_Rod_Hang_R", 0.004, 0.30, (2.50, 7.98, 2.53), mats["metal_stainless"], col, segments=10)
    _build_hanging_tshirt("Hanging_Black_Shirt", 0.94, 7.98, 2.38, width=0.22, length=0.58, mat_cloth=mats["clothes_black"], mat_wire=mats["metal_stainless"], collection=col)
    # 右侧小巧不锈钢折叠袜夹圈 + 细挂钩（精致比例）
    _create_tube_path(
        "Hanging_Sock_Hook",
        [(2.16, 7.98, 2.38), (2.16, 7.98, 2.18)],
        radius=0.003,
        mat=mats["metal_stainless"],
        collection=col,
        segments=8,
    )
    _create_cylinder("Hanging_Sock_Rack", 0.12, 0.008, (2.16, 7.98, 2.17), mats["metal_stainless"], col, segments=20)
    for s_idx, (sx, sl) in enumerate(((2.08, 0.16), (2.14, 0.18), (2.22, 0.15))):
        _create_box(f"Hanging_Sock_{s_idx}", (sx - 0.016, sx + 0.016), (7.968, 7.992), (2.16 - sl, 2.16), mats["sofa_dark_grey"], col, bevel_width=0.004)


def _build_doors(mats: Dict[str, Any], col: Any) -> None:
    """入户防盗木门与卫生间白色磨砂推拉门。"""
    _create_box("Entry_Door_Frame_S", (2.50, 2.66), (2.11, 2.17), (0.00, 2.14), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Entry_Door_Frame_N", (2.50, 2.66), (3.03, 3.09), (0.00, 2.14), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Entry_Door_Frame_Top", (2.50, 2.66), (2.11, 3.09), (2.09, 2.15), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Entry_Door_Leaf", (2.53, 2.59), (2.17, 3.03), (0.02, 2.09), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Entry_Door_Black_Stripe", (2.522, 2.532), (2.72, 2.755), (0.18, 1.98), mats["metal_dark_frame"], col)
    _create_box("Entry_Door_Lock_Base", (2.51, 2.53), (2.90, 2.95), (0.94, 1.08), mats["metal_dark_frame"], col, bevel_width=0.003)
    _create_box("Entry_Door_Handle", (2.46, 2.515), (2.82, 2.94), (1.01, 1.035), mats["metal_dark_frame"], col, bevel_width=0.004)
    _create_cylinder("Entry_Door_Draft_Stopper", 0.016, 0.84, (2.515, 2.60, 0.016), mats["baseboard_wood"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=14)
    _create_box("Entry_Light_Switch", (2.508, 2.522), (3.16, 3.25), (1.28, 1.37), mats["plastic_white_appliance"], col, bevel_width=0.002)

    # 卫生间磨砂玻璃推拉门
    _create_box("Bath_Door_Frame_S", (1.54, 1.66), (0.90, 0.94), (0.00, 2.11), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Frame_N", (1.54, 1.66), (1.62, 1.66), (0.00, 2.11), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Track_Top", (1.54, 1.66), (0.90, 1.66), (2.06, 2.11), mats["plastic_white_appliance"], col)
    py0, py1 = 0.42, 1.14
    _create_box("Bath_Door_Panel_Frame_L", (1.57, 1.61), (py0, py0 + 0.05), (0.01, 2.06), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Frame_R", (1.57, 1.61), (py1 - 0.05, py1), (0.01, 2.06), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Frame_B", (1.57, 1.61), (py0, py1), (0.01, 0.07), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Frame_T", (1.57, 1.61), (py0, py1), (2.00, 2.06), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Rail_Mid1", (1.575, 1.605), (py0 + 0.05, py1 - 0.05), (0.68, 0.72), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Panel_Rail_Mid2", (1.575, 1.605), (py0 + 0.05, py1 - 0.05), (1.16, 1.20), mats["plastic_white_appliance"], col)
    _create_box("Bath_Door_Glass", (1.586, 1.594), (py0 + 0.05, py1 - 0.05), (0.07, 2.00), mats["glass_frosted"], col)
    _create_box("Bath_Door_Handle", (1.608, 1.622), (py1 - 0.045, py1 - 0.025), (0.92, 1.14), mats["metal_dark_frame"], col)
    _create_box("Bath_Wall_Switch", (1.65, 1.664), (1.66, 1.76), (1.28, 1.37), mats["plastic_white_appliance"], col, bevel_width=0.002)


def _create_angled_range_hood_glass(
    name: str,
    y_range: Tuple[float, float],
    mat: Any,
    collection: Any,
) -> Any:
    """用精确棱柱顶点构建严丝合缝贴合吊柜底部 (Z=1.975) 的侧吸油烟机黑晶面板（杜绝角部突出穿帮）。"""
    import bmesh
    import bpy

    y0, y1 = y_range
    # 侧面截面（X-Z 平面）：顶边贴墙 X ∈ [0.16, 0.22], Z=1.975；底边前探 X ∈ [0.35, 0.41], Z=1.39
    pts_xz = [
        (0.16, 1.975),
        (0.215, 1.975),
        (0.41, 1.395),
        (0.355, 1.395),
    ]
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    v_south = [bm.verts.new((x, y0, z)) for x, z in pts_xz]
    v_north = [bm.verts.new((x, y1, z)) for x, z in pts_xz]
    bm.faces.new(v_south)
    bm.faces.new(list(reversed(v_north)))
    for i in range(4):
        ni = (i + 1) % 4
        bm.faces.new((v_south[i], v_south[ni], v_north[ni], v_north[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    _assign_material(obj, mat)
    return _link_object(obj, collection)


def _build_open_kitchen(mats: Dict[str, Any], col: Any) -> None:
    """开放式 L 型现代橱柜、深不锈钢水槽与弧形鹅颈龙头、严丝合缝侧吸油烟机与白色吊柜。"""
    # 1. 不锈钢踢脚板 & 深灰褐地柜
    _create_box("Kitchen_Toekick_Sink", (0.02, 1.62), (1.84, 2.38), (0.00, 0.085), mats["metal_stainless"], col)
    _create_box("Kitchen_Toekick_Cook", (0.02, 0.56), (2.38, 3.50), (0.00, 0.085), mats["metal_stainless"], col)

    _create_box("Kitchen_Base_Sink_Body", (0.00, 1.64), (1.82, 2.39), (0.085, 0.78), mats["cabinet_dark_taupe"], col)
    _create_box("Kitchen_Base_Cook_Body", (0.00, 0.58), (2.39, 3.52), (0.085, 0.78), mats["cabinet_dark_taupe"], col)
    _create_box("Kitchen_Door_Sink_1", (1.13, 1.635), (2.39, 2.415), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)
    _create_box("Kitchen_Door_Sink_2", (0.61, 1.124), (2.39, 2.415), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)
    _create_box("Kitchen_Door_Cook_1", (0.58, 0.605), (2.42, 2.95), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)
    _create_box("Kitchen_Door_Cook_2", (0.58, 0.605), (2.96, 3.515), (0.09, 0.772), mats["cabinet_dark_taupe"], col, bevel_width=0.002)

    # 2. 石英石台面（水槽四边真开槽）+ 挡水条
    sx0, sx1 = 0.84, 1.44
    sy0, sy1 = 1.94, 2.33
    _create_box("Kitchen_Counter_Cook", (0.00, 0.62), (2.42, 3.54), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_L", (0.00, sx0), (1.82, 2.42), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_R", (sx1, 1.66), (1.82, 2.42), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_Back", (sx0, sx1), (1.82, sy0), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Counter_Sink_Front", (sx0, sx1), (sy1, 2.42), (0.78, 0.82), mats["countertop_quartz"], col, bevel_width=0.003)
    _create_box("Kitchen_Backsplash_Curb_S", (0.00, 1.66), (1.82, 1.85), (0.82, 0.865), mats["countertop_quartz"], col)
    _create_box("Kitchen_Backsplash_Curb_W", (0.00, 0.03), (1.85, 3.54), (0.82, 0.865), mats["countertop_quartz"], col)

    # 3. 深化拉丝不锈钢槽盆 + 槽边收口 + 圆形落水滤网 + 光滑弯曲鹅颈高龙头
    _create_box("Kitchen_Sink_Bottom", (sx0, sx1), (sy0, sy1), (0.58, 0.60), mats["sink_dark_stainless"], col)
    _create_box("Kitchen_Sink_Wall_L", (sx0, sx0 + 0.012), (sy0, sy1), (0.60, 0.805), mats["sink_dark_stainless"], col)
    _create_box("Kitchen_Sink_Wall_R", (sx1 - 0.012, sx1), (sy0, sy1), (0.60, 0.805), mats["sink_dark_stainless"], col)
    _create_box("Kitchen_Sink_Wall_B", (sx0, sx1), (sy0, sy0 + 0.012), (0.60, 0.805), mats["sink_dark_stainless"], col)
    _create_box("Kitchen_Sink_Wall_F", (sx0, sx1), (sy1 - 0.012, sy1), (0.60, 0.805), mats["sink_dark_stainless"], col)
    _create_cylinder("Kitchen_Sink_Drain", 0.042, 0.008, (1.14, 2.13, 0.604), mats["metal_dark_frame"], col, segments=20)
    # 弯曲平滑鹅颈水龙头
    _create_cylinder("Kitchen_Faucet_Base", 0.022, 0.05, (0.96, 1.89, 0.845), mats["metal_chrome"], col, segments=16)
    faucet_pts = [
        (0.96, 1.89, 0.86),
        (0.96, 1.89, 1.04),
        (0.96, 1.90, 1.11),
        (0.96, 1.93, 1.155),
        (0.96, 1.98, 1.165),
        (0.96, 2.03, 1.145),
        (0.96, 2.055, 1.095),
        (0.96, 2.06, 1.045),
    ]
    _create_tube_path("Kitchen_Faucet_Gooseneck", faucet_pts, radius=0.0095, mat=mats["metal_chrome"], collection=col, segments=14)

    # 4. 挂墙汤勺、锅铲与米白菜板
    _create_box("Kitchen_Cutting_Board", (0.86, 1.12), (1.825, 1.842), (1.30, 1.62), mats["cabinet_cream_white"], col, bevel_width=0.005, rot_xyz_deg=(0.0, 18.0, 0.0))
    _create_cylinder("Kitchen_Spatula_Handle", 0.007, 0.28, (1.22, 1.84, 1.48), mats["metal_stainless"], col, segments=12)
    _create_box("Kitchen_Spatula_Head", (1.185, 1.255), (1.835, 1.845), (1.27, 1.36), mats["metal_stainless"], col, bevel_width=0.002)
    _create_cylinder("Kitchen_Ladle_Handle", 0.007, 0.26, (1.40, 1.84, 1.50), mats["metal_stainless"], col, segments=12)
    _create_cylinder("Kitchen_Ladle_Bowl", 0.040, 0.028, (1.40, 1.855, 1.35), mats["metal_stainless"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=16)

    # 5. 奶白色上吊柜
    _create_box("Kitchen_Upper_Corner_Body", (0.00, 0.64), (1.82, 2.18), (1.58, 2.34), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Kitchen_Upper_Left_Body", (0.00, 0.34), (2.18, 2.60), (1.58, 2.34), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Kitchen_Upper_Hood_Top", (0.00, 0.36), (2.60, 3.52), (1.98, 2.36), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("Kitchen_Upper_Door_1", (0.34, 0.355), (2.185, 2.595), (1.585, 2.335), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Kitchen_Upper_Door_2", (0.36, 0.375), (2.605, 3.055), (1.985, 2.355), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Kitchen_Upper_Door_3", (0.36, 0.375), (3.065, 3.515), (1.985, 2.355), mats["cabinet_cream_white"], col, bevel_width=0.002)

    # 6. 精确收口侧吸油烟机（严密卡在吊柜 Z=1.98 下方，无穿帮角）
    _create_box("Range_Hood_Rear_Box", (0.00, 0.21), (2.66, 3.44), (1.40, 1.98), mats["metal_stainless"], col)
    _create_angled_range_hood_glass("Range_Hood_Black_Glass", (2.64, 3.46), mats["glass_black_appliance"], col)
    # 进风口金属格栅与底部不锈钢接油槽
    _create_box("Range_Hood_Bottom_Tray", (0.02, 0.415), (2.64, 3.46), (1.37, 1.395), mats["metal_stainless"], col, bevel_width=0.002)
    for icon_idx in range(4):
        iy = 2.94 + icon_idx * 0.055
        _create_box(f"Range_Hood_Icon_{icon_idx}", (0.245, 0.258), (iy - 0.008, iy + 0.008), (1.875, 1.890), mats["display_led_glow"], col)


def _build_draped_hand_towel(name: str, cx: float, y_bar: float, z_top: float, mat: Any, col: Any) -> None:
    """在镜柜挂杆上自然垂挂的柔软折布擦手毛巾（替代立柱块）。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    nx, nz = 10, 12
    w = 0.12
    h = 0.31
    front: List[List[Any]] = []
    back: List[List[Any]] = []
    for iz in range(nz + 1):
        tz = iz / nz
        z = z_top - h + h * tz
        # 挂杆顶部包裹弧度，底部自然收拢轻摆
        half_w = w * (0.44 + 0.12 * tz)
        thick = 0.016 * (0.65 + 0.35 * tz)
        row_f, row_b = [], []
        for ix in range(nx + 1):
            tx = ix / nx
            x = cx + (tx - 0.5) * 2.0 * half_w
            fold = 0.014 * math.sin(tx * 3.0 * math.pi) * (1.0 - 0.35 * tz)
            row_f.append(bm.verts.new((x, y_bar + fold + thick * 0.5, z)))
            row_b.append(bm.verts.new((x, y_bar + fold - thick * 0.5, z)))
        front.append(row_f)
        back.append(row_b)

    for iz in range(nz):
        for ix in range(nx):
            bm.faces.new((front[iz][ix], front[iz][ix + 1], front[iz + 1][ix + 1], front[iz + 1][ix]))
            bm.faces.new((back[iz][ix + 1], back[iz][ix], back[iz + 1][ix], back[iz + 1][ix + 1]))
    for iz in range(nz):
        bm.faces.new((back[iz][0], front[iz][0], front[iz + 1][0], back[iz + 1][0]))
        bm.faces.new((front[iz][nx], back[iz][nx], back[iz + 1][nx], front[iz + 1][nx]))
    for ix in range(nx):
        bm.faces.new((front[0][ix + 1], front[0][ix], back[0][ix], back[0][ix + 1]))
        bm.faces.new((front[nz][ix], front[nz][ix + 1], back[nz][ix + 1], back[nz][ix]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    _link_object(obj, col)


def _build_vanity_and_bath_fixtures(mats: Dict[str, Any], col: Any) -> None:
    """干区悬挂洗手台、真开放格深胡桃木镜柜、自然垂挂毛巾及湿区淋浴花洒软管。"""
    # 1. 悬空浴室柜（X ∈ [1.68, 2.44], Y ∈ [0.02, 0.48]）
    _create_box("Vanity_Cabinet_Body", (1.68, 2.44), (0.02, 0.46), (0.34, 0.78), mats["wood_dark_walnut"], col)
    _create_box("Vanity_Door_Left", (1.70, 2.055), (0.46, 0.482), (0.35, 0.77), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Vanity_Door_Right", (2.065, 2.42), (0.46, 0.482), (0.35, 0.77), mats["cabinet_cream_white"], col, bevel_width=0.002)
    _create_box("Vanity_Gold_Strip_L", (1.96, 1.972), (0.480, 0.486), (0.355, 0.765), mats["metal_gold_trim"], col)
    _create_box("Vanity_Gold_Strip_R", (2.148, 2.160), (0.480, 0.486), (0.355, 0.765), mats["metal_gold_trim"], col)
    _create_box("Vanity_Handle_L", (2.01, 2.03), (0.482, 0.502), (0.58, 0.65), mats["metal_dark_frame"], col)
    _create_box("Vanity_Handle_R", (2.09, 2.11), (0.482, 0.502), (0.58, 0.65), mats["metal_dark_frame"], col)

    # 一体陶瓷台盆 + 龙头 + 粉色洗衣液瓶
    _create_box("Vanity_Basin_Floor", (1.67, 2.45), (0.01, 0.49), (0.76, 0.78), mats["ceramic_white"], col)
    _create_box("Vanity_Basin_Rim_L", (1.67, 1.80), (0.01, 0.49), (0.78, 0.83), mats["ceramic_white"], col, bevel_width=0.004)
    _create_box("Vanity_Basin_Rim_R", (2.32, 2.45), (0.01, 0.49), (0.78, 0.83), mats["ceramic_white"], col, bevel_width=0.004)
    _create_box("Vanity_Basin_Rim_B", (1.80, 2.32), (0.01, 0.12), (0.78, 0.86), mats["ceramic_white"], col, bevel_width=0.004)
    _create_box("Vanity_Basin_Rim_F", (1.80, 2.32), (0.41, 0.49), (0.78, 0.83), mats["ceramic_white"], col, bevel_width=0.004)
    _create_cylinder("Vanity_Faucet_Body", 0.017, 0.13, (2.06, 0.09, 0.90), mats["metal_chrome"], col, segments=16)
    _create_cylinder("Vanity_Faucet_Spout", 0.011, 0.11, (2.06, 0.14, 0.94), mats["metal_chrome"], col, rot_xyz_deg=(75.0, 0.0, 0.0), segments=16)
    _create_box("Vanity_Pink_Detergent", (1.72, 1.83), (0.16, 0.25), (0.83, 1.00), mats["bottle_pink"], col, bevel_width=0.016)
    _create_cylinder("Vanity_Pink_Detergent_Cap", 0.016, 0.025, (1.775, 0.205, 1.012), mats["bottle_pink"], col, segments=12)

    # 镜柜（深胡桃木框：主镜面 + 真正镂空三层开放置物格，IMG20261227133523）
    _create_box("Vanity_Mirror_Main_Box", (1.92, 2.44), (0.01, 0.12), (1.18, 1.88), mats["wood_dark_walnut"], col)
    _create_box("Vanity_Mirror_Glass", (1.945, 2.415), (0.118, 0.128), (1.21, 1.85), mats["mirror_glass"], col)
    # 开放置物格背板、左侧板、中隔板与四块横层板（空心可见内部摆件！）
    _create_box("Vanity_Rack_Back", (1.68, 1.92), (0.01, 0.03), (1.18, 1.88), mats["wood_dark_walnut"], col)
    _create_box("Vanity_Rack_Side_L", (1.68, 1.70), (0.01, 0.15), (1.18, 1.88), mats["wood_dark_walnut"], col)
    _create_box("Vanity_Rack_Side_R", (1.90, 1.92), (0.01, 0.15), (1.18, 1.88), mats["wood_dark_walnut"], col)
    for sz_idx, sz in enumerate((1.18, 1.41, 1.64, 1.86)):
        _create_box(f"Vanity_Shelf_{sz_idx}", (1.68, 1.92), (0.01, 0.15), (sz, sz + 0.018), mats["wood_dark_walnut"], col)
    _create_cylinder("Vanity_Cup", 0.032, 0.085, (1.82, 0.09, 1.70), mats["bottle_green_pack"], col, segments=14)
    _create_box("Vanity_Toothpaste", (1.73, 1.86), (0.07, 0.11), (1.43, 1.46), mats["plastic_blue"], col, bevel_width=0.005)
    _create_cylinder("Vanity_Lotion_Bottle", 0.025, 0.12, (1.76, 0.09, 1.26), mats["plastic_white_appliance"], col, segments=14)

    # 镜下不锈钢毛巾杆 + 自然垂挂折布明黄色毛巾
    _create_cylinder("Vanity_Towel_Bar", 0.007, 0.46, (2.17, 0.16, 1.19), mats["metal_stainless"], col, rot_xyz_deg=(0.0, 90.0, 0.0), segments=12)
    _build_draped_hand_towel("Vanity_Yellow_Towel", 2.22, 0.165, 1.195, mats["towel_mustard_yellow"], col)

    # 2. 湿区淋浴花洒、弯曲不锈钢软管与墙角置物架（IMG20261227133553）
    _create_cylinder("Shower_Mixer_Body", 0.022, 0.16, (0.06, 0.42, 1.02), mats["metal_chrome"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=16)
    _create_cylinder("Shower_Head_Disc", 0.055, 0.022, (0.55, 0.10, 1.78), mats["metal_chrome"], col, rot_xyz_deg=(65.0, 0.0, 0.0), segments=18)
    _create_cylinder("Shower_Head_Handle", 0.011, 0.16, (0.55, 0.06, 1.69), mats["metal_chrome"], col, rot_xyz_deg=(20.0, 0.0, 0.0), segments=12)
    hose_pts = [
        (0.08, 0.42, 1.00),
        (0.14, 0.34, 0.82),
        (0.26, 0.22, 0.72),
        (0.42, 0.14, 0.86),
        (0.52, 0.08, 1.22),
        (0.55, 0.06, 1.61),
    ]
    _create_tube_path("Shower_Hose", hose_pts, radius=0.0065, mat=mats["metal_stainless"], collection=col, segments=10)
    _create_box("Shower_Corner_Caddy", (0.02, 0.24), (0.02, 0.24), (1.42, 1.46), mats["metal_dark_frame"], col)


def _build_fixed_wall_units(mats: Dict[str, Any], col: Any) -> None:
    """内置白色定制衣柜、西墙壁挂空调、洗衣区 TCL 壁挂电热水器及窗外城市楼景。"""
    # 1. 卧室东墙内置白色定制大衣柜
    _create_box("BuiltIn_Wardrobe_Body", (2.60, 3.19), (3.96, 5.26), (0.00, 2.48), mats["cabinet_cream_white"], col)
    _create_box("BuiltIn_Wardrobe_Door_S", (2.575, 2.60), (3.965, 4.605), (0.02, 2.46), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("BuiltIn_Wardrobe_Door_N", (2.575, 2.60), (4.615, 5.255), (0.02, 2.46), mats["cabinet_cream_white"], col, bevel_width=0.003)
    _create_box("BuiltIn_Wardrobe_Wood_Handle", (2.552, 2.578), (3.99, 4.022), (1.02, 1.18), mats["wood_warm_oak"], col, bevel_width=0.005)
    _create_box("BuiltIn_Wardrobe_Wood_Handle_2", (2.552, 2.578), (5.20, 5.232), (1.02, 1.18), mats["wood_warm_oak"], col, bevel_width=0.005)

    # 2. 西墙壁挂分体空调（柔和弧面外壳 + 电源线环 + 导风口）
    _create_box("Wall_AC_Unit_Body", (0.005, 0.22), (6.62, 7.46), (2.22, 2.52), mats["plastic_white_appliance"], col, bevel_width=0.022)
    _create_box("Wall_AC_Vent_Slot", (0.16, 0.224), (6.68, 7.40), (2.235, 2.258), mats["metal_dark_frame"], col)
    _create_box("Wall_AC_Energy_Label", (0.219, 0.223), (6.70, 6.75), (2.40, 2.48), mats["plastic_blue"], col)
    _create_box("Wall_AC_Outlet", (0.00, 0.015), (7.32, 7.41), (2.06, 2.15), mats["plastic_white_appliance"], col, bevel_width=0.002)
    _create_tube_path(
        "Wall_AC_Cord",
        [(0.04, 7.28, 2.22), (0.03, 7.28, 2.06), (0.03, 7.34, 2.02), (0.02, 7.36, 2.10)],
        radius=0.0045,
        mat=mats["plastic_white_appliance"],
        collection=col,
        segments=8,
    )

    # 3. 洗衣区上方 TCL 壁挂圆筒电热水器
    _create_cylinder("TCL_Water_Heater_Tank", 0.21, 0.72, (2.92, 1.16, 2.16), mats["plastic_white_appliance"], col, rot_xyz_deg=(90.0, 0.0, 0.0), segments=28)
    _create_box("TCL_Water_Heater_Display", (2.71, 2.77), (0.94, 1.38), (1.96, 2.06), mats["glass_black_appliance"], col, bevel_width=0.006)
    _create_box("TCL_Water_Heater_LED", (2.705, 2.712), (1.10, 1.22), (1.99, 2.035), mats["display_led_glow"], col)
    _create_cylinder("Heater_Pipe_1", 0.010, 0.26, (2.92, 1.10, 1.84), mats["metal_stainless"], col, segments=12)
    _create_cylinder("Heater_Pipe_2", 0.010, 0.26, (2.92, 1.22, 1.84), mats["metal_stainless"], col, segments=12)
    _create_box("Laundry_Wall_Outlets", (3.185, 3.20), (1.28, 1.46), (1.56, 1.65), mats["plastic_white_appliance"], col, bevel_width=0.002)

    # 4. 床头与窗角插座
    _create_box("Bedside_Outlets", (0.00, 0.015), (7.34, 7.52), (0.64, 0.73), mats["plastic_white_appliance"], col, bevel_width=0.002)
    _create_box("East_Window_Outlets", (3.185, 3.20), (7.28, 7.46), (0.36, 0.45), mats["plastic_white_appliance"], col, bevel_width=0.002)

    # 5. 窗外城市高层住宅楼景（(X, Z) 真实多层窗格）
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
    print(f"[architecture] my_bedroom v2 建筑与硬装构建完成（对象数={len(col.objects)}）")
