"""blender-cloud-studio V2 Poly Haven HDRI 缓存脚本（步骤 2/3）。

契约：
- 附带合规 User-Agent（blender-cloud-studio/2.4）调用 Poly Haven 公开 API 拉取 2K 影棚 HDRI。
- 默认缓存至 <drive_root>/00_shared/hdri/<hdri_id>_<resolution>.hdr（或 .exr）；已缓存则直接跳过。
- 任意网络/校验/解析异常均优雅降级并写入日志，返回 exit code 0（degraded=True），绝不阻断主流程。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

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
    validate_identifier,
)

USER_AGENT = "blender-cloud-studio/2.4"
DEFAULT_HDRI_ID = "studio_small_09"
DEFAULT_RESOLUTION = "2k"
MIN_VALID_BYTES = 10240


def _append_log(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {message}\n")
        fh.flush()


def _read_default_hdri_from_yaml(project_yaml: Path) -> str:
    if not project_yaml.is_file():
        return DEFAULT_HDRI_ID
    try:
        import yaml

        data = yaml.safe_load(project_yaml.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            pipeline = data.get("pipeline")
            if isinstance(pipeline, dict) and pipeline.get("default_hdri_id"):
                return str(pipeline["default_hdri_id"]).strip()
    except Exception:
        pass
    return DEFAULT_HDRI_ID


def _find_cached_hdri(hdri_dir: Path, hdri_id: str, resolution: str) -> Optional[Path]:
    for ext in (".hdr", ".exr"):
        cand = hdri_dir / f"{hdri_id}_{resolution}{ext}"
        if cand.is_file() and cand.stat().st_size > MIN_VALID_BYTES:
            return cand
    return None


def _http_get_json(url: str, timeout_sec: int = 30) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise RuntimeError(f"Poly Haven API 返回 HTTP {status}: {url}")
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise RuntimeError(f"Poly Haven API 返回非对象 JSON: {url}")
    return data


def _download_with_md5(url: str, dst_path: Path, expected_md5: Optional[str], timeout_sec: int = 60) -> str:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.with_name(f".{dst_path.name}.{os.getpid()}.tmp")
    digest = hashlib.md5()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp, tmp_path.open("wb") as out_fh:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise RuntimeError(f"HDRI 下载返回 HTTP {status}: {url}")
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                out_fh.write(chunk)
                digest.update(chunk)
            out_fh.flush()
            os.fsync(out_fh.fileno())
        size = tmp_path.stat().st_size
        if size <= MIN_VALID_BYTES:
            raise RuntimeError(f"下载的 HDRI 文件过小或为空（{size} bytes）: {url}")
        actual_md5 = digest.hexdigest().lower()
        if expected_md5 and actual_md5 != expected_md5.lower():
            raise RuntimeError(f"MD5 校验不一致: expected={expected_md5}, actual={actual_md5}")
        os.replace(tmp_path, dst_path)
        return actual_md5
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def fetch_polyhaven_hdri(
    hdri_id: Optional[str] = None,
    project_id: Optional[str] = None,
    resolution: str = DEFAULT_RESOLUTION,
    drive_root: str | Path = DEFAULT_DRIVE_ROOT,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """拉取并缓存 Poly Haven 2K HDRI；任何异常均优雅降级不阻断主流程。"""
    root = resolve_drive_root(drive_root)
    ensure_shared_dirs(root)
    hdri_dir = root / "00_shared" / "hdri"
    hdri_dir.mkdir(parents=True, exist_ok=True)

    log_path = hdri_dir / "fetch_polyhaven_hdri.log"
    resolved_project_id: Optional[str] = None
    if project_id:
        resolved_project_id = validate_identifier(project_id, label="project_id")
        ensure_project_dirs(root, resolved_project_id)
        paths = get_v2_paths(root, resolved_project_id)
        log_path = paths["logs"] / "fetch_polyhaven_hdri.log"
        if not hdri_id:
            hdri_id = _read_default_hdri_from_yaml(paths["project_yaml"])

    hid = validate_identifier(hdri_id or DEFAULT_HDRI_ID, label="hdri_id")
    res_key = str(resolution or DEFAULT_RESOLUTION).strip().lower()
    if res_key not in ("1k", "2k", "4k"):
        raise ValueError(f"不支持的 HDRI 分辨率 {resolution!r}，可选 1k/2k/4k。")

    cached = _find_cached_hdri(hdri_dir, hid, res_key)
    if cached is not None and not force:
        msg = f"命中本地缓存，跳过下载: {cached.name} ({cached.stat().st_size} bytes)"
        _append_log(log_path, msg)
        return {
            "ok": True,
            "stage": "fetch_polyhaven_hdri",
            "status": "cached",
            "degraded": False,
            "hdri_id": hid,
            "resolution": res_key,
            "hdri_rel": f"00_shared/hdri/{cached.name}",
            "size_bytes": cached.stat().st_size,
            "user_agent": USER_AGENT,
            "log_path": str(log_path),
        }

    if dry_run:
        return {
            "ok": True,
            "stage": "fetch_polyhaven_hdri",
            "status": "dry_run",
            "degraded": False,
            "dry_run": True,
            "hdri_id": hid,
            "resolution": res_key,
            "target_rel": f"00_shared/hdri/{hid}_{res_key}.hdr",
            "api_url": f"https://api.polyhaven.com/files/{hid}",
            "user_agent": USER_AGENT,
            "log_path": str(log_path),
        }

    api_url = f"https://api.polyhaven.com/files/{hid}"
    try:
        _append_log(log_path, f"请求 Poly Haven API: {api_url} (UA={USER_AGENT})")
        meta = _http_get_json(api_url, timeout_sec=30)
        hdri_block = meta.get("hdri", {})
        res_block = hdri_block.get(res_key) if isinstance(hdri_block, dict) else None
        if not isinstance(res_block, dict):
            raise RuntimeError(f"Poly Haven 资源 {hid!r} 缺少分辨率 {res_key!r} 数据")

        chosen_ext = None
        chosen_info = None
        for fmt in ("hdr", "exr"):
            info = res_block.get(fmt)
            if isinstance(info, dict) and info.get("url"):
                chosen_ext = fmt
                chosen_info = info
                break
        if chosen_ext is None or chosen_info is None:
            raise RuntimeError(f"Poly Haven 资源 {hid!r} ({res_key}) 缺少 hdr/exr 下载地址")

        dl_url = str(chosen_info["url"])
        expected_md5 = str(chosen_info.get("md5", "")).strip() or None
        dst_path = hdri_dir / f"{hid}_{res_key}.{chosen_ext}"
        _append_log(log_path, f"开始下载 HDRI: {dl_url} -> {dst_path}")
        actual_md5 = _download_with_md5(dl_url, dst_path, expected_md5=expected_md5, timeout_sec=60)
        size_bytes = dst_path.stat().st_size
        _append_log(log_path, f"下载成功并完成校验: {dst_path.name} ({size_bytes} bytes, md5={actual_md5})")
        return {
            "ok": True,
            "stage": "fetch_polyhaven_hdri",
            "status": "downloaded",
            "degraded": False,
            "hdri_id": hid,
            "resolution": res_key,
            "hdri_rel": f"00_shared/hdri/{dst_path.name}",
            "size_bytes": size_bytes,
            "md5": actual_md5,
            "user_agent": USER_AGENT,
            "log_path": str(log_path),
        }
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError, RuntimeError) as exc:
        warn_msg = f"Poly Haven HDRI ({hid}_{res_key}) 拉取失败，已优雅降级不阻断主流程: {exc}"
        _append_log(log_path, f"WARN: {warn_msg}")
        return {
            "ok": True,
            "stage": "fetch_polyhaven_hdri",
            "status": "degraded_no_hdri",
            "degraded": True,
            "hdri_id": hid,
            "resolution": res_key,
            "hdri_rel": None,
            "warning": warn_msg,
            "user_agent": USER_AGENT,
            "log_path": str(log_path),
        }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 Poly Haven HDRI 缓存脚本")
    parser.add_argument("--hdri-id", default=None, help=f"HDRI ID（省略时读 project.yaml 或默认 {DEFAULT_HDRI_ID}）")
    parser.add_argument("--project", default=None, help="可选：读取该项目 project.yaml 并将日志写入项目 logs/")
    parser.add_argument("--resolution", default=DEFAULT_RESOLUTION, help="分辨率（1k/2k/4k，默认 2k）")
    parser.add_argument("--drive-root", default=DEFAULT_DRIVE_ROOT, help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）")
    parser.add_argument("--force", action="store_true", help="忽略本地缓存强制重新拉取")
    parser.add_argument("--dry-run", action="store_true", help="仅检查缓存与目标路径，不发起下载")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        summary = fetch_polyhaven_hdri(
            hdri_id=args.hdri_id,
            project_id=args.project,
            resolution=args.resolution,
            drive_root=args.drive_root,
            force=args.force,
            dry_run=args.dry_run,
        )
        emit_json_summary(summary)
        return 0
    except Exception as exc:
        emit_json_summary({"ok": False, "stage": "fetch_polyhaven_hdri", "error": str(exc)}, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
