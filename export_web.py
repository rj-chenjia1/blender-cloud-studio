"""入口 3（v2.1）：Cycles 光照烘焙 -> 导出 KHR_materials_unlit GLB -> 生成零 CORS 单文件 WebGL 漫游网页。

注意：本脚本只读加载项目 world.blend 在内存中合并烘焙，绝不覆盖原始 world.blend。
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from cameras import CAMERA_SPECS, setup_cameras
from modules.lighting import setup_lighting
from modules.scene_utils import (
    configure_cycles_render,
    ensure_dir,
    ensure_repo_in_sys_path,
    get_active_preset,
    get_drive_paths,
    get_project_name,
    load_config,
    parse_blender_script_args,
)


def _blender_to_gltf_pos(vec: Tuple[float, float, float]) -> List[float]:
    return [round(float(vec[0]), 4), round(float(vec[2]), 4), round(float(-vec[1]), 4)]


def _build_camera_presets_json() -> List[Dict[str, Any]]:
    presets: List[Dict[str, Any]] = []
    for spec in CAMERA_SPECS:
        sensor_w = float(spec.get("sensor_width", 36.0))
        lens = float(spec.get("lens", 35.0))
        hfov = 2.0 * math.atan((sensor_w * 0.5) / lens)
        vfov_deg = math.degrees(2.0 * math.atan(math.tan(hfov * 0.5) * (9.0 / 16.0)))
        presets.append(
            {
                "id": spec["name"],
                "label": spec.get("label", spec["name"]),
                "position": _blender_to_gltf_pos(spec["location"]),
                "target": _blender_to_gltf_pos(spec["target"]),
                "fov": round(vfov_deg, 2),
            }
        )
    return presets


def _render_viewer_html(presets: List[Dict[str, Any]], glb_base64: Optional[str]) -> str:
    presets_json = json.dumps(presets, ensure_ascii=False)
    if glb_base64 is not None:
        source_mode = "inline"
        payload_js = f'const GLB_BASE64 = "{glb_base64}";'
    else:
        source_mode = "url"
        payload_js = 'const GLB_URL = "./scene.glb";'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>blender-cloud-studio · WebGL 自由视角漫游</title>
  <link rel="icon" href="data:," />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{ width: 100%; height: 100%; overflow: hidden; background: #141618; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; color: #f2f4f5; }}
    #canvas-wrap {{ position: fixed; inset: 0; }}
    #loading {{ position: fixed; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; background: rgba(18, 20, 22, 0.92); z-index: 20; gap: 10px; }}
    #loading.hidden {{ display: none; }}
    .spinner {{ width: 30px; height: 30px; border: 3px solid rgba(255,255,255,0.2); border-top-color: #e4b77b; border-radius: 50%; animation: spin 0.9s linear infinite; }}
    @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
    #hud-bar {{ position: fixed; left: 50%; bottom: 18px; transform: translateX(-50%); display: flex; gap: 8px; padding: 8px 10px; border-radius: 999px; background: rgba(18, 20, 22, 0.72); backdrop-filter: blur(10px); border: 1px solid rgba(255,255,255,0.14); z-index: 10; }}
    #hud-bar button {{ border: none; background: transparent; color: #d8dcdf; padding: 7px 14px; border-radius: 999px; cursor: pointer; font-size: 13px; transition: all 0.2s; }}
    #hud-bar button:hover {{ background: rgba(255,255,255,0.12); color: #fff; }}
    #hud-bar button.active {{ background: #e4b77b; color: #1b1712; font-weight: 600; }}
    #help-box {{ position: fixed; top: 14px; left: 14px; max-width: 260px; padding: 10px 12px; border-radius: 10px; background: rgba(18, 20, 22, 0.68); backdrop-filter: blur(8px); border: 1px solid rgba(255,255,255,0.12); font-size: 12px; line-height: 1.55; z-index: 10; }}
    #help-toggle {{ cursor: pointer; font-weight: 600; color: #e4b77b; user-select: none; }}
    #help-content.collapsed {{ display: none; }}
  </style>
  <script type="importmap">
    {{
      "imports": {{
        "three": "https://cdn.jsdelivr.net/npm/three@0.169.0/build/three.module.js",
        "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.169.0/examples/jsm/"
      }}
    }}
  </script>
</head>
<body>
  <div id="canvas-wrap"></div>
  <div id="loading">
    <div class="spinner"></div>
    <div id="loading-text">正在加载烘焙 3D 场景...</div>
  </div>
  <div id="help-box">
    <div id="help-toggle">操作说明（点击折叠）</div>
    <div id="help-content">
      <div>左键拖动：360° 环绕旋转</div>
      <div>右键拖动：平移视角 | 滚轮：缩放</div>
      <div>W/A/S/D 或方向键：自由漫游</div>
      <div>Q / E：降低 / 抬高视角</div>
    </div>
  </div>
  <div id="hud-bar"></div>

  <script type="module">
    import * as THREE from "three";
    import {{ OrbitControls }} from "three/addons/controls/OrbitControls.js";
    import {{ GLTFLoader }} from "three/addons/loaders/GLTFLoader.js";

    const CAMERA_PRESETS = {presets_json};
    const SOURCE_MODE = "{source_mode}";
    {payload_js}

    const wrap = document.getElementById("canvas-wrap");
    const loadingEl = document.getElementById("loading");
    const loadingText = document.getElementById("loading-text");
    const hudBar = document.getElementById("hud-bar");

    const helpToggle = document.getElementById("help-toggle");
    const helpContent = document.getElementById("help-content");
    helpToggle.addEventListener("click", () => helpContent.classList.toggle("collapsed"));

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x90a8be);

    const camera = new THREE.PerspectiveCamera(42, window.innerWidth / window.innerHeight, 0.08, 200);
    const renderer = new THREE.WebGLRenderer({{ antialias: true }});
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NoToneMapping;
    wrap.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxDistance = 30;
    controls.minDistance = 0.4;

    let animState = null;
    function flyToPreset(preset, instant = false) {{
      document.querySelectorAll("#hud-bar button").forEach((btn) => {{
        btn.classList.toggle("active", btn.dataset.id === preset.id);
      }});
      const targetPos = new THREE.Vector3(...preset.position);
      const targetLook = new THREE.Vector3(...preset.target);
      if (instant) {{
        camera.position.copy(targetPos);
        controls.target.copy(targetLook);
        camera.fov = preset.fov;
        camera.updateProjectionMatrix();
        controls.update();
        animState = null;
        return;
      }}
      animState = {{
        start: performance.now(),
        duration: 750,
        fromPos: camera.position.clone(),
        toPos: targetPos,
        fromLook: controls.target.clone(),
        toLook: targetLook,
        fromFov: camera.fov,
        toFov: preset.fov,
      }};
    }}

    CAMERA_PRESETS.forEach((p, idx) => {{
      const btn = document.createElement("button");
      btn.textContent = p.label || p.id;
      btn.dataset.id = p.id;
      btn.addEventListener("click", () => flyToPreset(p));
      hudBar.appendChild(btn);
      if (idx === 0) flyToPreset(p, true);
    }});

    const pressed = new Set();
    window.addEventListener("keydown", (e) => pressed.add(e.code));
    window.addEventListener("keyup", (e) => pressed.delete(e.code));

    function updateKeyboardMove(dt) {{
      if (!pressed.size) return;
      const speed = 2.8 * dt;
      const forward = new THREE.Vector3();
      camera.getWorldDirection(forward);
      forward.y = 0;
      if (forward.lengthSq() > 1e-6) forward.normalize();
      const right = new THREE.Vector3().crossVectors(forward, new THREE.Vector3(0, 1, 0)).normalize();
      const delta = new THREE.Vector3();
      if (pressed.has("KeyW") || pressed.has("ArrowUp")) delta.addScaledVector(forward, speed);
      if (pressed.has("KeyS") || pressed.has("ArrowDown")) delta.addScaledVector(forward, -speed);
      if (pressed.has("KeyD") || pressed.has("ArrowRight")) delta.addScaledVector(right, speed);
      if (pressed.has("KeyA") || pressed.has("ArrowLeft")) delta.addScaledVector(right, -speed);
      if (pressed.has("KeyE")) delta.y += speed * 0.8;
      if (pressed.has("KeyQ")) delta.y -= speed * 0.8;
      if (delta.lengthSq() > 0) {{
        animState = null;
        camera.position.add(delta);
        controls.target.add(delta);
      }}
    }}

    function base64ToArrayBuffer(b64) {{
      const binStr = atob(b64);
      const len = binStr.length;
      const bytes = new Uint8Array(len);
      for (let i = 0; i < len; i++) bytes[i] = binStr.charCodeAt(i);
      return bytes.buffer;
    }}

    const loader = new GLTFLoader();
    function onLoaded(gltf) {{
      scene.add(gltf.scene);
      loadingEl.classList.add("hidden");
    }}
    function onError(err) {{
      loadingText.textContent = "场景加载失败：" + (err && err.message ? err.message : err);
      console.error(err);
    }}

    if (SOURCE_MODE === "inline") {{
      loader.parse(base64ToArrayBuffer(GLB_BASE64), "", onLoaded, onError);
    }} else {{
      loader.load(GLB_URL, onLoaded, undefined, onError);
    }}

    window.addEventListener("resize", () => {{
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(window.innerWidth, window.innerHeight);
    }});

    let lastTime = performance.now();
    function animate(now) {{
      requestAnimationFrame(animate);
      const dt = Math.min((now - lastTime) / 1000, 0.05);
      lastTime = now;
      if (animState) {{
        const t = Math.min((now - animState.start) / animState.duration, 1);
        const ease = 1 - Math.pow(1 - t, 3);
        camera.position.lerpVectors(animState.fromPos, animState.toPos, ease);
        controls.target.lerpVectors(animState.fromLook, animState.toLook, ease);
        camera.fov = animState.fromFov + (animState.toFov - animState.fromFov) * ease;
        camera.updateProjectionMatrix();
        if (t >= 1) animState = null;
      }}
      updateKeyboardMove(dt);
      controls.update();
      renderer.render(scene, camera);
    }}
    requestAnimationFrame(animate);
  </script>
</body>
</html>
"""


