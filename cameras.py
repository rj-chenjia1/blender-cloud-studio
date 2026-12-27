"""多机位配置模块（幂等重建 cam_wide 全景机位与 cam_detail 门角特写机位）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from modules.scene_utils import clear_collection, get_or_create_collection

CAMERA_SPECS: List[Dict[str, Any]] = [
    {
        "name": "cam_wide",
        "location": (3.4, -2.6, 1.55),
        "target": (-0.35, 2.30, 1.35),
        "lens": 32.0,
        "sensor_width": 36.0,
        "clip_start": 0.1,
        "clip_end": 100.0,
        "use_dof": False,
        "aperture_fstop": 5.6,
    },
    {
        "name": "cam_detail",
        "location": (-0.35, 0.75, 1.15),
        "target": (0.95, 2.75, 1.05),
        "lens": 50.0,
        "sensor_width": 36.0,
        "clip_start": 0.1,
        "clip_end": 100.0,
        "use_dof": True,
        "aperture_fstop": 4.0,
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

        # 目标 Empty（供 TRACK_TO 与景深对焦使用）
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
            cam_data.dof.aperture_fstop = float(spec.get("aperture_fstop", 4.0))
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

    # 默认活动相机优先取 config 中第一个有效机位，否则回退 cam_wide
    default_cam_name = "cam_wide"
    if isinstance(config, dict):
        active = config.get("active_cameras") or []
        if active and active[0] in created:
            default_cam_name = active[0]
    if default_cam_name in created:
        scene.camera = created[default_cam_name]

    return created
