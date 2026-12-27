"""道具摆件模块（v2.1）：修长古陶水缸、中空青石花池翠竹、枯叶碎石与杂草自然细节。"""

from __future__ import annotations

import math
import random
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
    bevel_width: float = 0.004,
) -> Any:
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
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel_width, segments=2, affect="EDGES", clamp_overlap=True)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = (cx, cy, cz)
    _assign_material(obj, mat)
    return _link_object(obj, collection)


def _create_lathe_vessel(
    name: str,
    profile: List[Tuple[float, float]],
    segments: int,
    location: Tuple[float, float, float],
    mat: Any,
    collection: Any,
) -> Any:
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    rings: List[List[Any]] = []
    for radius, z_val in profile:
        ring = []
        for i in range(segments):
            ang = 2.0 * math.pi * (i / segments)
            ring.append(bm.verts.new((math.cos(ang) * radius, math.sin(ang) * radius, z_val)))
        rings.append(ring)
    for r_idx in range(len(rings) - 1):
        curr_r = rings[r_idx]
        next_r = rings[r_idx + 1]
        for i in range(segments):
            ni = (i + 1) % segments
            bm.faces.new((curr_r[i], curr_r[ni], next_r[ni], next_r[i]))
    bm.faces.new(list(reversed(rings[0])))
    bm.faces.new(rings[-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _create_water_disc(
    name: str,
    radius: float,
    location: Tuple[float, float, float],
    mat: Any,
    collection: Any,
    segments: int = 32,
) -> Any:
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    verts = [bm.verts.new((math.cos(2.0 * math.pi * i / segments) * radius, math.sin(2.0 * math.pi * i / segments) * radius, 0.0)) for i in range(segments)]
    bm.faces.new(verts)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _create_stone_pad(
    name: str,
    size: Tuple[float, float, float],
    location: Tuple[float, float, float],
    rot_z_deg: float,
    mat: Any,
    collection: Any,
) -> Any:
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= size[0]
        v.co.y *= size[1]
        v.co.z *= size[2]
    bmesh.ops.bevel(bm, geom=list(bm.edges), offset=0.004, segments=2, affect="EDGES", clamp_overlap=True)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    obj.rotation_euler = (0.0, 0.0, math.radians(rot_z_deg))
    _assign_material(obj, mat)
    return _link_object(obj, collection)


def _build_wood_ladle(jar_x: float, jar_y: float, mats: Dict[str, Any], collection: Any) -> None:
    import bmesh
    import bpy
    import mathutils

    mesh = bpy.data.meshes.new("Jar_Wood_Ladle")
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=14,
        radius1=0.058,
        radius2=0.080,
        depth=0.062,
        matrix=mathutils.Matrix.Translation((0.0, 0.0, 0.0)),
    )
    handle_mat = mathutils.Matrix.Translation((0.19, 0.0, 0.02)) @ mathutils.Matrix.Rotation(math.radians(82.0), 4, "Y")
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=8,
        radius1=0.011,
        radius2=0.009,
        depth=0.36,
        matrix=handle_mat,
    )
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Jar_Wood_Ladle", mesh)
    obj.location = (jar_x + 0.12, jar_y - 0.09, 0.822)
    obj.rotation_euler = (math.radians(-6.0), math.radians(8.0), math.radians(-30.0))
    _assign_material(obj, mats["old_wood"])
    set_smooth_shading(obj, True)
    _link_object(obj, collection)


