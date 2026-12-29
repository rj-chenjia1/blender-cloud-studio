"""blender-cloud-studio V2 多视角预处理脚本（步骤 1/3：仅实现 object_multiview 模式）。

核心流程：
1. 调用 validators.py 校验 project.yaml 与 01_raw/photos_multiview/mv_* 命名并取得规范视角顺序。
2. 强制 U2NET_HOME -> <drive_root>/00_shared/tools/models_cache，杜绝重复下载。
3. 通过 rembg 调用免鉴权 birefnet-general（失败自动降级 isnet-general-use；严禁 RMBG-2.0 等需鉴权模型）。
4. 保留双马尾细发丝与半透明琥珀发环的低阈值连通域筛选 + 轻微边缘去杂色溢出（defringe）。
5. 按外接框统一居中缩放至正方形浅灰底画幅 75%，输出 02_preprocessed/mv_<view>.png。
6. 拼出压缩预览图 02_preprocessed/multiview_grid.jpg（宽<=1920，JPEG 质量 82）与 qc_report.json。
7. 经 LocalScratchpad 在本地盘执行并原子回传 Drive，完整日志落盘 logs/preprocess_capture.log，
   控制台仅输出精简 JSON 摘要与失败末 30 行。
"""

from __future__ import annotations

import argparse
import gc
import math
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.validators import CANONICAL_VIEW_ORDER, ValidationError, validate_project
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

ALLOWED_REMBG_MODELS: Tuple[str, ...] = ("birefnet-general", "isnet-general-use")
BLOCKED_MODEL_SUBSTRINGS: Tuple[str, ...] = ("rmbg", "bria")

DEFAULT_CANVAS_SIZE = 1024
DEFAULT_FILL_RATIO = 0.75
DEFAULT_BG_COLOR_RGB: Tuple[int, int, int] = (232, 232, 232)
DEFAULT_GRID_MAX_WIDTH = 1920
DEFAULT_GRID_JPEG_QUALITY = 82


def _validate_model_name(model_name: str) -> str:
    """校验分割模型名称：禁止需 HF Token 鉴权的受限模型（如 RMBG-2.0）。"""
    cleaned = str(model_name or "").strip().lower()
    if any(tok in cleaned for tok in BLOCKED_MODEL_SUBSTRINGS):
        raise ValueError(
            f"模型 {model_name!r} 属于禁用/需鉴权受限模型（严禁 RMBG-2.0）。"
            f"仅允许免 Token 模型: {', '.join(ALLOWED_REMBG_MODELS)}。"
        )
    if cleaned not in ALLOWED_REMBG_MODELS:
        raise ValueError(
            f"不支持的分割模型 {model_name!r}，仅允许: {', '.join(ALLOWED_REMBG_MODELS)}。"
        )
    return cleaned


def _log_line(log_path: Path, msg: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {msg}\n")
        fh.flush()


def _tail_lines(log_path: Path, n: int = 30) -> List[str]:
    if not log_path.is_file():
        return []
    return log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]