def _join_mesh_list(objs: List[Any], target_name: str) -> Any:
    import bpy

    if not objs:
        return None

    bpy.ops.object.select_all(action="DESELECT")
    for obj in objs:
        world_mat = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = world_mat
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        if len(obj.data.uv_layers) > 0:
            render_uv = next((u for u in obj.data.uv_layers if u.active_render), obj.data.uv_layers[0])
            old_name = render_uv.name
            if old_name != "UVMap":
                existing = obj.data.uv_layers.get("UVMap")
                if existing is not None and existing is not render_uv:
                    existing.name = "__UVMap_Old"
                render_uv.name = "UVMap"
                for mat in obj.data.materials:
                    if mat is not None and mat.use_nodes and mat.node_tree is not None:
                        for node in mat.node_tree.nodes:
                            if node.type == "UVMAP" and getattr(node, "uv_map", "") == old_name:
                                node.uv_map = "UVMap"
            render_uv.active_render = True
        obj.select_set(True)

    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        bpy.ops.object.join()
    joined = bpy.context.view_layer.objects.active
    joined.name = target_name
    joined.data.name = f"{target_name}_Mesh"
    return joined


def _join_collection_meshes(col_name: str, target_name: str, exclude_keywords: Tuple[str, ...]) -> Any:
    import bpy

    col = bpy.data.collections.get(col_name)
    if col is None:
        return None
    objs = [
        obj
        for obj in list(col.objects)
        if obj.type == "MESH"
        and obj.visible_camera
        and not any(k in obj.name for k in exclude_keywords)
    ]
    return _join_mesh_list(objs, target_name)


