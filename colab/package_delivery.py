"""blender-cloud-studio V2 离线展台打包器与零依赖 Windows 启动器（步骤 3/3）。

核心流程（纯 Mesh 单品展台，严禁 Spark 2.0 / 3DGS / 外网 CDN）：
1. 只读读取目标项目的 project.yaml、04_blender/pipeline_meta.json、04_blender/hard_qc.json 与 stage_state.json；
   强校验 hard_qc.hard_passed == True 后才允许打包。
2. 在临时目录执行 `npm install three@<version>`，递归追踪全部内部 JS 依赖及完整 draco/ 解码器目录，
   缓存至 <drive_root>/00_shared/tools/web_vendor/ 并生成 vendor_manifest.json。
3. 解析 04_blender/prop_final.glb 估算内嵌贴图解码 RGBA8 与含 Mipmap 显存占用（便于核显排查 8K 贴图）。
4. 将 pipeline_meta.json 的 5 个机位按 Blender Z-up -> Three.js Y-up (x, z, -y) 转换：
   4 个全身机位距离乘以 0.58（占比约 68.8%），面部近景收紧至身高 76% 处。
5. 输出 06_delivery/{index.html,delivery_manifest.json,prop_final.glb,studio_small_09_2k.hdr,vendor/,serve.ps1,start_viewer.bat}。
6. 执行全量自检（manifest 引用、Import Map 映射、零外网 CDN/Spark/3DGS、serve.ps1 MIME 表、start_viewer.bat 四级探测）。
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import yaml
from PIL import Image

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from colab.workspace_utils import (
    CircuitBreakerError,
    DEFAULT_DRIVE_ROOT,
    LocalScratchpad,
    check_circuit_breaker,
    compute_inputs_hash,
    emit_json_summary,
    ensure_project_dirs,
    ensure_shared_dirs,
    file_sha256,
    get_v2_paths,
    is_stage_up_to_date,
    now_iso,
    record_stage_failure,
    record_stage_success,
    resolve_drive_root,
    run_logged_subprocess,
    write_json_durable,
    write_text_durable,
)

DEFAULT_THREE_VERSION = "0.188.0"
DEFAULT_FULL_BODY_DIST_SCALE = 0.58
DEFAULT_VIEWER_FOV = 36.0
DEFAULT_EXPOSURE = 1.18

REQUIRED_MIME_EXTS: Tuple[str, ...] = (
    ".html",
    ".js",
    ".mjs",
    ".css",
    ".json",
    ".wasm",
    ".glb",
    ".hdr",
    ".png",
    ".jpg",
    ".webp",
)

CAMERA_LABELS_ZH: Dict[str, str] = {
    "cam_overview_45": "45° 全景",
    "cam_front": "正面",
    "cam_back": "背面",
    "cam_side": "侧面",
    "cam_face_closeup": "面部近景",
}

_TEMPLATE_PATH = _REPO_ROOT / "web" / "viewer_prop_template.html"
_JS_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/|//[^\n]*")
_JS_IMPORT_RE = re.compile(r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]|import\(\s*['"]([^'"]+)['"]\s*\)""")


def _log_line(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_iso()}] {message}\n")
        fh.flush()


def _tail_lines(log_path: Path, n: int = 30) -> List[str]:
    if not log_path.is_file():
        return []
    return log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]


def _strip_js_comments(source: str) -> str:
    return _JS_COMMENT_RE.sub("", source)


def _trace_three_js_files(three_root: Path, entry_rel_paths: Sequence[str]) -> List[str]:
    """剥离注释后递归追踪 Three.js 内部全部相对 JS 依赖，防漏 three.core.js 或 BufferGeometryUtils.js。"""
    root_resolved = three_root.resolve()
    visited: Set[str] = set()
    queue: List[str] = list(entry_rel_paths)

    while queue:
        rel = queue.pop(0)
        if rel in visited:
            continue
        file_path = root_resolved / rel
        if not file_path.is_file():
            raise FileNotFoundError(f"Three.js 依赖文件缺失: {file_path}")
        visited.add(rel)

        code = _strip_js_comments(file_path.read_text(encoding="utf-8", errors="replace"))
        for match in _JS_IMPORT_RE.finditer(code):
            spec = match.group(1) or match.group(2)
            if not spec or not spec.startswith("."):
                continue
            target = (file_path.parent / spec).resolve()
            try:
                rel_target = target.relative_to(root_resolved).as_posix()
            except ValueError:
                continue
            if target.is_file() and rel_target not in visited:
                queue.append(rel_target)
    return sorted(visited)


def _detect_hdr_loader(three_root: Path) -> Dict[str, str]:
    """探测 Three.js 中实际存在的 HDR 加载器（新版本优先 HDRLoader，旧版本回退 RGBELoader）。"""
    hdr_path = three_root / "examples" / "jsm" / "loaders" / "HDRLoader.js"
    if hdr_path.is_file():
        return {
            "rel_path": "examples/jsm/loaders/HDRLoader.js",
            "file": "three/examples/jsm/loaders/HDRLoader.js",
            "specifier": "three/addons/loaders/HDRLoader.js",
            "export_name": "HDRLoader",
        }
    rgbe_path = three_root / "examples" / "jsm" / "loaders" / "RGBELoader.js"
    if rgbe_path.is_file():
        return {
            "rel_path": "examples/jsm/loaders/RGBELoader.js",
            "file": "three/examples/jsm/loaders/RGBELoader.js",
            "specifier": "three/addons/loaders/RGBELoader.js",
            "export_name": "RGBELoader",
        }
    raise FileNotFoundError(f"在 {three_root / 'examples/jsm/loaders'} 未找到 HDRLoader.js 或 RGBELoader.js")