def _has_working_nvidia_gpu() -> bool:
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi:
        return False
    try:
        res = subprocess.run([nvsmi], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return res.returncode == 0
    except Exception:
        return False


def _select_ort_providers() -> List[str]:
    import onnxruntime as ort

    available = ort.get_available_providers()
    if "CUDAExecutionProvider" in available and _has_working_nvidia_gpu():
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


def _create_rembg_session(model_name: str, log_path: Path) -> Tuple[Any, List[str]]:
    """创建内存安全的 rembg ONNX 会话。"""
    import onnxruntime as ort
    from rembg import new_session

    providers = _select_ort_providers()
    sess_opts = ort.SessionOptions()
    sess_opts.enable_cpu_mem_arena = False
    sess_opts.enable_mem_pattern = False
    sess_opts.intra_op_num_threads = min(4, os.cpu_count() or 2)
    sess_opts.inter_op_num_threads = 1

    _log_line(log_path, f"加载 rembg 会话: model={model_name}, providers={providers}")
    try:
        session = new_session(model_name, sess_opts=sess_opts, providers=providers)
    except TypeError:
        session = new_session(model_name)
    return session, providers


def _filter_subject_mask(rgba_img: Any) -> Any:
    """低阈值连通域清理：保留中心主体、双马尾细发丝与半透明琥珀发环，剔除边缘孤立噪点。"""
    import cv2
    import numpy as np
    from PIL import Image

    arr = np.array(rgba_img.convert("RGBA"), copy=True)
    alpha = arr[:, :, 3]
    h, w = alpha.shape

    # 低阈值 alpha >= 16 以保住发梢与半透明琥珀发环
    mask = (alpha >= 16).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num_labels <= 1:
        return Image.fromarray(arr, mode="RGBA")

    cx0, cx1 = int(0.15 * w), int(0.85 * w)
    cy0, cy1 = int(0.10 * h), int(0.92 * h)
    center_slice = labels[cy0:cy1, cx0:cx1]

    best_lbl = 0
    best_area = -1
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if np.any(center_slice == lbl) and area > best_area:
            best_area = area
            best_lbl = lbl

    if best_lbl == 0:
        areas = [int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, num_labels)]
        best_lbl = 1 + int(np.argmax(areas))

    main_mask = (labels == best_lbl).astype(np.uint8)
    radius = max(60, int(0.08 * max(h, w)))
    ksize = radius * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
    near_main = cv2.dilate(main_mask, kernel)

    keep = main_mask.copy()
    for lbl in range(1, num_labels):
        if lbl == best_lbl:
            continue
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 15:
            continue
        x_l = int(stats[lbl, cv2.CC_STAT_LEFT])
        y_t = int(stats[lbl, cv2.CC_STAT_TOP])
        x_r = x_l + int(stats[lbl, cv2.CC_STAT_WIDTH])
        # 底座常靠近底边，仅拦截碰触左/右/顶三边的孤立背景碎片
        if x_l <= 2 or x_r >= (w - 2) or y_t <= 2:
            continue
        comp = (labels == lbl).astype(np.uint8)
        if np.any((comp & near_main) > 0):
            keep |= comp

    cleaned_alpha = np.where(keep > 0, alpha, 0)
    cleaned_alpha = np.where(cleaned_alpha < 8, 0, cleaned_alpha).astype(np.uint8)
    arr[:, :, 3] = cleaned_alpha
    return Image.fromarray(arr, mode="RGBA")


def _recover_consistent_base_mask(rgb_img: Any, rgba_img: Any) -> Tuple[Any, int]:
    """在均匀深色影棚布背景上，按 Lab 色差补回被模型漏抠/误吃一半的连通白色底座。"""
    import cv2
    import numpy as np
    from PIL import Image

    rgb_arr = np.array(rgb_img.convert("RGB"))
    rgba_arr = np.array(rgba_img.convert("RGBA"), copy=True)
    alpha = rgba_arr[:, :, 3]
    h, w = alpha.shape

    # 采样中下部左右两侧背景带（排除前景像素）
    y_bg0, y_bg1 = int(0.45 * h), int(0.85 * h)
    x_left_end = int(0.14 * w)
    x_right_start = int(0.86 * w)

    left_mask = alpha[y_bg0:y_bg1, :x_left_end] < 8
    right_mask = alpha[y_bg0:y_bg1, x_right_start:] < 8

    lab = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2LAB).astype(np.float32)
    samples_l = lab[y_bg0:y_bg1, :x_left_end][left_mask]
    samples_r = lab[y_bg0:y_bg1, x_right_start:][right_mask]
    if samples_l.size == 0 and samples_r.size == 0:
        return rgba_img.convert("RGBA"), 0
    if samples_l.size == 0:
        samples = samples_r
    elif samples_r.size == 0:
        samples = samples_l
    else:
        samples = np.concatenate([samples_l, samples_r], axis=0)

    if samples.shape[0] < 2000:
        return rgba_img.convert("RGBA"), 0

    bg_med = np.median(samples, axis=0)
    bg_dist = np.linalg.norm(samples - bg_med[None, :], axis=1)
    p95 = float(np.percentile(bg_dist, 95))
    # 杂乱/非均匀背景直接跳过，绝不误拉背景
    if p95 >= 48.0:
        return rgba_img.convert("RGBA"), 0

    subj_mask = (alpha >= 128).astype(np.uint8)
    ys, xs = np.where(subj_mask > 0)
    if xs.size == 0:
        return rgba_img.convert("RGBA"), 0

    sx0, sx1 = int(xs.min()), int(xs.max()) + 1
    sy0, sy1 = int(ys.min()), int(ys.max()) + 1

    y_start = max(int(sy0 + 0.72 * (sy1 - sy0)), int(0.75 * h))
    x_start = max(0, sx0 - int(0.25 * w))
    x_end = min(w, sx1 + int(0.25 * w))
    if y_start >= h or x_start >= x_end:
        return rgba_img.convert("RGBA"), 0

    dist = np.linalg.norm(lab - bg_med[None, None, :], axis=2)
    t_hi = max(55.0, p95 * 1.75)
    t_lo = max(35.0, t_hi - 16.0)

    cand = np.zeros((h, w), dtype=np.uint8)
    cand[y_start:h, x_start:x_end] = (dist[y_start:h, x_start:x_end] > t_hi).astype(np.uint8)

    k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, k5)
    cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, k5)

    k11 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    near_subject = cv2.dilate(subj_mask, k11)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(cand, connectivity=8)
    kept = np.zeros((h, w), dtype=np.uint8)
    kept_any = False
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 500:
            continue
        x_l = int(stats[lbl, cv2.CC_STAT_LEFT])
        x_r = x_l + int(stats[lbl, cv2.CC_STAT_WIDTH])
        if x_l <= 2 or x_r >= (w - 2):
            continue
        comp = (labels == lbl).astype(np.uint8)
        if np.any((comp & near_subject) > 0):
            kept |= comp
            kept_any = True

    if not kept_any:
        return rgba_img.convert("RGBA"), 0

    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    interior = cv2.erode(kept, k3)
    rim_ring = (cv2.dilate(kept, k5) > 0) & (interior == 0)

    recovered_alpha = np.zeros((h, w), dtype=np.uint8)
    recovered_alpha[interior > 0] = 255
    ramp = np.clip((dist - t_lo) / max(t_hi - t_lo, 1.0) * 255.0, 0.0, 255.0).astype(np.uint8)
    recovered_alpha[rim_ring] = ramp[rim_ring]

    gain_mask = recovered_alpha > alpha
    recovered_px = int(np.sum(gain_mask))
    if recovered_px == 0:
        return rgba_img.convert("RGBA"), 0

    rgba_arr[:, :, :3] = np.where(gain_mask[:, :, None], rgb_arr, rgba_arr[:, :, :3])
    rgba_arr[:, :, 3] = np.maximum(alpha, recovered_alpha)
    return Image.fromarray(rgba_arr, mode="RGBA"), recovered_px


