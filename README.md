# blender-cloud-studio (v2.1)

融合 **AHA-3D** 工程理念的模块化 **Blender 4.2 LTS** 多项目云端渲染管线：
**GitHub 分支管代码 + Google Drive 共享缓存与项目隔离 + Colab GPU 按需出图（自动断连省算力）+ 浏览器 60fps 自由视角 WebGL 漫游**。

完整手把手操作手册（拍照片、命名、分支、资产管理、会话管理）见 **[docs/WORKFLOW_GUIDE.md](docs/WORKFLOW_GUIDE.md)**。

## v2.1 核心升级

1. **写实质感精修**：引入 `ShaderNodeAmbientOcclusion` 墙角/接缝脏迹与 `Z` 高度潮湿暗化渐变；彻底替换绿色“抹茶豆腐块”，升级为深冷凿面青石、三段阶梯式门枕墩、中空青石花池、暖灰宣纸窗衬与修长古陶水缸；新增枯叶、碎石与石缝杂草。
2. **多项目隔离 + 旧缓存零重复下载**：共享区 `bin/` 与 `shared_assets/{textures,models}/` 跨项目复用（自动兼容复用 v2.0 `assets/textures/` 旧缓存）；项目产物按 `projects/<project_name>/` 完全隔离。
3. **通用外部模型导入器**：`modules/assets_manager.py` 支持一键导入 `.glb`/`.gltf`/`.obj`/`.fbx` 精细模型。
4. **空间自检 + WebGL 漫游导出**：`contact_report.json` 自动检查悬空/穿墙；`export_web.py` 导出 `viewer_standalone.html`（Base64 内嵌 GLB，有网环境下双击直接 360° 自由漫游）。

## 目录结构

```text
.
├── .gitignore
├── README.md                  # 项目总览
├── config.json                # 项目名、预设、PBR 缓存与 WebGL 开关
├── docs/
│   └── WORKFLOW_GUIDE.md      # 手把手全流程指南（拍照/命名/分支/资产/会话）
├── modules/
│   ├── __init__.py
│   ├── scene_utils.py         # 公共工具、多项目路径解析、Cycles GPU/OIDN/AgX
│   ├── assets_manager.py      # Poly Haven 缓存（兼容旧目录）+ 外部模型导入
│   ├── audit.py               # 确定性空间自检（contact_report.json）
│   ├── materials.py           # PBR 贴图 + AO 脏迹 + Z 潮湿渐变材质库
│   ├── architecture.py        # L型院墙、花窗、三段门墩、挑檐、木门、凿面汀步
│   ├── props.py               # 古陶水缸、木水瓢、中空花池翠竹、枯叶碎石杂草
│   └── lighting.py            # Nishita 黄金午后低斜阳配置
├── cameras.py                 # 多机位（cam_wide / cam_detail / cam_jar / cam_top）
├── build_scene.py             # 入口 1：构建并保存项目 world.blend
├── render_views.py            # 入口 2：渲染激活机位与俯视检查图
├── export_web.py              # 入口 3：Cycles 烘焙 -> GLB -> WebGL 漫游网页
└── colab/
    └── runner.py              # Colab 端到端调度（唯一写项目 status.txt）
```

## 常用运行命令

```bash
# 按 config.json 默认项目完整运行
BLENDER_BIN=/content/blender/blender python3 colab/runner.py --mode preview

# 显式指定项目名与跳过建模
BLENDER_BIN=/content/blender/blender python3 colab/runner.py --project courtyard --render-only
```
