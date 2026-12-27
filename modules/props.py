"""道具摆件模块：陶土水缸、门角小陶盆、以及仅投射阴影的树影遮挡体。"""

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
    """按二维轮廓 (radius, z) 环绕 Z 轴生成壁厚陶器（法线可控、无重顶点）。"""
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

    # 闭合外底与内底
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


def _build_water_jar(mats: Dict[str, Any], collection: Any) -> None:
    """陶土水缸：位于 (-1.35, 2.15, 0.0)，距北墙/西墙/门框均留有安全距离。"""
    jar_x, jar_y = -1.35, 2.15

    # 三块小型青石垫块
    for idx in range(3):
        ang = math.radians(idx * 120.0 + 20.0)
        px = jar_x + math.cos(ang) * 0.19
        py = jar_y + math.sin(ang) * 0.19
        _create_stone_pad(
            f"Jar_Stone_Pad_{idx}",
            (0.14, 0.10, 0.04),
            (px, py, 0.02),
            idx * 120.0 + 20.0,
            mats["bluestone"],
            collection,
        )

    # 鼓腹收口卷沿缸体轮廓（从 Z=0.04 外底绕到内底）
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

    # 缸内平静水面
    _create_water_disc(
        "Jar_Water_Surface",
        radius=0.318,
        location=(jar_x, jar_y, 0.58),
        mat=mats["still_water"],
        collection=collection,
    )


def _build_corner_pot(mats: Dict[str, Any], collection: Any) -> None:
    """门角小陶盆与青石垫石：位于 (0.02, 2.48, 0.0)，丰富门角特写构图。"""
    pot_x, pot_y = 0.02, 2.48
    _create_stone_pad(
        "Corner_Pot_Base",
        (0.28, 0.28, 0.035),
        (pot_x, pot_y, 0.0175),
        8.0,
        mats["bluestone"],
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


def _build_tree_shadow_caster(mats: Dict[str, Any], collection: Any) -> None:
    """树影遮挡体：位于东南斜阳光路中，仅投射斑驳阴影而不对相机可见。"""
    import bmesh
    import bpy
    import mathutils

    rng = random.Random(42)
    mesh = bpy.data.meshes.new("Tree_Shadow_Caster_Mesh")
    bm = bmesh.new()

    # 若干交错枝干（位于 X ∈ [1.4, 4.2], Y ∈ [-0.8, 1.2], Z ∈ [3.2, 5.4]）
    branches = [
        ((3.9, -0.7, 3.3), (1.7, 0.85, 4.7), 0.065),
        ((3.6, -0.3, 3.5), (1.45, 0.35, 4.9), 0.052),
        ((3.2, 0.1, 3.8), (2.05, 1.15, 5.2), 0.045),
        ((2.9, -0.4, 3.9), (1.65, -0.15, 5.05), 0.038),
        ((2.5, 0.3, 4.2), (1.9, 0.95, 5.3), 0.032),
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

    # 散落扁平叶片集群（留出充足空隙，确保影子斑驳自然）
    for _ in range(95):
        cx = rng.uniform(1.4, 4.1)
        cy = rng.uniform(-0.75, 1.15)
        cz = rng.uniform(3.35, 5.35)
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
    # Blender 4.2 标准可见性属性：对相机隐藏，但保留阴影投射
    obj.visible_camera = False
    obj.visible_shadow = True
    _link_object(obj, collection)


def build_props(mats: Dict[str, Any]) -> None:
    """构建并放置所有道具及阴影遮挡体到 Props 集合。"""
    col = get_or_create_collection("Props")
    _build_water_jar(mats, col)
    _build_corner_pot(mats, col)
    _build_tree_shadow_caster(mats, col)