def _defringe_rgba(rgba_img: Any) -> Tuple[Any, int]:
    """轻微去边缘杂色溢出：仅在半透明边缘带向近邻不透明前景色轻度回拉，保留内部与发环通透感。"""
    import cv2
    import numpy as np
    from PIL import Image

    arr = np.array(rgba_img.convert("RGBA"), dtype=np.float32)
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3]

    fg_w = (alpha >= 225).astype(np.float32)
    rgb_w = rgb * fg_w[:, :, None]

    # 双尺度归一化前景色彩外推
    num_s1 = cv2.GaussianBlur(rgb_w, (0, 0), sigmaX=3.0, sigmaY=3.0)
    den_s1 = cv2.GaussianBlur(fg_w, (0, 0), sigmaX=3.0, sigmaY=3.0)
    num_s2 = cv2.GaussianBlur(rgb_w, (0, 0), sigmaX=9.0, sigmaY=9.0)
    den_s2 = cv2.GaussianBlur(fg_w, (0, 0), sigmaX=9.0, sigmaY=9.0)

    fg_est_s1 = num_s1 / np.maximum(den_s1[:, :, None], 1e-6)
    fg_est_s2 = num_s2 / np.maximum(den_s2[:, :, None], 1e-6)
    fg_est = np.where(den_s1[:, :, None] > 0.05, fg_est_s1, fg_est_s2)
    den_any = np.maximum(den_s1, den_s2)

    fringe_mask = (alpha >= 8.0) & (alpha < 235.0) & (den_any > 0.05)
    adjusted_count = int(np.sum(fringe_mask))
    if adjusted_count == 0:
        return rgba_img.convert("RGBA"), 0

    blend_w = (0.65 * (1.0 - alpha / 255.0))[:, :, None]
    rgb_clean = np.where(
        fringe_mask[:, :, None],
        (1.0 - blend_w) * rgb + blend_w * fg_est,
        rgb,
    )
    out = arr.copy()
    out[:, :, :3] = np.clip(rgb_clean, 0.0, 255.0)
    return Image.fromarray(out.astype(np.uint8), mode="RGBA"), adjusted_count


