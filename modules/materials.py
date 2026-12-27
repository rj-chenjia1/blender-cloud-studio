"""手办摄影棚材质模块（bunny_figure，Blender 4.2 LTS 兼容）。

- 无缝柔光棚拍背景布（带轻微织物颗粒与墙角 AO 暗影，拒绝纯色塑料感）；
- 哑光微反光展台圆盘与柔光亚克力饰边；
- 提供 PVC 手办材质精修函数，保留 Hunyuan3D 2K Base Color 贴图并赋予自然半哑光 PVC 漆面光泽。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from modules.scene_utils import set_bsdf_input


def _reset_material(name: str) -> Tuple[Any, Any, Any, Any, Any]:
    import bpy

    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name=name)
    mat.use_nodes = True
    tree = mat.node_tree
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    output = nodes.new(type="ShaderNodeOutputMaterial")
    output.location = (640, 0)
    bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    bsdf.location = (300, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat, nodes, links, bsdf, output


def _get_rgba_sockets(mix_node: Any) -> Tuple[Any, Any, Any]:
    in_rgba = [s for s in mix_node.inputs if s.type == "RGBA"]
    out_rgba = next(s for s in mix_node.outputs if s.type == "RGBA")
    return in_rgba[0], in_rgba[1], out_rgba


def _create_studio_matte(
    name: str,
    base_rgba: Tuple[float, float, float, float],
    roughness: float = 0.72,
    noise_scale: float = 45.0,
    bump_strength: float = 0.03,
    ao_factor: float = 0.35,
    coat_weight: float = 0.0,
) -> Any:
    mat, nodes, links, bsdf, _ = _reset_material(name)

    tex_coord = nodes.new(type="ShaderNodeTexCoord")
    tex_coord.location = (-780, -120)

    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.location = (-520, -120)
    noise.inputs["Scale"].default_value = noise_scale
    noise.inputs["Detail"].default_value = 5.0
    noise.inputs["Roughness"].default_value = 0.55
    links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])

    rgb = nodes.new(type="ShaderNodeRGB")
    rgb.location = (-520, 220)
    rgb.outputs[0].default_value = base_rgba

    ao = nodes.new(type="ShaderNodeAmbientOcclusion")
    ao.location = (-520, 420)
    ao.samples = 16
    ao.inputs["Distance"].default_value = 0.14
    links.new(rgb.outputs[0], ao.inputs["Color"])

    mix_ao = nodes.new(type="ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.location = (-160, 240)
    mix_ao.inputs["Factor"].default_value = ao_factor
    a_sock, b_sock, out_sock = _get_rgba_sockets(mix_ao)
    links.new(rgb.outputs[0], a_sock)
    links.new(ao.outputs["Color"], b_sock)
    links.new(out_sock, bsdf.inputs["Base Color"])

    if bump_strength > 0.0:
        bump = nodes.new(type="ShaderNodeBump")
        bump.location = (-120, -160)
        bump.inputs["Strength"].default_value = bump_strength
        bump.inputs["Distance"].default_value = 0.002
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    set_bsdf_input(bsdf, "Roughness", roughness)
    set_bsdf_input(bsdf, "Specular IOR Level", 0.35)
    if coat_weight > 0.0:
        set_bsdf_input(bsdf, "Coat Weight", coat_weight)
        set_bsdf_input(bsdf, "Coat Roughness", 0.12)
    return mat


def enhance_imported_pvc_materials(objs: list) -> None:
    """保留 Hunyuan3D 导入的 2K 贴图并微调 PVC 半哑光皮肤/漆面粗糙度与柔润清漆。"""
    seen = set()
    for obj in objs:
        if obj.type != "MESH" or obj.data is None:
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or mat.name in seen or not mat.use_nodes:
                continue
            seen.add(mat.name)
            for node in mat.node_tree.nodes:
                if node.type == "BSDF_PRINCIPLED":
                    # 仅在未连 Roughness 贴图时赋予真实 PVC 手办半哑光质感
                    r_in = node.inputs.get("Roughness")
                    if r_in is not None and not r_in.is_linked:
                        r_in.default_value = 0.38
                    m_in = node.inputs.get("Metallic")
                    if m_in is not None and not m_in.is_linked:
                        m_in.default_value = 0.0
                    set_bsdf_input(node, "Specular IOR Level", 0.45)
                    set_bsdf_input(node, "Coat Weight", 0.10)
                    set_bsdf_input(node, "Coat Roughness", 0.18)


def build_material_library(pbr_cache: Optional[Dict[str, Dict[str, Path]]] = None) -> Dict[str, Any]:
    """构建手办棚拍材质库。"""
    _ = pbr_cache
    mats: Dict[str, Any] = {
        "studio_cyclorama": _create_studio_matte(
            "studio_cyclorama",
            (0.66, 0.65, 0.64, 1.0),
            roughness=0.82,
            noise_scale=30.0,
            bump_strength=0.015,
            ao_factor=0.32,
        ),
        "turntable_plinth": _create_studio_matte(
            "turntable_plinth",
            (0.84, 0.83, 0.82, 1.0),
            roughness=0.28,
            noise_scale=60.0,
            bump_strength=0.008,
            ao_factor=0.28,
            coat_weight=0.22,
        ),
        "turntable_rim": _create_studio_matte(
            "turntable_rim",
            (0.88, 0.56, 0.66, 1.0),
            roughness=0.22,
            noise_scale=80.0,
            bump_strength=0.0,
            ao_factor=0.20,
            coat_weight=0.35,
        ),
        "fallback_pvc_pink": _create_studio_matte(
            "fallback_pvc_pink",
            (0.90, 0.62, 0.72, 1.0),
            roughness=0.36,
            noise_scale=40.0,
            bump_strength=0.01,
            ao_factor=0.25,
            coat_weight=0.12,
        ),
    }
    print(f"[materials] bunny_figure 棚拍材质库就绪（材质={len(mats)}）")
    return mats
