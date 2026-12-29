# blender-cloud-studio V2 工作区契约（步骤 1/3：单品 `object_prop` 最小闭环）

本文档定义 V2 骨架的目录隔离规范、命名铁律、Agent 操作红线以及 Colab 触发单元。旧版 v2.1 管线（`colab/runner.py`、`projects/bunny_figure`、`projects/my_bedroom`）保持原样，不受影响。

## 1. 多项目隔离目录结构

所有 V2 脚本统一支持 `--drive-root`（Colab 默认 `/content/drive/MyDrive/blender_studio`，本地单测传临时路径）：

```text
<drive_root>/
├── 00_shared/
│   ├── tools/
│   │   ├── web_vendor/
│   │   └── models_cache/       # 强制 U2NET_HOME 指向此处，避免重启重复下载
│   ├── hdri/
│   └── assets_lib/
└── projects/
    └── <project_id>/
        ├── project.yaml        # 项目唯一配置入口
        ├── stage_state.json    # 断点续跑状态与连续错误熔断计数
        ├── 01_raw/
        │   ├── photos_multiview/   # mv_front.jpg / mv_back.jpg / ...
        │   └── refs/               # ref_main.jpg
        ├── 02_preprocessed/    # mv_*.png / multiview_grid.jpg / qc_report.json
        ├── 03_generated/
        ├── 04_blender/
        ├── 05_renders_qc/
        ├── 06_delivery/
        └── logs/               # 完整运行日志（控制台只输出精简 JSON 与失败末 30 行）
```

## 2. 命名铁律与操作红线

1. **命名铁律**：项目 ID、目录名与文件名主名仅允许**全小写英文、数字、下划线（`a-z0-9_`）**，扩展名全小写；严禁中文、空格、括号与大写字母。
2. **保护原始素材**：`init_project.py` 与 `LocalScratchpad.sync_out()` 严禁清空或覆盖 `01_raw/`。
3. **保护旧项目**：严禁触碰 `projects/bunny_figure`、`projects/my_bedroom`、`bin/` 与 `shared_assets/`。
4. **读取边界**：Agent 每次仅读取目标项目的 `project.yaml` 与 `stage_state.json`，不盲扫无关项目目录。
5. **熔断停机**：同一错误连续失败 **2 次**时，`stage_state.json` 自动置 `halted_for_human: true`，脚本立即停机回报人工。
6. **模型鉴权边界**：`preprocess_capture.py` 仅允许免 Hugging Face Token 的 `birefnet-general`（失败自动降级 `isnet-general-use`），严禁 `RMBG-2.0`。
7. **步骤 1/3 范围边界**：不包含 3DGS 训练、`room_video` 抽帧、Spark 2.0 或光照烘焙。

## 3. 核心模块清单

- `colab/workspace_utils.py`：命名校验、路径生成、本地高速暂存 `LocalScratchpad`、`stage_state.json` 断点与熔断、子进程日志封装。
- `colab/init_project.py`：`--id <project_id> --type object_prop [--drive-root ...]`，幂等创建目录并写入 `project.yaml`。
- `colab/validators.py`：校验 `project.yaml` 与 `01_raw/` 命名，按规范顺序映射 `mv_*` 视角字典。
- `colab/setup_v2.py`：优先复用 `00_shared/tools/` 缓存的 Blender 5.3 Linux 包（缺失时仅单次下载，失败提示人工上传），安装轻量视觉依赖并强制 `U2NET_HOME`。
- `colab/preprocess_capture.py`：`object_multiview` 精细抠图、轻微去边缘杂色溢出、75% 正方形浅灰底归一化、`multiview_grid.jpg`（宽 ≤ 1920，JPEG 质量 82）与 `qc_report.json`。

## 4. Colab V2 Step 1 直接粘贴执行单元

