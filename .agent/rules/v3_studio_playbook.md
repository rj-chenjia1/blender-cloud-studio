---
trigger: always_on
description: V3 路线 A（Blender 5.3 Cycles 离线物理精修 + 实景导演台）人话口令与红线规则
---

# V3 Studio Playbook Rules

当用户使用以下人话口令时，严格按 `docs/STUDIO_PLAYBOOK.md` 与 `colab/v3_*.py` / `colab/v3_*.yaml` 执行，无需重新发明脚本：

1. **「把 `prop_xxx` 放进 `<实景预设名>` 拍一套」**（默认首套实景预设：`sunlit_walnut_desk`）
   - 优先检测 `03_generated/bunny_parts_v1.glb`（无 UV 或无贴图自动回退只读 `04_blender/prop_final.glb`）。
   - 使用 `colab/v3_scene_builder.py --project <prop_xxx> --preset <实景预设名> --allow-cpu --draft` 在当前容器跑草图排雷（`640px`, `24 spp` + OIDN），校验高光 `>250` 占比 `< 2.0%`，输出 `05_renders_qc/v3_draft_preview.jpg` 后停机等待人工验收；验收后指引用户使用 `colab/V3_Realistic_Render.ipynb` 在 Colab GPU 精渲成片。

2. **「照着这张 X 参考图新建一套实景预设并试渲」**
   - 解析参考图的色调、主光角度/软硬、投影肌理、桌面/墙面材质、配角道具与焦段景深，按 `a-z0-9_` 命名写入 `colab/v3_scene_presets.yaml`，不修改已有预设；随后跑 `--allow-cpu --draft` 试渲等待验收。

3. **大白话微调口令 → 直接修改 YAML 字段重出草图**
   - 「窗光再斜一点」→ `v3_scene_presets.yaml`: `lighting.sun.elevation_deg` / `azimuth_deg` / `temperature_k`
   - 「雾气减半」→ `v3_scene_presets.yaml`: `atmosphere.volume_density`
   - 「发环再透亮些」→ `v3_material_library.yaml`: `materials.amber_resin.transmission_weight` / `roughness` / `albedo_value_scale`
   - 「皮肤压暗一点」→ `v3_material_library.yaml`: `materials.skin_sss.albedo_value_scale`（严控 `subsurface_scale: 0.0025`）
   - 「眼神光更亮」→ `v3_material_library.yaml`: `materials.eye_gloss.coat_weight` / `coat_roughness`
   - 「卫衣更哑光」→ `v3_material_library.yaml`: `materials.fabric_matte.diffuse_roughness` / `roughness` / `specular_ior_level` / `sheen_weight` / `micro_bump_strength`
   - 「头发去塑料感」→ `v3_material_library.yaml`: `materials.pink_hair.coat_weight: 0.0` / `anisotropic` / `strand_bump_strength` / `albedo_strand_mix`
   - 「出展示视频 / 导 `.blend`」→ `v3_scene_builder.py` 加 `--video`（`--video-mode cinematic_arc|turntable_360`）与 `--save-blend`（或 `V3_Realistic_Render.ipynb` 表单开关）

4. **硬红线**
   - 严禁修改 `04_blender/prop_final.glb`、`06_delivery/`、`01_raw/`、`02_preprocessed/`、`03_generated/*` 及旧项目。
   - Blender Python 脚本严禁 `import PIL`，强制 `CYCLES`（禁用 EEVEE），`max_bounces >= 8`、`transmission_bounces >= 8`。
   - 同一错误连续失败 2 次必须立刻停机回报人工。
