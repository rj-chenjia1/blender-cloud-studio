"""入口 2：加载 world.blend、按需热更新机位/灯光、渲染指定机位并输出 manifest.json。

注意：本脚本不直接写入 status.txt，生命周期状态统一由 colab/runner.py 维护。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from cameras import setup_cameras
from modules.lighting import setup_lighting
from modules.scene_utils import (
    configure_cycles_render,
    ensure_dir,
    ensure_repo_in_sys_path,
    get_active_preset,
    get_drive_paths,
    load_config,
    parse_blender_script_args,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="加载 world.blend 并渲染激活机位")
    parser.add_argument("--config", default=None, help="自定义 config.json 路径")
    parser.add_argument("--drive-root", default=None, help="覆盖 Google Drive 根目录")
    parser.add_argument("--mode", default=None, help="覆盖渲染预设模式 (preview/final)")
    parser.add_argument("--sync-cameras", action="store_true", help="强制热更新 cameras.py 机位")
    parser.add_argument("--no-sync-cameras", action="store_true", help="跳过热更新机位")
    parser.add_argument("--sync-lighting", action="store_true", help="同步热更新 lighting.py 灯光")
    parser.add_argument("--allow-cpu", action="store_true", help="无 GPU 时允许回退 CPU 调试渲染")
    return parser.parse_args(parse_blender_script_args())


def main() -> None:
    import bpy

    repo_root = ensure_repo_in_sys_path(__file__)
    args = _parse_args()
    config = load_config(args.config, repo_root=repo_root)
    mode, preset = get_active_preset(config, mode_override=args.mode)
    paths = get_drive_paths(config, drive_root_override=args.drive_root)
    world_blend = paths["world_blend"]

    if not world_blend.is_file():
        raise FileNotFoundError(
            f"未找到工程文件 {world_blend}，请先执行 build_scene.py（勿传 --render-only）。"
        )

    ensure_dir(paths["renders"])
    bpy.ops.wm.open_mainfile(filepath=str(world_blend))
    scene = bpy.context.scene

    # 热更新机位，确保 --render-only 修改 cameras.py 后立即生效
    do_sync_cameras = bool(config.get("sync_cameras_on_render_only", True))
    if args.sync_cameras:
        do_sync_cameras = True
    if args.no_sync_cameras:
        do_sync_cameras = False
    if do_sync_cameras:
        setup_cameras(scene, config)
        print("[render_views] 已从 cameras.py 幂等同步机位配置")

    do_sync_lighting = bool(config.get("sync_lighting_on_render_only", False)) or args.sync_lighting
    if do_sync_lighting:
        setup_lighting(scene)
        print("[render_views] 已从 modules/lighting.py 幂等同步灯光配置")

    device_info = configure_cycles_render(
        scene,
        preset,
        allow_cpu=args.allow_cpu,
        require_gpu=True,
    )
    print(
        f"[render_views] 渲染配置 | mode={mode} | "
        f"res={scene.render.resolution_x}x{scene.render.resolution_y} | "
        f"samples={scene.cycles.samples} | device={device_info['backend']} | "
        f"denoiser={device_info['denoiser']} | transform={device_info['view_transform']}"
    )

    active_cameras: List[str] = list(config.get("active_cameras") or [])
    if not active_cameras:
        raise ValueError("config.json 中 active_cameras 不能为空")

    # 渲染前一次性校验全部目标相机是否存在
    missing = []
    for cam_name in active_cameras:
        obj = bpy.data.objects.get(cam_name)
        if obj is None or obj.type != "CAMERA":
            missing.append(cam_name)
    if missing:
        raise RuntimeError(f"以下机位不存在或不是 CAMERA 对象: {', '.join(missing)}")

    render_results: List[Dict[str, Any]] = []
    for cam_name in active_cameras:
        cam_obj = bpy.data.objects[cam_name]
        scene.camera = cam_obj
        out_path = paths["renders"] / f"preview_{cam_name}.png"
        scene.render.filepath = str(out_path)

        t0 = time.time()
        print(f"[render_views] 开始渲染机位: {cam_name} -> {out_path}")
        bpy.ops.render.render(write_still=True)
        elapsed = time.time() - t0

        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise RuntimeError(f"机位 {cam_name} 渲染输出缺失或为空: {out_path}")

        size_bytes = out_path.stat().st_size
        print(
            f"[render_views] 机位完成: {cam_name} | 耗时={elapsed:.2f}s | "
            f"大小={size_bytes / 1024.0:.1f} KB"
        )
        render_results.append(
            {
                "camera": cam_name,
                "path": str(out_path),
                "size_bytes": size_bytes,
                "elapsed_sec": round(elapsed, 2),
            }
        )

    manifest: Dict[str, Any] = {
        "mode": mode,
        "resolution": [scene.render.resolution_x, scene.render.resolution_y],
        "samples": scene.cycles.samples,
        "device_info": device_info,
        "renders": render_results,
    }
    manifest_path = paths["manifest_file"]
    with manifest_path.open("w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    print(f"[render_views] manifest 已写入: {manifest_path}")


if __name__ == "__main__":
    main()
