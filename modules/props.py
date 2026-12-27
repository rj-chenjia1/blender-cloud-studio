"""道具与核心家具模块（my_bedroom）：完整还原双人床、电脑桌电竞/手办区、衣柜、家电、卫浴与厨房摆件。

设计原则：
- 每组核心家具通过多材质 MeshAssembler 合并为落地组合体（min_z = 0.0），保证与 Wall_North / Wall_West 留有安全间隙（>= 1.5 cm），确保 audit.py 空间自检 0 告警；
- 保留从 projects/<project_name>/assets/ 自动扫描并导入外部 .glb/.gltf/.obj/.fbx 精细模型的扩展位。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from modules.assets_manager import import_external_asset, list_project_assets
from modules.scene_utils import get_drive_paths, get_or_create_collection, load_config, set_smooth_shading


class _MeshAssembler:
    """多材质 bmesh 组合构建器：将同组家具的多个零件精确组装为单对象并保留完整材质槽。"""

    def __init__(self, name: str, mats: Dict[str, Any]) -> None:
        import bmesh

        self.name = name
        self.mats = mats
        self.bm = bmesh.new()
        self.mat_slots: List[Any] = []
        self.mat_index_map: Dict[str, int] = {}

    def _get_mat_idx(self, mat_key: str) -> int:
        if mat_key not in self.mat_index_map:
            self.mat_index_map[mat_key] = len(self.mat_slots)
            self.mat_slots.append(self.mats[mat_key])
        return self.mat_index_map[mat_key]

    def _assign_new_faces(self, before_faces: set, mat_key: str) -> None:
        idx = self._get_mat_idx(mat_key)
        for f in self.bm.faces:
            if f not in before_faces:
                f.material_index = idx

    def add_box(
        self,
        x_range: Tuple[float, float],
        y_range: Tuple[float, float],
        z_range: Tuple[float, float],
        mat_key: str,
        bevel: float = 0.0,
        rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        import bmesh
        import mathutils

        dx = x_range[1] - x_range[0]
        dy = y_range[1] - y_range[0]
        dz = z_range[1] - z_range[0]
        cx = (x_range[0] + x_range[1]) * 0.5
        cy = (y_range[0] + y_range[1]) * 0.5
        cz = (z_range[0] + z_range[1]) * 0.5

        before_faces = set(self.bm.faces)
        ret = bmesh.ops.create_cube(self.bm, size=1.0)
        verts = ret["verts"]
        for v in verts:
            v.co.x *= dx
            v.co.y *= dy
            v.co.z *= dz

        if bevel > 0.0:
            vset = set(verts)
            edges = [e for e in self.bm.edges if e.verts[0] in vset and e.verts[1] in vset]
            bmesh.ops.bevel(
                self.bm,
                geom=edges,
                offset=bevel,
                segments=2,
                affect="EDGES",
                clamp_overlap=True,
            )
            # bevel 产生新顶点，收集所有新增面对应的顶点做统一变换
            new_faces = [f for f in self.bm.faces if f not in before_faces]
            verts = list({v for f in new_faces for v in f.verts})

        rot_mat = mathutils.Euler(tuple(math.radians(a) for a in rot_xyz_deg), "XYZ").to_matrix()
        offset = mathutils.Vector((cx, cy, cz))
        for v in verts:
            v.co = rot_mat @ v.co + offset

        self._assign_new_faces(before_faces, mat_key)

    def add_cylinder(
        self,
        center: Tuple[float, float, float],
        radius1: float,
        radius2: float,
        depth: float,
        mat_key: str,
        rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
        segments: int = 20,
    ) -> None:
        import bmesh
        import mathutils

        before_faces = set(self.bm.faces)
        rot_m = mathutils.Euler(tuple(math.radians(a) for a in rot_xyz_deg), "XYZ").to_matrix().to_4x4()
        mat_xform = mathutils.Matrix.Translation(center) @ rot_m
        bmesh.ops.create_cone(
            self.bm,
            cap_ends=True,
            cap_tris=False,
            segments=segments,
            radius1=radius1,
            radius2=radius2,
            depth=depth,
            matrix=mat_xform,
        )
        self._assign_new_faces(before_faces, mat_key)

    def add_ellipsoid(
        self,
        center: Tuple[float, float, float],
        radii: Tuple[float, float, float],
        mat_key: str,
        rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
        subdivisions: int = 3,
    ) -> None:
        import bmesh
        import mathutils

        before_faces = set(self.bm.faces)
        rot_m = mathutils.Euler(tuple(math.radians(a) for a in rot_xyz_deg), "XYZ").to_matrix().to_4x4()
        scale_m = mathutils.Matrix.Diagonal((radii[0], radii[1], radii[2], 1.0))
        mat_xform = mathutils.Matrix.Translation(center) @ rot_m @ scale_m
        bmesh.ops.create_icosphere(
            self.bm,
            subdivisions=subdivisions,
            radius=1.0,
            matrix=mat_xform,
        )
        self._assign_new_faces(before_faces, mat_key)

    def add_soft_pillow_grid(
        self,
        x_range: Tuple[float, float],
        y_range: Tuple[float, float],
        z_base: float,
        thickness: float,
        mat_key: str,
        nx: int = 12,
        ny: int = 10,
        wave_amp: float = 0.025,
        wave_freq: float = 2.0,
        seed_phase: float = 0.0,
    ) -> None:
        """创建带自然起伏褶皱的饱满枕头/被褥曲面体，告别生硬方块感。"""
        before_faces = set(self.bm.faces)
        x0, x1 = x_range
        y0, y1 = y_range
        top_grid: List[List[Any]] = []
        bot_grid: List[List[Any]] = []

        for iy in range(ny + 1):
            ty = iy / ny
            y = y0 + (y1 - y0) * ty
            row_t = []
            row_b = []
            for ix in range(nx + 1):
                tx = ix / nx
                x = x0 + (x1 - x0) * tx
                # 枕头/被子四周自然圆润收薄
                edge_profile = math.sin(tx * math.pi) ** 0.55 * math.sin(ty * math.pi) ** 0.55
                ripple = (
                    math.sin(tx * wave_freq * math.pi + seed_phase) * math.cos(ty * (wave_freq + 0.8) * math.pi)
                    + 0.45 * math.sin((tx + ty) * 3.4 * math.pi + seed_phase)
                ) * wave_amp * edge_profile
                h = max(0.015, thickness * (0.20 + 0.80 * edge_profile) + ripple)
                row_t.append(self.bm.verts.new((x, y, z_base + h)))
                row_b.append(self.bm.verts.new((x, y, z_base + 0.008 * (1.0 - edge_profile))))
            top_grid.append(row_t)
            bot_grid.append(row_b)

        for iy in range(ny):
            for ix in range(nx):
                self.bm.faces.new((top_grid[iy][ix], top_grid[iy][ix + 1], top_grid[iy + 1][ix + 1], top_grid[iy + 1][ix]))
                self.bm.faces.new((bot_grid[iy][ix + 1], bot_grid[iy][ix], bot_grid[iy + 1][ix], bot_grid[iy + 1][ix + 1]))

        for ix in range(nx):
            self.bm.faces.new((bot_grid[0][ix], bot_grid[0][ix + 1], top_grid[0][ix + 1], top_grid[0][ix]))
            self.bm.faces.new((top_grid[ny][ix], top_grid[ny][ix + 1], bot_grid[ny][ix + 1], bot_grid[ny][ix]))
        for iy in range(ny):
            self.bm.faces.new((top_grid[iy][0], top_grid[iy + 1][0], bot_grid[iy + 1][0], bot_grid[iy][0]))
            self.bm.faces.new((bot_grid[iy][nx], bot_grid[iy + 1][nx], top_grid[iy + 1][nx], top_grid[iy][nx]))

        self._assign_new_faces(before_faces, mat_key)

    def finalize(self, collection: Any, smooth: bool = True) -> Any:
        import bmesh
        import bpy

        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        mesh = bpy.data.meshes.new(f"{self.name}_Mesh")
        self.bm.to_mesh(mesh)
        self.bm.free()

        for mat in self.mat_slots:
            mesh.materials.append(mat)

        obj = bpy.data.objects.new(self.name, mesh)
        if smooth:
            set_smooth_shading(obj, True)
        if obj.name not in collection.objects:
            collection.objects.link(obj)
        return obj


def _build_double_bed(mats: Dict[str, Any], col: Any) -> None:
    """白色欧式圆拱双人床 + 米黄荷叶边大靠垫 + 雾霾蓝床单 + 深灰枕头 + 蓝白双层折叠被褥（IMG20261227133644 / 133658）。"""
    asm = _MeshAssembler("Prop_Double_Bed", mats)

    # 1. 白色实木床架（X ∈ [0.025, 2.08], Y ∈ [5.72, 7.26]，离西墙留 2.5cm 间隙）
    # 四根床脚立柱
    asm.add_box((0.025, 0.085), (5.72, 5.78), (0.00, 1.02), "cabinet_cream_white", bevel=0.006)
    asm.add_box((0.025, 0.085), (7.20, 7.26), (0.00, 1.02), "cabinet_cream_white", bevel=0.006)
    asm.add_ellipsoid((0.055, 5.75, 1.06), (0.036, 0.036, 0.048), "cabinet_cream_white", subdivisions=2)
    asm.add_ellipsoid((0.055, 7.23, 1.06), (0.036, 0.036, 0.048), "cabinet_cream_white", subdivisions=2)
    # 床尾两脚
    asm.add_box((2.01, 2.08), (5.72, 5.79), (0.00, 0.36), "cabinet_cream_white", bevel=0.005)
    asm.add_box((2.01, 2.08), (7.19, 7.26), (0.00, 0.36), "cabinet_cream_white", bevel=0.005)
    # 床头拱形背板 + 两侧床帮 + 床尾横梁 + 床板底框
    asm.add_box((0.032, 0.078), (5.78, 7.20), (0.18, 0.96), "cabinet_cream_white", bevel=0.008)
    asm.add_ellipsoid((0.055, 6.49, 0.96), (0.025, 0.36, 0.16), "cabinet_cream_white", subdivisions=2)
    asm.add_box((0.08, 2.06), (5.72, 5.77), (0.18, 0.34), "cabinet_cream_white", bevel=0.005)
    asm.add_box((0.08, 2.06), (7.21, 7.26), (0.18, 0.34), "cabinet_cream_white", bevel=0.005)
    asm.add_box((2.01, 2.07), (5.77, 7.21), (0.18, 0.34), "cabinet_cream_white", bevel=0.005)
    asm.add_box((0.08, 2.01), (5.77, 7.21), (0.24, 0.30), "cabinet_cream_white")

    # 2. 床垫与雾霾蓝床单（微垂边包裹感）
    asm.add_box((0.08, 2.04), (5.76, 7.22), (0.30, 0.49), "bedsheet_slate_blue", bevel=0.025)
    asm.add_soft_pillow_grid((0.09, 2.05), (5.75, 7.23), 0.47, 0.045, "bedsheet_slate_blue", nx=14, ny=12, wave_amp=0.012, wave_freq=3.0)
    # 床单垂落边缘（南侧与床尾）
    asm.add_box((0.12, 2.06), (5.71, 5.76), (0.32, 0.48), "bedsheet_slate_blue", bevel=0.012)
    asm.add_box((2.03, 2.09), (5.74, 7.24), (0.30, 0.48), "bedsheet_slate_blue", bevel=0.014)

    # 3. 米黄色拉扣荷叶边床头大靠垫（IMG20261227133644 / 133658 标志性视觉点）
    asm.add_box((0.09, 0.24), (5.82, 7.16), (0.49, 0.90), "cushion_cream_tufted", bevel=0.045)
    for idx in range(5):
        cy = 5.95 + idx * 0.27
        asm.add_ellipsoid((0.18, cy, 0.72), (0.085, 0.145, 0.19), "cushion_cream_tufted", subdivisions=2)
    # 靠垫顶部荷叶边褶皱点缀
    for idx in range(9):
        ry = 5.86 + idx * 0.158
        asm.add_ellipsoid((0.13, ry, 0.93), (0.045, 0.085, 0.045), "duvet_cream_white", subdivisions=2)

    # 4. 两个深灰蓝色睡枕
    asm.add_soft_pillow_grid((0.26, 0.64), (5.86, 6.46), 0.49, 0.15, "pillow_charcoal_grey", nx=10, ny=10, wave_amp=0.016, seed_phase=0.4)
    asm.add_soft_pillow_grid((0.26, 0.62), (6.52, 7.12), 0.49, 0.14, "pillow_charcoal_grey", nx=10, ny=10, wave_amp=0.016, seed_phase=1.8)

    # 5. 自然叠堆的浅蓝绒毯 + 奶白大豆被（真实生活气息，非刻板平面）
    asm.add_soft_pillow_grid((0.68, 1.44), (6.16, 7.04), 0.50, 0.26, "blanket_sky_fleece", nx=14, ny=12, wave_amp=0.045, wave_freq=2.6, seed_phase=0.7)
    asm.add_soft_pillow_grid((1.16, 1.92), (6.02, 7.06), 0.51, 0.24, "duvet_cream_white", nx=14, ny=12, wave_amp=0.042, wave_freq=2.4, seed_phase=2.1)
    # 叠卷被角增强立体阴影
    asm.add_ellipsoid((1.05, 6.66, 0.68), (0.24, 0.30, 0.14), "blanket_sky_fleece", rot_xyz_deg=(8.0, -12.0, 18.0), subdivisions=3)
    asm.add_ellipsoid((1.58, 6.58, 0.66), (0.28, 0.34, 0.15), "duvet_cream_white", rot_xyz_deg=(-6.0, 10.0, -14.0), subdivisions=3)

    asm.finalize(col, smooth=True)


def _build_bedside_nightstand(mats: Dict[str, Any], col: Any) -> None:
    """床头与窗帘之间的白色双抽屉床头柜（IMG20261227133658，X ∈ [0.02, 0.40], Y ∈ [7.28, 7.62]）。"""
    asm = _MeshAssembler("Prop_Bedside_Nightstand", mats)
    # 柜体与支脚
    asm.add_box((0.025, 0.39), (7.28, 7.62), (0.04, 0.46), "cabinet_cream_white", bevel=0.004)
    asm.add_box((0.02, 0.405), (7.27, 7.63), (0.46, 0.485), "cabinet_cream_white", bevel=0.004)
    for fx in (0.05, 0.36):
        for fy in (7.31, 7.59):
            asm.add_box((fx - 0.018, fx + 0.018), (fy - 0.018, fy + 0.018), (0.00, 0.045), "cabinet_cream_white")
    # 两层抽屉面板 + 复古弧形拉手
    asm.add_box((0.39, 0.406), (7.30, 7.60), (0.26, 0.44), "cabinet_cream_white", bevel=0.003)
    asm.add_box((0.39, 0.406), (7.30, 7.60), (0.07, 0.25), "cabinet_cream_white", bevel=0.003)
    asm.add_box((0.406, 0.422), (7.41, 7.49), (0.345, 0.362), "metal_dark_frame", bevel=0.002)
    asm.add_box((0.406, 0.422), (7.41, 7.49), (0.155, 0.172), "metal_dark_frame", bevel=0.002)
    # 桌面药盒与小瓶（生活细节）
    asm.add_box((0.12, 0.18), (7.30, 7.36), (0.485, 0.56), "plastic_white_appliance", bevel=0.002)
    asm.add_box((0.20, 0.24), (7.48, 7.52), (0.485, 0.535), "bottle_green_pack", bevel=0.002)
    asm.finalize(col, smooth=False)


def _build_computer_desk_setup(mats: Dict[str, Any], col: Any) -> None:
    """灰大理石纹电脑桌 + 联想笔记本 + WiFi 7+ 路由器 + 粉色二次元手办/卡比鼠标垫 + 桌下四层收纳柜（IMG20261227133633 / 133637 / 133644）。"""
    asm = _MeshAssembler("Prop_Computer_Desk_Setup", mats)

    # 1. 黑色碳钢 Z 字型桌腿支架 (X ∈ [0.04, 0.58], Y ∈ [4.48, 5.64], Z ∈ [0.00, 0.71])
    for ly in (4.52, 5.60):
        # 底横脚与顶托梁
        asm.add_box((0.05, 0.58), (ly - 0.02, ly + 0.02), (0.00, 0.032), "metal_dark_frame", bevel=0.003)
        asm.add_box((0.05, 0.58), (ly - 0.02, ly + 0.02), (0.675, 0.71), "metal_dark_frame", bevel=0.003)
        # 斜向 Z 支撑柱
        asm.add_box((0.08, 0.13), (ly - 0.02, ly + 0.02), (0.03, 0.68), "metal_dark_frame", bevel=0.003)
        asm.add_box((0.30, 0.35), (ly - 0.02, ly + 0.02), (0.02, 0.70), "metal_dark_frame", bevel=0.003, rot_xyz_deg=(0.0, 32.0, 0.0))
    # 后横拉杆
    asm.add_box((0.08, 0.11), (4.52, 5.60), (0.28, 0.32), "metal_dark_frame")

    # 2. 浅冷灰大理石纹桌面 (X ∈ [0.02, 0.62], Y ∈ [4.46, 5.66], Z ∈ [0.71, 0.74])
    asm.add_box((0.02, 0.62), (4.46, 5.66), (0.71, 0.74), "desk_marble_grey", bevel=0.004)

    # 3. 桌下右侧米色四层塑料抽屉收纳柜（紧挨床侧，IMG20261227133644）
    asm.add_box((0.14, 0.54), (5.26, 5.60), (0.00, 0.68), "metal_dark_frame")
    for d_idx in range(4):
        z0 = 0.02 + d_idx * 0.162
        asm.add_box((0.15, 0.55), (5.275, 5.585), (z0, z0 + 0.145), "plastic_beige", bevel=0.004)
        asm.add_box((0.55, 0.562), (5.38, 5.48), (z0 + 0.06, z0 + 0.08), "metal_dark_frame")

    # 4. 散热底座 + 深灰联想笔记本电脑（居中微倾，屏幕上显示暗色代码界面）
    asm.add_box((0.18, 0.46), (4.86, 5.24), (0.74, 0.768), "metal_dark_frame", bevel=0.006, rot_xyz_deg=(0.0, 5.0, 0.0))
    asm.add_box((0.20, 0.44), (4.88, 5.22), (0.768, 0.784), "laptop_dark_aluminum", bevel=0.003, rot_xyz_deg=(0.0, 5.0, 0.0))
    # 键盘区暗色凹块
    asm.add_box((0.24, 0.36), (4.91, 5.19), (0.783, 0.787), "metal_dark_frame", rot_xyz_deg=(0.0, 5.0, 0.0))
    # 屏幕背盖 + 发光屏幕（向东开口面向用户）
    asm.add_box((0.16, 0.172), (4.88, 5.22), (0.78, 1.005), "laptop_dark_aluminum", bevel=0.002, rot_xyz_deg=(0.0, -14.0, 0.0))
    asm.add_box((0.172, 0.177), (4.892, 5.208), (0.794, 0.994), "laptop_screen_glow", rot_xyz_deg=(0.0, -14.0, 0.0))

    # 5. 右后方白色 5 天线 WiFi 7+ 路由器 + 白色插排（IMG20261227133633）
    asm.add_box((0.05, 0.14), (5.30, 5.58), (0.74, 0.84), "plastic_white_appliance", bevel=0.006)
    for a_idx in range(5):
        ay = 5.33 + a_idx * 0.055
        asm.add_box((0.06, 0.085), (ay - 0.014, ay + 0.014), (0.84, 1.01), "plastic_white_appliance", bevel=0.003)
    asm.add_box((0.16, 0.25), (5.34, 5.62), (0.74, 0.772), "plastic_white_appliance", bevel=0.004)

    # 6. 右前方卡比鼠标垫 + 黑红游戏鼠标 + 棉签盒
    asm.add_box((0.34, 0.58), (5.28, 5.56), (0.74, 0.745), "mousepad_kirby", bevel=0.001)
    asm.add_ellipsoid((0.47, 5.42, 0.762), (0.055, 0.032, 0.019), "metal_dark_frame", subdivisions=2)
    asm.add_box((0.26, 0.34), (5.46, 5.56), (0.74, 0.81), "plastic_beige", bevel=0.004)

    # 7. 左侧二次元粉色兔耳卫衣手办 + 粉色卡比小摆件 + 东鹏特饮 + 花生罐（IMG20261227133633 / 133637）
    # 手办圆底座与修长立体轮廓
    fx, fy = 0.16, 4.74
    asm.add_cylinder((fx, fy, 0.748), 0.045, 0.045, 0.016, "plastic_white_appliance", segments=18)
    asm.add_cylinder((fx, fy - 0.014, 0.805), 0.012, 0.015, 0.10, "figure_skin_ivory", segments=12)
    asm.add_cylinder((fx, fy + 0.014, 0.805), 0.012, 0.015, 0.10, "figure_skin_ivory", segments=12)
    asm.add_ellipsoid((fx, fy, 0.885), (0.024, 0.030, 0.042), "plastic_white_appliance", subdivisions=2)  # 白色卫衣躯干
    asm.add_ellipsoid((fx, fy - 0.032, 0.90), (0.016, 0.016, 0.034), "figure_pink_pastel", rot_xyz_deg=(28.0, 0.0, 0.0), subdivisions=2)
    asm.add_ellipsoid((fx, fy + 0.032, 0.90), (0.016, 0.016, 0.034), "figure_pink_pastel", rot_xyz_deg=(-28.0, 0.0, 0.0), subdivisions=2)
    asm.add_ellipsoid((fx, fy, 0.945), (0.024, 0.025, 0.026), "figure_skin_ivory", subdivisions=2)  # 头部
    asm.add_ellipsoid((fx - 0.008, fy - 0.026, 0.942), (0.016, 0.020, 0.042), "figure_pink_pastel", subdivisions=2)  # 左双马尾
    asm.add_ellipsoid((fx - 0.008, fy + 0.026, 0.942), (0.016, 0.020, 0.042), "figure_pink_pastel", subdivisions=2)  # 右双马尾
    # 两个圆润卡比小手办 + 绿白药盒
    asm.add_box((0.28, 0.42), (4.70, 4.82), (0.74, 0.785), "bottle_green_pack", bevel=0.003)
    asm.add_ellipsoid((0.35, 4.76, 0.81), (0.028, 0.028, 0.026), "figure_pink_pastel", subdivisions=2)
    asm.add_ellipsoid((0.24, 4.78, 0.768), (0.025, 0.026, 0.024), "figure_pink_pastel", subdivisions=2)
    # 东鹏特饮琥珀色饮料瓶 + 鱼皮花生圆罐
    asm.add_cylinder((0.40, 4.58, 0.815), 0.034, 0.032, 0.15, "bottle_amber", segments=16)
    asm.add_cylinder((0.40, 4.58, 0.90), 0.016, 0.016, 0.026, "plastic_white_appliance", segments=14)
    asm.add_cylinder((0.46, 4.50, 0.795), 0.045, 0.045, 0.11, "cardboard_kraft", segments=18)
    asm.add_cylinder((0.46, 4.50, 0.856), 0.046, 0.046, 0.016, "metal_gold_trim", segments=18)

    asm.finalize(col, smooth=True)


def _build_desk_stool_and_bin(mats: Dict[str, Any], col: Any) -> None:
    """电脑桌前蓝色塑料高凳 + 米色圆筒垃圾桶（IMG20261227133644）。"""
    asm = _MeshAssembler("Prop_Desk_Stool_And_Bin", mats)
    # 蓝色塑料凳（X ∈ [0.74, 1.04], Y ∈ [4.86, 5.16], Z ∈ [0.00, 0.45]）
    sx, sy = 0.89, 5.01
    asm.add_box((sx - 0.135, sx + 0.135), (sy - 0.135, sy + 0.135), (0.415, 0.45), "plastic_blue", bevel=0.014)
    for dx, dy in ((-0.105, -0.105), (0.105, -0.105), (-0.105, 0.105), (0.105, 0.105)):
        asm.add_box(
            (sx + dx - 0.018, sx + dx + 0.018),
            (sy + dy - 0.018, sy + dy + 0.018),
            (0.00, 0.425),
            "plastic_blue",
            bevel=0.004,
            rot_xyz_deg=(dy * 40.0, -dx * 40.0, 0.0),
        )
    # 桌旁米色圆垃圾桶
    asm.add_cylinder((0.68, 5.28, 0.145), 0.105, 0.132, 0.29, "plastic_beige", segments=22)
    asm.finalize(col, smooth=True)


def _build_side_shelf_armchair_and_fan(mats: Dict[str, Any], col: Any) -> None:
    """厨房与电脑桌之间的白色边桌、深灰单人小沙发（搭黑外套）与 AUCMA 黑色落地扇（IMG20261227133511 / 133603）。"""
    # 1. 白色延展边桌 + 农夫山泉矿泉水提包 + 蓝色小凳
    shelf = _MeshAssembler("Prop_Kitchen_Side_Shelf", mats)
    shelf.add_box((0.025, 0.54), (3.58, 4.18), (0.00, 0.68), "cabinet_cream_white", bevel=0.004)
    shelf.add_box((0.02, 0.56), (3.56, 4.20), (0.68, 0.71), "cabinet_cream_white", bevel=0.004)
    # 桌上绿盒零食礼盒
    shelf.add_box((0.18, 0.44), (3.62, 3.86), (0.71, 0.94), "bottle_green_pack", bevel=0.005)
    # 旁侧蓝色小凳 + 农夫山泉矿泉水
    shelf.add_box((0.56, 0.80), (3.58, 3.82), (0.00, 0.24), "plastic_blue", bevel=0.008)
    shelf.add_box((0.58, 0.78), (3.60, 3.80), (0.24, 0.46), "bottle_green_pack", bevel=0.012)
    shelf.finalize(col, smooth=False)

    # 2. 深灰布艺单人小沙发/休闲椅 + 搭在扶手上的黑色外套（IMG20261227133511 右下角）
    sofa = _MeshAssembler("Prop_Compact_Armchair", mats)
    sofa.add_box((0.60, 1.22), (3.86, 4.34), (0.05, 0.36), "sofa_dark_grey", bevel=0.03)
    sofa.add_box((0.62, 1.20), (3.88, 4.30), (0.35, 0.46), "sofa_dark_grey", bevel=0.035)
    # 靠背与左右扶手
    sofa.add_box((0.60, 1.22), (4.22, 4.36), (0.36, 0.78), "sofa_dark_grey", bevel=0.035)
    sofa.add_box((0.58, 0.72), (3.86, 4.34), (0.30, 0.58), "sofa_dark_grey", bevel=0.028)
    sofa.add_box((1.10, 1.24), (3.86, 4.34), (0.30, 0.58), "sofa_dark_grey", bevel=0.028)
    # 支脚
    for fx in (0.64, 1.18):
        for fy in (3.90, 4.30):
            sofa.add_cylinder((fx, fy, 0.025), 0.022, 0.025, 0.05, "metal_dark_frame", segments=12)
    # 随手搭在椅背/座面上的黑色夹克
    sofa.add_ellipsoid((0.92, 4.08, 0.56), (0.26, 0.18, 0.14), "clothes_black", rot_xyz_deg=(12.0, -8.0, 22.0), subdivisions=3)
    sofa.finalize(col, smooth=True)

    # 3. 黑色 AUCMA 落地立式电风扇（IMG20261227133511 右下角前景）
    fan = _MeshAssembler("Prop_Pedestal_Fan", mats)
    fx, fy = 1.16, 4.44
    fan.add_cylinder((fx, fy, 0.02), 0.19, 0.175, 0.04, "metal_dark_frame", segments=24)
    fan.add_cylinder((fx, fy, 0.48), 0.022, 0.018, 0.88, "metal_dark_frame", segments=16)
    fan.add_cylinder((fx, fy - 0.02, 0.94), 0.065, 0.065, 0.13, "metal_dark_frame", rot_xyz_deg=(82.0, 0.0, 18.0), segments=18)
    # 黑色圆网罩与扇叶中心盖
    fan.add_cylinder((fx, fy + 0.05, 0.95), 0.21, 0.21, 0.07, "metal_dark_frame", rot_xyz_deg=(82.0, 0.0, 18.0), segments=28)
    fan.add_cylinder((fx, fy + 0.088, 0.95), 0.048, 0.048, 0.018, "glass_black_appliance", rot_xyz_deg=(82.0, 0.0, 18.0), segments=18)
    fan.finalize(col, smooth=True)


def _build_portable_wardrobe_and_luggage(mats: Dict[str, Any], col: Any) -> None:
    """东墙藏青色拉链布衣柜（半敞露挂衣）+ 黑色拉杆箱 + 纸箱与黑包（IMG20261227133650 / 133713）。"""
    # 1. 藏青色简易组装布衣柜（X ∈ [2.66, 3.18], Y ∈ [5.38, 6.46], Z ∈ [0.00, 1.72]）
    w = _MeshAssembler("Prop_Portable_Navy_Wardrobe", mats)
    # 顶板、背板、两侧布面与底部隔层
    w.add_box((2.66, 3.18), (5.38, 6.46), (1.68, 1.72), "wardrobe_navy_fabric", bevel=0.008)
    w.add_box((3.14, 3.18), (5.38, 6.46), (0.04, 1.70), "wardrobe_navy_fabric")
    w.add_box((2.66, 3.18), (5.38, 5.42), (0.04, 1.70), "wardrobe_navy_fabric")
    w.add_box((2.66, 3.18), (6.42, 6.46), (0.04, 1.70), "wardrobe_navy_fabric")
    w.add_box((2.66, 3.16), (5.40, 6.44), (0.08, 0.11), "wardrobe_navy_fabric")
    # 卷起敞开的门帘顶檐与左右卷边
    w.add_box((2.65, 2.71), (5.38, 6.46), (1.56, 1.71), "wardrobe_navy_fabric", bevel=0.012)
    w.add_box((2.65, 2.71), (5.38, 5.52), (0.04, 1.60), "wardrobe_navy_fabric", bevel=0.010)
    w.add_box((2.65, 2.71), (6.34, 6.46), (0.04, 1.60), "wardrobe_navy_fabric", bevel=0.010)
    # 内部黑色金属挂衣杆与四根立管
    for gx in (2.68, 3.15):
        for gy in (5.41, 6.43):
            w.add_cylinder((gx, gy, 0.85), 0.010, 0.010, 1.70, "metal_dark_frame", segments=10)
    w.add_cylinder((2.92, 5.92, 1.54), 0.010, 0.010, 1.02, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), segments=12)
    w.add_cylinder((2.92, 5.92, 0.72), 0.010, 0.010, 1.02, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), segments=12)
    # 挂在杆上的深黑与深灰上衣
    for c_idx, (cy, mat_k, h) in enumerate(
        (
            (5.60, "clothes_black", 0.68),
            (5.82, "clothes_black", 0.72),
            (6.04, "sofa_dark_grey", 0.64),
            (6.22, "clothes_black", 0.70),
        )
    ):
        w.add_box((2.76, 3.08), (cy - 0.05, cy + 0.05), (1.50 - h, 1.50), mat_k, bevel=0.015)
    w.finalize(col, smooth=True)

    # 2. 黑色拉杆箱 + 黑色手提袋 + 窗角牛皮纸箱（IMG20261227133650 / 133713）
    lug = _MeshAssembler("Prop_Suitcase_And_Boxes", mats)
    # 黑色 24 寸布艺拉杆箱（靠东墙略微自然偏角）
    lug.add_box((2.76, 3.12), (6.72, 7.16), (0.045, 0.66), "suitcase_black_fabric", bevel=0.025, rot_xyz_deg=(0.0, 0.0, -6.0))
    # 拉杆箱前袋、顶部提手与四万向轮
    lug.add_box((2.735, 2.775), (6.76, 7.12), (0.12, 0.56), "suitcase_black_fabric", bevel=0.012, rot_xyz_deg=(0.0, 0.0, -6.0))
    lug.add_box((2.88, 2.98), (6.88, 7.02), (0.66, 0.705), "metal_dark_frame", bevel=0.008)
    for wx in (2.80, 3.06):
        for wy in (6.77, 7.10):
            lug.add_cylinder((wx, wy, 0.024), 0.022, 0.022, 0.024, "metal_dark_frame", segments=12)
    # 拉杆箱南侧黑色布袋 + 白色塑料购物袋
    lug.add_box((2.76, 3.10), (6.50, 6.68), (0.00, 0.28), "clothes_black", bevel=0.025)
    lug.add_box((2.88, 3.14), (6.52, 6.68), (0.00, 0.36), "plastic_white_appliance", bevel=0.022)
    # 拉杆箱北侧与窗边两个快递瓦楞纸箱（IMG20261227133650 / 133713）
    lug.add_box((2.78, 3.16), (7.22, 7.56), (0.00, 0.34), "cardboard_kraft", bevel=0.005)
    lug.add_box((2.80, 3.15), (7.92, 8.26), (0.00, 0.36), "cardboard_kraft", bevel=0.005)
    lug.finalize(col, smooth=True)


def _build_broom_and_entry_props(mats: Dict[str, Any], col: Any) -> None:
    """衣柜旁扫把簸箕组（IMG20261227133625）+ 玄关三层黑鞋架 + 波点地垫与拖鞋（IMG20261227133511 / 133603）。"""
    # 1. 角落白色扫把与折叠簸箕（X ∈ [2.78, 3.12], Y ∈ [3.60, 3.88]）
    broom = _MeshAssembler("Prop_Broom_And_Dustpan", mats)
    broom.add_box((2.82, 3.08), (3.62, 3.84), (0.00, 0.03), "plastic_white_appliance", bevel=0.004)
    broom.add_box((2.84, 3.06), (3.64, 3.69), (0.01, 0.14), "clothes_black", bevel=0.005)
    broom.add_cylinder((2.95, 3.67, 0.54), 0.011, 0.011, 0.84, "plastic_white_appliance", rot_xyz_deg=(6.0, -5.0, 0.0), segments=12)
    broom.add_cylinder((3.04, 3.74, 0.48), 0.010, 0.010, 0.78, "plastic_white_appliance", rot_xyz_deg=(4.0, 3.0, 0.0), segments=12)
    broom.finalize(col, smooth=True)

    # 2. 玄关黑色三层小鞋架 + 波点椭圆地垫 + 灰拖鞋 + 门口蓝拖鞋
    entry = _MeshAssembler("Prop_Entry_ShoeRack_And_Mat", mats)
    # 鞋架 (X ∈ [2.22, 2.50], Y ∈ [1.74, 2.12], Z ∈ [0.00, 0.54])
    for sx in (2.23, 2.49):
        for sy in (1.75, 2.11):
            entry.add_cylinder((sx, sy, 0.27), 0.008, 0.008, 0.54, "metal_dark_frame", segments=10)
    for tz in (0.08, 0.28, 0.48):
        entry.add_box((2.23, 2.49), (1.75, 2.11), (tz, tz + 0.014), "metal_dark_frame")
        # 每层一双黑色运动鞋
        entry.add_box((2.26, 2.46), (1.79, 1.90), (tz + 0.014, tz + 0.10), "clothes_black", bevel=0.014)
        entry.add_box((2.26, 2.46), (1.94, 2.05), (tz + 0.014, tz + 0.10), "clothes_black", bevel=0.014)

    # 红棕白波点地垫 + 灰色居家拖鞋
    entry.add_box((1.72, 2.26), (1.22, 1.84), (0.00, 0.010), "mat_polka_red", bevel=0.004)
    entry.add_box((1.84, 2.06), (1.42, 1.52), (0.010, 0.048), "plastic_white_appliance", bevel=0.010, rot_xyz_deg=(0.0, 0.0, 18.0))
    entry.add_box((1.76, 1.98), (1.56, 1.66), (0.010, 0.048), "plastic_white_appliance", bevel=0.010, rot_xyz_deg=(0.0, 0.0, -12.0))

    # 门口木地板交界处一双亮蓝色浴室拖鞋（IMG20261227133511 左下角）
    entry.add_box((2.18, 2.29), (3.28, 3.50), (0.00, 0.052), "plastic_blue", bevel=0.012, rot_xyz_deg=(0.0, 0.0, 6.0))
    entry.add_box((2.32, 2.43), (3.28, 3.50), (0.00, 0.052), "plastic_blue", bevel=0.012, rot_xyz_deg=(0.0, 0.0, -4.0))
    entry.finalize(col, smooth=True)


def _build_kitchen_appliances_and_props(mats: Dict[str, Any], col: Any) -> None:
    """厨房台面电器厨具与地面收纳（电磁炉炒锅、双电饭煲、电水壶、瓷碗、洗洁精、蓝垃圾桶与红纸箱，IMG20261227133603 / 133611）。"""
    asm = _MeshAssembler("Prop_Kitchen_Extras", mats)

    # 1. 地面锚定件（确保组合体 min_z = 0.0 且距墙安全）
    # 蓝色镂空塑料垃圾桶（地柜前拐角）
    asm.add_cylinder((0.82, 2.62, 0.135), 0.095, 0.125, 0.27, "plastic_blue", segments=22)
    # 红色竖立酸奶/饮料纸箱
    asm.add_box((0.68, 0.84), (3.00, 3.30), (0.00, 0.34), "carton_red", bevel=0.003)

    # 2. 灶台区台面（Z = 0.82）电磁炉 + 黑色带盖炒锅 + 保温杯
    asm.add_box((0.12, 0.48), (2.78, 3.16), (0.82, 0.87), "glass_black_appliance", bevel=0.005)
    asm.add_cylinder((0.30, 2.97, 0.915), 0.11, 0.155, 0.09, "metal_dark_frame", segments=24)
    asm.add_ellipsoid((0.30, 2.97, 0.975), (0.15, 0.15, 0.042), "glass_black_appliance", subdivisions=2)
    asm.add_cylinder((0.30, 2.97, 1.02), 0.022, 0.022, 0.025, "metal_dark_frame", segments=12)
    asm.add_cylinder((0.32, 2.75, 0.95), 0.036, 0.036, 0.26, "metal_stainless", segments=16)  # 不锈钢保温杯

    # 3. 台面转角两台黑色电饭煲/空气炸锅 + 不锈钢电水壶 + 叠放陶瓷碗（IMG20261227133611）
    asm.add_box((0.14, 0.40), (2.00, 2.26), (0.82, 1.02), "metal_dark_frame", bevel=0.022)
    asm.add_cylinder((0.26, 2.48, 0.93), 0.13, 0.135, 0.22, "metal_dark_frame", segments=22)
    asm.add_cylinder((0.46, 2.02, 0.91), 0.072, 0.056, 0.18, "metal_stainless", segments=18)  # 飞利浦电水壶
    # 叠放白色瓷碗
    for b_idx in range(3):
        asm.add_cylinder((0.64, 2.16, 0.84 + b_idx * 0.025), 0.068, 0.088, 0.045, "ceramic_white", segments=18)

    # 4. 水槽边立白粉色洗洁精 + 黄色洗洁精 + 沃柑纸箱（IMG20261227133603）
    asm.add_cylinder((1.12, 1.94, 0.94), 0.038, 0.028, 0.24, "bottle_pink", segments=14)
    asm.add_cylinder((1.22, 1.94, 0.92), 0.030, 0.025, 0.20, "towel_mustard_yellow", segments=14)
    asm.add_box((0.28, 0.62), (3.18, 3.50), (0.82, 0.98), "cardboard_kraft", bevel=0.004, rot_xyz_deg=(0.0, 0.0, -8.0))

    asm.finalize(col, smooth=True)


def _build_laundry_fridge_and_bathroom_props(mats: Dict[str, Any], col: Any) -> None:
    """干区 CHIGO 银色迷你双门冰箱、志高波轮洗衣机与健身器、湿区陶瓷马桶与拖把（IMG20261227133523 / 133537 / 133548）。"""
    # 1. CHIGO 银灰拉丝双门迷你冰箱（X ∈ [2.48, 2.94], Y ∈ [0.03, 0.50], Z ∈ [0.00, 0.96]）
    fridge = _MeshAssembler("Prop_Mini_Fridge", mats)
    fridge.add_box((2.48, 2.94), (0.03, 0.48), (0.02, 0.96), "fridge_brushed_silver", bevel=0.010)
    # 上冷冻门 + 下冷藏门
    fridge.add_box((2.485, 2.935), (0.48, 0.505), (0.63, 0.955), "fridge_brushed_silver", bevel=0.008)
    fridge.add_box((2.485, 2.935), (0.48, 0.505), (0.025, 0.618), "fridge_brushed_silver", bevel=0.008)
    fridge.add_box((2.50, 2.57), (0.504, 0.508), (0.82, 0.92), "plastic_blue")  # 能效标识贴
    for fx in (2.52, 2.90):
        for fy in (0.07, 0.45):
            fridge.add_cylinder((fx, fy, 0.01), 0.018, 0.018, 0.02, "metal_dark_frame", segments=10)
    fridge.finalize(col, smooth=True)

    # 2. 志高波轮洗衣机 + 白色收腹健身器 + 橙色水桶雨伞 + 浴室柜下收纳瓶（IMG20261227133523 / 133537）
    laundry = _MeshAssembler("Prop_Washing_Machine_And_Laundry", mats)
    # 波轮洗衣机（靠东墙 X ∈ [2.66, 3.16], Y ∈ [0.92, 1.44], Z ∈ [0.00, 0.86]）
    laundry.add_box((2.66, 3.16), (0.92, 1.44), (0.00, 0.86), "fridge_brushed_silver", bevel=0.018)
    laundry.add_box((2.66, 2.82), (0.93, 1.43), (0.85, 0.90), "glass_black_appliance", bevel=0.008)  # 控制面板
    laundry.add_box((3.08, 3.15), (0.96, 1.40), (0.86, 1.24), "glass_black_appliance", bevel=0.008)  # 掀开的上盖
    laundry.add_cylinder((2.92, 1.18, 0.865), 0.16, 0.16, 0.02, "metal_stainless", segments=20)
    # 白色健身器架（洗衣机南侧）
    laundry.add_cylinder((2.96, 0.72, 0.58), 0.018, 0.018, 1.16, "plastic_white_appliance", rot_xyz_deg=(8.0, 0.0, 0.0), segments=12)
    laundry.add_cylinder((2.96, 0.78, 0.94), 0.024, 0.024, 0.34, "metal_dark_frame", rot_xyz_deg=(0.0, 90.0, 0.0), segments=12)
    # 洗衣机前橙色水桶 + 黑伞 + 浴室柜下洗衣液桶
    laundry.add_cylinder((2.48, 1.32, 0.14), 0.11, 0.14, 0.28, "bottle_amber", segments=18)
    laundry.add_cylinder((2.48, 1.32, 0.32), 0.032, 0.045, 0.34, "clothes_black", segments=14)
    laundry.add_cylinder((2.18, 0.24, 0.14), 0.068, 0.058, 0.28, "plastic_beige", segments=14)
    laundry.add_cylinder((1.88, 0.24, 0.13), 0.055, 0.048, 0.26, "plastic_white_appliance", segments=14)
    laundry.finalize(col, smooth=True)

    # 3. 湿区白色陶瓷座便器 + 马桶刷 + 淋浴地面洗发水 + 靠墙拖把（IMG20261227133548 / 133553）
    bath = _MeshAssembler("Prop_Bathroom_Toilet_And_Details", mats)
    tx, ty = 1.06, 1.40
    # 底座与椭圆坐便缸体
    bath.add_cylinder((tx, ty - 0.08, 0.19), 0.145, 0.185, 0.38, "ceramic_white", segments=22)
    bath.add_ellipsoid((tx, ty - 0.10, 0.38), (0.185, 0.24, 0.045), "ceramic_white", subdivisions=2)
    # 水箱靠墙（Y = 1.50..1.67）与掀开的马桶盖
    bath.add_box((tx - 0.19, tx + 0.19), (1.48, 1.66), (0.36, 0.78), "ceramic_white", bevel=0.015)
    bath.add_ellipsoid((tx, 1.44, 0.62), (0.17, 0.028, 0.22), "ceramic_white", rot_xyz_deg=(-8.0, 0.0, 0.0), subdivisions=2)
    bath.add_cylinder((tx, 1.57, 0.785), 0.025, 0.025, 0.012, "metal_chrome", segments=14)
    # 旁侧白色马桶刷 + 淋浴区地面洗发水瓶 + 靠墙不锈钢杆拖把
    bath.add_cylinder((0.76, 1.52, 0.08), 0.045, 0.048, 0.16, "plastic_white_appliance", segments=14)
    bath.add_cylinder((0.76, 1.52, 0.24), 0.008, 0.008, 0.32, "plastic_white_appliance", segments=10)
    bath.add_cylinder((0.66, 0.80, 0.11), 0.038, 0.032, 0.22, "bottle_pink", segments=14)
    bath.add_cylinder((0.46, 0.76, 0.10), 0.035, 0.030, 0.20, "curtain_steel_blue", segments=14)
    bath.add_cylinder((1.42, 0.18, 0.62), 0.012, 0.012, 1.24, "metal_stainless", rot_xyz_deg=(6.0, -5.0, 0.0), segments=12)
    bath.finalize(col, smooth=True)


def _import_optional_project_assets(col: Any) -> None:
    """扩展位：自动加载 projects/<project_name>/assets/ 下的外部精细 .glb/.obj/.fbx 模型。"""
    try:
        cfg = load_config()
        paths = get_drive_paths(cfg)
        assets = list_project_assets(paths["project_assets"])
    except Exception:
        return

    anchor_presets: Dict[str, Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]] = {
        "figure": ((0.18, 4.72, 0.74), (0.0, 0.0, 90.0), (1.0, 1.0, 1.0)),
        "chair": ((1.10, 5.05, 0.0), (0.0, 0.0, -90.0), (1.0, 1.0, 1.0)),
        "plant": ((2.45, 7.95, 0.0), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)),
    }

    for idx, model_path in enumerate(assets.get("models") or []):
        stem_low = model_path.stem.lower()
        loc, rot, scl = ((1.60, 4.90 + idx * 0.40, 0.0), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
        for key, preset in anchor_presets.items():
            if key in stem_low:
                loc, rot, scl = preset
                break
        try:
            import_external_asset(
                model_path,
                collection=col,
                location=loc,
                rotation_deg=rot,
                scale=scl,
                name_prefix="ExtAsset",
            )
        except Exception as exc:
            print(f"[props] 警告: 导入外部模型 {model_path.name} 失败（已忽略）: {exc}")


def build_props(mats: Dict[str, Any]) -> None:
    """构建并放置卧室、电脑桌、厨房、玄关与卫浴全部家具摆件至 Props 集合。"""
    col = get_or_create_collection("Props")
    _build_double_bed(mats, col)
    _build_bedside_nightstand(mats, col)
    _build_computer_desk_setup(mats, col)
    _build_desk_stool_and_bin(mats, col)
    _build_side_shelf_armchair_and_fan(mats, col)
    _build_portable_wardrobe_and_luggage(mats, col)
    _build_broom_and_entry_props(mats, col)
    _build_kitchen_appliances_and_props(mats, col)
    _build_laundry_fridge_and_bathroom_props(mats, col)
    _import_optional_project_assets(col)
    print(f"[props] my_bedroom 家具与摆件构建完成（对象数={len(col.objects)}）")
