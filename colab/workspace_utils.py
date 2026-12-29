"""blender-cloud-studio V2 工作区公共工具（步骤 1/3：多项目隔离、本地高速暂存、断点续跑与熔断日志）。

严格契约：
- 仅面向 V2 目录布局（00_shared/ 与 projects/<project_id>/），不修改任何既有 v2.1 路径或模块。
- 所有标识符与文件名严格遵守全小写英文/数字/下划线（a-z0-9_），严禁中文、空格、括号与大写字母。
- 重 I/O 统一经 LocalScratchpad 在本地高速盘（Colab 默认 /content/work/<project_id>）执行，完成后原子回传 Drive。
- stage_state.json 记录阶段状态、输入哈希与连续相同错误计数；同一错误连续失败 2 次立即置 halted_for_human=True 并熔断停机。
"""

from __future__ import annotations

import collections
import dataclasses
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

DEFAULT_DRIVE_ROOT = "/content/drive/MyDrive/blender_studio"
DEFAULT_COLAB_WORK_ROOT = "/content/work"

SHARED_SUBDIRS: Tuple[str, ...] = (
    "tools/web_vendor",
    "tools/models_cache",
    "hdri",
    "assets_lib",
)

PROJECT_SUBDIRS: Tuple[str, ...] = (
    "01_raw/photos_multiview",
    "01_raw/refs",
    "02_preprocessed",
    "03_generated",
    "04_blender",
    "05_renders_qc",
    "06_delivery",
    "logs",
)

_ID_RE = re.compile(r"^[a-z0-9_]+$")
_EXT_RE = re.compile(r"^\.[a-z0-9]+$")
_MAX_CONSECUTIVE_SAME_ERRORS = 2


class NamingViolationError(ValueError):
    """命名违反全小写英文/数字/下划线（a-z0-9_）铁律时抛出。"""


class CircuitBreakerError(RuntimeError):
    """同一错误连续失败 2 次触发停机熔断时抛出。"""


def now_iso() -> str:
    """返回带时区的 ISO 8601 时间戳（精确到秒）。"""
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def validate_identifier(value: str, label: str = "标识符") -> str:
    """强校验项目名/标识符仅含全小写英文字母、数字与下划线（a-z0-9_）。"""
    if not isinstance(value, str) or not value:
        raise NamingViolationError(f"{label}不能为空，仅允许全小写英文、数字和下划线（a-z0-9_）。")
    if not _ID_RE.fullmatch(value):
        raise NamingViolationError(
            f"{label} {value!r} 不符合命名铁律：仅允许全小写英文、数字和下划线（a-z0-9_），"
            "严禁包含中文、空格、括号、大写字母或其他符号。"
        )
    return value


def validate_filename(filename: str) -> str:
    """强校验单个文件名（不含路径分隔符）：主名须为 a-z0-9_，扩展名须为小写 .[a-z0-9]+。"""
    if not isinstance(filename, str) or not filename:
        raise NamingViolationError("文件名不能为空。")
    if "/" in filename or "\\" in filename or filename in (".", ".."):
        raise NamingViolationError(f"文件名 {filename!r} 非法：禁止包含路径分隔符或相对路径。")
    if any(ch.isspace() for ch in filename):
        raise NamingViolationError(
            f"文件名 {filename!r} 不符合命名铁律：严禁包含空格或空白字符（仅允许 a-z0-9_）。"
        )
    if "." in filename:
        # 使用 rsplit 支持常规单后缀，若含多点则主名中的 '.' 会被 _ID_RE 拦截
        stem, ext_body = filename.rsplit(".", 1)
        ext = f".{ext_body}"
        if not stem or not _ID_RE.fullmatch(stem):
            raise NamingViolationError(
                f"文件名 {filename!r} 主名不符合命名铁律：仅允许全小写英文、数字和下划线（a-z0-9_），"
                "严禁包含中文、空格、括号、大写字母或多余点号。"
            )
        if not _EXT_RE.fullmatch(ext):
            raise NamingViolationError(
                f"文件名 {filename!r} 扩展名不符合命名铁律：仅允许全小写英文字母或数字（如 .jpg / .png）。"
            )
    else:
        if not _ID_RE.fullmatch(filename):
            raise NamingViolationError(
                f"文件名 {filename!r} 不符合命名铁律：仅允许全小写英文、数字和下划线（a-z0-9_），"
                "严禁包含中文、空格、括号、大写字母或其他符号。"
            )
    return filename