def _fallback_box_atlas_uv(obj: Any) -> None:
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    uv_layer = bm.loops.layers.uv.get("BakeUV")
    if uv_layer is None:
        uv_layer = bm.loops.layers.uv.new("BakeUV")

    faces = list(bm.faces)
    n = max(len(faces), 1)
    grid = int(math.ceil(math.sqrt(n)))
    cell = 1.0 / grid
    pad = cell * 0.08
    span = cell - pad * 2.0

    for idx, face in enumerate(faces):
        gx = idx % grid
        gy = idx // grid
        u0 = gx * cell + pad
        v0 = gy * cell + pad
        loops = list(face.loops)
        m = len(loops)
        for li, loop in enumerate(loops):
            ang = 2.0 * math.pi * (li / max(m, 1))
            loop[uv_layer].uv = (u0 + (0.5 + 0.45 * math.cos(ang)) * span, v0 + (0.5 + 0.45 * math.sin(ang)) * span)

    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def _create_bake_uv(obj: Any) -> None:
    import bpy

    mesh = obj.data
    orig_uv = mesh.uv_layers.get("UVMap")
    if orig_uv is None:
        orig_uv = next((u for u in mesh.uv_layers if u.name != "BakeUV"), None)
    if "BakeUV" in mesh.uv_layers:
        mesh.uv_layers.remove(mesh.uv_layers["BakeUV"])
    uv = mesh.uv_layers.new(name="BakeUV")
    mesh.uv_layers.active = uv
    if orig_uv is not None:
        orig_uv.active_render = True
    else:
        uv.active_render = True

    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)

    try:
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        window = bpy.context.window
        view_area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None) if window else None
        if view_area is not None:
            region = next((r for r in view_area.regions if r.type == "WINDOW"), None)
            with bpy.context.temp_override(window=window, area=view_area, region=region):
                bpy.ops.uv.smart_project(
                    angle_limit=math.radians(72.0),
                    island_margin=0.001,
                    correct_aspect=True,
                    scale_to_bounds=True,
                )
                try:
                    bpy.ops.uv.pack_islands(margin=0.0018, rotate=True, scale=True)
                except Exception:
                    pass
        else:
            bpy.ops.uv.smart_project(
                angle_limit=math.radians(72.0),
                island_margin=0.001,
                correct_aspect=True,
                scale_to_bounds=True,
            )
            try:
                bpy.ops.uv.pack_islands(margin=0.0018, rotate=True, scale=True)
            except Exception:
                pass
        bpy.ops.object.mode_set(mode="OBJECT")
        print(f"[export_web] 已通过 smart_project + pack_islands 生成紧致 BakeUV: {obj.name}")
    except Exception as exc:
        try:
            if bpy.context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
        print(f"[export_web] smart_project 不可用（{exc}），回退纯 Python 图集 UV: {obj.name}")
        _fallback_box_atlas_uv(obj)


