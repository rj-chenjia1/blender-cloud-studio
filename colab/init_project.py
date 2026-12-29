"""blender-cloud-studio V2 项目初始化脚本（步骤 1/3：仅支持 object_prop 最小闭环）。

契约：
- 创建 00_shared/ 与 projects/<project_id>/ 目录时严格 exist_ok=True，严禁覆盖或清空已有 01_raw/。
- 生成标准 project.yaml（含 target_height_m: 0.23、min_roughness_floor: 0.35、default_hdri_id: "studio_small_09"）。
- 所有写入 project.yaml / stage_state.json 的路径均采用相对 project_root 的 POSIX 路径，保证跨端可移植。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.workspace_utils import (
    DEFAULT_DRIVE_ROOT,
    NamingViolationError,
    compute_inputs_hash,
    emit_json_summary,
    ensure_project_dirs,
    ensure_shared_dirs,
    get_v2_paths,
    record_stage_success,
    validate_identifier,
    write_text_durable,
)

ALLOWED_PROJECT_TYPES = ("object_prop",)


def _discover_raw_files(project_root: Path) -> Dict[str, List[str]]:
    """只读盘点已有 01_raw/ 文件（返回相对 project_root 的 POSIX 路径列表）。"""
    mv_dir = project_root / "01_raw" / "photos_multiview"
    refs_dir = project_root / "01_raw" / "refs"
    mv_files = sorted(
        p.relative_to(project_root).as_posix()
        for p in mv_dir.iterdir()
        if p.is_file()
    ) if mv_dir.is_dir() else []
    ref_files = sorted(
        p.relative_to(project_root).as_posix()
        for p in refs_dir.iterdir()
        if p.is_file()
    ) if refs_dir.is_dir() else []
    return {
        "photos_multiview": mv_files,
        "refs": ref_files,
    }


def build_default_project_config(
    project_id: str,
    project_type: str,
    target_height_m: float,
    existing_refs: List[str],
) -> Dict[str, Any]:
    """生成 V2 object_prop 标准 project.yaml 字典。"""
    ref_images = list(existing_refs) if existing_refs else ["01_raw/refs/ref_main.jpg"]
    return {
        "schema_version": "2.0",
        "project_id": project_id,
        "project_type": project_type,
        "target_scale_unit": "meter",
        "target_height_m": float(target_height_m),
        "inputs": {
            "multiview_dir": "01_raw/photos_multiview",
            "ref_images": ref_images,
        },
        "pipeline": {
            "asset_source": "external_multiview_glb",
            "pbr_source": "polyhaven_api",
            "default_hdri_id": "studio_small_09",
            "min_roughness_floor": 0.35,
            "glb_texture_format": "WEBP",
            "max_revision_rounds": 2,
            "viewer_target_gpu": "integrated",
            "delivery_mode": "local_server_bundle",
        },
        "preprocess": {
            "mode": "object_multiview",
            "preferred_model": "birefnet-general",
            "fallback_model": "isnet-general-use",
            "canvas_size": 1024,
            "subject_fill_ratio": 0.75,
            "bg_color_rgb": [232, 232, 232],
            "grid_max_width": 1920,
            "grid_jpeg_quality": 82,
        },
    }


def init_project(
    project_id: str,
    project_type: str = "object_prop",
    drive_root: Optional[str | Path] = None,
    target_height_m: float = 0.23,
    force_yaml: bool = False,
) -> Dict[str, Any]:
    """执行幂等初始化并返回精简摘要字典。"""
    pid = validate_identifier(project_id, label="project_id")
    if project_type not in ALLOWED_PROJECT_TYPES:
        raise ValueError(
            f"步骤 1/3 仅支持项目类型 {ALLOWED_PROJECT_TYPES}，收到: {project_type!r}。"
        )
    if target_height_m <= 0:
        raise ValueError(f"target_height_m 必须为正数，收到: {target_height_m!r}")

    paths = get_v2_paths(drive_root or DEFAULT_DRIVE_ROOT, pid)
    ensure_shared_dirs(paths["drive_root"])
    ensure_project_dirs(paths["drive_root"], pid)

    raw_inventory = _discover_raw_files(paths["project_root"])
    preserved_count = len(raw_inventory["photos_multiview"]) + len(raw_inventory["refs"])

    yaml_path = paths["project_yaml"]
    if not yaml_path.exists() or force_yaml:
        cfg = build_default_project_config(
            project_id=pid,
            project_type=project_type,
            target_height_m=target_height_m,
            existing_refs=raw_inventory["refs"],
        )
        yaml_text = yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)
        write_text_durable(yaml_path, yaml_text)
        yaml_action = "overwritten" if force_yaml and yaml_path.exists() else "created"
    else:
        yaml_action = "preserved"

    init_hash = compute_inputs_hash(
        [yaml_path],
        base_dir=paths["project_root"],
        extra_params={"project_id": pid, "project_type": project_type},
    )
    record_stage_success(
        state_path=paths["stage_state"],
        project_id=pid,
        stage="init_project",
        inputs_hash=init_hash,
        outputs={
            "project_yaml": "project.yaml",
            "stage_state": "stage_state.json",
        },
        meta={
            "project_type": project_type,
            "yaml_action": yaml_action,
            "preserved_raw_files": preserved_count,
        },
    )

    return {
        "ok": True,
        "stage": "init_project",
        "project_id": pid,
        "project_type": project_type,
        "project_yaml": "project.yaml",
        "yaml_action": yaml_action,
        "target_height_m": float(target_height_m),
        "default_hdri_id": "studio_small_09",
        "min_roughness_floor": 0.35,
        "preserved_raw_files": preserved_count,
        "raw_inventory": raw_inventory,
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 项目初始化（步骤 1/3）")
    parser.add_argument("--id", dest="project_id", required=True, help="项目 ID（仅限 a-z0-9_，如 prop_bunny_v2）")
    parser.add_argument(
        "--type",
        dest="project_type",
        default="object_prop",
        help="项目类型（步骤 1/3 仅支持 object_prop）",
    )
    parser.add_argument(
        "--drive-root",
        default=DEFAULT_DRIVE_ROOT,
        help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）",
    )
    parser.add_argument("--target-height-m", type=float, default=0.23, help="目标高度（米，默认 0.23）")
    parser.add_argument("--force-yaml", action="store_true", help="强制重写 project.yaml（绝不影响 01_raw/）")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        summary = init_project(
            project_id=args.project_id,
            project_type=args.project_type,
            drive_root=args.drive_root,
            target_height_m=args.target_height_m,
            force_yaml=args.force_yaml,
        )
        emit_json_summary(summary)
        return 0
    except (NamingViolationError, ValueError, OSError) as exc:
        emit_json_summary({"ok": False, "stage": "init_project", "error": str(exc)}, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