def _is_vendor_cache_valid(vendor_dir: Path, expected_version: str) -> bool:
    manifest_path = vendor_dir / "vendor_manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if str(manifest.get("three_version", "")) != str(expected_version):
        return False
    files = manifest.get("files") or []
    if not files:
        return False
    for item in files:
        p = vendor_dir / str(item.get("path", ""))
        if not p.is_file() or p.stat().st_size == 0:
            return False
    return True


def ensure_three_web_vendor(
    vendor_dir: Path,
    three_version: str,
    log_path: Path,
    force_vendor: bool = False,
) -> Dict[str, Any]:
    """在临时目录 npm install three 并完整复制依赖 Closure + draco/ 至 00_shared/tools/web_vendor/。"""
    vendor_dir.mkdir(parents=True, exist_ok=True)
    if not force_vendor and _is_vendor_cache_valid(vendor_dir, three_version):
        manifest = json.loads((vendor_dir / "vendor_manifest.json").read_text(encoding="utf-8"))
        _log_line(log_path, f"命中离线 web_vendor 缓存: three@{manifest['three_version']} ({len(manifest['files'])} files)")
        return manifest

    npm_bin = shutil.which("npm")
    if not npm_bin:
        raise RuntimeError("未找到 npm 命令，无法在临时目录安装 three 离线依赖包。")

    with tempfile.TemporaryDirectory(prefix="bcs_three_vendor_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        _log_line(log_path, f"临时目录安装 three@{three_version}: {tmp_path}")
        res = run_logged_subprocess(
            [npm_bin, "install", "--no-save", "--no-audit", "--no-fund", f"three@{three_version}"],
            log_path=log_path,
            stage="npm_install_three",
            cwd=tmp_path,
        )
        if not res.ok:
            raise RuntimeError(f"npm install three@{three_version} 失败（exit={res.returncode}），见 {log_path}")

        three_root = tmp_path / "node_modules" / "three"
        pkg_json = json.loads((three_root / "package.json").read_text(encoding="utf-8"))
        actual_version = str(pkg_json.get("version", three_version))

        hdr_loader = _detect_hdr_loader(three_root)
        entries = [
            "build/three.module.js",
            "examples/jsm/loaders/GLTFLoader.js",
            "examples/jsm/loaders/DRACOLoader.js",
            "examples/jsm/controls/OrbitControls.js",
            "examples/jsm/environments/RoomEnvironment.js",
            hdr_loader["rel_path"],
        ]
        # 同时带上 RGBELoader 兼容层（若存在）
        if (three_root / "examples/jsm/loaders/RGBELoader.js").is_file():
            entries.append("examples/jsm/loaders/RGBELoader.js")

        traced_js = _trace_three_js_files(three_root, entries)
        draco_root = three_root / "examples" / "jsm" / "libs" / "draco"
        if not draco_root.is_dir():
            raise FileNotFoundError(f"Three.js 缺少 Draco 解码目录: {draco_root}")

        # 原子更新目标 web_vendor/three 目录
        target_three = vendor_dir / "three"
        staging_three = vendor_dir / ".three_staging"
        if staging_three.exists():
            shutil.rmtree(staging_three)
        staging_three.mkdir(parents=True, exist_ok=True)

        copied_rel_files: List[str] = []
        for rel in traced_js:
            src = three_root / rel
            dst = staging_three / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied_rel_files.append(f"three/{rel}")

        for src in sorted(draco_root.rglob("*")):
            if not src.is_file():
                continue
            rel = src.relative_to(three_root).as_posix()
            dst = staging_three / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied_rel_files.append(f"three/{rel}")

        if target_three.exists():
            shutil.rmtree(target_three)
        os.replace(staging_three, target_three)

        draco_gltf_dir = target_three / "examples" / "jsm" / "libs" / "draco" / "gltf"
        draco_decoder_rel = (
            "./vendor/three/examples/jsm/libs/draco/gltf/"
            if draco_gltf_dir.is_dir()
            else "./vendor/three/examples/jsm/libs/draco/"
        )

        file_records = []
        for rel_file in sorted(set(copied_rel_files)):
            fp = vendor_dir / rel_file
            file_records.append(
                {
                    "path": rel_file,
                    "size_bytes": int(fp.stat().st_size),
                    "sha256": file_sha256(fp),
                }
            )

        manifest = {
            "schema_version": "2.0",
            "generated_at": now_iso(),
            "three_version": actual_version,
            "import_map": {
                "imports": {
                    "three": "./vendor/three/build/three.module.js",
                    "three/addons/": "./vendor/three/examples/jsm/",
                }
            },
            "hdr_loader": {
                "specifier": hdr_loader["specifier"],
                "export_name": hdr_loader["export_name"],
                "file": hdr_loader["file"],
            },
            "draco_decoder_path": draco_decoder_rel,
            "total_files": len(file_records),
            "total_bytes": sum(r["size_bytes"] for r in file_records),
            "files": file_records,
        }
        write_json_durable(vendor_dir / "vendor_manifest.json", manifest)
        _log_line(
            log_path,
            f"已构建离线 web_vendor: three@{actual_version}, files={manifest['total_files']}, "
            f"bytes={manifest['total_bytes']}, hdr_loader={hdr_loader['export_name']}",
        )
        return manifest


def inspect_glb_textures(glb_path: Path) -> Dict[str, Any]:
    """解析 GLB 内嵌贴图分辨率并估算解码 RGBA8 与含 Mipmap 的 GPU 显存占用。"""
    data = glb_path.read_bytes()
    if len(data) < 20:
        raise ValueError(f"GLB 文件过小或损坏: {glb_path}")
    magic, _version, _length = struct.unpack("<4sII", data[:12])
    if magic != b"glTF":
        raise ValueError(f"非法 GLB 文件头 magic={magic!r}: {glb_path}")

    c0_len, _c0_type = struct.unpack("<I4s", data[12:20])
    gltf = json.loads(data[20 : 20 + c0_len].decode("utf-8"))
    c1_off = 20 + c0_len
    bin_data = b""
    if c1_off + 8 <= len(data):
        c1_len, _c1_type = struct.unpack("<I4s", data[c1_off : c1_off + 8])
        bin_data = data[c1_off + 8 : c1_off + 8 + c1_len]

    buffer_views = gltf.get("bufferViews") or []
    images_meta = gltf.get("images") or []
    tex_items: List[Dict[str, Any]] = []
    total_rgba_mb = 0.0
    total_vram_mb = 0.0
    max_dim = 0

    for idx, img_info in enumerate(images_meta):
        bv_idx = img_info.get("bufferView")
        if bv_idx is None or bv_idx >= len(buffer_views):
            continue
        bv = buffer_views[bv_idx]
        off = int(bv.get("byteOffset", 0))
        blen = int(bv["byteLength"])
        raw = bin_data[off : off + blen]
        with Image.open(io.BytesIO(raw)) as im:
            w, h = int(im.width), int(im.height)
        max_dim = max(max_dim, w, h)
        rgba_mb = (w * h * 4) / (1024.0 * 1024.0)
        mip_mb = rgba_mb * (4.0 / 3.0)
        total_rgba_mb += rgba_mb
        total_vram_mb += mip_mb
        tex_items.append(
            {
                "index": idx,
                "name": img_info.get("name"),
                "mime_type": img_info.get("mimeType"),
                "width": w,
                "height": h,
                "encoded_bytes": blen,
                "decoded_rgba_mb": round(rgba_mb, 2),
                "estimated_vram_with_mipmaps_mb": round(mip_mb, 2),
            }
        )

    advisory = None
    if max_dim >= 8192 or total_vram_mb >= 512.0:
        advisory = (
            f"检测到 {len(tex_items)} 张高分辨率内嵌贴图（最高 {max_dim}px），"
            f"磁盘仅 {glb_path.stat().st_size / (1024 * 1024):.2f} MB，但 GPU 解码后约占 "
            f"{total_rgba_mb:.0f} MB RGBA8（含 Mipmap 约 {total_vram_mb:.0f} MB）。"
            "若在旧核显或低显存笔记本上出现首帧卡顿/黑屏，可后续评估降采样至 4K/2K。"
        )

    return {
        "extensions_used": list(gltf.get("extensionsUsed") or []),
        "texture_count": len(tex_items),
        "max_dimension": int(max_dim),
        "total_decoded_rgba_mb": round(total_rgba_mb, 2),
        "estimated_vram_with_mipmaps_mb": round(total_vram_mb, 2),
        "integrated_gpu_memory_advisory": advisory,
        "items": tex_items,
    }


def blender_to_three_yup(vec: Sequence[float]) -> List[float]:
    """Blender Z-up (x, y, z) -> glTF / Three.js Y-up (x, z, -y)。"""
    return [float(vec[0]), float(vec[2]), -float(vec[1])]


def build_viewer_camera_presets(
    pipeline_meta: Dict[str, Any],
    full_body_dist_scale: float = DEFAULT_FULL_BODY_DIST_SCALE,
    fov_deg: float = DEFAULT_VIEWER_FOV,
) -> List[Dict[str, Any]]:
    """转换并收紧 5 个诊断机位：4 个全身机位距离 ×0.58，面部近景聚焦身高 76% 处。"""
    norm = pipeline_meta.get("normalized_bounds") or {}
    dims = norm.get("dimensions") or [0.11, 0.10, 0.23]
    height = max(0.01, float(dims[2]))
    raw_cams = pipeline_meta.get("cameras") or []
    half_tan = math.tan(math.radians(fov_deg * 0.5))

    presets: List[Dict[str, Any]] = []
    for cam in raw_cams:
        cid = str(cam["name"])
        label = CAMERA_LABELS_ZH.get(cid, str(cam.get("label", cid)))
        pos_y = blender_to_three_yup(cam["location"])
        tgt_y = blender_to_three_yup(cam["target"])

        if cid == "cam_face_closeup":
            # 收紧面部近景到头部与胸口上方（身高 76% 处，距离约 0.87 * height）
            target = [0.0, round(0.76 * height, 5), 0.0]
            close_dist = 0.87 * height
            pos = [
                round(0.015 * (height / 0.23), 5),
                round(0.79 * height, 5),
                round(close_dist, 5),
            ]
            dist = math.sqrt(sum((pos[i] - target[i]) ** 2 for i in range(3)))
            presets.append(
                {
                    "id": cid,
                    "label": label,
                    "position": pos,
                    "target": target,
                    "distance_m": round(dist, 4),
                    "note": "头部与胸口上方特写",
                }
            )
        else:
            dx = pos_y[0] - tgt_y[0]
            dy = pos_y[1] - tgt_y[1]
            dz = pos_y[2] - tgt_y[2]
            new_pos = [
                round(tgt_y[0] + dx * full_body_dist_scale, 5),
                round(tgt_y[1] + dy * full_body_dist_scale, 5),
                round(tgt_y[2] + dz * full_body_dist_scale, 5),
            ]
            new_tgt = [round(v, 5) for v in tgt_y]
            dist = math.sqrt(sum((new_pos[i] - new_tgt[i]) ** 2 for i in range(3)))
            est_fill = height / max(1e-5, 2.0 * dist * half_tan)
            presets.append(
                {
                    "id": cid,
                    "label": label,
                    "position": new_pos,
                    "target": new_tgt,
                    "distance_m": round(dist, 4),
                    "estimated_height_fill": round(est_fill, 3),
                }
            )
    return presets


def render_serve_ps1() -> str:
    """生成零管理员权限、严格绑定 127.0.0.1 且内置全套 MIME 字典的 serve.ps1（CRLF）。"""
    lines = [
        '$ErrorActionPreference = "Stop"',
        '$root = Split-Path -Parent $MyInvocation.MyCommand.Path',
        '$mime = @{',
        '  ".html" = "text/html; charset=utf-8"',
        '  ".htm"  = "text/html; charset=utf-8"',
        '  ".js"   = "application/javascript; charset=utf-8"',
        '  ".mjs"  = "application/javascript; charset=utf-8"',
        '  ".css"  = "text/css; charset=utf-8"',
        '  ".json" = "application/json; charset=utf-8"',
        '  ".wasm" = "application/wasm"',
        '  ".glb"  = "model/gltf-binary"',
        '  ".gltf" = "model/gltf+json"',
        '  ".hdr"  = "application/octet-stream"',
        '  ".png"  = "image/png"',
        '  ".jpg"  = "image/jpeg"',
        '  ".jpeg" = "image/jpeg"',
        '  ".webp" = "image/webp"',
        '  ".svg"  = "image/svg+xml"',
        '  ".ico"  = "image/x-icon"',
        '}',
        '$tcp = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)',
        '$tcp.Start()',
        '$port = ([System.Net.IPEndPoint]$tcp.LocalEndpoint).Port',
        '$tcp.Stop()',
        '$prefix = "http://127.0.0.1:$port/"',
        '$listener = [System.Net.HttpListener]::new()',
        '$listener.Prefixes.Add($prefix)',
        '$listener.Start()',
        'Write-Host "==============================================="',
        'Write-Host "本地离线 3D 展台已启动: $prefix"',
        'Write-Host "关闭此窗口即可停止本地展台服务（按 Ctrl+C 也可退出）"',
        'Write-Host "==============================================="',
        'Start-Process $prefix',
        'try {',
        '  $rootFull = [System.IO.Path]::GetFullPath($root)',
        '  while ($listener.IsListening) {',
        '    $ctx = $listener.GetContext()',
        '    $res = $ctx.Response',
        '    try {',
        '      $urlPath = [System.Uri]::UnescapeDataString($ctx.Request.Url.AbsolutePath)',
        '      if ([string]::IsNullOrEmpty($urlPath) -or $urlPath -eq "/") { $urlPath = "/index.html" }',
        '      $rel = $urlPath.TrimStart("/").Replace("/", [System.IO.Path]::DirectorySeparatorChar)',
        '      $full = [System.IO.Path]::GetFullPath((Join-Path $rootFull $rel))',
        '      if (-not $full.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)) {',
        '        $res.StatusCode = 403',
        '        $res.Close()',
        '        continue',
        '      }',
        '      if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {',
        '        $res.StatusCode = 404',
        '        $res.Close()',
        '        continue',
        '      }',
        '      $ext = [System.IO.Path]::GetExtension($full).ToLowerInvariant()',
        '      $ctype = if ($mime.ContainsKey($ext)) { $mime[$ext] } else { "application/octet-stream" }',
        '      $bytes = [System.IO.File]::ReadAllBytes($full)',
        '      $res.StatusCode = 200',
        '      $res.ContentType = $ctype',
        '      $res.AddHeader("Cache-Control", "no-store")',
        '      $res.ContentLength64 = $bytes.Length',
        '      $res.OutputStream.Write($bytes, 0, $bytes.Length)',
        '      $res.OutputStream.Close()',
        '    } catch {',
        '      try { $res.StatusCode = 500; $res.Close() } catch {}',
        '    }',
        '  }',
        '} finally {',
        '  $listener.Stop()',
        '  $listener.Close()',
        '}',
    ]
    return "\r\n".join(lines) + "\r\n"


def render_start_viewer_bat() -> str:
    """生成四级安全探测 Windows 启动器（跳过 Microsoft\\WindowsApps 假壳，终极回退 serve.ps1）。"""
    py_server_snippet = (
        "import functools,http.server,mimetypes,socketserver,threading,webbrowser;"
        "m={'.html':'text/html; charset=utf-8','.js':'application/javascript; charset=utf-8',"
        "'.mjs':'application/javascript; charset=utf-8','.css':'text/css; charset=utf-8',"
        "'.json':'application/json; charset=utf-8','.wasm':'application/wasm',"
        "'.glb':'model/gltf-binary','.hdr':'application/octet-stream',"
        "'.png':'image/png','.jpg':'image/jpeg','.webp':'image/webp'};"
        "[mimetypes.add_type(v,k) for k,v in m.items()];"
        "h=functools.partial(http.server.SimpleHTTPRequestHandler);"
        "s=socketserver.ThreadingTCPServer(('127.0.0.1',0),h);"
        "p=s.server_address[1];u=f'http://127.0.0.1:{p}/';"
        "print('===============================================');"
        "print(f'本地离线 3D 展台已启动: {u}');"
        "print('关闭此窗口即可停止本地展台服务');"
        "print('===============================================',flush=True);"
        "threading.Timer(0.6,lambda:webbrowser.open(u)).start();"
        "s.serve_forever()"
    )
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        'cd /d "%~dp0"',
        "title Offline 3D Prop Viewer",
        "",
        "rem === Tier 1: py -3 ===",
        "py -3 --version >nul 2>&1",
        "if not errorlevel 1 (",
        '  echo [1/4] 使用 py -3 启动本地 3D 展台...',
        f'  py -3 -c "{py_server_snippet}"',
        "  goto :end",
        ")",
        "",
        "rem === Tier 2: python (skip Microsoft\\WindowsApps store stub) ===",
        'for /f "delims=" %%P in (\'where python 2^>nul\') do (',
        '  echo "%%P" | findstr /i "Microsoft\\WindowsApps" >nul',
        "  if errorlevel 1 (",
        '    "%%P" --version >nul 2>&1',
        "    if not errorlevel 1 (",
        '      echo [2/4] 使用 %%P 启动本地 3D 展台...',
        f'      "%%P" -c "{py_server_snippet}"',
        "      goto :end",
        "    )",
        "  )",
        ")",
        "",
        "rem === Tier 3: npx serve ===",
        "where npx >nul 2>&1",
        "if not errorlevel 1 (",
        "  call npx --no-install serve --version >nul 2>&1",
        "  if not errorlevel 1 (",
        '    echo [3/4] 使用 npx serve 启动本地 3D 展台...',
        '    start "" "http://127.0.0.1:4173/"',
        "    call npx --no-install serve -l tcp://127.0.0.1:4173 .",
        "    goto :end",
        "  )",
        ")",
        "",
        "rem === Tier 4: Zero-dependency PowerShell HttpListener fallback ===",
        'echo [4/4] 回退至 Windows 原生 PowerShell HttpListener 启动...',
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0serve.ps1"',
        "",
        ":end",
        "echo.",
        "echo 本地展台服务已停止。",
        "pause",
    ]
    return "\r\n".join(lines) + "\r\n"