def _build_water_jar(mats: Dict[str, Any], collection: Any) -> None:
    """修长古陶水缸：高 0.80m、腹径 0.36m，告别矮胖卡通比例。"""
    jar_x, jar_y = -1.35, 2.15
    for idx in range(3):
        ang = math.radians(idx * 120.0 + 20.0)
        _create_stone_pad(
            f"Jar_Stone_Pad_{idx}",
            (0.14, 0.10, 0.04),
            (jar_x + math.cos(ang) * 0.18, jar_y + math.sin(ang) * 0.18, 0.02),
            idx * 120.0 + 20.0,
            mats["moss_stone"],
            collection,
        )

    jar_profile: List[Tuple[float, float]] = [
        (0.21, 0.04),
        (0.27, 0.16),
        (0.34, 0.34),
        (0.36, 0.50),
        (0.335, 0.64),
        (0.295, 0.73),
        (0.330, 0.78),
        (0.330, 0.80),
        (0.282, 0.80),
        (0.270, 0.72),
        (0.305, 0.58),
        (0.320, 0.40),
        (0.245, 0.16),
        (0.180, 0.09),
    ]
    _create_lathe_vessel("Terracotta_Water_Jar", jar_profile, 36, (jar_x, jar_y, 0.0), mats["terracotta"], collection)
    _create_water_disc("Jar_Water_Surface", 0.285, (jar_x, jar_y, 0.65), mats["still_water"], collection)
    _build_wood_ladle(jar_x, jar_y, mats, collection)


def _build_corner_pot(mats: Dict[str, Any], collection: Any) -> None:
    pot_x, pot_y = -0.04, 2.48
    _create_stone_pad("Corner_Pot_Base", (0.28, 0.28, 0.035), (pot_x, pot_y, 0.0175), 6.0, mats["moss_stone"], collection)
    pot_profile: List[Tuple[float, float]] = [
        (0.095, 0.035),
        (0.128, 0.13),
        (0.148, 0.23),
        (0.158, 0.28),
        (0.158, 0.30),
        (0.132, 0.30),
        (0.120, 0.23),
        (0.090, 0.07),
    ]
    _create_lathe_vessel("Corner_Terracotta_Pot", pot_profile, 28, (pot_x, pot_y, 0.0), mats["terracotta"], collection)


