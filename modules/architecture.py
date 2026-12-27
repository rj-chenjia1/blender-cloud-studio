"""建筑结构模块（v2.1）：硬朗凿面青石门墩、阶梯式石台、深暖格花窗与自然错落汀步。"""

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
    rot_z_deg: float = 0.0,
) -> Any:
    """按精确边界框生成网格对象，小倒角保持石材硬朗质感。"""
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
    if abs(rot_z_deg) > 1e-4:
        obj.rotation_euler = (0.0, 0.0, math.radians(rot_z_deg))
    _assign_material(obj, mat)
    if bevel_width > 0.006:
        set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _create_tile_mesh(name: str, length: float, radius: float, segments: int = 8) -> Any:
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
    import bpy
    import mathutils

    slope_rad = math.radians(20.0)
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

    _create_box("Eave_North_Fascia", (-3.22, 5.26), (2.31, 2.35), (3.07, 3.16), mats["old_wood"], collection)
    _create_box("Eave_North_Ridge", (-3.22, 5.26), (3.16, 3.30), (3.43, 3.55), mats["dark_tile"], collection, bevel_width=0.008)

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
    import bpy
    import mathutils

    slope_rad = math.radians(20.0)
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

    _create_box("Eave_West_Fascia", (-2.35, -2.31), (-3.24, 2.35), (3.07, 3.16), mats["old_wood"], collection)
    _create_box("Eave_West_Ridge", (-3.30, -3.16), (-3.24, 3.30), (3.43, 3.55), mats["dark_tile"], collection, bevel_width=0.008)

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
    """西墙木格花窗：外凸青石窗台 + 深木边框 + 暖灰宣纸内衬 + 精细井字棂。"""
    y0, y1 = -0.85, 0.55
    z0, z1 = 1.15, 2.30
    frame_t = 0.068

    # 内衬暖灰宣纸背板（取代死黑背板）
    _create_box(
        "West_Lattice_Window_Paper",
        (-2.84, -2.815),
        (y0 + frame_t, y1 - frame_t),
        (z0 + frame_t, z1 - frame_t),
        mats["window_paper"],
        collection,
    )
    # 外凸青石窗台板
    _create_box(
        "West_Lattice_Window_Sill",
        (-2.84, -2.68),
        (y0 - 0.09, y1 + 0.09),
        (z0 - 0.06, z0 + 0.01),
        mats["moss_stone"],
        collection,
        bevel_width=0.004,
    )
    # 四周深木外框
    _create_box("West_Lattice_Window_Top", (-2.84, -2.72), (y0 - 0.02, y1 + 0.02), (z1 - frame_t, z1), mats["old_wood"], collection, bevel_width=0.003)
    _create_box("West_Lattice_Window_Bottom", (-2.84, -2.73), (y0, y1), (z0, z0 + frame_t), mats["old_wood"], collection, bevel_width=0.003)
    _create_box("West_Lattice_Window_Left", (-2.84, -2.73), (y0, y0 + frame_t), (z0 + frame_t, z1 - frame_t), mats["old_wood"], collection, bevel_width=0.003)
    _create_box("West_Lattice_Window_Right", (-2.84, -2.73), (y1 - frame_t, y1), (z0 + frame_t, z1 - frame_t), mats["old_wood"], collection, bevel_width=0.003)

    inner_y0, inner_y1 = y0 + frame_t, y1 - frame_t
    inner_z0, inner_z1 = z0 + frame_t, z1 - frame_t
    for i in range(1, 5):
        wy = inner_y0 + (inner_y1 - inner_y0) * (i / 5.0)
        _create_box(
            f"West_Lattice_Window_VBar_{i}",
            (-2.812, -2.772),
            (wy - 0.013, wy + 0.013),
            (inner_z0, inner_z1),
            mats["old_wood"],
            collection,
        )
    for j in range(1, 4):
        wz = inner_z0 + (inner_z1 - inner_z0) * (j / 4.0)
        _create_box(
            f"West_Lattice_Window_HBar_{j}",
            (-2.812, -2.772),
            (inner_y0, inner_y1),
            (wz - 0.013, wz + 0.013),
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
            ring.append(bm.verts.new(((major_r + minor_r * cp) * ct, minor_r * sp, (major_r + minor_r * cp) * st)))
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
    import bpy

    pivot = bpy.data.objects.new(name, None)
    pivot.empty_display_type = "PLAIN_AXES"
    pivot.empty_display_size = 0.1
    pivot.location = hinge_pos
    pivot.rotation_euler = (0.0, 0.0, math.radians(open_angle_deg))
    _link_object(pivot, collection)

    x0 = 0.0 if direction > 0 else -width
    x1 = width if direction > 0 else 0.0

    panel = _create_box(f"{name}_Panel", (x0, x1), (-0.025, 0.025), (0.0, height), mats["old_wood"], collection, bevel_width=0.003)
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
        bevel_width=0.003,
    )
    plate.parent = pivot
    _create_door_ring(f"{name}_Ring", (ring_x, -0.042, 1.04), mats["dark_bronze"], pivot, collection)
    return pivot


