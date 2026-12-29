# blender-cloud-studio V3 人话口令工作手册（STUDIO_PLAYBOOK）

本手册固化 **V3 路线 A（离线 Cycles 物理分材质精修 + 实景导演台）** 的零提示词人话口令与参数映射规则，与网页端交付（`04_blender/prop_final.glb`、`06_delivery/`）完全解耦。

---

## 一、三大高频人话口令

| 你说的人话口令 | 系统自动执行的标准动作 |
| :--- | :--- |
| **「把 `prop_xxx` 放进 `<实景预设名>` 拍一套」** | 1. 优先检测 `projects/<prop_xxx>/03_generated/bunny_parts_v1.glb`（若有 UV+贴图走 Path A 按拆件绑材质，否则回退只读 `04_blender/prop_final.glb` 走 Path B 线性 HSV+3D 高度遮罩）。<br>2. 应用 `colab/v3_material_library.yaml` 物理分材质。<br>3. 载入 `colab/v3_scene_presets.yaml` 中的 `<实景预设名>`（自动拉取并缓存 Poly Haven PBR 与 3D 道具，失败优雅降级程序化）。<br>4. 在容器内先用 `--allow-cpu --draft`（`640px`, `24 spp` + OIDN）试跑双机位，校验高光 `>250` 占比 `< 2%`，产出 `05_renders_qc/v3_draft_preview.jpg` 等人工验收。<br>5. 验收通过后用 `colab/V3_Realistic_Render.ipynb` 在 Colab GPU 一键精渲成片。 |
| **「照着这张 X 参考图新建一套实景预设并试渲」** | 1. 解析参考图的色温冷暖、主光方向/软硬、投影肌理（如百叶窗/树影/窗框）、桌面与背景材质、前景/背景配角道具及景深焦段。<br>2. 按 `a-z0-9_` 命名铁律在 `colab/v3_scene_presets.yaml` 新增预设条目（不破坏既有预设）。<br>3. 运行 `--allow-cpu --draft` 试渲 `v3_draft_preview.jpg` 并汇报高光占比等待验收。 |
| **大白话微调口令（见下表）** | 直接修改对应 YAML 字段，重新运行 `--allow-cpu --draft` 复核草图；**严禁擅自改动 `prop_final.glb` 或 `06_delivery/`**。 |

---

## 二、大白话微调 → YAML 参数精准映射表

| 大白话口令 | 目标配置文件 | 对应字段与调整方向 |
| :--- | :--- | :--- |
| 「窗光再斜一点」 / 「阳光更低更暖」 | `colab/v3_scene_presets.yaml` | `lighting.sun.elevation_deg`（↓ 如 `24 -> 18`）、`lighting.sun.azimuth_deg`（调整斜向角度）、`lighting.sun.temperature_k`（↓ 更暖如 `4800 -> 4300`） |
| 「条纹更锐利 / 更柔和」 | `colab/v3_scene_presets.yaml` | `lighting.sun.angle_deg`（↓ 更锐利如 `1.6 -> 1.0`，↑ 更柔和如 `2.5`）；`blinds.slat_tilt_deg` 与 `blinds.slat_pitch_m` |
| 「雾气减半」 / 「不要光束雾气」 | `colab/v3_scene_presets.yaml` | `atmosphere.volume_density`（减半如 `0.0055 -> 0.0028`），或 `atmosphere.enabled: false` |
| 「发环再透亮些」 / 「琥珀色再深一点」 | `colab/v3_material_library.yaml` | `materials.amber_resin.transmission_weight`（↑）、`roughness`（↓ 如 `0.10 -> 0.06`）、`albedo_value_scale`（↓ 更深沉）或 `albedo_saturation_scale`（↑ 更浓郁） |
| 「皮肤压暗一点」 / 「皮肤太蜡像了」 | `colab/v3_material_library.yaml` | `materials.skin_sss.albedo_value_scale`（↓ 如 `0.94 -> 0.88`）、`subsurface_weight`（↓）；**严禁将 `subsurface_scale` 调回 0.05，必须保持 `0.0025` 左右匹配 23cm 尺度** |
| 「眼神光再水润一点」 | `colab/v3_material_library.yaml` | `materials.eye_gloss.coat_weight`（↑ 如 `0.95`）、`coat_roughness`（↓ 如 `0.03`） |
| 「卫衣更哑光」 / 「织物颗粒强一点」 | `colab/v3_material_library.yaml` | `materials.fabric_matte.diffuse_roughness`（↑）、`roughness`（↑ `0.86–0.96`）、`specular_ior_level`（↓ `0.10–0.16`）、`sheen_weight`（↑ `0.65–0.80`）、`micro_bump_strength`（↑ 如 `0.28 -> 0.35`） |
| 「头发去塑料感」 / 「发丝更明显」 | `colab/v3_material_library.yaml` | `materials.pink_hair.coat_weight: 0.0`、`anisotropic`（↑ `0.62–0.78`）、`strand_bump_strength`（↑ 如 `0.24 -> 0.32`）、`albedo_strand_mix`（↑） |
| 「整体太亮 / 高光爆了」 | `colab/v3_scene_presets.yaml` | `render.exposure`（↓ 如 `-0.15 -> -0.35`）或 `lighting.sun.energy`（↓） |
| 「背景虚化更强」 | `colab/v3_scene_presets.yaml` | `cameras.hero.fstop` / `cameras.macro.fstop`（↓ 如 `2.0 -> 1.6`） |
| 「道具太抢镜 / 往后挪一点」 | `colab/v3_scene_presets.yaml` | 调整 `props.potted_plant.location` / `props.book_set.location` / `props.glass_tumbler.location` 的 X/Y 坐标 |

