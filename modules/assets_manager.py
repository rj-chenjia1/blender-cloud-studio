"""Poly Haven CC0 PBR 贴图缓存管理器（纯标准库实现，原子下载至 Google Drive）。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

_USER_AGENT = "blender-cloud-studio/2.0 (https://github.com/rj-chenjia1/blender-cloud-studio)"

# 材质名 -> Poly Haven CC0 候选资产 ID（首个失败时自动顺延备选）
PBR_CANDIDATES: Dict[str, List[str]] = {
    "white_wall": ["plastered_wall", "rough_plasterbrick_05", "beige_wall_001"],
    "bluestone": ["stone_tile_wall", "cobblestone_floor_04", "pavement_02"],
    "old_wood": ["weathered_brown_planks", "weathered_planks", "dark_wood"],
    "dark_tile": ["clay_roof_tiles", "clay_roof_tiles_02"],
}

# Poly Haven files API 通道键名 -> 本地标准文件前缀
_MAP_CHANNELS: Dict[str, str] = {
    "Diffuse": "diff",
    "Rough": "rough",
    "nor_gl": "nor_gl",
}


def _find_cached_maps(mat_dir: Path) -> Dict[str, Path]:
    found: Dict[str, Path] = {}
    if not mat_dir.is_dir():
        return found
    for prefix in _MAP_CHANNELS.values():
        for ext in ("jpg", "jpeg", "png"):
            candidate = mat_dir / f"{prefix}.{ext}"
            if candidate.is_file() and candidate.stat().st_size > 0:
                found[prefix] = candidate
                break
    return found


def _http_get_json(url: str, timeout: int = 20) -> Dict[str, object]:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Poly Haven API 返回非对象结构: {url}")
    return data


def _download_atomic(url: str, dest: Path, timeout: int = 45) -> None:
    """先写入 .tmp 临时文件再原子重命名，避免中断留下损坏的半截贴图。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if not data:
        raise RuntimeError(f"下载内容为空: {url}")
    tmp.write_bytes(data)
    tmp.replace(dest)


def _pick_file_entry(
    files_json: Dict[str, object],
    channel_key: str,
    preferred_res: str,
) -> Optional[Dict[str, str]]:
    channel_obj = files_json.get(channel_key)
    if not isinstance(channel_obj, dict):
        return None
    for res_key in (preferred_res, "1k", "2k"):
        res_obj = channel_obj.get(res_key)
        if not isinstance(res_obj, dict):
            continue
        for fmt in ("jpg", "png"):
            fmt_obj = res_obj.get(fmt)
            if isinstance(fmt_obj, dict) and isinstance(fmt_obj.get("url"), str):
                return {"url": fmt_obj["url"], "ext": fmt}
    return None


def ensure_pbr_texture_cache(
    textures_root: Path,
    resolution: str = "2k",
    enabled: bool = True,
) -> Dict[str, Dict[str, Path]]:
    """确保核心材质的 Poly Haven CC0 PBR 贴图已缓存至 Drive。

    网络失败或超时时仅打印告警并跳过，由 materials.py 自动回退至程序化材质，绝不阻塞构建。
    """
    if not enabled:
        print("[assets_manager] 已禁用 PBR 贴图缓存（use_pbr_textures=false），将使用程序化材质")
        return {}

    textures_root.mkdir(parents=True, exist_ok=True)
    result: Dict[str, Dict[str, Path]] = {}

    for mat_name, asset_ids in PBR_CANDIDATES.items():
        mat_dir = textures_root / mat_name
        cached = _find_cached_maps(mat_dir)
        if "diff" in cached and "rough" in cached and "nor_gl" in cached:
            print(f"[assets_manager] 命中缓存: {mat_name} ({', '.join(sorted(cached.keys()))})")
            result[mat_name] = cached
            continue

        downloaded: Dict[str, Path] = dict(cached)
        for asset_id in asset_ids:
            api_url = f"https://api.polyhaven.com/files/{asset_id}"
            try:
                files_json = _http_get_json(api_url, timeout=20)
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
                print(f"[assets_manager] 警告: 无法获取 {mat_name}/{asset_id} 贴图清单: {exc}")
                continue

            ok_any = False
            for channel_key, prefix in _MAP_CHANNELS.items():
                if prefix in downloaded:
                    ok_any = True
                    continue
                entry = _pick_file_entry(files_json, channel_key, resolution)
                if entry is None:
                    continue
                dest = mat_dir / f"{prefix}.{entry['ext']}"
                try:
                    _download_atomic(entry["url"], dest, timeout=45)
                    downloaded[prefix] = dest
                    ok_any = True
                    print(f"[assets_manager] 已缓存 {mat_name}/{asset_id} -> {dest.name}")
                except (urllib.error.URLError, TimeoutError, RuntimeError, OSError) as exc:
                    print(f"[assets_manager] 警告: 下载 {dest.name} 失败: {exc}")

            if ok_any and "diff" in downloaded:
                break

        if "diff" in downloaded:
            result[mat_name] = downloaded
        else:
            print(f"[assets_manager] 警告: {mat_name} 未获得 PBR 贴图，将回退程序化材质")

    return result
