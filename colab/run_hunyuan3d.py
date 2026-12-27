"""Colab L4 端到端多视角手办 3D 重建脚本（Hunyuan3D-2mv 形状 + Hunyuan3D-2 2K 贴图 + 无损 WebGL 360° 展示）。

工作流：
1. 读取 projects/<project>/inputs/{front,left,back,right}.{jpg,png} 4 视角裁剪图；
2. 智能抠图 + 中心主连通域过滤（彻底剔除边缘水瓶/笔记本残留）并保存 cutout_*.png 供核验；
3. 使用 tencent/Hunyuan3D-2mv (4 视角) 生成高精度 3D 几何并清理/减面至 40k 面，释放显存；
4. 使用 tencent/Hunyuan3D-2 Paint 生成 2048px 贴图；
5. 统一归一化至真实 1/7 PVC 手办高度（0.23m，底面中心落于原点），导出：
   - projects/<project>/assets/figure_bunny.glb
   - （可选同步）projects/my_bedroom/assets/figure_bunny.glb
   - projects/<project>/web/viewer_figure.html（无烘焙损失、原生 2K PBR 贴图 360° 交互展台）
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
from typing import Dict, List, Optional, Tuple


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _run(cmd: List[str], cwd: Optional[Path] = None, env: Optional[Dict[str, str]] = None, check: bool = True) -> int:
    print(f"[hy3d] $ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"命令失败 (exit={proc.returncode}): {' '.join(cmd)}")
    return proc.returncode


def _ensure_hunyuan3d_env(hy3d_dir: Path) -> None:
    """在 Colab L4 上安装与锁定兼容版依赖，并编译 custom_rasterizer 与 mesh_processor。"""
    if not hy3d_dir.is_dir():
        _run(["git", "clone", "--depth", "1", "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.git", str(hy3d_dir)])

    # 锁定 diffusers/transformers 版本，规避 2026 新版 DINOv2 key 重命名 (#382) 与 remote_code 报错 (#379)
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

    # 优先安装 onnxruntime，避免与 Colab CUDA 库冲突
    rc_ort = _run([sys.executable, "-m", "pip", "install", "-q", "onnxruntime"], check=False)
    if rc_ort != 0:
        print("[hy3d] 警告: onnxruntime 安装返回非零，尝试继续...", flush=True)

    # 防御性补丁：确保 multiview_utils.py 传入 trust_remote_code=True（#379）
    mv_utils = hy3d_dir / "hy3dgen" / "texgen" / "utils" / "multiview_utils.py"
    if mv_utils.is_file():
        src = mv_utils.read_text(encoding="utf-8")
        if "trust_remote_code" not in src and "from_pretrained(" in src:
            patched = src.replace("from_pretrained(", "from_pretrained(trust_remote_code=True, ")
            mv_utils.write_text(patched, encoding="utf-8")
            print("[hy3d] 已为 multiview_utils.py 注入 trust_remote_code=True 防御补丁", flush=True)

    env = os.environ.copy()
    env.setdefault("TORCH_CUDA_ARCH_LIST", "7.5;8.0;8.6;8.9;9.0")
    env.setdefault("MAX_JOBS", "4")

    # 编译 1: custom_rasterizer (CUDA 扩展)
    cr_check = subprocess.run([sys.executable, "-c", "import custom_rasterizer"], capture_output=True)
    if cr_check.returncode != 0:
        cr_dir = hy3d_dir / "hy3dgen" / "texgen" / "custom_rasterizer"
        print("[hy3d] 编译 custom_rasterizer CUDA 扩展（约 40-60 秒）...", flush=True)
        _run([sys.executable, "-m", "pip", "install", "--no-build-isolation", "--no-deps", "."], cwd=cr_dir, env=env)
    else:
        print("[hy3d] custom_rasterizer 已就绪（跳过重复编译）", flush=True)

    # 编译 2: differentiable_renderer / mesh_processor (C++ pybind11 扩展)
    dr_dir = hy3d_dir / "hy3dgen" / "texgen" / "differentiable_renderer"
    if not list(dr_dir.glob("mesh_processor*.so")):
        print("[hy3d] 编译 differentiable_renderer / mesh_processor 扩展...", flush=True)
        _run([sys.executable, "setup.py", "build_ext", "--inplace"], cwd=dr_dir, env=env)
    else:
        print("[hy3d] mesh_processor 扩展已就绪（跳过重复编译）", flush=True)

    if str(hy3d_dir) not in sys.path:
        sys.path.insert(0, str(hy3d_dir))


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

    # 中心 ROI：x ∈ [0.22w, 0.78w], y ∈ [0.15h, 0.90h]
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
        # 回退最大连通域
        areas = [int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, num_labels)]
        best_lbl = 1 + int(np.argmax(areas))

    main_mask = (labels == best_lbl).astype(np.uint8)
    # 膨胀 40px 以保留与主体邻近的半透明发环/飘逸发尖，同时剔除贴边杂物
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (81, 81))
    near_main = cv2.dilate(main_mask, kernel)

    keep = main_mask.copy()
    for lbl in range(1, num_labels):
        if lbl == best_lbl:
            continue
        comp = (labels == lbl).astype(np.uint8)
        comp_area = int(stats[lbl, cv2.CC_STAT_AREA])
        # 仅保留紧挨主体且不贴左右外边缘的小配件碎片
        x_l = int(stats[lbl, cv2.CC_STAT_LEFT])
        x_r = x_l + int(stats[lbl, cv2.CC_STAT_WIDTH])
        touches_side_border = x_l <= 3 or x_r >= (w - 3)
        if not touches_side_border and comp_area >= 40 and np.any((comp & near_main) > 0):
            keep |= comp

    out = arr.copy()
    out[:, :, 3] = np.where(keep > 0, alpha, 0)
    return Image.fromarray(out, mode="RGBA")


def _load_and_cutout_views(inputs_dir: Path) -> Dict[str, "Image.Image"]:
    """加载 front/left/back/right 视图并执行智能抠图，输出 cutout_*.png 以便人工核验。"""
    from PIL import Image
    from rembg import new_session, remove

    view_files: Dict[str, Path] = {}
    for view in ("front", "left", "back", "right"):
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            cand = inputs_dir / f"{view}{ext}"
            if cand.is_file() and cand.stat().st_size > 0:
                view_files[view] = cand
                break

    if "front" not in view_files:
        raise FileNotFoundError(f"在 {inputs_dir} 未找到 front.jpg / front.png")

    print(f"[hy3d] 发现输入视角 ({len(view_files)}): {', '.join(view_files.keys())}", flush=True)

    # 优先使用 birefnet-general（发丝与半透明光环边缘更锐利），失败自动回退 isnet-general-use / u2net
    session = None
    for model_name in ("birefnet-general", "isnet-general-use", "u2net"):
        try:
            session = new_session(model_name)
            print(f"[hy3d] 抠图模型已加载: {model_name}", flush=True)
            break
        except Exception as exc:
            print(f"[hy3d] 抠图模型 {model_name} 不可用，尝试回退: {exc}", flush=True)

    cutouts: Dict[str, Image.Image] = {}
    for view, path in view_files.items():
        img = Image.open(path).convert("RGB")
        rgba = remove(img, session=session, bgcolor=[255, 255, 255, 0]) if session is not None else remove(img, bgcolor=[255, 255, 255, 0])
        rgba = _filter_center_subject_rgba(rgba)
        cutout_path = inputs_dir / f"cutout_{view}.png"
        rgba.save(cutout_path)
        cutouts[view] = rgba
        print(f"[hy3d] 已完成抠图并保存: {cutout_path.name} ({rgba.size})", flush=True)

    return cutouts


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

    # 先平移底面中心到原点，再统一缩放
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

    // 棚拍三点布光 + 圆形展台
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

    // Base64 -> ArrayBuffer -> GLTFLoader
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
    return p.parse_args()


def main() -> int:
    args = _parse_args()
    drive_root = Path(args.drive_root)
    proj_dir = drive_root / "projects" / args.project
    inputs_dir = proj_dir / "inputs"
    assets_dir = proj_dir / "assets"
    web_dir = proj_dir / "web"
    logs_dir = proj_dir / "logs"
    for d in (assets_dir, web_dir, logs_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 将大型 HF 权重缓存放在 Colab 高速本地 SSD，避免撑爆 15GB Google Drive
    os.environ.setdefault("HF_HOME", "/content/hf_cache")
    os.environ.setdefault("HY3DGEN_MODELS", "/content/hf_cache/hy3dgen")

    t0 = time.time()
    print(f"[hy3d] === 启动 Hunyuan3D-2mv 多视角手办重建 ({_now_iso()}) ===", flush=True)

    hy3d_dir = Path("/content/Hunyuan3D-2")
    _ensure_hunyuan3d_env(hy3d_dir)

    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("未检测到 CUDA GPU，请在 Colab 菜单选择 L4 GPU 运行时！")
    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
    print(f"[hy3d] 检测到 GPU: {gpu_name} ({vram_gb:.1f} GB VRAM)", flush=True)

    # Step 1: 抠图 + 主体连通域净化
    cutouts = _load_and_cutout_views(inputs_dir)

    # Step 2: 4 视角几何重建 (tencent/Hunyuan3D-2mv)
    from hy3dgen.shapegen import (
        DegenerateFaceRemover,
        FaceReducer,
        FloaterRemover,
        Hunyuan3DDiTFlowMatchingPipeline,
    )

    print("[hy3d] 加载 tencent/Hunyuan3D-2mv 几何生成模型...", flush=True)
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
    print(
        f"[hy3d] 几何生成完成 | 耗时={time.time() - t_shape:.1f}s | 原始面数={len(mesh.faces)}",
        flush=True,
    )

    # 释放几何模型显存，给 2K 贴图管线腾出充足显存
    del pipe_shape
    gc.collect()
    torch.cuda.empty_cache()

    # 清理悬浮碎片与退化面并减面，保证 UV 展平与 2K 烘焙干净锐利
    mesh = FloaterRemover()(mesh)
    mesh = DegenerateFaceRemover()(mesh)
    mesh = FaceReducer()(mesh, max_facenum=args.max_faces)
    print(f"[hy3d] 网格清理与减面完成 | 目标面数={len(mesh.faces)}", flush=True)

    white_glb = assets_dir / "figure_bunny_white.glb"
    mesh.export(str(white_glb))
    print(f"[hy3d] 已保存白模备份: {white_glb} ({white_glb.stat().st_size / 1024:.1f} KB)", flush=True)

    # Step 3: 2K 贴图绘制 (tencent/Hunyuan3D-2 Paint)
    from hy3dgen.texgen import Hunyuan3DPaintPipeline

    print(f"[hy3d] 加载 tencent/Hunyuan3D-2 ({args.paint_subfolder}) 2K 贴图绘制管线...", flush=True)
    t_paint = time.time()
    pipe_paint = Hunyuan3DPaintPipeline.from_pretrained(
        "tencent/Hunyuan3D-2",
        subfolder=args.paint_subfolder,
    )
    textured_mesh = pipe_paint(mesh, image=cutouts["front"])
    print(f"[hy3d] 2K 贴图绘制完成 | 耗时={time.time() - t_paint:.1f}s", flush=True)

    del pipe_paint
    gc.collect()
    torch.cuda.empty_cache()

    # Step 4: 归一化真实尺寸（23cm，底面中心落于原点）并导出 GLB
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

    # Step 5: 生成无损原生 PBR 单文件 WebGL 360° 展台
    viewer_html = web_dir / "viewer_figure.html"
    viewer_html.write_text(_build_lossless_figure_viewer_html(glb_bytes), encoding="utf-8")
    print(f"[hy3d] 已生成无损 360° 交互展台: {viewer_html} ({viewer_html.stat().st_size / 1024:.1f} KB)", flush=True)

    meta = {
        "project": args.project,
        "timestamp": _now_iso(),
        "gpu": gpu_name,
        "views": sorted(cutouts.keys()),
        "faces": int(len(textured_mesh.faces)),
        "target_height_m": args.target_height,
        "glb_path": str(out_glb),
        "glb_bytes": len(glb_bytes),
        "viewer_html": str(viewer_html),
        "elapsed_sec": round(time.time() - t0, 2),
    }
    (logs_dir / "hunyuan3d_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if hasattr(os, "sync"):
        os.sync()
    print(f"[hy3d] === 全部完成 | 总耗时={meta['elapsed_sec']}s ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