def _build_bamboo_cluster(mats: Dict[str, Any], collection: Any) -> None:
    """中空四边围框青石花池 + 深泥土 + 8 根错落翠竹。"""
    import bmesh
    import bpy
    import mathutils

    bx, by = -2.28, 2.28
    half = 0.40
    wall_t = 0.075
    h = 0.20

    # 四边青石围框（告别实心绿色大枕头）
    _create_box("Bamboo_Planter_Front", (bx - half, bx + half), (by - half, by - half + wall_t), (0.0, h), mats["moss_stone"], collection)
    _create_box("Bamboo_Planter_Back", (bx - half, bx + half), (by + half - wall_t, by + half), (0.0, h), mats["moss_stone"], collection)
    _create_box("Bamboo_Planter_Left", (bx - half, bx - half + wall_t), (by - half + wall_t, by + half - wall_t), (0.0, h), mats["moss_stone"], collection)
    _create_box("Bamboo_Planter_Right", (bx + half - wall_t, bx + half), (by - half + wall_t, by + half - wall_t), (0.0, h), mats["moss_stone"], collection)
    # 池内深色湿泥土
    _create_box("Bamboo_Planter_Soil", (bx - half + wall_t, bx + half - wall_t), (by - half + wall_t, by + half - wall_t), (0.0, 0.145), mats["soil_dark"], collection, bevel_width=0.0)

    rng = random.Random(2026)
    cane_mesh = bpy.data.meshes.new("Bamboo_Cane_Cluster")
    cane_bm = bmesh.new()
    leaf_mesh = bpy.data.meshes.new("Bamboo_Leaf_Cluster")
    leaf_bm = bmesh.new()

    canes = [
        (-0.18, 0.16, 2.85, 0.020, 4.0, -3.0),
        (-0.04, 0.18, 3.00, 0.022, 6.0, 2.0),
        (0.11, 0.12, 2.58, 0.018, 8.0, 6.0),
        (-0.13, -0.05, 2.30, 0.017, -4.0, 5.0),
        (0.06, -0.11, 2.05, 0.016, -2.0, 7.0),
        (-0.20, -0.13, 2.45, 0.018, 3.0, 9.0),
        (0.16, -0.02, 2.20, 0.016, 5.0, 10.0),
        (0.00, 0.03, 2.70, 0.019, 2.0, 4.0),
    ]

    for ox, oy, height, radius, rx_deg, ry_deg in canes:
        base_pos = mathutils.Vector((bx + ox, by + oy, 0.14))
        rot_e = mathutils.Euler((math.radians(rx_deg), math.radians(ry_deg), 0.0), "XYZ").to_matrix()
        seg_count = 6
        seg_h = height / seg_count
        curr_pos = base_pos.copy()

        for s_idx in range(seg_count):
            t_r1 = radius * (1.0 - s_idx * 0.08)
            t_r2 = radius * (1.0 - (s_idx + 1) * 0.08)
            step_vec = rot_e @ mathutils.Vector((0.0, 0.0, seg_h))
            mid = curr_pos + step_vec * 0.5
            mat_seg = mathutils.Matrix.Translation(mid) @ rot_e.to_4x4()
            bmesh.ops.create_cone(
                cane_bm, cap_ends=True, cap_tris=False, segments=10,
                radius1=t_r1, radius2=t_r2, depth=seg_h * 0.96, matrix=mat_seg,
            )
            if s_idx > 0:
                mat_node = mathutils.Matrix.Translation(curr_pos) @ rot_e.to_4x4()
                bmesh.ops.create_cone(
                    cane_bm, cap_ends=True, cap_tris=False, segments=10,
                    radius1=t_r1 * 1.18, radius2=t_r1 * 1.18, depth=0.022, matrix=mat_node,
                )
            curr_pos = curr_pos + step_vec

            if s_idx >= 2:
                for _ in range(rng.randint(6, 9)):
                    yaw = rng.uniform(0.0, math.pi * 2.0)
                    pitch = rng.uniform(0.18, 0.90)
                    leaf_len = rng.uniform(0.14, 0.24)
                    leaf_w = rng.uniform(0.020, 0.032)
                    l_rot = mathutils.Euler((pitch, rng.uniform(-0.3, 0.3), yaw), "XYZ").to_matrix()
                    pts = [
                        mathutils.Vector((0.0, 0.0, 0.0)),
                        mathutils.Vector((leaf_len * 0.38, -leaf_w, 0.01)),
                        mathutils.Vector((leaf_len, 0.0, -0.02)),
                        mathutils.Vector((leaf_len * 0.38, leaf_w, 0.01)),
                    ]
                    leaf_bm.faces.new([leaf_bm.verts.new(curr_pos + l_rot @ p) for p in pts])

    bmesh.ops.recalc_face_normals(cane_bm, faces=cane_bm.faces)
    cane_bm.to_mesh(cane_mesh)
    cane_bm.free()
    cane_obj = bpy.data.objects.new("Courtyard_Bamboo_Canes", cane_mesh)
    _assign_material(cane_obj, mats["bamboo_green"])
    set_smooth_shading(cane_obj, True)
    _link_object(cane_obj, collection)

    bmesh.ops.recalc_face_normals(leaf_bm, faces=leaf_bm.faces)
    leaf_bm.to_mesh(leaf_mesh)
    leaf_bm.free()
    leaf_obj = bpy.data.objects.new("Courtyard_Bamboo_Leaves", leaf_mesh)
    _assign_material(leaf_obj, mats["leaf_green"])
    set_smooth_shading(leaf_obj, True)
    _link_object(leaf_obj, collection)