def _center_and_composite(
    rgba_img: Any,
    canvas_size: int = DEFAULT_CANVAS_SIZE,
    fill_ratio: float = DEFAULT_FILL_RATIO,
    bg_color_rgb: Sequence[int] = DEFAULT_BG_COLOR_RGB,
) -> Tuple[Any, Dict[str, Any]]:
    """按外接框统一居中缩放至画幅 fill_ratio，合成至正方形浅灰底 RGB 图。"""
    import numpy as np
    from PIL import Image

    arr = np.array(rgba_img.convert("RGBA"))
    alpha = arr[:, :, 3]
    raw_h, raw_w = alpha.shape

    ys, xs = np.where(alpha >= 20)
    if xs.size == 0:
        ys, xs = np.where(alpha > 0)
    if xs.size == 0:
        raise RuntimeError("抠图后未检测到有效前景像素（alpha 全为空）。")

    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    bw = max(1, x1 - x0)
    bh = max(1, y1 - y0)
    max_dim = max(bw, bh)

    target_dim = max(1, int(round(canvas_size * fill_ratio)))
    scale = target_dim / float(max_dim)
    new_w = max(1, min(canvas_size, int(round(bw * scale))))
    new_h = max(1, min(canvas_size, int(round(bh * scale))))

    crop_rgba = rgba_img.convert("RGBA").crop((x0, y0, x1, y1))
    resized_rgba = crop_rgba.resize((new_w, new_h), Image.Resampling.LANCZOS)

    bg_tuple = (int(bg_color_rgb[0]), int(bg_color_rgb[1]), int(bg_color_rgb[2]), 255)
    canvas = Image.new("RGBA", (canvas_size, canvas_size), bg_tuple)
    paste_x = (canvas_size - new_w) // 2
    paste_y = (canvas_size - new_h) // 2
    canvas.alpha_composite(resized_rgba, dest=(paste_x, paste_y))

    clipped_borders: List[str] = []
    if x0 <= 1:
        clipped_borders.append("left")
    if x1 >= raw_w - 1:
        clipped_borders.append("right")
    if y0 <= 1:
        clipped_borders.append("top")
    if y1 >= raw_h - 1:
        clipped_borders.append("bottom")

    meta = {
        "raw_size": [raw_w, raw_h],
        "fg_bbox_raw": [x0, y0, x1, y1],
        "fg_area_ratio_raw": round(float(np.sum(alpha >= 20)) / float(raw_w * raw_h), 4),
        "fg_fill_ratio_output": round(float(max(new_w, new_h)) / float(canvas_size), 4),
        "paste_box_output": [paste_x, paste_y, paste_x + new_w, paste_y + new_h],
        "fg_clipped_border": clipped_borders,
    }
    return canvas.convert("RGB"), meta


def _compute_fg_qc_metrics(rgba_img: Any, bbox_raw: List[int]) -> Dict[str, Any]:
    """基于原始前景掩码统计清晰度（Laplacian 方差）与过曝/欠曝占比。"""
    import cv2
    import numpy as np

    arr = np.array(rgba_img.convert("RGBA"))
    x0, y0, x1, y1 = bbox_raw
    crop = arr[y0:y1, x0:x1]
    crop_rgb = crop[:, :, :3]
    crop_alpha = crop[:, :, 3]
    fg_mask = crop_alpha >= 128

    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY)
    lap = cv2.Laplacian(gray, cv2.CV_64F)
    sharpness = float(lap[fg_mask].var()) if np.any(fg_mask) else float(lap.var())

    if np.any(fg_mask):
        fg_luma = gray[fg_mask]
        overexposed = float(np.mean(fg_luma > 250))
        underexposed = float(np.mean(fg_luma < 5))
    else:
        overexposed = 0.0
        underexposed = 0.0

    return {
        "sharpness_laplacian": round(sharpness, 2),
        "fg_overexposed_ratio": round(overexposed, 4),
        "fg_underexposed_ratio": round(underexposed, 4),
    }


