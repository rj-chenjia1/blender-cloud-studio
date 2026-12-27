"""Colab L4 端到端 3D 高斯泼溅（3DGS）重建管线（COLMAP + gsplat + PlayCanvas 单文件网页漫游）。

完全独立于 Blender v2.1 管线底座，按相同多项目隔离规范读写 Google Drive：
  输入视频：MyDrive/blender_studio/projects/<project>/inputs/*.mp4|.mov
  输出结果：MyDrive/blender_studio/projects/<project>/3dgs/
    ├── viewer_3dgs.html        （单文件离线可打开的 PlayCanvas SuperSplat 网页漫游）
    ├── scene.ply               （标准 3DGS 点云，可直接拖入 SuperSplat / Blender / PostShot）
    ├── scene.compressed.ply    （压缩版 PLY，体积缩小 ~4-6 倍）
    ├── scene.splat             （轻量 .splat 格式）
    ├── previews/               （6 视角 3DGS 渲染图 + 原图对比拼图）
    ├── status_3dgs.txt         （RUNNING / DONE / ERROR 状态回写）
    └── last_run_3dgs.log       （完整运行日志）
"""

from __future__ import annotations

import argparse
import datetime
import inspect
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from modules.scene_utils import ensure_dir, get_drive_paths, get_project_name, load_config

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm")


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _write_text_durable(path: Path, content: str) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as fh:
        fh.write(content)
        fh.flush()
        os.fsync(fh.fileno())


class _TeeLogger:
    def __init__(self, log_path: Path) -> None:
        ensure_dir(log_path.parent)
        self._fh = log_path.open("w", encoding="utf-8")

    def log(self, msg: str) -> None:
        line = f"[{_now_iso()}] {msg}\n"
        sys.stdout.write(line)
        sys.stdout.flush()
        self._fh.write(line)
        self._fh.flush()

    def close(self) -> None:
        try:
            self._fh.flush()
            os.fsync(self._fh.fileno())
        except OSError:
            pass
        self._fh.close()


def _find_input_video(inputs_dir: Path, explicit: Optional[str]) -> Path:
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return p
        cand = inputs_dir / explicit
        if cand.is_file():
            return cand
        raise FileNotFoundError(f"找不到指定视频文件: {explicit}")

    if not inputs_dir.is_dir():
        raise FileNotFoundError(f"inputs 目录不存在: {inputs_dir}")

    candidates = [
        p for p in inputs_dir.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_EXTS
    ]
    if not candidates:
        raise FileNotFoundError(
            f"在 {inputs_dir} 中未找到视频文件（支持 {', '.join(VIDEO_EXTS)}）。"
            "请先将 60~90 秒环绕视频上传到该目录。"
        )
    # 优先选最新修改的视频文件
    candidates.sort(key=lambda p: (p.stat().st_mtime, p.stat().st_size), reverse=True)
    return candidates[0]


