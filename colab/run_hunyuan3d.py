"""Colab L4 端到端多视角手办 3D 重建脚本（Hunyuan3D-2mv 形状 + Hunyuan3D-2 2K 贴图 + 无损 WebGL 360° 展示）。

v2 内存安全重构：
- 彻底拆分 setup / cutout(单图子进程) / shape / paint 为独立子进程阶段，每阶段结束后由操作系统 100% 回收 CPU RAM 与 GPU 显存，杜绝 Colab SIGKILL(9) OOM；
- 禁用 ONNX Runtime CPU 内存池膨胀（enable_cpu_mem_arena=False + 限制线程数）；
- 支持断点续跑：已成功写入云盘的 cutout_*.png 与 figure_bunny_white.glb 自动复用跳过。
"""

from __future__ import annotations

import argparse
import base64
import datetime
import gc
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _log_mem(tag: str) -> None:
    try:
        meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
        vals = {}
        for line in meminfo.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ("MemTotal:", "MemAvailable:"):
                vals[parts[0]] = int(parts[1]) / (1024.0 * 1024.0)
        tot = vals.get("MemTotal:", 0.0)
        avail = vals.get("MemAvailable:", 0.0)
        print(f"[hy3d][{tag}] CPU RAM: 可用 {avail:.1f} GB / 总计 {tot:.1f} GB", flush=True)
    except Exception:
        pass


_LOG_FILE: Optional[Path] = None


def _log_line(msg: str) -> None:
    print(msg, flush=True)
    if _LOG_FILE is not None:
        try:
            _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with _LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(msg + "\n")
        except Exception:
            pass


def _run(cmd: List[str], cwd: Optional[Path] = None, env: Optional[Dict[str, str]] = None, check: bool = True) -> int:
    _log_line(f"[hy3d] $ {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    log_fh = _LOG_FILE.open("a", encoding="utf-8") if _LOG_FILE is not None else None
    try:
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            if log_fh is not None:
                log_fh.write(line)
                log_fh.flush()
    finally:
        if log_fh is not None:
            log_fh.close()
    rc = proc.wait()
    if check and rc != 0:
        raise RuntimeError(f"命令失败 (exit={rc}): {' '.join(cmd)}")
    return rc


def _ensure_hunyuan3d_env(hy3d_dir: Path) -> None:
    """在 Colab 上安装兼容版依赖，并编译 custom_rasterizer 与 mesh_processor。"""
    import py_compile

    if not hy3d_dir.is_dir():
        _run(["git", "clone", "--depth", "1", "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.git", str(hy3d_dir)])

    # 锁定 diffusers/transformers 版本，规避 DINOv2 key 重命名 (#382) 与 remote_code 报错 (#379)
    pip_pkgs = [
        "diffusers==0.31.0",
        "transformers==4.46.3",
        "huggingface-hub>=0.25.0,<1.0",
        "accelerate>=0.33.0",
        "einops",
        "omegaconf",
        "trimesh",
        "pymeshlab",
        "pygltflib",
        "xatlas",
        "rembg",
        "ninja",
        "pybind11",
        "opencv-python-headless",
        "scipy",
    ]
    _run([sys.executable, "-m", "pip", "install", "-q", *pip_pkgs])
    _run([sys.executable, "-m", "pip", "install", "-q", "onnxruntime"], check=False)

    # diffusers==0.31.0 原生兼容 custom_pipeline，确保上游文件保持干净
    mv_utils = hy3d_dir / "hy3dgen" / "texgen" / "utils" / "multiview_utils.py"
    if mv_utils.is_file():
        subprocess.run(["git", "-C", str(hy3d_dir), "checkout", "--", "hy3dgen/texgen/utils/multiview_utils.py"], check=False)

    env = os.environ.copy()
    env.setdefault("TORCH_CUDA_ARCH_LIST", "7.5;8.0;8.6;8.9;9.0")
    env.setdefault("MAX_JOBS", "2")

    cr_check = subprocess.run([sys.executable, "-c", "import custom_rasterizer"], capture_output=True)
    if cr_check.returncode != 0:
        cr_dir = hy3d_dir / "hy3dgen" / "texgen" / "custom_rasterizer"
        print("[hy3d] 编译 custom_rasterizer CUDA 扩展（约 40-60 秒）...", flush=True)
        _run([sys.executable, "-m", "pip", "install", "--no-build-isolation", "--no-deps", "."], cwd=cr_dir, env=env)
    else:
        print("[hy3d] custom_rasterizer 已就绪（跳过重复编译）", flush=True)

    dr_dir = hy3d_dir / "hy3dgen" / "texgen" / "differentiable_renderer"
    if not list(dr_dir.glob("mesh_processor*.so")):
        print("[hy3d] 编译 differentiable_renderer / mesh_processor 扩展...", flush=True)
        _run([sys.executable, "setup.py", "build_ext", "--inplace"], cwd=dr_dir, env=env)
    else:
        print("[hy3d] mesh_processor 扩展已就绪（跳过重复编译）", flush=True)


def _filter_center_subject_rgba(rgba_img: "Image.Image") -> "Image.Image":
    """保留覆盖画面中心区域的主手办连通域及附近细小配件（如金环/发梢），清除边缘水瓶或笔记本残留。"""
    import cv2
    import numpy as np
    from PIL import Image

    arr = np.array(rgba_img.convert("RGBA"))
    alpha = arr[:, :, 3]
    h, w = alpha.shape
    mask = (alpha > 20).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num_labels <= 1:
        return rgba_img

    cx0, cx1 = int(0.22 * w), int(0.78 * w)
    cy0, cy1 = int(0.15 * h), int(0.90 * h)
    center_slice = labels[cy0:cy1, cx0:cx1]

    best_lbl = 0
    best_score = -1
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        overlap = int(np.sum(center_slice == lbl))
        if overlap > 0 and area > best_score:
            best_score = area
            best_lbl = lbl

    if best_lbl == 0:
        areas = [int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, num_labels)]
        best_lbl = 1 + int(np.argmax(areas))

    main_mask = (labels == best_lbl).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (81, 81))
    near_main = cv2.dilate(main_mask, kernel)

    keep = main_mask.copy()
    for lbl in range(1, num_labels):
        if lbl == best_lbl:
            continue
        comp = (labels == lbl).astype(np.uint8)
        comp_area = int(stats[lbl, cv2.CC_STAT_AREA])
        x_l = int(stats[lbl, cv2.CC_STAT_LEFT])
        x_r = x_l + int(stats[lbl, cv2.CC_STAT_WIDTH])
        touches_side_border = x_l <= 3 or x_r >= (w - 3)
        if not touches_side_border and comp_area >= 40 and np.any((comp & near_main) > 0):
            keep |= comp

    out = arr.copy()
    out[:, :, 3] = np.where(keep > 0, alpha, 0)
    return Image.fromarray(out, mode="RGBA")


