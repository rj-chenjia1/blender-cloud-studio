"""道具摆件模块（v2.0）：陶土水缸、旧木水瓢、门角小陶盆、墙角翠竹与树影遮挡体。"""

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


def _create_lathe_vessel(
    name: str,
    profile: List[Tuple[float, float]],
    segments: int,
    location: Tuple[float, float, float],
    mat: Any,
    collection: Any,
) -> Any:
    """按二维轮廓 (radius, z) 环绕 Z 轴生成壁厚陶器。"""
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
    verts = []
    for i in range(segments):
        ang = 2.0 * math.pi * (i / segments)
        verts.append(bm.verts.new((math.cos(ang) * radius, math.sin(ang) * radius, 0.0)))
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
    bmesh.ops.bevel(bm, geom=list(bm.edges), offset=0.006, segments=2, affect="EDGES", clamp_overlap=True)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    obj.rotation_euler = (0.0, 0.0, math.radians(rot_z_deg))
    _assign_material(obj, mat)
    set_smooth_shading(obj, True)
    return _link_object(obj, collection)


def _build_wood_ladle(jar_x: float, jar_y: float, mats: Dict[str, Any], collection: Any) -> None:
    """水缸沿口斜架的旧木水瓢，增强生活叙事感。"""
    import bmesh
    import bpy
    import mathutils

    mesh = bpy.data.meshes.new("Jar_Wood_Ladle")
    bm = bmesh.new()

    # 瓢斗（半球碗状）
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=14,
        radius1=0.065,
        radius2=0.088,
        depth=0.065,
        matrix=mathutils.Matrix.Translation((0.0, 0.0, 0.0)),
    )
    # 细长木柄
    handle_mat = mathutils.Matrix.Translation((0.20, 0.0, 0.02)) @ mathutils.Matrix.Rotation(math.radians(82.0), 4, "Y")
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=8,
        radius1=0.012,
        radius2=0.010,
        depth=0.38,
        matrix=handle_mat,
    )
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Jar_Wood_Ladle", mesh)
    obj.location = (jar_x + 0.14, jar_y - 0.10, 0.745)
    obj.rotation_euler = (math.radians(-6.0), math.radians(8.0), math.radians(-32.0))
    _assign_material(obj, mats["old_wood"])
    set_smooth_shading(obj, True)
    _link_object(obj, collection)


def _build_water_jar(mats: Dict[str, Any], collection: Any) -> None:
    """陶土水缸：位于 (-1.35, 2.15, 0.0)。"""
    jar_x, jar_y = -1.35, 2.15

    for idx in range(3):
        ang = math.radians(idx * 120.0 + 20.0)
        px = jar_x + math.cos(ang) * 0.19
        py = jar_y + math.sin(ang) * 0.19
        _create_stone_pad(
            f"Jar_Stone_Pad_{idx}",
            (0.14, 0.10, 0.04),
            (px, py, 0.02),
            idx * 120.0 + 20.0,
            mats["moss_stone"],
            collection,
        )

    jar_profile: List[Tuple[float, float]] = [
        (0.24, 0.04),
        (0.32, 0.14),
        (0.39, 0.30),
        (0.40, 0.44),
        (0.37, 0.56),
        (0.33, 0.65),
        (0.365, 0.70),
        (0.365, 0.72),
        (0.315, 0.72),
        (0.30, 0.64),
        (0.335, 0.52),
        (0.36, 0.36),
        (0.28, 0.14),
        (0.20, 0.08),
    ]
    _create_lathe_vessel(
        "Terracotta_Water_Jar",
        jar_profile,
        segments=36,
        location=(jar_x, jar_y, 0.0),
        mat=mats["terracotta"],
        collection=collection,
    )
    _create_water_disc(
        "Jar_Water_Surface",
        radius=0.318,
        location=(jar_x, jar_y, 0.58),
        mat=mats["still_water"],
        collection=collection,
    )
    _build_wood_ladle(jar_x, jar_y, mats, collection)


def _build_corner_pot(mats: Dict[str, Any], collection: Any) -> None:
    """门角小陶盆与青石垫石：位于 (-0.04, 2.48, 0.0)。"""
    pot_x, pot_y = -0.04, 2.48
    _create_stone_pad(
        "Corner_Pot_Base",
        (0.28, 0.28, 0.035),
        (pot_x, pot_y, 0.0175),
        8.0,
        mats["moss_stone"],
        collection,
    )
    pot_profile: List[Tuple[float, float]] = [
        (0.10, 0.035),
        (0.135, 0.12),
        (0.155, 0.21),
        (0.165, 0.255),
        (0.165, 0.275),
        (0.138, 0.275),
        (0.128, 0.21),
        (0.095, 0.07),
    ]
    _create_lathe_vessel(
        "Corner_Terracotta_Pot",
        pot_profile,
        segments=28,
        location=(pot_x, pot_y, 0.0),
        mat=mats["terracotta"],
        collection=collection,
    )


