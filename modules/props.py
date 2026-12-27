"""手办主角加载与展示模块（bunny_figure）：自动加载 Hunyuan3D-2mv 生成的 figure_bunny.glb 并精准落地归一化。"""

from __future__ import annotations

from typing import Any, Dict, List

from modules.assets_manager import import_external_asset, list_project_assets
from modules.materials import enhance_imported_pvc_materials
from modules.scene_utils import clear_collection, get_drive_paths, get_or_create_collection, load_config, set_smooth_shading


def _normalize_imported_objects(objs: List[Any], target_height: float = 0.23) -> None:
    """将导入的手办网格组按世界包围盒统一缩放到 target_height，且底面中心严格对齐 (0, 0, 0)。"""
    import bpy
    import mathutils

    bpy.context.view_layer.update()
    mesh_objs = [o for o in objs if o.type == "MESH"]
    if not mesh_objs:
        return

    xs, ys, zs = [], [], []
    for obj in mesh_objs:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ mathutils.Vector(corner)
            xs.append(wc.x)
            ys.append(wc.y)
            zs.append(wc.z)

    height = max(zs) - min(zs)
    if height < 1e-6:
        return

    scale_f = target_height / height
    cx = (min(xs) + max(xs)) * 0.5
    cy = (min(ys) + max(ys)) * 0.5
    min_z = min(zs)

    roots = [o for o in objs if o.parent is None]
    for r in roots:
        r.scale = (r.scale.x * scale_f, r.scale.y * scale_f, r.scale.z * scale_f)
    bpy.context.view_layer.update()

    # 缩放后重新测量并精确归零落地
    xs2, ys2, zs2 = [], [], []
    for obj in mesh_objs:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ mathutils.Vector(corner)
            xs2.append(wc.x)
            ys2.append(wc.y)
            zs2.append(wc.z)
    dx = -(min(xs2) + max(xs2)) * 0.5
    dy = -(min(ys2) + max(ys2)) * 0.5
    dz = -min(zs2)
    for r in roots:
        r.location = (r.location.x + dx, r.location.y + dy, r.location.z + dz)

    for obj in mesh_objs:
        set_smooth_shading(obj, True)
    bpy.context.view_layer.update()
    print(f"[props] 手办已归一化落地: height={target_height:.3f}m, shift=({dx:.4f}, {dy:.4f}, {dz:.4f}), orig_center=({cx:.4f}, {cy:.4f}, {min_z:.4f})")


def _build_fallback_placeholder(mats: Dict[str, Any], col: Any) -> None:
    """当 assets/ 中尚无 figure_bunny.glb 时的安全占位几何。"""
    import bmesh
    import bpy
    import mathutils

    mesh = bpy.data.meshes.new("Prop_Figure_Placeholder_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=48,
        radius1=0.055,
        radius2=0.055,
        depth=0.012,
        matrix=mathutils.Matrix.Translation((0.0, 0.0, 0.006)),
    )
    bmesh.ops.create_icosphere(
        bm,
        subdivisions=3,
        radius=0.045,
        matrix=mathutils.Matrix.Translation((0.0, 0.0, 0.12)) @ mathutils.Matrix.Diagonal((0.8, 0.7, 2.2, 1.0)),
    )
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Prop_Figure_Placeholder", mesh)
    obj.data.materials.append(mats["fallback_pvc_pink"])
    set_smooth_shading(obj, True)
    col.objects.link(obj)


def build_props(mats: Dict[str, Any]) -> None:
    """从 projects/bunny_figure/assets/ 加载 figure_bunny.glb 并精修 PVC 材质。"""
    clear_collection("Props")
    col = get_or_create_collection("Props")

    cfg = load_config()
    paths = get_drive_paths(cfg)
    assets = list_project_assets(paths["project_assets"])
    models = assets.get("models") or []

    # 优先选择 figure_bunny.glb（带 2K 贴图），其次任意非白模 .glb
    preferred = None
    for m in models:
        if m.name.lower() == "figure_bunny.glb":
            preferred = m
            break
    if preferred is None:
        for m in models:
            if "white" not in m.stem.lower():
                preferred = m
                break
    if preferred is None and models:
        preferred = models[0]

    if preferred is None:
        print("[props] 警告: projects/bunny_figure/assets/ 中未找到 .glb 手办文件，已创建占位模型")
        _build_fallback_placeholder(mats, col)
        return

    imported = import_external_asset(
        preferred,
        collection=col,
        location=(0.0, 0.0, 0.0),
        rotation_deg=(0.0, 0.0, 0.0),
        scale=(1.0, 1.0, 1.0),
        name_prefix="Prop_BunnyFigure",
    )
    _normalize_imported_objects(imported, target_height=0.23)
    enhance_imported_pvc_materials(imported)
    print(f"[props] bunny_figure 主角模型就绪: {preferred.name}（对象数={len(col.objects)}）")