def resolve_drive_root(drive_root: Optional[Union[str, Path]] = None) -> Path:
    """解析并规范化 Drive 根目录路径。"""
    raw = str(drive_root).strip() if drive_root is not None and str(drive_root).strip() else DEFAULT_DRIVE_ROOT
    return Path(raw).expanduser()


def get_v2_paths(drive_root: Union[str, Path], project_id: str) -> Dict[str, Path]:
    """集中生成 V2 共享库与目标项目沙盒的所有标准路径。"""
    pid = validate_identifier(project_id, label="project_id")
    root = resolve_drive_root(drive_root)
    shared_root = root / "00_shared"
    shared_tools = shared_root / "tools"
    projects_root = root / "projects"
    project_root = projects_root / pid
    raw_dir = project_root / "01_raw"

    return {
        "drive_root": root,
        "shared_root": shared_root,
        "shared_tools": shared_tools,
        "web_vendor": shared_tools / "web_vendor",
        "models_cache": shared_tools / "models_cache",
        "hdri": shared_root / "hdri",
        "assets_lib": shared_root / "assets_lib",
        "projects_root": projects_root,
        "project_root": project_root,
        "project_yaml": project_root / "project.yaml",
        "stage_state": project_root / "stage_state.json",
        "raw_dir": raw_dir,
        "photos_multiview": raw_dir / "photos_multiview",
        "refs": raw_dir / "refs",
        "preprocessed": project_root / "02_preprocessed",
        "generated": project_root / "03_generated",
        "blender": project_root / "04_blender",
        "renders_qc": project_root / "05_renders_qc",
        "delivery": project_root / "06_delivery",
        "logs": project_root / "logs",
    }


def ensure_shared_dirs(drive_root: Union[str, Path]) -> List[Path]:
    """幂等创建 V2 全局共享库目录（exist_ok=True，绝不清空既有内容）。"""
    root = resolve_drive_root(drive_root)
    shared_root = root / "00_shared"
    created: List[Path] = []
    for rel in SHARED_SUBDIRS:
        target = shared_root / rel
        target.mkdir(parents=True, exist_ok=True)
        created.append(target)
    return created


def ensure_project_dirs(drive_root: Union[str, Path], project_id: str) -> List[Path]:
    """幂等创建 V2 项目沙盒目录（exist_ok=True，严禁覆盖或清空既有 01_raw/）。"""
    paths = get_v2_paths(drive_root, project_id)
    project_root = paths["project_root"]
    created: List[Path] = []
    for rel in PROJECT_SUBDIRS:
        target = project_root / rel
        target.mkdir(parents=True, exist_ok=True)
        created.append(target)
    return created


