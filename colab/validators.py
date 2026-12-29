"""blender-cloud-studio V2 校验器（步骤 1/3：project.yaml 与多视角命名映射校验）。

职责：
- 读取并校验 project.yaml（字段合法性、project_id 与目录一致、仅支持 object_prop）。
- 校验 01_raw/ 下全部文件命名（全小写英文/数字/下划线，严禁中文/空格/括号/大写）。
- 自动将 01_raw/photos_multiview/ 映射为规范有序的视角字典（front / front_right45 / right / ...）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.workspace_utils import (
    DEFAULT_DRIVE_ROOT,
    NamingViolationError,
    emit_json_summary,
    get_v2_paths,
    validate_filename,
    validate_identifier,
)

CANONICAL_VIEW_ORDER: Tuple[str, ...] = (
    "front",
    "front_right45",
    "right",
    "back_right45",
    "back",
    "back_left45",
    "left",
    "front_left45",
    "top45",
    "top",
    "bottom",
)

SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


class ValidationError(ValueError):
    """V2 项目配置或素材命名校验失败时抛出。"""


def load_project_yaml(project_root: Path) -> Dict[str, Any]:
    """读取并强校验 project.yaml。"""
    yaml_path = project_root / "project.yaml"
    if not yaml_path.is_file():
        raise ValidationError(f"未找到项目配置文件: {yaml_path}（请先运行 colab/init_project.py）。")

    try:
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError(f"解析 project.yaml 失败: {exc}") from exc

    if not isinstance(data, dict):
        raise ValidationError("project.yaml 根节点必须是 YAML 映射对象（dict）。")

    pid = data.get("project_id")
    try:
        pid = validate_identifier(str(pid or ""), label="project.yaml 中的 project_id")
    except NamingViolationError as exc:
        raise ValidationError(str(exc)) from exc

    if pid != project_root.name:
        raise ValidationError(
            f"project.yaml 中的 project_id ({pid!r}) 与项目目录名 ({project_root.name!r}) 不一致。"
        )

    project_type = data.get("project_type")
    if project_type != "object_prop":
        raise ValidationError(
            f"步骤 1/3 仅支持 project_type='object_prop'，当前为 {project_type!r}。"
        )

    target_height = data.get("target_height_m")
    try:
        target_height_val = float(target_height)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"project.yaml 中 target_height_m 必须是正数，当前为 {target_height!r}。") from exc
    if target_height_val <= 0:
        raise ValidationError(f"project.yaml 中 target_height_m 必须大于 0，当前为 {target_height_val}。")

    inputs = data.get("inputs")
    if not isinstance(inputs, dict) or not inputs.get("multiview_dir"):
        raise ValidationError("project.yaml 缺少 inputs.multiview_dir 配置。")

    pipeline = data.get("pipeline")
    if not isinstance(pipeline, dict):
        raise ValidationError("project.yaml 缺少 pipeline 配置块。")

    roughness = pipeline.get("min_roughness_floor")
    try:
        roughness_val = float(roughness)
    except (TypeError, ValueError) as exc:
        raise ValidationError(
            f"project.yaml 中 pipeline.min_roughness_floor 必须是 0~1 数值，当前为 {roughness!r}。"
        ) from exc
    if not (0.0 <= roughness_val <= 1.0):
        raise ValidationError(
            f"project.yaml 中 pipeline.min_roughness_floor 必须在 [0.0, 1.0] 范围内，当前为 {roughness_val}。"
        )

    hdri_id = pipeline.get("default_hdri_id")
    try:
        validate_identifier(str(hdri_id or ""), label="pipeline.default_hdri_id")
    except NamingViolationError as exc:
        raise ValidationError(str(exc)) from exc

    return data


def validate_raw_naming(raw_dir: Path) -> List[str]:
    """校验 01_raw/ 下（根目录、photos_multiview/、refs/）全部文件名合规性。"""
    if not raw_dir.is_dir():
        raise ValidationError(f"原始素材目录不存在: {raw_dir}")

    bad_entries: List[str] = []
    checked: List[str] = []
    subdirs_to_scan = [raw_dir, raw_dir / "photos_multiview", raw_dir / "refs"]
    for scan_dir in subdirs_to_scan:
        if not scan_dir.is_dir():
            continue
        for entry in sorted(scan_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_file():
                continue
            rel = entry.relative_to(raw_dir).as_posix()
            checked.append(rel)
            try:
                validate_filename(entry.name)
            except NamingViolationError as exc:
                bad_entries.append(f"{rel}: {exc}")

    if bad_entries:
        details = "\n  - ".join(bad_entries)
        raise ValidationError(
            f"01_raw/ 存在 {len(bad_entries)} 个违反命名铁律的文件（仅允许全小写英文/数字/下划线 a-z0-9_）：\n  - {details}"
        )
    return checked


def map_multiview_images(multiview_dir: Path) -> Dict[str, Path]:
    """校验并按规范顺序映射 photos_multiview/mv_*.{jpg,jpeg,png,webp} -> 视角字典。"""
    if not multiview_dir.is_dir():
        raise ValidationError(f"多视角图片目录不存在: {multiview_dir}")

    bad_files: List[str] = []
    discovered: Dict[str, Path] = {}

    for entry in sorted(multiview_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file():
            continue
        try:
            validate_filename(entry.name)
        except NamingViolationError as exc:
            bad_files.append(f"{entry.name}: {exc}")
            continue

        ext = entry.suffix.lower()
        if ext not in SUPPORTED_IMAGE_EXTS:
            bad_files.append(
                f"{entry.name}: 不支持的图片格式（仅允许 {', '.join(sorted(SUPPORTED_IMAGE_EXTS))}）。"
            )
            continue

        stem = entry.stem
        if not stem.startswith("mv_"):
            bad_files.append(
                f"{entry.name}: 多视角文件必须以 'mv_' 开头（如 mv_front.jpg、mv_back.jpg、mv_front_left45.jpg）。"
            )
            continue

        view_key = stem[3:]
        if not view_key:
            bad_files.append(f"{entry.name}: 'mv_' 后缺少视角名称。")
            continue

        if view_key in discovered:
            bad_files.append(
                f"{entry.name}: 视角 {view_key!r} 重复（已存在 {discovered[view_key].name}）。"
            )
            continue

        discovered[view_key] = entry

    if bad_files:
        details = "\n  - ".join(bad_files)
        raise ValidationError(f"photos_multiview/ 校验失败（{len(bad_files)} 个问题）：\n  - {details}")

    if not discovered:
        raise ValidationError(f"photos_multiview/ 中未找到任何合规的 mv_* 多视角图片: {multiview_dir}")

    if "front" not in discovered:
        raise ValidationError(
            "photos_multiview/ 缺少必选正面视角 mv_front.*（当前仅有: "
            + ", ".join(f"mv_{k}" for k in sorted(discovered.keys()))
            + "）。"
        )

    ordered: Dict[str, Path] = {}
    for view_key in CANONICAL_VIEW_ORDER:
        if view_key in discovered:
            ordered[view_key] = discovered[view_key]
    for view_key in sorted(discovered.keys()):
        if view_key not in ordered:
            ordered[view_key] = discovered[view_key]
    return ordered


def build_mv_prefixed_map(view_map: Dict[str, Path], project_root: Optional[Path] = None) -> Dict[str, str]:
    """返回 {'mv_front': '01_raw/photos_multiview/mv_front.jpg', ...} 形式的可读映射字典。"""
    result: Dict[str, str] = {}
    for view_key, path in view_map.items():
        if project_root is not None:
            try:
                rel = path.resolve().relative_to(project_root.resolve()).as_posix()
            except ValueError:
                rel = path.name
        else:
            rel = path.as_posix()
        result[f"mv_{view_key}"] = rel
    return result


def validate_project(
    drive_root: Optional[str | Path],
    project_id: str,
    require_multiview: bool = True,
) -> Dict[str, Any]:
    """执行完整项目校验并返回结构化结果字典。"""
    try:
        pid = validate_identifier(project_id, label="project_id")
    except NamingViolationError as exc:
        raise ValidationError(str(exc)) from exc

    paths = get_v2_paths(drive_root or DEFAULT_DRIVE_ROOT, pid)
    project_root = paths["project_root"]
    config = load_project_yaml(project_root)

    checked_raw = validate_raw_naming(paths["raw_dir"])
    mv_rel = str(config["inputs"]["multiview_dir"]).replace("\\", "/").strip("/")
    mv_dir = project_root / mv_rel

    warnings: List[str] = []
    view_map: Dict[str, Path] = {}
    if require_multiview or (mv_dir.is_dir() and any(p.is_file() for p in mv_dir.iterdir())):
        view_map = map_multiview_images(mv_dir)
        if len(view_map) < 4:
            warnings.append(
                f"当前仅检测到 {len(view_map)} 个多视角视图，建议至少 4-8 张以保证 3D 重建质量。"
            )

    return {
        "ok": True,
        "project_id": pid,
        "project_type": config["project_type"],
        "project_yaml": "project.yaml",
        "config": config,
        "checked_raw_files": checked_raw,
        "view_count": len(view_map),
        "view_map": view_map,
        "multiview_mapping": build_mv_prefixed_map(view_map, project_root=project_root),
        "warnings": warnings,
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 项目与多视角命名校验器")
    parser.add_argument("--project", required=True, help="项目 ID（如 prop_bunny_v2）")
    parser.add_argument(
        "--drive-root",
        default=DEFAULT_DRIVE_ROOT,
        help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）",
    )
    parser.add_argument(
        "--allow-empty-multiview",
        action="store_true",
        help="允许 photos_multiview/ 为空（仅校验 YAML 与已有文件命名）",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        res = validate_project(
            drive_root=args.drive_root,
            project_id=args.project,
            require_multiview=not args.allow_empty_multiview,
        )
        emit_json_summary(
            {
                "ok": True,
                "stage": "validate_project",
                "project_id": res["project_id"],
                "project_type": res["project_type"],
                "view_count": res["view_count"],
                "multiview_mapping": res["multiview_mapping"],
                "warnings": res["warnings"],
            }
        )
        return 0
    except (ValidationError, NamingViolationError, OSError) as exc:
        emit_json_summary({"ok": False, "stage": "validate_project", "error": str(exc)}, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