def _bake_object_combined(scene: Any, obj: Any, out_jpg: Path, resolution: int, samples: int) -> None:
    import bpy

    img = bpy.data.images.new(
        name=f"Bake_{obj.name}",
        width=resolution,
        height=resolution,
        alpha=False,
        float_buffer=True,
    )

    temp_nodes = []
    seen_mats = set()
    for slot in obj.material_slots:
        mat = slot.material
        if mat is None or mat.name in seen_mats or not mat.use_nodes:
            continue
        seen_mats.add(mat.name)
        nodes = mat.node_tree.nodes
        for n in nodes:
            n.select = False
        tex_node = nodes.new(type="ShaderNodeTexImage")
        tex_node.name = "__BAKE_TARGET__"
        tex_node.image = img
        tex_node.select = True
        nodes.active = tex_node
        temp_nodes.append((nodes, tex_node))

    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)

    scene.cycles.samples = samples
    scene.render.bake.margin = 4
    scene.render.bake.use_clear = True
    scene.render.bake.use_pass_direct = True
    scene.render.bake.use_pass_indirect = True
    scene.render.bake.use_pass_color = True

    t0 = time.time()
    print(f"[export_web] 开始烘焙 {obj.name} ({resolution}px, {samples} spp)...")
    bpy.ops.object.bake(type="COMBINED", margin=4, use_clear=True)
    print(f"[export_web] 烘焙完成 {obj.name} | 耗时={time.time() - t0:.2f}s")

    orig_fmt = scene.render.image_settings.file_format
    orig_qual = scene.render.image_settings.quality
    scene.render.image_settings.file_format = "JPEG"
    scene.render.image_settings.quality = 90
    img.save_render(str(out_jpg), scene=scene)
    scene.render.image_settings.file_format = orig_fmt
    scene.render.image_settings.quality = orig_qual

    for nodes, tex_node in temp_nodes:
        nodes.remove(tex_node)
    bpy.data.images.remove(img)


