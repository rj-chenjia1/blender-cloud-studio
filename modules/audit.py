"""空间布局自动质检模块（v2.1）：跳过细碎装饰物，精准检测悬空/深陷与穿墙。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple


def _world_aabb(obj: Any) -> Tuple[List[float], List[float]]:
    import mathutils

    corners = [obj.matrix_world @ mathutils.Vector(c) for c in obj.bound_box]
    xs = [p.x for p in corners]
    ys = [p.y for p in corners]
    zs = [p.z for p in corners]
    return [min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]


def _aabb_overlap(
    a_min: List[float],
    a_max: List[float],
    b_min: List[float],
    b_max: List[float],
    tol: float = 0.005,
) -> Tuple[bool, float]:
    ox = min(a_max[0], b_max[0]) - max(a_min[0], b_min[0])
    oy = min(a_max[1], b_max[1]) - max(a_min[1], b_min[1])
    oz = min(a_max[2], b_max[2]) - max(a_min[2], b_min[2])
    if ox > tol and oy > tol and oz > tol:
        return True, min(ox, oy, oz)
    return False, 0.0


def run_spatial_audit(scene: Any, output_path: Path) -> Dict[str, Any]:
    import bpy

    skip_ground_keywords = (
        "Water_Surface",
        "Ladle",
        "Bamboo_Cane",
        "Bamboo_Leaf",
        "Shadow_Caster",
        "Fallen_Leaves",
        "Wall_Pebbles",
        "Corner_Grass",
        "Planter_Soil",
    )
    skip_wall_keywords = (
        "Shadow_Caster",
        "Bamboo_Leaf",
        "Fallen_Leaves",
        "Wall_Pebbles",
        "Corner_Grass",
        "Planter_Soil",
    )

    wall_boxes: List[Tuple[str, List[float], List[float]]] = []
    props_col = bpy.data.collections.get("Props")
    prop_objs: List[Any] = []

    for obj in scene.objects:
        if obj.type != "MESH" or not obj.visible_camera:
            continue
        if obj.name.startswith(("Wall_North", "Wall_West")) and "Base" not in obj.name:
            w_min, w_max = _world_aabb(obj)
            wall_boxes.append((obj.name, w_min, w_max))

    if props_col is not None:
        for obj in props_col.objects:
            if obj.type == "MESH" and obj.visible_camera:
                prop_objs.append(obj)

    issues: List[Dict[str, Any]] = []
    objects_summary: List[Dict[str, Any]] = []

    for obj in prop_objs:
        b_min, b_max = _world_aabb(obj)
        objects_summary.append(
            {
                "name": obj.name,
                "min": [round(v, 4) for v in b_min],
                "max": [round(v, 4) for v in b_max],
            }
        )

        if not any(k in obj.name for k in skip_ground_keywords):
            min_z = b_min[2]
            if min_z > 0.025 and "Water_Jar" not in obj.name:
                issues.append(
                    {
                        "type": "floating",
                        "object": obj.name,
                        "min_z_m": round(min_z, 4),
                        "detail": f"{obj.name} 悬空 {min_z * 100:.1f} cm",
                    }
                )
            elif min_z > 0.055 and "Water_Jar" in obj.name:
                issues.append(
                    {
                        "type": "floating",
                        "object": obj.name,
                        "min_z_m": round(min_z, 4),
                        "detail": f"{obj.name} 离开石垫悬空 {(min_z - 0.04) * 100:.1f} cm",
                    }
                )
            elif min_z < -0.05:
                issues.append(
                    {
                        "type": "sunk",
                        "object": obj.name,
                        "min_z_m": round(min_z, 4),
                        "detail": f"{obj.name} 陷入地面 {abs(min_z) * 100:.1f} cm",
                    }
                )

        if not any(k in obj.name for k in skip_wall_keywords):
            for wall_name, w_min, w_max in wall_boxes:
                hit, depth = _aabb_overlap(b_min, b_max, w_min, w_max, tol=0.005)
                if hit:
                    issues.append(
                        {
                            "type": "wall_overlap",
                            "object": obj.name,
                            "wall": wall_name,
                            "depth_cm": round(depth * 100.0, 2),
                            "detail": f"{obj.name} 与 {wall_name} 重叠 {depth * 100:.1f} cm",
                        }
                    )

    report: Dict[str, Any] = {
        "checked_props": len(prop_objs),
        "checked_walls": len(wall_boxes),
        "issues_count": len(issues),
        "issues": issues,
        "props_bounds": objects_summary,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())

    if issues:
        print(f"[audit] 发现 {len(issues)} 项空间告警（详见 {output_path}）:")
        for item in issues:
            print(f"  - [{item['type']}] {item['detail']}")
    else:
        print(f"[audit] 空间质检通过（检查道具={len(prop_objs)}, 墙体={len(wall_boxes)}, 告警=0）")

    return report
