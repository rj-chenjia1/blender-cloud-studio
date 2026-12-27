# blender-cloud-studio

模块化 **Blender 4.2 LTS** 云端程序化渲染工程架构：**GitHub 管代码 + Google Drive 管资产与成图 + Colab GPU 按需无头渲染（跑完自动断连省算力）**。

## 目录结构

```text
.
├── .gitignore
├── README.md                  # 操作手册（本文件）
├── config.json                # 全局配置（presets 预设、Drive 路径、机位开关）
├── modules/
│   ├── __init__.py
│   ├── scene_utils.py         # 公共工具（sys.path、配置、空场景重置、Cycles GPU/OIDN/AgX）
│   ├── materials.py           # Blender 4.2 程序化材质库（白墙、青石、旧木、黛瓦、陶土等）
│   ├── architecture.py        # 建筑结构（青石院地、L型院墙与门洞、黛瓦挑檐、双扇旧木门）
│   ├── props.py               # 道具摆件（陶土水缸、门角陶盆、仅投射阴影的树影遮挡体）
│   └── lighting.py            # Nishita 物理天空与午后斜阳
├── cameras.py                 # 多机位模块（cam_wide 全景 + cam_detail 门角特写，幂等重建）
├── build_scene.py             # 入口 1：建模/赋材质/布光/布机位并保存 world.blend
├── render_views.py            # 入口 2：加载 world.blend、按需同步机位/灯光并渲染出图
└── colab/
    └── runner.py              # Colab 端到端调度（唯一写 status.txt 与 logs/last_run.log）
```

## 统一世界坐标系（单位：米，地面 `Z = 0`）

| 元素 | 位置 / 范围 | 说明 |
| --- | --- | --- |
| 青石板院地 `Courtyard_Ground` | `X ∈ [-4.5, 8.5]`, `Y ∈ [-4.5, 8.5]`, `Z ∈ [-0.12, 0.0]` | `bluestone` 程序化错缝砖格 |
| 北墙（三段实体门洞） | `X ∈ [-3.16, 5.2]`, `Y ∈ [2.84, 3.16]`, `Z ∈ [0.0, 3.2]` | 门洞开口 `X ∈ [0.4, 2.0]`, `Z ∈ [0.0, 2.35]` |
| 西墙 | `X ∈ [-3.16, -2.84]`, `Y ∈ [-3.2, 2.84]`, `Z ∈ [0.0, 3.2]` | 与北墙直角无缝衔接 |
| 旧木门 `Old_Wood_Door` | 门洞内 `Y = 2.94`，左扇闭合、右扇微开 `16°` | 含青石台阶、木门框、古铜门环及门后暗背板 |
| 陶土水缸 `Terracotta_Water_Jar` | `(-1.35, 2.15, 0.0)`，顶高 `0.72m` | 垫 3 块青石，内有平静水面 |
| 门角小陶盆 `Corner_Terracotta_Pot` | `(0.02, 2.48, 0.0)`，顶高 `0.275m` | 丰富特写机位门角细节 |
| 树影遮挡体 `Tree_Shadow_Caster` | `X ∈ [1.4, 4.2]`, `Y ∈ [-0.8, 1.2]`, `Z ∈ [3.2, 5.4]` | `visible_camera = False`，仅投射斑驳阴影 |
| 全景机位 `cam_wide` | 位置 `(3.4, -2.6, 1.55)` → 目标 `(-0.35, 2.30, 1.35)` | `32mm` 镜头，纳入院墙、水缸、木门与地面树影 |
| 特写机位 `cam_detail` | 位置 `(-0.35, 0.75, 1.15)` → 目标 `(0.95, 2.75, 1.05)` | `50mm` 镜头，开启 `f/4.0` 景深聚焦门角 |

## `config.json` 参数说明

- `drive_root`：Google Drive 挂载后的工程根目录（默认 `/content/drive/MyDrive/blender_studio`）。
- `mode`：当前激活预设（`preview` 为 `1280x720 / 64 spp`，`final` 为 `1920x1080 / 256 spp`）。
- `active_cameras`：本次渲染的相机名称列表（默认 `["cam_wide", "cam_detail"]`）。
- `sync_cameras_on_render_only`：`--render-only` 时是否热更新 `cameras.py`（默认 `true`，改机位无需重跑建模）。
- `sync_lighting_on_render_only`：`--render-only` 时是否热更新 `modules/lighting.py`（默认 `false`）。

## 常用运行命令（Colab 省算力模式）

1. **完整建模 + 渲染（首次或改动结构/材质时）**
   ```bash
   BLENDER_BIN=/content/blender/blender python colab/runner.py --mode preview
   ```
2. **仅换机位/参数渲染（跳过建模）**
   ```bash
   BLENDER_BIN=/content/blender/blender python colab/runner.py --render-only --mode preview
   ```
3. **同步调灯光并输出成片**
   ```bash
   BLENDER_BIN=/content/blender/blender python colab/runner.py --render-only --sync-lighting --mode final
   ```

> 省算力提示：在 Colab 中仅选择 **T4 GPU**，并在运行块末尾保留 `runtime.unassign()`，出图刷盘后自动断开并释放实例，避免挂机空转消耗计算单元。

## Google Drive 产出目录

首次运行时会自动补建以下目录：
- `blender_studio/assets/`：外部资产缓存
- `blender_studio/bin/`：Blender 4.2.3 Linux 安装包缓存（避免每次重下）
- `blender_studio/builds/world.blend`：场景工程文件
- `blender_studio/renders/preview_<cam>.png` 与 `manifest.json`：成图与渲染清单
- `blender_studio/logs/last_run.log`：最近一次运行完整日志
- `blender_studio/status.txt`：`RENDERING` / `DONE` / `ERROR` 状态回写
