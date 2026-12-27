# 多项目 3D 建模与云端渲染全流程操作手册

本手册覆盖：**拍照片/视频 → 文件命名 → Git 分支 → Drive 资产管理 → Antigravity 会话管理** 五个核心环节。

---

## 一、拍照片 / 视频规范（复刻真实房间或物体）

1. **横屏 16:9 + 关滤镜 + 固定曝光/白平衡**：手机长按屏幕锁定 AE/AF，关闭美颜、人像虚化和超广角畸变（尽量用 1x 主摄）。
2. **光照均匀柔和**：优先白天拉窗帘或阴天自然光，避免强逆光、死黑角落或频繁开关灯导致色温跳变。
3. **重覆盖与高重叠**：
   - **室内房间**：站在房间四角分别拍全景 + 顺时针绕墙平移拍一圈（相邻照片重叠 **60% 以上**）+ 每件关键家具补拍正面/斜侧/细节特写 + 拍一张地面材质与墙面材质正视图。
   - **单个物品**：中高度环绕一圈拍 16–24 张 + 俯视斜 45° 一圈。
   - **拍视频**：慢速匀速横移（避免快速甩头造成运动模糊），30–60 秒即可。
4. **必记尺寸参照（极其关键）**：顺手拿卷尺量 2–3 个真实尺寸写入 `inputs/measurements.txt`，例如：
   - 房间长 / 宽 / 层高（米）
   - 门洞宽与高、窗台高度
   - 主体桌子或柜子的宽 × 深 × 高

---

## 二、文件与照片命名规范

**总原则**：全英文小写、数字、下划线 `_` 或连字符 `-`；**禁止中文、空格和特殊符号**；统一放在 Drive 对应项目的 `projects/<project_name>/inputs/` 下。

| 文件类型 | 命名模板 | 示例 |
| --- | --- | --- |
| 实拍全景照 | `room_overview_<序号>.jpg` | `room_overview_01.jpg` |
| 环绕照片 | `orbit_<方向或序号>.jpg` | `orbit_n_01.jpg`, `orbit_02.jpg` |
| 局部特写/材质照 | `detail_<物体>_<序号>.jpg` | `detail_desk_01.jpg`, `tex_floor_01.jpg` |
| 实拍漫游视频 | `scan_<项目简称>.mp4` | `scan_my_bedroom.mp4` |
| 实测尺寸说明 | `measurements.txt` | `measurements.txt` |
| 外部精细模型 | `<类别>_<名称>.glb` | `chair_oak_modern.glb` |

---

## 三、多建模需求下的 Git 分支规范

把 `main` 当作**纯净的管线底座模板**，每个新项目单独开一个分支：

- `main`：通用底座 + 默认 `courtyard` 示例（只放通用优化和修复）
- `scene/my_bedroom`：你的卧室复刻项目
- `scene/desk_setup`：书桌静帧渲染项目
- `scene/product_mug`：产品展示项目

**新建一个项目只需 2 步：**
1. 告诉 AI：“从 `main` 切一个新分支 `scene/my_bedroom`，把 `config.json` 里的 `project_name` 改成 `my_bedroom`”；
2. 在 Colab 启动块顶部的 `BRANCH` 改成 `"scene/my_bedroom"`、`PROJECT_NAME` 改成 `"my_bedroom"` 即可隔离运行。

> 不同分支互相独立，切分支时只需改 `BRANCH`，不需要重复建 GitHub 仓库或重装 Blender。

---

## 四、Google Drive 文件资产管理规范

所有项目共用一套环境缓存，但各自产出完全隔离：

```text
blender_studio/
├── bin/                                # 【全局共享】Blender 4.2.3 安装包缓存（勿删）
├── shared_assets/                      # 【全局共享】跨项目复用
│   ├── textures/                       # Poly Haven 2K PBR 贴图缓存（白墙/青石/旧木/黛瓦等）
│   └── models/                         # 常用通用 .glb/.obj 资产（绿植、椅子、灯具等）
└── projects/                           # 【项目隔离】每个分支/项目一个独立文件夹
    ├── courtyard/                      # 默认中式小院示例
    │   ├── inputs/                     # 实拍参考图/视频/measurements.txt（手动上传至此）
    │   ├── assets/                     # 仅本项目用到的特殊贴图或模型
    │   ├── builds/                     # world.blend + contact_report.json
    │   ├── renders/                    # preview_*.png + inspection_top.png + manifest.json
    │   ├── web/                        # viewer_standalone.html + index.html + scene.glb
    │   ├── logs/                       # last_run.log
    │   └── status.txt                  # RENDERING / DONE / ERROR
    └── my_bedroom/                     # 你的下一个项目（结构完全相同）
```

**容量与防踩坑提示：**
- 保留 `bin/` 与 `shared_assets/`，换项目不用重下几百 MB 文件。
- 废弃的旧渲染大图或不再用的项目文件夹定期删除并**清空云盘回收站**，才能释放 15GB 免费空间。
- Colab 末尾保留 `os.sync()` + `time.sleep(10)` + `runtime.unassign()`，防止异步刷盘丢失且省计算单元。

---

## 五、Antigravity 会话管理规范

1. **正确打开工作区**：以后做 3D 建模时，直接用 Antigravity **打开独立目录 `D:\blender-cloud-studio`**（不要混在 `D:\AI deal` 等其他项目里）。
2. **一个项目一个会话**：
   - `scene/courtyard` 专用一个会话；
   - 新开 `scene/my_bedroom` 时，直接开一个**全新的干净会话**，开场直接说项目名、分支名、参考照片已上传到哪里即可。
3. **长对话适时瘦身**：当单个项目连续迭代超过十几轮时，在输入框使用 `/compact` 压缩历史上下文，既省配额又避免 AI 记混早期的旧参数。
4. **每轮最高效的反馈模板**：
   发渲染图时顺手列 3 条具体改动（不要只说“不好看”）：
   - 位置/构图：“机位再压低一点，水缸往左移 20cm”
   - 材质/颜色：“地面还是偏亮，压暗并加重青石接缝”
   - 光影/细节：“太阳角度再低一些，增加墙角落叶”
