"""blender-cloud-studio V2 客观硬指标质检脚本（步骤 2/3，由 Blender 5.3 Python 执行）。

检查项：
- 硬红线（FAIL 阻断）：
  1) grounding_z0：重新导入 04_blender/prop_final.glb，校验世界空间底面 min_z 贴合 Z=0（容差 ±2mm）。
  2) shadow_catcher_excluded：校验导出的 prop_final.glb 不含 QC_ShadowCatcher 白板且水平尺度合理。
  3) camera_raycasts：校验 5 个诊断机位向主体发射射线首击均为目标自身（无遮挡）。
- 软提示（仅 WARN）：
  4) exposure_from_alpha：基于透明 Alpha 前景掩码（>=200/255）统计纯白（>250）与纯黑（<5）像素占比。
- 严禁 `import PIL`，仅使用 bpy + numpy + 标准库。输出 04_blender/hard_qc.json。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.workspace_utils import (
    CircuitBreakerError,
    DEFAULT_DRIVE_ROOT,
    check_circuit_breaker,
    compute_inputs_hash,
    emit_json_summary,
    ensure_project_dirs,
    get_v2_paths,
    now_iso,
    record_stage_failure,
    record_stage_success,
    write_json_durable,
)


def _log_line(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {message}\n")
        fh.flush()


def _tail_lines(log_path: Path, n: int = 30) -> List[str]:
    if not log_path.is_file():
        return []
    return log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]


def _parse_cli_after_double_dash() -> List[str]:
    if "--" in sys.argv:
        return list(sys.argv[sys.argv.index("--") + 1 :])
    return list(sys.argv[1:])


def compute_exposure_metrics_from_rgba(rgba_arr: np.ndarray, alpha_threshold: float = 200.0 / 255.0) -> Dict[str, Any]:
    """基于不透明前景 Alpha 掩码统计 sRGB [0,255] 亮度纯白(>250)与纯黑(<5)占比。"""
    alpha = rgba_arr[:, :, 3]
    fg_mask = alpha >= alpha_threshold
    fg_px = int(np.sum(fg_mask))
    if fg_px == 0:
        return {
            "foreground_pixels": 0,
            "overexposed_gt250_ratio": 0.0,
            "underexposed_lt5_ratio": 0.0,
            "mean_luma_255": 0.0,
        }
    rgb_fg = np.clip(rgba_arr[:, :, :3][fg_mask], 0.0, 1.0)
    luma_255 = (0.2126 * rgb_fg[:, 0] + 0.7152 * rgb_fg[:, 1] + 0.0722 * rgb_fg[:, 2]) * 255.0
    return {
        "foreground_pixels": fg_px,
        "overexposed_gt250_ratio": round(float(np.mean(luma_255 > 250.0)), 4),
        "underexposed_lt5_ratio": round(float(np.mean(luma_255 < 5.0)), 4),
        "mean_luma_255": round(float(np.mean(luma_255)), 2),
    }


def run_hard_checks(args: argparse.Namespace) -> Dict[str, Any]:
    import bpy
    from mathutils import Vector

    paths = get_v2_paths(args.drive_root, args.project)
    ensure_project_dirs(paths["drive_root"], args.project)
    log_path = paths["logs"] / "qc_hard_checks.log"

    check_circuit_breaker(paths["stage_state"], "qc_hard_checks")

    glb_path = paths["blender"] / "prop_final.glb"
    meta_path = paths["blender"] / "pipeline_meta.json"
    if not glb_path.is_file():
        raise FileNotFoundError(f"未找到导出模型: {glb_path}")
    if not meta_path.is_file():
        raise FileNotFoundError(f"未找到流程元数据: {meta_path}")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    cameras = meta.get("cameras") or []
    inputs_hash = compute_inputs_hash(
        [glb_path, meta_path],
        base_dir=paths["project_root"],
        extra_params={"z_tol_mm": float(args.z_tol_mm), "exposure_warn_ratio": float(args.exposure_warn_ratio)},
    )

    try:
        _log_line(log_path, f"开始 qc_hard_checks | project={args.project} | glb={glb_path.name}")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(glb_path))

        all_objs = list(bpy.context.scene.objects)
        mesh_objs = [o for o in all_objs if o.type == "MESH"]
        if not mesh_objs:
            raise RuntimeError("重新导入 prop_final.glb 后未检测到任何 MESH。")

        depsgraph = bpy.context.evaluated_depsgraph_get()
        xs: List[float] = []
        ys: List[float] = []
        zs: List[float] = []
        total_tris = 0
        for obj in mesh_objs:
            eval_obj = obj.evaluated_get(depsgraph)
            mesh = eval_obj.to_mesh()
            try:
                mesh.calc_loop_triangles()
                total_tris += len(mesh.loop_triangles)
                mat = eval_obj.matrix_world
                for corner in eval_obj.bound_box:
                    wc = mat @ Vector(corner)
                    xs.append(float(wc.x))
                    ys.append(float(wc.y))
                    zs.append(float(wc.z))
            finally:
                eval_obj.to_mesh_clear()

        min_z = min(zs)
        max_z = max(zs)
        dim_x = max(xs) - min(xs)
        dim_y = max(ys) - min(ys)
        dim_z = max_z - min_z
        z_err_mm = abs(min_z) * 1000.0
        grounding_passed = z_err_mm <= float(args.z_tol_mm)
        _log_line(
            log_path,
            f"grounding_z0: min_z={min_z:.6f}m (err={z_err_mm:.3f}mm, tol={args.z_tol_mm}mm) -> {grounding_passed}",
        )

        # 2) Shadow Catcher 排除检测
        bad_names = [o.name for o in all_objs if "shadowcatcher" in o.name.lower() or o.name.startswith("QC_")]
        max_xy_m = max(dim_x, dim_y)
        sc_excluded_passed = (len(bad_names) == 0) and (max_xy_m < 0.8)
        _log_line(
            log_path,
            f"shadow_catcher_excluded: bad_names={bad_names}, max_xy={max_xy_m:.4f}m -> {sc_excluded_passed}",
        )

        # 3) 5 机位射线首击无遮挡校验
        target_set = {o.name for o in mesh_objs}
        ray_results: List[Dict[str, Any]] = []
        ray_all_passed = len(cameras) > 0
        for cam in cameras:
            origin = Vector(cam["location"])
            target = Vector(cam["target"])
            direction = (target - origin).normalized()
            hit, loc, _normal, _face_idx, hit_obj, _mat = bpy.context.scene.ray_cast(
                depsgraph, origin, direction, distance=10.0
            )
            hit_name = hit_obj.name if hit_obj is not None else None
            hit_dist = round(float((loc - origin).length), 5) if hit else None
            passed = bool(hit and hit_name in target_set)
            if not passed:
                ray_all_passed = False
            ray_results.append(
                {
                    "camera": cam["name"],
                    "passed": passed,
                    "hit": bool(hit),
                    "hit_object": hit_name,
                    "hit_distance_m": hit_dist,
                }
            )
            _log_line(
                log_path,
                f"raycast [{cam['name']}]: hit={hit}, obj={hit_name}, dist={hit_dist} -> {passed}",
            )

        # 4) 软提示：透明 Alpha 前景曝光直方图统计
        exposure_results: List[Dict[str, Any]] = []
        warnings: List[str] = []
        warn_thr = float(args.exposure_warn_ratio)
        for cam in cameras:
            alpha_rel = cam.get("alpha_png")
            if not alpha_rel:
                continue
            alpha_path = paths["project_root"] / str(alpha_rel).replace("\\", "/").strip("/")
            if not alpha_path.is_file():
                warnings.append(f"{cam['name']}: 缺少透明通道图 {alpha_rel}")
                continue
            img = bpy.data.images.load(str(alpha_path), check_existing=False)
            try:
                w, h = int(img.size[0]), int(img.size[1])
                buf = np.empty(w * h * 4, dtype=np.float32)
                img.pixels.foreach_get(buf)
                rgba_arr = buf.reshape((h, w, 4))
                stats = compute_exposure_metrics_from_rgba(rgba_arr)
            finally:
                bpy.data.images.remove(img, do_unlink=True)
            cam_warn = False
            if stats["overexposed_gt250_ratio"] > warn_thr:
                cam_warn = True
                warnings.append(
                    f"{cam['name']}: 前景纯白(>250)占比偏高 ({stats['overexposed_gt250_ratio'] * 100:.2f}%)"
                )
            if stats["underexposed_lt5_ratio"] > warn_thr:
                cam_warn = True
                warnings.append(
                    f"{cam['name']}: 前景纯黑(<5)占比偏高 ({stats['underexposed_lt5_ratio'] * 100:.2f}%)"
                )
            exposure_results.append({"camera": cam["name"], "alpha_png": alpha_rel, "warn": cam_warn, **stats})
            _log_line(
                log_path,
                f"exposure [{cam['name']}]: over={stats['overexposed_gt250_ratio']:.4f}, "
                f"under={stats['underexposed_lt5_ratio']:.4f}, mean={stats['mean_luma_255']}",
            )

        hard_passed = grounding_passed and sc_excluded_passed and ray_all_passed
        if not hard_passed:
            overall_status = "FAIL"
        elif warnings:
            overall_status = "PASS_WITH_WARNINGS"
        else:
            overall_status = "PASS"

        hard_qc_report: Dict[str, Any] = {
            "schema_version": "2.0",
            "project_id": args.project,
            "generated_at": now_iso(),
            "overall_status": overall_status,
            "hard_passed": hard_passed,
            "inputs_hash": inputs_hash,
            "reimported_glb": "04_blender/prop_final.glb",
            "reimported_triangles": int(total_tris),
            "reimported_dimensions_m": [round(dim_x, 5), round(dim_y, 5), round(dim_z, 5)],
            "checks": {
                "grounding_z0": {
                    "passed": grounding_passed,
                    "min_z_m": round(min_z, 6),
                    "error_mm": round(z_err_mm, 3),
                    "tolerance_mm": float(args.z_tol_mm),
                },
                "shadow_catcher_excluded": {
                    "passed": sc_excluded_passed,
                    "forbidden_objects_found": bad_names,
                    "max_xy_extent_m": round(max_xy_m, 4),
                },
                "camera_raycasts": {
                    "passed": ray_all_passed,
                    "checked_cameras": len(ray_results),
                    "results": ray_results,
                },
                "exposure_from_alpha": {
                    "level": "WARN_ONLY",
                    "warn_threshold_ratio": warn_thr,
                    "results": exposure_results,
                },
            },
            "warnings": warnings,
            "log_path": "logs/qc_hard_checks.log",
        }
        hard_qc_path = paths["blender"] / "hard_qc.json"
        write_json_durable(hard_qc_path, hard_qc_report)

        if hard_passed:
            record_stage_success(
                state_path=paths["stage_state"],
                project_id=args.project,
                stage="qc_hard_checks",
                inputs_hash=inputs_hash,
                outputs={
                    "hard_qc": "04_blender/hard_qc.json",
                    "log_path": "logs/qc_hard_checks.log",
                },
                meta={
                    "overall_status": overall_status,
                    "warnings_count": len(warnings),
                },
            )
        else:
            record_stage_failure(
                state_path=paths["stage_state"],
                project_id=args.project,
                stage="qc_hard_checks",
                error_msg=f"hard_qc FAIL (grounding={grounding_passed}, shadow_catcher={sc_excluded_passed}, raycasts={ray_all_passed})",
                inputs_hash=inputs_hash,
            )

        return {
            "ok": hard_passed,
            "stage": "qc_hard_checks",
            "project_id": args.project,
            "overall_status": overall_status,
            "grounding_z0_mm": round(z_err_mm, 3),
            "grounding_passed": grounding_passed,
            "shadow_catcher_excluded": sc_excluded_passed,
            "camera_raycasts_passed": ray_all_passed,
            "checked_cameras": len(ray_results),
            "warnings_count": len(warnings),
            "warnings": warnings,
            "hard_qc_path": "04_blender/hard_qc.json",
            "log_path": "logs/qc_hard_checks.log",
        }
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        _log_line(log_path, f"FATAL: {err_msg}\n{traceback.format_exc()}")
        _, halted = record_stage_failure(
            state_path=paths["stage_state"],
            project_id=args.project,
            stage="qc_hard_checks",
            error_msg=err_msg,
            inputs_hash=inputs_hash,
        )
        emit_json_summary(
            {
                "ok": False,
                "stage": "qc_hard_checks",
                "error": err_msg,
                "halted_for_human": halted,
                "tail_lines": _tail_lines(log_path, 30),
            },
            stream=sys.stderr,
        )
        raise _HardCheckCrash(halted) from exc


class _HardCheckCrash(RuntimeError):
    def __init__(self, halted: bool) -> None:
        super().__init__("qc_hard_checks crashed")
        self.halted = halted


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 客观硬指标质检脚本")
    parser.add_argument("--project", required=True, help="项目 ID（如 prop_bunny_v2）")
    parser.add_argument("--drive-root", default=DEFAULT_DRIVE_ROOT, help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）")
    parser.add_argument("--work-root", default=None, help="预留参数（与流程脚本对齐）")
    parser.add_argument("--z-tol-mm", type=float, default=2.0, help="底面接地容差（毫米，默认 ±2.0mm）")
    parser.add_argument("--exposure-warn-ratio", type=float, default=0.05, help="过曝/欠曝 WARN 阈值比例（默认 0.05）")
    parser.add_argument("--force", action="store_true", help="预留参数")
    return parser.parse_args(_parse_cli_after_double_dash() if argv is None else argv)


def main() -> int:
    args = _parse_args()
    try:
        summary = run_hard_checks(args)
        emit_json_summary(summary)
        return 0 if summary["ok"] else 1
    except _HardCheckCrash as exc:
        return 2 if exc.halted else 1
    except CircuitBreakerError as exc:
        emit_json_summary(
            {"ok": False, "stage": "qc_hard_checks", "error": str(exc), "halted_for_human": True},
            stream=sys.stderr,
        )
        return 2
    except Exception as exc:
        emit_json_summary({"ok": False, "stage": "qc_hard_checks", "error": str(exc)}, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
