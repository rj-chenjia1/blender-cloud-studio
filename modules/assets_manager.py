"""资产与缓存管理器（v2.1）：Poly Haven CC0 贴图缓存（兼容旧路径）+ 通用外部模型导入。"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_USER_AGENT = "blender-cloud-studio/2.1 (https://github.com/rj-chenjia1/blender-cloud-studio)"

PBR_CANDIDATES: Dict[str, List[str]] = {
    "white_wall": ["plastered_wall", "rough_plasterbrick_05", "beige_wall_001"],
    "bluestone": ["stone_tile_wall", "cobblestone_floor_04", "pavement_02"],
    "old_wood": ["weathered_brown_planks", "weathered_planks", "dark_wood"],
    "dark_tile": ["clay_roof_tiles", "clay_roof_tiles_02"],
}

_MAP_CHANNELS: Dict[str, str] = {
    "Diffuse": "diff",
    "Rough": "rough",
    "nor_gl": "nor_gl",
}

_MODEL_EXTS = (".glb", ".gltf", ".obj", ".fbx")
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".hdr", ".exr")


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
    legacy_roots: Optional[List[Path]] = None,
) -> Dict[str, Dict[str, Path]]:
    """确保核心材质的 Poly Haven CC0 PBR 贴图已缓存（优先复用新目录与旧缓存目录）。"""
    if not enabled:
        print("[assets_manager] 已禁用 PBR 贴图缓存（use_pbr_textures=false），将使用程序化材质")
        return {}

    textures_root.mkdir(parents=True, exist_ok=True)
    search_roots = [textures_root] + list(legacy_roots or [])
    result: Dict[str, Dict[str, Path]] = {}

    for mat_name, asset_ids in PBR_CANDIDATES.items():
        # 先按顺序检查新共享缓存区和旧版缓存区，命中即直接复用（零重复下载）
        hit_maps: Dict[str, Path] = {}
        hit_from: Optional[Path] = None
        for root in search_roots:
            cached = _find_cached_maps(root / mat_name)
            if "diff" in cached and "rough" in cached and "nor_gl" in cached:
                hit_maps = cached
                hit_from = root
                break

        if hit_maps:
            tag = "共享缓存" if hit_from == textures_root else f"旧缓存({hit_from})"
            print(f"[assets_manager] 命中{tag}: {mat_name} ({', '.join(sorted(hit_maps.keys()))})")
            result[mat_name] = hit_maps
            continue

        mat_dir = textures_root / mat_name
        downloaded: Dict[str, Path] = dict(_find_cached_maps(mat_dir))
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


def list_project_assets(project_assets_dir: Path) -> Dict[str, List[Path]]:
    """按类型列出指定项目专属 assets/ 目录下的外部模型与贴图文件。"""
    models: List[Path] = []
    images: List[Path] = []
    if project_assets_dir.is_dir():
        for path in sorted(project_assets_dir.rglob("*")):
            if not path.is_file():
                continue
            ext = path.suffix.lower()
            if ext in _MODEL_EXTS:
                models.append(path)
            elif ext in _IMAGE_EXTS:
                images.append(path)
    return {"models": models, "images": images}


def import_external_asset(
    filepath: Path,
    collection: Any,
    location: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    rotation_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    scale: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    name_prefix: str = "",
) -> List[Any]:
    """导入外部 .glb/.gltf/.obj/.fbx 精细模型并移入目标集合，返回新增对象列表。"""
    import bpy

    if not filepath.is_file():
        raise FileNotFoundError(f"外部模型文件不存在: {filepath}")

    before_names = set(bpy.data.objects.keys())
    ext = filepath.suffix.lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=str(filepath))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(filepath))
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(filepath))
    else:
        raise ValueError(f"不支持的模型格式 '{ext}'，仅支持 {', '.join(_MODEL_EXTS)}")

    imported: List[Any] = []
    for name in sorted(set(bpy.data.objects.keys()) - before_names):
        obj = bpy.data.objects[name]
        # 从原集合解绑并移入指定目标集合
        for old_col in list(obj.users_collection):
            old_col.objects.unlink(obj)
        collection.objects.link(obj)
        if name_prefix and not obj.name.startswith(name_prefix):
            obj.name = f"{name_prefix}_{obj.name}"
        if obj.parent is None:
            obj.location = (
                obj.location.x + location[0],
                obj.location.y + location[1],
                obj.location.z + location[2],
            )
            obj.rotation_euler = (
                obj.rotation_euler.x + math.radians(rotation_deg[0]),
                obj.rotation_euler.y + math.radians(rotation_deg[1]),
                obj.rotation_euler.z + math.radians(rotation_deg[2]),
            )
            obj.scale = (
                obj.scale.x * scale[0],
                obj.scale.y * scale[1],
                obj.scale.z * scale[2],
            )
        imported.append(obj)

    print(f"[assets_manager] 已导入外部模型 {filepath.name}（新增对象={len(imported)}）")
    return imported
