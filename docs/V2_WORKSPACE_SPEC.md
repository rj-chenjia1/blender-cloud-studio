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
