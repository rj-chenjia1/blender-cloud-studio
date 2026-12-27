"""多机位配置模块（my_bedroom）：覆盖卧室全景、书桌床头特写、厨房玄关视角、窗边回望全景与俯视总览。

所有机位同时驱动 render_views.py 静态出图与 export_web.py 单文件 WebGL 漫游 HUD 快捷切换按钮。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from modules.scene_utils import clear_collection, get_or_create_collection

CAMERA_SPECS: List[Dict[str, Any]] = [
    {
        "name": "cam_wide",
        "label": "卧室全景",
        "location": (2.35, 3.85, 1.48),
        "target": (0.95, 6.75, 1.02),
        "lens": 24.0,
        "sensor_width": 36.0,
        "clip_start": 0.08,
        "clip_end": 100.0,
        "use_dof": False,
        "aperture_fstop": 5.6,
    },
    {
        "name": "cam_detail",
        "label": "书桌床头特写",
        "location": (1.95, 4.72, 1.28),
        "target": (0.34, 5.22, 0.84),
        "lens": 35.0,
        "sensor_width": 36.0,
        "clip_start": 0.08,
        "clip_end": 100.0,
        "use_dof": True,
        "aperture_fstop": 4.5,
    },
    {
        "name": "cam_kitchen",
        "label": "厨房玄关视角",
        "location": (1.82, 4.75, 1.48),
        "target": (1.28, 1.55, 1.06),
        "lens": 24.0,
        "sensor_width": 36.0,
        "clip_start": 0.08,
        "clip_end": 100.0,
        "use_dof": False,
        "aperture_fstop": 5.6,
    },
    {
        "name": "cam_corner",
        "label": "窗边回望全景",
        "location": (2.22, 7.95, 1.50),
        "target": (1.12, 4.45, 0.94),
        "lens": 24.0,
        "sensor_width": 36.0,
        "clip_start": 0.08,
        "clip_end": 100.0,
        "use_dof": False,
        "aperture_fstop": 5.6,
    },
    {
        "name": "cam_top",
        "label": "俯视总览",
        "location": (1.60, 4.20, 11.20),
        "target": (1.60, 4.21, 0.0),
        "lens": 32.0,
        "sensor_width": 36.0,
        "clip_start": 0.1,
        "clip_end": 100.0,
        "use_dof": False,
        "aperture_fstop": 8.0,
    },
]


def setup_cameras(scene: Any, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """幂等清理并重建全部预设相机与 TRACK_TO 目标点。"""
    import bpy

    clear_collection("Cameras")
    cam_col = get_or_create_collection("Cameras")

    created: Dict[str, Any] = {}
    for spec in CAMERA_SPECS:
        name = spec["name"]

        target_obj = bpy.data.objects.new(f"{name}_target", None)
        target_obj.empty_display_type = "PLAIN_AXES"
        target_obj.empty_display_size = 0.25
        target_obj.location = spec["target"]
        cam_col.objects.link(target_obj)

        cam_data = bpy.data.cameras.new(name)
        cam_data.lens = float(spec["lens"])
        cam_data.sensor_width = float(spec["sensor_width"])
        cam_data.clip_start = float(spec["clip_start"])
        cam_data.clip_end = float(spec["clip_end"])

        if spec.get("use_dof", False):
            cam_data.dof.use_dof = True
            cam_data.dof.focus_object = target_obj
            cam_data.dof.aperture_fstop = float(spec.get("aperture_fstop", 4.5))
        else:
            cam_data.dof.use_dof = False

        cam_obj = bpy.data.objects.new(name, cam_data)
        cam_obj.location = spec["location"]
        cam_col.objects.link(cam_obj)

        track = cam_obj.constraints.new(type="TRACK_TO")
        track.target = target_obj
        track.track_axis = "TRACK_NEGATIVE_Z"
        track.up_axis = "UP_Y"

        created[name] = cam_obj

    default_cam_name = "cam_wide"
    if isinstance(config, dict):
        active = config.get("active_cameras") or []
        if active and active[0] in created:
            default_cam_name = active[0]
    if default_cam_name in created:
        scene.camera = created[default_cam_name]

    return created