def _load_label_font(size: int = 16) -> Any:
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _build_multiview_grid(
    ordered_views: List[Tuple[str, Path, Dict[str, Any]]],
    dst_path: Path,
    project_id: str,
    model_used: str,
    fill_ratio: float = DEFAULT_FILL_RATIO,
    max_width: int = DEFAULT_GRID_MAX_WIDTH,
    jpeg_quality: int = DEFAULT_GRID_JPEG_QUALITY,
) -> Dict[str, Any]:
    """生成压缩多视角对比拼图（宽<=1920，JPEG 质量 82）。"""
    from PIL import Image, ImageDraw

    n = len(ordered_views)
    cols = min(4, max(1, n))
    rows = max(1, math.ceil(n / cols))
    pad = 16
    header_h = 46
    label_h = 30

    tile_w = min(460, (max_width - (cols + 1) * pad) // cols)
    tile_h = tile_w
    grid_w = cols * tile_w + (cols + 1) * pad
    grid_h = header_h + rows * (tile_h + label_h) + (rows + 1) * pad

    sheet = Image.new("RGB", (grid_w, grid_h), (242, 244, 247))
    draw = ImageDraw.Draw(sheet)
    title_font = _load_label_font(18)
    label_font = _load_label_font(14)

    title_text = (
        f"{project_id}  |  object_multiview ({n} views)  |  model: {model_used}  |  "
        f"fill: {int(round(fill_ratio * 100))}%"
    )
    draw.rectangle([0, 0, grid_w, header_h], fill=(32, 36, 44))
    draw.text((pad, 13), title_text, fill=(244, 246, 250), font=title_font)

    for idx, (view_key, png_path, metrics) in enumerate(ordered_views):
        r = idx // cols
        c = idx % cols
        x = pad + c * (tile_w + pad)
        y = header_h + pad + r * (tile_h + label_h + pad)

        tile_img = Image.open(png_path).convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        sheet.paste(tile_img, (x, y))
        draw.rectangle([x, y, x + tile_w, y + tile_h], outline=(196, 200, 208), width=1)

        strip_y = y + tile_h
        draw.rectangle([x, strip_y, x + tile_w, strip_y + label_h], fill=(42, 46, 54))
        fill_pct = float(metrics.get("fg_fill_ratio_output", 0.0)) * 100.0
        sharp = float(metrics.get("sharpness_laplacian", 0.0))
        label = f"mv_{view_key} | fill {fill_pct:.1f}% | sharp {sharp:.0f}"
        draw.text((x + 8, strip_y + 7), label, fill=(236, 239, 244), font=label_font)

    if sheet.width > max_width:
        scale = max_width / float(sheet.width)
        new_h = max(1, int(round(sheet.height * scale)))
        sheet = sheet.resize((max_width, new_h), Image.Resampling.LANCZOS)

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dst_path, format="JPEG", quality=int(jpeg_quality), optimize=True, subsampling=2)
    return {
        "path": "02_preprocessed/multiview_grid.jpg",
        "width": sheet.width,
        "height": sheet.height,
        "cols": cols,
        "rows": rows,
        "jpeg_quality": int(jpeg_quality),
        "size_bytes": dst_path.stat().st_size,
    }


def _process_single_view(
    view_key: str,
    src_path: Path,
    dst_png: Path,
    session: Any,
    canvas_size: int,
    fill_ratio: float,
    bg_color_rgb: Sequence[int],
) -> Dict[str, Any]:
    from PIL import Image, ImageOps
    from rembg import remove

    t0 = time.monotonic()
    with Image.open(src_path) as raw_im:
        rgb_img = ImageOps.exif_transpose(raw_im).convert("RGB")

    rgba_raw = remove(rgb_img, session=session)
    rgba_kept = _filter_subject_mask(rgba_raw)
    rgba_kept, base_recovered_px = _recover_consistent_base_mask(rgb_img, rgba_kept)
    rgba_clean, defringe_px = _defringe_rgba(rgba_kept)
    out_rgb, geo_meta = _center_and_composite(
        rgba_clean,
        canvas_size=canvas_size,
        fill_ratio=fill_ratio,
        bg_color_rgb=bg_color_rgb,
    )
    qc_meta = _compute_fg_qc_metrics(rgba_clean, geo_meta["fg_bbox_raw"])

    dst_png.parent.mkdir(parents=True, exist_ok=True)
    out_rgb.save(dst_png, format="PNG")
    elapsed = time.monotonic() - t0

    warnings: List[str] = []
    if qc_meta["sharpness_laplacian"] < 30.0:
        warnings.append(f"清晰度偏低 (laplacian={qc_meta['sharpness_laplacian']:.1f})")
    if qc_meta["fg_overexposed_ratio"] > 0.15:
        warnings.append(f"前景高光过曝偏高 ({qc_meta['fg_overexposed_ratio'] * 100:.1f}%)")
    if qc_meta["fg_underexposed_ratio"] > 0.15:
        warnings.append(f"前景欠曝偏高 ({qc_meta['fg_underexposed_ratio'] * 100:.1f}%)")
    if geo_meta["fg_clipped_border"]:
        warnings.append(f"主体外接框触及原图边界: {','.join(geo_meta['fg_clipped_border'])}")

    return {
        "view": view_key,
        "source": f"01_raw/photos_multiview/{src_path.name}",
        "output": f"02_preprocessed/mv_{view_key}.png",
        "output_size": [canvas_size, canvas_size],
        "output_size_bytes": dst_png.stat().st_size,
        "base_recovered_pixels": base_recovered_px,
        "defringe_pixels_adjusted": defringe_px,
        "elapsed_sec": round(elapsed, 3),
        **geo_meta,
        **qc_meta,
        "warnings": warnings,
    }


def _order_view_items(view_map: Dict[str, Path]) -> List[Tuple[str, Path]]:
    ordered: List[Tuple[str, Path]] = []
    for k in CANONICAL_VIEW_ORDER:
        if k in view_map:
            ordered.append((k, view_map[k]))
    for k in sorted(view_map.keys()):
        if k not in CANONICAL_VIEW_ORDER:
            ordered.append((k, view_map[k]))
    return ordered


