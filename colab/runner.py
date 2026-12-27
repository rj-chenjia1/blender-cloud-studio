"""Colab 端到端调度脚本（v2.1）：多项目隔离调度，唯一负责项目 status.txt 与 logs/last_run.log 回写。"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from modules.scene_utils import (
    ensure_dir,
    get_active_preset,
    get_drive_paths,
    get_project_name,
    load_config,
)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _write_text_durable(path: Path, content: str) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as fh:
        fh.write(content)
        fh.flush()
        os.fsync(fh.fileno())


def _resolve_blender_bin(cli_value: Optional[str]) -> Optional[str]:
    if cli_value:
        candidate = Path(cli_value).expanduser()
        return str(candidate) if candidate.is_file() else cli_value
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin:
        return env_bin
    return shutil.which("blender")


def _run_step(cmd: List[str], step_name: str, log_fh: object) -> int:
    header = f"\n========== [{_now_iso()}] 开始步骤: {step_name} ==========\nCMD: {' '.join(cmd)}\n"
    sys.stdout.write(header)
    sys.stdout.flush()
    log_fh.write(header)  # type: ignore[attr-defined]
    log_fh.flush()  # type: ignore[attr-defined]

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        log_fh.write(line)  # type: ignore[attr-defined]
    proc.wait()
    log_fh.flush()  # type: ignore[attr-defined]
    return int(proc.returncode or 0)


def _tail_file(path: Path, max_chars: int = 3500) -> str:
    if not path.is_file():
        return "（无日志文件）"
    text = path.read_text(encoding="utf-8", errors="replace")
    return text[-max_chars:]


def _write_error_status(status_file: Path, log_file: Path, message: str) -> None:
    tail = _tail_file(log_file, max_chars=3500)
    content = (
        f"ERROR | {_now_iso()} | {message} | 完整日志见 logs/last_run.log\n"
        f"{tail}\n"
    )
    _write_text_durable(status_file, content)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Blender 4.2 云端渲染端到端调度脚本（v2.1）")
    parser.add_argument("--config", default=None, help="自定义 config.json 路径")
    parser.add_argument("--drive-root", default=None, help="覆盖 Google Drive 根目录")
    parser.add_argument("--project", default=None, help="覆盖项目名称（projects/<project>）")
    parser.add_argument("--mode", choices=["preview", "final"], default=None, help="覆盖渲染预设模式")
    parser.add_argument("--render-only", action="store_true", help="跳过建模，直接加载 world.blend 渲染")
    parser.add_argument("--sync-lighting", action="store_true", help="渲染/烘焙时同步刷新灯光模块")
    parser.add_argument("--export-web", action="store_true", help="强制烘焙导出 WebGL 漫游网页")
    parser.add_argument("--no-export-web", action="store_true", help="跳过 WebGL 漫游网页导出")
    parser.add_argument("--blender-bin", default=None, help="Blender 可执行文件路径（默认读 BLENDER_BIN 或 PATH）")
    parser.add_argument("--allow-cpu", action="store_true", help="无 GPU 时允许回退 CPU 调试")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    config = load_config(args.config, repo_root=_REPO_ROOT)
    project_name = get_project_name(config, project_override=args.project)
    mode, _ = get_active_preset(config, mode_override=args.mode)
    paths = get_drive_paths(config, drive_root_override=args.drive_root, project_override=project_name)

    # 自动确保全局共享区与当前项目隔离区目录齐全
    for key in (
        "bin",
        "shared_assets",
        "textures",
        "shared_models",
        "inputs",
        "project_assets",
        "builds",
        "renders",
        "web",
        "logs",
    ):
        ensure_dir(paths[key])

    status_file = paths["status_file"]
    log_file = paths["last_run_log"]
    manifest_file = paths["manifest_file"]
    web_manifest_file = paths["web_manifest"]

    do_export_web = bool(config.get("export_web", True))
    if args.export_web:
        do_export_web = True
    if args.no_export_web:
        do_export_web = False

    blender_bin = _resolve_blender_bin(args.blender_bin)
    if not blender_bin or (not Path(blender_bin).is_file() and shutil.which(blender_bin) is None):
        err_msg = f"未找到 Blender 可执行文件: {blender_bin!r}（请设置 --blender-bin 或 BLENDER_BIN）"
        _write_text_durable(log_file, err_msg + "\n")
        _write_error_status(status_file, log_file, err_msg)
        print(f"[runner] {err_msg}", file=sys.stderr)
        return 1

    _write_text_durable(
        status_file,
        f"RENDERING | {_now_iso()} | project={project_name} | mode={mode} | web={do_export_web}\n",
    )

    common_script_args: List[str] = ["--project", project_name]
    if args.config:
        common_script_args.extend(["--config", str(Path(args.config).resolve())])
    if args.drive_root:
        common_script_args.extend(["--drive-root", args.drive_root])
    if args.mode:
        common_script_args.extend(["--mode", args.mode])
    if args.allow_cpu:
        common_script_args.append("--allow-cpu")

    try:
        with log_file.open("w", encoding="utf-8") as log_fh:
            if not args.render_only:
                build_cmd = [
                    blender_bin,
                    "--background",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(_REPO_ROOT / "build_scene.py"),
                    "--",
                    *common_script_args,
                ]
                rc = _run_step(build_cmd, "build_scene", log_fh)
                if rc != 0:
                    raise RuntimeError(f"build_scene.py 执行失败（exit code={rc}）")

            render_args = list(common_script_args)
            if args.sync_lighting:
                render_args.append("--sync-lighting")

            render_cmd = [
                blender_bin,
                "--background",
                "--python-exit-code",
                "1",
                "--python",
                str(_REPO_ROOT / "render_views.py"),
                "--",
                *render_args,
            ]
            rc = _run_step(render_cmd, "render_views", log_fh)
            if rc != 0:
                raise RuntimeError(f"render_views.py 执行失败（exit code={rc}）")

            if do_export_web:
                web_args = list(common_script_args)
                if args.sync_lighting:
                    web_args.append("--sync-lighting")
                export_cmd = [
                    blender_bin,
                    "--background",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(_REPO_ROOT / "export_web.py"),
                    "--",
                    *web_args,
                ]
                rc = _run_step(export_cmd, "export_web", log_fh)
                if rc != 0:
                    raise RuntimeError(f"export_web.py 执行失败（exit code={rc}）")

            os.fsync(log_fh.fileno())

        if not manifest_file.is_file():
            raise RuntimeError(f"未找到渲染清单文件: {manifest_file}")
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        renders = manifest.get("renders") or []
        if not renders:
            raise RuntimeError("manifest.json 中未包含任何渲染结果")

        verified_paths: List[str] = []
        for item in renders:
            img_path = Path(str(item.get("path", "")))
            if not img_path.is_file() or img_path.stat().st_size == 0:
                raise RuntimeError(f"渲染输出图片不存在或为空: {img_path}")
            verified_paths.append(str(img_path))

        web_summary = ""
        if do_export_web:
            if not web_manifest_file.is_file():
                raise RuntimeError(f"未找到 Web 导出清单: {web_manifest_file}")
            wm = json.loads(web_manifest_file.read_text(encoding="utf-8"))
            glb_path = Path(str(wm.get("scene_glb", "")))
            standalone_path = Path(str(wm.get("viewer_standalone", "")))
            if not glb_path.is_file() or glb_path.stat().st_size == 0:
                raise RuntimeError(f"导出的 GLB 文件不存在或为空: {glb_path}")
            if not standalone_path.is_file() or standalone_path.stat().st_size == 0:
                raise RuntimeError(f"导出的单文件网页不存在或为空: {standalone_path}")
            web_summary = f" | web={standalone_path}"

        if hasattr(os, "sync"):
            os.sync()
        done_line = f"DONE | {_now_iso()} | project={project_name} | {', '.join(verified_paths)}{web_summary}\n"
        _write_text_durable(status_file, done_line)
        print(f"[runner] 全部完成: {done_line.strip()}")
        return 0

    except Exception as exc:
        err_msg = str(exc)
        print(f"[runner] 执行失败: {err_msg}", file=sys.stderr)
        _write_error_status(status_file, log_file, err_msg)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
