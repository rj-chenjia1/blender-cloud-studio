"""入口 1：清空场景、调用模块化构建器拼装小院并保存为 world.blend。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from cameras import setup_cameras
from modules.architecture import build_architecture
from modules.lighting import setup_lighting
from modules.materials import build_material_library
from modules.props import build_props
from modules.scene_utils import (
    configure_cycles_render,
    ensure_dir,
    ensure_repo_in_sys_path,
    get_active_preset,
    get_drive_paths,
    load_config,
    parse_blender_script_args,
    reset_scene_empty,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="构建 Blender 4.2 程序化小院并保存 world.blend")
    parser.add_argument("--config", default=None, help="自定义 config.json 路径")
    parser.add_argument("--drive-root", default=None, help="覆盖 Google Drive 根目录")
    parser.add_argument("--mode", default=None, help="覆盖渲染预设模式 (preview/final)")
    parser.add_argument("--allow-cpu", action="store_true", help="无 GPU 时允许写入 CPU 配置")
    return parser.parse_args(parse_blender_script_args())


def main() -> None:
    import bpy

    repo_root = ensure_repo_in_sys_path(__file__)
    args = _parse_args()
    config = load_config(args.config, repo_root=repo_root)
    mode, preset = get_active_preset(config, mode_override=args.mode)
    paths = get_drive_paths(config, drive_root_override=args.drive_root)
    ensure_dir(paths["builds"])

    print(f"[build_scene] 开始构建场景 | mode={mode} | output={paths['world_blend']}")
    reset_scene_empty()

    scene = bpy.context.scene
    mats = build_material_library()
    build_architecture(mats)
    build_props(mats)
    setup_lighting(scene)
    cams = setup_cameras(scene, config)

    # build 阶段不强行要求 GPU 才能保存工程，渲染阶段会严格检查 GPU
    device_info = configure_cycles_render(
        scene,
        preset,
        allow_cpu=args.allow_cpu,
        require_gpu=False,
    )

    world_blend = paths["world_blend"]
    bpy.ops.wm.save_as_mainfile(filepath=str(world_blend))

    if not world_blend.is_file() or world_blend.stat().st_size == 0:
        raise RuntimeError(f"保存 world.blend 失败或文件为空: {world_blend}")

    size_kb = world_blend.stat().st_size / 1024.0
    print(
        f"[build_scene] 构建完成 | 材质数={len(mats)} | 相机数={len(cams)} | "
        f"设备={device_info['backend']} | 文件={world_blend} ({size_kb:.1f} KB)"
    )


if __name__ == "__main__":
    main()