def _fsync_dir(directory: Path) -> None:
    """尽力同步目录元数据，兼容不支持目录 fsync 的文件系统。"""
    try:
        fd = os.open(str(directory), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def write_text_durable(path: Path, content: str) -> None:
    """通过同目录临时文件 + fsync + os.replace 原子写入 UTF-8 文本。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        _fsync_dir(path.parent)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def write_json_durable(path: Path, payload: Any) -> None:
    """原子写入可读 UTF-8 JSON 文件。"""
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    write_text_durable(path, text)


def _atomic_copy_file(src: Path, dst: Path) -> None:
    """原子复制单个文件（写临时文件 -> fsync -> os.replace）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        with src.open("rb") as src_fh, tmp_path.open("wb") as dst_fh:
            shutil.copyfileobj(src_fh, dst_fh, length=1024 * 1024)
            dst_fh.flush()
            os.fsync(dst_fh.fileno())
        shutil.copystat(src, tmp_path)
        os.replace(tmp_path, dst)
        _fsync_dir(dst.parent)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def file_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """计算单个文件的 SHA-256 十六进制摘要。"""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def compute_inputs_hash(
    files: Iterable[Path],
    base_dir: Path,
    extra_params: Optional[Dict[str, Any]] = None,
) -> str:
    """对输入文件列表（相对 POSIX 路径 + 大小 + 内容哈希）与额外参数生成确定性 SHA-256。"""
    base_resolved = base_dir.resolve()
    entries: List[Tuple[str, int, str]] = []
    for path in files:
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"计算输入哈希失败，文件不存在: {p}")
        try:
            rel = p.resolve().relative_to(base_resolved).as_posix()
        except ValueError:
            rel = p.name
        entries.append((rel, p.stat().st_size, file_sha256(p)))
    entries.sort(key=lambda item: item[0])

    canonical = {
        "files": entries,
        "params": extra_params or {},
    }
    blob = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _normalize_rel_path(rel_path: Union[str, Path]) -> str:
    """规范化相对项目根目录的 POSIX 路径，并阻止越界或绝对路径。"""
    raw = str(rel_path).strip().replace("\\", "/")
    if not raw or raw.startswith("/"):
        raise ValueError(f"必须提供相对项目根目录的合法路径，收到: {rel_path!r}")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        raise ValueError(f"非法的相对路径（禁止为空或包含 '..'）: {rel_path!r}")
    return "/".join(parts)


