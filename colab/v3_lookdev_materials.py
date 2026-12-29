"""blender-cloud-studio V3 混合式物理材质精修引擎（Lookdev）。

核心契约：
- 零 PIL 依赖、零强制 PyYAML 依赖（可在 Blender 5.3 内置 Python 中直接运行）。
- 优先检查并加载拆分模型（如 03_generated/bunny_parts_v1.glb），打印全部网格名、面数、UV、贴图与顶点色检测结果；
  若缺失、缺少 UV 或拆分后丢失贴图，自动回退至只读 04_blender/prop_final.glb（绝不修改磁盘源文件）。
- 同时支持两条物理着色路径：
  - Path A（per_part_mesh_binding）：拆件模型保留 UV 与贴图时，按零件名关键字绑定独立物理材质。
  - Path B（single_mesh_hsv_height_masks）：单网格或无拆件命名模型时，构建基于线性 RGB->HSV、亮度与 3D 高度/坐标的
    节点遮罩混合网络，在 Cycles 离线渲染中拉出琥珀透光/皮肤次表面散射/眼神光/布料微织物凹凸/粉色半哑发丝/亚克力底座
    的肉眼级材质层次。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_MATERIAL_LIB_PATH = Path(__file__).resolve().parent / "v3_material_library.yaml"
REQUIRED_SKIN_SSS_SCALE_M = 0.0025


def _noop_log(_msg: str) -> None:
    pass


def _parse_scalar_yaml(val: str) -> Any:
    s = val.strip()
    if s in ("null", "Null", "NULL", "~", ""):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar_yaml(part) for part in inner.split(",")]
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _strip_inline_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line


def load_yaml_standalone(yaml_path: Path) -> Dict[str, Any]:
    """优先使用 PyYAML；若 Blender 内置 Python 未安装 PyYAML，则用纯标准库解析嵌套字典与标量列表。"""
    text = yaml_path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-not-found]

        data = yaml.safe_load(text)
        if isinstance(data, dict):
            return data
    except ImportError:
        pass

    root: Dict[str, Any] = {}
    stack: List[Tuple[int, Any]] = [(-1, root)]
    raw_lines = text.splitlines()
    idx = 0
    while idx < len(raw_lines):
        raw_line = _strip_inline_comment(raw_lines[idx])
        idx += 1
        stripped = raw_line.strip()
        if not stripped:
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        container = stack[-1][1]

        if stripped.startswith("- "):
            item_val = _parse_scalar_yaml(stripped[2:])
            if isinstance(container, list):
                container.append(item_val)
            continue

        if ":" not in stripped:
            continue
        key, rest = stripped.split(":", 1)
        key = key.strip().strip("'\"")
        rest = rest.strip()
        if rest == "":
            next_is_list = False
            for peek_raw in raw_lines[idx:]:
                ps = _strip_inline_comment(peek_raw).strip()
                if not ps:
                    continue
                if ps.startswith("- "):
                    next_is_list = True
                break
            child: Any = [] if next_is_list else {}
            if isinstance(container, dict):
                container[key] = child
                stack.append((indent, child))
        else:
            if isinstance(container, dict):
                container[key] = _parse_scalar_yaml(rest)
    return root


def load_material_library(lib_path: Optional[Path] = None) -> Dict[str, Any]:
    path = Path(lib_path) if lib_path is not None else DEFAULT_MATERIAL_LIB_PATH
    if not path.is_file():
        raise FileNotFoundError(f"未找到 V3 材质库配置: {path}")
    return load_yaml_standalone(path)


def _ensure_node_tree(mat: Any) -> Any:
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        mat.use_nodes = True
        nt = mat.node_tree
    return nt


def _compute_world_bbox(mesh_objs: List[Any]) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    from mathutils import Vector

    gmin = [float("inf"), float("inf"), float("inf")]
    gmax = [float("-inf"), float("-inf"), float("-inf")]
    for obj in mesh_objs:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            for k in range(3):
                if wc[k] < gmin[k]:
                    gmin[k] = float(wc[k])
                if wc[k] > gmax[k]:
                    gmax[k] = float(wc[k])
    return (gmin[0], gmin[1], gmin[2]), (gmax[0], gmax[1], gmax[2])


def _clear_objects_and_orphans(objects: List[Any]) -> None:
    import bpy

    meshes_to_drop = set()
    mats_to_drop = set()
    imgs_to_drop = set()
    for obj in objects:
        if obj.type == "MESH" and obj.data is not None:
            meshes_to_drop.add(obj.data)
            for slot in obj.material_slots:
                if slot.material is not None:
                    mats_to_drop.add(slot.material)
        bpy.data.objects.remove(obj, do_unlink=True)

    for mat in mats_to_drop:
        if mat.users == 0:
            nt = getattr(mat, "node_tree", None)
            if nt is not None:
                for node in nt.nodes:
                    if node.type == "TEX_IMAGE" and node.image is not None:
                        imgs_to_drop.add(node.image)
            bpy.data.materials.remove(mat, do_unlink=True)

    for mesh in meshes_to_drop:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh, do_unlink=True)

    for img in imgs_to_drop:
        if img.users == 0:
            bpy.data.images.remove(img, do_unlink=True)


def _normalize_objects_to_target(mesh_objs: List[Any], target_height_m: float) -> Dict[str, Any]:
    """将导入网格等比缩放至目标高度、X/Y 居中、底面 Z=0 贴地（不修改源文件）。"""
    import bpy
    from mathutils import Vector

    bmin, bmax = _compute_world_bbox(mesh_objs)
    height = max(1e-6, bmax[2] - bmin[2])
    scale_factor = float(target_height_m) / height
    cx = 0.5 * (bmin[0] + bmax[0])
    cy = 0.5 * (bmin[1] + bmax[1])
    min_z = bmin[2]

    needs_norm = (
        abs(height - target_height_m) > 1e-4
        or abs(min_z) > 5e-4
        or abs(cx) > 2e-2
        or abs(cy) > 2e-2
    )
    if needs_norm:
        root_empty = bpy.data.objects.new("V3_FigurineNormRoot", None)
        bpy.context.scene.collection.objects.link(root_empty)
        top_level = [o for o in bpy.context.scene.objects if o.parent is None and o != root_empty]
        for o in top_level:
            if o.type in ("MESH", "EMPTY"):
                o.parent = root_empty
        root_empty.scale = (scale_factor, scale_factor, scale_factor)
        root_empty.location = Vector((-cx * scale_factor, -cy * scale_factor, -min_z * scale_factor))
        bpy.context.view_layer.update()
        after_min, after_max = _compute_world_bbox(mesh_objs)
        return {
            "normalized": True,
            "scale_factor": round(scale_factor, 6),
            "bbox_min": [round(v, 5) for v in after_min],
            "bbox_max": [round(v, 5) for v in after_max],
            "height_m": round(after_max[2] - after_min[2], 5),
        }

    return {
        "normalized": False,
        "scale_factor": 1.0,
        "bbox_min": [round(v, 5) for v in bmin],
        "bbox_max": [round(v, 5) for v in bmax],
        "height_m": round(height, 5),
    }


def _collect_mesh_inspection(mesh_objs: List[Any]) -> Dict[str, Any]:
    parts: List[Dict[str, Any]] = []
    total_faces = 0
    total_tris = 0
    any_uvs = False
    any_textures = False
    any_vcols = False
    from mathutils import Vector

    for obj in mesh_objs:
        mesh = obj.data
        faces = len(mesh.polygons)
        tris = sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)
        total_faces += faces
        total_tris += tris

        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        bmin = [round(min(v[k] for v in corners), 4) for k in range(3)]
        bmax = [round(max(v[k] for v in corners), 4) for k in range(3)]
        uv_layers = [u.name for u in mesh.uv_layers]
        vcols = len(getattr(mesh, "color_attributes", []))
        if uv_layers:
            any_uvs = True
        if vcols > 0:
            any_vcols = True

        mat_records: List[Dict[str, Any]] = []
        mesh_has_tex = False
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None:
                continue
            imgs: List[str] = []
            nt = getattr(mat, "node_tree", None)
            if nt is not None:
                for node in nt.nodes:
                    if node.type == "TEX_IMAGE" and node.image is not None:
                        w, h = int(node.image.size[0]), int(node.image.size[1])
                        imgs.append(f"{node.image.name}({w}x{h})")
                        mesh_has_tex = True
                        any_textures = True
            mat_records.append({"name": mat.name, "images": imgs})

        parts.append(
            {
                "name": obj.name,
                "faces": faces,
                "triangles": tris,
                "bbox_min": bmin,
                "bbox_max": bmax,
                "uv_layers": uv_layers,
                "color_attributes": vcols,
                "has_textures": mesh_has_tex,
                "materials": mat_records,
            }
        )

    gmin, gmax = _compute_world_bbox(mesh_objs)
    return {
        "mesh_count": len(mesh_objs),
        "total_faces": total_faces,
        "total_triangles": total_tris,
        "bbox_min": [round(v, 5) for v in gmin],
        "bbox_max": [round(v, 5) for v in gmax],
        "height_m": round(gmax[2] - gmin[2], 5),
        "has_uvs": any_uvs,
        "has_textures": any_textures,
        "has_vertex_colors": any_vcols,
        "parts": parts,
    }


def _match_part_profile(obj_name: str, mat_lib: Dict[str, Any]) -> Optional[str]:
    lower = obj_name.lower()
    materials_cfg = mat_lib.get("materials", {})
    priority = ("amber_resin", "eye_gloss", "acrylic_base", "pink_hair", "skin_sss", "fabric_matte")
    for profile_name in priority:
        cfg = materials_cfg.get(profile_name, {})
        for kw in cfg.get("keywords", []):
            if str(kw).lower() in lower:
                return profile_name
    return None


def inspect_and_load_figurine(
    project_root: Path,
    target_height_m: float = 0.23,
    parts_rel_path: str = "03_generated/bunny_parts_v1.glb",
    fallback_rel_path: str = "04_blender/prop_final.glb",
    log_fn: Callable[[str], None] = _noop_log,
) -> Tuple[List[Any], Dict[str, Any]]:
    """优先检测并加载拆分 GLB；若缺失/无 UV/无贴图则自动回退加载 04_blender/prop_final.glb。"""
    import bpy

    parts_path = Path(project_root) / parts_rel_path
    fallback_path = Path(project_root) / fallback_rel_path

    parts_report: Dict[str, Any] = {
        "path": parts_rel_path,
        "exists": parts_path.is_file() and parts_path.stat().st_size > 0,
        "used": False,
        "fallback_reason": None,
    }

    if parts_report["exists"]:
        log_fn(f"检测到拆分模型候选: {parts_rel_path} ({parts_path.stat().st_size} bytes)，开始检测...")
        before_objs = set(bpy.context.scene.objects)
        bpy.ops.import_scene.gltf(filepath=str(parts_path))
        new_objs = [o for o in bpy.context.scene.objects if o not in before_objs]
        new_meshes = [o for o in new_objs if o.type == "MESH"]

        if not new_meshes:
            parts_report["fallback_reason"] = "no_mesh_objects"
            log_fn(f"拆分模型未含 MESH，准备回退 {fallback_rel_path}")
            _clear_objects_and_orphans(new_objs)
        else:
            inspection = _collect_mesh_inspection(new_meshes)
            parts_report.update(inspection)
            for p in inspection["parts"]:
                log_fn(
                    f"  [PARTS] {p['name']}: faces={p['faces']}, tris={p['triangles']}, "
                    f"uvs={p['uv_layers']}, vcols={p['color_attributes']}, "
                    f"has_tex={p['has_textures']}, bbox_z=[{p['bbox_min'][2]}, {p['bbox_max'][2]}]"
                )
            if not inspection["has_uvs"]:
                parts_report["fallback_reason"] = "missing_uv_layers"
            elif not inspection["has_textures"]:
                parts_report["fallback_reason"] = "missing_image_textures"
            else:
                parts_report["used"] = True
                norm_info = _normalize_objects_to_target(new_meshes, target_height_m)
                log_fn(
                    f"拆分模型检测通过（保留 UV 与贴图，共 {len(new_meshes)} 件），"
                    f"归一化={norm_info['normalized']} height={norm_info['height_m']}m"
                )
                return new_meshes, {
                    "source_used": parts_rel_path,
                    "source_mode": "parts_glb",
                    "parts_inspection": parts_report,
                    "active_inspection": inspection,
                    "normalization": norm_info,
                }

            log_fn(
                f"拆分模型回退触发: reason={parts_report['fallback_reason']} "
                f"(meshes={inspection['mesh_count']}, tris={inspection['total_triangles']}, "
                f"has_uvs={inspection['has_uvs']}, has_textures={inspection['has_textures']}, "
                f"has_vcols={inspection['has_vertex_colors']}) -> 自动回退至 {fallback_rel_path}"
            )
            _clear_objects_and_orphans(new_objs)
    else:
        parts_report["fallback_reason"] = "file_not_found"
        log_fn(f"未找到拆分模型 {parts_rel_path}，自动回退至 {fallback_rel_path}")

    if not fallback_path.is_file() or fallback_path.stat().st_size == 0:
        raise FileNotFoundError(f"回退模型不存在或为空: {fallback_path}")

    before_objs = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(fallback_path))
    fb_objs = [o for o in bpy.context.scene.objects if o not in before_objs]
    fb_meshes = [o for o in fb_objs if o.type == "MESH"]
    if not fb_meshes:
        raise RuntimeError(f"导入 {fallback_rel_path} 后未检测到 MESH。")

    norm_info = _normalize_objects_to_target(fb_meshes, target_height_m)
    fb_inspection = _collect_mesh_inspection(fb_meshes)
    log_fn(
        f"已载入只读回退模型: {fallback_rel_path} | meshes={fb_inspection['mesh_count']} "
        f"| tris={fb_inspection['total_triangles']} | height={norm_info['height_m']}m "
        f"| bbox_min={norm_info['bbox_min']} | bbox_max={norm_info['bbox_max']}"
    )
    return fb_meshes, {
        "source_used": fallback_rel_path,
        "source_mode": "fallback_prop_final",
        "parts_inspection": parts_report,
        "active_inspection": fb_inspection,
        "normalization": norm_info,
    }


def _new_math(nt: Any, op: str, a: Any = None, b: Any = None, clamp: bool = True, label: str = "") -> Any:
    node = nt.nodes.new("ShaderNodeMath")
    node.operation = op
    node.use_clamp = clamp
    if label:
        node.label = label
    if a is not None:
        if hasattr(a, "node"):
            nt.links.new(a, node.inputs[0])
        else:
            node.inputs[0].default_value = float(a)
    if b is not None:
        if hasattr(b, "node"):
            nt.links.new(b, node.inputs[1])
        else:
            node.inputs[1].default_value = float(b)
    return node.outputs[0]


def _smooth_band(
    nt: Any,
    val_sock: Any,
    lo: float,
    hi: float,
    feather: float,
) -> Any:
    """构建带柔和过渡边的 [lo, hi] 区间遮罩（输出 0..1）。"""
    up = nt.nodes.new("ShaderNodeMapRange")
    up.clamp = True
    up.inputs["From Min"].default_value = lo - feather
    up.inputs["From Max"].default_value = lo + feather
    up.inputs["To Min"].default_value = 0.0
    up.inputs["To Max"].default_value = 1.0
    nt.links.new(val_sock, up.inputs["Value"])

    dn = nt.nodes.new("ShaderNodeMapRange")
    dn.clamp = True
    dn.inputs["From Min"].default_value = hi - feather
    dn.inputs["From Max"].default_value = hi + feather
    dn.inputs["To Min"].default_value = 1.0
    dn.inputs["To Max"].default_value = 0.0
    nt.links.new(val_sock, dn.inputs["Value"])

    return _new_math(nt, "MULTIPLY", up.outputs["Result"], dn.outputs["Result"], clamp=True)


def _smooth_ge(nt: Any, val_sock: Any, threshold: float, feather: float) -> Any:
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = threshold - feather
    mr.inputs["From Max"].default_value = threshold + feather
    mr.inputs["To Min"].default_value = 0.0
    mr.inputs["To Max"].default_value = 1.0
    nt.links.new(val_sock, mr.inputs["Value"])
    return mr.outputs["Result"]


def _smooth_le(nt: Any, val_sock: Any, threshold: float, feather: float) -> Any:
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = threshold - feather
    mr.inputs["From Max"].default_value = threshold + feather
    mr.inputs["To Min"].default_value = 1.0
    mr.inputs["To Max"].default_value = 0.0
    nt.links.new(val_sock, mr.inputs["Value"])
    return mr.outputs["Result"]


def _wrap_hue_pink_mask(nt: Any, h_sock: Any, high_min: float, low_max: float, feather: float = 0.015) -> Any:
    high_m = _smooth_ge(nt, h_sock, high_min, feather)
    low_m = _smooth_le(nt, h_sock, low_max, feather)
    return _new_math(nt, "MAXIMUM", high_m, low_m, clamp=True)


def _blend_scalar(nt: Any, base_val: Any, target_val: Any, mask_sock: Any) -> Any:
    if hasattr(base_val, "node") or hasattr(target_val, "node"):
        m = nt.nodes.new("ShaderNodeMix")
        m.data_type = "FLOAT"
        m.clamp_factor = True
        nt.links.new(mask_sock, m.inputs[0])
        if hasattr(base_val, "node"):
            nt.links.new(base_val, m.inputs[2])
        else:
            m.inputs[2].default_value = float(base_val)
        if hasattr(target_val, "node"):
            nt.links.new(target_val, m.inputs[3])
        else:
            m.inputs[3].default_value = float(target_val)
        return m.outputs[0]
    mix = nt.nodes.new("ShaderNodeMapRange")
    mix.clamp = True
    mix.inputs["From Min"].default_value = 0.0
    mix.inputs["From Max"].default_value = 1.0
    mix.inputs["To Min"].default_value = float(base_val)
    mix.inputs["To Max"].default_value = float(target_val)
    nt.links.new(mask_sock, mix.inputs["Value"])
    return mix.outputs["Result"]


def _blend_rgba_hsv(nt: Any, color_sock: Any, sat_scale: float, val_scale: float, mask_sock: Any) -> Any:
    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = float(sat_scale)
    hsv.inputs["Value"].default_value = float(val_scale)
    nt.links.new(color_sock, hsv.inputs["Color"])

    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MIX"
    mix.clamp_factor = True
    nt.links.new(mask_sock, mix.inputs[0])
    nt.links.new(color_sock, mix.inputs[6])
    nt.links.new(hsv.outputs["Color"], mix.inputs[7])
    return mix.outputs[2]


def _multiply_albedo_scalar(nt: Any, color_sock: Any, scalar_sock: Any, mask_sock: Any) -> Any:
    comb = nt.nodes.new("ShaderNodeCombineColor")
    comb.mode = "RGB"
    nt.links.new(scalar_sock, comb.inputs["Red"])
    nt.links.new(scalar_sock, comb.inputs["Green"])
    nt.links.new(scalar_sock, comb.inputs["Blue"])

    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.clamp_factor = True
    nt.links.new(mask_sock, mix.inputs[0])
    nt.links.new(color_sock, mix.inputs[6])
    nt.links.new(comb.outputs["Color"], mix.inputs[7])
    return mix.outputs[2]


def _set_bsdf_subsurface_method(bsdf: Any, method_name: str) -> None:
    if hasattr(bsdf, "subsurface_method"):
        try:
            bsdf.subsurface_method = str(method_name)
        except Exception:
            pass


def _build_fabric_knit_pattern(nt: Any, coord_sock: Any, fabric_cfg: Dict[str, Any]) -> Tuple[Any, Any, Any]:
    """构建各向同性超细棉绒与微针织肌理（Noise + Voronoi，彻底杜绝粗灯芯绒竖条），返回 (height, roughness, pore_shade)。"""
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = float(fabric_cfg.get("micro_bump_noise_scale", 950.0))
    noise.inputs["Detail"].default_value = 10.0
    noise.inputs["Roughness"].default_value = 0.78
    noise.inputs["Distortion"].default_value = 0.30
    nt.links.new(coord_sock, noise.inputs["Vector"])

    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = float(fabric_cfg.get("micro_bump_voronoi_scale", 1900.0))
    if "Randomness" in vor.inputs:
        vor.inputs["Randomness"].default_value = 0.35
    nt.links.new(coord_sock, vor.inputs["Vector"])

    n_s = _new_math(nt, "MULTIPLY", noise.outputs["Fac"], 0.55, clamp=True)
    v_s = _new_math(nt, "MULTIPLY", vor.outputs["Distance"], 0.45, clamp=True)
    height_sock = _new_math(nt, "ADD", n_s, v_s, clamp=True)

    r_mr = nt.nodes.new("ShaderNodeMapRange")
    r_mr.clamp = True
    r_mr.inputs["From Min"].default_value = 0.15
    r_mr.inputs["From Max"].default_value = 0.85
    r_mr.inputs["To Min"].default_value = float(fabric_cfg.get("roughness_min", 0.86))
    r_mr.inputs["To Max"].default_value = float(fabric_cfg.get("roughness_max", 0.96))
    nt.links.new(height_sock, r_mr.inputs["Value"])

    pore_mix = float(fabric_cfg.get("albedo_pore_mix", 0.045))
    p_mr = nt.nodes.new("ShaderNodeMapRange")
    p_mr.clamp = True
    p_mr.inputs["From Min"].default_value = 0.0
    p_mr.inputs["From Max"].default_value = 1.0
    p_mr.inputs["To Min"].default_value = max(0.5, 1.0 - pore_mix)
    p_mr.inputs["To Max"].default_value = 1.0
    nt.links.new(height_sock, p_mr.inputs["Value"])
    return height_sock, r_mr.outputs["Result"], p_mr.outputs["Result"]


def _build_hair_strand_pattern(nt: Any, coord_sock: Any, hair_cfg: Dict[str, Any]) -> Tuple[Any, Any, Any]:
    """构建沿发流竖向拉伸的高频细密发丝纤维信号，返回 (height, roughness, strand_shade)。"""
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.name = "V3_HairStrandMapping"
    z_stretch = float(hair_cfg.get("strand_z_stretch", 0.12))
    mapping.inputs["Scale"].default_value = (1.0, 1.0, z_stretch)
    nt.links.new(coord_sock, mapping.inputs["Vector"])

    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.bands_direction = "X"
    wave.inputs["Scale"].default_value = float(hair_cfg.get("strand_wave_scale", 520.0))
    wave.inputs["Distortion"].default_value = 4.5
    wave.inputs["Detail"].default_value = 4.0
    nt.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = float(hair_cfg.get("strand_noise_scale", 900.0))
    noise.inputs["Detail"].default_value = 7.0
    noise.inputs["Roughness"].default_value = 0.62
    nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

    w_s = _new_math(nt, "MULTIPLY", wave.outputs["Fac"], 0.55, clamp=True)
    n_s = _new_math(nt, "MULTIPLY", noise.outputs["Fac"], 0.45, clamp=True)
    height_sock = _new_math(nt, "ADD", w_s, n_s, clamp=True)

    r_mr = nt.nodes.new("ShaderNodeMapRange")
    r_mr.clamp = True
    r_mr.inputs["From Min"].default_value = 0.15
    r_mr.inputs["From Max"].default_value = 0.85
    r_mr.inputs["To Min"].default_value = float(hair_cfg.get("roughness_min", 0.34))
    r_mr.inputs["To Max"].default_value = float(hair_cfg.get("roughness_max", 0.48))
    nt.links.new(height_sock, r_mr.inputs["Value"])

    strand_mix = float(hair_cfg.get("albedo_strand_mix", 0.09))
    s_mr = nt.nodes.new("ShaderNodeMapRange")
    s_mr.clamp = True
    s_mr.inputs["From Min"].default_value = 0.0
    s_mr.inputs["From Max"].default_value = 1.0
    s_mr.inputs["To Min"].default_value = max(0.5, 1.0 - strand_mix)
    s_mr.inputs["To Max"].default_value = 1.0
    nt.links.new(height_sock, s_mr.inputs["Value"])
    return height_sock, r_mr.outputs["Result"], s_mr.outputs["Result"]


def _chain_bump_node(
    nt: Any,
    bsdf: Any,
    node_name: str,
    height_sock: Any,
    base_strength: float,
    distance: float,
    mask_sock: Optional[Any],
) -> None:
    bump = nt.nodes.new("ShaderNodeBump")
    bump.name = node_name
    bump.inputs["Distance"].default_value = float(distance)
    if mask_sock is not None:
        strength_sock = _new_math(nt, "MULTIPLY", mask_sock, float(base_strength), clamp=True, label=f"{node_name}Str")
        nt.links.new(strength_sock, bump.inputs["Strength"])
    else:
        bump.inputs["Strength"].default_value = float(base_strength)
    nt.links.new(height_sock, bump.inputs["Height"])

    nor_inp = bsdf.inputs["Normal"]
    if nor_inp.is_linked:
        orig_nor = nor_inp.links[0].from_socket
        nt.links.remove(nor_inp.links[0])
        nt.links.new(orig_nor, bump.inputs["Normal"])
    nt.links.new(bump.outputs["Normal"], nor_inp)


def _build_per_part_material(
    mat: Any,
    profile_name: str,
    mat_lib: Dict[str, Any],
    log_fn: Callable[[str], None],
    coord_obj: Optional[Any] = None,
) -> Dict[str, Any]:
    """Path A：将独立物理材质配置绑定到带 UV 与贴图的拆件材质上。"""
    cfg = mat_lib["materials"][profile_name]
    nt = _ensure_node_tree(mat)
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if bsdf is None or out is None:
        return {"material": mat.name, "profile": profile_name, "applied": False}

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.name = "V3_ObjectTexCoord"
    if coord_obj is not None:
        tc.object = coord_obj
    coord_sock = tc.outputs["Object"]

    bc_inp = bsdf.inputs["Base Color"]
    orig_bc = bc_inp.links[0].from_socket if bc_inp.is_linked else None
    col_out = orig_bc
    if orig_bc is not None:
        nt.links.remove(bc_inp.links[0])
        hsv = nt.nodes.new("ShaderNodeHueSaturation")
        hsv.inputs["Saturation"].default_value = float(cfg.get("albedo_saturation_scale", 1.0))
        hsv.inputs["Value"].default_value = float(cfg.get("albedo_value_scale", 1.0))
        nt.links.new(orig_bc, hsv.inputs["Color"])
        col_out = hsv.outputs["Color"]
        if profile_name == "amber_resin":
            tint = cfg.get("absorption_tint", [0.95, 0.50, 0.08])
            tmix = nt.nodes.new("ShaderNodeMix")
            tmix.data_type = "RGBA"
            tmix.blend_type = "MIX"
            tmix.inputs[0].default_value = float(cfg.get("tint_mix", 0.55))
            nt.links.new(col_out, tmix.inputs[6])
            tmix.inputs[7].default_value = (float(tint[0]), float(tint[1]), float(tint[2]), 1.0)
            col_out = tmix.outputs[2]
        nt.links.new(col_out, bc_inp)

    rough_inp = bsdf.inputs["Roughness"]
    if rough_inp.is_linked:
        nt.links.remove(rough_inp.links[0])
    rough_inp.default_value = float(cfg.get("roughness", 0.50))

    bsdf.inputs["Specular IOR Level"].default_value = float(cfg.get("specular_ior_level", 0.50))
    bsdf.inputs["Coat Weight"].default_value = float(cfg.get("coat_weight", 0.0))
    bsdf.inputs["Coat Roughness"].default_value = float(cfg.get("coat_roughness", 0.30))
    if "coat_ior" in cfg:
        bsdf.inputs["Coat IOR"].default_value = float(cfg["coat_ior"])

    if profile_name == "amber_resin":
        bsdf.inputs["Transmission Weight"].default_value = float(cfg.get("transmission_weight", 0.85))
        bsdf.inputs["IOR"].default_value = float(cfg.get("ior", 1.54))
        tint = cfg.get("absorption_tint", [0.95, 0.50, 0.08])
        vol = nt.nodes.new("ShaderNodeVolumeAbsorption")
        vol.inputs["Color"].default_value = (float(tint[0]), float(tint[1]), float(tint[2]), 1.0)
        vol.inputs["Density"].default_value = float(cfg.get("volume_density", 45.0))
        nt.links.new(vol.outputs["Volume"], out.inputs["Volume"])
    elif profile_name == "skin_sss":
        _set_bsdf_subsurface_method(bsdf, str(cfg.get("subsurface_method", "RANDOM_WALK")))
        bsdf.inputs["Subsurface Weight"].default_value = float(cfg.get("subsurface_weight", 0.14))
        bsdf.inputs["Subsurface Scale"].default_value = float(cfg.get("subsurface_scale", REQUIRED_SKIN_SSS_SCALE_M))
        rad = cfg.get("subsurface_radius", [1.0, 0.42, 0.30])
        bsdf.inputs["Subsurface Radius"].default_value = (float(rad[0]), float(rad[1]), float(rad[2]))
    elif profile_name == "pink_hair":
        _set_bsdf_subsurface_method(bsdf, "RANDOM_WALK")
        bsdf.inputs["Subsurface Weight"].default_value = float(cfg.get("subsurface_weight", 0.07))
        bsdf.inputs["Subsurface Scale"].default_value = float(cfg.get("subsurface_scale", REQUIRED_SKIN_SSS_SCALE_M))
        bsdf.inputs["Anisotropic"].default_value = float(cfg.get("anisotropic", 0.62))
        bsdf.inputs["Anisotropic Rotation"].default_value = float(cfg.get("anisotropic_rotation", 0.25))
        bsdf.inputs["Sheen Weight"].default_value = float(cfg.get("sheen_weight", 0.34))
        bsdf.inputs["Sheen Roughness"].default_value = float(cfg.get("sheen_roughness", 0.48))
        st = cfg.get("sheen_tint", [1.0, 0.86, 0.90])
        bsdf.inputs["Sheen Tint"].default_value = (float(st[0]), float(st[1]), float(st[2]), 1.0)
        sh, sr, ss = _build_hair_strand_pattern(nt, coord_sock, cfg)
        nt.links.new(sr, rough_inp)
        if col_out is not None:
            nt.links.new(_multiply_albedo_scalar(nt, col_out, ss, _new_math(nt, "ADD", 1.0, 0.0)), bc_inp)
        _chain_bump_node(
            nt,
            bsdf,
            "V3_HairStrandBump",
            sh,
            float(cfg.get("strand_bump_strength", 0.24)),
            float(cfg.get("strand_bump_distance", 0.0010)),
            mask_sock=None,
        )
    elif profile_name == "fabric_matte":
        bsdf.inputs["Diffuse Roughness"].default_value = float(cfg.get("diffuse_roughness", 0.85))
        bsdf.inputs["Sheen Weight"].default_value = float(cfg.get("sheen_weight", 0.68))
        bsdf.inputs["Sheen Roughness"].default_value = float(cfg.get("sheen_roughness", 0.52))
        st = cfg.get("sheen_tint", [0.98, 0.96, 0.95])
        bsdf.inputs["Sheen Tint"].default_value = (float(st[0]), float(st[1]), float(st[2]), 1.0)
        fh, fr, fp = _build_fabric_knit_pattern(nt, coord_sock, cfg)
        nt.links.new(fr, rough_inp)
        if col_out is not None:
            nt.links.new(_multiply_albedo_scalar(nt, col_out, fp, _new_math(nt, "ADD", 1.0, 0.0)), bc_inp)
        _chain_bump_node(
            nt,
            bsdf,
            "V3_FabricMicroBump",
            fh,
            float(cfg.get("micro_bump_strength", 0.28)),
            float(cfg.get("micro_bump_distance", 0.0012)),
            mask_sock=None,
        )

    log_fn(f"Path A 绑定 [{mat.name}] -> {profile_name}")
    return {"material": mat.name, "profile": profile_name, "applied": True}


def _build_single_mesh_hybrid_shader(
    mat: Any,
    mat_lib: Dict[str, Any],
    log_fn: Callable[[str], None],
    coord_obj: Optional[Any] = None,
) -> Dict[str, Any]:
    """Path B：单网格材质基于 Object 空间 3D 坐标 + 线性 HSV/亮度构建 6 区去塑料感物理着色器网络。"""
    mats_cfg = mat_lib["materials"]
    amber_cfg = mats_cfg["amber_resin"]
    skin_cfg = mats_cfg["skin_sss"]
    eye_cfg = mats_cfg["eye_gloss"]
    fab_cfg = mats_cfg["fabric_matte"]
    hair_cfg = mats_cfg["pink_hair"]
    base_cfg = mats_cfg["acrylic_base"]

    nt = _ensure_node_tree(mat)
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if bsdf is None or out is None:
        raise RuntimeError(f"材质 {mat.name} 缺少 Principled BSDF 或 Material Output。")

    bc_inp = bsdf.inputs["Base Color"]
    if not bc_inp.is_linked:
        raise RuntimeError(f"材质 {mat.name} Base Color 未连接贴图，无法执行 Path B HSV 遮罩精修。")
    orig_bc = bc_inp.links[0].from_socket
    nt.links.remove(bc_inp.links[0])

    # 线性 RGB -> HSV（Cycles Image Texture sRGB 输出已为线性空间）
    sep_hsv = nt.nodes.new("ShaderNodeSeparateColor")
    sep_hsv.name = "V3_LinearHSV"
    sep_hsv.mode = "HSV"
    nt.links.new(orig_bc, sep_hsv.inputs["Color"])
    h_sock, s_sock, v_sock = sep_hsv.outputs["Red"], sep_hsv.outputs["Green"], sep_hsv.outputs["Blue"]

    # Object 空间坐标（静态时等于归一化世界米制，360° 转台旋转时随网格刚体跟随，严防遮罩/纹路滑动）
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.name = "V3_ObjectTexCoord"
    if coord_obj is not None:
        tc.object = coord_obj
    coord_sock = tc.outputs["Object"]
    sep_xyz = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(coord_sock, sep_xyz.inputs["Vector"])
    x_sock, y_sock, z_sock = sep_xyz.outputs["X"], sep_xyz.outputs["Y"], sep_xyz.outputs["Z"]
    abs_x = _new_math(nt, "ABSOLUTE", x_sock, clamp=False)

    # 1) 白色圆底座（Z <= 0.0112）
    bm = base_cfg["mask"]
    base_mask = _smooth_le(nt, z_sock, float(bm["z_max_m"]), float(bm.get("z_feather_m", 0.0012)))

    # 2) 琥珀发环（高饱和黄橙色 + Z >= 0.14）
    am = amber_cfg["mask"]
    amber_h = _smooth_band(nt, h_sock, float(am["h_min"]), float(am["h_max"]), float(am.get("h_feather", 0.008)))
    amber_s = _smooth_ge(nt, s_sock, float(am["s_min"]), float(am.get("s_feather", 0.05)))
    amber_v = _smooth_ge(nt, v_sock, float(am["v_min"]), float(am.get("v_feather", 0.05)))
    amber_z = _smooth_ge(nt, z_sock, float(am["z_min_m"]), float(am.get("z_feather_m", 0.004)))
    amber_mask = _new_math(
        nt,
        "MULTIPLY",
        _new_math(nt, "MULTIPLY", amber_h, amber_s),
        _new_math(nt, "MULTIPLY", amber_v, amber_z),
        label="V3_MaskAmber",
    )
    not_amber = _new_math(nt, "SUBTRACT", 1.0, amber_mask, clamp=True)
    not_base = _new_math(nt, "SUBTRACT", 1.0, base_mask, clamp=True)

    # 3) 眼睛高光区（面部框内暗瞳孔或高饱和红粉虹膜）
    em = eye_cfg["mask"]
    eye_box = _new_math(
        nt,
        "MULTIPLY",
        _smooth_band(nt, z_sock, float(em["z_min_m"]), float(em["z_max_m"]), 0.0012),
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_le(nt, abs_x, float(em["abs_x_max_m"]), 0.0015),
            _smooth_le(nt, y_sock, float(em["y_max_m"]), 0.0020),
        ),
    )
    eye_dark = _smooth_le(nt, v_sock, float(em["dark_v_max"]), 0.04)
    eye_iris = _new_math(
        nt,
        "MULTIPLY",
        _smooth_ge(nt, s_sock, float(em["iris_s_min"]), 0.05),
        _wrap_hue_pink_mask(nt, h_sock, float(em["iris_h_high_min"]), float(em["iris_h_low_max"]), 0.015),
    )
    eye_mask = _new_math(
        nt,
        "MULTIPLY",
        eye_box,
        _new_math(nt, "MAXIMUM", eye_dark, eye_iris),
        label="V3_MaskEye",
    )
    eye_mask = _new_math(nt, "MULTIPLY", eye_mask, not_amber)
    not_eye = _new_math(nt, "SUBTRACT", 1.0, eye_mask, clamp=True)

    # 4) 皮肤区（大腿/小腿 + 脸颊 + 手部三段并集，剔除琥珀与眼睛）
    lb = skin_cfg["legs_band"]
    skin_legs = _new_math(
        nt,
        "MULTIPLY",
        _smooth_band(nt, z_sock, float(lb["z_min_m"]), float(lb["z_max_m"]), 0.003),
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_band(nt, h_sock, float(lb["h_min"]), float(lb["h_max"]), 0.010),
            _new_math(
                nt,
                "MULTIPLY",
                _smooth_band(nt, s_sock, float(lb["s_min"]), float(lb["s_max"]), 0.04),
                _smooth_ge(nt, v_sock, float(lb["v_min"]), 0.05),
            ),
        ),
    )

    fb = skin_cfg["face_band"]
    skin_face = _new_math(
        nt,
        "MULTIPLY",
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_band(nt, z_sock, float(fb["z_min_m"]), float(fb["z_max_m"]), 0.002),
            _smooth_le(nt, abs_x, float(fb["abs_x_max_m"]), 0.002),
        ),
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_le(nt, y_sock, float(fb["y_max_m"]), 0.0025),
            _new_math(
                nt,
                "MULTIPLY",
                _smooth_band(nt, h_sock, float(fb["h_min"]), float(fb["h_max"]), 0.010),
                _new_math(
                    nt,
                    "MULTIPLY",
                    _smooth_band(nt, s_sock, float(fb["s_min"]), float(fb["s_max"]), 0.04),
                    _smooth_ge(nt, v_sock, float(fb["v_min"]), 0.05),
                ),
            ),
        ),
    )

    hb = skin_cfg["hands_band"]
    skin_hands = _new_math(
        nt,
        "MULTIPLY",
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_band(nt, z_sock, float(hb["z_min_m"]), float(hb["z_max_m"]), 0.002),
            _smooth_le(nt, y_sock, float(hb["y_max_m"]), 0.0025),
        ),
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_band(nt, h_sock, float(hb["h_min"]), float(hb["h_max"]), 0.010),
            _new_math(
                nt,
                "MULTIPLY",
                _smooth_band(nt, s_sock, float(hb["s_min"]), float(hb["s_max"]), 0.04),
                _smooth_ge(nt, v_sock, float(hb["v_min"]), 0.05),
            ),
        ),
    )

    skin_raw = _new_math(nt, "MAXIMUM", skin_legs, _new_math(nt, "MAXIMUM", skin_face, skin_hands))
    skin_mask = _new_math(
        nt,
        "MULTIPLY",
        skin_raw,
        _new_math(nt, "MULTIPLY", _new_math(nt, "MULTIPLY", not_amber, not_eye), not_base),
        label="V3_MaskSkin",
    )

    # 5) 粉色头发遮罩（后脑双马尾 Y>=0.004 或右侧前扫发束 X>=0.032&Y>=-0.016 或额前刘海；
    #    严格排除举高的粉色卫衣袖子与粉色帽檐，使其全部归入纯棉卫衣布料区！）
    hm = hair_cfg["mask"]
    back_twintails = _smooth_ge(nt, y_sock, float(hm.get("back_y_min_m", 0.004)), 0.003)
    right_sweep = _new_math(
        nt,
        "MULTIPLY",
        _smooth_ge(nt, x_sock, float(hm.get("right_sweep_x_min_m", 0.032)), 0.0025),
        _smooth_ge(nt, y_sock, float(hm.get("right_sweep_y_min_m", -0.016)), 0.003),
    )
    front_bangs = _new_math(
        nt,
        "MULTIPLY",
        _smooth_le(nt, abs_x, float(hm.get("bangs_abs_x_max_m", 0.016)), 0.0018),
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_band(nt, z_sock, float(hm.get("bangs_z_min_m", 0.174)), float(hm.get("bangs_z_max_m", 0.197)), 0.002),
            _smooth_le(nt, y_sock, float(hm.get("bangs_y_max_m", 0.006)), 0.003),
        ),
    )
    hair_pos = _new_math(nt, "MAXIMUM", back_twintails, _new_math(nt, "MAXIMUM", right_sweep, front_bangs))
    hair_col = _new_math(
        nt,
        "MULTIPLY",
        _wrap_hue_pink_mask(nt, h_sock, float(hm["h_high_min"]), float(hm["h_low_max"]), 0.018),
        _new_math(
            nt,
            "MULTIPLY",
            _smooth_ge(nt, s_sock, float(hm["s_min"]), 0.05),
            _smooth_ge(nt, v_sock, float(hm["v_min"]), 0.05),
        ),
    )
    hair_mask = _new_math(
        nt,
        "MULTIPLY",
        _new_math(nt, "MULTIPLY", hair_col, hair_pos),
        _new_math(
            nt,
            "MULTIPLY",
            _new_math(nt, "MULTIPLY", not_amber, not_eye),
            _new_math(nt, "MULTIPLY", not_base, _new_math(nt, "SUBTRACT", 1.0, skin_mask)),
        ),
        label="V3_MaskPinkHair",
    )

    # 6) 布料残余区（整件卫衣/粉袖/袜子/包/鞋/帽）：clamp(1 - max(其它遮罩))
    non_fabric = _new_math(
        nt,
        "MAXIMUM",
        _new_math(nt, "MAXIMUM", amber_mask, base_mask),
        _new_math(nt, "MAXIMUM", eye_mask, _new_math(nt, "MAXIMUM", skin_mask, hair_mask)),
    )
    fabric_mask = _new_math(nt, "SUBTRACT", 1.0, non_fabric, clamp=True, label="V3_MaskFabric")

    # 构建 Object 空间多尺度棉绒交叉针织与发丝纤维程序化信号
    fab_h, fab_r, fab_pore = _build_fabric_knit_pattern(nt, coord_sock, fab_cfg)
    hair_h, hair_r, hair_shade = _build_hair_strand_pattern(nt, coord_sock, hair_cfg)

    # Base Color 混合 + 布料针织孔隙与发丝纤维明暗微雕（肉眼破除塑料光滑感）
    col_sock = orig_bc
    col_sock = _blend_rgba_hsv(nt, col_sock, float(fab_cfg.get("albedo_saturation_scale", 1.0)), float(fab_cfg.get("albedo_value_scale", 0.88)), fabric_mask)
    col_sock = _multiply_albedo_scalar(nt, col_sock, fab_pore, fabric_mask)
    col_sock = _blend_rgba_hsv(nt, col_sock, float(hair_cfg.get("albedo_saturation_scale", 1.05)), float(hair_cfg.get("albedo_value_scale", 0.95)), hair_mask)
    col_sock = _multiply_albedo_scalar(nt, col_sock, hair_shade, hair_mask)
    col_sock = _blend_rgba_hsv(nt, col_sock, float(skin_cfg.get("albedo_saturation_scale", 1.02)), float(skin_cfg.get("albedo_value_scale", 0.94)), skin_mask)
    col_sock = _blend_rgba_hsv(nt, col_sock, float(eye_cfg.get("albedo_saturation_scale", 1.08)), float(eye_cfg.get("albedo_value_scale", 0.95)), eye_mask)
    col_sock = _blend_rgba_hsv(nt, col_sock, float(base_cfg.get("albedo_saturation_scale", 0.85)), float(base_cfg.get("albedo_value_scale", 0.84)), base_mask)
    nt.links.new(col_sock, bc_inp)

    # Roughness（动态针织粗糙度 0.84..0.96 叠加发丝粗糙度 0.34..0.48）
    rough_inp = bsdf.inputs["Roughness"]
    if rough_inp.is_linked:
        nt.links.remove(rough_inp.links[0])
    rough_sock: Any = fab_r
    rough_sock = _blend_scalar(nt, rough_sock, hair_r, hair_mask)
    rough_sock = _blend_scalar(nt, rough_sock, float(skin_cfg.get("roughness", 0.46)), skin_mask)
    rough_sock = _blend_scalar(nt, rough_sock, float(base_cfg.get("roughness", 0.22)), base_mask)
    rough_sock = _blend_scalar(nt, rough_sock, float(eye_cfg.get("roughness", 0.08)), eye_mask)
    nt.links.new(rough_sock, rough_inp)

    # Oren-Nayar 漫反射粗糙度（仅布料区开启 0.85，呈现粉感棉绒漫反射）
    if "Diffuse Roughness" in bsdf.inputs:
        diff_r = _new_math(nt, "MULTIPLY", fabric_mask, float(fab_cfg.get("diffuse_roughness", 0.85)), clamp=True)
        nt.links.new(diff_r, bsdf.inputs["Diffuse Roughness"])

    # 各向异性丝滑发丝高光（仅头发区开启 0.62）
    if "Anisotropic" in bsdf.inputs:
        aniso_w = _new_math(nt, "MULTIPLY", hair_mask, float(hair_cfg.get("anisotropic", 0.62)), clamp=True)
        nt.links.new(aniso_w, bsdf.inputs["Anisotropic"])
        bsdf.inputs["Anisotropic Rotation"].default_value = float(hair_cfg.get("anisotropic_rotation", 0.25))

    # Coat Weight / Coat Roughness（布料 0 + 头发 0 彻底去塑料清漆 -> 皮肤 0.12 -> 底座 0.55 -> 眼睛 0.90）
    coat_w: Any = float(fab_cfg.get("coat_weight", 0.0))
    coat_w = _blend_scalar(nt, coat_w, float(hair_cfg.get("coat_weight", 0.0)), hair_mask)
    coat_w = _blend_scalar(nt, coat_w, float(skin_cfg.get("coat_weight", 0.12)), skin_mask)
    coat_w = _blend_scalar(nt, coat_w, float(base_cfg.get("coat_weight", 0.55)), base_mask)
    coat_w = _blend_scalar(nt, coat_w, float(eye_cfg.get("coat_weight", 0.90)), eye_mask)
    nt.links.new(coat_w, bsdf.inputs["Coat Weight"])

    coat_r: Any = float(fab_cfg.get("coat_roughness", 0.50))
    coat_r = _blend_scalar(nt, coat_r, float(hair_cfg.get("coat_roughness", 0.35)), hair_mask)
    coat_r = _blend_scalar(nt, coat_r, float(skin_cfg.get("coat_roughness", 0.32)), skin_mask)
    coat_r = _blend_scalar(nt, coat_r, float(base_cfg.get("coat_roughness", 0.12)), base_mask)
    coat_r = _blend_scalar(nt, coat_r, float(eye_cfg.get("coat_roughness", 0.05)), eye_mask)
    nt.links.new(coat_r, bsdf.inputs["Coat Roughness"])
    bsdf.inputs["Coat IOR"].default_value = 1.50

    # Specular IOR Level（大幅压低布料镜面反射至 0.14，杜绝塑料油光）
    spec_l: Any = float(fab_cfg.get("specular_ior_level", 0.14))
    spec_l = _blend_scalar(nt, spec_l, float(hair_cfg.get("specular_ior_level", 0.36)), hair_mask)
    spec_l = _blend_scalar(nt, spec_l, float(skin_cfg.get("specular_ior_level", 0.48)), skin_mask)
    spec_l = _blend_scalar(nt, spec_l, float(base_cfg.get("specular_ior_level", 0.55)), base_mask)
    spec_l = _blend_scalar(nt, spec_l, float(eye_cfg.get("specular_ior_level", 0.62)), eye_mask)
    nt.links.new(spec_l, bsdf.inputs["Specular IOR Level"])

    # 布料棉绒 Sheen (0.68) + 头发丝绸边缘 Sheen (0.34) 及染色混合
    sheen_fab = _new_math(nt, "MULTIPLY", fabric_mask, float(fab_cfg.get("sheen_weight", 0.68)), clamp=True)
    sheen_hair = _new_math(nt, "MULTIPLY", hair_mask, float(hair_cfg.get("sheen_weight", 0.34)), clamp=True)
    sheen_w = _new_math(nt, "ADD", sheen_fab, sheen_hair, clamp=True)
    nt.links.new(sheen_w, bsdf.inputs["Sheen Weight"])
    sheen_r = _blend_scalar(
        nt,
        float(fab_cfg.get("sheen_roughness", 0.52)),
        float(hair_cfg.get("sheen_roughness", 0.48)),
        hair_mask,
    )
    nt.links.new(sheen_r, bsdf.inputs["Sheen Roughness"])
    if "Sheen Tint" in bsdf.inputs:
        ftint = fab_cfg.get("sheen_tint", [0.98, 0.96, 0.95])
        htint = hair_cfg.get("sheen_tint", [1.0, 0.86, 0.90])
        st_mix = nt.nodes.new("ShaderNodeMix")
        st_mix.data_type = "RGBA"
        st_mix.blend_type = "MIX"
        st_mix.clamp_factor = True
        nt.links.new(hair_mask, st_mix.inputs[0])
        st_mix.inputs[6].default_value = (float(ftint[0]), float(ftint[1]), float(ftint[2]), 1.0)
        st_mix.inputs[7].default_value = (float(htint[0]), float(htint[1]), float(htint[2]), 1.0)
        nt.links.new(st_mix.outputs[2], bsdf.inputs["Sheen Tint"])

    # 次表面散射（严控 Subsurface Scale = 0.0025m 匹配 23cm 手办尺度，头发略提至 0.07 模拟发梢透光）
    _set_bsdf_subsurface_method(bsdf, str(skin_cfg.get("subsurface_method", "RANDOM_WALK")))
    sss_w: Any = 0.0
    sss_w = _blend_scalar(nt, sss_w, float(hair_cfg.get("subsurface_weight", 0.07)), hair_mask)
    sss_w = _blend_scalar(nt, sss_w, float(skin_cfg.get("subsurface_weight", 0.14)), skin_mask)
    nt.links.new(sss_w, bsdf.inputs["Subsurface Weight"])
    sss_scale = float(skin_cfg.get("subsurface_scale", REQUIRED_SKIN_SSS_SCALE_M))
    bsdf.inputs["Subsurface Scale"].default_value = sss_scale
    rad = skin_cfg.get("subsurface_radius", [1.0, 0.42, 0.30])
    bsdf.inputs["Subsurface Radius"].default_value = (float(rad[0]), float(rad[1]), float(rad[2]))

    # 串联凹凸链：原 GLB NormalMap -> 布料交叉针织 Bump -> 发丝竖向纤维 Bump -> Principled Normal
    _chain_bump_node(
        nt,
        bsdf,
        "V3_FabricMicroBump",
        fab_h,
        float(fab_cfg.get("micro_bump_strength", 0.28)),
        float(fab_cfg.get("micro_bump_distance", 0.0012)),
        mask_sock=fabric_mask,
    )
    _chain_bump_node(
        nt,
        bsdf,
        "V3_HairStrandBump",
        hair_h,
        float(hair_cfg.get("strand_bump_strength", 0.24)),
        float(hair_cfg.get("strand_bump_distance", 0.0010)),
        mask_sock=hair_mask,
    )

    # 独立物理半透明琥珀树脂 BSDF，通过 MixShader 按 amber_mask 混合到表面输出
    amber_bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    amber_bsdf.name = "V3_AmberResinBSDF"
    amber_hsv = nt.nodes.new("ShaderNodeHueSaturation")
    amber_hsv.inputs["Saturation"].default_value = float(amber_cfg.get("albedo_saturation_scale", 1.18))
    amber_hsv.inputs["Value"].default_value = float(amber_cfg.get("albedo_value_scale", 0.92))
    nt.links.new(orig_bc, amber_hsv.inputs["Color"])

    tint = amber_cfg.get("absorption_tint", [0.95, 0.50, 0.08])
    amber_tint_mix = nt.nodes.new("ShaderNodeMix")
    amber_tint_mix.data_type = "RGBA"
    amber_tint_mix.blend_type = "MIX"
    amber_tint_mix.inputs[0].default_value = float(amber_cfg.get("tint_mix", 0.55))
    nt.links.new(amber_hsv.outputs["Color"], amber_tint_mix.inputs[6])
    amber_tint_mix.inputs[7].default_value = (float(tint[0]), float(tint[1]), float(tint[2]), 1.0)
    nt.links.new(amber_tint_mix.outputs[2], amber_bsdf.inputs["Base Color"])

    amber_bsdf.inputs["Transmission Weight"].default_value = float(amber_cfg.get("transmission_weight", 0.85))
    amber_bsdf.inputs["IOR"].default_value = float(amber_cfg.get("ior", 1.54))
    amber_bsdf.inputs["Roughness"].default_value = float(amber_cfg.get("roughness", 0.10))
    amber_bsdf.inputs["Coat Weight"].default_value = float(amber_cfg.get("coat_weight", 0.35))
    amber_bsdf.inputs["Coat Roughness"].default_value = float(amber_cfg.get("coat_roughness", 0.06))
    amber_bsdf.inputs["Coat IOR"].default_value = float(amber_cfg.get("coat_ior", 1.54))
    amber_bsdf.inputs["Specular IOR Level"].default_value = float(amber_cfg.get("specular_ior_level", 0.58))

    surf_mix = nt.nodes.new("ShaderNodeMixShader")
    surf_mix.name = "V3_AmberSurfaceMix"
    nt.links.new(amber_mask, surf_mix.inputs["Fac"])
    nt.links.new(bsdf.outputs["BSDF"], surf_mix.inputs[1])
    nt.links.new(amber_bsdf.outputs["BSDF"], surf_mix.inputs[2])
    nt.links.new(surf_mix.outputs["Shader"], out.inputs["Surface"])

    summary = {
        "material": mat.name,
        "path": "single_mesh_hsv_height_masks",
        "coord_space": "object",
        "zones": ["amber_resin", "skin_sss", "eye_gloss", "fabric_matte", "pink_hair", "acrylic_base"],
        "skin_subsurface_method": str(skin_cfg.get("subsurface_method", "RANDOM_WALK")),
        "skin_subsurface_weight": float(skin_cfg.get("subsurface_weight", 0.14)),
        "skin_subsurface_scale_m": sss_scale,
        "amber_transmission_weight": float(amber_cfg.get("transmission_weight", 0.85)),
        "amber_ior": float(amber_cfg.get("ior", 1.54)),
        "amber_roughness": float(amber_cfg.get("roughness", 0.10)),
        "eye_coat_weight": float(eye_cfg.get("coat_weight", 0.90)),
        "eye_coat_roughness": float(eye_cfg.get("coat_roughness", 0.05)),
        "fabric_diffuse_roughness": float(fab_cfg.get("diffuse_roughness", 0.85)),
        "fabric_roughness": float(fab_cfg.get("roughness", 0.90)),
        "fabric_specular_ior_level": float(fab_cfg.get("specular_ior_level", 0.14)),
        "fabric_sheen_weight": float(fab_cfg.get("sheen_weight", 0.68)),
        "fabric_micro_bump_strength": float(fab_cfg.get("micro_bump_strength", 0.28)),
        "pink_hair_coat_weight": float(hair_cfg.get("coat_weight", 0.0)),
        "pink_hair_anisotropic": float(hair_cfg.get("anisotropic", 0.62)),
        "pink_hair_roughness": float(hair_cfg.get("roughness", 0.41)),
        "pink_hair_strand_bump_strength": float(hair_cfg.get("strand_bump_strength", 0.24)),
        "acrylic_base_roughness": float(base_cfg.get("roughness", 0.22)),
        "acrylic_base_coat_weight": float(base_cfg.get("coat_weight", 0.55)),
    }
    log_fn(
        f"Path B 已构建去塑料感 6 区物理材质网络 [{mat.name}] (Object空间): "
        f"fabric OrenNayar={summary['fabric_diffuse_roughness']}/R={summary['fabric_roughness']}/Spec={summary['fabric_specular_ior_level']}/Sheen={summary['fabric_sheen_weight']}/Bump={summary['fabric_micro_bump_strength']}, "
        f"hair Coat={summary['pink_hair_coat_weight']}/Aniso={summary['pink_hair_anisotropic']}/StrandBump={summary['pink_hair_strand_bump_strength']}/SSS={hair_cfg.get('subsurface_weight', 0.07)}@{sss_scale}m, "
        f"skin SSS={summary['skin_subsurface_weight']}@{sss_scale}m, amber T={summary['amber_transmission_weight']}"
    )
    return summary


def apply_hybrid_lookdev(
    mesh_objs: List[Any],
    mat_lib: Dict[str, Any],
    log_fn: Callable[[str], None] = _noop_log,
) -> Dict[str, Any]:
    """根据网格数量与命名匹配情况自动选择 Path A（按拆件）或 Path B（单网格 Object-空间 HSV+高度遮罩）。"""
    matched_pairs: List[Tuple[Any, str]] = []
    for obj in mesh_objs:
        profile = _match_part_profile(obj.name, mat_lib)
        if profile is not None:
            matched_pairs.append((obj, profile))

    coord_obj = mesh_objs[0] if len(mesh_objs) == 1 else (mesh_objs[0].parent if mesh_objs and mesh_objs[0].parent is not None else None)

    if len(mesh_objs) > 1 and len(matched_pairs) >= 2:
        records: List[Dict[str, Any]] = []
        handled_mats = set()
        for obj, profile in matched_pairs:
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None or mat.name in handled_mats:
                    continue
                handled_mats.add(mat.name)
                records.append(_build_per_part_material(mat, profile, mat_lib, log_fn, coord_obj=obj))
        for obj in mesh_objs:
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None or mat.name in handled_mats:
                    continue
                handled_mats.add(mat.name)
                nt = _ensure_node_tree(mat)
                bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is not None and bsdf.inputs["Base Color"].is_linked:
                    records.append(_build_single_mesh_hybrid_shader(mat, mat_lib, log_fn, coord_obj=obj))
        return {"mode": "per_part_mesh_binding", "materials": records}

    records = []
    seen = set()
    for obj in mesh_objs:
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or mat.name in seen:
                continue
            seen.add(mat.name)
            records.append(_build_single_mesh_hybrid_shader(mat, mat_lib, log_fn, coord_obj=coord_obj or obj))
    if not records:
        raise RuntimeError("未找到可精修的材质节点树。")
    return {"mode": "single_mesh_hsv_height_masks", "materials": records}