```python
import os
import subprocess
import time
from pathlib import Path
from google.colab import drive, runtime

BRANCH = "main"
PROJECT_ID = "prop_bunny_v2"
PROJECT_TYPE = "object_prop"
DRIVE_ROOT = Path("/content/drive/MyDrive/blender_studio")
REPO_URL = "https://github.com/rj-chenjia1/blender-cloud-studio.git"
REPO_DIR = Path("/content/blender-cloud-studio")
AUTO_DISCONNECT = True

try:
    drive.mount("/content/drive", force_remount=False)

    if (REPO_DIR / ".git").is_dir():
        subprocess.run(["git", "-C", str(REPO_DIR), "fetch", "origin", BRANCH], check=True)
        subprocess.run(["git", "-C", str(REPO_DIR), "checkout", "-B", BRANCH, f"origin/{BRANCH}"], check=True)
        subprocess.run(["git", "-C", str(REPO_DIR), "reset", "--hard", f"origin/{BRANCH}"], check=True)
    else:
        subprocess.run(["git", "clone", "-b", BRANCH, REPO_URL, str(REPO_DIR)], check=True)

    # 1) 安装轻量视觉依赖并配置 U2NET_HOME（仅预处理可传 --skip-blender）
    subprocess.run([
        "python3", str(REPO_DIR / "colab" / "setup_v2.py"),
        "--drive-root", str(DRIVE_ROOT),
        "--project", PROJECT_ID,
        "--skip-blender",
    ], check=True)

    # 2) 幂等初始化项目（完整保留 01_raw/ 下已上传素材）
    subprocess.run([
        "python3", str(REPO_DIR / "colab" / "init_project.py"),
        "--id", PROJECT_ID,
        "--type", PROJECT_TYPE,
        "--drive-root", str(DRIVE_ROOT),
    ], check=True)

    # 3) 执行多视角精细抠图与归一化预处理
    subprocess.run([
        "python3", str(REPO_DIR / "colab" / "preprocess_capture.py"),
        "--project", PROJECT_ID,
        "--drive-root", str(DRIVE_ROOT),
    ], check=True)
finally:
    if hasattr(os, "sync"):
        os.sync()
    time.sleep(10)
    if AUTO_DISCONNECT:
        runtime.unassign()
```

## 5. 步骤 2/3 新增模块清单（单品质感校准、导出瘦身与硬指标质检）

- `colab/fetch_polyhaven_hdri.py`：附带合规 User-Agent（`blender-cloud-studio/2.4`）从 Poly Haven API 拉取默认影棚 HDRI（`studio_small_09`，2K）缓存至 `00_shared/hdri/`；已缓存直接跳过，拉取失败优雅降级不阻断。
- `colab/blender_prop_pipeline.py`（Blender 5.3 Python，零 `PIL` 依赖）：导入 `03_generated/bunny_raw_v1.glb` 至 `EXPORT_MESH` 集合，按 `target_height_m: 0.23` 缩放、X/Y 居中、底面精准落地至 `Z=0`；纯 `image.pixels` + `numpy` 统计 Roughness（中位数 ≥ 0.45 跳过强压防石膏感）；`QC_ONLY` 隔离创建 `Z=0` Shadow Catcher；锁定 Cycles GPU（OPTIX 自动降级 CUDA，禁用 EEVEE）+ `AgX`；强制 Draco + `WEBP` 导出 `04_blender/prop_final.glb`（>25 MB 仅报告提示，不擅自减面）；渲染 5 机位透明通道并合成中性灰 `#808080` 诊断拼图 `05_renders_qc/render_qc_r1.jpg`（宽 ≤ 1920，JPEG 质量 82）。
- `colab/qc_hard_checks.py`（Blender 5.3 Python，零 `PIL` 依赖）：重新导入 `04_blender/prop_final.glb`，执行底面接地（±2mm）、Shadow Catcher 排除与 5 机位射线首击无遮挡硬红线检查，并基于透明 Alpha 前景掩码输出纯白(>250)/纯黑(<5)曝光软提示至 `04_blender/hard_qc.json`。

## 6. Colab V2 Step 2 直接粘贴执行单元（GPU 运行时）

