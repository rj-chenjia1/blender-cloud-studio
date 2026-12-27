"""建筑结构模块（v2.0）：青石院地、L型粉白墙、西墙木格花窗、门墩、封檐板与双扇旧木门。

统一世界坐标系约定（单位：米，地面 Z = 0）：
- 青石板院地：X ∈ [-4.5, 8.5], Y ∈ [-4.5, 8.5], Z ∈ [-0.12, 0.0]
- 北墙（三段实体门洞）：内面 Y = 2.84, 外面 Y = 3.16, X ∈ [-3.16, 5.2], Z ∈ [0.0, 3.2]
  - 门洞开口：X ∈ [0.4, 2.0], Z ∈ [0.0, 2.35]
- 西墙：内面 X = -2.84, 外面 X = -3.16, Y ∈ [-3.2, 2.84], Z ∈ [0.0, 3.2]
  - 西墙花窗：X = -2.84 内侧, Y ∈ [-0.85, 0.55], Z ∈ [1.15, 2.30]
"""

from __future__ import annotations

import math
from typing import Any, Dict, Tuple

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
) -> Any:
    """按精确边界框生成网格对象，避免浮点偏移和穿模。"""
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
    _assign_material(obj, mat)
    if bevel_width > 0.0:
        set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _create_tile_mesh(name: str, length: float, radius: float, segments: int = 8) -> Any:
    """生成单根半圆筒黛瓦共享 Mesh（沿 Y 轴延伸）。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    half_len = length * 0.5

    front_verts = []
    back_verts = []
    for i in range(segments + 1):
        ang = math.pi * (i / segments)
        px = math.cos(ang) * radius
        pz = math.sin(ang) * radius
        front_verts.append(bm.verts.new((px, -half_len, pz)))
        back_verts.append(bm.verts.new((px, half_len, pz)))

    for i in range(segments):
        bm.faces.new((front_verts[i], front_verts[i + 1], back_verts[i + 1], back_verts[i]))

    bm.faces.new(front_verts)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()
    return mesh


def _build_eave_north(mats: Dict[str, Any], collection: Any, tile_mesh: Any) -> None:
    """北墙顶部向院内（-Y）悬挑的黛瓦挑檐、木椽与封檐板。"""
    import bpy
    import mathutils

    slope_deg = 20.0
    slope_rad = math.radians(slope_deg)
    eave_len = 8.48
    eave_depth = 0.96
    eave_center_x = (-3.22 + 5.26) * 0.5
    eave_center_y = 2.80
    eave_center_z = 3.30

    board = _create_box(
        "Eave_North_Board",
        (-eave_len * 0.5, eave_len * 0.5),
        (-eave_depth * 0.5, eave_depth * 0.5),
        (-0.025, 0.025),
        mats["old_wood"],
        collection,
    )
    board.location = (eave_center_x, eave_center_y, eave_center_z)
    board.rotation_euler = (slope_rad, 0.0, 0.0)

    # 檐口封檐木板（收口整齐）
    _create_box(
        "Eave_North_Fascia",
        (-3.22, 5.26),
        (2.31, 2.35),
        (3.07, 3.16),
        mats["old_wood"],
        collection,
    )

    # 屋脊压顶条
    _create_box(
        "Eave_North_Ridge",
        (-3.22, 5.26),
        (3.16, 3.30),
        (3.43, 3.55),
        mats["dark_tile"],
        collection,
        bevel_width=0.015,
    )

    rafter_x = -2.90
    idx = 0
    while rafter_x <= 5.05:
        rafter = _create_box(
            f"Eave_North_Rafter_{idx:02d}",
            (-0.032, 0.032),
            (-eave_depth * 0.52, eave_depth * 0.45),
            (-0.035, 0.0),
            mats["old_wood"],
            collection,
        )
        rafter.location = (rafter_x, eave_center_y, eave_center_z - 0.025)
        rafter.rotation_euler = (slope_rad, 0.0, 0.0)
        rafter_x += 0.36
        idx += 1

    tile_x = -3.14
    t_idx = 0
    while tile_x <= 5.20:
        tile_obj = bpy.data.objects.new(f"Eave_North_Tile_{t_idx:03d}", tile_mesh)
        tile_obj.location = (tile_x, eave_center_y, eave_center_z + 0.028)
        tile_obj.rotation_euler = mathutils.Euler((slope_rad, 0.0, 0.0), "XYZ")
        _assign_material(tile_obj, mats["dark_tile"])
        _link_object(tile_obj, collection)
        tile_x += 0.19
        t_idx += 1


def _build_eave_west(mats: Dict[str, Any], collection: Any, tile_mesh: Any) -> None:
    """西墙顶部向院内（+X）悬挑的黛瓦挑檐、木椽与封檐板。"""
    import bpy
    import mathutils

    slope_deg = 20.0
    slope_rad = math.radians(slope_deg)
    eave_len = 6.10
    eave_depth = 0.96
    eave_center_x = -2.80
    eave_center_y = (-3.24 + 2.86) * 0.5
    eave_center_z = 3.30

    board = _create_box(
        "Eave_West_Board",
        (-eave_len * 0.5, eave_len * 0.5),
        (-eave_depth * 0.5, eave_depth * 0.5),
        (-0.025, 0.025),
        mats["old_wood"],
        collection,
    )
    board.location = (eave_center_x, eave_center_y, eave_center_z)
    board.rotation_euler = (slope_rad, 0.0, math.pi * 0.5)

    # 西墙封檐木板
    _create_box(
        "Eave_West_Fascia",
        (-2.35, -2.31),
        (-3.24, 2.35),
        (3.07, 3.16),
        mats["old_wood"],
        collection,
    )

    _create_box(
        "Eave_West_Ridge",
        (-3.30, -3.16),
        (-3.24, 3.30),
        (3.43, 3.55),
        mats["dark_tile"],
        collection,
        bevel_width=0.015,
    )

    rafter_y = -3.00
    idx = 0
    while rafter_y <= 2.65:
        rafter = _create_box(
            f"Eave_West_Rafter_{idx:02d}",
            (-0.032, 0.032),
            (-eave_depth * 0.52, eave_depth * 0.45),
            (-0.035, 0.0),
            mats["old_wood"],
            collection,
        )
        rafter.location = (eave_center_x, rafter_y, eave_center_z - 0.025)
        rafter.rotation_euler = (slope_rad, 0.0, math.pi * 0.5)
        rafter_y += 0.36
        idx += 1

    tile_y = -3.16
    t_idx = 0
    while tile_y <= 2.75:
        tile_obj = bpy.data.objects.new(f"Eave_West_Tile_{t_idx:03d}", tile_mesh)
        tile_obj.location = (eave_center_x, tile_y, eave_center_z + 0.028)
        tile_obj.rotation_euler = mathutils.Euler((slope_rad, 0.0, math.pi * 0.5), "XYZ")
        _assign_material(tile_obj, mats["dark_tile"])
        _link_object(tile_obj, collection)
        tile_y += 0.19
        t_idx += 1


def _build_west_lattice_window(mats: Dict[str, Any], collection: Any) -> None:
    """西墙内侧中式木格花窗（X=-2.84, Y ∈ [-0.85, 0.55], Z ∈ [1.15, 2.30]）。"""
    y0, y1 = -0.85, 0.55
    z0, z1 = 1.15, 2.30
    frame_t = 0.065

    # 深暗窗洞背板
    _create_box(
        "West_Lattice_Window_Back",
        (-2.84, -2.815),
        (y0 + frame_t, y1 - frame_t),
        (z0 + frame_t, z1 - frame_t),
        mats["interior_shadow"],
        collection,
    )
    # 四周深木外框
    _create_box("West_Lattice_Window_Top", (-2.84, -2.74), (y0, y1), (z1 - frame_t, z1), mats["old_wood"], collection, bevel_width=0.005)
    _create_box("West_Lattice_Window_Bottom", (-2.84, -2.72), (y0 - 0.04, y1 + 0.04), (z0, z0 + frame_t), mats["old_wood"], collection, bevel_width=0.006)
    _create_box("West_Lattice_Window_Left", (-2.84, -2.74), (y0, y0 + frame_t), (z0 + frame_t, z1 - frame_t), mats["old_wood"], collection, bevel_width=0.005)
    _create_box("West_Lattice_Window_Right", (-2.84, -2.74), (y1 - frame_t, y1), (z0 + frame_t, z1 - frame_t), mats["old_wood"], collection, bevel_width=0.005)

    # 传统井字窗棂竖格与横格
    inner_y0, inner_y1 = y0 + frame_t, y1 - frame_t
    inner_z0, inner_z1 = z0 + frame_t, z1 - frame_t
    for i in range(1, 5):
        wy = inner_y0 + (inner_y1 - inner_y0) * (i / 5.0)
        _create_box(
            f"West_Lattice_Window_VBar_{i}",
            (-2.805, -2.775),
            (wy - 0.015, wy + 0.015),
            (inner_z0, inner_z1),
            mats["old_wood"],
            collection,
        )
    for j in range(1, 4):
        wz = inner_z0 + (inner_z1 - inner_z0) * (j / 4.0)
        _create_box(
            f"West_Lattice_Window_HBar_{j}",
            (-2.805, -2.775),
            (inner_y0, inner_y1),
            (wz - 0.015, wz + 0.015),
            mats["old_wood"],
            collection,
        )


def _create_door_ring(
    name: str,
    location: Tuple[float, float, float],
    mat: Any,
    parent: Any,
    collection: Any,
) -> Any:
    """制作古铜门环圆环。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    major_r = 0.055
    minor_r = 0.008
    major_seg = 18
    minor_seg = 8

    rings = []
    for i in range(major_seg):
        theta = 2.0 * math.pi * (i / major_seg)
        ct, st = math.cos(theta), math.sin(theta)
        ring = []
        for j in range(minor_seg):
            phi = 2.0 * math.pi * (j / minor_seg)
            cp, sp = math.cos(phi), math.sin(phi)
            x = (major_r + minor_r * cp) * ct
            z = (major_r + minor_r * cp) * st
            y = minor_r * sp
            ring.append(bm.verts.new((x, y, z)))
        rings.append(ring)

    for i in range(major_seg):
        ni = (i + 1) % major_seg
        for j in range(minor_seg):
            nj = (j + 1) % minor_seg
            bm.faces.new((rings[i][j], rings[ni][j], rings[ni][nj], rings[i][nj]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    obj.parent = parent
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _build_door_leaf(
    name: str,
    hinge_pos: Tuple[float, float, float],
    width: float,
    height: float,
    direction: float,
    open_angle_deg: float,
    mats: Dict[str, Any],
    collection: Any,
) -> Any:
    """构建单扇旧木门（含竖向拼板压条、横向穿带与古铜门环）。"""
    import bpy

    pivot = bpy.data.objects.new(name, None)
    pivot.empty_display_type = "PLAIN_AXES"
    pivot.empty_display_size = 0.1
    pivot.location = hinge_pos
    pivot.rotation_euler = (0.0, 0.0, math.radians(open_angle_deg))
    _link_object(pivot, collection)

    x0 = 0.0 if direction > 0 else -width
    x1 = width if direction > 0 else 0.0

    panel = _create_box(
        f"{name}_Panel",
        (x0, x1),
        (-0.025, 0.025),
        (0.0, height),
        mats["old_wood"],
        collection,
        bevel_width=0.004,
    )
    panel.parent = pivot

    plank_count = 4
    plank_w = width / plank_count
    for i in range(1, plank_count):
        px = x0 + plank_w * i
        strip = _create_box(
            f"{name}_Strip_{i}",
            (px - 0.012, px + 0.012),
            (-0.032, -0.024),
            (0.03, height - 0.03),
            mats["old_wood"],
            collection,
        )
        strip.parent = pivot

    for idx, rz in enumerate((0.28, height * 0.50, height - 0.24)):
        rail = _create_box(
            f"{name}_Rail_{idx}",
            (x0 + 0.02, x1 - 0.02),
            (-0.038, -0.022),
            (rz - 0.045, rz + 0.045),
            mats["old_wood"],
            collection,
            bevel_width=0.003,
        )
        rail.parent = pivot

    ring_x = x0 + width * (0.80 if direction > 0 else 0.20)
    plate = _create_box(
        f"{name}_RingPlate",
        (ring_x - 0.04, ring_x + 0.04),
        (-0.035, -0.024),
        (1.06, 1.14),
        mats["dark_bronze"],
        collection,
        bevel_width=0.004,
    )
    plate.parent = pivot
    _create_door_ring(
        f"{name}_Ring",
        (ring_x, -0.042, 1.04),
        mats["dark_bronze"],
        pivot,
        collection,
    )
    return pivot


def _build_old_wood_door(mats: Dict[str, Any], collection: Any) -> None:
    """在北墙门洞 X ∈ [0.4, 2.0], Z ∈ [0.0, 2.35] 中组装完整门框、双扇门、石阶与门墩。"""
    # 门前青石台阶
    _create_box(
        "Door_Step",
        (0.25, 2.15),
        (2.25, 2.84),
        (0.0, 0.12),
        mats["bluestone"],
        collection,
        bevel_width=0.008,
    )
    # 门阶两侧青石门墩（带青苔质感）
    _create_box(
        "Door_Pier_Left",
        (0.16, 0.34),
        (2.25, 2.78),
        (0.0, 0.36),
        mats["moss_stone"],
        collection,
        bevel_width=0.015,
    )
    _create_box(
        "Door_Pier_Right",
        (2.06, 2.24),
        (2.25, 2.78),
        (0.0, 0.36),
        mats["moss_stone"],
        collection,
        bevel_width=0.015,
    )

    # 门洞青石门槛基底
    _create_box(
        "Door_Stone_Threshold",
        (0.40, 2.00),
        (2.84, 3.12),
        (0.0, 0.10),
        mats["bluestone"],
        collection,
        bevel_width=0.006,
    )
    # 粗厚旧木门框
    _create_box("Door_Frame_Left", (0.40, 0.50), (2.83, 3.07), (0.10, 2.35), mats["old_wood"], collection, bevel_width=0.005)
    _create_box("Door_Frame_Right", (1.90, 2.00), (2.83, 3.07), (0.10, 2.35), mats["old_wood"], collection, bevel_width=0.005)
    _create_box("Door_Frame_Top", (0.40, 2.00), (2.82, 3.08), (2.23, 2.35), mats["old_wood"], collection, bevel_width=0.006)
    _create_box("Door_Wood_Threshold", (0.50, 1.90), (2.87, 3.03), (0.10, 0.17), mats["old_wood"], collection, bevel_width=0.004)

    _build_door_leaf(
        "Old_Wood_Door_Left",
        hinge_pos=(0.50, 2.94, 0.17),
        width=0.695,
        height=2.055,
        direction=1.0,
        open_angle_deg=0.0,
        mats=mats,
        collection=collection,
    )
    _build_door_leaf(
        "Old_Wood_Door_Right",
        hinge_pos=(1.90, 2.94, 0.17),
        width=0.695,
        height=2.055,
        direction=-1.0,
        open_angle_deg=18.0,
        mats=mats,
        collection=collection,
    )

    _create_box(
        "Door_Interior_Backdrop",
        (-0.20, 2.60),
        (3.85, 3.98),
        (0.0, 2.75),
        mats["interior_shadow"],
        collection,
    )


def _build_path_stones(mats: Dict[str, Any], collection: Any) -> None:
    """院中通向门阶的错落青石汀步石板，增强地面层次。"""
    stones = [
        ("Courtyard_Path_Stone_01", (0.62, 1.66), (1.38, 1.96), (0.0, 0.022)),
        ("Courtyard_Path_Stone_02", (0.78, 1.88), (0.58, 1.16), (0.0, 0.022)),
        ("Courtyard_Path_Stone_03", (0.68, 1.72), (-0.22, 0.36), (0.0, 0.022)),
    ]
    for name, xr, yr, zr in stones:
        _create_box(name, xr, yr, zr, mats["moss_stone"], collection, bevel_width=0.008)


def build_architecture(mats: Dict[str, Any]) -> None:
    """组装小院全部建筑结构并放入 Architecture 集合。"""
    col = get_or_create_collection("Architecture")

    # 1. 青石板院地
    _create_box("Courtyard_Ground", (-4.5, 8.5), (-4.5, 8.5), (-0.12, 0.0), mats["bluestone"], col)
    _build_path_stones(mats, col)

    # 2. 北墙（三段实体门洞）
    _create_box("Wall_North_Left", (-3.16, 0.40), (2.84, 3.16), (0.0, 3.20), mats["white_wall"], col)
    _create_box("Wall_North_Right", (2.00, 5.20), (2.84, 3.16), (0.0, 3.20), mats["white_wall"], col)
    _create_box("Wall_North_Lintel", (0.40, 2.00), (2.84, 3.16), (2.35, 3.20), mats["white_wall"], col)

    # 3. 西墙
    _create_box("Wall_West", (-3.16, -2.84), (-3.20, 2.84), (0.0, 3.20), mats["white_wall"], col)

    # 4. 墙根青石勒脚
    _create_box("Wall_North_Base_Left", (-2.81, 0.40), (2.81, 2.84), (0.0, 0.45), mats["bluestone"], col)
    _create_box("Wall_North_Base_Right", (2.00, 5.20), (2.81, 2.84), (0.0, 0.45), mats["bluestone"], col)
    _create_box("Wall_West_Base", (-2.84, -2.81), (-3.20, 2.84), (0.0, 0.45), mats["bluestone"], col)

    # 5. 西墙木格花窗
    _build_west_lattice_window(mats, col)

    # 6. 黛瓦挑檐与木椽
    tile_mesh = _create_tile_mesh("Dark_Tile_Mesh", length=0.98, radius=0.072, segments=8)
    _build_eave_north(mats, col, tile_mesh)
    _build_eave_west(mats, col, tile_mesh)

    # 7. 旧木门与石阶
    _build_old_wood_door(mats, col)