def verify_delivery_bundle(delivery_dir: Path) -> Dict[str, Any]:
    """校验 06_delivery/ 完整性：manifest 引用、Import Map、零 CDN/Spark/3DGS、MIME 字典、启动器四级探测。"""
    errors: List[str] = []

    manifest_path = delivery_dir / "delivery_manifest.json"
    if not manifest_path.is_file():
        return {"passed": False, "errors": [f"缺少 delivery_manifest.json: {manifest_path}"]}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # 1) 检查清单引用文件
    for key in ("model_url",):
        rel = str(manifest.get(key, "")).lstrip("./")
        if not rel or not (delivery_dir / rel).is_file() or (delivery_dir / rel).stat().st_size == 0:
            errors.append(f"清单字段 {key}={manifest.get(key)!r} 对应文件缺失或为空")
    hdri_url = manifest.get("hdri_url")
    if hdri_url:
        rel_h = str(hdri_url).lstrip("./")
        if not (delivery_dir / rel_h).is_file() or (delivery_dir / rel_h).stat().st_size == 0:
            errors.append(f"清单字段 hdri_url={hdri_url!r} 对应文件缺失或为空")

    vendor_info = manifest.get("vendor") or {}
    draco_dir_rel = str(vendor_info.get("draco_decoder_path", "")).lstrip("./")
    if not draco_dir_rel or not (delivery_dir / draco_dir_rel / "draco_decoder.wasm").is_file():
        errors.append(f"Draco 解码器 draco_decoder.wasm 缺失: {draco_dir_rel}")
    hdr_file_rel = str((vendor_info.get("hdr_loader") or {}).get("file", ""))
    if not hdr_file_rel or not (delivery_dir / "vendor" / hdr_file_rel).is_file():
        errors.append(f"HDR 加载器缺失: vendor/{hdr_file_rel}")

    # 2) 检查 index.html Import Map 与零外网 CDN / 零 Spark / 零 3DGS
    index_path = delivery_dir / "index.html"
    if not index_path.is_file():
        errors.append("缺少 index.html")
        import_map = {}
    else:
        html_text = index_path.read_text(encoding="utf-8")
        if re.search(r"https?://", html_text, flags=re.IGNORECASE):
            errors.append("index.html 包含外网 http:// 或 https:// 链接（违反零外网 CDN 规则）")
        if re.search(r"sparkjs|@sparkjsdev|3dgs|\.spz\b|gsplat", html_text, flags=re.IGNORECASE):
            errors.append("index.html 包含禁用的 Spark 2.0 / 3DGS 引用")

        m_im = re.search(r'<script\s+type="importmap">\s*(\{[\s\S]*?\})\s*</script>', html_text)
        if not m_im:
            errors.append("index.html 缺少 <script type=\"importmap\">")
            import_map = {}
        else:
            import_map = json.loads(m_im.group(1))
            imports = import_map.get("imports") or {}
            three_target = str(imports.get("three", "")).lstrip("./")
            addons_target = str(imports.get("three/addons/", "")).lstrip("./")
            if not three_target or not (delivery_dir / three_target).is_file():
                errors.append(f"Import Map 'three' 指向文件不存在: {imports.get('three')!r}")
            if not addons_target or not (delivery_dir / addons_target).is_dir():
                errors.append(f"Import Map 'three/addons/' 指向目录不存在: {imports.get('three/addons/')!r}")

    # 3) 检查 serve.ps1 MIME 表与严格回环监听
    ps1_path = delivery_dir / "serve.ps1"
    if not ps1_path.is_file():
        errors.append("缺少 serve.ps1")
    else:
        ps1_text = ps1_path.read_text(encoding="utf-8-sig")
        if "http://127.0.0.1:" not in ps1_text:
            errors.append("serve.ps1 未严格绑定 127.0.0.1")
        if re.search(r"http://[\+\*]:", ps1_text):
            errors.append("serve.ps1 严禁监听 + 或 *")
        missing_mimes = [ext for ext in REQUIRED_MIME_EXTS if f'"{ext}"' not in ps1_text]
        if missing_mimes:
            errors.append(f"serve.ps1 缺少 MIME 项: {missing_mimes}")

    # 4) 检查 start_viewer.bat 四级探测与 WindowsApps 过滤
    bat_path = delivery_dir / "start_viewer.bat"
    if not bat_path.is_file():
        errors.append("缺少 start_viewer.bat")
    else:
        bat_text = bat_path.read_text(encoding="utf-8")
        checks = {
            "py -3": "py -3 --version" in bat_text,
            "windowsapps_filter": r"Microsoft\WindowsApps" in bat_text,
            "npx_serve": "npx --no-install serve" in bat_text,
            "ps1_fallback": 'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0serve.ps1"' in bat_text,
        }
        for name, ok in checks.items():
            if not ok:
                errors.append(f"start_viewer.bat 缺少探测层级或规则: {name}")

    # 5) 统计文件清单与总大小
    total_files = 0
    total_bytes = 0
    for p in delivery_dir.rglob("*"):
        if p.is_file():
            total_files += 1
            total_bytes += p.stat().st_size

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "import_map_ok": bool(import_map) and not any("Import Map" in e for e in errors),
        "mime_extensions_checked": list(REQUIRED_MIME_EXTS),
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024.0 * 1024.0), 3),
    }


