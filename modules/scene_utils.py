"""公共场景与渲染配置工具（v2.1：多项目隔离 + 共享资产缓存 + Blender 4.2 适配）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def ensure_repo_in_sys_path(script_file: str) -> Path:
    """将仓库根目录注入 sys.path，确保任意工作目录下均可 import modules.xxx。"""
    script_path = Path(script_file).resolve()
    repo_root = script_path.parent
    if repo_root.name == "colab":
        repo_root = repo_root.parent
    root_str = str(repo_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    return repo_root


def parse_blender_script_args(argv: Optional[List[str]] = None) -> List[str]:
    """提取 Blender 命令行 `--` 分隔符之后的自定义参数列表。"""
    args = sys.argv if argv is None else argv
    if "--" in args:
        return list(args[args.index("--") + 1 :])
    return []


def load_config(config_path: Optional[str] = None, repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """读取全局配置文件 config.json。"""
    if config_path:
        path = Path(config_path).expanduser().resolve()
    else:
        base = repo_root if repo_root is not None else Path(__file__).resolve().parent.parent
        path = base / "config.json"
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"配置文件根节点必须为 JSON 对象: {path}")
    return data


def get_project_name(config: Dict[str, Any], project_override: Optional[str] = None) -> str:
    """返回规范化项目名（仅允许英文小写/数字/下划线/连字符）。"""
    raw = str(project_override or config.get("project_name", "courtyard")).strip()
    cleaned = raw.lower().replace(" ", "_").replace("/", "_").replace("\\", "_")
    if not cleaned:
        raise ValueError("project_name 不能为空")
    return cleaned


def get_active_preset(
    config: Dict[str, Any],
    mode_override: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
    """根据 mode 返回对应的渲染预设字典，避免顶层参数与预设冲突。"""
    mode = str(mode_override or config.get("mode", "preview")).strip()
    presets = config.get("presets")
    if not isinstance(presets, dict) or mode not in presets:
        valid = ", ".join(sorted(presets.keys())) if isinstance(presets, dict) else "无"
        raise ValueError(f"未知渲染模式 mode='{mode}'，可选值为: {valid}")
    preset = dict(presets[mode])
    return mode, preset


def ensure_dir(path: Path) -> Path:
    """确保目录存在并返回该 Path 对象。"""
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_drive_paths(
    config: Dict[str, Any],
    drive_root_override: Optional[str] = None,
    project_override: Optional[str] = None,
) -> Dict[str, Path]:
    """集中生成 Google Drive 下的全局共享目录与项目隔离目录路径。

    目录布局：
    - 共享区：bin/（Blender缓存）、shared_assets/{textures,models}/（跨项目复用）
    - 项目区：projects/<project_name>/{inputs,assets,builds,renders,web,logs}/ + status.txt
    """
    root_raw = drive_root_override or str(
        config.get("drive_root", "/content/drive/MyDrive/blender_studio")
    )
    root = Path(root_raw).expanduser()
    project_name = get_project_name(config, project_override=project_override)

    # 全局共享区
    bin_dir = root / "bin"
    shared_assets = root / "shared_assets"
    textures = shared_assets / "textures"
    shared_models = shared_assets / "models"
    # 兼容 v2.0 旧缓存位置，避免重复下载
    legacy_textures = root / "assets" / "textures"

    # 当前项目隔离区
    project_root = root / "projects" / project_name
    inputs = project_root / "inputs"
    project_assets = project_root / "assets"
    builds = project_root / "builds"
    renders = project_root / "renders"
    web = project_root / "web"
    logs = project_root / "logs"

    return {
        "root": root,
        "bin": bin_dir,
        "shared_assets": shared_assets,
        "textures": textures,
        "shared_models": shared_models,
        "legacy_textures": legacy_textures,
        "project_root": project_root,
        "inputs": inputs,
        "project_assets": project_assets,
        "builds": builds,
        "renders": renders,
        "web": web,
        "logs": logs,
        "world_blend": builds / "world.blend",
        "contact_report": builds / "contact_report.json",
        "status_file": project_root / "status.txt",
        "manifest_file": renders / "manifest.json",
        "web_manifest": web / "web_manifest.json",
        "scene_glb": web / "scene.glb",
        "viewer_standalone": web / "viewer_standalone.html",
        "viewer_index": web / "index.html",
        "last_run_log": logs / "last_run.log",
    }


def reset_scene_empty() -> None:
    """使用官方推荐方式清空场景，避免残留对象和孤立数据块。"""
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)


def get_or_create_collection(name: str, parent: Any = None) -> Any:
    """幂等获取或创建集合，并确保其已链接到指定父集合或当前场景主集合。"""
    import bpy

    target_parent = parent if parent is not None else bpy.context.scene.collection
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
    if col.name not in target_parent.children:
        target_parent.children.link(col)
    return col


def clear_collection(name: str) -> Any:
    """清空指定集合中的所有对象并移除孤立数据块（用于幂等刷新机位或灯光）。"""
    import bpy

    col = bpy.data.collections.get(name)
    if col is None:
        return None
    for obj in list(col.objects):
        data_block = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data_block is not None and getattr(data_block, "users", 1) == 0:
            if isinstance(data_block, bpy.types.Mesh):
                bpy.data.meshes.remove(data_block)
            elif isinstance(data_block, bpy.types.Camera):
                bpy.data.cameras.remove(data_block)
            elif isinstance(data_block, bpy.types.Light):
                bpy.data.lights.remove(data_block)
    return col


def set_smooth_shading(obj: Any, smooth: bool = True) -> None:
    """Blender 4.2 兼容平滑着色（不使用已移除的平滑法线旧属性）。"""
    mesh = getattr(obj, "data", None)
    if mesh is None or not hasattr(mesh, "polygons"):
        return
    poly_count = len(mesh.polygons)
    if poly_count == 0:
        return
    mesh.polygons.foreach_set("use_smooth", [bool(smooth)] * poly_count)
    mesh.update()


def _detect_and_enable_gpu(cycles_prefs: Any) -> Tuple[Optional[str], List[str]]:
    """按 OPTIX -> CUDA 顺序检测并启用 GPU 设备，禁用 CPU 设备。"""
    for backend in ("OPTIX", "CUDA"):
        try:
            cycles_prefs.compute_device_type = backend
            cycles_prefs.refresh_devices()
        except Exception:
            continue

        matched_gpu_names: List[str] = []
        for dev in cycles_prefs.devices:
            if dev.type == backend:
                dev.use = True
                matched_gpu_names.append(dev.name)
            else:
                dev.use = False

        if matched_gpu_names:
            return backend, matched_gpu_names

    return None, []


def configure_cycles_render(
    scene: Any,
    preset: Dict[str, Any],
    allow_cpu: bool = False,
    require_gpu: bool = True,
) -> Dict[str, Any]:
    """统一配置 Cycles 渲染器、GPU 设备、OIDN 去噪与 AgX 色彩管理。"""
    import bpy

    scene.render.engine = "CYCLES"

    res = preset.get("resolution", [1280, 720])
    scene.render.resolution_x = int(res[0])
    scene.render.resolution_y = int(res[1])
    scene.render.resolution_percentage = 100

    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"

    scene.cycles.samples = int(preset.get("samples", 64))
    scene.cycles.use_adaptive_sampling = bool(preset.get("use_adaptive_sampling", True))
    scene.cycles.adaptive_threshold = float(preset.get("adaptive_threshold", 0.05))
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 4
    scene.cycles.transmission_bounces = 6
    scene.cycles.transparent_max_bounces = 8

    scene.cycles.use_denoising = True
    denoiser_used = "DEFAULT"
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
        denoiser_used = "OPENIMAGEDENOISE"
    except Exception:
        denoiser_used = getattr(scene.cycles, "denoiser", "UNKNOWN")

    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        pass
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        try:
            scene.view_settings.look = "None"
        except Exception:
            pass
    scene.view_settings.exposure = -0.35
    scene.view_settings.gamma = 1.0

    cycles_addon = bpy.context.preferences.addons.get("cycles")
    if cycles_addon is None:
        try:
            bpy.ops.preferences.addon_enable(module="cycles")
            cycles_addon = bpy.context.preferences.addons.get("cycles")
        except Exception:
            cycles_addon = None
    backend: Optional[str] = None
    gpu_names: List[str] = []
    if cycles_addon is not None:
        backend, gpu_names = _detect_and_enable_gpu(cycles_addon.preferences)

    if backend is not None:
        scene.cycles.device = "GPU"
        device_info: Dict[str, Any] = {
            "device": "GPU",
            "backend": backend,
            "gpus": gpu_names,
            "denoiser": denoiser_used,
            "view_transform": scene.view_settings.view_transform,
            "look": scene.view_settings.look,
            "exposure": scene.view_settings.exposure,
        }
    elif allow_cpu or not require_gpu:
        scene.cycles.device = "CPU"
        if cycles_addon is not None:
            try:
                cycles_addon.preferences.compute_device_type = "NONE"
            except Exception:
                pass
        device_info = {
            "device": "CPU",
            "backend": "CPU",
            "gpus": [],
            "denoiser": denoiser_used,
            "view_transform": scene.view_settings.view_transform,
            "look": scene.view_settings.look,
            "exposure": scene.view_settings.exposure,
        }
    else:
        raise RuntimeError(
            "未检测到可用的 Cycles GPU 设备（OPTIX/CUDA）。"
            "请检查 Google Colab 运行时是否已切换为 GPU（如 T4）；"
            "如需临时在 CPU 上调试，请追加参数 --allow-cpu。"
        )

    return device_info
