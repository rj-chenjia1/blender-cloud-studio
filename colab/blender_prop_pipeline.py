"""blender-cloud-studio V2 单品质感校准、Draco+WebP 导出瘦身与 5 机位诊断渲染（步骤 2/3）。

运行环境：Blender 5.3 Linux 无头模式（blender --background --python-exit-code 1 --python colab/blender_prop_pipeline.py -- ...）
严禁约束：
- 严禁 `import PIL`（仅使用 Blender 原生 image.pixels + numpy + 标准库）。
- 严禁使用 EEVEE（锁定 Cycles GPU：OPTIX 自动降级 CUDA；无 GPU 时仅显式 --allow-cpu 允许回退 CPU）。
- 严禁引入 3DGS 或光照烘焙代码。
- 严禁插入导出 glTF 2.0 后会丢失的 Shader 节点；仅对偏油光贴图直接做 pixel 级温和下限钳制，哑光（中位数 >= 0.45）跳过强压防石膏感。
- 严禁擅自减面破坏细节；若导出超过 25 MB 仅输出报告提示。
- QC Shadow Catcher 严格隔离在 QC_ONLY 集合，绝不导出进 prop_final.glb。
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.workspace_utils import (
    CircuitBreakerError,
    DEFAULT_DRIVE_ROOT,
    LocalScratchpad,
    check_circuit_breaker,
    compute_inputs_hash,
    emit_json_summary,
    ensure_project_dirs,
    ensure_shared_dirs,
    get_v2_paths,
    is_stage_up_to_date,
    now_iso,
    record_stage_failure,
    record_stage_success,
    write_json_durable,
)

MATTE_SKIP_MEDIAN_THRESHOLD = 0.45
DEFAULT_MAX_GLB_MB = 25.0
DEFAULT_GRID_MAX_WIDTH = 1920
DEFAULT_GRID_JPEG_QUALITY = 82

# 极简 5x7 ASCII 位图字库（零 PIL 依赖渲染拼图标题与标签）
_FONT_5X7: Dict[str, Tuple[str, ...]] = {
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "01100", "00100", "01000"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "/": ("00001", "00010", "00100", "00100", "01000", "10000", "00000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    ">": ("10000", "01000", "00100", "00010", "00100", "01000", "10000"),
    "<": ("00001", "00010", "00100", "01000", "00100", "00010", "00001"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
}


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


def load_project_yaml_standalone(yaml_path: Path) -> Dict[str, Any]:
    """优先使用 PyYAML；若 Blender 内置 Python 未安装 PyYAML，则用纯标准库安全解析 project.yaml。"""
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
        raw_line = raw_lines[idx]
        idx += 1
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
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
            # 窥探下一条有效行判断子节点是 list 还是 dict
            next_is_list = False
            for peek in raw_lines[idx:]:
                ps = peek.strip()
                if not ps or ps.startswith("#"):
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


def compute_roughness_stats(channel: np.ndarray, floor: float) -> Dict[str, Any]:
    """计算 Roughness 通道均值/极值/分位数与低于下限比例。"""
    flat = channel.astype(np.float32, copy=False).ravel()
    q5, q25, q50, q75, q95 = np.percentile(flat, [5, 25, 50, 75, 95])
    return {
        "mean": round(float(np.mean(flat)), 4),
        "min": round(float(np.min(flat)), 4),
        "max": round(float(np.max(flat)), 4),
        "p5": round(float(q5), 4),
        "p25": round(float(q25), 4),
        "p50": round(float(q50), 4),
        "p75": round(float(q75), 4),
        "p95": round(float(q95), 4),
        "below_floor_ratio": round(float(np.mean(flat < floor)), 4),
    }


def decide_roughness_calibration(
    stats: Dict[str, Any],
    min_roughness_floor: float,
    matte_skip_threshold: float = MATTE_SKIP_MEDIAN_THRESHOLD,
) -> Tuple[str, str]:
    """判定是否执行像素下限钳制：中位数 >= 0.45 视为整体已偏哑光，跳过强压防石膏感。"""
    median = float(stats["p50"])
    if median >= matte_skip_threshold:
        return (
            "skipped_already_matte",
            f"Roughness 中位数 ({median:.4f}) >= {matte_skip_threshold:.2f}，整体已偏哑光，跳过强压防发灰石膏感。",
        )
    return (
        "clamped_texture_pixels",
        f"Roughness 中位数 ({median:.4f}) < {matte_skip_threshold:.2f}，执行温和下限钳制 >= {min_roughness_floor:.2f}。",
    )


def composite_rgba_on_neutral_gray(rgba_top_down: np.ndarray, gray_val: float = 128.0 / 255.0) -> np.ndarray:
    """将 top-down float32 [0,1] RGBA 图像按直通 Alpha 合成到中性灰 #808080 RGB 画布。"""
    rgb = np.clip(rgba_top_down[:, :, :3].astype(np.float32), 0.0, 1.0)
    alpha = np.clip(rgba_top_down[:, :, 3:4].astype(np.float32), 0.0, 1.0)
    out = rgb * alpha + gray_val * (1.0 - alpha)
    return np.clip(out, 0.0, 1.0)


def _draw_text_rgb(
    canvas: np.ndarray,
    text: str,
    x: int,
    y: int,
    color: Tuple[float, float, float] = (0.95, 0.96, 0.98),
    scale: int = 2,
) -> None:
    h, w, _ = canvas.shape
    cx = int(x)
    cy = int(y)
    col_arr = np.array(color, dtype=np.float32)
    for ch in text.upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for row_i, row_bits in enumerate(glyph):
            py0 = cy + row_i * scale
            py1 = min(h, py0 + scale)
            if py0 >= h or py1 <= 0:
                continue
            py0 = max(0, py0)
            for col_i, bit in enumerate(row_bits):
                if bit != "1":
                    continue
                px0 = cx + col_i * scale
                px1 = min(w, px0 + scale)
                if px0 >= w or px1 <= 0:
                    continue
                canvas[py0:py1, max(0, px0):px1, :] = col_arr
        cx += 6 * scale


