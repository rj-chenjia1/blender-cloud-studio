"""blender-cloud-studio V2 轻量底座安装脚本（步骤 1/3：Blender 5.3 缓存解压 + 轻量视觉依赖）。

契约：
- 优先检查 <drive_root>/00_shared/tools/ 下是否有缓存的 blender-5.3*-linux-x64.tar.xz，有则直接解压至 /content/blender。
- 若未缓存，仅尝试一次官方稳定版下载；下载失败直接报错提示人工上传，严禁循环猜测 URL。
- 安装轻量视觉依赖（opencv-python-headless、Pillow、pyyaml、trimesh、numpy、requests、rembg）。
- 安装 onnxruntime-gpu，若轮子冲突或导入验证失败自动降级 onnxruntime。
- 强制将 U2NET_HOME 指向 <drive_root>/00_shared/tools/models_cache。
- 完整日志落盘至 logs/，控制台仅输出精简 JSON 摘要与失败末 30 行。
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.workspace_utils import (
    DEFAULT_DRIVE_ROOT,
    emit_json_summary,
    ensure_project_dirs,
    ensure_shared_dirs,
    get_v2_paths,
    now_iso,
    resolve_drive_root,
    run_logged_subprocess,
    validate_identifier,
)

DEFAULT_BLENDER_53_URL = "https://download.blender.org/release/Blender5.3/blender-5.3.1-linux-x64.tar.xz"
DEFAULT_BLENDER_DIR = "/content/blender"

CORE_PIP_PACKAGES: List[str] = [
    "opencv-python-headless",
    "Pillow",
    "pyyaml",
    "trimesh",
    "numpy",
    "requests",
    "rembg",
]

REQUIRED_IMPORTS: List[str] = [
    "cv2",
    "PIL",
    "yaml",
    "trimesh",
    "numpy",
    "requests",
    "rembg",
    "onnxruntime",
]


def _append_log(log_path: Path, text: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {text}\n")
        fh.flush()


def find_cached_blender_archive(tools_dir: Path) -> Optional[Path]:
    """查找 00_shared/tools/ 下非空的 Blender 5.3 Linux 安装包（优先最新版本号）。"""
    if not tools_dir.is_dir():
        return None
    candidates = [
        p
        for p in tools_dir.glob("blender-5.3*-linux-x64.tar.xz")
        if p.is_file() and p.stat().st_size > 0
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.name, reverse=True)
    return candidates[0]


def _download_single_file(url: str, dst_path: Path, log_path: Path, timeout_sec: int = 120) -> None:
    """严格仅尝试一次 URL 下载，先写临时文件再原子落盘；失败直接抛错，禁止循环猜 URL。"""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.with_name(f".{dst_path.name}.download.tmp")
    _append_log(log_path, f"开始单次下载 Blender 5.3: {url} -> {dst_path}")
    req = urllib.request.Request(url, headers={"User-Agent": "blender-cloud-studio/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp, tmp_path.open("wb") as out_fh:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            shutil.copyfileobj(resp, out_fh, length=1024 * 1024)
            out_fh.flush()
            os.fsync(out_fh.fileno())
        if tmp_path.stat().st_size == 0:
            raise RuntimeError("下载结果为空文件")
        os.replace(tmp_path, dst_path)
        _append_log(log_path, f"下载成功: {dst_path} ({dst_path.stat().st_size} bytes)")
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, RuntimeError) as exc:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        msg = (
            f"Blender 5.3 联网单次拉取失败（{url}: {exc}）。"
            f"按防死循环规则已禁止继续猜测 URL，请人工下载 Blender 5.3 Linux .tar.xz "
            f"并上传至 {dst_path.parent}/ 目录后重试。"
        )
        _append_log(log_path, f"ERROR: {msg}")
        raise RuntimeError(msg) from exc


def setup_blender_53(
    tools_dir: Path,
    blender_dir: Path,
    blender_url: str,
    log_path: Path,
) -> Dict[str, Any]:
    """确保 Blender 5.3 已解压至 blender_dir（优先复用 Drive 缓存包）。"""
    blender_bin = blender_dir / "blender"
    if blender_bin.is_file():
        _append_log(log_path, f"Blender 已就绪，跳过解压: {blender_bin}")
        return {"status": "already_installed", "blender_bin": str(blender_bin), "archive": None}

    cached_tar = find_cached_blender_archive(tools_dir)
    if cached_tar is not None:
        _append_log(log_path, f"发现 Drive 缓存安装包: {cached_tar}")
        archive = cached_tar
        source = "cached_archive"
    else:
        tar_name = Path(blender_url.split("?", 1)[0]).name or "blender-5.3.1-linux-x64.tar.xz"
        archive = tools_dir / tar_name
        _download_single_file(blender_url, archive, log_path)
        source = "downloaded_once"

    blender_dir.mkdir(parents=True, exist_ok=True)
    res = run_logged_subprocess(
        ["tar", "-xf", str(archive), "-C", str(blender_dir), "--strip-components=1"],
        log_path=log_path,
        stage="extract_blender",
    )
    if not res.ok:
        raise RuntimeError(
            f"解压 Blender 安装包失败（exit={res.returncode}），末 30 行见日志 {log_path}。"
        )
    if not blender_bin.is_file():
        raise RuntimeError(f"解压完成但未找到可执行文件: {blender_bin}")

    return {"status": source, "blender_bin": str(blender_bin), "archive": str(archive)}


def _probe_onnxruntime(log_path: Path) -> Tuple[bool, List[str]]:
    """探测当前环境中 onnxruntime 是否可正常导入并返回可用 providers。"""
    probe_code = (
        "import json, onnxruntime as ort; "
        "print('ORT_PROVIDERS=' + json.dumps(ort.get_available_providers()))"
    )
    res = run_logged_subprocess(
        [sys.executable, "-c", probe_code],
        log_path=log_path,
        stage="probe_onnxruntime",
    )
    if not res.ok:
        return False, []
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    providers: List[str] = []
    for line in reversed(log_text.splitlines()):
        if line.startswith("ORT_PROVIDERS="):
            import json

            try:
                providers = json.loads(line.split("=", 1)[1])
            except Exception:
                providers = []
            break
    return True, providers


def install_vision_deps(log_path: Path, cpu_only: bool = False) -> Dict[str, Any]:
    """安装轻量视觉依赖并自动处理 onnxruntime-gpu -> onnxruntime 降级。"""
    core_res = run_logged_subprocess(
        [sys.executable, "-m", "pip", "install", "-q", *CORE_PIP_PACKAGES],
        log_path=log_path,
        stage="pip_install_core",
    )
    if not core_res.ok:
        raise RuntimeError(f"核心轻量依赖安装失败（exit={core_res.returncode}），见 {log_path}。")

    ort_pkg = "onnxruntime"
    downgraded = False
    providers: List[str] = []

    if cpu_only:
        cpu_res = run_logged_subprocess(
            [sys.executable, "-m", "pip", "install", "-q", "onnxruntime"],
            log_path=log_path,
            stage="pip_install_onnxruntime_cpu",
        )
        if not cpu_res.ok:
            raise RuntimeError(f"onnxruntime 安装失败（exit={cpu_res.returncode}），见 {log_path}。")
        ok, providers = _probe_onnxruntime(log_path)
        if not ok:
            raise RuntimeError(f"onnxruntime 导入自检失败，见 {log_path}。")
    else:
        gpu_res = run_logged_subprocess(
            [sys.executable, "-m", "pip", "install", "-q", "onnxruntime-gpu"],
            log_path=log_path,
            stage="pip_install_onnxruntime_gpu",
        )
        gpu_ok = False
        if gpu_res.ok:
            gpu_ok, providers = _probe_onnxruntime(log_path)
        if gpu_ok:
            ort_pkg = "onnxruntime-gpu"
        else:
            downgraded = True
            _append_log(log_path, "onnxruntime-gpu 安装或导入失败，自动降级至 onnxruntime。")
            run_logged_subprocess(
                [sys.executable, "-m", "pip", "uninstall", "-y", "onnxruntime-gpu"],
                log_path=log_path,
                stage="pip_uninstall_onnxruntime_gpu",
            )
            cpu_res = run_logged_subprocess(
                [sys.executable, "-m", "pip", "install", "-q", "onnxruntime"],
                log_path=log_path,
                stage="pip_install_onnxruntime_fallback",
            )
            if not cpu_res.ok:
                raise RuntimeError(
                    f"降级安装 onnxruntime 失败（exit={cpu_res.returncode}），见 {log_path}。"
                )
            ok, providers = _probe_onnxruntime(log_path)
            if not ok:
                raise RuntimeError(f"降级后 onnxruntime 导入自检仍失败，见 {log_path}。")

    verify_code = f"import importlib; [importlib.import_module(m) for m in {REQUIRED_IMPORTS!r}]; print('IMPORTS_OK')"
    verify_res = run_logged_subprocess(
        [sys.executable, "-c", verify_code],
        log_path=log_path,
        stage="verify_imports",
    )
    if not verify_res.ok:
        raise RuntimeError(f"视觉依赖导入自检失败（exit={verify_res.returncode}），见 {log_path}。")

    return {
        "core_packages": CORE_PIP_PACKAGES,
        "onnxruntime_pkg": ort_pkg,
        "onnxruntime_downgraded": downgraded,
        "onnxruntime_providers": providers,
    }


def run_setup(
    drive_root: str | Path = DEFAULT_DRIVE_ROOT,
    blender_dir: str | Path = DEFAULT_BLENDER_DIR,
    blender_url: str = DEFAULT_BLENDER_53_URL,
    project_id: Optional[str] = None,
    skip_blender: bool = False,
    skip_pip: bool = False,
    cpu_only: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """执行 V2 底座配置并返回精简摘要。"""
    root = resolve_drive_root(drive_root)
    ensure_shared_dirs(root)
    tools_dir = root / "00_shared" / "tools"
    models_cache = tools_dir / "models_cache"
    models_cache.mkdir(parents=True, exist_ok=True)
    os.environ["U2NET_HOME"] = str(models_cache)

    if project_id:
        pid = validate_identifier(project_id, label="project_id")
        ensure_project_dirs(root, pid)
        paths = get_v2_paths(root, pid)
        log_path = paths["logs"] / "setup_v2.log"
    else:
        log_path = tools_dir / "setup_v2.log"

    if dry_run:
        cached = find_cached_blender_archive(tools_dir)
        return {
            "ok": True,
            "stage": "setup_v2",
            "dry_run": True,
            "u2net_home": str(models_cache),
            "u2net_home_rel": "00_shared/tools/models_cache",
            "cached_blender_archive": str(cached) if cached else None,
            "blender_url": blender_url,
            "blender_dir": str(blender_dir),
            "core_packages": CORE_PIP_PACKAGES,
            "log_path": str(log_path),
        }

    blender_info: Dict[str, Any] = {"status": "skipped", "blender_bin": None, "archive": None}
    if not skip_blender:
        blender_info = setup_blender_53(
            tools_dir=tools_dir,
            blender_dir=Path(blender_dir).expanduser(),
            blender_url=blender_url,
            log_path=log_path,
        )

    deps_info: Dict[str, Any] = {"status": "skipped"}
    if not skip_pip:
        deps_info = install_vision_deps(log_path=log_path, cpu_only=cpu_only)

    return {
        "ok": True,
        "stage": "setup_v2",
        "dry_run": False,
        "u2net_home": str(models_cache),
        "u2net_home_rel": "00_shared/tools/models_cache",
        "blender": blender_info,
        "deps": deps_info,
        "log_path": str(log_path),
    }


def _read_tail_lines(log_path: Path, n: int = 30) -> List[str]:
    if not log_path.is_file():
        return []
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines[-n:]


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 轻量底座安装脚本")
    parser.add_argument("--drive-root", default=DEFAULT_DRIVE_ROOT, help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）")
    parser.add_argument("--blender-dir", default=DEFAULT_BLENDER_DIR, help="Blender 解压目标目录")
    parser.add_argument("--blender-url", default=DEFAULT_BLENDER_53_URL, help="官方 Blender 5.3 Linux 包单次下载地址")
    parser.add_argument("--project", default=None, help="可选：将 setup_v2.log 写入该项目 logs/")
    parser.add_argument("--skip-blender", action="store_true", help="跳过 Blender 5.3 安装")
    parser.add_argument("--skip-pip", action="store_true", help="跳过轻量依赖安装")
    parser.add_argument("--cpu-only", action="store_true", help="直接安装 CPU 版 onnxruntime")
    parser.add_argument("--dry-run", action="store_true", help="仅探测缓存与环境路径，不执行下载或安装")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    log_path_hint: Optional[Path] = None
    try:
        root = resolve_drive_root(args.drive_root)
        if args.project:
            log_path_hint = get_v2_paths(root, args.project)["logs"] / "setup_v2.log"
        else:
            log_path_hint = root / "00_shared" / "tools" / "setup_v2.log"
        summary = run_setup(
            drive_root=args.drive_root,
            blender_dir=args.blender_dir,
            blender_url=args.blender_url,
            project_id=args.project,
            skip_blender=args.skip_blender,
            skip_pip=args.skip_pip,
            cpu_only=args.cpu_only,
            dry_run=args.dry_run,
        )
        emit_json_summary(summary)
        return 0
    except Exception as exc:
        payload: Dict[str, Any] = {"ok": False, "stage": "setup_v2", "error": str(exc)}
        if log_path_hint is not None and log_path_hint.is_file():
            payload["log_path"] = str(log_path_hint)
            payload["tail_lines"] = _read_tail_lines(log_path_hint, 30)
        emit_json_summary(payload, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