```python
import os
import subprocess
import time
from pathlib import Path
from google.colab import drive, runtime

BRANCH = "main"
PROJECT_ID = "prop_bunny_v2"
DRIVE_ROOT = Path("/content/drive/MyDrive/blender_studio")
REPO_URL = "https://github.com/rj-chenjia1/blender-cloud-studio.git"
REPO_DIR = Path("/content/blender-cloud-studio")
BLENDER_DIR = Path("/content/blender")
BLENDER_BIN = BLENDER_DIR / "blender"
AUTO_DISCONNECT = True

try:
    drive.mount("/content/drive", force_remount=False)

    if (REPO_DIR / ".git").is_dir():
        subprocess.run(["git", "-C", str(REPO_DIR), "fetch", "origin", BRANCH], check=True)
        subprocess.run(["git", "-C", str(REPO_DIR), "checkout", "-B", BRANCH, f"origin/{BRANCH}"], check=True)
        subprocess.run(["git", "-C", str(REPO_DIR), "reset", "--hard", f"origin/{BRANCH}"], check=True)
    else:
        subprocess.run(["git", "clone", "-b", BRANCH, REPO_URL, str(REPO_DIR)], check=True)

    # 1) 确保 Blender 5.3 就绪（优先复用 00_shared/tools/ 缓存包）
    subprocess.run([
        "python3", str(REPO_DIR / "colab" / "setup_v2.py"),
        "--drive-root", str(DRIVE_ROOT),
        "--blender-dir", str(BLENDER_DIR),
        "--project", PROJECT_ID,
        "--skip-pip",
    ], check=True)

    # 2) 拉取并缓存 Poly Haven 2K 影棚 HDRI（studio_small_09）
    subprocess.run([
        "python3", str(REPO_DIR / "colab" / "fetch_polyhaven_hdri.py"),
        "--project", PROJECT_ID,
        "--drive-root", str(DRIVE_ROOT),
    ], check=True)

    # 3) Blender 5.3 无头标准化、Roughness 校准、Draco+WebP 导出与 5 机位 Cycles QC 渲染
    subprocess.run([
        str(BLENDER_BIN), "--background", "--python-exit-code", "1",
        "--python", str(REPO_DIR / "colab" / "blender_prop_pipeline.py"),
        "--",
        "--project", PROJECT_ID,
        "--drive-root", str(DRIVE_ROOT),
    ], check=True)

    # 4) 客观硬指标质检（接地 ±2mm、排除 Shadow Catcher、5 机位射线无遮挡、前景曝光 WARN）
    subprocess.run([
        str(BLENDER_BIN), "--background", "--python-exit-code", "1",
        "--python", str(REPO_DIR / "colab" / "qc_hard_checks.py"),
        "--",
        "--project", PROJECT_ID,
        "--drive-root", str(DRIVE_ROOT),
    ], check=True)
finally:
    if hasattr(os, "sync"):
        os.sync()
    time.sleep(10)
    if AUTO_DISCONNECT:
        runtime.unassign()
```

## 7. 步骤 3/3 新增模块清单（核显 60fps 离线展台与零依赖启动器）

- `web/viewer_prop_template.html`：统一 WebGL2 单品展台模板（零外网 CDN、零 Spark 2.0/3DGS），标准 Import Map 映射 `./vendor/three/...`，`pixelRatio ≤ 1.5`、`AgX` 色调映射（默认曝光 `1.18` + 滑块）、`HDRLoader` 加载 `studio_small_09_2k.hdr`（失败自动回退 `RoomEnvironment`）、主柔光阴影 + 冷白轮廓补光、`ShadowMaterial({ opacity: 0.28 })` 落地接影、5 机位切换/重置、3 档背景、线框查看与零 RenderTarget 开销 CSS 光学暗角/颗粒层。
- `colab/package_delivery.py`：强校验 `hard_qc.json` PASS 后，于临时目录 `npm install three@0.188.0` 递归追踪全部内部依赖与 `draco/` 缓存至 `00_shared/tools/web_vendor/`（附 `vendor_manifest.json`）；转换并收紧 5 个机位（全身 `×0.58`，面部近景聚焦身高 `76%`）；估算内嵌贴图解码显存写入 `delivery_manifest.json`；生成 `serve.ps1`（UTF-8 BOM，仅监听 `127.0.0.1`，全套 MIME 表）与 `start_viewer.bat`（四级探测，过滤 `Microsoft\WindowsApps` 假壳，终极回退 `serve.ps1`）；完成 `06_delivery/` 全量自校验。

## 8. Colab V2 Step 3 直接粘贴执行单元