def _extract_sharp_frames(
    video_path: Path,
    out_images_dir: Path,
    target_frames: int,
    max_size: int,
    logger: _TeeLogger,
) -> List[Path]:
    import cv2

    cand_dir = out_images_dir.parent / "_candidates"
    if cand_dir.exists():
        shutil.rmtree(cand_dir)
    if out_images_dir.exists():
        shutil.rmtree(out_images_dir)
    ensure_dir(cand_dir)
    ensure_dir(out_images_dir)

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV 无法读取视频: {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = total_frames / max(fps, 1.0) if total_frames > 0 else 60.0
    cap.release()

    # 抽取 2.5 倍候选帧，再用拉普拉斯方差在每个时间窗挑最清晰帧，自动踢掉运动模糊帧
    cand_count = max(target_frames * 2, int(target_frames * 2.5))
    extract_fps = max(0.5, min(15.0, cand_count / max(duration, 1.0)))
    logger.log(
        f"视频信息: {video_path.name} ({video_path.stat().st_size / 1e6:.1f} MB, "
        f"{duration:.1f}s, {fps:.1f}fps) -> 候选抽帧 {extract_fps:.2f}fps, 长边上限 {max_size}px"
    )

    scale_expr = (
        f"fps={extract_fps:.4f},"
        f"scale='if(gt(iw,ih),min({max_size},iw),-2)':'if(gt(iw,ih),-2,min({max_size},ih))'"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        "-i", str(video_path),
        "-vf", scale_expr,
        "-q:v", "2",
        str(cand_dir / "cand_%05d.jpg"),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg 抽帧失败: {res.stderr}")

    cands = sorted(cand_dir.glob("cand_*.jpg"))
    if len(cands) < 15:
        raise RuntimeError(f"抽取帧数过少 ({len(cands)} 帧)，请检查视频是否损坏")

    logger.log(f"已抽取 {len(cands)} 张候选帧，正在按清晰度筛选最优 {target_frames} 帧...")
    sharpness: List[Tuple[Path, float]] = []
    for p in cands:
        gray = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        sharpness.append((p, score))

    n_select = min(target_frames, len(sharpness))
    selected: List[Path] = []
    bin_size = len(sharpness) / n_select
    for idx in range(n_select):
        lo = int(math.floor(idx * bin_size))
        hi = max(lo + 1, int(math.floor((idx + 1) * bin_size)))
        best_path, _ = max(sharpness[lo:hi], key=lambda item: item[1])
        dst = out_images_dir / f"frame_{idx + 1:04d}.jpg"
        shutil.copy2(best_path, dst)
        selected.append(dst)

    shutil.rmtree(cand_dir, ignore_errors=True)
    logger.log(f"清晰帧筛选完成: 共保留 {len(selected)} 帧 -> {out_images_dir}")
    return selected


def _run_pycolmap_sfm(
    raw_images_dir: Path,
    work_dir: Path,
    logger: _TeeLogger,
) -> Tuple[Path, Path]:
    import pycolmap

    sfm_dir = work_dir / "sfm"
    if sfm_dir.exists():
        shutil.rmtree(sfm_dir)
    ensure_dir(sfm_dir)

    db_path = sfm_dir / "database.db"
    sparse_dir = sfm_dir / "sparse"
    undist_dir = work_dir / "undistorted"
    if undist_dir.exists():
        shutil.rmtree(undist_dir)
    ensure_dir(sparse_dir)
    ensure_dir(undist_dir)

    logger.log(f"启动 pycolmap ({getattr(pycolmap, '__version__', 'unknown')}) 特征提取...")
    t0 = time.time()

    # 兼容 pycolmap 3.10 ~ 4.2+（pybind11 builtin 不支持 inspect.signature，直接传参并在无头 GPU 不可用时回退 CPU）
    reader_opts = pycolmap.ImageReaderOptions()
    reader_opts.camera_model = "OPENCV"
    extract_kwargs: Dict[str, Any] = {
        "database_path": str(db_path),
        "image_path": str(raw_images_dir),
        "camera_mode": pycolmap.CameraMode.SINGLE,
        "reader_options": reader_opts,
    }
    try:
        pycolmap.extract_features(**extract_kwargs)
    except Exception as exc:
        logger.log(f"GPU 特征提取异常 ({exc})，自动切换 CPU 模式重试...")
        extract_kwargs["device"] = pycolmap.Device.cpu
        pycolmap.extract_features(**extract_kwargs)
    logger.log(f"特征提取完成 ({time.time() - t0:.1f}s)，启动全连接匹配（自动闭环）...")

    t1 = time.time()
    try:
        pycolmap.match_exhaustive(database_path=str(db_path))
    except Exception as exc:
        logger.log(f"GPU 特征匹配异常 ({exc})，自动切换 CPU 模式重试...")
        pycolmap.match_exhaustive(database_path=str(db_path), device=pycolmap.Device.cpu)
    logger.log(f"特征匹配完成 ({time.time() - t1:.1f}s)，启动增量式 SfM 位姿求解...")

    t2 = time.time()
    maps = pycolmap.incremental_mapping(
        database_path=str(db_path),
        image_path=str(raw_images_dir),
        output_path=str(sparse_dir),
    )
    if not maps:
        raise RuntimeError(
            "COLMAP 未能成功重建相机位姿！常见原因：画面移动过快糊掉、纯白墙面无纹理或旋转角度过大。"
        )

    best_id = max(maps.keys(), key=lambda k: maps[k].num_reg_images())
    best_rec = maps[best_id]
    n_total = len(list(raw_images_dir.glob("*.jpg")))
    logger.log(
        f"SfM 重建成功 ({time.time() - t2:.1f}s): 模型 #{best_id} 注册 {best_rec.num_reg_images()}/{n_total} 帧，"
        f"稀疏点云 {best_rec.num_points3D()} 点"
    )
    if best_rec.num_reg_images() < max(10, int(n_total * 0.25)):
        logger.log("⚠️ 警告：已注册帧数比例偏低，建议下次放慢移速并增加画面重叠度。")

    best_sparse_dir = sparse_dir / str(best_id)
    if not best_sparse_dir.is_dir():
        ensure_dir(best_sparse_dir)
        best_rec.write(str(best_sparse_dir))

    logger.log("执行图像去畸变（转标准 PINHOLE 模型）...")
    t3 = time.time()
    pycolmap.undistort_images(
        output_path=str(undist_dir),
        input_path=str(best_sparse_dir),
        image_path=str(raw_images_dir),
    )
    logger.log(f"去畸变完成 ({time.time() - t3:.1f}s)")

    undist_images = undist_dir / "images"
    undist_sparse = undist_dir / "sparse"
    if (undist_sparse / "0").is_dir():
        undist_sparse = undist_sparse / "0"
    return undist_images, undist_sparse


def _rotation_between(a: Any, b: Any) -> Any:
    """计算将单位向量 a 旋转到单位向量 b 的 3x3 旋转矩阵（Rodrigues）。"""
    import numpy as np

    a = a / (np.linalg.norm(a) + 1e-12)
    b = b / (np.linalg.norm(b) + 1e-12)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    s = float(np.linalg.norm(v))
    if s < 1e-8:
        if c > 0.0:
            return np.eye(3, dtype=np.float64)
        # 180 度翻转：选一个垂直轴
        axis = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(a, axis)
        axis = axis / (np.linalg.norm(axis) + 1e-12)
        return 2.0 * np.outer(axis, axis) - np.eye(3, dtype=np.float64)
    vx = np.array(
        [[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]],
        dtype=np.float64,
    )
    return np.eye(3, dtype=np.float64) + vx + (vx @ vx) * ((1.0 - c) / (s * s))


def _get_cam_from_world(image: Any) -> Tuple[Any, Any]:
    """兼容 pycolmap 3.10~3.13 读取 world-to-camera (R_cw, t_cw)。"""
    import numpy as np

    pose = image.cam_from_world() if callable(image.cam_from_world) else image.cam_from_world
    mat = np.asarray(pose.matrix(), dtype=np.float64)  # (3, 4)
    return mat[:, :3].copy(), mat[:, 3].copy()


def _camera_intrinsics(cam: Any) -> Tuple[int, int, Any]:
    import numpy as np

    w, h = int(cam.width), int(cam.height)
    if hasattr(cam, "calibration_matrix"):
        K = np.asarray(cam.calibration_matrix(), dtype=np.float32)
        return w, h, K
    params = list(cam.params)
    model_name = str(cam.model)
    if "SIMPLE_PINHOLE" in model_name or len(params) == 3:
        fx = fy = float(params[0])
        cx, cy = float(params[1]), float(params[2])
    else:
        fx, fy, cx, cy = float(params[0]), float(params[1]), float(params[2]), float(params[3])
    K = np.array([[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]], dtype=np.float32)
    return w, h, K


def _load_colmap_dataset(
    images_dir: Path,
    sparse_dir: Path,
    logger: _TeeLogger,
) -> Dict[str, Any]:
    import numpy as np
    import pycolmap
    from PIL import Image

    rec = pycolmap.Reconstruction(str(sparse_dir))
    raw_views: List[Dict[str, Any]] = []
    cam_centers = []
    cam_downs = []

    sorted_imgs = sorted(rec.images.values(), key=lambda im: im.name)
    for im in sorted_imgs:
        if hasattr(im, "has_pose") and not im.has_pose:
            continue
        img_path = images_dir / im.name
        if not img_path.is_file():
            continue
        cam = rec.cameras[im.camera_id]
        w, h, K = _camera_intrinsics(cam)
        R_cw, t_cw = _get_cam_from_world(im)
        C_w = -R_cw.T @ t_cw
        cam_centers.append(C_w)
        cam_downs.append(R_cw[1, :])  # COLMAP +Y 在相机中指向“下方”
        raw_views.append(
            {
                "name": im.name,
                "path": img_path,
                "width": w,
                "height": h,
                "K": K,
                "R_cw": R_cw,
                "t_cw": t_cw,
            }
        )

    if len(raw_views) < 5:
        raise RuntimeError(f"有效去畸变视角不足 ({len(raw_views)})")

    pts_xyz = []
    pts_rgb = []
    for pt in rec.points3D.values():
        pts_xyz.append(np.asarray(pt.xyz, dtype=np.float64))
        pts_rgb.append(np.asarray(pt.color, dtype=np.float32) / 255.0)
    pts_xyz_arr = np.stack(pts_xyz, axis=0)
    pts_rgb_arr = np.stack(pts_rgb, axis=0)

    # 自动重力水平对齐 + 居中：让相机平均“向下”向量对齐到标准 COLMAP +Y（PlayCanvas SuperSplat 自动正向显示）
    cam_centers_arr = np.stack(cam_centers, axis=0)
    center = cam_centers_arr.mean(axis=0)
    avg_down = np.mean(np.stack(cam_downs, axis=0), axis=0)
    R_align = _rotation_between(avg_down, np.array([0.0, 1.0, 0.0], dtype=np.float64))

    pts_aligned = ((pts_xyz_arr - center) @ R_align.T).astype(np.float32)
    aligned_centers = (cam_centers_arr - center) @ R_align.T
    scene_scale = float(np.max(np.linalg.norm(aligned_centers, axis=1)) * 1.1)
    scene_scale = max(scene_scale, 1.0)

    views: List[Dict[str, Any]] = []
    for v in raw_views:
        R_new = v["R_cw"] @ R_align.T
        t_new = v["t_cw"] + v["R_cw"] @ center
        viewmat = np.eye(4, dtype=np.float32)
        viewmat[:3, :3] = R_new.astype(np.float32)
        viewmat[:3, 3] = t_new.astype(np.float32)

        pil_img = Image.open(v["path"]).convert("RGB")
        if pil_img.size != (v["width"], v["height"]):
            pil_img = pil_img.resize((v["width"], v["height"]), Image.Resampling.LANCZOS)
        rgb = np.asarray(pil_img, dtype=np.uint8)  # 存 uint8 省内存，训练时转 float32

        views.append(
            {
                "name": v["name"],
                "width": v["width"],
                "height": v["height"],
                "K": v["K"],
                "viewmat": viewmat,
                "rgb_u8": rgb,
            }
        )

    logger.log(
        f"数据集载入完成: {len(views)} 视角 ({views[0]['width']}x{views[0]['height']}), "
        f"{len(pts_aligned)} 初始点云, scene_scale={scene_scale:.2f}"
    )
    return {
        "views": views,
        "points_xyz": pts_aligned,
        "points_rgb": pts_rgb_arr.astype(np.float32),
        "scene_scale": scene_scale,
    }


def _create_ssim_kernel(window_size: int, channels: int, device: Any) -> Any:
    import torch

    coords = torch.arange(window_size, dtype=torch.float32, device=device) - window_size // 2
    g = torch.exp(-(coords ** 2) / (2.0 * 1.5 ** 2))
    g = g / g.sum()
    w2d = (g[:, None] * g[None, :]).unsqueeze(0).unsqueeze(0)
    return w2d.expand(channels, 1, window_size, window_size).contiguous()


def _ssim_loss(img1: Any, img2: Any, kernel: Any) -> Any:
    """纯 PyTorch 高斯窗口 SSIM（输入 NCHW, [0, 1]）。"""
    import torch.nn.functional as F

    pad = kernel.shape[-1] // 2
    ch = img1.shape[1]
    mu1 = F.conv2d(img1, kernel, padding=pad, groups=ch)
    mu2 = F.conv2d(img2, kernel, padding=pad, groups=ch)
    mu1_sq = mu1 * mu1
    mu2_sq = mu2 * mu2
    mu12 = mu1 * mu2

    sigma1_sq = F.conv2d(img1 * img1, kernel, padding=pad, groups=ch) - mu1_sq
    sigma2_sq = F.conv2d(img2 * img2, kernel, padding=pad, groups=ch) - mu2_sq
    sigma12 = F.conv2d(img1 * img2, kernel, padding=pad, groups=ch) - mu12

    c1 = 0.01 ** 2
    c2 = 0.03 ** 2
    ssim_map = ((2.0 * mu12 + c1) * (2.0 * sigma12 + c2)) / (
        (mu1_sq + mu2_sq + c1) * (sigma1_sq + sigma2_sq + c2) + 1e-8
    )
    return 1.0 - ssim_map.mean()


def _train_gsplat(
    dataset: Dict[str, Any],
    out_dir: Path,
    max_steps: int,
    sh_degree: int,
    logger: _TeeLogger,
) -> Dict[str, Any]:
    import numpy as np
    import torch
    import torch.nn.functional as F
    from gsplat import DefaultStrategy, export_splats, rasterization
    from PIL import Image
    from scipy.spatial import cKDTree

    if not torch.cuda.is_available():
        raise RuntimeError("未检测到 CUDA GPU，请在 Colab 选择 L4 / A100 / T4 GPU 运行时！")

    device = torch.device("cuda")
    gpu_name = torch.cuda.get_device_name(0)
    logger.log(f"开始 gsplat 3DGS 训练 | GPU={gpu_name} | max_steps={max_steps} | sh_degree={sh_degree}")

    views = dataset["views"]
    pts_xyz = dataset["points_xyz"]
    pts_rgb = dataset["points_rgb"]
    scene_scale = float(dataset["scene_scale"])

    # 用 kNN 3 近邻距离初始化高斯球尺度
    n_pts = pts_xyz.shape[0]
    k_nn = min(4, n_pts)
    tree = cKDTree(pts_xyz)
    dists, _ = tree.query(pts_xyz, k=k_nn)
    if k_nn > 1:
        mean_dist = np.mean(dists[:, 1:], axis=1)
    else:
        mean_dist = np.full((n_pts,), 0.05, dtype=np.float32)
    init_scales = np.log(np.clip(mean_dist, 1e-4, scene_scale * 0.1)).astype(np.float32)
    init_scales = np.repeat(init_scales[:, None], 3, axis=1)

    # RGB -> 0 阶球谐系数 (C0 = 0.28209479177387814)
    c0 = 0.28209479177387814
    sh0_init = ((pts_rgb - 0.5) / c0).astype(np.float32)[:, None, :]
    n_sh_rest = (sh_degree + 1) ** 2 - 1
    shN_init = np.zeros((n_pts, n_sh_rest, 3), dtype=np.float32)

    quats_init = np.zeros((n_pts, 4), dtype=np.float32)
    quats_init[:, 0] = 1.0
    opacities_init = np.full((n_pts,), math.log(0.1 / 0.9), dtype=np.float32)

    params = torch.nn.ParameterDict(
        {
            "means": torch.nn.Parameter(torch.from_numpy(pts_xyz).to(device)),
            "scales": torch.nn.Parameter(torch.from_numpy(init_scales).to(device)),
            "quats": torch.nn.Parameter(torch.from_numpy(quats_init).to(device)),
            "opacities": torch.nn.Parameter(torch.from_numpy(opacities_init).to(device)),
            "sh0": torch.nn.Parameter(torch.from_numpy(sh0_init).to(device)),
            "shN": torch.nn.Parameter(torch.from_numpy(shN_init).to(device)),
        }
    )

    lr_map = {
        "means": 1.6e-4 * scene_scale,
        "scales": 5e-3,
        "quats": 1e-3,
        "opacities": 5e-2,
        "sh0": 2.5e-3,
        "shN": 2.5e-3 / 20.0,
    }
    optimizers = {
        name: torch.optim.Adam([{"params": params[name], "lr": lr_map[name], "name": name}], eps=1e-15)
        for name in params.keys()
    }
    means_scheduler = torch.optim.lr_scheduler.ExponentialLR(
        optimizers["means"],
        gamma=0.01 ** (1.0 / max(max_steps, 1)),
    )

    refine_stop = int(max_steps * 0.60)
    strategy = DefaultStrategy(
        prune_opa=0.005,
        grow_grad2d=0.0008,  # AbsGS 推荐阈值，细节更锐利且避免高斯爆炸
        grow_scale3d=0.01,
        prune_scale3d=0.1,
        refine_start_iter=500,
        refine_stop_iter=refine_stop,
        reset_every=3000,
        refine_every=100,
        pause_refine_after_reset=min(len(views), 200),
        absgrad=True,
        verbose=False,
    )
    strategy.check_sanity(params, optimizers)
    strategy_state = strategy.initialize_state(scene_scale=scene_scale)

    # 预转相机矩阵到 GPU
    viewmats_gpu = [torch.from_numpy(v["viewmat"]).unsqueeze(0).to(device) for v in views]
    Ks_gpu = [torch.from_numpy(v["K"]).unsqueeze(0).to(device) for v in views]
    ssim_kernel = _create_ssim_kernel(11, 3, device)

    rng = np.random.default_rng(42)
    order: List[int] = []
    t_start = time.time()
    loss_acc = 0.0
    psnr_acc = 0.0
    log_interval = 2000

    for step in range(max_steps):
        if not order:
            order = rng.permutation(len(views)).tolist()
        v_idx = order.pop()
        v = views[v_idx]

        gt = (
            torch.from_numpy(v["rgb_u8"]).to(device=device, dtype=torch.float32) / 255.0
        )  # (H, W, 3)

        active_sh = min(step // 1000, sh_degree)
        colors = torch.cat([params["sh0"], params["shN"]], dim=1)

        renders, _alphas, info = rasterization(
            means=params["means"],
            quats=F.normalize(params["quats"], dim=-1),
            scales=torch.exp(params["scales"]),
            opacities=torch.sigmoid(params["opacities"]),
            colors=colors,
            viewmats=viewmats_gpu[v_idx],
            Ks=Ks_gpu[v_idx],
            width=v["width"],
            height=v["height"],
            sh_degree=active_sh,
            packed=False,
            absgrad=True,
            render_mode="RGB",
        )
        pred = renders[0].clamp(0.0, 1.0)  # (H, W, 3)

        strategy.step_pre_backward(params, optimizers, strategy_state, step, info)

        l1 = F.l1_loss(pred, gt)
        ssim = _ssim_loss(
            pred.permute(2, 0, 1).unsqueeze(0),
            gt.permute(2, 0, 1).unsqueeze(0),
            ssim_kernel,
        )
        loss = 0.8 * l1 + 0.2 * ssim
        loss.backward()

        for opt in optimizers.values():
            opt.step()
            opt.zero_grad(set_to_none=True)
        means_scheduler.step()

        strategy.step_post_backward(params, optimizers, strategy_state, step, info, packed=False)

        with torch.no_grad():
            mse = float(F.mse_loss(pred, gt).item())
            psnr = -10.0 * math.log10(max(mse, 1e-10))
            loss_acc += float(loss.item())
            psnr_acc += psnr

        if (step + 1) % log_interval == 0 or step == max_steps - 1:
            denom = (step % log_interval) + 1
            elapsed = time.time() - t_start
            logger.log(
                f"Step {step + 1:5d}/{max_steps} | loss={loss_acc / denom:.4f} | "
                f"PSNR={psnr_acc / denom:.2f} dB | GS={len(params['means']):,} | "
                f"elapsed={elapsed:.1f}s"
            )
            loss_acc = 0.0
            psnr_acc = 0.0

    # 渲染 6 个均匀分布视角的预览图 + 左右原图对比图
    previews_dir = out_dir / "previews"
    ensure_dir(previews_dir)
    sample_indices = np.linspace(0, len(views) - 1, num=min(6, len(views)), dtype=int).tolist()
    preview_psnrs: List[float] = []
    with torch.no_grad():
        colors = torch.cat([params["sh0"], params["shN"]], dim=1)
        for idx_i, v_idx in enumerate(sample_indices, start=1):
            v = views[v_idx]
            renders, _, _ = rasterization(
                means=params["means"],
                quats=F.normalize(params["quats"], dim=-1),
                scales=torch.exp(params["scales"]),
                opacities=torch.sigmoid(params["opacities"]),
                colors=colors,
                viewmats=viewmats_gpu[v_idx],
                Ks=Ks_gpu[v_idx],
                width=v["width"],
                height=v["height"],
                sh_degree=sh_degree,
                packed=False,
                render_mode="RGB",
            )
            pred_np = (renders[0].clamp(0.0, 1.0).cpu().numpy() * 255.0).round().astype(np.uint8)
            gt_np = v["rgb_u8"]
            mse = float(np.mean((pred_np.astype(np.float32) - gt_np.astype(np.float32)) ** 2) / (255.0 ** 2))
            preview_psnrs.append(-10.0 * math.log10(max(mse, 1e-10)))

            Image.fromarray(pred_np).save(previews_dir / f"3dgs_view_{idx_i:02d}.png")
            comp = np.concatenate([gt_np, pred_np], axis=1)
            Image.fromarray(comp).save(previews_dir / f"compare_{idx_i:02d}.png")

    avg_psnr = sum(preview_psnrs) / max(len(preview_psnrs), 1)
    logger.log(f"预览图已输出至 {previews_dir}（6 视角平均 PSNR = {avg_psnr:.2f} dB）")

    # 导出标准 PLY / 压缩 PLY / .splat
    ply_path = out_dir / "scene.ply"
    comp_ply_path = out_dir / "scene.compressed.ply"
    splat_path = out_dir / "scene.splat"

    with torch.no_grad():
        keep = torch.sigmoid(params["opacities"].detach()) >= 0.02
        if int(keep.sum().item()) < 1000:
            keep = torch.ones_like(params["opacities"].detach(), dtype=torch.bool)
        logger.log(
            f"剔除低透明度浮尘后保留 {int(keep.sum().item()):,}/{len(params['means']):,} 个高斯球"
        )
        export_kwargs = {
            "means": params["means"].detach()[keep],
            "scales": params["scales"].detach()[keep],
            "quats": F.normalize(params["quats"].detach()[keep], dim=-1),
            "opacities": params["opacities"].detach()[keep],
            "sh0": params["sh0"].detach()[keep],
            "shN": params["shN"].detach()[keep],
        }
        export_splats(**export_kwargs, format="ply", save_to=str(ply_path))
        export_splats(**export_kwargs, format="ply_compressed", save_to=str(comp_ply_path))
        export_splats(**export_kwargs, format="splat", save_to=str(splat_path))

    logger.log(
        f"导出完成: scene.ply ({ply_path.stat().st_size / 1e6:.1f} MB), "
        f"scene.compressed.ply ({comp_ply_path.stat().st_size / 1e6:.1f} MB), "
        f"scene.splat ({splat_path.stat().st_size / 1e6:.1f} MB)"
    )

    return {
        "num_gaussians": int(keep.sum().item()),
        "avg_psnr": round(avg_psnr, 2),
        "ply_path": ply_path,
        "comp_ply_path": comp_ply_path,
        "splat_path": splat_path,
        "train_seconds": round(time.time() - t_start, 1),
    }


def _export_standalone_html(
    ply_path: Path,
    html_path: Path,
    logger: _TeeLogger,
    views: Optional[List[Dict[str, Any]]] = None,
) -> bool:
    """使用 PlayCanvas @playcanvas/splat-transform 生成单文件可离线打开的网页漫游器。"""
    import numpy as np

    npx_bin = shutil.which("npx")
    if not npx_bin:
        logger.log("⚠️ 系统未检测到 npx/node，跳过自动生成 viewer_3dgs.html（可直接将 scene.compressed.ply 拖入 https://superspl.at/editor 查看）。")
        return False

    settings_path: Optional[Path] = None
    if views:
        best_c: Optional[Any] = None
        best_fwd: Optional[Any] = None
        best_dist = float("inf")
        for v in views:
            vm = np.asarray(v["viewmat"], dtype=np.float64)
            R = vm[:3, :3]
            t = vm[:3, 3]
            c = -R.T @ t
            dist = float(np.linalg.norm(c))
            if dist < best_dist:
                best_dist = dist
                best_c = c
                best_fwd = R[2, :]
        if best_c is not None and best_fwd is not None:
            tgt = best_c + 1.5 * best_fwd
            # Transform.PLY: (x, y, z) -> (-x, -y, z)
            pos_pc = [-float(best_c[0]), -float(best_c[1]), float(best_c[2])]
            tgt_pc = [-float(tgt[0]), -float(tgt[1]), float(tgt[2])]
            settings = {
                "version": 2,
                "background": {"color": [0.06, 0.06, 0.07]},
                "cameras": [{"initial": {"position": pos_pc, "target": tgt_pc, "fov": 60}}],
                "startMode": "default",
            }
            settings_path = html_path.parent / "_viewer_settings.json"
            settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
            logger.log(
                f"已生成室内初始相机配置: pos={[round(x, 2) for x in pos_pc]}, "
                f"target={[round(x, 2) for x in tgt_pc]}, fov=60"
            )

    logger.log("正在通过 @playcanvas/splat-transform 打包单文件网页漫游 viewer_3dgs.html...")
    t0 = time.time()
    cmd = [
        npx_bin, "--yes", "@playcanvas/splat-transform",
        "-w",
        "-g", "cpu",
    ]
    if settings_path is not None:
        cmd.extend(["--viewer-settings", str(settings_path)])
    cmd.extend([
        str(ply_path),
        "-H", "0",
        str(html_path),
    ])
    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        if settings_path is not None and settings_path.is_file():
            settings_path.unlink(missing_ok=True)
    if res.returncode == 0 and html_path.is_file():
        logger.log(
            f"单文件网页漫游生成成功 ({time.time() - t0:.1f}s): "
            f"{html_path.name} ({html_path.stat().st_size / 1e6:.1f} MB)"
        )
        return True

    logger.log(f"⚠️ splat-transform 转换未成功: {res.stderr.strip()[-500:]}")
    return False


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Colab L4 一键 3D 高斯泼溅（3DGS）实景重建管线")
    parser.add_argument("--config", default=None, help="自定义 config.json 路径")
    parser.add_argument("--drive-root", default=None, help="Google Drive 根目录")
    parser.add_argument("--project", default=None, help="项目名称（默认读 config.json）")
    parser.add_argument("--video", default=None, help="视频路径或 inputs/ 下的文件名（省略则自动查找）")
    parser.add_argument("--target-frames", type=int, default=180, help="筛选清晰帧数量（默认 180）")
    parser.add_argument("--max-size", type=int, default=1600, help="图像长边最大像素（默认 1600）")
    parser.add_argument("--steps", type=int, default=20000, help="3DGS 训练步数（默认 20000）")
    parser.add_argument("--sh-degree", type=int, default=3, help="球谐阶数（默认 3）")
    parser.add_argument("--work-dir", default="/content/work_3dgs", help="本地高速临时工作目录")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    config = load_config(args.config, repo_root=_REPO_ROOT)
    project_name = get_project_name(config, project_override=args.project)
    paths = get_drive_paths(config, drive_root_override=args.drive_root, project_override=project_name)

    inputs_dir = paths["inputs"]
    out_dir = paths["project_root"] / "3dgs"
    ensure_dir(out_dir)

    status_file = out_dir / "status_3dgs.txt"
    log_file = out_dir / "last_run_3dgs.log"
    logger = _TeeLogger(log_file)

    try:
        _write_text_durable(status_file, f"RUNNING | {_now_iso()} | project={project_name} | 3DGS 启动中\n")
        video_path = _find_input_video(inputs_dir, args.video)
        logger.log(f"项目: {project_name} | 输入视频: {video_path} | 输出目录: {out_dir}")

        work_dir = Path(args.work_dir) / project_name
        ensure_dir(work_dir)
        raw_images_dir = work_dir / "raw_images"

        _write_text_durable(status_file, f"RUNNING | {_now_iso()} | step=extract_frames\n")
        _extract_sharp_frames(video_path, raw_images_dir, args.target_frames, args.max_size, logger)

        _write_text_durable(status_file, f"RUNNING | {_now_iso()} | step=colmap_sfm\n")
        undist_images, undist_sparse = _run_pycolmap_sfm(raw_images_dir, work_dir, logger)

        _write_text_durable(status_file, f"RUNNING | {_now_iso()} | step=gsplat_train\n")
        dataset = _load_colmap_dataset(undist_images, undist_sparse, logger)
        stats = _train_gsplat(dataset, out_dir, args.steps, args.sh_degree, logger)

        _write_text_durable(status_file, f"RUNNING | {_now_iso()} | step=export_html\n")
        html_path = out_dir / "viewer_3dgs.html"
        html_ok = _export_standalone_html(
            stats["ply_path"],
            html_path,
            logger,
            views=dataset["views"],
        )

        summary = {
            "project": project_name,
            "video": video_path.name,
            "num_views_trained": len(dataset["views"]),
            "num_gaussians": stats["num_gaussians"],
            "avg_psnr_db": stats["avg_psnr"],
            "train_seconds": stats["train_seconds"],
            "viewer_3dgs_html": html_ok,
            "finished_at": _now_iso(),
        }
        _write_text_durable(out_dir / "summary_3dgs.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        _write_text_durable(
            status_file,
            f"DONE | {_now_iso()} | project={project_name} | views={len(dataset['views'])} | "
            f"GS={stats['num_gaussians']} | PSNR={stats['avg_psnr']}dB | html={html_ok}\n",
        )
        logger.log("========== 3DGS 全流程完成！ ==========")
        return 0
    except Exception as exc:
        import traceback

        tb = traceback.format_exc()
        logger.log(f"ERROR: {exc}\n{tb}")
        _write_text_durable(
            status_file,
            f"ERROR | {_now_iso()} | {exc}\n{tb[-2500:]}\n",
        )
        return 1
    finally:
        logger.close()


if __name__ == "__main__":
    raise SystemExit(main())