def _resize_nn_rgb(img: np.ndarray, target_h: int, target_w: int) -> np.ndarray:
    """纯 NumPy 双线性近似缩放（面积块平均下采样，无锯齿、零 PIL 依赖）。"""
    src_h, src_w, c = img.shape
    if src_h == target_h and src_w == target_w:
        return img.copy()
    ys = np.linspace(0, src_h - 1, target_h)
    xs = np.linspace(0, src_w - 1, target_w)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, src_h - 1)
    x1 = np.minimum(x0 + 1, src_w - 1)
    wy = (ys - y0).astype(np.float32)[:, None, None]
    wx = (xs - x0).astype(np.float32)[None, :, None]

    top = img[y0][:, x0] * (1.0 - wx) + img[y0][:, x1] * wx
    bot = img[y1][:, x0] * (1.0 - wx) + img[y1][:, x1] * wx
    out = top * (1.0 - wy) + bot * wy
    return np.clip(out.astype(np.float32), 0.0, 1.0)


def build_qc_grid_canvas(
    tiles: Sequence[Tuple[str, np.ndarray]],
    header_text: str,
    summary_lines: Sequence[str],
    max_width: int = DEFAULT_GRID_MAX_WIDTH,
    gray_val: float = 128.0 / 255.0,
) -> np.ndarray:
    """在纯 NumPy 中拼装 3x2 诊断拼图（宽 <= 1920，中性灰 #808080 底色）。"""
    cols = 3
    rows = 2
    pad = 16
    header_h = 48
    label_h = 28
    tile = min(616, (max_width - (cols + 1) * pad) // cols)
    grid_w = cols * tile + (cols + 1) * pad
    grid_h = header_h + rows * (tile + label_h) + (rows + 1) * pad

    canvas = np.full((grid_h, grid_w, 3), 0.94, dtype=np.float32)
    # 顶部标题条
    canvas[0:header_h, :, :] = np.array([30 / 255.0, 34 / 255.0, 42 / 255.0], dtype=np.float32)
    _draw_text_rgb(canvas, header_text, pad, 17, scale=2)

    for idx in range(cols * rows):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (tile + pad)
        y0 = header_h + pad + r * (tile + label_h + pad)
        if idx < len(tiles):
            label, rgba_td = tiles[idx]
            comp = composite_rgba_on_neutral_gray(rgba_td, gray_val=gray_val)
            resized = _resize_nn_rgb(comp, tile, tile)
            canvas[y0 : y0 + tile, x0 : x0 + tile, :] = resized
            strip_y = y0 + tile
            canvas[strip_y : strip_y + label_h, x0 : x0 + tile, :] = np.array(
                [40 / 255.0, 44 / 255.0, 52 / 255.0], dtype=np.float32
            )
            _draw_text_rgb(canvas, label, x0 + 10, strip_y + 7, scale=2)
        else:
            # 第 6 格：技术摘要卡
            canvas[y0 : y0 + tile + label_h, x0 : x0 + tile, :] = np.array(
                [36 / 255.0, 40 / 255.0, 48 / 255.0], dtype=np.float32
            )
            _draw_text_rgb(canvas, "STEP 2 SUMMARY", x0 + 24, y0 + 28, color=(0.98, 0.78, 0.45), scale=3)
            cy = y0 + 82
            for line in summary_lines:
                _draw_text_rgb(canvas, line, x0 + 24, cy, color=(0.90, 0.92, 0.95), scale=2)
                cy += 34
    return np.clip(canvas, 0.0, 1.0)


def _log_line(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {message}\n")
        fh.flush()


def _tail_lines(log_path: Path, n: int = 30) -> List[str]:
    if not log_path.is_file():
        return []
    return log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]


def _parse_cli_after_double_dash() -> List[str]:
    if "--" in sys.argv:
        return list(sys.argv[sys.argv.index("--") + 1 :])
    return list(sys.argv[1:])


def _resolve_input_glb(project_root: Path, input_glb_override: Optional[str]) -> Tuple[str, Path]:
    if input_glb_override:
        rel = str(input_glb_override).replace("\\", "/").strip("/")
        target = project_root / rel
        if not target.is_file():
            raise FileNotFoundError(f"指定的输入 GLB 不存在: {target}")
        return rel, target
    preferred = project_root / "03_generated" / "bunny_raw_v1.glb"
    if preferred.is_file():
        return "03_generated/bunny_raw_v1.glb", preferred
    gen_dir = project_root / "03_generated"
    glbs = sorted(gen_dir.glob("*.glb")) if gen_dir.is_dir() else []
    if len(glbs) == 1:
        rel = glbs[0].relative_to(project_root).as_posix()
        return rel, glbs[0]
    if not glbs:
        raise FileNotFoundError(f"03_generated/ 中未找到任何 .glb 文件: {gen_dir}")
    raise ValueError(
        f"03_generated/ 存在多个 .glb ({[g.name for g in glbs]})，请通过 --input-glb 显式指定。"
    )


def _resolve_hdri_file(
    drive_root: Path,
    hdri_id: str,
    hdri_override: Optional[str],
) -> Optional[Path]:
    if hdri_override:
        cand = Path(hdri_override).expanduser()
        return cand if cand.is_file() else None
    hdri_dir = drive_root / "00_shared" / "hdri"
    for ext in (".hdr", ".exr"):
        cand = hdri_dir / f"{hdri_id}_2k{ext}"
        if cand.is_file() and cand.stat().st_size > 10240:
            return cand
    return None


def _compute_world_bounds_and_counts(mesh_objs: List[Any]) -> Dict[str, Any]:
    import bpy
    from mathutils import Vector

    depsgraph = bpy.context.evaluated_depsgraph_get()
    xs: List[float] = []
    ys: List[float] = []
    zs: List[float] = []
    total_verts = 0
    total_tris = 0

    for obj in mesh_objs:
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        try:
            mesh.calc_loop_triangles()
            total_verts += len(mesh.vertices)
            total_tris += len(mesh.loop_triangles)
            mat = eval_obj.matrix_world
            for corner in eval_obj.bound_box:
                wc = mat @ Vector(corner)
                xs.append(float(wc.x))
                ys.append(float(wc.y))
                zs.append(float(wc.z))
        finally:
            eval_obj.to_mesh_clear()

    if not xs:
        raise RuntimeError("EXPORT_MESH 中未检测到任何有效几何体。")

    min_v = [min(xs), min(ys), min(zs)]
    max_v = [max(xs), max(ys), max(zs)]
    dims = [max_v[i] - min_v[i] for i in range(3)]
    center = [(min_v[i] + max_v[i]) * 0.5 for i in range(3)]
    return {
        "min": [round(v, 5) for v in min_v],
        "max": [round(v, 5) for v in max_v],
        "dimensions": [round(v, 5) for v in dims],
        "center": [round(v, 5) for v in center],
        "vertices": int(total_verts),
        "triangles": int(total_tris),
    }


def _find_upstream_image_and_channel(rough_socket: Any) -> Tuple[Optional[Any], int]:
    """沿 Roughness 输入连线追踪上游 Image 纹理与通道号（SeparateColor.Green -> 1，直接连 -> 0）。"""
    if not rough_socket.is_linked:
        return None, 0
    link = rough_socket.links[0]
    from_node = link.from_node
    from_socket = link.from_socket

    if from_node.type == "TEX_IMAGE" and getattr(from_node, "image", None) is not None:
        return from_node.image, 0

    if from_node.type in ("SEPARATE_COLOR", "SEPRGB"):
        sock_name = getattr(from_socket, "name", "").lower()
        ch_idx = 0 if sock_name in ("red", "r") else (2 if sock_name in ("blue", "b") else 1)
        for inp in from_node.inputs:
            if inp.is_linked:
                src_node = inp.links[0].from_node
                if src_node.type == "TEX_IMAGE" and getattr(src_node, "image", None) is not None:
                    return src_node.image, ch_idx
    return None, 0


def _calibrate_materials_roughness(
    mesh_objs: List[Any],
    min_roughness_floor: float,
    log_path: Path,
) -> List[Dict[str, Any]]:
    """纯 image.pixels + numpy 检查并按需温和钳制 Roughness（绝不使用 PIL 或插入新 Shader 节点）。"""
    seen_mats = set()
    seen_images = set()
    reports: List[Dict[str, Any]] = []

    for obj in mesh_objs:
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or mat.name in seen_mats:
                continue
            seen_mats.add(mat.name)
            if not getattr(mat, "use_nodes", False) or mat.node_tree is None:
                continue

            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue
            rough_inp = bsdf.inputs.get("Roughness")
            if rough_inp is None:
                continue

            img, ch_idx = _find_upstream_image_and_channel(rough_inp)
            if img is not None:
                if img.name in seen_images:
                    continue
                seen_images.add(img.name)
                w, h = int(img.size[0]), int(img.size[1])
                buf = np.empty(w * h * 4, dtype=np.float32)
                img.pixels.foreach_get(buf)
                arr = buf.reshape((h, w, 4))
                ch = arr[:, :, ch_idx]
                before_stats = compute_roughness_stats(ch, min_roughness_floor)
                action, reason = decide_roughness_calibration(before_stats, min_roughness_floor)
                after_stats = before_stats
                if action == "clamped_texture_pixels":
                    arr[:, :, ch_idx] = np.maximum(ch, float(min_roughness_floor))
                    img.pixels.foreach_set(arr.ravel())
                    img.update()
                    try:
                        img.pack()
                    except Exception:
                        pass
                    after_stats = compute_roughness_stats(arr[:, :, ch_idx], min_roughness_floor)
                del buf, arr
                gc.collect()
                entry = {
                    "material": mat.name,
                    "source": "texture",
                    "image_name": img.name,
                    "image_size": [w, h],
                    "channel_index": ch_idx,
                    "min_roughness_floor": float(min_roughness_floor),
                    "action": action,
                    "reason": reason,
                    "before": before_stats,
                    "after": after_stats,
                }
                _log_line(log_path, f"材质校准 [{mat.name}] ({w}x{h} ch={ch_idx}): {action} | before={before_stats}")
                reports.append(entry)
            else:
                val = float(rough_inp.default_value)
                scalar_stats = {
                    "mean": round(val, 4),
                    "min": round(val, 4),
                    "max": round(val, 4),
                    "p5": round(val, 4),
                    "p25": round(val, 4),
                    "p50": round(val, 4),
                    "p75": round(val, 4),
                    "p95": round(val, 4),
                    "below_floor_ratio": 1.0 if val < min_roughness_floor else 0.0,
                }
                if val < min_roughness_floor and val < MATTE_SKIP_MEDIAN_THRESHOLD:
                    rough_inp.default_value = float(min_roughness_floor)
                    action = "clamped_scalar"
                    reason = f"Roughness 标量 ({val:.4f}) < {min_roughness_floor:.2f}，已钳制。"
                    after_val = float(min_roughness_floor)
                else:
                    action = "skipped_already_matte"
                    reason = f"Roughness 标量 ({val:.4f}) 无需强压。"
                    after_val = val
                entry = {
                    "material": mat.name,
                    "source": "scalar",
                    "min_roughness_floor": float(min_roughness_floor),
                    "action": action,
                    "reason": reason,
                    "before": scalar_stats,
                    "after": {**scalar_stats, "mean": round(after_val, 4), "p50": round(after_val, 4)},
                }
                _log_line(log_path, f"材质校准 [{mat.name}] scalar: {action} ({val:.4f} -> {after_val:.4f})")
                reports.append(entry)
    return reports


def _configure_cycles_and_color(scene: Any, samples: int, render_res: int, allow_cpu: bool) -> Dict[str, Any]:
    import bpy

    scene.render.engine = "CYCLES"
    scene.render.resolution_x = int(render_res)
    scene.render.resolution_y = int(render_res)
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"

    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.03
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 4
    scene.cycles.transparent_max_bounces = 6
    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass

    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        pass
    try:
        scene.view_settings.look = "AgX - Base Contrast"
    except Exception:
        try:
            scene.view_settings.look = "None"
        except Exception:
            pass
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

    cycles_addon = bpy.context.preferences.addons.get("cycles")
    if cycles_addon is None:
        try:
            bpy.ops.preferences.addon_enable(module="cycles")
            cycles_addon = bpy.context.preferences.addons.get("cycles")
        except Exception:
            cycles_addon = None

    backend: Optional[str] = None
    gpus: List[str] = []
    if cycles_addon is not None:
        prefs = cycles_addon.preferences
        for candidate in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = candidate
                prefs.refresh_devices()
            except Exception:
                continue
            matched: List[str] = []
            for dev in prefs.devices:
                if dev.type == candidate:
                    dev.use = True
                    matched.append(dev.name)
                else:
                    dev.use = False
            if matched:
                backend = candidate
                gpus = matched
                break

    if backend is not None:
        scene.cycles.device = "GPU"
        device_info = {"device": "GPU", "backend": backend, "gpus": gpus}
    elif allow_cpu:
        scene.cycles.device = "CPU"
        if cycles_addon is not None:
            try:
                cycles_addon.preferences.compute_device_type = "NONE"
            except Exception:
                pass
        device_info = {"device": "CPU", "backend": "CPU", "gpus": []}
    else:
        raise RuntimeError(
            "未检测到可用的 Cycles GPU 设备（OPTIX/CUDA）。请切换 Colab GPU 运行时，或本地调试时传 --allow-cpu。"
        )
    device_info["view_transform"] = scene.view_settings.view_transform
    device_info["look"] = scene.view_settings.look
    device_info["samples"] = int(samples)
    device_info["render_res"] = int(render_res)
    return device_info


def _setup_world_hdri_or_fallback(scene: Any, hdri_path: Optional[Path], qc_col: Any, log_path: Path) -> Dict[str, Any]:
    import bpy

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    try:
        world.use_nodes = True
    except Exception:
        pass
    nt = world.node_tree
    nt.nodes.clear()
    bg = nt.nodes.new("ShaderNodeBackground")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    if hdri_path is not None and hdri_path.is_file():
        env_tex = nt.nodes.new("ShaderNodeTexEnvironment")
        env_tex.image = bpy.data.images.load(str(hdri_path), check_existing=True)
        bg.inputs["Strength"].default_value = 1.0
        nt.links.new(env_tex.outputs["Color"], bg.inputs["Color"])
        _log_line(log_path, f"已绑定影棚 HDRI: {hdri_path.name} (strength=1.0)")
        return {"mode": "hdri", "hdri_file": hdri_path.name, "strength": 1.0}

    bg.inputs["Color"].default_value = (0.72, 0.74, 0.78, 1.0)
    bg.inputs["Strength"].default_value = 0.85
    # 降级三点柔光灯仅放 QC_ONLY
    light_specs = [
        ("QC_KeyLight", (0.45, -0.55, 0.65), 12.0, 0.45),
        ("QC_FillLight", (-0.55, -0.35, 0.38), 5.0, 0.65),
        ("QC_RimLight", (0.0, 0.65, 0.55), 8.0, 0.40),
    ]
    for lname, loc, energy, size in light_specs:
        ldata = bpy.data.lights.new(name=lname, type="AREA")
        ldata.energy = energy
        ldata.size = size
        lobj = bpy.data.objects.new(lname, ldata)
        lobj.location = loc
        direction = (-lobj.location).normalized()
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        qc_col.objects.link(lobj)
    _log_line(log_path, "未找到 HDRI，已优雅降级至 QC_ONLY 三点柔光灯。")
    return {"mode": "fallback_lights", "hdri_file": None, "strength": 0.85}


def _export_draco_webp_glb(export_col: Any, qc_col: Any, dst_glb: Path, log_path: Path) -> Dict[str, Any]:
    import bpy

    bpy.ops.object.select_all(action="DESELECT")
    qc_names = {o.name for o in qc_col.objects}
    selected_export: List[str] = []
    for obj in export_col.objects:
        if obj.name in qc_names:
            raise RuntimeError(f"集合隔离违规：对象 {obj.name!r} 同时存在于 QC_ONLY 与 EXPORT_MESH。")
        if obj.type in ("MESH", "EMPTY"):
            obj.select_set(True)
            selected_export.append(obj.name)

    if not selected_export:
        raise RuntimeError("EXPORT_MESH 中无可导出的网格对象。")

    bpy.context.view_layer.objects.active = export_col.objects[0]

    rna_props = set(bpy.ops.export_scene.gltf.get_rna_type().properties.keys())
    desired_kwargs: Dict[str, Any] = {
        "filepath": str(dst_glb),
        "export_format": "GLB",
        "use_selection": True,
        "export_yup": True,
        "export_apply": True,
        "export_image_format": "WEBP",
        "export_image_quality": 82,
        "export_draco_mesh_compression_enable": True,
        "export_draco_mesh_compression_level": 6,
        "export_draco_position_quantization": 14,
        "export_draco_normal_quantization": 10,
        "export_draco_texcoord_quantization": 12,
    }
    filtered_kwargs = {k: v for k, v in desired_kwargs.items() if k in rna_props}
    dropped = sorted(set(desired_kwargs.keys()) - set(filtered_kwargs.keys()))
    if dropped:
        _log_line(log_path, f"GLB 导出忽略当前 Blender 不支持的参数: {dropped}")

    dst_glb.parent.mkdir(parents=True, exist_ok=True)
    _log_line(log_path, f"开始导出 GLB (EXPORT_MESH={selected_export}): {filtered_kwargs}")
    bpy.ops.export_scene.gltf(**filtered_kwargs)
    if not dst_glb.is_file() or dst_glb.stat().st_size == 0:
        raise RuntimeError(f"GLB 导出失败或文件为空: {dst_glb}")

    return {
        "exported_objects": selected_export,
        "draco_enabled": bool(filtered_kwargs.get("export_draco_mesh_compression_enable", False)),
        "image_format": str(filtered_kwargs.get("export_image_format", "AUTO")),
        "image_quality": filtered_kwargs.get("export_image_quality"),
        "size_bytes": int(dst_glb.stat().st_size),
    }


def _create_qc_cameras(norm_bounds: Dict[str, Any], qc_col: Any) -> List[Dict[str, Any]]:
    import bpy
    from mathutils import Vector

    h = max(0.01, float(norm_bounds["dimensions"][2]))
    min_z = float(norm_bounds["min"][2])
    lens_mm = 50.0
    sensor_w = 36.0
    fov_rad = 2.0 * math.atan((sensor_w * 0.5) / lens_mm)
    # 主体占画幅竖向约 72%
    dist = (h * 0.5 / 0.36) / math.tan(fov_rad * 0.5)
    z_mid = min_z + 0.52 * h
    target_mid = (0.0, 0.0, z_mid)

    close_dist = dist * 0.44
    target_face = (0.0, 0.0, min_z + 0.77 * h)

    az_45 = math.radians(38.0)
    el_45 = math.radians(10.0)
    overview_pos = (
        dist * math.cos(el_45) * math.sin(az_45),
        -dist * math.cos(el_45) * math.cos(az_45),
        z_mid + dist * math.sin(el_45),
    )

    specs = [
        {"name": "cam_overview_45", "label": "OVERVIEW 45", "location": overview_pos, "target": target_mid},
        {"name": "cam_front", "label": "FRONT (-Y)", "location": (0.0, -dist, z_mid + 0.02 * h), "target": target_mid},
        {"name": "cam_back", "label": "BACK (+Y)", "location": (0.0, dist, z_mid + 0.02 * h), "target": target_mid},
        {"name": "cam_side", "label": "SIDE (+X)", "location": (dist, 0.0, z_mid + 0.02 * h), "target": target_mid},
        {
            "name": "cam_face_closeup",
            "label": "FACE CLOSEUP",
            "location": (0.022 * (h / 0.23), -close_dist, min_z + 0.80 * h),
            "target": target_face,
        },
    ]

    cam_records: List[Dict[str, Any]] = []
    for sp in specs:
        cdata = bpy.data.cameras.new(sp["name"])
        cdata.lens = lens_mm
        cdata.sensor_width = sensor_w
        cdata.clip_start = 0.005
        cdata.clip_end = 50.0
        cobj = bpy.data.objects.new(sp["name"], cdata)
        cobj.location = Vector(sp["location"])
        direction = Vector(sp["target"]) - cobj.location
        cobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        qc_col.objects.link(cobj)
        cam_records.append(
            {
                "name": sp["name"],
                "label": sp["label"],
                "location": [round(float(v), 5) for v in sp["location"]],
                "target": [round(float(v), 5) for v in sp["target"]],
                "lens_mm": lens_mm,
                "sensor_width": sensor_w,
                "obj": cobj,
            }
        )
    return cam_records


def _save_grid_jpeg_via_blender(canvas_top_down: np.ndarray, dst_jpg: Path, jpeg_quality: int) -> Tuple[int, int]:
    """用 Blender 原生 image.save_render 保存 sRGB 中性灰拼图（零 PIL 依赖，防止 AgX 二次压色）。"""
    import bpy

    h, w, _ = canvas_top_down.shape
    bottom_up = canvas_top_down[::-1, :, :]
    rgba_buf = np.ones((h, w, 4), dtype=np.float32)
    rgba_buf[:, :, :3] = np.clip(bottom_up, 0.0, 1.0)

    img = bpy.data.images.new("_QC_Grid_Tmp", width=w, height=h, alpha=False, float_buffer=False)
    try:
        img.colorspace_settings.name = "sRGB"
        img.pixels.foreach_set(rgba_buf.ravel())
        img.update()

        tmp_scene = bpy.data.scenes.new("_QC_Grid_Scene")
        try:
            tmp_scene.view_settings.view_transform = "Standard"
            tmp_scene.view_settings.look = "None"
            tmp_scene.view_settings.exposure = 0.0
            tmp_scene.view_settings.gamma = 1.0
            tmp_scene.render.image_settings.file_format = "JPEG"
            tmp_scene.render.image_settings.color_mode = "RGB"
            tmp_scene.render.image_settings.quality = int(jpeg_quality)
            dst_jpg.parent.mkdir(parents=True, exist_ok=True)
            img.save_render(str(dst_jpg), scene=tmp_scene)
        finally:
            bpy.data.scenes.remove(tmp_scene, do_unlink=True)
    finally:
        bpy.data.images.remove(img, do_unlink=True)
    return w, h


def _load_png_top_down_rgba(png_path: Path) -> np.ndarray:
    import bpy

    img = bpy.data.images.load(str(png_path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = buf.reshape((h, w, 4))[::-1, :, :].copy()
        return arr
    finally:
        bpy.data.images.remove(img, do_unlink=True)


def run_pipeline(args: argparse.Namespace) -> Dict[str, Any]:
    import bpy

    paths = get_v2_paths(args.drive_root, args.project)
    ensure_shared_dirs(paths["drive_root"])
    ensure_project_dirs(paths["drive_root"], args.project)

    cfg = load_project_yaml_standalone(paths["project_yaml"])
    target_height_m = float(cfg.get("target_height_m", 0.23))
    pipe_cfg = cfg.get("pipeline") if isinstance(cfg.get("pipeline"), dict) else {}
    min_roughness_floor = float(pipe_cfg.get("min_roughness_floor", 0.35))
    default_hdri_id = str(pipe_cfg.get("default_hdri_id", "studio_small_09"))

    input_glb_rel, input_glb_path = _resolve_input_glb(paths["project_root"], args.input_glb)
    hdri_path = _resolve_hdri_file(paths["drive_root"], default_hdri_id, args.hdri_path)

    check_circuit_breaker(paths["stage_state"], "blender_prop_pipeline")

    inputs_hash = compute_inputs_hash(
        [input_glb_path],
        base_dir=paths["project_root"],
        extra_params={
            "target_height_m": target_height_m,
            "min_roughness_floor": min_roughness_floor,
            "glb_texture_format": "WEBP",
            "yaw_deg": float(args.yaw_deg),
            "samples": int(args.samples),
            "render_res": int(args.render_res),
            "hdri_file": hdri_path.name if hdri_path else None,
        },
    )

    required_outputs = [
        "04_blender/prop_final.glb",
        "04_blender/pipeline_meta.json",
        "05_renders_qc/render_qc_r1.jpg",
    ]

    if args.dry_run:
        return {
            "ok": True,
            "stage": "blender_prop_pipeline",
            "dry_run": True,
            "project_id": args.project,
            "input_glb_rel": input_glb_rel,
            "hdri_file": hdri_path.name if hdri_path else None,
            "target_height_m": target_height_m,
            "min_roughness_floor": min_roughness_floor,
            "inputs_hash": inputs_hash,
            "planned_outputs": required_outputs,
        }

    if not args.force and is_stage_up_to_date(
        paths["stage_state"],
        stage="blender_prop_pipeline",
        inputs_hash=inputs_hash,
        project_root=paths["project_root"],
        required_rel_outputs=required_outputs,
    ):
        return {
            "ok": True,
            "stage": "blender_prop_pipeline",
            "status": "skipped_up_to_date",
            "project_id": args.project,
            "inputs_hash": inputs_hash,
            "prop_final_glb": "04_blender/prop_final.glb",
            "render_qc_grid": "05_renders_qc/render_qc_r1.jpg",
        }

    scratchpad = LocalScratchpad(project_id=args.project, drive_root=paths["drive_root"], work_root=args.work_root)
    local_log = scratchpad.local_path("logs/blender_prop_pipeline.log")
    local_blender_dir = scratchpad.local_path("04_blender")
    local_qc_dir = scratchpad.local_path("05_renders_qc")
    local_raw_alpha_dir = local_qc_dir / "raw_alpha"
    local_log.parent.mkdir(parents=True, exist_ok=True)
    local_blender_dir.mkdir(parents=True, exist_ok=True)
    local_raw_alpha_dir.mkdir(parents=True, exist_ok=True)
    t_total = time.monotonic()

    try:
        _log_line(
            local_log,
            f"开始 blender_prop_pipeline | blender={bpy.app.version_string} | project={args.project} | input={input_glb_rel}",
        )
        scratchpad.stage_in([input_glb_rel], required=True)
        local_glb = scratchpad.local_path(input_glb_rel)
        raw_size_bytes = int(local_glb.stat().st_size)
        raw_size_mb = round(raw_size_bytes / (1024.0 * 1024.0), 3)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene

        export_col = bpy.data.collections.new("EXPORT_MESH")
        qc_col = bpy.data.collections.new("QC_ONLY")
        scene.collection.children.link(export_col)
        scene.collection.children.link(qc_col)

        bpy.ops.import_scene.gltf(filepath=str(local_glb))
        imported_objs = list(bpy.context.scene.objects)
        if not imported_objs:
            raise RuntimeError(f"导入 GLB 后场景为空: {local_glb}")

        for obj in imported_objs:
            for col in list(obj.users_collection):
                col.objects.unlink(obj)
            export_col.objects.link(obj)

        mesh_objs = [obj for obj in export_col.objects if obj.type == "MESH"]
        if not mesh_objs:
            raise RuntimeError("导入的 GLB 不包含任何 MESH 对象。")

        initial_bounds = _compute_world_bounds_and_counts(mesh_objs)
        _log_line(local_log, f"初始包围盒与面数: {json.dumps(initial_bounds, ensure_ascii=False)}")

        # 应用可选 yaw 旋转，然后等比缩放至 target_height_m、X/Y 居中、底面精准落地 Z=0
        root_objs = [obj for obj in export_col.objects if obj.parent is None]
        if abs(float(args.yaw_deg)) > 1e-6:
            yaw_rad = math.radians(float(args.yaw_deg))
            for r_obj in root_objs:
                r_obj.rotation_euler.z += yaw_rad
            bpy.context.view_layer.update()
            initial_after_yaw = _compute_world_bounds_and_counts(mesh_objs)
        else:
            initial_after_yaw = initial_bounds

        cur_h = float(initial_after_yaw["dimensions"][2])
        if cur_h < 1e-6:
            raise RuntimeError(f"模型高度异常接近 0: {cur_h}")
        scale_factor = target_height_m / cur_h
        for r_obj in root_objs:
            r_obj.scale = (
                r_obj.scale.x * scale_factor,
                r_obj.scale.y * scale_factor,
                r_obj.scale.z * scale_factor,
            )
            r_obj.location = (
                r_obj.location.x * scale_factor,
                r_obj.location.y * scale_factor,
                r_obj.location.z * scale_factor,
            )
        bpy.context.view_layer.update()
        scaled_bounds = _compute_world_bounds_and_counts(mesh_objs)
        shift_x = -float(scaled_bounds["center"][0])
        shift_y = -float(scaled_bounds["center"][1])
        shift_z = -float(scaled_bounds["min"][2])
        for r_obj in root_objs:
            r_obj.location.x += shift_x
            r_obj.location.y += shift_y
            r_obj.location.z += shift_z
        bpy.context.view_layer.update()

        bpy.ops.object.select_all(action="DESELECT")
        for obj in export_col.objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = mesh_objs[0]
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        bpy.context.view_layer.update()

        norm_bounds = _compute_world_bounds_and_counts(mesh_objs)
        norm_bounds["front_axis"] = "-Y"
        norm_bounds["yaw_deg_applied"] = float(args.yaw_deg)
        _log_line(local_log, f"归一化包围盒 (target={target_height_m}m): {json.dumps(norm_bounds, ensure_ascii=False)}")

        # Roughness 统计与温和下限钳制
        roughness_reports = _calibrate_materials_roughness(
            mesh_objs=mesh_objs,
            min_roughness_floor=min_roughness_floor,
            log_path=local_log,
        )

        # Cycles GPU/AgX 配置
        device_info = _configure_cycles_and_color(
            scene=scene,
            samples=int(args.samples),
            render_res=int(args.render_res),
            allow_cpu=bool(args.allow_cpu),
        )
        _log_line(local_log, f"Cycles 配置: {json.dumps(device_info, ensure_ascii=False)}")

        world_info = _setup_world_hdri_or_fallback(scene, hdri_path, qc_col, local_log)

        # 在 QC_ONLY 集合创建 Z=0 Shadow Catcher（严格排除导出）
        bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0.0, 0.0, 0.0))
        catcher = bpy.context.active_object
        catcher.name = "QC_ShadowCatcher"
        catcher.is_shadow_catcher = True
        for col in list(catcher.users_collection):
            col.objects.unlink(catcher)
        qc_col.objects.link(catcher)

        # 导出 EXPORT_MESH 至 04_blender/prop_final.glb（Draco + WEBP）
        final_glb = local_blender_dir / "prop_final.glb"
        export_info = _export_draco_webp_glb(export_col, qc_col, final_glb, local_log)
        exported_size_bytes = export_info["size_bytes"]
        exported_size_mb = round(exported_size_bytes / (1024.0 * 1024.0), 3)
        size_over_limit = exported_size_mb > float(args.max_glb_mb)
        size_advisory = (
            f"导出后 GLB 体积 ({exported_size_mb:.2f} MB) 超过核显秒开阈值 ({args.max_glb_mb:.1f} MB)。"
            "本次按契约未擅自减面，如需瘦身请在拍板后确认是否开启轻度减面或贴图降采样（如 8K→4K/2K）。"
            if size_over_limit
            else None
        )
        _log_line(
            local_log,
            f"体积变化: {raw_size_mb:.2f} MB -> {exported_size_mb:.2f} MB | 面数={norm_bounds['triangles']}"
            + (f" | 提示: {size_advisory}" if size_advisory else ""),
        )

        # 5 固定诊断机位 Cycles 透明渲染
        cam_records = _create_qc_cameras(norm_bounds, qc_col)
        cam_meta_list: List[Dict[str, Any]] = []
        grid_tiles: List[Tuple[str, np.ndarray]] = []
        for rec in cam_records:
            scene.camera = rec["obj"]
            alpha_png = local_raw_alpha_dir / f"{rec['name']}.png"
            scene.render.filepath = str(alpha_png)
            t_cam = time.monotonic()
            bpy.ops.render.render(write_still=True)
            cam_elapsed = round(time.monotonic() - t_cam, 3)
            _log_line(local_log, f"渲染完成 {rec['name']}: {alpha_png.name} ({cam_elapsed}s)")
            rgba_td = _load_png_top_down_rgba(alpha_png)
            grid_tiles.append((rec["label"], rgba_td))
            cam_meta_list.append(
                {
                    "name": rec["name"],
                    "label": rec["label"],
                    "location": rec["location"],
                    "target": rec["target"],
                    "lens_mm": rec["lens_mm"],
                    "sensor_width": rec["sensor_width"],
                    "alpha_png": f"05_renders_qc/raw_alpha/{rec['name']}.png",
                    "render_elapsed_sec": cam_elapsed,
                }
            )

        # 合成中性灰 #808080 诊断拼图 render_qc_r1.jpg
        rough_p50_str = (
            f"{roughness_reports[0]['before']['p50']:.3f} ({roughness_reports[0]['action']})"
            if roughness_reports
            else "N/A"
        )
        header_txt = f"{args.project} | CYCLES {device_info['backend']} | {norm_bounds['triangles']} TRIS | {exported_size_mb:.2f}MB"
        summary_lines = [
            f"RAW GLB : {raw_size_mb:.2f} MB",
            f"OUT GLB : {exported_size_mb:.2f} MB",
            f"TRIS    : {norm_bounds['triangles']}",
            f"HEIGHT  : {norm_bounds['dimensions'][2]:.4f} M",
            f"ROUGH50 : {roughness_reports[0]['before']['p50']:.3f}" if roughness_reports else "ROUGH50 : N/A",
            f"ROUGHACT: {'SKIP MATTE' if roughness_reports and roughness_reports[0]['action']=='skipped_already_matte' else 'CHECK'}",
            f"HDRI    : {default_hdri_id if world_info['mode']=='hdri' else 'FALLBACK'}",
            f"SAMPLES : {args.samples} ({args.render_res}PX)",
            f"OVER25MB: {'YES' if size_over_limit else 'NO'}",
        ]
        canvas = build_qc_grid_canvas(
            tiles=grid_tiles,
            header_text=header_txt,
            summary_lines=summary_lines,
            max_width=DEFAULT_GRID_MAX_WIDTH,
        )
        grid_jpg = local_qc_dir / "render_qc_r1.jpg"
        grid_w, grid_h = _save_grid_jpeg_via_blender(canvas, grid_jpg, DEFAULT_GRID_JPEG_QUALITY)
        _log_line(local_log, f"已生成诊断拼图: {grid_jpg.name} ({grid_w}x{grid_h}, {grid_jpg.stat().st_size} bytes)")

        elapsed_total = round(time.monotonic() - t_total, 3)
        pipeline_meta: Dict[str, Any] = {
            "schema_version": "2.0",
            "project_id": args.project,
            "generated_at": now_iso(),
            "blender_version": bpy.app.version_string,
            "inputs_hash": inputs_hash,
            "input_glb": input_glb_rel,
            "output_glb": "04_blender/prop_final.glb",
            "render_qc_grid": "05_renders_qc/render_qc_r1.jpg",
            "render_qc_grid_size": [grid_w, grid_h],
            "render_qc_grid_bytes": int(grid_jpg.stat().st_size),
            "raw_glb_bytes": raw_size_bytes,
            "raw_glb_mb": raw_size_mb,
            "exported_glb_bytes": exported_size_bytes,
            "exported_glb_mb": exported_size_mb,
            "compression_ratio": round(exported_size_bytes / max(1, raw_size_bytes), 4),
            "size_over_25mb": size_over_limit,
            "size_advisory": size_advisory,
            "initial_bounds": initial_bounds,
            "normalized_bounds": norm_bounds,
            "roughness_calibration": roughness_reports,
            "export_info": export_info,
            "cycles": device_info,
            "world": world_info,
            "cameras": cam_meta_list,
            "elapsed_total_sec": elapsed_total,
            "log_path": "logs/blender_prop_pipeline.log",
        }
        write_json_durable(local_blender_dir / "pipeline_meta.json", pipeline_meta)

        scratchpad.sync_out(["04_blender", "05_renders_qc", "logs"])
        record_stage_success(
            state_path=paths["stage_state"],
            project_id=args.project,
            stage="blender_prop_pipeline",
            inputs_hash=inputs_hash,
            outputs={
                "prop_final_glb": "04_blender/prop_final.glb",
                "pipeline_meta": "04_blender/pipeline_meta.json",
                "render_qc_grid": "05_renders_qc/render_qc_r1.jpg",
                "log_path": "logs/blender_prop_pipeline.log",
            },
            meta={
                "triangles": norm_bounds["triangles"],
                "raw_glb_mb": raw_size_mb,
                "exported_glb_mb": exported_size_mb,
                "size_over_25mb": size_over_limit,
                "roughness_summary": rough_p50_str,
                "elapsed_total_sec": elapsed_total,
            },
        )

        return {
            "ok": True,
            "stage": "blender_prop_pipeline",
            "project_id": args.project,
            "blender_version": bpy.app.version_string,
            "device": device_info["backend"],
            "triangles": norm_bounds["triangles"],
            "raw_glb_mb": raw_size_mb,
            "exported_glb_mb": exported_size_mb,
            "size_over_25mb": size_over_limit,
            "size_advisory": size_advisory,
            "roughness_calibration": [
                {
                    "material": r["material"],
                    "action": r["action"],
                    "p50": r["before"]["p50"],
                    "mean": r["before"]["mean"],
                }
                for r in roughness_reports
            ],
            "grid_path": "05_renders_qc/render_qc_r1.jpg",
            "grid_size": [grid_w, grid_h],
            "prop_final_glb": "04_blender/prop_final.glb",
            "pipeline_meta": "04_blender/pipeline_meta.json",
            "elapsed_total_sec": elapsed_total,
            "log_path": "logs/blender_prop_pipeline.log",
        }
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        _log_line(local_log, f"FATAL: {err_msg}\n{traceback.format_exc()}")
        try:
            scratchpad.sync_out(["logs"])
        except Exception:
            pass
        _, halted = record_stage_failure(
            state_path=paths["stage_state"],
            project_id=args.project,
            stage="blender_prop_pipeline",
            error_msg=err_msg,
            inputs_hash=inputs_hash,
        )
        raise _PipelineFailure(err_msg, tail_lines=_tail_lines(local_log, 30), halted=halted) from exc
    finally:
        scratchpad.cleanup()


class _PipelineFailure(RuntimeError):
    def __init__(self, message: str, tail_lines: List[str], halted: bool) -> None:
        super().__init__(message)
        self.tail_lines = tail_lines
        self.halted = halted


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 单品校准/导出/诊断渲染脚本")
    parser.add_argument("--project", required=True, help="项目 ID（如 prop_bunny_v2）")
    parser.add_argument("--drive-root", default=DEFAULT_DRIVE_ROOT, help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）")
    parser.add_argument("--work-root", default=None, help="覆盖本地高速暂存根目录")
    parser.add_argument("--input-glb", default=None, help="可选：相对项目根目录的输入 GLB 路径")
    parser.add_argument("--hdri-path", default=None, help="可选：显式指定 HDRI 文件路径")
    parser.add_argument("--yaw-deg", type=float, default=0.0, help="绕 Z 轴额外旋转角度（默认 0）")
    parser.add_argument("--samples", type=int, default=24, help="Cycles 诊断渲染采样数（默认 24）")
    parser.add_argument("--render-res", type=int, default=640, help="单机位渲染边长（默认 640）")
    parser.add_argument("--max-glb-mb", type=float, default=DEFAULT_MAX_GLB_MB, help="核显体积告警阈值 MB（默认 25）")
    parser.add_argument("--allow-cpu", action="store_true", help="无 GPU 时允许回退 CPU 执行")
    parser.add_argument("--force", action="store_true", help="忽略 stage_state.json 断点缓存强制重跑")
    parser.add_argument("--dry-run", action="store_true", help="仅检查配置与输入，不执行渲染导出")
    return parser.parse_args(_parse_cli_after_double_dash() if argv is None else argv)


def main() -> int:
    args = _parse_args()
    try:
        summary = run_pipeline(args)
        emit_json_summary(summary)
        return 0
    except _PipelineFailure as exc:
        emit_json_summary(
            {
                "ok": False,
                "stage": "blender_prop_pipeline",
                "error": str(exc),
                "halted_for_human": exc.halted,
                "tail_lines": exc.tail_lines,
            },
            stream=sys.stderr,
        )
        return 2 if exc.halted else 1
    except CircuitBreakerError as exc:
        emit_json_summary(
            {
                "ok": False,
                "stage": "blender_prop_pipeline",
                "error": str(exc),
                "halted_for_human": True,
            },
            stream=sys.stderr,
        )
        return 2
    except Exception as exc:
        emit_json_summary(
            {"ok": False, "stage": "blender_prop_pipeline", "error": str(exc)},
            stream=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
