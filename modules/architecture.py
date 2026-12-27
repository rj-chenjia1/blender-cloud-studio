"""手办棚拍无影背景与圆盘展台模块（bunny_figure，地面 Z = 0）。"""

from __future__ import annotations

import math
from typing import Any, Dict

from modules.scene_utils import clear_collection, get_or_create_collection, set_smooth_shading


def _build_infinity_cyclorama(mat: Any, col: Any) -> Any:
    """构建环形柔和曲面无影摄影棚（底部 Z=-0.014，展台顶面严格位于 Z=0.00）。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new("Studio_Cyclorama_Mesh")
    bm = bmesh.new()

    # 360° 碗状无影棚（前后左右任意机位皆有干净柔和渐变背景，不穿帮）
    n_ang = 64
    profile_pts = [
        (0.00, -0.014),
        (0.25, -0.014),
        (0.55, -0.014),
        (0.85, -0.014),
        (1.05, 0.015),
        (1.22, 0.110),
        (1.34, 0.280),
        (1.40, 0.520),
        (1.42, 0.900),
        (1.42, 1.350),
    ]

    rings = []
    center_v = bm.verts.new((0.0, 0.0, profile_pts[0][1]))
    for r, z in profile_pts[1:]:
        ring = []
        for i in range(n_ang):
            ang = 2.0 * math.pi * (i / n_ang)
            ring.append(bm.verts.new((r * math.cos(ang), r * math.sin(ang), z)))
        rings.append(ring)

    # 中心扇面
    for i in range(n_ang):
        ni = (i + 1) % n_ang
        bm.faces.new((center_v, rings[0][i], rings[0][ni]))

    for ri in range(len(rings) - 1):
        for i in range(n_ang):
            ni = (i + 1) % n_ang
            bm.faces.new((rings[ri][i], rings[ri + 1][i], rings[ri + 1][ni], rings[ri][ni]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Studio_Cyclorama", mesh)
    obj.data.materials.append(mat)
    set_smooth_shading(obj, True)
    col.objects.link(obj)
    return obj


def _build_display_plinth(mats: Dict[str, Any], col: Any) -> Any:
    """精致带粉色微倒角饰边的手办圆形展示台（顶面 Z = 0.000，底部 Z = -0.014）。"""
    import bmesh
    import bpy
    import mathutils

    mesh = bpy.data.meshes.new("Studio_Turntable_Plinth_Mesh")
    bm = bmesh.new()

    # 主展台圆盘（Z ∈ [-0.014, 0.000]，半径 0.125m）
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=72,
        radius1=0.130,
        radius2=0.124,
        depth=0.014,
        matrix=mathutils.Matrix.Translation((0.0, 0.0, -0.007)),
    )
    for f in bm.faces:
        f.material_index = 0

    # 细粉色装饰腰环
    before = set(bm.faces)
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=72,
        radius1=0.1295,
        radius2=0.1285,
        depth=0.0022,
        matrix=mathutils.Matrix.Translation((0.0, 0.0, -0.003)),
    )
    for f in bm.faces:
        if f not in before:
            f.material_index = 1

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Studio_Turntable_Plinth", mesh)
    obj.data.materials.append(mats["turntable_plinth"])
    obj.data.materials.append(mats["turntable_rim"])
    set_smooth_shading(obj, True)
    col.objects.link(obj)
    return obj


def build_architecture(mats: Dict[str, Any]) -> None:
    """构建手办摄影棚与展示圆台。"""
    clear_collection("Architecture")
    col = get_or_create_collection("Architecture")
    _build_infinity_cyclorama(mats["studio_cyclorama"], col)
    _build_display_plinth(mats, col)
    print(f"[architecture] bunny_figure 棚拍影棚构建完成（对象数={len(col.objects)}）")