def _stage_cutout_one(src_path: Path, dst_path: Path, model_name: str) -> None:
    """在独立子进程中执行单张低内存抠图（关闭 ONNX 内存池以防 OOM）。"""
    import onnxruntime as ort
    from PIL import Image
    from rembg import new_session, remove

    _log_mem(f"cutout:{src_path.stem}")
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 2
    sess_opts.inter_op_num_threads = 1
    sess_opts.enable_cpu_mem_arena = False
    sess_opts.enable_mem_pattern = False

    try:
        session = new_session(model_name, sess_opts=sess_opts, providers=["CPUExecutionProvider"])
    except TypeError:
        session = new_session(model_name)

    img = Image.open(src_path).convert("RGB")
    img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
    rgba = remove(img, session=session, bgcolor=[255, 255, 255, 0])
    rgba = _filter_center_subject_rgba(rgba)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    rgba.save(dst_path)
    print(f"[hy3d] 抠图完成 ({model_name}): {dst_path.name} ({rgba.size}, {dst_path.stat().st_size / 1024:.1f} KB)", flush=True)


def _run_cutout_orchestrator(inputs_dir: Path, script_path: Path, force_recut: bool = False) -> Dict[str, Path]:
    """逐张启动子进程抠图；已存在的 cutout_*.png 自动断点复用。"""
    view_files: Dict[str, Path] = {}
    for view in ("front", "left", "back", "right"):
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            cand = inputs_dir / f"{view}{ext}"
            if cand.is_file() and cand.stat().st_size > 0:
                view_files[view] = cand
                break

    if "front" not in view_files:
        raise FileNotFoundError(f"在 {inputs_dir} 未找到 front.jpg / front.png")

    cutout_paths: Dict[str, Path] = {}
    preferred_models = ["birefnet-general", "birefnet-general-lite", "isnet-general-use", "u2net"]

    for view, src_path in view_files.items():
        dst_path = inputs_dir / f"cutout_{view}.png"
        if not force_recut and dst_path.is_file() and dst_path.stat().st_size > 10240:
            print(f"[hy3d] 复用已有云盘抠图: {dst_path.name} ({dst_path.stat().st_size / 1024:.1f} KB)", flush=True)
            cutout_paths[view] = dst_path
            continue

        ok = False
        for model_name in preferred_models:
            env = os.environ.copy()
            env["OMP_NUM_THREADS"] = "2"
            env["MKL_NUM_THREADS"] = "2"
            rc = _run(
                [
                    sys.executable,
                    str(script_path),
                    "--stage",
                    "cutout_one",
                    "--src",
                    str(src_path),
                    "--dst",
                    str(dst_path),
                    "--rembg-model",
                    model_name,
                ],
                env=env,
                check=False,
            )
            if rc == 0 and dst_path.is_file() and dst_path.stat().st_size > 10240:
                ok = True
                break
            print(f"[hy3d] 警告: 抠图子进程 ({model_name}, exit={rc}) 失败，尝试更轻量模型...", flush=True)
        if not ok:
            raise RuntimeError(f"视角 {view} 所有抠图模型均失败")
        cutout_paths[view] = dst_path

    return cutout_paths


