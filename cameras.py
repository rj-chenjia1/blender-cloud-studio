"""手办棚拍多机位配置模块（bunny_figure）：正面全身、侧身 45°、背面双马尾、面部特写与俯视检查。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from modules.scene_utils import clear_collection, get_or_create_collection

CAMERA_SPECS: List[Dict[str, Any]] = [
    {
        "name": "cam_front",
        "label": "正面全身",
        "location": (0.00, -0.58, 0.145),
        "target": (0.00, 0.00, 0.116),
        "lens": 75.0,
        "sensor_width": 36.0,
        "clip_start": 0.01,
        "clip_end": 20.0,
        "use_dof": True,
        "aperture_fstop": 5.6,
    },
    {
        "name": "cam_side",
        "label": "侧身 45°",
        "location": (0.42, -0.40, 0.145),
        "target": (0.00, 0.00, 0.116),
        "lens": 75.0,
        "sensor_width": 36.0,
        "clip_start": 0.01,
        "clip_end": 20.0,
        "use_dof": True,
        "aperture_fstop": 5.6,
    },
    {
        "name": "cam_back",
        "label": "背面双马尾",
        "location": (0.00, 0.58, 0.145),
        "target": (0.00, 0.00, 0.116),
        "lens": 75.0,
        "sensor_width": 36.0,
        "clip_start": 0.01,
        "clip_end": 20.0,
        "use_dof": True,
        "aperture_fstop": 5.6,
    },
    {
        "name": "cam_closeup",
        "label": "面部细节特写",
        "location": (0.04, -0.32, 0.185),
        "target": (0.00, 0.00, 0.165),
        "lens": 95.0,
        "sensor_width": 36.0,
        "clip_start": 0.01,
        "clip_end": 20.0,
        "use_dof": True,
        "aperture_fstop": 4.0,
    },
    {
        "name": "cam_top",
        "label": "俯视检查",
        "location": (0.00, -0.02, 0.65),
        "target": (0.00, 0.00, 0.10),
        "lens": 50.0,
        "sensor_width": 36.0,
        "clip_start": 0.01,
        "clip_end": 20.0,
        "use_dof": False,
        "aperture_fstop": 8.0,
    },
]


def setup_cameras(scene: Any, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """幂等清理并重建全部手办棚拍相机与 TRACK_TO 目标点。"""
    import bpy

    clear_collection("Cameras")
    cam_col = get_or_create_collection("Cameras")

    created: Dict[str, Any] = {}
    for spec in CAMERA_SPECS:
        name = spec["name"]

        target_obj = bpy.data.objects.new(f"{name}_target", None)
        target_obj.empty_display_type = "PLAIN_AXES"
        target_obj.empty_display_size = 0.03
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
            cam_data.dof.aperture_fstop = float(spec.get("aperture_fstop", 5.6))

        cam_obj = bpy.data.objects.new(name, cam_data)
        cam_obj.location = spec["location"]
        cam_col.objects.link(cam_obj)

        track = cam_obj.constraints.new(type="TRACK_TO")
        track.target = target_obj
        track.track_axis = "TRACK_NEGATIVE_Z"
        track.up_axis = "UP_Y"

        created[name] = cam_obj

    active_list = (config or {}).get("active_cameras") or ["cam_front"]
    primary_name = active_list[0] if active_list[0] in created else "cam_front"
    scene.camera = created[primary_name]
    print(f"[cameras] bunny_figure 棚拍相机就绪（数量={len(created)}, 主机位={primary_name}）")
    return created
