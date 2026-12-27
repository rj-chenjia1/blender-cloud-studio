# blender-cloud-studio (v2.0)

融合 **AHA-3D** 核心工程理念的模块化 **Blender 4.2 LTS** 云端渲染管线：
**GitHub 管代码 + Google Drive 管缓存/资产/成图 + Colab GPU 按需出图（跑完自动断连省算力）+ 本地浏览器 60fps 自由视角 WebGL 漫游**。

## v2.0 核心升级

1. **真实 PBR 贴图缓存（`modules/assets_manager.py`）**：自动从 Poly Haven (CC0) 拉取并缓存 `2k` 真实贴图（灰泥白墙、石材青石、风化旧木、陶土屋瓦）到 Drive `assets/textures/`；使用 BOX 投影按米制无缝贴合，断网时自动回退精调程序化材质。
2. **修复过曝 + 建筑/道具细节升级**：Nishita 物理天空压至 `Strength=0.14` + `AgX - Medium High Contrast` + `exposure=-0.35`；新增西墙木格花窗、青石门墩、封檐木板、汀步石板、墙角翠竹与水缸旧木水瓢。
3. **确定性空间质检（`modules/audit.py`）**：建模后自动检查道具悬空/深陷与穿墙重叠，输出 `builds/contact_report.json`，并快速渲染 `renders/inspection_top.png` 俯视总览图。
4. **Cycles 光照烘焙 + 零 CORS 单文件漫游网页（`export_web.py`）**：将 Cycles 光影烘焙为 `KHR_materials_unlit` 的 `scene.glb`，同时生成：
   - `web/viewer_standalone.html`（内嵌 Base64 GLB，**下载到 Windows 直接双击打开，零 CORS 报错**）；
   - `web/index.html`（外链 `./scene.glb`，适合静态服务器或 GitHub Pages）。

## 目录结构

```text
.
├── .gitignore
├── README.md                  # 操作手册（本文件）
├── config.json                # 全局配置（presets、PBR 缓存、WebGL 导出开关）
├── modules/
│   ├── __init__.py
│   ├── scene_utils.py         # 公共工具、Cycles GPU/OIDN/AgX 配置
│   ├── assets_manager.py      # Poly Haven CC0 贴图原子下载与 Drive 缓存
│   ├── audit.py               # 空间贴地与穿墙自动质检（contact_report.json）
│   ├── materials.py           # 混合材质库（优先真实 PBR，回退程序化）
│   ├── architecture.py        # 建筑结构（院地、L型院墙、花窗、门墩、挑檐、木门）
│   ├── props.py               # 道具（陶土水缸、水瓢、门角陶盆、翠竹、树影遮挡体）
│   └── lighting.py            # Nishita 黄金午后斜阳配置
├── cameras.py                 # 多机位（cam_wide / cam_detail / cam_jar / cam_top）
├── build_scene.py             # 入口 1：缓存 PBR、拼装场景、空间自检、存 world.blend
├── render_views.py            # 入口 2：渲染激活机位与俯视检查图，写 manifest.json
├── export_web.py              # 入口 3：烘焙光照 -> GLB -> 单文件 WebGL 漫游网页
└── colab/
    └── runner.py              # Colab 端到端调度（唯一写 status.txt 与 last_run.log）
```

## 存储与缓存注意事项

- **GitHub 只存代码，Drive 存大文件**：`.gitignore` 已忽略 `*.blend`、`*.png`、`*.jpg`、`*.glb`、`web/` 与日志报告。
- **Colab Drive FUSE 异步刷盘**：每次运行结束后必须执行 `os.sync()` 并等待约 10 秒再 `runtime.unassign()`，否则刚写完的 PNG 或 HTML 可能只写了一半。
- **`world.blend` 默认不打包贴图**（`pack_textures_in_blend: false`）：避免多轮迭代重复拷贝几十 MB；若需拉回本地 Blender 离线打开，可临时改为 `true`。
- **免费 15GB Drive 空间管理**：`bin/blender-4.2.3-linux-x64.tar.xz`（约 330MB）和 `assets/textures/` 会长期复用，不需每次重下；旧版废弃渲染图和不需要的 `.blend` 备份记得定期移出并清空回收站。
- **本地双击看 3D 漫游**：下载 `blender_studio/web/viewer_standalone.html` 直接用浏览器双击打开（支持左键旋转、右键平移、滚轮缩放、`WASD` 漫游、`Q/E` 升降与底部机位切换）。

## 常用运行命令

```bash
# 完整构建 + 渲染 + 导出 WebGL 漫游（preview）
BLENDER_BIN=/content/blender/blender python3 colab/runner.py --mode preview

# 跳过建模，仅更新机位/参数渲染（不重烘 WebGL 可加 --no-export-web）
BLENDER_BIN=/content/blender/blender python3 colab/runner.py --render-only --no-export-web

# 高清终稿 + 2048px 光照烘焙导出
BLENDER_BIN=/content/blender/blender python3 colab/runner.py --mode final
```