def preprocess_object_multiview(
    project_id: str,
    drive_root: str | Path = DEFAULT_DRIVE_ROOT,
    work_root: Optional[str | Path] = None,
    mode: str = "object_multiview",
    canvas_size_override: Optional[int] = None,
    fill_ratio_override: Optional[float] = None,
    preferred_model_override: Optional[str] = None,
    fallback_model_override: Optional[str] = None,
    force: bool = False,
    dry_run: bool = False,
    cleanup_scratchpad: bool = True,
) -> Dict[str, Any]:
    """执行 object_multiview 预处理主流程并返回精简摘要字典。"""
    if mode != "object_multiview":
        raise ValueError(f"步骤 1/3 仅支持 mode='object_multiview'，收到: {mode!r}。")

    val = validate_project(drive_root=drive_root, project_id=project_id, require_multiview=True)
    cfg = val["config"]
    view_map: Dict[str, Path] = val["view_map"]
    ordered_inputs = _order_view_items(view_map)

    paths = get_v2_paths(drive_root, project_id)
    ensure_shared_dirs(paths["drive_root"])
    ensure_project_dirs(paths["drive_root"], project_id)

    pre_cfg = cfg.get("preprocess") if isinstance(cfg.get("preprocess"), dict) else {}
    preferred_model = _validate_model_name(
        preferred_model_override or pre_cfg.get("preferred_model", "birefnet-general")
    )
    fallback_model = _validate_model_name(
        fallback_model_override or pre_cfg.get("fallback_model", "isnet-general-use")
    )
    canvas_size = int(canvas_size_override or pre_cfg.get("canvas_size", DEFAULT_CANVAS_SIZE))
    fill_ratio = float(fill_ratio_override if fill_ratio_override is not None else pre_cfg.get("subject_fill_ratio", DEFAULT_FILL_RATIO))
    bg_color_rgb = pre_cfg.get("bg_color_rgb", list(DEFAULT_BG_COLOR_RGB))
    grid_max_width = int(pre_cfg.get("grid_max_width", DEFAULT_GRID_MAX_WIDTH))
    grid_jpeg_quality = int(pre_cfg.get("grid_jpeg_quality", DEFAULT_GRID_JPEG_QUALITY))

    if canvas_size < 128 or canvas_size > 4096:
        raise ValueError(f"canvas_size 必须在 [128, 4096] 范围内，收到: {canvas_size}")
    if not (0.3 <= fill_ratio <= 0.95):
        raise ValueError(f"fill_ratio 必须在 [0.3, 0.95] 范围内，收到: {fill_ratio}")

    # 强制指向 Drive 共享缓存目录（在 import rembg 之前设置）
    models_cache = paths["models_cache"]
    models_cache.mkdir(parents=True, exist_ok=True)
    os.environ["U2NET_HOME"] = str(models_cache)

    check_circuit_breaker(paths["stage_state"], "preprocess_capture")

    inputs_hash = compute_inputs_hash(
        [p for _, p in ordered_inputs],
        base_dir=paths["project_root"],
        extra_params={
            "mode": mode,
            "preferred_model": preferred_model,
            "fallback_model": fallback_model,
            "canvas_size": canvas_size,
            "fill_ratio": fill_ratio,
            "bg_color_rgb": list(bg_color_rgb),
            "grid_max_width": grid_max_width,
            "grid_jpeg_quality": grid_jpeg_quality,
        },
    )

    planned_rel_outputs = [f"02_preprocessed/mv_{k}.png" for k, _ in ordered_inputs] + [
        "02_preprocessed/multiview_grid.jpg",
        "02_preprocessed/qc_report.json",
    ]

    if dry_run:
        return {
            "ok": True,
            "stage": "preprocess_capture",
            "mode": mode,
            "dry_run": True,
            "project_id": project_id,
            "inputs_hash": inputs_hash,
            "u2net_home_rel": "00_shared/tools/models_cache",
            "preferred_model": preferred_model,
            "fallback_model": fallback_model,
            "view_count": len(ordered_inputs),
            "multiview_mapping": val["multiview_mapping"],
            "planned_outputs": planned_rel_outputs,
        }

    if not force and is_stage_up_to_date(
        paths["stage_state"],
        stage="preprocess_capture",
        inputs_hash=inputs_hash,
        project_root=paths["project_root"],
        required_rel_outputs=planned_rel_outputs,
    ):
        return {
            "ok": True,
            "stage": "preprocess_capture",
            "mode": mode,
            "status": "skipped_up_to_date",
            "project_id": project_id,
            "inputs_hash": inputs_hash,
            "view_count": len(ordered_inputs),
            "grid_path": "02_preprocessed/multiview_grid.jpg",
            "qc_report_path": "02_preprocessed/qc_report.json",
        }

    scratchpad = LocalScratchpad(project_id=project_id, drive_root=paths["drive_root"], work_root=work_root)
    local_log = scratchpad.local_path("logs/preprocess_capture.log")
    local_log.parent.mkdir(parents=True, exist_ok=True)
    local_pre = scratchpad.local_path("02_preprocessed")
    local_pre.mkdir(parents=True, exist_ok=True)
    t_total = time.monotonic()

    try:
        _log_line(local_log, f"开始 preprocess_capture | project={project_id} | mode={mode} | views={len(ordered_inputs)}")
        _log_line(local_log, f"U2NET_HOME={os.environ['U2NET_HOME']}")
        mv_rel = str(cfg["inputs"]["multiview_dir"]).replace("\\", "/").strip("/")
        scratchpad.stage_in([mv_rel], required=True)

        local_views: List[Tuple[str, Path]] = [
            (view_key, scratchpad.local_path(f"{mv_rel}/{src_path.name}"))
            for view_key, src_path in ordered_inputs
        ]

        model_candidates = [preferred_model]
        if fallback_model != preferred_model:
            model_candidates.append(fallback_model)

        model_used: Optional[str] = None
        fallback_used = False
        providers_used: List[str] = []
        session: Any = None
        view_reports: List[Dict[str, Any]] = []
        grid_items: List[Tuple[str, Path, Dict[str, Any]]] = []

        for idx_model, candidate in enumerate(model_candidates):
            try:
                session, providers_used = _create_rembg_session(candidate, local_log)
                tmp_reports: List[Dict[str, Any]] = []
                tmp_grid_items: List[Tuple[str, Path, Dict[str, Any]]] = []

                for view_key, local_src in local_views:
                    dst_png = local_pre / f"mv_{view_key}.png"
                    _log_line(local_log, f"处理视角 mv_{view_key} ({candidate}): {local_src.name}")
                    rep = _process_single_view(
                        view_key=view_key,
                        src_path=local_src,
                        dst_png=dst_png,
                        session=session,
                        canvas_size=canvas_size,
                        fill_ratio=fill_ratio,
                        bg_color_rgb=bg_color_rgb,
                    )
                    tmp_reports.append(rep)
                    tmp_grid_items.append((view_key, dst_png, rep))
                    _log_line(
                        local_log,
                        f"完成 mv_{view_key}: fill={rep['fg_fill_ratio_output']}, "
                        f"sharp={rep['sharpness_laplacian']}, base_px={rep['base_recovered_pixels']}, "
                        f"defringe_px={rep['defringe_pixels_adjusted']}, "
                        f"elapsed={rep['elapsed_sec']}s",
                    )
                    gc.collect()

                model_used = candidate
                fallback_used = idx_model > 0
                view_reports = tmp_reports
                grid_items = tmp_grid_items
                break
            except Exception as model_exc:
                _log_line(local_log, f"模型 {candidate} 失败:\n{traceback.format_exc()}")
                session = None
                gc.collect()
                if idx_model == len(model_candidates) - 1:
                    raise RuntimeError(
                        f"所有免鉴权分割模型均失败（最后尝试 {candidate}: {model_exc}）。"
                    ) from model_exc
                _log_line(local_log, f"自动降级至备选模型: {model_candidates[idx_model + 1]}")

        assert model_used is not None
        grid_path = local_pre / "multiview_grid.jpg"
        grid_meta = _build_multiview_grid(
            ordered_views=grid_items,
            dst_path=grid_path,
            project_id=project_id,
            model_used=model_used,
            fill_ratio=fill_ratio,
            max_width=grid_max_width,
            jpeg_quality=grid_jpeg_quality,
        )
        _log_line(
            local_log,
            f"生成拼图: {grid_path.name} ({grid_meta['width']}x{grid_meta['height']}, "
            f"{grid_meta['size_bytes']} bytes, q={grid_meta['jpeg_quality']})",
        )

        all_warnings: List[str] = list(val.get("warnings", []))
        if fallback_used:
            all_warnings.append(f"首选模型 {preferred_model} 失败，已自动降级为 {model_used}。")
        for rep in view_reports:
            for w in rep["warnings"]:
                all_warnings.append(f"mv_{rep['view']}: {w}")

        elapsed_total = round(time.monotonic() - t_total, 3)
        status = "PASS_WITH_WARNINGS" if all_warnings else "PASS"
        qc_report: Dict[str, Any] = {
            "schema_version": "2.0",
            "project_id": project_id,
            "mode": mode,
            "generated_at": now_iso(),
            "status": status,
            "inputs_hash": inputs_hash,
            "model_used": model_used,
            "preferred_model": preferred_model,
            "fallback_model": fallback_model,
            "fallback_used": fallback_used,
            "ort_providers": providers_used,
            "u2net_home_rel": "00_shared/tools/models_cache",
            "canvas_size": canvas_size,
            "target_fill_ratio": fill_ratio,
            "bg_color_rgb": [int(c) for c in bg_color_rgb],
            "view_count": len(view_reports),
            "elapsed_total_sec": elapsed_total,
            "grid": grid_meta,
            "log_path": "logs/preprocess_capture.log",
            "warnings": all_warnings,
            "views": view_reports,
        }
        qc_path = local_pre / "qc_report.json"
        write_json_durable(qc_path, qc_report)

        scratchpad.sync_out(["02_preprocessed", "logs"])
        record_stage_success(
            state_path=paths["stage_state"],
            project_id=project_id,
            stage="preprocess_capture",
            inputs_hash=inputs_hash,
            outputs={
                "multiview_pngs": [rep["output"] for rep in view_reports],
                "multiview_grid": "02_preprocessed/multiview_grid.jpg",
                "qc_report": "02_preprocessed/qc_report.json",
                "log_path": "logs/preprocess_capture.log",
            },
            meta={
                "status": status,
                "model_used": model_used,
                "fallback_used": fallback_used,
                "view_count": len(view_reports),
                "elapsed_total_sec": elapsed_total,
            },
        )

        return {
            "ok": True,
            "stage": "preprocess_capture",
            "mode": mode,
            "status": status,
            "project_id": project_id,
            "model_used": model_used,
            "fallback_used": fallback_used,
            "ort_providers": providers_used,
            "view_count": len(view_reports),
            "elapsed_total_sec": elapsed_total,
            "warnings_count": len(all_warnings),
            "grid_path": "02_preprocessed/multiview_grid.jpg",
            "grid_size": [grid_meta["width"], grid_meta["height"]],
            "qc_report_path": "02_preprocessed/qc_report.json",
            "log_path": "logs/preprocess_capture.log",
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
            project_id=project_id,
            stage="preprocess_capture",
            error_msg=err_msg,
            inputs_hash=inputs_hash,
        )
        tail = _tail_lines(local_log, 30)
        raise _PreprocessFailure(err_msg, tail_lines=tail, halted=halted) from exc
    finally:
        if cleanup_scratchpad:
            scratchpad.cleanup()