def _build_ground_details(mats: Dict[str, Any], collection: Any) -> None:
    """自然地面散落细节：枯黄落叶、墙根碎石与石缝杂草，破除光秃样板间感。"""
    import bmesh
    import bpy
    import mathutils

    rng = random.Random(77)

    # 1. 75 片自然卷曲落叶（集中在墙根、门阶两侧、水缸旁与汀步缝）
    leaf_mesh = bpy.data.meshes.new("Courtyard_Fallen_Leaves_Mesh")
    leaf_bm = bmesh.new()
    for _ in range(75):
        zone = rng.random()
        if zone < 0.35:
            lx, ly = rng.uniform(-2.6, 0.1), rng.uniform(1.5, 2.75)
        elif zone < 0.70:
            lx, ly = rng.uniform(-0.2, 2.6), rng.uniform(0.3, 2.2)
        else:
            lx, ly = rng.uniform(-2.7, -1.6), rng.uniform(-0.8, 1.8)
        lz = rng.uniform(0.004, 0.012)
        length = rng.uniform(0.075, 0.135)
        width = rng.uniform(0.028, 0.052)
        rot = mathutils.Euler((rng.uniform(-0.18, 0.18), rng.uniform(-0.18, 0.18), rng.uniform(0.0, math.pi * 2.0)), "XYZ").to_matrix()
        center = mathutils.Vector((lx, ly, lz))
        pts = [
            mathutils.Vector((-length * 0.5, 0.0, 0.008)),
            mathutils.Vector((0.0, -width * 0.5, 0.0)),
            mathutils.Vector((length * 0.5, 0.0, 0.012)),
            mathutils.Vector((0.0, width * 0.5, 0.0)),
        ]
        leaf_bm.faces.new([leaf_bm.verts.new(center + rot @ p) for p in pts])
    bmesh.ops.recalc_face_normals(leaf_bm, faces=leaf_bm.faces)
    leaf_bm.to_mesh(leaf_mesh)
    leaf_bm.free()
    leaves_obj = bpy.data.objects.new("Courtyard_Fallen_Leaves", leaf_mesh)
    _assign_material(leaves_obj, mats["fallen_leaf"])
    _link_object(leaves_obj, collection)

    # 2. 45 颗墙根小碎石/鹅卵石
    peb_mesh = bpy.data.meshes.new("Courtyard_Wall_Pebbles_Mesh")
    peb_bm = bmesh.new()
    for _ in range(45):
        if rng.random() < 0.65:
            px, py = rng.uniform(-2.6, 3.2), rng.uniform(2.55, 2.79)
            if 0.15 < px < 2.28:
                py = rng.uniform(2.05, 2.24)
        else:
            px, py = rng.uniform(-2.79, -2.50), rng.uniform(-1.8, 2.1)
        rx = rng.uniform(0.018, 0.042)
        ry = rng.uniform(0.016, 0.036)
        rz = rng.uniform(0.010, 0.022)
        mat_xform = (
            mathutils.Matrix.Translation((px, py, rz * 0.45))
            @ mathutils.Matrix.Rotation(rng.uniform(0.0, math.pi * 2.0), 4, "Z")
            @ mathutils.Matrix.Diagonal((rx, ry, rz, 1.0))
        )
        bmesh.ops.create_icosphere(peb_bm, subdivisions=1, radius=1.0, matrix=mat_xform)
    peb_bm.to_mesh(peb_mesh)
    peb_bm.free()
    peb_obj = bpy.data.objects.new("Courtyard_Wall_Pebbles", peb_mesh)
    _assign_material(peb_obj, mats["pebble_stone"])
    set_smooth_shading(peb_obj, True)
    _link_object(peb_obj, collection)

    # 3. 5 丛石缝低矮暗绿杂草
    grass_mesh = bpy.data.meshes.new("Courtyard_Corner_Grass_Mesh")
    grass_bm = bmesh.new()
    tufts = [
        (0.08, 2.30),
        (2.34, 2.48),
        (-1.76, 2.42),
        (-1.86, 1.98),
        (-2.68, 0.85),
    ]
    for tx, ty in tufts:
        for _ in range(12):
            ang = rng.uniform(0.0, math.pi * 2.0)
            dist = rng.uniform(0.0, 0.06)
            gx = tx + math.cos(ang) * dist
            gy = ty + math.sin(ang) * dist
            gh = rng.uniform(0.07, 0.17)
            gw = rng.uniform(0.008, 0.014)
            lean = rng.uniform(0.02, 0.07)
            base_v = mathutils.Vector((gx, gy, 0.0))
            side_v = mathutils.Vector((-math.sin(ang) * gw, math.cos(ang) * gw, 0.0))
            tip_v = mathutils.Vector((gx + math.cos(ang) * lean, gy + math.sin(ang) * lean, gh))
            grass_bm.faces.new(
                [grass_bm.verts.new(base_v - side_v), grass_bm.verts.new(base_v + side_v), grass_bm.verts.new(tip_v)]
            )
    bmesh.ops.recalc_face_normals(grass_bm, faces=grass_bm.faces)
    grass_bm.to_mesh(grass_mesh)
    grass_bm.free()
    grass_obj = bpy.data.objects.new("Courtyard_Corner_Grass", grass_mesh)
    _assign_material(grass_obj, mats["grass_blade"])
    _link_object(grass_obj, collection)