def _build_bamboo_cluster(mats: Dict[str, Any], collection: Any) -> None:
    """西北墙角翠竹与青石矮花池（中心 (-2.28, 2.28, 0.0)，与水缸和墙体均无穿模）。"""
    import bmesh
    import bpy
    import mathutils

    bx, by = -2.28, 2.28
    # 青石矮花池底座
    _create_stone_pad(
        "Bamboo_Planter_Base",
        (0.76, 0.76, 0.16),
        (bx, by, 0.08),
        0.0,
        mats["moss_stone"],
        collection,
    )

    rng = random.Random(2026)
    cane_mesh = bpy.data.meshes.new("Bamboo_Cane_Cluster")
    cane_bm = bmesh.new()
    leaf_mesh = bpy.data.meshes.new("Bamboo_Leaf_Cluster")
    leaf_bm = bmesh.new()

    canes = [
        (-0.18, 0.16, 2.75, 0.020, 4.0, -3.0),
        (-0.04, 0.18, 2.95, 0.022, 6.0, 2.0),
        (0.10, 0.10, 2.50, 0.018, 8.0, 6.0),
        (-0.12, -0.06, 2.25, 0.017, -4.0, 5.0),
        (0.06, -0.10, 2.05, 0.016, -2.0, 7.0),
        (-0.20, -0.12, 2.40, 0.018, 3.0, 9.0),
    ]

    for ox, oy, height, radius, rx_deg, ry_deg in canes:
        base_pos = mathutils.Vector((bx + ox, by + oy, 0.16))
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
                cane_bm,
                cap_ends=True,
                cap_tris=False,
                segments=10,
                radius1=t_r1,
                radius2=t_r2,
                depth=seg_h * 0.96,
                matrix=mat_seg,
            )
            # 竹节微凸环
            if s_idx > 0:
                mat_node = mathutils.Matrix.Translation(curr_pos) @ rot_e.to_4x4()
                bmesh.ops.create_cone(
                    cane_bm,
                    cap_ends=True,
                    cap_tris=False,
                    segments=10,
                    radius1=t_r1 * 1.18,
                    radius2=t_r1 * 1.18,
                    depth=0.022,
                    matrix=mat_node,
                )
            curr_pos = curr_pos + step_vec

            # 中上部竹节处生成轻盈竹叶
            if s_idx >= 2:
                for _ in range(rng.randint(5, 8)):
                    yaw = rng.uniform(0.0, math.pi * 2.0)
                    pitch = rng.uniform(0.18, 0.85)
                    leaf_len = rng.uniform(0.13, 0.22)
                    leaf_w = rng.uniform(0.020, 0.032)
                    l_rot = mathutils.Euler((pitch, rng.uniform(-0.3, 0.3), yaw), "XYZ").to_matrix()
                    pts = [
                        mathutils.Vector((0.0, 0.0, 0.0)),
                        mathutils.Vector((leaf_len * 0.38, -leaf_w, 0.01)),
                        mathutils.Vector((leaf_len, 0.0, -0.02)),
                        mathutils.Vector((leaf_len * 0.38, leaf_w, 0.01)),
                    ]
                    verts = [leaf_bm.verts.new(curr_pos + l_rot @ p) for p in pts]
                    leaf_bm.faces.new(verts)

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


def _build_tree_shadow_caster(mats: Dict[str, Any], collection: Any) -> None:
    """树影遮挡体：位于东南斜阳光路中，仅投射斑驳阴影而不对相机可见。"""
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
        length = diff.length
        mid = (v0 + v1) * 0.5
        rot = mathutils.Vector((0.0, 0.0, 1.0)).rotation_difference(diff.normalized()).to_matrix().to_4x4()
        mat_xform = mathutils.Matrix.Translation(mid) @ rot
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=6,
            radius1=radius,
            radius2=radius * 0.45,
            depth=length,
            matrix=mat_xform,
        )

    for _ in range(110):
        cx = rng.uniform(1.2, 4.1)
        cy = rng.uniform(-0.95, 1.15)
        cz = rng.uniform(3.05, 5.15)
        rx = rng.uniform(0.11, 0.24)
        ry = rng.uniform(0.06, 0.13)
        euler = mathutils.Euler(
            (rng.uniform(-0.7, 0.7), rng.uniform(-0.7, 0.7), rng.uniform(0.0, math.pi * 2.0)),
            "XYZ",
        )
        mat_rot = euler.to_matrix()
        center = mathutils.Vector((cx, cy, cz))
        local_pts = [
            mathutils.Vector((-rx, 0.0, 0.0)),
            mathutils.Vector((0.0, -ry, 0.0)),
            mathutils.Vector((rx, 0.0, 0.0)),
            mathutils.Vector((0.0, ry, 0.0)),
        ]
        face_verts = [bm.verts.new(center + mat_rot @ pt) for pt in local_pts]
        bm.faces.new(face_verts)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Tree_Shadow_Caster", mesh)
    _assign_material(obj, mats["old_wood"])
    obj.visible_camera = False
    obj.visible_shadow = True
    _link_object(obj, collection)


def build_props(mats: Dict[str, Any]) -> None:
    """构建并放置所有道具及阴影遮挡体到 Props 集合。"""
    col = get_or_create_collection("Props")
    _build_water_jar(mats, col)
    _build_corner_pot(mats, col)
    _build_bamboo_cluster(mats, col)
    _build_tree_shadow_caster(mats, col)
