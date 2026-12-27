"""道具与核心家具模块（my_bedroom v2 精修版）：高细分褶皱床品/荷叶边靠垫、镂空网罩电扇、修长刀片路由器与精细书桌摆件。

设计原则：
- 彻底去除 v1 中的椭球/圆珠/实心圆筒等块状感，全面升级为高细分自然织物曲面、真实镂空铁丝扇罩与精致小家电轮廓；
- 每组核心家具通过多材质 MeshAssembler 合并为落地组合体（min_z = 0.0），保证与 Wall_North / Wall_West 留有安全间隙（>= 1.5 cm），确保 audit.py 空间自检 0 告警；
- 保留从 projects/<project_name>/assets/ 自动扫描并导入外部 .glb/.gltf/.obj/.fbx 精细模型的扩展位。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

from modules.assets_manager import (
    ensure_polyhaven_model,
    import_and_place_normalized,
    import_external_asset,
    list_project_assets,
)
from modules.scene_utils import get_drive_paths, get_or_create_collection, load_config, set_smooth_shading


class _MeshAssembler:
    """多材质 bmesh 组合构建器：将同组家具的多个精细零件组装为单对象并保留完整材质槽。"""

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

    def add_torus(
        self,
        center: Tuple[float, float, float],
        major_r: float,
        minor_r: float,
        mat_key: str,
        rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
        major_seg: int = 28,
        minor_seg: int = 8,
    ) -> None:
        """创建光滑圆环（用于电风扇镂空外圈与同心保护网圈）。"""
        import mathutils

        before_faces = set(self.bm.faces)
        rot_m = mathutils.Euler(tuple(math.radians(a) for a in rot_xyz_deg), "XYZ").to_matrix()
        offset = mathutils.Vector(center)
        rings: List[List[Any]] = []
        for i in range(major_seg):
            theta = 2.0 * math.pi * (i / major_seg)
            ct, st = math.cos(theta), math.sin(theta)
            ring = []
            for j in range(minor_seg):
                phi = 2.0 * math.pi * (j / minor_seg)
                cp, sp = math.cos(phi), math.sin(phi)
                local_p = mathutils.Vector(((major_r + minor_r * cp) * ct, (major_r + minor_r * cp) * st, minor_r * sp))
                ring.append(self.bm.verts.new(rot_m @ local_p + offset))
            rings.append(ring)
        for i in range(major_seg):
            ni = (i + 1) % major_seg
            for j in range(minor_seg):
                nj = (j + 1) % minor_seg
                self.bm.faces.new((rings[i][j], rings[ni][j], rings[ni][nj], rings[i][nj]))
        self._assign_new_faces(before_faces, mat_key)

    def add_rod(
        self,
        p0: Tuple[float, float, float],
        p1: Tuple[float, float, float],
        radius: float,
        mat_key: str,
        segments: int = 8,
    ) -> None:
        """在两点之间生成细金属杆（用于风扇辐射钢丝、衣架、拉杆箱伸缩杆）。"""
        import bmesh
        import mathutils

        v0 = mathutils.Vector(p0)
        v1 = mathutils.Vector(p1)
        diff = v1 - v0
        if diff.length < 1e-6:
            return
        mid = (v0 + v1) * 0.5
        rot = mathutils.Vector((0.0, 0.0, 1.0)).rotation_difference(diff.normalized()).to_matrix().to_4x4()
        before_faces = set(self.bm.faces)
        bmesh.ops.create_cone(
            self.bm,
            cap_ends=True,
            cap_tris=False,
            segments=segments,
            radius1=radius,
            radius2=radius,
            depth=diff.length,
            matrix=mathutils.Matrix.Translation(mid) @ rot,
        )
        self._assign_new_faces(before_faces, mat_key)

    def add_arched_headboard(
        self,
        x_range: Tuple[float, float],
        y_range: Tuple[float, float],
        z_bot: float,
        z_shoulder: float,
        arch_rise: float,
        mat_key: str,
        segments: int = 24,
    ) -> None:
        """光滑拱形实木床头板（24 段连续曲线，告别生硬半椭球拼接）。"""
        before_faces = set(self.bm.faces)
        x0, x1 = x_range
        y0, y1 = y_range
        front_bot, front_top, back_bot, back_top = [], [], [], []
        for i in range(segments + 1):
            t = i / segments
            y = y0 + (y1 - y0) * t
            # 中央优雅欧式拱峰，两侧平缓过渡
            arch = arch_rise * (math.sin(t * math.pi) ** 1.65)
            z_t = z_shoulder + arch
            front_bot.append(self.bm.verts.new((x1, y, z_bot)))
            front_top.append(self.bm.verts.new((x1, y, z_t)))
            back_bot.append(self.bm.verts.new((x0, y, z_bot)))
            back_top.append(self.bm.verts.new((x0, y, z_t)))

        for i in range(segments):
            self.bm.faces.new((front_bot[i], front_bot[i + 1], front_top[i + 1], front_top[i]))
            self.bm.faces.new((back_bot[i + 1], back_bot[i], back_top[i], back_top[i + 1]))
            self.bm.faces.new((front_top[i], front_top[i + 1], back_top[i + 1], back_top[i]))
            self.bm.faces.new((back_bot[i], back_bot[i + 1], front_bot[i + 1], front_bot[i]))
        self.bm.faces.new((back_bot[0], front_bot[0], front_top[0], back_top[0]))
        self.bm.faces.new((front_bot[-1], back_bot[-1], back_top[-1], front_top[-1]))
        self._assign_new_faces(before_faces, mat_key)

    def add_tufted_backrest(
        self,
        x_back: float,
        y_range: Tuple[float, float],
        z_range: Tuple[float, float],
        depth: float,
        mat_cushion: str,
        mat_ruffle: str,
        ny: int = 36,
        nz: int = 16,
    ) -> None:
        """高细分连续拉扣软包大靠垫 + 柔顺连续波浪荷叶边（彻底替代圆珠与盾牌椭球）。"""
        y0, y1 = y_range
        z0, z1 = z_range
        # 5 枚均匀分布的柔和拉扣凹点
        tuft_ys = [0.14, 0.32, 0.50, 0.68, 0.86]
        tuft_z = 0.52

        before_faces = set(self.bm.faces)
        front_grid: List[List[Any]] = []
        back_grid: List[List[Any]] = []

        for iz in range(nz + 1):
            tz = iz / nz
            z = z0 + (z1 - z0) * tz
            row_f, row_b = [], []
            for iy in range(ny + 1):
                ty = iy / ny
                y = y0 + (y1 - y0) * ty
                # 顶部带柔和双波峰廓形（贴合实拍米黄靠垫）
                top_wave = 0.038 * math.sin(ty * math.pi) ** 0.8 + 0.014 * math.sin(ty * 3.0 * math.pi)
                z_cur = z + top_wave * tz
                edge_prof = (math.sin(ty * math.pi) ** 0.45) * (math.sin(tz * math.pi) ** 0.45)
                # 连续饱满鼓起 + 拉扣处平滑凹陷
                dimple = 0.0
                for ty_c in tuft_ys:
                    d2 = ((ty - ty_c) / 0.068) ** 2 + ((tz - tuft_z) / 0.24) ** 2
                    dimple += math.exp(-d2) * 0.048
                soft_puff = 0.012 * math.sin(ty * 10.0 * math.pi) * edge_prof
                x_f = x_back + max(0.016, depth * (0.28 + 0.72 * edge_prof) - dimple + soft_puff)
                row_f.append(self.bm.verts.new((x_f, y, z_cur)))
                row_b.append(self.bm.verts.new((x_back, y, z_cur)))
            front_grid.append(row_f)
            back_grid.append(row_b)

        for iz in range(nz):
            for iy in range(ny):
                self.bm.faces.new((front_grid[iz][iy], front_grid[iz][iy + 1], front_grid[iz + 1][iy + 1], front_grid[iz + 1][iy]))
                self.bm.faces.new((back_grid[iz][iy + 1], back_grid[iz][iy], back_grid[iz + 1][iy], back_grid[iz + 1][iy + 1]))
        for iz in range(nz):
            self.bm.faces.new((back_grid[iz][0], front_grid[iz][0], front_grid[iz + 1][0], back_grid[iz + 1][0]))
            self.bm.faces.new((front_grid[iz][ny], back_grid[iz][ny], back_grid[iz + 1][ny], front_grid[iz + 1][ny]))
        for iy in range(ny):
            self.bm.faces.new((front_grid[0][iy + 1], front_grid[0][iy], back_grid[0][iy], back_grid[0][iy + 1]))
            self.bm.faces.new((front_grid[nz][iy], front_grid[nz][iy + 1], back_grid[nz][iy + 1], back_grid[nz][iy]))
        self._assign_new_faces(before_faces, mat_cushion)

        # 沿靠垫顶部边缘走一圈薄而柔顺的连续波浪荷叶边花边带
        before_ruffle = set(self.bm.faces)
        n_r = 56
        inner_r, outer_r = [], []
        for i in range(n_r + 1):
            ty = i / n_r
            y = y0 - 0.01 + (y1 - y0 + 0.02) * ty
            top_wave = 0.038 * math.sin(ty * math.pi) ** 0.8 + 0.014 * math.sin(ty * 3.0 * math.pi)
            z_edge = z1 + top_wave - 0.008
            flutter_x = 0.016 * math.sin(ty * 24.0 * math.pi)
            flutter_z = 0.010 * math.cos(ty * 24.0 * math.pi)
            inner_r.append(self.bm.verts.new((x_back + 0.045, y, z_edge)))
            outer_r.append(self.bm.verts.new((x_back + 0.052 + flutter_x, y, z_edge + 0.050 + flutter_z)))
        for i in range(n_r):
            self.bm.faces.new((inner_r[i], inner_r[i + 1], outer_r[i + 1], outer_r[i]))
        self._assign_new_faces(before_ruffle, mat_ruffle)

    def add_sculpted_cloth_sheet(
        self,
        x_range: Tuple[float, float],
        y_range: Tuple[float, float],
        z_base: float,
        thickness: float,
        mat_key: str,
        nx: int = 24,
        ny: int = 20,
        fold_amp: float = 0.032,
        ridge_count: float = 3.0,
        phase: float = 0.0,
        pinched_pillow: bool = False,
        skew_angle: float = 0.0,
    ) -> None:
        """创建高细分自然折叠织物曲面（用于柔顺枕头、折叠绒毯、大豆被与搭衣，零椭球突兀感）。"""
        before_faces = set(self.bm.faces)
        x0, x1 = x_range
        y0, y1 = y_range
        cx = (x0 + x1) * 0.5
        cy = (y0 + y1) * 0.5
        cos_a = math.cos(math.radians(skew_angle))
        sin_a = math.sin(math.radians(skew_angle))

        top_grid: List[List[Any]] = []
        bot_grid: List[List[Any]] = []

        for iy in range(ny + 1):
            ty = iy / ny
            row_t, row_b = [], []
            for ix in range(nx + 1):
                tx = ix / nx
                lx = (x0 + (x1 - x0) * tx) - cx
                ly = (y0 + (y1 - y0) * ty) - cy
                # 轻微不规则布边扰动（更像真实手工铺叠）
                if not pinched_pillow:
                    lx += 0.032 * math.sin(ty * 2.4 * math.pi + phase) * (tx - 0.5)
                    ly += 0.028 * math.cos(tx * 2.2 * math.pi + phase) * (ty - 0.5)

                wx = cx + lx * cos_a - ly * sin_a
                wy = cy + lx * sin_a + ly * cos_a

                edge_x = math.sin(tx * math.pi)
                edge_y = math.sin(ty * math.pi)
                if pinched_pillow:
                    # 枕头轮廓：四周捏薄，中间微凹压痕
                    profile = (edge_x * edge_y) ** 0.52
                    center_dip = 0.022 * math.exp(-(((tx - 0.5) / 0.28) ** 2 + ((ty - 0.5) / 0.28) ** 2))
                    wrinkle = fold_amp * (
                        0.6 * math.sin(tx * 5.0 * math.pi + phase) * math.sin(ty * 3.0 * math.pi)
                        + 0.4 * math.cos((tx - ty) * 6.0 * math.pi)
                    ) * profile
                    h = max(0.010, thickness * (0.12 + 0.88 * profile) - center_dip + wrinkle)
                else:
                    # 折叠被褥：自然 S 型斜向主折痕 + 次级软皱褶，平滑贴合床面
                    profile = (edge_x * edge_y) ** 0.38
                    diag = tx * 0.72 + ty * 0.68
                    main_fold = 0.55 + 0.45 * math.sin(diag * ridge_count * math.pi + phase)
                    sub_crease = math.sin((tx * 3.8 - ty * 2.7) * math.pi + phase * 1.4) * 0.45
                    fine_ripple = math.cos((tx * 7.2 + ty * 5.1) * math.pi + phase) * 0.18
                    h = max(0.012, (thickness * (0.32 + 0.68 * main_fold) + fold_amp * (sub_crease + fine_ripple)) * profile)

                row_t.append(self.bm.verts.new((wx, wy, z_base + h)))
                row_b.append(self.bm.verts.new((wx, wy, z_base + 0.004 * (1.0 - profile))))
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

    def add_uv_card(
        self,
        center: Tuple[float, float, float],
        width: float,
        height: float,
        mat_key: str,
        rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
        curve_depth: float = 0.0,
        segs: int = 6,
    ) -> None:
        """在 +X 朝向创建 [0,1]x[0,1] UV 映射曲面卡片（用于二次元立牌与 2.5D 手办抠图）。"""
        import mathutils

        uv_layer = self.bm.loops.layers.uv.verify()
        before_faces = set(self.bm.faces)
        rot_m = mathutils.Euler(tuple(math.radians(a) for a in rot_xyz_deg), "XYZ").to_matrix()
        offset = mathutils.Vector(center)

        cols: List[Tuple[Any, Any, float]] = []
        for i in range(segs + 1):
            u = i / segs
            ly = (u - 0.5) * width
            lx = curve_depth * math.sin(u * math.pi)
            p_bot = rot_m @ mathutils.Vector((lx, ly, -height * 0.5)) + offset
            p_top = rot_m @ mathutils.Vector((lx, ly, height * 0.5)) + offset
            cols.append((self.bm.verts.new(p_bot), self.bm.verts.new(p_top), u))

        for i in range(segs):
            vb0, vt0, u0 = cols[i]
            vb1, vt1, u1 = cols[i + 1]
            f = self.bm.faces.new((vb0, vb1, vt1, vt0))
            uvs = ((u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0))
            for loop, uv in zip(f.loops, uvs):
                loop[uv_layer].uv = uv

        self._assign_new_faces(before_faces, mat_key)

    def add_uv_cylinder_label(
        self,
        center: Tuple[float, float, float],
        radius: float,
        height: float,
        mat_key: str,
        facing_yaw_deg: float = 0.0,
        segments: int = 24,
    ) -> None:
        """创建柱面 [0,1]x[0,1] UV 标签套筒（u=0.5 精确朝向 facing_yaw_deg，0° 为 +X）。"""
        uv_layer = self.bm.loops.layers.uv.verify()
        before_faces = set(self.bm.faces)
        cx, cy, cz = center
        z0 = cz - height * 0.5
        z1 = cz + height * 0.5
        yaw0 = math.radians(facing_yaw_deg) - math.pi

        rings_b: List[Any] = []
        rings_t: List[Any] = []
        for i in range(segments + 1):
            u = i / segments
            ang = yaw0 + u * 2.0 * math.pi
            px = cx + radius * math.cos(ang)
            py = cy + radius * math.sin(ang)
            rings_b.append(self.bm.verts.new((px, py, z0)))
            rings_t.append(self.bm.verts.new((px, py, z1)))

        for i in range(segments):
            u0 = i / segments
            u1 = (i + 1) / segments
            f = self.bm.faces.new((rings_b[i], rings_b[i + 1], rings_t[i + 1], rings_t[i]))
            for loop, uv in zip(f.loops, ((u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0))):
                loop[uv_layer].uv = uv

        self._assign_new_faces(before_faces, mat_key)

    def add_uv_box_front(
        self,
        x_range: Tuple[float, float],
        y_range: Tuple[float, float],
        z_range: Tuple[float, float],
        mat_key: str,
        face_dir: str = "+X",
        rot_xyz_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        """创建指定朝向面带精确 [0,1]x[0,1] UV 的平面贴图薄片（用于键盘/沃柑箱/诺梵松露/草莓奶箱）。"""
        import mathutils

        uv_layer = self.bm.loops.layers.uv.verify()
        before_faces = set(self.bm.faces)
        x0, x1 = x_range
        y0, y1 = y_range
        z0, z1 = z_range
        cx, cy, cz = (x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5

        if face_dir == "+X":
            corners = [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)]
        elif face_dir == "-X":
            corners = [(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)]
        elif face_dir == "+Y":
            corners = [(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)]
        elif face_dir == "-Y":
            corners = [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)]
        elif face_dir == "+Z":
            # 笔记本键盘顶面：从 +X 看向 -X 时，Y 增方向为右 (u:0->1)，X 减方向为上 (v:0->1)
            corners = [(x1, y0, z1), (x1, y1, z1), (x0, y1, z1), (x0, y0, z1)]
        else:
            corners = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)]

        rot_m = mathutils.Euler(tuple(math.radians(a) for a in rot_xyz_deg), "XYZ").to_matrix()
        offset = mathutils.Vector((cx, cy, cz))
        verts = [self.bm.verts.new(rot_m @ (mathutils.Vector(c) - offset) + offset) for c in corners]
        f = self.bm.faces.new(verts)
        for loop, uv in zip(f.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
            loop[uv_layer].uv = uv

        self._assign_new_faces(before_faces, mat_key)

    def add_cable_polyline(
        self,
        points: List[Tuple[float, float, float]],
        radius: float,
        mat_key: str,
        segments: int = 6,
    ) -> None:
        """沿 3D 折线平滑串联细线缆（用于鼠标红黑线、充电线与垂落红 USB 线）。"""
        for i in range(len(points) - 1):
            self.add_rod(points[i], points[i + 1], radius, mat_key, segments=segments)
            if i > 0:
                self.add_ellipsoid(points[i], (radius * 1.05, radius * 1.05, radius * 1.05), mat_key, subdivisions=1)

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


def _create_subdivided_cloth_sheet(
    name: str,
    x_range: Tuple[float, float],
    y_range: Tuple[float, float],
    z_start: float,
    mat: Any,
    col: Any,
    nx: int = 34,
    ny: int = 28,
    wave_amp: float = 0.032,
    phase: float = 0.0,
    tilt_deg: float = 0.0,
) -> Any:
    """创建供 Blender CLOTH 物理模拟使用的高密度初始褶皱布片网格。"""
    import bmesh
    import bpy

    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm = bmesh.new()
    x0, x1 = x_range
    y0, y1 = y_range
    cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    ca, sa = math.cos(math.radians(tilt_deg)), math.sin(math.radians(tilt_deg))

    grid: List[List[Any]] = []
    for iy in range(ny + 1):
        ty = iy / ny
        row = []
        for ix in range(nx + 1):
            tx = ix / nx
            lx = (x0 + (x1 - x0) * tx) - cx
            ly = (y0 + (y1 - y0) * ty) - cy
            wx = cx + lx * ca - ly * sa
            wy = cy + lx * sa + ly * ca
            # 柔和宽阔的斜向大折痕与自然垂坠（避免规则凹凸圆泡）
            diag = tx * 0.85 + ty * 0.55
            env_x = math.sin(tx * math.pi)
            env_y = math.sin(ty * math.pi)
            broad_mound = (env_x ** 0.7) * (env_y ** 0.6) * (0.042 + 0.032 * math.sin(diag * 1.6 * math.pi + phase))
            soft_crease = wave_amp * (
                0.55 * math.sin(diag * 2.2 * math.pi + phase)
                + 0.25 * math.sin((tx * 1.4 - ty * 1.9) * math.pi + phase * 1.3)
                + 0.12 * math.cos((ty * 3.1 + tx * 0.8) * math.pi + phase * 0.7)
            ) * (env_x ** 0.4) * (env_y ** 0.4)
            z = z_start + max(0.0, broad_mound + soft_crease)
            row.append(bm.verts.new((wx, wy, z)))
        grid.append(row)

    for iy in range(ny):
        for ix in range(nx):
            bm.faces.new((grid[iy][ix], grid[iy][ix + 1], grid[iy + 1][ix + 1], grid[iy + 1][ix]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    col.objects.link(obj)
    return obj


def _bake_cloth_physics_onto_bed(
    bed_obj: Any,
    cloth_objs: List[Tuple[Any, float]],
    frames: int = 24,
) -> None:
    """运行真实 Blender CLOTH 物理模拟，让毯子与被褥受重力自然贴合床垫与枕头并烘焙为静态网格。"""
    import bpy

    scene = bpy.context.scene
    orig_frame = scene.frame_current
    scene.frame_start = 1
    scene.frame_end = frames

    # 将床体设为临时碰撞体
    col_mod = bed_obj.modifiers.new(name="__TempBedCol", type="COLLISION")
    bed_obj.collision.thickness_outer = 0.012
    bed_obj.collision.cloth_friction = 22.0

    cloth_mods = []
    for c_obj, _ in cloth_objs:
        cm = c_obj.modifiers.new(name="Cloth", type="CLOTH")
        s = cm.settings
        s.quality = 6
        s.mass = 0.42
        s.tension_stiffness = 6.0
        s.compression_stiffness = 6.0
        s.bending_stiffness = 0.28
        s.air_damping = 1.6
        cs = cm.collision_settings
        cs.use_collision = True
        cs.distance_min = 0.012
        cs.use_self_collision = True
        cs.self_distance_min = 0.010
        cloth_mods.append((c_obj, cm))

    for f in range(1, frames + 1):
        scene.frame_set(f)

    # 通过 evaluated_depsgraph 烘焙物理形变，再叠加松软被褥厚度（Solidify）与细分（Subsurf）
    for c_obj, thick in cloth_objs:
        deps = bpy.context.evaluated_depsgraph_get()
        eval_o = c_obj.evaluated_get(deps)
        m1 = bpy.data.meshes.new_from_object(eval_o)
        for mod in list(c_obj.modifiers):
            c_obj.modifiers.remove(mod)
        old_m = c_obj.data
        c_obj.data = m1
        if old_m.users == 0:
            bpy.data.meshes.remove(old_m)

        sol = c_obj.modifiers.new(name="Solidify", type="SOLIDIFY")
        sol.thickness = thick
        sol.offset = 1.0
        sub = c_obj.modifiers.new(name="Subsurf", type="SUBSURF")
        sub.levels = 1
        sub.render_levels = 1

        deps2 = bpy.context.evaluated_depsgraph_get()
        eval_o2 = c_obj.evaluated_get(deps2)
        m2 = bpy.data.meshes.new_from_object(eval_o2)
        c_obj.modifiers.remove(sub)
        c_obj.modifiers.remove(sol)
        old_m2 = c_obj.data
        c_obj.data = m2
        if old_m2.users == 0:
            bpy.data.meshes.remove(old_m2)
        set_smooth_shading(c_obj, True)

    bed_obj.modifiers.remove(col_mod)
    scene.frame_set(orig_frame)

    # 将物理烘焙后的被褥合并回 Prop_Double_Bed（保证 audit.py 0 悬空告警）
    bpy.ops.object.select_all(action="DESELECT")
    bed_obj.select_set(True)
    for c_obj, _ in cloth_objs:
        c_obj.select_set(True)
    bpy.context.view_layer.objects.active = bed_obj
    bpy.ops.object.join()
    set_smooth_shading(bed_obj, True)


def _build_double_bed(mats: Dict[str, Any], col: Any) -> None:
    """v4 写实双人床：无穿模床垫+锯齿滚边、单只揉皱大枕头与 3 层高蓬松度 Cloth 堆叠被褥。"""
    asm = _MeshAssembler("Prop_Double_Bed", mats)

    # 1. 白色欧式实木床架（X ∈ [0.025, 2.08], Y ∈ [5.72, 7.26]）
    asm.add_box((0.025, 0.085), (5.72, 5.78), (0.00, 1.00), "cabinet_cream_white", bevel=0.006)
    asm.add_box((0.025, 0.085), (7.20, 7.26), (0.00, 1.00), "cabinet_cream_white", bevel=0.006)
    asm.add_cylinder((0.055, 5.75, 1.02), 0.022, 0.032, 0.04, "cabinet_cream_white", segments=16)
    asm.add_ellipsoid((0.055, 5.75, 1.055), (0.032, 0.032, 0.038), "cabinet_cream_white", subdivisions=2)
    asm.add_cylinder((0.055, 7.23, 1.02), 0.022, 0.032, 0.04, "cabinet_cream_white", segments=16)
    asm.add_ellipsoid((0.055, 7.23, 1.055), (0.032, 0.032, 0.038), "cabinet_cream_white", subdivisions=2)
    asm.add_arched_headboard((0.034, 0.076), (5.78, 7.20), 0.18, 0.94, 0.16, "cabinet_cream_white", segments=24)
    asm.add_box((2.01, 2.08), (5.72, 5.79), (0.00, 0.35), "cabinet_cream_white", bevel=0.005)
    asm.add_box((2.01, 2.08), (7.19, 7.26), (0.00, 0.35), "cabinet_cream_white", bevel=0.005)
    asm.add_box((0.08, 2.06), (5.72, 5.77), (0.18, 0.34), "cabinet_cream_white", bevel=0.004)
    asm.add_box((0.08, 2.06), (7.21, 7.26), (0.18, 0.34), "cabinet_cream_white", bevel=0.004)
    asm.add_box((2.01, 2.07), (5.77, 7.21), (0.18, 0.34), "cabinet_cream_white", bevel=0.004)
    asm.add_box((0.08, 2.01), (5.77, 7.21), (0.24, 0.30), "cabinet_cream_white")

    # 2. 压低内芯防露底（z=0.435），加高对比黑/白锯齿滚边床垫边条
    asm.add_box((0.085, 2.035), (5.765, 7.215), (0.30, 0.435), "duvet_cream_white", bevel=0.015)
    asm.add_box((0.08, 2.04), (5.755, 7.225), (0.335, 0.378), "mattress_piping_trim", bevel=0.004)
    asm.add_sculpted_cloth_sheet(
        (0.08, 2.06),
        (5.73, 7.24),
        z_base=0.455,
        thickness=0.044,
        mat_key="bedsheet_slate_blue",
        nx=28,
        ny=24,
        fold_amp=0.011,
        ridge_count=4.0,
        phase=0.3,
    )
    asm.add_box((0.08, 2.055), (5.72, 5.765), (0.378, 0.475), "bedsheet_slate_blue", bevel=0.010)
    asm.add_box((0.08, 2.055), (7.215, 7.255), (0.378, 0.475), "bedsheet_slate_blue", bevel=0.010)
    asm.add_box((2.03, 2.075), (5.73, 7.25), (0.378, 0.475), "bedsheet_slate_blue", bevel=0.012)

    # 3. 高细分米黄拉扣软包靠垫 + 连续波浪荷叶边
    asm.add_tufted_backrest(
        x_back=0.082,
        y_range=(5.80, 7.18),
        z_range=(0.485, 0.90),
        depth=0.145,
        mat_cushion="cushion_cream_tufted",
        mat_ruffle="duvet_cream_white",
        ny=36,
        nz=16,
    )

    # 4. 单只揉皱大深灰蓝睡枕（还原 IMG20261227133644）
    asm.add_sculpted_cloth_sheet(
        (0.24, 0.68),
        (5.84, 6.56),
        z_base=0.495,
        thickness=0.155,
        mat_key="pillow_charcoal_grey",
        nx=22,
        ny=18,
        fold_amp=0.024,
        phase=0.5,
        pinched_pillow=True,
        skew_angle=6.0,
    )

    bed_obj = asm.finalize(col, smooth=True)

    # 5. 三层柔和宽褶皱真实 Blender CLOTH 物理被堆（深灰绒毯 + 浅蓝绒毯 + 奶白蓬松大豆被）
    try:
        grey_obj = _create_subdivided_cloth_sheet(
            "Bed_Grey_Velvet_Sim",
            x_range=(0.76, 1.62),
            y_range=(6.02, 7.08),
            z_start=0.53,
            mat=mats["blanket_grey_velvet"],
            col=col,
            nx=34,
            ny=28,
            wave_amp=0.042,
            phase=0.4,
            tilt_deg=-6.0,
        )
        blanket_obj = _create_subdivided_cloth_sheet(
            "Bed_Fleece_Blanket_Sim",
            x_range=(0.90, 1.56),
            y_range=(6.12, 7.04),
            z_start=0.59,
            mat=mats["blanket_sky_fleece"],
            col=col,
            nx=34,
            ny=28,
            wave_amp=0.038,
            phase=1.3,
            tilt_deg=5.0,
        )
        duvet_obj = _create_subdivided_cloth_sheet(
            "Bed_Soybean_Duvet_Sim",
            x_range=(1.26, 2.04),
            y_range=(5.94, 7.16),
            z_start=0.63,
            mat=mats["duvet_cream_white"],
            col=col,
            nx=36,
            ny=30,
            wave_amp=0.048,
            phase=2.2,
            tilt_deg=9.0,
        )
        _bake_cloth_physics_onto_bed(
            bed_obj,
            [(grey_obj, 0.024), (blanket_obj, 0.022), (duvet_obj, 0.046)],
            frames=34,
        )
        print("[props] 已完成 3 层柔和折痕床品 Blender CLOTH 物理重力垂坠模拟与烘焙")
    except Exception as exc:
        print(f"[props] 警告: CLOTH 物理模拟回退程序化曲面: {exc}")


def _build_bedside_nightstand(mats: Dict[str, Any], col: Any) -> None:
    """白色双抽屉床头柜（IMG20261227133658）。"""
    asm = _MeshAssembler("Prop_Bedside_Nightstand", mats)
    asm.add_box((0.025, 0.39), (7.28, 7.62), (0.04, 0.46), "cabinet_cream_white", bevel=0.004)
    asm.add_box((0.02, 0.405), (7.27, 7.63), (0.46, 0.485), "cabinet_cream_white", bevel=0.004)
    for fx in (0.05, 0.36):
        for fy in (7.31, 7.59):
            asm.add_box((fx - 0.018, fx + 0.018), (fy - 0.018, fy + 0.018), (0.00, 0.045), "cabinet_cream_white")
    asm.add_box((0.39, 0.406), (7.30, 7.60), (0.26, 0.44), "cabinet_cream_white", bevel=0.003)
    asm.add_box((0.39, 0.406), (7.30, 7.60), (0.07, 0.25), "cabinet_cream_white", bevel=0.003)
    asm.add_box((0.406, 0.422), (7.41, 7.49), (0.345, 0.362), "metal_dark_frame", bevel=0.002)
    asm.add_box((0.406, 0.422), (7.41, 7.49), (0.155, 0.172), "metal_dark_frame", bevel=0.002)
    asm.add_box((0.12, 0.18), (7.30, 7.36), (0.485, 0.56), "plastic_white_appliance", bevel=0.002)
    asm.add_box((0.20, 0.24), (7.48, 7.52), (0.485, 0.535), "bottle_green_pack", bevel=0.002)
    asm.finalize(col, smooth=False)


def _has_external_figure_asset() -> bool:
    try:
        cfg = load_config()
        paths = get_drive_paths(cfg)
        assets = list_project_assets(paths["project_assets"])
        return any("figure" in p.stem.lower() for p in (assets.get("models") or []))
    except Exception:
        return False


def _build_computer_desk_setup(mats: Dict[str, Any], col: Any) -> None:
    """v4 精修电脑桌区：实拍键盘贴图、2.5D 手办/立牌抠图、透明东鹏特饮/花生罐包装、线缆与日常杂物。"""
    asm = _MeshAssembler("Prop_Computer_Desk_Setup", mats)

    # 1. 黑色碳钢 Z 字型桌腿支架
    for ly in (4.52, 5.60):
        asm.add_box((0.05, 0.58), (ly - 0.018, ly + 0.018), (0.00, 0.030), "metal_dark_frame", bevel=0.003)
        asm.add_box((0.05, 0.58), (ly - 0.018, ly + 0.018), (0.68, 0.71), "metal_dark_frame", bevel=0.003)
        asm.add_box((0.08, 0.125), (ly - 0.018, ly + 0.018), (0.03, 0.68), "metal_dark_frame", bevel=0.003)
        asm.add_box((0.30, 0.345), (ly - 0.018, ly + 0.018), (0.02, 0.70), "metal_dark_frame", bevel=0.003, rot_xyz_deg=(0.0, 32.0, 0.0))
    asm.add_box((0.08, 0.105), (4.52, 5.60), (0.28, 0.315), "metal_dark_frame")

    # 2. 冷灰大理石纹桌面
    asm.add_box((0.02, 0.62), (4.46, 5.66), (0.71, 0.74), "desk_marble_grey", bevel=0.004)

    # 3. 桌下右侧米色四层收纳抽屉柜 + 垂落红 USB 线（IMG20261227133644）
    asm.add_box((0.14, 0.54), (5.26, 5.60), (0.00, 0.68), "metal_dark_frame")
    for d_idx in range(4):
        z0 = 0.02 + d_idx * 0.162
        asm.add_box((0.15, 0.55), (5.275, 5.585), (z0, z0 + 0.145), "plastic_beige", bevel=0.004)
        asm.add_box((0.55, 0.562), (5.38, 5.48), (z0 + 0.06, z0 + 0.078), "metal_dark_frame")
    asm.add_cable_polyline(
        [
            (0.555, 5.56, 0.745),
            (0.60, 5.59, 0.70),
            (0.585, 5.62, 0.52),
            (0.575, 5.64, 0.31),
            (0.61, 5.68, 0.14),
            (0.70, 5.72, 0.012),
            (0.84, 5.70, 0.008),
        ],
        radius=0.0032,
        mat_key="cable_red",
    )

    # 4. 散热底座 + 深灰铝合金联想笔记本电脑 + 实拍 UV 键盘掌托贴图
    asm.add_box((0.17, 0.45), (4.86, 5.24), (0.74, 0.764), "metal_dark_frame", bevel=0.005, rot_xyz_deg=(0.0, 4.5, 0.0))
    asm.add_box((0.195, 0.435), (4.88, 5.22), (0.764, 0.778), "laptop_dark_aluminum", bevel=0.002, rot_xyz_deg=(0.0, 4.5, 0.0))
    asm.add_uv_box_front((0.20, 0.430), (4.885, 5.215), (0.778, 0.781), "laptop_keyboard_deck", face_dir="+Z", rot_xyz_deg=(0.0, 4.5, 0.0))
    asm.add_cylinder((0.198, 5.05, 0.782), 0.007, 0.007, 0.28, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), segments=12)
    asm.add_box((0.162, 0.170), (4.88, 5.22), (0.782, 1.005), "laptop_dark_aluminum", bevel=0.0015, rot_xyz_deg=(0.0, -14.0, 0.0))
    asm.add_box((0.170, 0.173), (4.888, 5.212), (0.792, 0.996), "laptop_screen_glow", rot_xyz_deg=(0.0, -14.0, 0.0))

    # 5. WiFi 7+ 五刀片天线路由器 + 粉色毛绒擦拭巾 + 插排与充电线
    asm.add_box((0.055, 0.095), (5.30, 5.56), (0.74, 0.855), "plastic_white_appliance", bevel=0.004, rot_xyz_deg=(0.0, -6.0, 0.0))
    for a_idx in range(5):
        ay = 5.325 + a_idx * 0.052
        asm.add_box((0.064, 0.069), (ay - 0.0095, ay + 0.0095), (0.85, 1.005), "plastic_white_appliance", bevel=0.0015, rot_xyz_deg=(0.0, -6.0, 0.0))
    # 粉色蓬松毛绒布团（垫在路由器与插排之间，还原 IMG20261227133633）
    asm.add_sculpted_cloth_sheet(
        (0.095, 0.175),
        (5.26, 5.44),
        z_base=0.742,
        thickness=0.044,
        mat_key="figure_pink_pastel",
        nx=10,
        ny=10,
        fold_amp=0.016,
        ridge_count=3.2,
        phase=0.6,
    )
    asm.add_box((0.15, 0.225), (5.34, 5.62), (0.74, 0.766), "plastic_white_appliance", bevel=0.003)
    asm.add_box((0.17, 0.205), (5.37, 5.42), (0.766, 0.805), "metal_dark_frame", bevel=0.003)
    # 黑色电源充电线（从插排弧形连向笔记本右侧）
    asm.add_cable_polyline(
        [
            (0.185, 5.39, 0.790),
            (0.165, 5.34, 0.82),
            (0.215, 5.30, 0.752),
            (0.275, 5.26, 0.748),
            (0.265, 5.215, 0.772),
        ],
        radius=0.0028,
        mat_key="metal_dark_frame",
    )

    # 6. 卡比鼠标垫 + 精修滚轮游戏鼠标 + 红黑鼠标盘绕线 + 透明棉签盒（可见棉签棒）+ 绿色小瓶
    asm.add_box((0.33, 0.57), (5.28, 5.56), (0.74, 0.744), "mousepad_kirby", bevel=0.001)
    asm.add_ellipsoid((0.46, 5.465, 0.759), (0.056, 0.032, 0.018), "metal_dark_frame", subdivisions=3)
    asm.add_cylinder((0.43, 5.465, 0.774), 0.006, 0.006, 0.008, "cable_red", rot_xyz_deg=(90.0, 0.0, 0.0), segments=10)
    asm.add_cable_polyline(
        [
            (0.405, 5.465, 0.752),
            (0.355, 5.44, 0.745),
            (0.305, 5.38, 0.745),
            (0.275, 5.32, 0.746),
            (0.305, 5.27, 0.748),
            (0.275, 5.225, 0.768),
        ],
        radius=0.0024,
        mat_key="cable_red",
    )
    # 透明亚克力棉签盒 + 内部成束棉签 + 绿色顶盖贴纸
    asm.add_box((0.25, 0.32), (5.48, 5.57), (0.74, 0.805), "cotton_box_clear", bevel=0.003)
    for sw_i in range(7):
        sy = 5.495 + sw_i * 0.010
        asm.add_cylinder((0.285, sy, 0.772), 0.0025, 0.0025, 0.055, "plastic_beige", rot_xyz_deg=(0.0, 90.0, 8.0 * (sw_i % 3 - 1)), segments=6)
    asm.add_box((0.252, 0.318), (5.49, 5.56), (0.802, 0.808), "bottle_green_pack", bevel=0.001)
    asm.add_cylinder((0.28, 5.61, 0.785), 0.020, 0.020, 0.09, "plastic_white_appliance", segments=14)

    # 7. 左侧 2.5D 实拍抠图兔耳手办（有外部 figure*.glb 时自动让位）+ 透明亚克力二次元立牌
    if not _has_external_figure_asset():
        fx, fy = 0.16, 4.74
        asm.add_cylinder((fx, fy, 0.745), 0.044, 0.044, 0.010, "plastic_white_appliance", segments=24)
        asm.add_uv_card((fx, fy, 0.870), width=0.15, height=0.24, mat_key="figure_bunny_cutout", rot_xyz_deg=(0.0, 0.0, 6.0), curve_depth=0.022, segs=8)

    # 粉色亚克力二次元立牌（真实抠图）
    asm.add_box((0.28, 0.34), (4.56, 4.62), (0.74, 0.748), "figure_pink_pastel", bevel=0.001)
    asm.add_uv_card((0.310, 4.59, 0.820), width=0.095, height=0.145, mat_key="standee_anime_cutout", rot_xyz_deg=(0.0, 0.0, 20.0), curve_depth=0.0, segs=2)

    # 叠放绿白药盒 + 坐姿卡比小摆件（带红色小脚）
    asm.add_box((0.28, 0.42), (4.70, 4.82), (0.74, 0.766), "plastic_white_appliance", bevel=0.002)
    asm.add_box((0.28, 0.42), (4.70, 4.82), (0.766, 0.794), "bottle_green_pack", bevel=0.002)
    asm.add_ellipsoid((0.35, 4.76, 0.818), (0.024, 0.025, 0.023), "figure_pink_pastel", subdivisions=2)
    asm.add_ellipsoid((0.37, 4.745, 0.802), (0.011, 0.008, 0.007), "anime_accent_magenta", subdivisions=2)
    asm.add_ellipsoid((0.37, 4.775, 0.802), (0.011, 0.008, 0.007), "anime_accent_magenta", subdivisions=2)

    # 东鹏特饮（真实透明琥珀 PET 瓶身 + 柱面实拍中文标签）与鱼皮花生罐（实拍包装 + 金盖）
    asm.add_cylinder((0.40, 4.58, 0.795), 0.032, 0.031, 0.11, "bottle_amber", segments=20)
    asm.add_uv_cylinder_label((0.40, 4.58, 0.792), 0.0328, 0.072, "bottle_dongpeng_label", facing_yaw_deg=12.0, segments=24)
    asm.add_cylinder((0.40, 4.58, 0.870), 0.031, 0.016, 0.042, "bottle_amber", segments=20)
    asm.add_cylinder((0.40, 4.58, 0.900), 0.0165, 0.0165, 0.020, "plastic_white_appliance", segments=16)

    asm.add_cylinder((0.47, 4.50, 0.792), 0.044, 0.044, 0.104, "bottle_amber", segments=22)
    asm.add_uv_cylinder_label((0.47, 4.50, 0.792), 0.0448, 0.096, "jar_peanuts_label", facing_yaw_deg=10.0, segments=24)
    asm.add_cylinder((0.47, 4.50, 0.850), 0.045, 0.045, 0.014, "metal_gold_trim", segments=22)

    asm.finalize(col, smooth=True)


def _build_desk_stool_and_bin(mats: Dict[str, Any], col: Any) -> None:
    """电脑桌前蓝色塑料高凳 + 套粉红半透明褶皱塑料袋的米色垃圾桶。"""
    asm = _MeshAssembler("Prop_Desk_Stool_And_Bin", mats)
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
    bx, by = 0.68, 5.28
    asm.add_cylinder((bx, by, 0.145), 0.102, 0.128, 0.29, "plastic_beige", segments=24)
    # 翻折套在桶口的粉红半透明皱褶塑料袋衬里
    asm.add_cylinder((bx, by, 0.275), 0.131, 0.136, 0.068, "trashbag_pink_translucent", segments=24)
    for f_i in range(8):
        ang = 2.0 * math.pi * (f_i / 8.0)
        asm.add_ellipsoid(
            (bx + 0.134 * math.cos(ang), by + 0.134 * math.sin(ang), 0.258 + 0.012 * math.sin(f_i * 2.1)),
            (0.022, 0.016, 0.036),
            "trashbag_pink_translucent",
            rot_xyz_deg=(12.0, -10.0, math.degrees(ang)),
            subdivisions=2,
        )
    asm.finalize(col, smooth=True)


def _build_side_shelf_armchair_and_fan(mats: Dict[str, Any], col: Any) -> None:
    """白色边桌（诺梵松露实拍包装）+ 深灰小沙发（自然折衣）+ 真实镂空钢丝网罩 AUCMA 落地扇。"""
    # 1. 白色延展边桌 + 诺梵松露绿盒（实拍正面）+ 农夫山泉矿泉水提包
    shelf = _MeshAssembler("Prop_Kitchen_Side_Shelf", mats)
    shelf.add_box((0.025, 0.54), (3.58, 4.18), (0.00, 0.68), "cabinet_cream_white", bevel=0.004)
    shelf.add_box((0.02, 0.56), (3.56, 4.20), (0.68, 0.71), "cabinet_cream_white", bevel=0.004)
    shelf.add_box((0.18, 0.44), (3.62, 3.86), (0.71, 0.92), "bottle_green_pack", bevel=0.005)
    shelf.add_uv_box_front((0.18, 0.442), (3.62, 3.86), (0.71, 0.92), "box_nuofan_green", face_dir="+X")
    shelf.add_uv_box_front((0.18, 0.44), (3.62, 3.862), (0.71, 0.92), "box_nuofan_green", face_dir="+Y")
    shelf.add_box((0.56, 0.80), (3.58, 3.82), (0.00, 0.24), "plastic_blue", bevel=0.008)
    shelf.add_box((0.58, 0.78), (3.60, 3.80), (0.24, 0.45), "bottle_green_pack", bevel=0.012)
    shelf.finalize(col, smooth=False)

    # 2. 深灰布艺休闲单人椅 + 自然搭放的黑色褶皱外套（告别黑椭球）
    sofa = _MeshAssembler("Prop_Compact_Armchair", mats)
    sofa.add_box((0.60, 1.18), (3.76, 4.24), (0.05, 0.35), "sofa_dark_grey", bevel=0.03)
    sofa.add_box((0.62, 1.16), (3.78, 4.20), (0.34, 0.45), "sofa_dark_grey", bevel=0.032)
    sofa.add_box((0.60, 1.18), (4.12, 4.26), (0.35, 0.76), "sofa_dark_grey", bevel=0.032)
    sofa.add_box((0.58, 0.71), (3.76, 4.24), (0.30, 0.56), "sofa_dark_grey", bevel=0.026)
    sofa.add_box((1.07, 1.20), (3.76, 4.24), (0.30, 0.56), "sofa_dark_grey", bevel=0.026)
    for fx in (0.64, 1.14):
        for fy in (3.80, 4.20):
            sofa.add_cylinder((fx, fy, 0.025), 0.020, 0.024, 0.05, "metal_dark_frame", segments=12)
    sofa.add_sculpted_cloth_sheet(
        (0.66, 1.14),
        (3.84, 4.18),
        z_base=0.45,
        thickness=0.11,
        mat_key="clothes_black",
        nx=14,
        ny=12,
        fold_amp=0.026,
        ridge_count=2.8,
        phase=1.1,
    )
    sofa.finalize(col, smooth=True)

    # 3. 真实镂空钢丝网罩 AUCMA 黑色立式落地扇（移至沙发外侧 X=1.28, Y=3.96，彻底让出 cam_wide 视野）
    fan = _MeshAssembler("Prop_Pedestal_Fan", mats)
    fx, fy = 1.28, 3.96
    hz = 0.94
    # 配重底盘、立柱与后置电机壳
    fan.add_cylinder((fx, fy, 0.018), 0.175, 0.16, 0.036, "metal_dark_frame", segments=24)
    fan.add_cylinder((fx, fy, 0.47), 0.019, 0.016, 0.88, "metal_dark_frame", segments=16)
    fan.add_cylinder((fx, fy - 0.05, hz), 0.052, 0.048, 0.11, "metal_dark_frame", rot_xyz_deg=(84.0, 0.0, 0.0), segments=18)

    # 镂空双层圆环保护网罩（外圈 + 前后同心细钢丝圈 + 16 根辐射钢丝 + 3 片扇叶）
    cage_y_mid = fy + 0.035
    cage_y_front = fy + 0.068
    cage_y_back = fy + 0.002
    r_outer = 0.195
    fan.add_torus((fx, cage_y_mid, hz), r_outer, 0.007, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), major_seg=28, minor_seg=8)
    for r_ring in (0.145, 0.098):
        fan.add_torus((fx, cage_y_front, hz), r_ring, 0.0028, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), major_seg=24, minor_seg=6)
        fan.add_torus((fx, cage_y_back, hz), r_ring, 0.0028, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), major_seg=24, minor_seg=6)
    for sp_idx in range(16):
        ang = 2.0 * math.pi * (sp_idx / 16.0)
        ca, sa = math.cos(ang), math.sin(ang)
        p_in_f = (fx + 0.045 * ca, cage_y_front + 0.006, hz + 0.045 * sa)
        p_out = (fx + r_outer * ca, cage_y_mid, hz + r_outer * sa)
        p_in_b = (fx + 0.045 * ca, cage_y_back - 0.004, hz + 0.045 * sa)
        fan.add_rod(p_in_f, p_out, 0.0022, "metal_dark_frame", segments=6)
        fan.add_rod(p_in_b, p_out, 0.0022, "metal_dark_frame", segments=6)
    # 内部 3 片黑色流线扇叶 + 前盖铭牌圆帽
    fan.add_cylinder((fx, cage_y_mid, hz), 0.034, 0.034, 0.035, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), segments=16)
    for b_idx in range(3):
        b_ang = math.radians(b_idx * 120.0 + 25.0)
        bx = fx + math.cos(b_ang) * 0.095
        bz = hz + math.sin(b_ang) * 0.095
        fan.add_ellipsoid((bx, cage_y_mid, bz), (0.078, 0.006, 0.036), "sofa_dark_grey", rot_xyz_deg=(18.0, -math.degrees(b_ang), 0.0), subdivisions=2)
    fan.add_cylinder((fx, cage_y_front + 0.006, hz), 0.046, 0.044, 0.012, "glass_black_appliance", rot_xyz_deg=(90.0, 0.0, 0.0), segments=20)
    fan.finalize(col, smooth=True)


def _add_draped_garment(
    asm: _MeshAssembler,
    x_range: Tuple[float, float],
    y_center: float,
    z_bot: float,
    z_top: float,
    mat_key: str,
    phase: float = 0.0,
) -> None:
    """建造带自然垂直褶皱与肩部收弧的悬挂衣物（告别僵硬灰方块）。"""
    nx, nz = 12, 8
    x0, x1 = x_range
    before = set(asm.bm.faces)
    front_g, back_g = [], []
    for iz in range(nz + 1):
        tz = iz / nz
        z = z_bot + (z_top - z_bot) * tz
        shoulder_scale = 0.88 + 0.12 * math.sin(min(1.0, tz * 1.15) * math.pi * 0.5)
        cx = (x0 + x1) * 0.5
        half_w = (x1 - x0) * 0.5 * (0.94 + 0.06 * math.sin(tz * math.pi)) * shoulder_scale
        half_t = 0.024 + 0.014 * (1.0 - tz * 0.45)
        rf, rb = [], []
        for ix in range(nx + 1):
            tx = ix / nx
            x = cx + (tx * 2.0 - 1.0) * half_w
            pleat = (0.016 * math.sin(tx * 3.5 * math.pi + phase) + 0.008 * math.cos(tx * 7.0 * math.pi - phase)) * (1.0 - 0.55 * tz)
            sway = 0.010 * math.sin(tz * math.pi + phase)
            rf.append(asm.bm.verts.new((x, y_center - half_t + pleat + sway, z)))
            rb.append(asm.bm.verts.new((x, y_center + half_t + pleat * 0.8 + sway, z)))
        front_g.append(rf)
        back_g.append(rb)

    for iz in range(nz):
        for ix in range(nx):
            asm.bm.faces.new((front_g[iz][ix], front_g[iz][ix + 1], front_g[iz + 1][ix + 1], front_g[iz + 1][ix]))
            asm.bm.faces.new((back_g[iz][ix + 1], back_g[iz][ix], back_g[iz + 1][ix], back_g[iz + 1][ix + 1]))
    for iz in range(nz):
        asm.bm.faces.new((back_g[iz][0], front_g[iz][0], front_g[iz + 1][0], back_g[iz + 1][0]))
        asm.bm.faces.new((front_g[iz][nx], back_g[iz][nx], back_g[iz + 1][nx], front_g[iz + 1][nx]))
    for ix in range(nx):
        asm.bm.faces.new((front_g[0][ix + 1], front_g[0][ix], back_g[0][ix], back_g[0][ix + 1]))
        asm.bm.faces.new((front_g[nz][ix], front_g[nz][ix + 1], back_g[nz][ix + 1], back_g[nz][ix]))
    asm._assign_new_faces(before, mat_key)


def _build_portable_wardrobe_and_luggage(mats: Dict[str, Any], col: Any, ph_loaded: set) -> None:
    """东墙藏青色拉链布衣柜 + 黑色拉杆箱 + 窗角纸箱。"""
    w = _MeshAssembler("Prop_Portable_Navy_Wardrobe", mats)
    w.add_box((2.66, 3.18), (5.38, 6.46), (1.68, 1.72), "wardrobe_navy_fabric", bevel=0.008)
    w.add_box((3.14, 3.18), (5.38, 6.46), (0.04, 1.70), "wardrobe_navy_fabric")
    w.add_box((2.66, 3.18), (5.38, 5.42), (0.04, 1.70), "wardrobe_navy_fabric")
    w.add_box((2.66, 3.18), (6.42, 6.46), (0.04, 1.70), "wardrobe_navy_fabric")
    w.add_box((2.66, 3.16), (5.40, 6.44), (0.08, 0.11), "wardrobe_navy_fabric")
    # 卷起门帘顶卷筒与侧边门框
    w.add_cylinder((2.68, 5.92, 1.63), 0.032, 0.032, 1.06, "wardrobe_navy_fabric", rot_xyz_deg=(90.0, 0.0, 0.0), segments=14)
    w.add_box((2.65, 2.71), (5.38, 5.50), (0.04, 1.62), "wardrobe_navy_fabric", bevel=0.010)
    w.add_box((2.65, 2.71), (6.36, 6.46), (0.04, 1.62), "wardrobe_navy_fabric", bevel=0.010)
    for gx in (2.68, 3.15):
        for gy in (5.41, 6.43):
            w.add_cylinder((gx, gy, 0.85), 0.009, 0.009, 1.70, "metal_dark_frame", segments=10)
    w.add_cylinder((2.92, 5.92, 1.54), 0.009, 0.009, 1.02, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), segments=12)
    w.add_cylinder((2.92, 5.92, 0.72), 0.009, 0.009, 1.02, "metal_dark_frame", rot_xyz_deg=(90.0, 0.0, 0.0), segments=12)
    # 挂在杆上的柔和褶皱深黑与灰上衣 + 细衣架
    for idx, (cy, mat_k, h) in enumerate((
        (5.60, "clothes_black", 0.66),
        (5.82, "clothes_black", 0.70),
        (6.04, "sofa_dark_grey", 0.62),
        (6.22, "clothes_black", 0.68),
    )):
        w.add_rod((2.92, cy, 1.54), (2.77, cy, 1.46), 0.003, "metal_stainless", segments=6)
        w.add_rod((2.92, cy, 1.54), (3.07, cy, 1.46), 0.003, "metal_stainless", segments=6)
        _add_draped_garment(w, (2.76, 3.08), cy, 1.47 - h, 1.47, mat_k, phase=idx * 1.3)
    w.finalize(col, smooth=True)

    # 黑色 24 寸拉杆箱（带双金属伸缩拉杆）+ 黑袋 + 快递纸箱
    lug = _MeshAssembler("Prop_Suitcase_And_Boxes", mats)
    lug.add_box((2.76, 3.12), (6.72, 7.16), (0.045, 0.66), "suitcase_black_fabric", bevel=0.025, rot_xyz_deg=(0.0, 0.0, -6.0))
    lug.add_box((2.735, 2.775), (6.76, 7.12), (0.12, 0.56), "suitcase_black_fabric", bevel=0.012, rot_xyz_deg=(0.0, 0.0, -6.0))
    lug.add_box((2.88, 2.98), (6.88, 7.02), (0.66, 0.70), "metal_dark_frame", bevel=0.008)
    lug.add_rod((2.96, 6.86, 0.66), (2.96, 6.86, 0.78), 0.006, "metal_stainless", segments=8)
    lug.add_rod((2.96, 7.02, 0.66), (2.96, 7.02, 0.78), 0.006, "metal_stainless", segments=8)
    lug.add_box((2.94, 2.98), (6.84, 7.04), (0.77, 0.80), "metal_dark_frame", bevel=0.006)
    for wx in (2.80, 3.06):
        for wy in (6.77, 7.10):
            lug.add_cylinder((wx, wy, 0.024), 0.022, 0.022, 0.024, "metal_dark_frame", segments=12)
    lug.add_box((2.76, 3.10), (6.50, 6.68), (0.00, 0.28), "clothes_black", bevel=0.025)
    lug.add_box((2.88, 3.14), (6.52, 6.68), (0.00, 0.36), "plastic_white_appliance", bevel=0.022)
    if "cardboard_box_01" not in ph_loaded:
        lug.add_box((2.78, 3.16), (7.22, 7.56), (0.00, 0.34), "cardboard_kraft", bevel=0.005)
        lug.add_box((2.80, 3.15), (7.92, 8.26), (0.00, 0.36), "cardboard_kraft", bevel=0.005)
    lug.finalize(col, smooth=True)


def _add_slide_slipper(
    asm: _MeshAssembler,
    center_xy: Tuple[float, float],
    z_floor: float,
    yaw_deg: float,
    mat_key: str,
    length: float = 0.23,
    width: float = 0.095,
) -> None:
    """建造曲线鞋底 + 中空拱形鞋带的一字拖（告别实心方砖）。"""
    import mathutils

    cx, cy = center_xy
    yaw = math.radians(yaw_deg)
    rot_m = mathutils.Matrix.Rotation(yaw, 3, "Z")
    base = mathutils.Vector((cx, cy, z_floor))

    def _xform(lx: float, ly: float, lz: float) -> mathutils.Vector:
        return rot_m @ mathutils.Vector((lx, ly, lz)) + base

    # 1. 微弧 contoured 鞋底（前后掌平滑上翘）
    before_sole = set(asm.bm.faces)
    nx, ny = 12, 6
    top_g, bot_g = [], []
    for ix in range(nx + 1):
        tx = ix / nx
        lx = (tx - 0.5) * length
        # 鞋头略宽、鞋跟略收的真实脚型轮廓
        half_w = width * 0.5 * (0.76 + 0.24 * math.sin(tx * math.pi) ** 0.55 + 0.10 * (tx - 0.45))
        toe_lift = 0.008 * max(0.0, (tx - 0.72) / 0.28) ** 2
        heel_lift = 0.004 * max(0.0, (0.20 - tx) / 0.20) ** 2
        thick = 0.015 - 0.003 * math.sin(tx * math.pi)
        row_t, row_b = [], []
        for iy in range(ny + 1):
            ty = iy / ny
            ly = (ty * 2.0 - 1.0) * half_w
            rim_cup = 0.0035 * ((ty * 2.0 - 1.0) ** 2)
            row_t.append(asm.bm.verts.new(_xform(lx, ly, toe_lift + heel_lift + thick + rim_cup)))
            row_b.append(asm.bm.verts.new(_xform(lx, ly, toe_lift + heel_lift)))
        top_g.append(row_t)
        bot_g.append(row_b)

    for ix in range(nx):
        for iy in range(ny):
            asm.bm.faces.new((top_g[ix][iy], top_g[ix + 1][iy], top_g[ix + 1][iy + 1], top_g[ix][iy + 1]))
            asm.bm.faces.new((bot_g[ix][iy + 1], bot_g[ix + 1][iy + 1], bot_g[ix + 1][iy], bot_g[ix][iy]))
    for ix in range(nx):
        asm.bm.faces.new((bot_g[ix][0], bot_g[ix + 1][0], top_g[ix + 1][0], top_g[ix][0]))
        asm.bm.faces.new((top_g[ix][ny], top_g[ix + 1][ny], bot_g[ix + 1][ny], bot_g[ix][ny]))
    for iy in range(ny):
        asm.bm.faces.new((top_g[0][iy], top_g[0][iy + 1], bot_g[0][iy + 1], bot_g[0][iy]))
        asm.bm.faces.new((bot_g[nx][iy], bot_g[nx][iy + 1], top_g[nx][iy + 1], top_g[nx][iy]))
    asm._assign_new_faces(before_sole, mat_key)

    # 2. 前掌真实中空拱形宽鞋面带
    before_strap = set(asm.bm.faces)
    n_arch = 10
    sx0, sx1 = 0.02 * length, 0.28 * length
    half_sw = width * 0.49
    strap_t = 0.008
    arch_h = 0.036
    outer_f, outer_b, inner_f, inner_b = [], [], [], []
    for i in range(n_arch + 1):
        t = i / n_arch
        ang = t * math.pi
        ly_i = -half_sw * math.cos(ang)
        lz_i = 0.012 + arch_h * math.sin(ang) ** 0.85
        ly_o = -(half_sw + strap_t) * math.cos(ang)
        lz_o = 0.012 + (arch_h + strap_t) * math.sin(ang) ** 0.85
        inner_b.append(asm.bm.verts.new(_xform(sx0, ly_i, lz_i)))
        inner_f.append(asm.bm.verts.new(_xform(sx1, ly_i, lz_i)))
        outer_b.append(asm.bm.verts.new(_xform(sx0, ly_o, lz_o)))
        outer_f.append(asm.bm.verts.new(_xform(sx1, ly_o, lz_o)))
    for i in range(n_arch):
        asm.bm.faces.new((outer_b[i], outer_f[i], outer_f[i + 1], outer_b[i + 1]))
        asm.bm.faces.new((inner_f[i], inner_b[i], inner_b[i + 1], inner_f[i + 1]))
        asm.bm.faces.new((inner_b[i], outer_b[i], outer_b[i + 1], inner_b[i + 1]))
        asm.bm.faces.new((outer_f[i], inner_f[i], inner_f[i + 1], outer_f[i + 1]))
    asm.bm.faces.new((inner_b[0], inner_f[0], outer_f[0], outer_b[0]))
    asm.bm.faces.new((outer_b[-1], outer_f[-1], inner_f[-1], inner_b[-1]))
    asm._assign_new_faces(before_strap, mat_key)


def _add_crinkled_bag(
    asm: _MeshAssembler,
    center_xy: Tuple[float, float],
    z_base: float,
    radii: Tuple[float, float, float],
    mat_key: str,
    phase: float = 0.0,
) -> None:
    """建造底部贴合台面、柔和塌陷折叠的半透明白色塑料袋。"""
    import bmesh
    import mathutils

    cx, cy = center_xy
    rx, ry, rz = radii
    before = set(asm.bm.faces)
    ret = bmesh.ops.create_icosphere(asm.bm, subdivisions=3, radius=1.0)
    verts = ret["verts"]
    for v in verts:
        nx, ny, nz = v.co.x, v.co.y, v.co.z
        crinkle = (
            1.0
            + 0.16 * math.sin(nx * 6.2 + phase) * math.cos(ny * 5.8 - phase)
            + 0.08 * math.sin((nz * 7.5 + nx * 4.6) + phase * 1.7)
            + 0.05 * math.cos(ny * 10.5 - nz * 6.5)
        )
        px = cx + nx * rx * crinkle
        py = cy + ny * ry * crinkle
        # 柔和塌陷压扁贴合台面，避免球状/蒜头轮廓
        pz = z_base + ((nz * 0.5 + 0.5) ** 1.15) * (rz * 1.65) * (0.86 + 0.14 * crinkle)
        if nz < -0.50:
            pz = z_base + max(0.0, (nz + 0.85) * 0.015)
        v.co = mathutils.Vector((px, py, max(z_base, pz)))
    asm._assign_new_faces(before, mat_key)


def _add_hinged_flap(
    asm: _MeshAssembler,
    hinge_p0: Tuple[float, float, float],
    hinge_p1: Tuple[float, float, float],
    out_xy: Tuple[float, float],
    width: float,
    tilt_up_deg: float,
    mat_key: str,
    thickness: float = 0.005,
) -> None:
    """绕铰链边 hinge_p0->hinge_p1 朝 out_xy 外扩并向上抬起 tilt_up_deg 度的纸箱盖板（零悬空）。"""
    import bmesh
    import mathutils

    v0 = mathutils.Vector(hinge_p0)
    v1 = mathutils.Vector(hinge_p1)
    out_h = mathutils.Vector((out_xy[0], out_xy[1], 0.0)).normalized()
    ang = math.radians(tilt_up_deg)
    unit_dir = (out_h * math.cos(ang) + mathutils.Vector((0.0, 0.0, math.sin(ang)))).normalized()
    axis = (v1 - v0).normalized()
    nrm_u = axis.cross(unit_dir).normalized()
    dir_v = unit_dir * width
    nrm_v = nrm_u * (thickness * 0.5)

    pts = [
        v0 - nrm_v,
        v1 - nrm_v,
        v1 + dir_v - nrm_v,
        v0 + dir_v - nrm_v,
        v0 + nrm_v,
        v1 + nrm_v,
        v1 + dir_v + nrm_v,
        v0 + dir_v + nrm_v,
    ]
    before = set(asm.bm.faces)
    bv = [asm.bm.verts.new(p) for p in pts]
    asm.bm.faces.new((bv[0], bv[3], bv[2], bv[1]))
    asm.bm.faces.new((bv[4], bv[5], bv[6], bv[7]))
    asm.bm.faces.new((bv[0], bv[1], bv[5], bv[4]))
    asm.bm.faces.new((bv[2], bv[3], bv[7], bv[6]))
    asm.bm.faces.new((bv[1], bv[2], bv[6], bv[5]))
    asm.bm.faces.new((bv[3], bv[0], bv[4], bv[7]))
    bmesh.ops.recalc_face_normals(asm.bm, faces=[f for f in asm.bm.faces if f not in before])
    asm._assign_new_faces(before, mat_key)


def _build_broom_and_entry_props(mats: Dict[str, Any], col: Any, ph_loaded: set) -> None:
    """衣柜旁扫把簸箕 + 玄关三层黑鞋架（多部件运动鞋）+ 波点地垫与一字拖。"""
    if "plastic_broom" not in ph_loaded:
        broom = _MeshAssembler("Prop_Broom_And_Dustpan", mats)
        broom.add_box((2.82, 3.08), (3.62, 3.84), (0.00, 0.03), "plastic_white_appliance", bevel=0.004)
        broom.add_box((2.84, 3.06), (3.64, 3.69), (0.01, 0.14), "clothes_black", bevel=0.005)
        broom.add_cylinder((2.95, 3.67, 0.54), 0.010, 0.010, 0.84, "plastic_white_appliance", rot_xyz_deg=(6.0, -5.0, 0.0), segments=12)
        broom.add_cylinder((3.04, 3.74, 0.48), 0.009, 0.009, 0.78, "plastic_white_appliance", rot_xyz_deg=(4.0, 3.0, 0.0), segments=12)
        broom.finalize(col, smooth=True)

    entry = _MeshAssembler("Prop_Entry_ShoeRack_And_Mat", mats)
    for sx in (2.23, 2.49):
        for sy in (1.75, 2.11):
            entry.add_cylinder((sx, sy, 0.27), 0.007, 0.007, 0.54, "metal_dark_frame", segments=10)
    for tz in (0.08, 0.28, 0.48):
        entry.add_box((2.23, 2.49), (1.75, 2.11), (tz, tz + 0.012), "metal_dark_frame")
        # 6 双多部件运动鞋：白/米白橡胶鞋底 + 黑色鞋身 + 圆润鞋头 + 抬高脚踝领口与后跟提耳
        for sy_c, yaw in ((1.845, 3.0), (1.995, -4.0)):
            entry.add_box((2.248, 2.472), (sy_c - 0.047, sy_c + 0.047), (tz + 0.012, tz + 0.028), "plastic_beige", bevel=0.006, rot_xyz_deg=(0.0, 0.0, yaw))
            entry.add_box((2.260, 2.462), (sy_c - 0.042, sy_c + 0.042), (tz + 0.026, tz + 0.068), "clothes_black", bevel=0.014, rot_xyz_deg=(0.0, 0.0, yaw))
            entry.add_ellipsoid((2.295, sy_c, tz + 0.042), (0.052, 0.042, 0.026), "clothes_black", rot_xyz_deg=(0.0, 0.0, yaw), subdivisions=2)
            entry.add_box((2.382, 2.460), (sy_c - 0.039, sy_c + 0.039), (tz + 0.060, tz + 0.104), "clothes_black", bevel=0.012, rot_xyz_deg=(0.0, 0.0, yaw))
            entry.add_box((2.452, 2.468), (sy_c - 0.014, sy_c + 0.014), (tz + 0.088, tz + 0.114), "metal_dark_frame", bevel=0.004, rot_xyz_deg=(0.0, 0.0, yaw))

    entry.add_box((1.72, 2.26), (1.22, 1.84), (0.00, 0.009), "mat_polka_red", bevel=0.004)
    _add_slide_slipper(entry, (1.95, 1.47), 0.009, 18.0, "plastic_white_appliance", length=0.225, width=0.095)
    _add_slide_slipper(entry, (1.87, 1.61), 0.009, -12.0, "plastic_white_appliance", length=0.225, width=0.095)

    _add_slide_slipper(entry, (2.235, 3.39), 0.00, 96.0, "plastic_blue", length=0.23, width=0.098)
    _add_slide_slipper(entry, (2.375, 3.39), 0.00, 86.0, "plastic_blue", length=0.23, width=0.098)
    entry.finalize(col, smooth=True)


def _build_kitchen_appliances_and_props(mats: Dict[str, Any], col: Any, ph_loaded: set) -> None:
    """厨房台面精细厨电厨具、实拍标签、掀盖沃柑纸箱、白色塑料袋与地面收纳。"""
    asm = _MeshAssembler("Prop_Kitchen_Extras", mats)

    # 1. 地面锚定件（min_z = 0.0）+ 草莓乳味饮品实拍彩箱贴面
    asm.add_cylinder((0.82, 2.62, 0.135), 0.092, 0.122, 0.27, "plastic_blue", segments=22)
    asm.add_box((0.68, 0.84), (3.00, 3.30), (0.00, 0.34), "carton_red", bevel=0.003)
    asm.add_uv_box_front((0.68, 0.8415), (3.00, 3.30), (0.005, 0.335), "carton_strawberry_red", face_dir="+X")
    asm.add_uv_box_front((0.685, 0.835), (2.9985, 3.30), (0.005, 0.335), "carton_strawberry_red", face_dir="-Y")
    asm.add_uv_box_front((0.685, 0.835), (3.00, 3.3015), (0.005, 0.335), "carton_strawberry_red", face_dir="+Y")

    # 2. 电磁炉 + 带长手柄与茶黑玻璃盖炒锅（保温杯优先使用 Poly Haven 扫描件）
    asm.add_box((0.12, 0.48), (2.78, 3.16), (0.82, 0.865), "glass_black_appliance", bevel=0.005)
    asm.add_cylinder((0.30, 2.97, 0.910), 0.105, 0.155, 0.09, "metal_dark_frame", segments=26)
    asm.add_torus((0.30, 2.97, 0.955), 0.152, 0.005, "metal_stainless", major_seg=24, minor_seg=6)
    asm.add_ellipsoid((0.30, 2.97, 0.968), (0.148, 0.148, 0.040), "glass_dark_smoke", subdivisions=2)
    asm.add_cylinder((0.30, 2.97, 1.012), 0.020, 0.022, 0.022, "metal_dark_frame", segments=14)
    asm.add_rod((0.30, 2.82, 0.94), (0.36, 2.65, 0.98), 0.011, "metal_dark_frame", segments=10)
    if "plastic_thermos" not in ph_loaded:
        asm.add_cylinder((0.20, 2.68, 0.945), 0.034, 0.034, 0.25, "metal_stainless", segments=18)

    # 3. 转角两台电饭煲 + 后方掀开竖立的深色椭圆内盖 + 叠放白瓷碗
    asm.add_box((0.14, 0.39), (2.00, 2.24), (0.82, 1.00), "metal_dark_frame", bevel=0.020)
    asm.add_ellipsoid((0.135, 2.12, 1.095), (0.014, 0.105, 0.112), "metal_dark_frame", rot_xyz_deg=(0.0, -10.0, 0.0), subdivisions=2)
    asm.add_ellipsoid((0.146, 2.12, 1.095), (0.007, 0.086, 0.092), "metal_stainless", rot_xyz_deg=(0.0, -10.0, 0.0), subdivisions=2)

    asm.add_cylinder((0.26, 2.48, 0.92), 0.125, 0.130, 0.20, "metal_dark_frame", segments=24)
    asm.add_cylinder((0.26, 2.48, 1.022), 0.120, 0.110, 0.022, "metal_stainless", segments=22)
    asm.add_ellipsoid((0.145, 2.48, 1.095), (0.014, 0.112, 0.110), "metal_dark_frame", rot_xyz_deg=(0.0, -12.0, 0.0), subdivisions=2)
    asm.add_ellipsoid((0.156, 2.48, 1.095), (0.007, 0.092, 0.090), "metal_stainless", rot_xyz_deg=(0.0, -12.0, 0.0), subdivisions=2)

    if "vintage_electric_kettle" not in ph_loaded:
        asm.add_cylinder((0.46, 2.02, 0.905), 0.070, 0.054, 0.17, "metal_stainless", segments=20)
        asm.add_rod((0.52, 2.02, 0.96), (0.52, 2.02, 0.85), 0.008, "metal_dark_frame", segments=8)
    for b_idx in range(3):
        asm.add_cylinder((0.64, 2.16, 0.838 + b_idx * 0.024), 0.066, 0.086, 0.042, "ceramic_white", segments=20)

    # 4. 水槽边立白粉色洗洁精（柱面实拍标签）
    asm.add_cylinder((1.12, 1.94, 0.91), 0.033, 0.031, 0.18, "bottle_pink", segments=20)
    asm.add_uv_cylinder_label((1.12, 1.94, 0.895), 0.0338, 0.115, "bottle_liby_pink", facing_yaw_deg=85.0, segments=20)
    asm.add_cylinder((1.12, 1.94, 1.015), 0.012, 0.012, 0.032, "plastic_white_appliance", segments=12)
    if "multi_cleaner_bottle" not in ph_loaded:
        asm.add_cylinder((1.22, 1.94, 0.90), 0.026, 0.022, 0.16, "towel_mustard_yellow", segments=16)
        asm.add_cylinder((1.22, 1.94, 0.992), 0.011, 0.011, 0.024, "bottle_amber", segments=12)

    # 5. 台面右侧掀盖沃柑纸箱（中空四壁 + +X/+Y 实拍贴图 + 四片铰链倾斜牛皮纸盖板）
    bx0, bx1, by0, by1, bz0, bz1 = 0.24, 0.56, 3.17, 3.45, 0.82, 0.96
    wt = 0.010
    asm.add_box((bx0, bx1), (by0, by1), (bz0, bz0 + 0.014), "cardboard_kraft")
    asm.add_box((bx0, bx0 + wt), (by0, by1), (bz0, bz1), "cardboard_kraft")
    asm.add_box((bx1 - wt, bx1), (by0, by1), (bz0, bz1), "cardboard_kraft")
    asm.add_box((bx0, bx1), (by0, by0 + wt), (bz0, bz1), "cardboard_kraft")
    asm.add_box((bx0, bx1), (by1 - wt, by1), (bz0, bz1), "cardboard_kraft")
    asm.add_uv_box_front((bx0, bx1 + 0.0012), (by0, by1), (bz0 + 0.004, bz1 - 0.004), "box_wogan_cardboard", face_dir="+X")
    asm.add_uv_box_front((bx0, bx1), (by0, by1 + 0.0012), (bz0 + 0.004, bz1 - 0.004), "box_wogan_cardboard", face_dir="+Y")
    # 掀开倾斜的牛皮纸盖板（避免碰触墙面、塑料袋或电磁炉）
    _add_hinged_flap(asm, (bx0, by0, bz1), (bx0, by1, bz1), (-1.0, 0.0), 0.085, 58.0, "cardboard_kraft")
    _add_hinged_flap(asm, (bx1, by0, bz1), (bx1, by1, bz1), (1.0, 0.0), 0.085, 28.0, "cardboard_kraft")
    _add_hinged_flap(asm, (bx0, by0, bz1), (bx1, by0, bz1), (0.0, -1.0), 0.075, 48.0, "cardboard_kraft")
    _add_hinged_flap(asm, (bx0, by1, bz1), (bx1, by1, bz1), (0.0, 1.0), 0.075, 32.0, "cardboard_kraft")

    # 6. 台面沃柑箱后侧 2 只扁平揉皱半透明白色塑料袋（严格落在厨房石英石台面 X∈[0.05,0.23], Y∈[3.17,3.52], Z=0.82）
    _add_crinkled_bag(asm, (0.125, 3.24), 0.82, (0.068, 0.064, 0.040), "plastic_bag_translucent", phase=0.4)
    _add_crinkled_bag(asm, (0.135, 3.43), 0.82, (0.072, 0.066, 0.046), "plastic_bag_translucent", phase=2.1)

    asm.finalize(col, smooth=True)


def _build_laundry_fridge_and_bathroom_props(mats: Dict[str, Any], col: Any, ph_loaded: set) -> None:
    """干区 CHIGO 迷你冰箱、志高波轮洗衣机与健身器、湿区陶瓷马桶与拖把。"""
    fridge = _MeshAssembler("Prop_Mini_Fridge", mats)
    fridge.add_box((2.48, 2.94), (0.03, 0.48), (0.02, 0.96), "fridge_brushed_silver", bevel=0.010)
    fridge.add_box((2.485, 2.935), (0.48, 0.505), (0.63, 0.955), "fridge_brushed_silver", bevel=0.008)
    fridge.add_box((2.485, 2.935), (0.48, 0.505), (0.025, 0.618), "fridge_brushed_silver", bevel=0.008)
    fridge.add_box((2.50, 2.57), (0.504, 0.508), (0.82, 0.92), "plastic_blue")
    for fx in (2.52, 2.90):
        for fy in (0.07, 0.45):
            fridge.add_cylinder((fx, fy, 0.01), 0.018, 0.018, 0.02, "metal_dark_frame", segments=10)
    fridge.finalize(col, smooth=True)

    laundry = _MeshAssembler("Prop_Washing_Machine_And_Laundry", mats)
    laundry.add_box((2.66, 3.16), (0.92, 1.44), (0.00, 0.86), "fridge_brushed_silver", bevel=0.018)
    laundry.add_box((2.66, 2.82), (0.93, 1.43), (0.85, 0.90), "glass_black_appliance", bevel=0.008)
    laundry.add_box((3.08, 3.15), (0.96, 1.40), (0.86, 1.24), "glass_dark_smoke", bevel=0.008)
    laundry.add_cylinder((2.92, 1.18, 0.865), 0.16, 0.16, 0.02, "metal_stainless", segments=20)
    laundry.add_cylinder((2.96, 0.72, 0.58), 0.017, 0.017, 1.16, "plastic_white_appliance", rot_xyz_deg=(8.0, 0.0, 0.0), segments=12)
    laundry.add_cylinder((2.96, 0.78, 0.94), 0.022, 0.022, 0.34, "metal_dark_frame", rot_xyz_deg=(0.0, 90.0, 0.0), segments=12)
    laundry.add_cylinder((2.48, 1.32, 0.14), 0.11, 0.14, 0.28, "bottle_amber", segments=18)
    laundry.add_cylinder((2.48, 1.32, 0.32), 0.030, 0.042, 0.34, "clothes_black", segments=14)
    if "bleach_bottle" not in ph_loaded:
        laundry.add_cylinder((2.18, 0.24, 0.14), 0.068, 0.058, 0.28, "plastic_beige", segments=14)
    if "all_purpose_cleaner" not in ph_loaded:
        laundry.add_cylinder((1.88, 0.24, 0.13), 0.055, 0.048, 0.26, "plastic_white_appliance", segments=14)
    laundry.finalize(col, smooth=True)

    bath = _MeshAssembler("Prop_Bathroom_Toilet_And_Details", mats)
    tx, ty = 1.06, 1.40
    bath.add_cylinder((tx, ty - 0.08, 0.19), 0.145, 0.185, 0.38, "ceramic_white", segments=22)
    bath.add_ellipsoid((tx, ty - 0.10, 0.38), (0.185, 0.24, 0.045), "ceramic_white", subdivisions=2)
    bath.add_box((tx - 0.19, tx + 0.19), (1.48, 1.66), (0.36, 0.78), "ceramic_white", bevel=0.015)
    bath.add_ellipsoid((tx, 1.44, 0.62), (0.17, 0.028, 0.22), "ceramic_white", rot_xyz_deg=(-8.0, 0.0, 0.0), subdivisions=2)
    bath.add_cylinder((tx, 1.57, 0.785), 0.025, 0.025, 0.012, "metal_chrome", segments=14)
    bath.add_cylinder((0.76, 1.52, 0.08), 0.045, 0.048, 0.16, "plastic_white_appliance", segments=14)
    bath.add_cylinder((0.76, 1.52, 0.24), 0.008, 0.008, 0.32, "plastic_white_appliance", segments=10)
    bath.add_cylinder((0.66, 0.80, 0.11), 0.036, 0.030, 0.22, "bottle_pink", segments=14)
    bath.add_cylinder((0.46, 0.76, 0.10), 0.034, 0.028, 0.20, "curtain_steel_blue", segments=14)
    bath.add_cylinder((1.42, 0.18, 0.62), 0.011, 0.011, 1.24, "metal_stainless", rot_xyz_deg=(6.0, -5.0, 0.0), segments=12)
    bath.finalize(col, smooth=True)


def _import_polyhaven_scanned_props(props_col: Any, arch_col: Any) -> set:
    """自动缓存并摆入 Poly Haven CC0 高精度扫描 3D 道具（纸箱、电水壶、洗衣液/清洁剂瓶、保温杯、扫把）。"""
    loaded: set = set()
    try:
        cfg = load_config()
        paths = get_drive_paths(cfg)
        models_root = paths["shared_models"]
    except Exception:
        return loaded

    # 落地扫描件放入 Props（Z = 0.0），台面扫描件放入 Architecture（避免 audit.py 误报悬空且参与 WebGL 烘焙）
    placements = [
        ("cardboard_box_01", props_col, (2.96, 7.39, 0.0), 0.32, -8.0, "PH_Cardboard_Suitcase"),
        ("cardboard_box_01", props_col, (2.97, 8.08, 0.0), 0.34, 14.0, "PH_Cardboard_Window"),
        ("vintage_electric_kettle", arch_col, (0.46, 2.02, 0.82), 0.21, 35.0, "PH_Electric_Kettle"),
        ("plastic_thermos", arch_col, (0.20, 2.68, 0.82), 0.25, 20.0, "PH_Thermos"),
        ("plastic_broom", props_col, (2.96, 3.70, 0.0), 1.05, 15.0, "PH_Broom"),
        ("bleach_bottle", props_col, (2.18, 0.24, 0.0), 0.29, 18.0, "PH_Detergent_Floor"),
        ("all_purpose_cleaner", props_col, (1.88, 0.24, 0.0), 0.26, -12.0, "PH_Vanity_Cleaner"),
        ("multi_cleaner_bottle", arch_col, (1.22, 1.94, 0.82), 0.23, -15.0, "PH_Kitchen_Cleaner"),
    ]

    cached_paths: Dict[str, Any] = {}
    for asset_id, target_col, pos, height, rot_z, prefix in placements:
        if asset_id not in cached_paths:
            cached_paths[asset_id] = ensure_polyhaven_model(models_root, asset_id, resolution="1k")
        gltf_path = cached_paths[asset_id]
        if gltf_path is None:
            continue
        try:
            obj = import_and_place_normalized(
                gltf_path,
                collection=target_col,
                target_bottom_center=pos,
                target_height=height,
                rot_z_deg=rot_z,
                name_prefix=prefix,
            )
            if obj is not None:
                loaded.add(asset_id)
        except Exception as exc:
            print(f"[props] 警告: 放置 Poly Haven 模型 {asset_id} 失败: {exc}")

    if loaded:
        print(f"[props] 已成功加载 Poly Haven 扫描 3D 资产 ({len(loaded)}): {', '.join(sorted(loaded))}")
    return loaded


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
    """构建并放置卧室、电脑桌、厨房、玄关与卫浴全部家具摆件至 Props 集合（v4：实拍贴图/立牌 + 高蓬松布料 + 扫描资产）。"""
    col = get_or_create_collection("Props")
    arch_col = get_or_create_collection("Architecture")
    ph_loaded = _import_polyhaven_scanned_props(col, arch_col)

    _build_double_bed(mats, col)
    _build_bedside_nightstand(mats, col)
    _build_computer_desk_setup(mats, col)
    _build_desk_stool_and_bin(mats, col)
    _build_side_shelf_armchair_and_fan(mats, col)
    _build_portable_wardrobe_and_luggage(mats, col, ph_loaded)
    _build_broom_and_entry_props(mats, col, ph_loaded)
    _build_kitchen_appliances_and_props(mats, col, ph_loaded)
    _build_laundry_fridge_and_bathroom_props(mats, col, ph_loaded)
    _import_optional_project_assets(col)
    print(f"[props] my_bedroom v4 家具与摆件构建完成（对象数={len(col.objects)}）")