def _build_stepped_door_pier(name: str, cx: float, mats: Dict[str, Any], collection: Any) -> None:
    """三段阶梯式传统青石门枕墩（取代光滑圆角方块）。"""
    # 底层宽石座
    _create_box(f"{name}_Base", (cx - 0.13, cx + 0.13), (2.22, 2.82), (0.0, 0.11), mats["moss_stone"], collection, bevel_width=0.004)
    # 束腰石身
    _create_box(f"{name}_Body", (cx - 0.10, cx + 0.10), (2.28, 2.80), (0.11, 0.30), mats["moss_stone"], collection, bevel_width=0.004)
    # 顶帽收口
    _create_box(f"{name}_Cap", (cx - 0.12, cx + 0.12), (2.24, 2.82), (0.30, 0.37), mats["moss_stone"], collection, bevel_width=0.004)


def _build_old_wood_door(mats: Dict[str, Any], collection: Any) -> None:
    _create_box("Door_Step", (0.25, 2.15), (2.25, 2.84), (0.0, 0.12), mats["moss_stone"], collection, bevel_width=0.005)
    _build_stepped_door_pier("Door_Pier_Left", 0.23, mats, collection)
    _build_stepped_door_pier("Door_Pier_Right", 2.17, mats, collection)

    _create_box("Door_Stone_Threshold", (0.40, 2.00), (2.84, 3.12), (0.0, 0.10), mats["bluestone"], collection, bevel_width=0.004)
    _create_box("Door_Frame_Left", (0.40, 0.50), (2.83, 3.07), (0.10, 2.35), mats["old_wood"], collection, bevel_width=0.004)
    _create_box("Door_Frame_Right", (1.90, 2.00), (2.83, 3.07), (0.10, 2.35), mats["old_wood"], collection, bevel_width=0.004)
    _create_box("Door_Frame_Top", (0.40, 2.00), (2.82, 3.08), (2.23, 2.35), mats["old_wood"], collection, bevel_width=0.004)
    _create_box("Door_Wood_Threshold", (0.50, 1.90), (2.87, 3.03), (0.10, 0.17), mats["old_wood"], collection, bevel_width=0.003)

    _build_door_leaf("Old_Wood_Door_Left", (0.50, 2.94, 0.17), 0.695, 2.055, 1.0, 0.0, mats, collection)
    _build_door_leaf("Old_Wood_Door_Right", (1.90, 2.94, 0.17), 0.695, 2.055, -1.0, 18.0, mats, collection)
    _create_box("Door_Interior_Backdrop", (-0.20, 2.60), (3.85, 3.98), (0.0, 2.75), mats["interior_shadow"], collection)


def _build_path_stones(mats: Dict[str, Any], collection: Any) -> None:
    """硬朗凿面青石汀步（错落微偏，告别绿色海绵垫观感）。"""
    stones = [
        ("Courtyard_Path_Stone_01", (0.60, 1.72), (1.38, 1.92), (0.0, 0.025), -1.5),
        ("Courtyard_Path_Stone_02", (0.80, 1.84), (0.58, 1.12), (0.0, 0.025), 2.0),
        ("Courtyard_Path_Stone_03", (0.66, 1.74), (-0.24, 0.30), (0.0, 0.025), -1.0),
    ]
    for name, xr, yr, zr, rot_z in stones:
        _create_box(name, xr, yr, zr, mats["moss_stone"], collection, bevel_width=0.004, rot_z_deg=rot_z)


def build_architecture(mats: Dict[str, Any]) -> None:
    """组装小院全部建筑结构并放入 Architecture 集合。"""
    col = get_or_create_collection("Architecture")

    _create_box("Courtyard_Ground", (-4.5, 8.5), (-4.5, 8.5), (-0.12, 0.0), mats["bluestone"], col)
    _build_path_stones(mats, col)

    _create_box("Wall_North_Left", (-3.16, 0.40), (2.84, 3.16), (0.0, 3.20), mats["white_wall"], col)
    _create_box("Wall_North_Right", (2.00, 5.20), (2.84, 3.16), (0.0, 3.20), mats["white_wall"], col)
    _create_box("Wall_North_Lintel", (0.40, 2.00), (2.84, 3.16), (2.35, 3.20), mats["white_wall"], col)
    _create_box("Wall_West", (-3.16, -2.84), (-3.20, 2.84), (0.0, 3.20), mats["white_wall"], col)

    _create_box("Wall_North_Base_Left", (-2.81, 0.40), (2.81, 2.84), (0.0, 0.45), mats["bluestone"], col)
    _create_box("Wall_North_Base_Right", (2.00, 5.20), (2.81, 2.84), (0.0, 0.45), mats["bluestone"], col)
    _create_box("Wall_West_Base", (-2.84, -2.81), (-3.20, 2.84), (0.0, 0.45), mats["bluestone"], col)

    _build_west_lattice_window(mats, col)

    tile_mesh = _create_tile_mesh("Dark_Tile_Mesh", length=0.98, radius=0.072, segments=8)
    _build_eave_north(mats, col, tile_mesh)
    _build_eave_west(mats, col, tile_mesh)

    _build_old_wood_door(mats, col)