def _stage_shape(args: argparse.Namespace, hy3d_dir: Path, inputs_dir: Path, assets_dir: Path) -> None:
    """独立子进程：4 视角 Hunyuan3D-2mv 几何重建 + 清理减面 -> figure_bunny_white.glb。"""
    if str(hy3d_dir) not in sys.path:
        sys.path.insert(0, str(hy3d_dir))

    import torch
    from PIL import Image
    from hy3dgen.shapegen import (
        DegenerateFaceRemover,
        FaceReducer,
        FloaterRemover,
        Hunyuan3DDiTFlowMatchingPipeline,
    )

    _log_mem("shape_start")
    if not torch.cuda.is_available():
        raise RuntimeError("未检测到 CUDA GPU，请在 Colab 菜单选择 L4 GPU 运行时！")
    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
    print(f"[hy3d] GPU: {gpu_name} ({vram_gb:.1f} GB VRAM)", flush=True)

    cutouts: Dict[str, Image.Image] = {}
    for view in ("front", "left", "back", "right"):
        p = inputs_dir / f"cutout_{view}.png"
        if p.is_file() and p.stat().st_size > 0:
            cutouts[view] = Image.open(p).convert("RGBA")
    if "front" not in cutouts:
        raise FileNotFoundError(f"未找到 {inputs_dir / 'cutout_front.png'}")
    print(f"[hy3d] 加载 4 视角抠图 ({len(cutouts)}): {', '.join(cutouts.keys())}", flush=True)

    t_shape = time.time()
    pipe_shape = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained(
        "tencent/Hunyuan3D-2mv",
        subfolder="hunyuan3d-dit-v2-mv",
        variant="fp16",
    )
    mesh = pipe_shape(
        image=cutouts,
        num_inference_steps=args.steps,
        octree_resolution=args.octree_res,
        num_chunks=20000,
        guidance_scale=5.5,
        generator=torch.manual_seed(args.seed),
        output_type="trimesh",
    )[0]
    print(f"[hy3d] 几何生成完成 | 耗时={time.time() - t_shape:.1f}s | 原始面数={len(mesh.faces)}", flush=True)

    del pipe_shape
    gc.collect()
    torch.cuda.empty_cache()

    mesh = FloaterRemover()(mesh)
    mesh = DegenerateFaceRemover()(mesh)
    mesh = FaceReducer()(mesh, max_facenum=args.max_faces)
    print(f"[hy3d] 网格清理与减面完成 | 目标面数={len(mesh.faces)}", flush=True)

    white_glb = assets_dir / "figure_bunny_white.glb"
    mesh.export(str(white_glb))
    if hasattr(os, "sync"):
        os.sync()
    print(f"[hy3d] 已保存白模: {white_glb} ({white_glb.stat().st_size / 1024:.1f} KB)", flush=True)


def _normalize_trimesh_for_studio(mesh: "trimesh.Trimesh", target_height_m: float = 0.23) -> "trimesh.Trimesh":
    """将 glTF Y-up 网格归一化至真实手办高度（默认 23cm），底面中心严格对齐 (0, 0, 0)。"""
    import numpy as np

    bounds = mesh.bounds
    if bounds is None:
        return mesh
    min_v, max_v = bounds[0], bounds[1]
    height = float(max_v[1] - min_v[1])
    if height < 1e-6:
        return mesh

    scale = target_height_m / height
    cx = float((min_v[0] + max_v[0]) * 0.5)
    min_y = float(min_v[1])
    cz = float((min_v[2] + max_v[2]) * 0.5)

    t_mat = np.eye(4, dtype=np.float64)
    t_mat[:3, 3] = [-cx, -min_y, -cz]
    mesh.apply_transform(t_mat)

    s_mat = np.eye(4, dtype=np.float64)
    s_mat[0, 0] = scale
    s_mat[1, 1] = scale
    s_mat[2, 2] = scale
    mesh.apply_transform(s_mat)

    new_b = mesh.bounds
    print(
        f"[hy3d] 已归一化 GLB 尺寸: height={new_b[1][1] - new_b[0][1]:.4f}m, "
        f"min={np.round(new_b[0], 4).tolist()}, max={np.round(new_b[1], 4).tolist()}",
        flush=True,
    )
    return mesh