---

## 三、双模交付与三种预览方式

1. **云端容器快速排雷（CPU Draft）**：
   ```bash
   blender --background --factory-startup \
     --python colab/v3_scene_builder.py -- \
     --project prop_bunny_v2 \
     --drive-root /content/drive/MyDrive/blender_studio \
     --preset sunlit_walnut_desk \
     --allow-cpu --draft --video --save-blend
   ```
   - 产物：`05_renders_qc/v3_draft_preview.jpg`（2 合 1 拼图）、`v3_draft_video.mp4`、`v3_scene_<预设名>.blend` 与 `v3_render_meta.json`。
   - 硬门禁：双机位纯白过曝（`>250`）像素占比均 `< 2.0%`。

2. **Colab GPU 一键出大片 + 展示视频 + `.blend`（OPTIX/CUDA）**：
   - 打开 `colab/V3_Realistic_Render.ipynb`，选择 GPU 运行时（T4/L4/A100），选好 `RENDER_MODE`（`stills` / `video` / `stills+video`）、`VIDEO_MODE`（`cinematic_arc` / `turntable_360`）、`SAVE_BLEND` 后点击唯一运行按钮一键跑完（或顶部 **▷ 全部运行**）。
   - 产物：`05_renders_qc/hero_scene_v3.png`（`1440×1800`）、`macro_lookdev_v3.png`（`1440×1440`）、`showcase_v3.mp4`（`1080×1350`, H.264 MP4）、`v3_scene_<预设名>.blend`（打包全部贴图）。

3. **本地可交互 3D 预览（像 Blender 一样自由拖转）**：
   - **完整电影级质感**：从 `05_renders_qc/` 下载 `v3_scene_<预设名>.blend`，用免费 Blender 5.3 打开，右上角切至 `Rendered` 视图即可鼠标 360° 实时旋转与调光。
   - **零安装极速预览**：从 `06_delivery/` 下载整包，双击 `start_viewer.bat` 即可浏览器核显 60fps 旋转查看（光栅化实时画质）。

---

## 四、不可违背的红线

- **资产隔离**：严禁修改 `01_raw/`、`02_preprocessed/`、`03_generated/*`、`04_blender/prop_final.glb`、`06_delivery/` 及历史项目（`bunny_figure/`、`my_bedroom/`）。
- **命名铁律**：项目 ID、预设名与新增文件名一律全小写英文、数字、下划线（`a-z0-9_`），严禁中文、空格、括号。
- **渲染约束**：Blender Python 脚本严禁 `import PIL`；强制 `CYCLES`（禁用 EEVEE）；`max_bounces >= 8` 且 `transmission_bounces >= 8`；`skin_sss.subsurface_scale` 严控 `0.0025m` 级别；视频使用 Blender 内置 FFMPEG H.264 编码。
- **熔断机制**：同一错误连续失败 2 次必须立刻停机回报人工。