def _apply_unlit_baked_material(
    obj: Any,
    jpg_path: Path,
    mat_name: str,
    backface_culling: bool = False,
) -> None:
    import bpy

    mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    if backface_culling:
        mat.use_backface_culling = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    out = nodes.new(type="ShaderNodeOutputMaterial")
    bg = nodes.new(type="ShaderNodeBackground")
    tex = nodes.new(type="ShaderNodeTexImage")
    img = bpy.data.images.load(str(jpg_path), check_existing=False)
    try:
        img.colorspace_settings.name = "sRGB"
    except Exception:
        pass
    tex.image = img
    links.new(tex.outputs["Color"], bg.inputs["Color"])
    links.new(bg.outputs["Background"], out.inputs["Surface"])

    obj.data.materials.clear()
    obj.data.materials.append(mat)

    mesh = obj.data
    bake_uv = mesh.uv_layers.get("BakeUV")
    if bake_uv is not None:
        for uv_layer in list(mesh.uv_layers):
            if uv_layer.name != "BakeUV":
                mesh.uv_layers.remove(uv_layer)
        bake_uv = mesh.uv_layers.get("BakeUV")
        if bake_uv is not None:
            mesh.uv_layers.active = bake_uv
            bake_uv.active_render = True


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="烘焙 Cycles 光照并导出 GLB + 单文件 WebGL 漫游网页")
    parser.add_argument("--config", default=None, help="自定义 config.json 路径")
    parser.add_argument("--drive-root", default=None, help="覆盖 Google Drive 根目录")
    parser.add_argument("--project", default=None, help="覆盖项目名称（projects/<project>）")
    parser.add_argument("--mode", default=None, help="覆盖渲染预设模式 (preview/final)")
    parser.add_argument("--sync-lighting", action="store_true", help="烘焙前同步刷新 lighting.py")
    parser.add_argument("--allow-cpu", action="store_true", help="无 GPU 时允许回退 CPU 烘焙")
    return parser.parse_args(parse_blender_script_args())