def package_delivery(
    project_id: str,
    drive_root: str | Path = DEFAULT_DRIVE_ROOT,
    work_root: Optional[str | Path] = None,
    three_version: str = DEFAULT_THREE_VERSION,
    force_vendor: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """执行单品离线 WebGL2 展台打包与自校验。"""
    root = resolve_drive_root(drive_root)
    ensure_shared_dirs(root)
    ensure_project_dirs(root, project_id)
    paths = get_v2_paths(root, project_id)

    # 只读读取目标项目契约文件
    cfg = yaml.safe_load(paths["project_yaml"].read_text(encoding="utf-8"))
    pipe_meta_path = paths["blender"] / "pipeline_meta.json"
    hard_qc_path = paths["blender"] / "hard_qc.json"
    prop_glb_path = paths["blender"] / "prop_final.glb"

    if not pipe_meta_path.is_file():
        raise FileNotFoundError(f"缺少 pipeline_meta.json: {pipe_meta_path}")
    if not hard_qc_path.is_file():
        raise FileNotFoundError(f"缺少 hard_qc.json: {hard_qc_path}")
    if not prop_glb_path.is_file() or prop_glb_path.stat().st_size == 0:
        raise FileNotFoundError(f"缺少有效的 prop_final.glb: {prop_glb_path}")

    pipe_meta = json.loads(pipe_meta_path.read_text(encoding="utf-8"))
    hard_qc = json.loads(hard_qc_path.read_text(encoding="utf-8"))
    if not hard_qc.get("hard_passed", False):
        raise RuntimeError(
            f"硬指标质检未通过（overall_status={hard_qc.get('overall_status')!r}），已阻断 06_delivery 打包。"
        )

    check_circuit_breaker(paths["stage_state"], "package_delivery")

    default_hdri_id = str((cfg.get("pipeline") or {}).get("default_hdri_id", "studio_small_09"))
    hdri_src: Optional[Path] = None
    for ext in (".hdr", ".exr"):
        cand = paths["hdri"] / f"{default_hdri_id}_2k{ext}"
        if cand.is_file() and cand.stat().st_size > 10240:
            hdri_src = cand
            break

    hash_files = [paths["project_yaml"], pipe_meta_path, hard_qc_path, prop_glb_path, _TEMPLATE_PATH]
    if hdri_src is not None:
        hash_files.append(hdri_src)
    inputs_hash = compute_inputs_hash(
        hash_files,
        base_dir=paths["project_root"],
        extra_params={"three_version": three_version, "full_body_dist_scale": DEFAULT_FULL_BODY_DIST_SCALE},
    )

    if dry_run:
        return {
            "ok": True,
            "stage": "package_delivery",
            "dry_run": True,
            "project_id": project_id,
            "three_version": three_version,
            "hdri_source": hdri_src.name if hdri_src else None,
            "inputs_hash": inputs_hash,
        }

    if not force and not force_vendor and is_stage_up_to_date(
        paths["stage_state"],
        stage="package_delivery",
        inputs_hash=inputs_hash,
        project_root=paths["project_root"],
        required_rel_outputs=[
            "06_delivery/index.html",
            "06_delivery/delivery_manifest.json",
            "06_delivery/prop_final.glb",
            "06_delivery/serve.ps1",
            "06_delivery/start_viewer.bat",
        ],
    ):
        return {
            "ok": True,
            "stage": "package_delivery",
            "status": "skipped_up_to_date",
            "project_id": project_id,
            "inputs_hash": inputs_hash,
        }

    scratchpad = LocalScratchpad(project_id=project_id, drive_root=root, work_root=work_root)
    local_log = scratchpad.local_path("logs/package_delivery.log")
    local_delivery = scratchpad.local_path("06_delivery")
    local_log.parent.mkdir(parents=True, exist_ok=True)
    if local_delivery.exists():
        shutil.rmtree(local_delivery)
    local_delivery.mkdir(parents=True, exist_ok=True)

    try:
        _log_line(local_log, f"开始 package_delivery | project={project_id} | three={three_version}")
        vendor_manifest = ensure_three_web_vendor(
            vendor_dir=paths["web_vendor"],
            three_version=three_version,
            log_path=local_log,
            force_vendor=force_vendor,
        )

        # 复制 vendor/
        shutil.copytree(paths["web_vendor"] / "three", local_delivery / "vendor" / "three")
        shutil.copy2(paths["web_vendor"] / "vendor_manifest.json", local_delivery / "vendor" / "vendor_manifest.json")

        # 复制 prop_final.glb 与 HDRI
        shutil.copy2(prop_glb_path, local_delivery / "prop_final.glb")
        hdri_url: Optional[str] = None
        if hdri_src is not None:
            shutil.copy2(hdri_src, local_delivery / hdri_src.name)
            hdri_url = f"./{hdri_src.name}"

        # 估算贴图解码显存
        tex_info = inspect_glb_textures(local_delivery / "prop_final.glb")
        cameras = build_viewer_camera_presets(
            pipeline_meta=pipe_meta,
            full_body_dist_scale=DEFAULT_FULL_BODY_DIST_SCALE,
            fov_deg=DEFAULT_VIEWER_FOV,
        )

        # 生成 index.html
        template_html = _TEMPLATE_PATH.read_text(encoding="utf-8")
        index_html = template_html.replace("__PAGE_TITLE__", f"{project_id} · 离线 3D 展台")
        write_text_durable(local_delivery / "index.html", index_html)

        # 生成 serve.ps1 (UTF-8 BOM) 与 start_viewer.bat (CRLF)
        ps1_path = local_delivery / "serve.ps1"
        ps1_path.write_bytes(render_serve_ps1().encode("utf-8-sig"))
        bat_path = local_delivery / "start_viewer.bat"
        bat_path.write_bytes(render_start_viewer_bat().encode("utf-8"))

        # 生成 delivery_manifest.json
        glb_bytes = int((local_delivery / "prop_final.glb").stat().st_size)
        norm_bounds = pipe_meta.get("normalized_bounds") or {}
        delivery_manifest: Dict[str, Any] = {
            "schema_version": "2.0",
            "project_id": project_id,
            "generated_at": now_iso(),
            "model_url": "./prop_final.glb",
            "hdri_url": hdri_url,
            "hard_qc_status": hard_qc.get("overall_status"),
            "viewer": {
                "renderer": "WebGL2",
                "tone_mapping": "AgX",
                "default_exposure": DEFAULT_EXPOSURE,
                "max_pixel_ratio": 1.5,
                "fov": DEFAULT_VIEWER_FOV,
                "shadow_material_opacity": 0.28,
            },
            "vendor": {
                "three_version": vendor_manifest["three_version"],
                "draco_decoder_path": vendor_manifest["draco_decoder_path"],
                "hdr_loader": vendor_manifest["hdr_loader"],
            },
            "stats": {
                "glb_bytes": glb_bytes,
                "glb_mb": round(glb_bytes / (1024.0 * 1024.0), 3),
                "triangles": int(norm_bounds.get("triangles", 0)),
                "vertices": int(norm_bounds.get("vertices", 0)),
                "dimensions_m": norm_bounds.get("dimensions"),
            },
            "textures": tex_info,
            "cameras": cameras,
        }
        write_json_durable(local_delivery / "delivery_manifest.json", delivery_manifest)

        # 全量打包自检
        verify_res = verify_delivery_bundle(local_delivery)
        _log_line(local_log, f"打包校验结果: {json.dumps(verify_res, ensure_ascii=False)}")
        if not verify_res["passed"]:
            raise RuntimeError(f"06_delivery 校验未通过: {verify_res['errors']}")

        # 同步前先清理目标 Drive 目录旧的 06_delivery（若存在），确保无残留脏文件
        if paths["delivery"].exists():
            shutil.rmtree(paths["delivery"])
        scratchpad.sync_out(["06_delivery", "logs"])

        record_stage_success(
            state_path=paths["stage_state"],
            project_id=project_id,
            stage="package_delivery",
            inputs_hash=inputs_hash,
            outputs={
                "delivery_dir": "06_delivery",
                "index_html": "06_delivery/index.html",
                "delivery_manifest": "06_delivery/delivery_manifest.json",
                "prop_final_glb": "06_delivery/prop_final.glb",
                "serve_ps1": "06_delivery/serve.ps1",
                "start_viewer_bat": "06_delivery/start_viewer.bat",
                "log_path": "logs/package_delivery.log",
            },
            meta={
                "three_version": vendor_manifest["three_version"],
                "total_files": verify_res["total_files"],
                "total_mb": verify_res["total_mb"],
                "estimated_vram_with_mipmaps_mb": tex_info["estimated_vram_with_mipmaps_mb"],
            },
        )

        return {
            "ok": True,
            "stage": "package_delivery",
            "project_id": project_id,
            "three_version": vendor_manifest["three_version"],
            "glb_mb": delivery_manifest["stats"]["glb_mb"],
            "triangles": delivery_manifest["stats"]["triangles"],
            "texture_count": tex_info["texture_count"],
            "total_decoded_rgba_mb": tex_info["total_decoded_rgba_mb"],
            "estimated_vram_with_mipmaps_mb": tex_info["estimated_vram_with_mipmaps_mb"],
            "integrated_gpu_memory_advisory": tex_info["integrated_gpu_memory_advisory"],
            "hdri_url": hdri_url,
            "cameras": [
                {"id": c["id"], "label": c["label"], "distance_m": c["distance_m"]}
                for c in cameras
            ],
            "verify": verify_res,
            "delivery_dir": "06_delivery",
            "log_path": "logs/package_delivery.log",
        }
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        _log_line(local_log, f"FATAL: {err_msg}\n{traceback.format_exc()}")
        try:
            scratchpad.sync_out(["logs"])
        except Exception:
            pass
        _, halted = record_stage_failure(
            state_path=paths["stage_state"],
            project_id=project_id,
            stage="package_delivery",
            error_msg=err_msg,
            inputs_hash=inputs_hash,
        )
        raise _PackageFailure(err_msg, tail_lines=_tail_lines(local_log, 30), halted=halted) from exc
    finally:
        scratchpad.cleanup()


class _PackageFailure(RuntimeError):
    def __init__(self, message: str, tail_lines: List[str], halted: bool) -> None:
        super().__init__(message)
        self.tail_lines = tail_lines
        self.halted = halted


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="blender-cloud-studio V2 离线展台打包脚本（步骤 3/3）")
    parser.add_argument("--project", required=True, help="项目 ID（如 prop_bunny_v2）")
    parser.add_argument("--drive-root", default=DEFAULT_DRIVE_ROOT, help=f"Drive 根目录（默认 {DEFAULT_DRIVE_ROOT}）")
    parser.add_argument("--work-root", default=None, help="覆盖本地高速暂存根目录")
    parser.add_argument("--three-version", default=DEFAULT_THREE_VERSION, help=f"Three.js 锁定版本（默认 {DEFAULT_THREE_VERSION}）")
    parser.add_argument("--force-vendor", action="store_true", help="强制重新拉取 00_shared/tools/web_vendor/")
    parser.add_argument("--force", action="store_true", help="忽略 stage_state.json 断点缓存强制重打")
    parser.add_argument("--dry-run", action="store_true", help="仅检查输入与计划参数")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        summary = package_delivery(
            project_id=args.project,
            drive_root=args.drive_root,
            work_root=args.work_root,
            three_version=args.three_version,
            force_vendor=args.force_vendor,
            force=args.force,
            dry_run=args.dry_run,
        )
        emit_json_summary(summary)
        return 0
    except _PackageFailure as exc:
        emit_json_summary(
            {
                "ok": False,
                "stage": "package_delivery",
                "error": str(exc),
                "halted_for_human": exc.halted,
                "tail_lines": exc.tail_lines,
            },
            stream=sys.stderr,
        )
        return 2 if exc.halted else 1
    except CircuitBreakerError as exc:
        emit_json_summary(
            {"ok": False, "stage": "package_delivery", "error": str(exc), "halted_for_human": True},
            stream=sys.stderr,
        )
        return 2
    except Exception as exc:
        emit_json_summary({"ok": False, "stage": "package_delivery", "error": str(exc)}, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