def _build_lossless_figure_viewer_html(glb_bytes: bytes, title: str = "Bunny Figure · 360° 3D 展台") -> str:
    """生成零烘焙损失、直接加载原生 2K PBR GLB 的单文件交互 360° 手办展示网页。"""
    glb_b64 = base64.b64encode(glb_bytes).decode("ascii")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
  <link rel="icon" href="data:," />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{ width: 100%; height: 100%; overflow: hidden; background: #181a20; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; color: #f4f5f7; }}
    #canvas-wrap {{ position: fixed; inset: 0; }}
    #loading {{ position: fixed; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; background: rgba(20, 22, 28, 0.94); z-index: 20; gap: 12px; }}
    #loading.hidden {{ display: none; }}
    .spinner {{ width: 32px; height: 32px; border: 3px solid rgba(255,255,255,0.18); border-top-color: #f48fb1; border-radius: 50%; animation: spin 0.85s linear infinite; }}
    @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
    #info {{ position: fixed; top: 14px; left: 14px; padding: 10px 14px; border-radius: 12px; background: rgba(20, 22, 28, 0.72); backdrop-filter: blur(10px); border: 1px solid rgba(255,255,255,0.12); font-size: 12px; line-height: 1.65; z-index: 10; }}
    #hud-bar {{ position: fixed; left: 50%; bottom: 18px; transform: translateX(-50%); display: flex; flex-wrap: wrap; justify-content: center; gap: 6px; padding: 8px 10px; border-radius: 999px; background: rgba(20, 22, 28, 0.76); backdrop-filter: blur(10px); border: 1px solid rgba(255,255,255,0.14); z-index: 10; }}
    #hud-bar button {{ border: none; background: transparent; color: #dce0e6; padding: 7px 13px; border-radius: 999px; cursor: pointer; font-size: 13px; transition: all 0.2s; }}
    #hud-bar button:hover {{ background: rgba(255,255,255,0.12); color: #fff; }}
    #hud-bar button.active {{ background: #f48fb1; color: #1b1116; font-weight: 600; }}
  </style>
  <script type="importmap">
  {{
    "imports": {{
      "three": "https://unpkg.com/three@0.168.0/build/three.module.js",
      "three/addons/": "https://unpkg.com/three@0.168.0/examples/jsm/"
    }}
  }}
  </script>
</head>
<body>
  <div id="canvas-wrap"></div>
  <div id="loading">
    <div class="spinner"></div>
    <div id="loading-text">正在加载高精 3D 手办模型...</div>
  </div>
  <div id="info">
    <strong>{title}</strong><br />
    左键拖动：360° 旋转 ｜ 滚轮：缩放 ｜ 右键：平移
  </div>
  <div id="hud-bar"></div>

  <script type="module">
    import * as THREE from 'three';
    import {{ OrbitControls }} from 'three/addons/controls/OrbitControls.js';
    import {{ GLTFLoader }} from 'three/addons/loaders/GLTFLoader.js';
    import {{ RoomEnvironment }} from 'three/addons/environments/RoomEnvironment.js';

    const GLB_BASE64 = "{glb_b64}";
    const PRESETS = [
      {{ id: 'front', label: '正面', pos: [0.0, 0.145, 0.44], target: [0.0, 0.118, 0.0] }},
      {{ id: 'right45', label: '侧身 45°', pos: [0.32, 0.145, 0.30], target: [0.0, 0.118, 0.0] }},
      {{ id: 'back', label: '背面', pos: [0.0, 0.145, -0.44], target: [0.0, 0.118, 0.0] }},
      {{ id: 'left45', label: '左侧 45°', pos: [-0.32, 0.145, 0.30], target: [0.0, 0.118, 0.0] }},
      {{ id: 'closeup', label: '面部特写', pos: [0.03, 0.185, 0.22], target: [0.0, 0.165, 0.0] }},
    ];

    const wrap = document.getElementById('canvas-wrap');
    const renderer = new THREE.WebGLRenderer({{ antialias: true, powerPreference: 'high-performance' }});
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.05;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    wrap.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    let darkTheme = true;
    scene.background = new THREE.Color(0x1b1d24);

    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environmentIntensity = 0.65;

    const camera = new THREE.PerspectiveCamera(34, window.innerWidth / window.innerHeight, 0.01, 20);
    camera.position.set(...PRESETS[0].pos);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.06;
    controls.minDistance = 0.12;
    controls.maxDistance = 1.5;
    controls.target.set(...PRESETS[0].target);
    controls.autoRotate = false;
    controls.autoRotateSpeed = 1.4;
    controls.update();

    const keyLight = new THREE.DirectionalLight(0xfff5ec, 1.55);
    keyLight.position.set(0.7, 1.2, 0.9);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.set(1024, 1024);
    keyLight.shadow.bias = -0.0004;
    scene.add(keyLight);

    const fillLight = new THREE.DirectionalLight(0xeef4ff, 0.72);
    fillLight.position.set(-0.9, 0.6, 0.6);
    scene.add(fillLight);

    const rimLight = new THREE.DirectionalLight(0xffd6e6, 0.95);
    rimLight.position.set(0.0, 0.9, -1.0);
    scene.add(rimLight);

    const floorGeo = new THREE.CylinderGeometry(0.18, 0.19, 0.012, 64);
    const floorMat = new THREE.MeshStandardMaterial({{ color: 0x262933, roughness: 0.42, metalness: 0.08 }});
    const plinth = new THREE.Mesh(floorGeo, floorMat);
    plinth.position.y = -0.006;
    plinth.receiveShadow = true;
    scene.add(plinth);

    let animState = null;
    function flyTo(preset) {{
      animState = {{
        start: performance.now(),
        duration: 550,
        fromPos: camera.position.clone(),
        toPos: new THREE.Vector3(...preset.pos),
        fromLook: controls.target.clone(),
        toLook: new THREE.Vector3(...preset.target),
      }};
    }}

    const hud = document.getElementById('hud-bar');
    const btns = [];
    PRESETS.forEach((p, idx) => {{
      const b = document.createElement('button');
      b.textContent = p.label;
      if (idx === 0) b.classList.add('active');
      b.onclick = () => {{
        btns.forEach(x => x.classList.remove('active'));
        b.classList.add('active');
        flyTo(p);
      }};
      hud.appendChild(b);
      btns.push(b);
    }});

    const spinBtn = document.createElement('button');
    spinBtn.textContent = '自动旋转';
    spinBtn.onclick = () => {{
      controls.autoRotate = !controls.autoRotate;
      spinBtn.classList.toggle('active', controls.autoRotate);
    }};
    hud.appendChild(spinBtn);

    const themeBtn = document.createElement('button');
    themeBtn.textContent = '浅色影棚';
    themeBtn.onclick = () => {{
      darkTheme = !darkTheme;
      scene.background = new THREE.Color(darkTheme ? 0x1b1d24 : 0xeae8e4);
      floorMat.color.setHex(darkTheme ? 0x262933 : 0xd9d6d0);
      themeBtn.textContent = darkTheme ? '浅色影棚' : '暗色展柜';
    }};
    hud.appendChild(themeBtn);

    const binStr = atob(GLB_BASE64);
    const bytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);

    const loader = new GLTFLoader();
    loader.parse(bytes.buffer, '', (gltf) => {{
      const model = gltf.scene;
      model.traverse((node) => {{
        if (node.isMesh) {{
          node.castShadow = true;
          node.receiveShadow = true;
          if (node.material) {{
            node.material.roughness = Math.max(0.32, node.material.roughness ?? 0.42);
            node.material.metalness = Math.min(0.08, node.material.metalness ?? 0.0);
          }}
        }}
      }});
      scene.add(model);
      document.getElementById('loading').classList.add('hidden');
    }}, (err) => {{
      document.getElementById('loading-text').textContent = '模型加载失败: ' + err;
    }});

    window.addEventListener('resize', () => {{
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(window.innerWidth, window.innerHeight);
    }});

    function animate(now) {{
      requestAnimationFrame(animate);
      if (animState) {{
        const t = Math.min((now - animState.start) / animState.duration, 1);
        const ease = 1 - Math.pow(1 - t, 3);
        camera.position.lerpVectors(animState.fromPos, animState.toPos, ease);
        controls.target.lerpVectors(animState.fromLook, animState.toLook, ease);
        if (t >= 1) animState = null;
      }}
      controls.update();
      renderer.render(scene, camera);
    }}
    requestAnimationFrame(animate);
  </script>
</body>
</html>
"""


def _recenter_rgba_image(image: "Image.Image", border_ratio: float = 0.2) -> "Image.Image":
    """与 Hunyuan3DPaintPipeline.recenter_image 完全一致的居中裁切留白。"""
    import numpy as np
    from PIL import Image

    if image.mode == "RGB":
        return image
    if image.mode == "L":
        return image.convert("RGB")
    alpha_channel = np.array(image)[:, :, 3]
    non_zero = np.argwhere(alpha_channel > 0)
    if non_zero.size == 0:
        raise ValueError("输入抠图全透明")
    min_r, min_c = non_zero.min(axis=0)
    max_r, max_c = non_zero.max(axis=0)
    cropped = image.crop((min_c, min_r, max_c + 1, max_r + 1))
    w, h = cropped.size
    bw = int(w * border_ratio)
    bh = int(h * border_ratio)
    nw, nh = w + 2 * bw, h + 2 * bh
    sq = max(nw, nh)
    out = Image.new("RGBA", (sq, sq), (255, 255, 255, 0))
    out.paste(cropped, ((sq - nw) // 2 + bw, (sq - nh) // 2 + bh))
    return out


def _stage_delight(args: argparse.Namespace, hy3d_dir: Path, inputs_dir: Path) -> None:
    """独立子进程：仅加载去高光模型 Light_Shadow_Remover -> 输出 inputs/delighted_front.png 后立即释放内存。"""
    if str(hy3d_dir) not in sys.path:
        sys.path.insert(0, str(hy3d_dir))

    import huggingface_hub
    from PIL import Image
    from hy3dgen.texgen.pipelines import Hunyuan3DTexGenConfig
    from hy3dgen.texgen.utils.dehighlight_utils import Light_Shadow_Remover

    _log_mem("delight_start")
    t0 = time.time()
    snap_dir = huggingface_hub.snapshot_download(
        repo_id="tencent/Hunyuan3D-2",
        allow_patterns=["hunyuan3d-delight-v2-0/*"],
    )
    delight_dir = os.path.join(snap_dir, "hunyuan3d-delight-v2-0")
    cfg = Hunyuan3DTexGenConfig(delight_dir, "", args.paint_subfolder)
    remover = Light_Shadow_Remover(cfg)

    front_img = Image.open(inputs_dir / "cutout_front.png").convert("RGBA")
    recentered = _recenter_rgba_image(front_img, border_ratio=0.2)
    delighted = remover(recentered)
    out_path = inputs_dir / "delighted_front.png"
    delighted.save(out_path)
    if hasattr(os, "sync"):
        os.sync()
    print(f"[hy3d] 去高光完成: {out_path.name} ({delighted.size}) | 耗时={time.time() - t0:.1f}s", flush=True)


def _patch_unet_modules_safetensors(mod_path: Path) -> bool:
    """将 Tencent 硬编码的 diffusion_pytorch_model.bin 改为优先零拷贝加载 3.5GB FP16 .safetensors。"""
    import py_compile

    if not mod_path.exists():
        return False
    text = mod_path.read_text(encoding="utf-8")
    if "diffusion_pytorch_model.safetensors" in text:
        return False
    old_line = "        unet_ckpt = torch.load(unet_ckpt_path, map_location='cpu', weights_only=True)"
    if old_line not in text:
        return False
    new_block = (
        "        unet = unet.to(torch_dtype)\n"
        "        _safe_ckpt = os.path.join(pretrained_model_name_or_path, 'diffusion_pytorch_model.safetensors')\n"
        "        if os.path.exists(_safe_ckpt):\n"
        "            from safetensors.torch import load_file as _load_sf\n"
        "            unet_ckpt = _load_sf(_safe_ckpt, device='cpu')\n"
        "        else:\n"
        "            unet_ckpt = torch.load(unet_ckpt_path, map_location='cpu', weights_only=True)"
    )
    patched = text.replace(old_line, new_block, 1)
    # 若为 HF snapshot 符号链接，先 unlink 再写入独立文件，不污染 blobs 目录
    if mod_path.is_symlink():
        mod_path.unlink()
    mod_path.write_text(patched, encoding="utf-8")
    py_compile.compile(str(mod_path), doraise=True)
    return True


def _ensure_safetensors_in_paint_dir(mv_dir: Path, hy3d_dir: Path) -> None:
    """删除 7GB FP32 unet .bin，修补 unet/modules.py 读取 FP16 safetensors，并转换 vae/text_encoder。"""
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file

    # 1. 若本地缓存已有 7GB FP32 unet .bin 且同目录存在 3.5GB .safetensors，直接移除 .bin 防误加载
    unet_bin = mv_dir / "unet" / "diffusion_pytorch_model.bin"
    unet_safe = mv_dir / "unet" / "diffusion_pytorch_model.safetensors"
    if unet_bin.exists() and unet_safe.exists():
        try:
            unet_bin.unlink()
            print("[hy3d] 已清理冗余 7GB unet .bin，强制使用 3.5GB safetensors", flush=True)
        except OSError:
            pass

    # 2. 修补 unet/modules.py：Tencent 源码硬编码 torch.load('diffusion_pytorch_model.bin')，改为优先读 .safetensors
    patched_any = False
    for mod_p in (
        mv_dir / "unet" / "modules.py",
        hy3d_dir / "hy3dgen" / "texgen" / "hunyuanpaint" / "unet" / "modules.py",
    ):
        if _patch_unet_modules_safetensors(mod_p):
            print(f"[hy3d] 已修补 {mod_p} 优先加载 FP16 safetensors", flush=True)
            patched_any = True
    # 清理 diffusers 缓存的旧版 local/modules.py，确保重载修补后的版本
    hf_home = Path(os.environ.get("HF_HOME", "/content/hf_cache"))
    dm_cache = hf_home / "modules" / "diffusers_modules"
    if dm_cache.exists():
        shutil.rmtree(dm_cache, ignore_errors=True)
        if patched_any:
            print("[hy3d] 已清理 diffusers_modules 缓存以重载新版 unet/modules.py", flush=True)

    # 3. 转换 vae 与 text_encoder 的小 .bin 为 fp16 safetensors（附带 metadata={"format": "pt"} 兼容 transformers）
    conversions = [
        (mv_dir / "vae" / "diffusion_pytorch_model.bin", mv_dir / "vae" / "diffusion_pytorch_model.safetensors"),
        (mv_dir / "text_encoder" / "pytorch_model.bin", mv_dir / "text_encoder" / "model.safetensors"),
    ]
    for bin_p, safe_p in conversions:
        if not bin_p.exists():
            continue
        need_convert = not safe_p.exists()
        if not need_convert:
            try:
                with safe_open(str(safe_p), framework="pt") as sf:
                    if (sf.metadata() or {}).get("format") != "pt":
                        need_convert = True
            except Exception:
                need_convert = True
        if need_convert:
            print(f"[hy3d] 转换 {bin_p.parent.name}/{bin_p.name} -> {safe_p.name} (fp16 safetensors, format=pt)...", flush=True)
            sd = torch.load(str(bin_p), map_location="cpu", weights_only=False)
            clean_sd = {}
            for k, v in sd.items():
                if isinstance(v, torch.Tensor):
                    t = v.detach().contiguous()
                    if t.is_floating_point():
                        t = t.to(torch.float16)
                    clean_sd[k] = t.clone()
            save_file(clean_sd, str(safe_p), metadata={"format": "pt"})
            del sd, clean_sd
            gc.collect()


def _stage_paint(
    args: argparse.Namespace,
    hy3d_dir: Path,
    drive_root: Path,
    inputs_dir: Path,
    assets_dir: Path,
    web_dir: Path,
    logs_dir: Path,
) -> None:
    """独立子进程：仅加载 Multiview_Diffusion_Net（全 safetensors mmap，<3GB CPU RAM，T4/L4 均可稳跑）。"""
    if str(hy3d_dir) not in sys.path:
        sys.path.insert(0, str(hy3d_dir))

    import huggingface_hub
    import torch
    import trimesh
    from PIL import Image
    from hy3dgen.texgen.pipelines import Hunyuan3DPaintPipeline, Hunyuan3DTexGenConfig
    from hy3dgen.texgen.utils.multiview_utils import Multiview_Diffusion_Net

    _log_mem("paint_start")
    white_glb = assets_dir / "figure_bunny_white.glb"
    if not white_glb.is_file():
        raise FileNotFoundError(f"未找到白模: {white_glb}")

    delighted_path = inputs_dir / "delighted_front.png"
    if not delighted_path.is_file():
        raise FileNotFoundError(f"未找到去高光参考图: {delighted_path}")

    loaded = trimesh.load(str(white_glb), force="mesh")
    if isinstance(loaded, trimesh.Scene):
        mesh = trimesh.util.concatenate(list(loaded.geometry.values()))
    else:
        mesh = loaded

    delighted_img = Image.open(delighted_path).convert("RGB")

    class _PaintOnlyPipeline(Hunyuan3DPaintPipeline):
        def load_models(self):
            torch.cuda.empty_cache()
            # 去高光已由独立子进程 --stage delight 完成，此处直接透传避免双模型叠加 OOM
            self.models["delight_model"] = lambda img: img
            self.models["multiview_model"] = Multiview_Diffusion_Net(self.config)
            pipe = self.models["multiview_model"].pipeline
            # 注意：严禁调用 pipe.enable_attention_slicing()，会覆盖 UNet2p5DConditionModel 的跨视角注意力！
            # 仅开启 VAE slicing 降低解码显存峰值。
            if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_slicing"):
                try:
                    pipe.vae.enable_slicing()
                except Exception:
                    pass

    t_paint = time.time()
    print(f"[hy3d] 下载/加载 Multiview Paint ({args.paint_subfolder})（跳过 7GB 冗余 unet .bin）...", flush=True)
    snap_dir = huggingface_hub.snapshot_download(
        repo_id="tencent/Hunyuan3D-2",
        allow_patterns=[f"{args.paint_subfolder}/*"],
        ignore_patterns=["**/unet/*.bin", "*/unet/*.bin"],
    )
    mv_dir = Path(snap_dir) / args.paint_subfolder
    _ensure_safetensors_in_paint_dir(mv_dir, hy3d_dir)
    cfg = Hunyuan3DTexGenConfig("", str(mv_dir), args.paint_subfolder)
    pipe_paint = _PaintOnlyPipeline(cfg)
    _log_mem("paint_loaded")

    textured_mesh = pipe_paint(mesh, image=delighted_img)
    print(f"[hy3d] 2K 贴图绘制完成 | 耗时={time.time() - t_paint:.1f}s", flush=True)

    del pipe_paint
    gc.collect()
    torch.cuda.empty_cache()

    textured_mesh = _normalize_trimesh_for_studio(textured_mesh, target_height_m=args.target_height)
    out_glb = assets_dir / "figure_bunny.glb"
    textured_mesh.export(str(out_glb))
    glb_bytes = out_glb.read_bytes()
    print(f"[hy3d] 已导出带 2K 贴图手办 GLB: {out_glb} ({len(glb_bytes) / 1024:.1f} KB)", flush=True)

    if args.sync_bedroom:
        bed_assets = drive_root / "projects" / "my_bedroom" / "assets"
        bed_assets.mkdir(parents=True, exist_ok=True)
        bed_glb = bed_assets / "figure_bunny.glb"
        shutil.copy2(out_glb, bed_glb)
        print(f"[hy3d] 已自动同步至卧室场景资产目录: {bed_glb}", flush=True)

    viewer_html = web_dir / "viewer_figure.html"
    viewer_html.write_text(_build_lossless_figure_viewer_html(glb_bytes), encoding="utf-8")
    print(f"[hy3d] 已生成无损 360° 交互展台: {viewer_html} ({viewer_html.stat().st_size / 1024:.1f} KB)", flush=True)

    gpu_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "unknown"
    meta = {
        "project": args.project,
        "timestamp": _now_iso(),
        "gpu": gpu_name,
        "faces": int(len(textured_mesh.faces)),
        "target_height_m": args.target_height,
        "glb_path": str(out_glb),
        "glb_bytes": len(glb_bytes),
        "viewer_html": str(viewer_html),
    }
    (logs_dir / "hunyuan3d_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if hasattr(os, "sync"):
        os.sync()


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="使用 Hunyuan3D-2mv 多视角生成高精手办 GLB 与无损 360° WebGL 展台")
    p.add_argument("--drive-root", default="/content/drive/MyDrive/blender_studio")
    p.add_argument("--project", default="bunny_figure")
    p.add_argument("--sync-bedroom", action="store_true", help="同步导出 figure_bunny.glb 到 projects/my_bedroom/assets/")
    p.add_argument("--target-height", type=float, default=0.23, help="归一化后的真实手办高度（米）")
    p.add_argument("--steps", type=int, default=50, help="Hunyuan3D-2mv 几何采样步数")
    p.add_argument("--octree-res", type=int, default=380, help="Marching Cubes 八叉树分辨率")
    p.add_argument("--max-faces", type=int, default=40000, help="贴图前减面目标面数")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--paint-subfolder", default="hunyuan3d-paint-v2-0-turbo", help="贴图模型子目录")
    p.add_argument("--force", action="store_true", help="强制重新生成（忽略已有白模/抠图断点）")
    # 内部子阶段调度参数（用于彻底进程隔离防 CPU RAM OOM）
    p.add_argument("--stage", default="all", choices=("all", "cutout_one", "shape", "delight", "paint"))
    p.add_argument("--src", default="")
    p.add_argument("--dst", default="")
    p.add_argument("--rembg-model", default="birefnet-general")
    return p.parse_args()


def main() -> int:
    args = _parse_args()
    drive_root = Path(args.drive_root)
    proj_dir = drive_root / "projects" / args.project
    inputs_dir = proj_dir / "inputs"
    assets_dir = proj_dir / "assets"
    web_dir = proj_dir / "web"
    logs_dir = proj_dir / "logs"
    hy3d_dir = Path("/content/Hunyuan3D-2")
    script_path = Path(__file__).resolve()

    os.environ.setdefault("HF_HOME", "/content/hf_cache")
    os.environ.setdefault("HY3DGEN_MODELS", "/content/hf_cache/hy3dgen")

    if args.stage == "cutout_one":
        _stage_cutout_one(Path(args.src), Path(args.dst), args.rembg_model)
        return 0
    if args.stage == "shape":
        _stage_shape(args, hy3d_dir, inputs_dir, assets_dir)
        return 0
    if args.stage == "delight":
        _stage_delight(args, hy3d_dir, inputs_dir)
        return 0
    if args.stage == "paint":
        _stage_paint(args, hy3d_dir, drive_root, inputs_dir, assets_dir, web_dir, logs_dir)
        return 0

    global _LOG_FILE
    for d in (assets_dir, web_dir, logs_dir):
        d.mkdir(parents=True, exist_ok=True)
    _LOG_FILE = logs_dir / "hunyuan3d.log"
    _LOG_FILE.write_text(f"=== Hunyuan3D run started {_now_iso()} ===\n", encoding="utf-8")

    t0 = time.time()
    _log_line(f"[hy3d] === 启动 Hunyuan3D-2mv 多视角手办重建 v2.2 ({_now_iso()}) ===")
    _log_mem("start")

    # 1. 环境准备与编译（子进程独立安装）
    _ensure_hunyuan3d_env(hy3d_dir)

    # 2. 逐张子进程抠图（单张结束即回收全部 ONNX RAM，并断点复用已有 cutout_*.png）
    _run_cutout_orchestrator(inputs_dir, script_path, force_recut=args.force)

    # 3. 独立子进程跑 4 视角几何重建（如云盘已有白模可断点复用）
    white_glb = assets_dir / "figure_bunny_white.glb"
    common = [
        "--drive-root", str(drive_root),
        "--project", args.project,
        "--target-height", str(args.target_height),
        "--steps", str(args.steps),
        "--octree-res", str(args.octree_res),
        "--max-faces", str(args.max_faces),
        "--seed", str(args.seed),
        "--paint-subfolder", args.paint_subfolder,
    ]
    if args.sync_bedroom:
        common.append("--sync-bedroom")

    if not args.force and white_glb.is_file() and white_glb.stat().st_size > 100_000:
        _log_line(f"[hy3d] 复用已有白模断点: {white_glb} ({white_glb.stat().st_size / 1024:.1f} KB)")
    else:
        _run([sys.executable, str(script_path), "--stage", "shape", *common])

    # 4. 独立子进程跑去高光（释放 ~4.5GB 内存后再进 Paint，12.7GB T4 也能稳过）
    delighted_path = inputs_dir / "delighted_front.png"
    if not args.force and delighted_path.is_file() and delighted_path.stat().st_size > 10_000:
        _log_line(f"[hy3d] 复用已有去高光断点: {delighted_path}")
    else:
        _run([sys.executable, str(script_path), "--stage", "delight", *common])

    # 5. 独立子进程仅加载 Multiview Paint -> 2K 贴图 + 归一化 + 无损 360° 展台生成
    _run([sys.executable, str(script_path), "--stage", "paint", *common])

    _log_line(f"[hy3d] === 全部阶段完成 | 总耗时={time.time() - t0:.1f}s ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