class _PreprocessFailure(RuntimeError):
    def __init__(self, message: str, tail_lines: List[str], halted: bool) -> None:
        super().__init__(message)
        self.tail_lines = tail_lines
        self.halted = halted


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 多视角预处理脚本（步骤 1/3）")
    parser.add_argument("--project", required=True, help="项目 ID（如 prop_bunny_v2）")
    parser.add_argument(
        "--drive-root",
        default=DEFAULT_DRIVE_ROOT,
        help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）",
    )
    parser.add_argument("--work-root", default=None, help="覆盖本地高速暂存根目录（默认 Colab /content/work）")
    parser.add_argument("--mode", default="object_multiview", help="预处理模式（步骤 1/3 仅支持 object_multiview）")
    parser.add_argument("--canvas-size", type=int, default=None, help="输出正方形边长（默认读 project.yaml 或 1024）")
    parser.add_argument("--fill-ratio", type=float, default=None, help="主体外接框占画幅比例（默认 0.75）")
    parser.add_argument("--preferred-model", default=None, help="首选免鉴权模型（默认 birefnet-general）")
    parser.add_argument("--fallback-model", default=None, help="降级免鉴权模型（默认 isnet-general-use）")
    parser.add_argument("--force", action="store_true", help="忽略 stage_state.json 断点缓存强制重跑")
    parser.add_argument("--dry-run", action="store_true", help="仅校验并输出计划摘要，不写入产物")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        summary = preprocess_object_multiview(
            project_id=args.project,
            drive_root=args.drive_root,
            work_root=args.work_root,
            mode=args.mode,
            canvas_size_override=args.canvas_size,
            fill_ratio_override=args.fill_ratio,
            preferred_model_override=args.preferred_model,
            fallback_model_override=args.fallback_model,
            force=args.force,
            dry_run=args.dry_run,
        )
        emit_json_summary(summary)
        return 0
    except _PreprocessFailure as exc:
        emit_json_summary(
            {
                "ok": False,
                "stage": "preprocess_capture",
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
                "stage": "preprocess_capture",
                "error": str(exc),
                "halted_for_human": True,
            },
            stream=sys.stderr,
        )
        return 2
    except (ValidationError, ValueError, OSError) as exc:
        emit_json_summary(
            {"ok": False, "stage": "preprocess_capture", "error": str(exc)},
            stream=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