def main() -> None:
    import bpy

    repo_root = ensure_repo_in_sys_path(__file__)
    args = _parse_args()
    config = load_config(args.config, repo_root=repo_root)
    project_name = get_project_name(config, project_override=args.project)
    mode, preset = get_active_preset(config, mode_override=args.mode)
    paths = get_drive_paths(config, drive_root_override=args.drive_root, project_override=project_name)
    world_blend = paths["world_blend"]

    if not world_blend.is_file():
        raise FileNotFoundError(f"未找到项目 '{project_name}' 的工程文件: {world_blend}")

    ensure_dir(paths["web"])
    bpy.ops.wm.open_mainfile(filepath=str(world_blend))
    scene = bpy.context.scene

    if bool(config.get("sync_lighting_on_render_only", False)) or args.sync_lighting:
        setup_lighting(scene)
        print("[export_web] 已同步最新灯光配置")
    setup_cameras(scene, config)

    bake_res = int(preset.get("bake_resolution", 1024))
    bake_samples = int(preset.get("bake_samples", 32))

    device_info = configure_cycles_render(scene, preset, allow_cpu=args.allow_cpu, require_gpu=True)
    print(f"[export_web] project={project_name} | mode={mode} | bake={bake_res}px/{bake_samples}spp | device={device_info['backend']}")

    t_total = time.time()
    arch_col = bpy.data.collections.get("Architecture")
    arch_objs = (
        [
            o for o in list(arch_col.objects)
            if o.type == "MESH" and o.visible_camera and "Shadow_Caster" not in o.name
        ]
        if arch_col is not None
        else []
    )
    ceiling_objs = (
        [
            o for o in list(arch_col.objects)
            if o.type == "MESH" and o.visible_camera and o.name.startswith("Ceiling_") and "Shadow_Caster" in o.name
        ]
        if arch_col is not None
        else []
    )

    props_col = bpy.data.collections.get("Props")
    hero_names = ("Prop_Computer_Desk_Setup", "Prop_Kitchen_Extras", "Prop_Kitchen_Side_Shelf")
    hero_objs = (
        [
            o for o in list(props_col.objects)
            if o.type == "MESH" and o.visible_camera and o.name in hero_names
        ]
        if props_col is not None
        else []
    )
    main_prop_objs = (
        [
            o for o in list(props_col.objects)
            if o.type == "MESH" and o.visible_camera and "Shadow_Caster" not in o.name and o.name not in hero_names
        ]
        if props_col is not None
        else []
    )

    target_specs = [
        (_join_mesh_list(arch_objs, "Courtyard_Architecture_Baked"), bake_res, bake_samples, False),
        (_join_mesh_list(ceiling_objs, "Courtyard_Ceiling_Baked"), min(bake_res, 512), min(bake_samples, 16), True),
        (_join_mesh_list(hero_objs, "Courtyard_Props_Hero_Baked"), bake_res, bake_samples, False),
        (_join_mesh_list(main_prop_objs, "Courtyard_Props_Baked"), bake_res, bake_samples, False),
    ]
    bake_targets = [
        (obj, paths["web"] / f"baked_{obj.name}.jpg", res, spp, cull)
        for obj, res, spp, cull in target_specs
        if obj is not None
    ]
    if not bake_targets:
        raise RuntimeError("未找到可烘焙的 Architecture/Props 网格对象")

    for obj, _, _, _, _ in bake_targets:
        _create_bake_uv(obj)
    for obj, jpg_path, res, spp, _ in bake_targets:
        _bake_object_combined(scene, obj, jpg_path, res, spp)
    for obj, jpg_path, _, _, cull in bake_targets:
        _apply_unlit_baked_material(obj, jpg_path, f"Mat_Unlit_{obj.name}", backface_culling=cull)

    bpy.ops.object.select_all(action="DESELECT")
    for obj, _, _, _, _ in bake_targets:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = bake_targets[0][0]

    scene_glb = paths["scene_glb"]
    bpy.ops.export_scene.gltf(
        filepath=str(scene_glb),
        export_format="GLB",
        use_selection=True,
        export_yup=True,
    )
    if not scene_glb.is_file() or scene_glb.stat().st_size == 0:
        raise RuntimeError(f"导出 GLB 失败或文件为空: {scene_glb}")

    cam_presets = _build_camera_presets_json()
    index_html = paths["viewer_index"]
    index_html.write_text(_render_viewer_html(cam_presets, glb_base64=None), encoding="utf-8")

    glb_b64 = base64.b64encode(scene_glb.read_bytes()).decode("ascii")
    standalone_html = paths["viewer_standalone"]
    standalone_html.write_text(_render_viewer_html(cam_presets, glb_base64=glb_b64), encoding="utf-8")

    for _, jpg_path, _, _, _ in bake_targets:
        try:
            jpg_path.unlink()
        except OSError:
            pass

    elapsed_total = time.time() - t_total
    web_manifest = {
        "project": project_name,
        "mode": mode,
        "bake_resolution": bake_res,
        "bake_samples": bake_samples,
        "elapsed_sec": round(elapsed_total, 2),
        "scene_glb": str(scene_glb),
        "scene_glb_bytes": scene_glb.stat().st_size,
        "viewer_index": str(index_html),
        "viewer_standalone": str(standalone_html),
        "viewer_standalone_bytes": standalone_html.stat().st_size,
        "cameras": cam_presets,
    }
    manifest_path = paths["web_manifest"]
    with manifest_path.open("w", encoding="utf-8") as fh:
        json.dump(web_manifest, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())

    print(
        f"[export_web] 导出完成 | 耗时={elapsed_total:.2f}s | "
        f"GLB={scene_glb.stat().st_size / 1024.0:.1f} KB | "
        f"单文件网页={standalone_html} ({standalone_html.stat().st_size / 1024.0:.1f} KB)"
    )


if __name__ == "__main__":
    main()