```python
import subprocess
from pathlib import Path
from google.colab import drive

BRANCH = "main"
PROJECT_ID = "prop_bunny_v2"
DRIVE_ROOT = Path("/content/drive/MyDrive/blender_studio")
REPO_URL = "https://github.com/rj-chenjia1/blender-cloud-studio.git"
REPO_DIR = Path("/content/blender-cloud-studio")

drive.mount("/content/drive", force_remount=False)
if (REPO_DIR / ".git").is_dir():
    subprocess.run(["git", "-C", str(REPO_DIR), "fetch", "origin", BRANCH], check=True)
    subprocess.run(["git", "-C", str(REPO_DIR), "checkout", "-B", BRANCH, f"origin/{BRANCH}"], check=True)
    subprocess.run(["git", "-C", str(REPO_DIR), "reset", "--hard", f"origin/{BRANCH}"], check=True)
else:
    subprocess.run(["git", "clone", "-b", BRANCH, REPO_URL, str(REPO_DIR)], check=True)

subprocess.run([
    "python3", str(REPO_DIR / "colab" / "package_delivery.py"),
    "--project", PROJECT_ID,
    "--drive-root", str(DRIVE_ROOT),
], check=True)
```

## 9. 加餐：电影级棚拍静帧 Hero Render（Blender 5.3 Cycles）

- `colab/blender_hero_shot.py`：只读载入 `04_blender/prop_final.glb`（绝不修改导出物），严禁 `PIL` 与 EEVEE；搭建 Poly Haven `black_walnut_veneer_01` 2K 深胡桃木微倒角桌面（失败自动回退程序化木纹）+ 平滑弧形暗暖灰/暗蓝背景幕；离线 Cycles 内存中重塑 `Material_0` 质感（`MapRange[0.60..0.76 -> 0.38..0.78]` + `Coat Weight: 0.18 / Roughness: 0.35` + `Subsurface Weight: 0.04 / Scale: 0.004m`）；三点戏剧光（HDRI `0.28` 底光 + 暖白窄角主光 `2.8W` + 冷白/微青高轮廓 Rim 光 `7.5W` + 眉眼低位弱补光 `0.45W`）；`85mm` `f/2.4`（锁焦眉眼 `(0, -0.016, 0.181)`）、`1440×1800`、`AgX - Medium High Contrast`、Blender 5.3 新合成器节点树（`Fog Glow` + 轻微冷暗暖亮色平衡 + 极弱暗角）。

## 10. Colab GPU 手动复跑 Hero Render 单元（128 spp，约 15 秒）

```python
import os
import subprocess
import time
from pathlib import Path
from google.colab import drive, runtime

BRANCH = "main"
PROJECT_ID = "prop_bunny_v2"
DRIVE_ROOT = Path("/content/drive/MyDrive/blender_studio")
REPO_URL = "https://github.com/rj-chenjia1/blender-cloud-studio.git"
REPO_DIR = Path("/content/blender-cloud-studio")
BLENDER_DIR = Path("/content/blender")
BLENDER_BIN = BLENDER_DIR / "blender"
AUTO_DISCONNECT = False

try:
    drive.mount("/content/drive", force_remount=False)
    if (REPO_DIR / ".git").is_dir():
        subprocess.run(["git", "-C", str(REPO_DIR), "fetch", "origin", BRANCH], check=True)
        subprocess.run(["git", "-C", str(REPO_DIR), "checkout", "-B", BRANCH, f"origin/{BRANCH}"], check=True)
        subprocess.run(["git", "-C", str(REPO_DIR), "reset", "--hard", f"origin/{BRANCH}"], check=True)
    else:
        subprocess.run(["git", "clone", "-b", BRANCH, REPO_URL, str(REPO_DIR)], check=True)

    subprocess.run([
        "python3", str(REPO_DIR / "colab" / "setup_v2.py"),
        "--drive-root", str(DRIVE_ROOT),
        "--blender-dir", str(BLENDER_DIR),
        "--project", PROJECT_ID,
        "--skip-pip",
    ], check=True)

    subprocess.run([
        str(BLENDER_BIN), "--background", "--python-exit-code", "1",
        "--python", str(REPO_DIR / "colab" / "blender_hero_shot.py"),
        "--",
        "--project", PROJECT_ID,
        "--drive-root", str(DRIVE_ROOT),
        "--res-x", "1440",
        "--res-y", "1800",
        "--samples", "128",
        "--out-name", "hero_shot_r1.png",
    ], check=True)
finally:
    if hasattr(os, "sync"):
        os.sync()
    time.sleep(10)
    if AUTO_DISCONNECT:
        runtime.unassign()
```