def resolve_work_root(work_root: Optional[Union[str, Path]] = None) -> Path:
    """解析本地高速暂存根目录：显式参数 > 环境变量 V2_WORK_ROOT > 可写 /content/work > 系统临时目录。"""
    if work_root is not None and str(work_root).strip():
        return Path(work_root).expanduser()
    env_root = os.environ.get("V2_WORK_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser()
    colab_parent = Path("/content")
    if colab_parent.is_dir() and os.access(str(colab_parent), os.W_OK):
        return Path(DEFAULT_COLAB_WORK_ROOT)
    return Path(tempfile.gettempdir()) / "blender_studio_work"


class LocalScratchpad:
    """Colab 本地高速暂存管理器：先从 Drive 拉入本地盘处理，完成后原子回传目标目录。"""

    def __init__(
        self,
        project_id: str,
        drive_root: Union[str, Path],
        work_root: Optional[Union[str, Path]] = None,
    ) -> None:
        self.project_id = validate_identifier(project_id, label="project_id")
        self.paths = get_v2_paths(drive_root, self.project_id)
        self.project_root: Path = self.paths["project_root"]
        self.work_root: Path = resolve_work_root(work_root)
        self.local_root: Path = self.work_root / self.project_id
        self.local_root.mkdir(parents=True, exist_ok=True)

    def local_path(self, rel_path: Union[str, Path]) -> Path:
        norm = _normalize_rel_path(rel_path)
        return self.local_root / norm

    def drive_path(self, rel_path: Union[str, Path]) -> Path:
        norm = _normalize_rel_path(rel_path)
        return self.project_root / norm

    def stage_in(self, rel_paths: Iterable[Union[str, Path]], required: bool = True) -> Dict[str, Path]:
        """从 Drive 项目目录复制指定文件/目录到本地暂存区（绝不修改 Drive）。"""
        staged: Dict[str, Path] = {}
        for rel in rel_paths:
            norm = _normalize_rel_path(rel)
            src = self.project_root / norm
            dst = self.local_root / norm
            if not src.exists():
                if required:
                    raise FileNotFoundError(f"暂存拉取失败，Drive 源路径不存在: {src}")
                continue
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                for root_dir, _, filenames in os.walk(src):
                    root_p = Path(root_dir)
                    rel_sub = root_p.relative_to(src)
                    target_dir = dst / rel_sub
                    target_dir.mkdir(parents=True, exist_ok=True)
                    for fname in filenames:
                        shutil.copy2(root_p / fname, target_dir / fname)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            staged[norm] = dst
        return staged

    def sync_out(self, rel_paths: Iterable[Union[str, Path]]) -> List[Path]:
        """将本地暂存产物原子回传 Drive；严禁写入或覆盖 01_raw/。"""
        synced: List[Path] = []
        norm_list = [_normalize_rel_path(rel) for rel in rel_paths]
        for norm in norm_list:
            if norm == "01_raw" or norm.startswith("01_raw/"):
                raise ValueError(
                    f"安全红线拦截：严禁通过 sync_out 回传或覆盖原始素材目录 ({norm})。"
                )

        for norm in norm_list:
            src = self.local_root / norm
            dst = self.project_root / norm
            if not src.exists():
                continue
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                for root_dir, _, filenames in os.walk(src):
                    root_p = Path(root_dir)
                    rel_sub = root_p.relative_to(src)
                    for fname in sorted(filenames):
                        src_file = root_p / fname
                        dst_file = dst / rel_sub / fname
                        _atomic_copy_file(src_file, dst_file)
                        synced.append(dst_file)
            else:
                _atomic_copy_file(src, dst)
                synced.append(dst)

        if hasattr(os, "sync"):
            os.sync()
        return synced

    def cleanup(self) -> None:
        """清理本项目在本地高速盘上的暂存目录。"""
        if self.local_root.exists():
            shutil.rmtree(self.local_root, ignore_errors=True)


def _error_signature(error_msg: str) -> str:
    """规范化错误签名（去除易变时间戳与临时 PID，保留错误类型与关键内容摘要）。"""
    cleaned = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[^\s]*", "<ts>", error_msg.strip())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return hashlib.sha256(cleaned[:500].encode("utf-8")).hexdigest()[:16]


def load_stage_state(state_path: Path, project_id: Optional[str] = None) -> Dict[str, Any]:
    """读取 stage_state.json；若不存在则返回空骨架。"""
    if state_path.is_file():
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("schema_version", "2.0")
            if project_id and not data.get("project_id"):
                data["project_id"] = project_id
            data.setdefault("stages", {})
            return data
    return {
        "schema_version": "2.0",
        "project_id": project_id or state_path.parent.name,
        "updated_at": now_iso(),
        "stages": {},
    }


def check_circuit_breaker(state_path: Path, stage: str) -> None:
    """检查目标阶段是否已触发“同一错误连续失败 2 次”停机熔断。"""
    state = load_stage_state(state_path)
    stage_info = state.get("stages", {}).get(stage)
    if not isinstance(stage_info, dict):
        return
    if stage_info.get("halted_for_human") or int(stage_info.get("consecutive_failures", 0)) >= _MAX_CONSECUTIVE_SAME_ERRORS:
        last_err = stage_info.get("last_error", "未知错误")
        count = stage_info.get("consecutive_failures", _MAX_CONSECUTIVE_SAME_ERRORS)
        raise CircuitBreakerError(
            f"阶段 {stage!r} 同一错误已连续失败 {count} 次，已触发停机熔断（halted_for_human=true），"
            f"请立即停止重试并回报人工排查。最近错误: {last_err}"
        )


def is_stage_up_to_date(
    state_path: Path,
    stage: str,
    inputs_hash: str,
    project_root: Path,
    required_rel_outputs: Iterable[str],
) -> bool:
    """判定目标阶段是否已完成、输入哈希一致且所有必需产物存在且非空。"""
    state = load_stage_state(state_path)
    stage_info = state.get("stages", {}).get(stage)
    if not isinstance(stage_info, dict):
        return False
    if stage_info.get("status") != "completed":
        return False
    if stage_info.get("inputs_hash") != inputs_hash:
        return False
    for rel in required_rel_outputs:
        norm = _normalize_rel_path(rel)
        target = project_root / norm
        if not target.is_file() or target.stat().st_size == 0:
            return False
    return True


def record_stage_success(
    state_path: Path,
    project_id: str,
    stage: str,
    inputs_hash: str,
    outputs: Dict[str, Any],
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """记录阶段成功完成状态并清零连续失败计数。"""
    state = load_stage_state(state_path, project_id=project_id)
    now = now_iso()
    state["project_id"] = project_id
    state["updated_at"] = now
    entry: Dict[str, Any] = {
        "status": "completed",
        "updated_at": now,
        "inputs_hash": inputs_hash,
        "outputs": outputs,
        "consecutive_failures": 0,
        "last_error": None,
        "last_error_signature": None,
        "halted_for_human": False,
    }
    if meta:
        entry["meta"] = meta
    state.setdefault("stages", {})[stage] = entry
    write_json_durable(state_path, state)
    return state


def record_stage_failure(
    state_path: Path,
    project_id: str,
    stage: str,
    error_msg: str,
    inputs_hash: Optional[str] = None,
) -> Tuple[Dict[str, Any], bool]:
    """记录阶段失败状态；同一错误连续失败 2 次时置 halted_for_human=True。"""
    state = load_stage_state(state_path, project_id=project_id)
    prev = state.get("stages", {}).get(stage, {})
    if not isinstance(prev, dict):
        prev = {}

    sig = _error_signature(error_msg)
    prev_sig = prev.get("last_error_signature")
    prev_count = int(prev.get("consecutive_failures", 0))
    if prev_sig == sig:
        consecutive = prev_count + 1
    else:
        consecutive = 1
    halted = consecutive >= _MAX_CONSECUTIVE_SAME_ERRORS

    now = now_iso()
    state["project_id"] = project_id
    state["updated_at"] = now
    state.setdefault("stages", {})[stage] = {
        "status": "halted" if halted else "failed",
        "updated_at": now,
        "inputs_hash": inputs_hash or prev.get("inputs_hash"),
        "outputs": prev.get("outputs", {}),
        "consecutive_failures": consecutive,
        "last_error": error_msg[:1000],
        "last_error_signature": sig,
        "halted_for_human": halted,
    }
    write_json_durable(state_path, state)
    return state, halted


@dataclasses.dataclass
class SubprocessResult:
    """子进程日志封装结果：成功时 tail_lines 为空，失败时仅保留最后 30 行。"""

    stage: str
    command: List[str]
    returncode: int
    ok: bool
    elapsed_sec: float
    log_path: str
    total_lines: int
    tail_lines: List[str]

    def to_summary_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "stage": self.stage,
            "ok": self.ok,
            "returncode": self.returncode,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "log_path": self.log_path,
            "total_lines": self.total_lines,
        }
        if not self.ok:
            payload["tail_lines"] = self.tail_lines
        return payload


def run_logged_subprocess(
    cmd: Sequence[str],
    log_path: Path,
    stage: str,
    cwd: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    tail_n: int = 30,
) -> SubprocessResult:
    """执行子进程并将完整输出落盘至 logs/，控制台零刷屏，失败时仅返回最后 tail_n 行。"""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cmd_list = [str(part) for part in cmd]
    tail_buf: collections.deque[str] = collections.deque(maxlen=max(1, tail_n))
    total_lines = 0
    t0 = time.monotonic()

    with log_path.open("a", encoding="utf-8", errors="replace") as log_fh:
        header = (
            f"\n========== [{now_iso()}] stage={stage} ==========\n"
            f"CMD: {' '.join(cmd_list)}\n"
        )
        log_fh.write(header)
        log_fh.flush()

        proc = subprocess.Popen(
            cmd_list,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert proc.stdout is not None
        try:
            for raw_line in proc.stdout:
                log_fh.write(raw_line)
                line = raw_line.rstrip("\r\n")
                tail_buf.append(line)
                total_lines += 1
        finally:
            proc.stdout.close()

        returncode = int(proc.wait())
        elapsed = time.monotonic() - t0
        footer = f"---------- [{now_iso()}] exit={returncode} elapsed={elapsed:.3f}s ----------\n"
        log_fh.write(footer)
        log_fh.flush()
        os.fsync(log_fh.fileno())

    ok = returncode == 0
    return SubprocessResult(
        stage=stage,
        command=cmd_list,
        returncode=returncode,
        ok=ok,
        elapsed_sec=elapsed,
        log_path=str(log_path),
        total_lines=total_lines,
        tail_lines=[] if ok else list(tail_buf),
    )


def emit_json_summary(payload: Dict[str, Any], stream: Any = None) -> None:
    """向控制台输出精简 JSON 摘要。"""
    target = sys.stdout if stream is None else stream
    target.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    target.flush()
