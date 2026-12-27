"""入口 1（v2.1）：多项目隔离、复用共享/旧版 PBR 缓存、拼装场景、空间自检并存 world.blend。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from cameras import setup_cameras
from modules.architecture import build_architecture
from modules.assets_manager import ensure_pbr_texture_cache
from modules.audit import run_spatial_audit
from modules.lighting import setup_lighting
from modules.materials import build_material_library
from modules.props import build_props
from modules.scene_utils import (
    configure_cycles_render,
    ensure_dir,
    ensure_repo_in_sys_path,
    get_active_preset,
    get_drive_paths,
    get_project_name,
    load_config,
    parse_blender_script_args,
    reset_scene_empty,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="构建 Blender 4.2 场景并保存 world.blend")
    parser.add_argument("--config", default=None, help="自定义 config.json 路径")
    parser.add_argument("--drive-root", default=None, help="覆盖 Google Drive 根目录")
    parser.add_argument("--project", default=None, help="覆盖项目名称（projects/<project>）")
    parser.add_argument("--mode", default=None, help="覆盖渲染预设模式 (preview/final)")
    parser.add_argument("--allow-cpu", action="store_true", help="无 GPU 时允许写入 CPU 配置")
    return parser.parse_args(parse_blender_script_args())


def main() -> None:
    import bpy

    repo_root = ensure_repo_in_sys_path(__file__)
    args = _parse_args()
    config = load_config(args.config, repo_root=repo_root)
    project_name = get_project_name(config, project_override=args.project)
    mode, preset = get_active_preset(config, mode_override=args.mode)
    paths = get_drive_paths(config, drive_root_override=args.drive_root, project_override=project_name)
    ensure_dir(paths["builds"])
    ensure_dir(paths["textures"])

    print(f"[build_scene] 开始构建 v2.1 | project={project_name} | mode={mode} | output={paths['world_blend']}")

    # 自动复用共享缓存与 v2.0 旧缓存目录，避免重复下载
    pbr_cache = ensure_pbr_texture_cache(
        paths["textures"],
        resolution=str(config.get("pbr_resolution", "2k")),
        enabled=bool(config.get("use_pbr_textures", True)),
        legacy_roots=[paths["legacy_textures"]],
    )

    reset_scene_empty()

    scene = bpy.context.scene
    mats = build_material_library(pbr_cache=pbr_cache)
    build_architecture(mats)
    build_props(mats)
    setup_lighting(scene)
    cams = setup_cameras(scene, config)

    bpy.context.view_layer.update()
    audit_report = run_spatial_audit(scene, paths["contact_report"])

    device_info = configure_cycles_render(
        scene,
        preset,
        allow_cpu=args.allow_cpu,
        require_gpu=False,
    )

    if bool(config.get("pack_textures_in_blend", False)):
        try:
            bpy.ops.file.pack_all()
            print("[build_scene] 已将外部贴图打包进 world.blend")
        except Exception as exc:
            print(f"[build_scene] 警告: 打包贴图失败（将继续外链保存）: {exc}")

    world_blend = paths["world_blend"]
    bpy.ops.wm.save_as_mainfile(filepath=str(world_blend))

    if not world_blend.is_file() or world_blend.stat().st_size == 0:
        raise RuntimeError(f"保存 world.blend 失败或文件为空: {world_blend}")

    size_kb = world_blend.stat().st_size / 1024.0
    print(
        f"[build_scene] 构建完成 | project={project_name} | PBR={len(pbr_cache)} | 材质={len(mats)} | "
        f"相机={len(cams)} | 空间告警={audit_report['issues_count']} | "
        f"设备={device_info['backend']} | 文件={world_blend} ({size_kb:.1f} KB)"
    )


if __name__ == "__main__":
    main()