def _build_tree_shadow_caster(mats: Dict[str, Any], collection: Any) -> None:
    import bmesh
    import bpy
    import mathutils

    rng = random.Random(42)
    mesh = bpy.data.meshes.new("Tree_Shadow_Caster_Mesh")
    bm = bmesh.new()

    branches = [
        ((3.9, -0.9, 3.0), (1.5, 0.75, 4.4), 0.068),
        ((3.5, -0.4, 3.2), (1.35, 0.25, 4.7), 0.055),
        ((3.1, 0.0, 3.5), (1.95, 1.05, 5.0), 0.045),
        ((2.8, -0.5, 3.6), (1.55, -0.25, 4.8), 0.040),
        ((2.4, 0.2, 3.9), (1.80, 0.85, 5.1), 0.034),
    ]
    for p0, p1, radius in branches:
        v0 = mathutils.Vector(p0)
        v1 = mathutils.Vector(p1)
        diff = v1 - v0
        mid = (v0 + v1) * 0.5
        rot = mathutils.Vector((0.0, 0.0, 1.0)).rotation_difference(diff.normalized()).to_matrix().to_4x4()
        bmesh.ops.create_cone(
            bm, cap_ends=True, cap_tris=False, segments=6,
            radius1=radius, radius2=radius * 0.45, depth=diff.length,
            matrix=mathutils.Matrix.Translation(mid) @ rot,
        )

    for _ in range(110):
        cx = rng.uniform(1.2, 4.1)
        cy = rng.uniform(-0.95, 1.15)
        cz = rng.uniform(3.05, 5.15)
        rx = rng.uniform(0.11, 0.24)
        ry = rng.uniform(0.06, 0.13)
        mat_rot = mathutils.Euler((rng.uniform(-0.7, 0.7), rng.uniform(-0.7, 0.7), rng.uniform(0.0, math.pi * 2.0)), "XYZ").to_matrix()
        center = mathutils.Vector((cx, cy, cz))
        local_pts = [
            mathutils.Vector((-rx, 0.0, 0.0)),
            mathutils.Vector((0.0, -ry, 0.0)),
            mathutils.Vector((rx, 0.0, 0.0)),
            mathutils.Vector((0.0, ry, 0.0)),
        ]
        bm.faces.new([bm.verts.new(center + mat_rot @ pt) for pt in local_pts])

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Tree_Shadow_Caster", mesh)
    _assign_material(obj, mats["old_wood"])
    obj.visible_camera = False
    obj.visible_shadow = True
    _link_object(obj, collection)


def build_props(mats: Dict[str, Any]) -> None:
    """构建并放置所有道具、自然地面细节及阴影遮挡体到 Props 集合。"""
    col = get_or_create_collection("Props")
    _build_water_jar(mats, col)
    _build_corner_pot(mats, col)
    _build_bamboo_cluster(mats, col)
    _build_ground_details(mats, col)
    _build_tree_shadow_caster(mats, col)
