# -*- coding: UTF-8 -*-
"""
按照指定 UAV 任务序列绘制三维地形环境下的多无人机避障飞行路线。

输入：distance.xlsx，包含 start、end、start_coordinate、end_coordinate 列。
输出：uav_routes_obstacle_avoidance.png

任务序列说明：
- UAV1: 停在仓库 Sp0，不飞行
- UAV2: Sp0 -> Sp3 -> Sp7 -> Sp1 -> Sp9 -> Sp8 -> Sp4 -> Sp0
- UAV3: Sp0 -> Sp10 -> Sp2 -> Sp6 -> Sp5

依赖：numpy pandas matplotlib scipy openpyxl
"""

from __future__ import annotations

import ast
import math
import os
import time
from typing import Dict, Iterable, List, Tuple

import numpy as np
import pandas as pd

# 使用 Agg 后端，Linux/服务器/无图形界面环境也可以直接保存图片
import matplotlib.pyplot as plt
plt.rcParams['font.family'] = 'SimHei'
import matplotlib
matplotlib.use('Qt5Agg')
import matplotlib.pyplot as plt
from scipy.interpolate import RegularGridInterpolator, make_interp_spline

# 中文显示：如果本机没有 SimHei，会自动回退到默认字体
plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "Arial Unicode MS", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


# =========================
# 1. 固定配置
# =========================
DISTANCE_FILE = "distance.xlsx"
OUTPUT_FIG = "uav_routes_obstacle_avoidance.png"

# 你给定的任务执行序列拆分后对应的 UAV 路径
UAV_ROUTES = {
    "UAV1": [0],
    "UAV2": [0, 3, 7, 1, 9, 8, 4, 0],
    "UAV3": [0, 10, 2, 6, 5],
}

# 每架 UAV 一种颜色
UAV_COLORS = {
    "UAV1": "black",
    "UAV2": "crimson",
    "UAV3": "royalblue",
}

# PSO 参数：保持与你原脚本基本一致
NUM_PARTICLES = 50
NUM_WAYPOINTS = 6
MAX_ITER = 40
C1 = 1.8
C2 = 1.8
W_MIN = 0.4
W_MAX = 0.9

# 平滑曲线采样点数量
SMOOTH_POINTS = 120

# 距离地形的安全高度，原脚本 smooth_path 中使用的是 terrain_z + 0.3
SAFE_CLEARANCE = 0.3

# 仅用于绘图显示的高度偏移，避免曲线被半透明地形表面遮住；不参与距离计算
PLOT_Z_OFFSET = 1.2

# 固定随机种子可保证每次画出来的路径一致；不需要固定时可改成 None
RANDOM_SEED = 42


# =========================
# 2. 地形生成：沿用你的脚本
# =========================
def generate_terrain():
    x = y = np.linspace(0, 100, 100)
    X, Y = np.meshgrid(x, y)
    Z = np.zeros_like(X)

    peak_params = [
        (70, 70, 40, 15, 15, 0),
        (13, 52, 34, 8, 8, 0),
        (27, 24, 28, 10, 8, 0),
        (40, 50, 35, 5, 5, 0),
        (30, 79, 40, 8, 8, 0),
        (70, 25, 25, 4, 5, 0),
    ]

    for x0, y0, h, wx, wy, angle in peak_params:
        theta = np.radians(angle)
        a = np.cos(theta) ** 2 / (2 * wx ** 2) + np.sin(theta) ** 2 / (2 * wy ** 2)
        b = np.sin(2 * theta) / (4 * wx ** 2) - np.sin(2 * theta) / (4 * wy ** 2)
        c = np.sin(theta) ** 2 / (2 * wx ** 2) + np.cos(theta) ** 2 / (2 * wy ** 2)
        Z += h * np.exp(-(a * (X - x0) ** 2 + c * (Y - y0) ** 2 + 2 * b * (X - x0) * (Y - y0)))

    terrain_interp = RegularGridInterpolator(
        (x, y), Z, method="linear", bounds_error=False, fill_value=None
    )
    return X, Y, Z, terrain_interp


def terrain_height(interp, x: float, y: float) -> float:
    return float(interp(np.array([[x, y]]))[0])


# =========================
# 3. 从 distance.xlsx 还原 Sp0-Sp10 坐标
# =========================
def parse_coordinate(value) -> np.ndarray:
    """把 distance.xlsx 中类似 '[8.0, 65.0, 0.046]' 的坐标转成 numpy 数组。"""
    if isinstance(value, np.ndarray):
        arr = value.astype(float)
    elif isinstance(value, (list, tuple)):
        arr = np.array(value, dtype=float)
    elif isinstance(value, str):
        arr = np.array(ast.literal_eval(value), dtype=float)
    else:
        raise ValueError(f"无法解析坐标：{value!r}")

    if arr.shape[0] != 3:
        raise ValueError(f"坐标必须是三维 [x, y, z]，当前为：{arr}")
    return arr


def load_points_from_distance(distance_file: str) -> Dict[int, np.ndarray]:
    df = pd.read_excel(distance_file)

    required_cols = {"start", "end", "start_coordinate", "end_coordinate"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"{distance_file} 缺少必要列：{missing}")

    points: Dict[int, np.ndarray] = {}
    for _, row in df.iterrows():
        start_name = str(row["start"])
        end_name = str(row["end"])

        if start_name.startswith("Sp"):
            idx = int(start_name.replace("Sp", ""))
            points[idx] = parse_coordinate(row["start_coordinate"])

        if end_name.startswith("Sp"):
            idx = int(end_name.replace("Sp", ""))
            points[idx] = parse_coordinate(row["end_coordinate"])

    route_nodes = sorted({node for route in UAV_ROUTES.values() for node in route})
    lack_nodes = [node for node in route_nodes if node not in points]
    if lack_nodes:
        raise ValueError(f"distance.xlsx 中没有找到这些节点坐标：{lack_nodes}")

    return points


# =========================
# 4. PSO 避障路径规划：沿用并整理你的脚本逻辑
# =========================
def decode_path(particle: np.ndarray, start_point: np.ndarray, end_point: np.ndarray) -> np.ndarray:
    waypoints = np.array(particle).reshape(-1, 3)
    return np.vstack([start_point, waypoints, end_point])


def initialize_pso(num_particles: int, num_waypoints: int,
                   start_point: np.ndarray, end_point: np.ndarray,
                   interp) -> np.ndarray:
    particles = []
    for _ in range(num_particles):
        waypoints = []
        for t in np.linspace(0, 1, num_waypoints + 2)[1:-1]:
            px = (1 - t) * start_point[0] + t * end_point[0] + np.random.normal(0, 0.3)
            py = (1 - t) * start_point[1] + t * end_point[1] + np.random.normal(0, 0.3)
            px = float(np.clip(px, 0, 100))
            py = float(np.clip(py, 0, 100))
            pz = terrain_height(interp, px, py) + SAFE_CLEARANCE + 0.05 * np.random.normal()
            waypoints.extend([px, py, max(pz, SAFE_CLEARANCE)])
        particles.append(waypoints)
    return np.array(particles, dtype=float)


def calculate_fitness(particle: np.ndarray, start_point: np.ndarray,
                      end_point: np.ndarray, interp) -> float:
    path = decode_path(particle, start_point, end_point)
    segments = np.diff(path, axis=0)
    path_length = float(np.sum(np.linalg.norm(segments, axis=1)))

    terrain_penalty = 0.0
    boundary_penalty = 0.0
    for point in path:
        px, py, pz = point
        if px < 0 or px > 100 or py < 0 or py > 100:
            boundary_penalty += 1000.0
            px = float(np.clip(px, 0, 100))
            py = float(np.clip(py, 0, 100))

        min_z = terrain_height(interp, px, py) + SAFE_CLEARANCE
        if pz < min_z:
            terrain_penalty += 50.0 * (min_z - pz) ** 2

    angle_penalty = 0.0
    angles = []
    for i in range(1, len(path) - 1):
        v1 = path[i] - path[i - 1]
        v2 = path[i + 1] - path[i]
        n1 = np.linalg.norm(v1)
        n2 = np.linalg.norm(v2)
        if n1 > 1e-12 and n2 > 1e-12:
            cos_angle = np.dot(v1, v2) / (n1 * n2)
            angles.append(np.arccos(np.clip(cos_angle, -1, 1)))
    if angles:
        angle_penalty = float(np.mean(angles))

    return path_length + terrain_penalty + boundary_penalty + angle_penalty


def pso_path_planning(start_point: np.ndarray, end_point: np.ndarray, interp) -> Tuple[np.ndarray, float]:
    particles = initialize_pso(NUM_PARTICLES, NUM_WAYPOINTS, start_point, end_point, interp)
    velocities = np.random.uniform(-0.5, 0.5, size=particles.shape)

    pbest_positions = particles.copy()
    pbest_fitness = np.array([
        calculate_fitness(p, start_point, end_point, interp) for p in particles
    ])
    gbest_position = pbest_positions[np.argmin(pbest_fitness)].copy()
    gbest_fitness = float(np.min(pbest_fitness))

    for it in range(MAX_ITER):
        current_w = W_MAX - (W_MAX - W_MIN) * it / MAX_ITER
        for i in range(NUM_PARTICLES):
            r1, r2 = np.random.rand(2, NUM_WAYPOINTS * 3)
            velocities[i] = (
                current_w * velocities[i]
                + C1 * r1 * (pbest_positions[i] - particles[i])
                + C2 * r2 * (gbest_position - particles[i])
            )
            velocities[i] = np.clip(velocities[i], -1, 1)
            particles[i] += velocities[i]

            # 限制 x/y 不越界；z 不强行截断，靠惩罚项优化
            particles[i][0::3] = np.clip(particles[i][0::3], 0, 100)
            particles[i][1::3] = np.clip(particles[i][1::3], 0, 100)

            current_fitness = calculate_fitness(particles[i], start_point, end_point, interp)
            if current_fitness < pbest_fitness[i]:
                pbest_positions[i] = particles[i].copy()
                pbest_fitness[i] = current_fitness

        now_best = float(np.min(pbest_fitness))
        if now_best < gbest_fitness:
            gbest_position = pbest_positions[np.argmin(pbest_fitness)].copy()
            gbest_fitness = now_best

    return decode_path(gbest_position, start_point, end_point), gbest_fitness


def smooth_path(path: np.ndarray, interp) -> Tuple[np.ndarray, float]:
    """对 PSO 离散路径进行三次样条平滑，并修正低于地形的点。"""
    extended_path = np.vstack([
        path[0], path[0], path[0], path[0],
        path,
        path[-1], path[-1], path[-1], path[-1],
    ])

    t = np.linspace(0, 1, len(extended_path))
    spline_x = make_interp_spline(t, extended_path[:, 0], k=3)
    spline_y = make_interp_spline(t, extended_path[:, 1], k=3)
    spline_z = make_interp_spline(t, extended_path[:, 2], k=3)

    tt = np.linspace(t[4], t[-5], SMOOTH_POINTS)
    sx = spline_x(tt)
    sy = spline_y(tt)
    sz = spline_z(tt)

    corrected = []
    for x_val, y_val, z_val in zip(sx, sy, sz):
        x_val = float(np.clip(x_val, 0, 100))
        y_val = float(np.clip(y_val, 0, 100))
        min_z = terrain_height(interp, x_val, y_val) + SAFE_CLEARANCE
        corrected.append([x_val, y_val, max(float(z_val), min_z)])
    corrected = np.array(corrected)

    # 二次平滑，得到最终曲线
    new_t = np.linspace(0, 1, len(corrected))
    final_tt = np.linspace(0, 1, SMOOTH_POINTS)
    final_x = make_interp_spline(new_t, corrected[:, 0], k=3)(final_tt)
    final_y = make_interp_spline(new_t, corrected[:, 1], k=3)(final_tt)
    final_z = make_interp_spline(new_t, corrected[:, 2], k=3)(final_tt)

    final_path = np.column_stack([final_x, final_y, final_z])
    for i in range(len(final_path)):
        final_path[i, 0] = np.clip(final_path[i, 0], 0, 100)
        final_path[i, 1] = np.clip(final_path[i, 1], 0, 100)
        min_z = terrain_height(interp, final_path[i, 0], final_path[i, 1]) + SAFE_CLEARANCE
        final_path[i, 2] = max(final_path[i, 2], min_z)

    total_length = float(np.sum(np.linalg.norm(np.diff(final_path, axis=0), axis=1)))
    return final_path, total_length


# =========================
# 5. 逐 UAV 规划路径并绘图
# =========================
def route_to_segments(route: List[int]) -> Iterable[Tuple[int, int]]:
    for a, b in zip(route[:-1], route[1:]):
        yield a, b


def plan_all_routes(points: Dict[int, np.ndarray], interp):
    planned = {}
    for uav_name, route in UAV_ROUTES.items():
        planned[uav_name] = []
        if len(route) <= 1:
            continue

        print(f"\n===== {uav_name}: {' -> '.join('Sp' + str(i) for i in route)} =====")
        for seg_idx, (a, b) in enumerate(route_to_segments(route), start=1):
            print(f"规划第 {seg_idx} 段：Sp{a} -> Sp{b}")
            raw_path, fitness = pso_path_planning(points[a], points[b], interp)
            smooth, distance = smooth_path(raw_path, interp)
            planned[uav_name].append({
                "start": a,
                "end": b,
                "raw_path": raw_path,
                "smooth_path": smooth,
                "fitness": fitness,
                "distance": distance,
            })
            print(f"  平滑后飞行距离：{distance:.3f}")
    return planned


def plot_routes(points: Dict[int, np.ndarray], planned, X, Y, Z, output_fig: str):
    fig = plt.figure(figsize=(13, 10))
    ax = fig.add_subplot(111, projection="3d")

    # 地形环境
    surf = ax.plot_surface(
        X, Y, Z,
        cmap="terrain",
        rstride=2,
        cstride=2,
        alpha=0.58,
        linewidth=0,
        antialiased=True,
    )
    fig.colorbar(surf, ax=ax, shrink=0.55, aspect=12, pad=0.08, label="Elevation")

    # 绘制所有任务点
    route_nodes = sorted({node for route in UAV_ROUTES.values() for node in route})
    for node in route_nodes:
        p = points[node]
        if node == 0:
            ax.scatter(p[0], p[1], p[2] + 1.0, color="gold", edgecolor="black",
                       marker="*", s=260, label="Depot / Sp0", depthshade=False)
        else:
            ax.scatter(p[0], p[1], p[2] + 0.8, color="limegreen", edgecolor="black",
                       marker="o", s=85, depthshade=False)
        ax.text(p[0], p[1], p[2] + 3.0, f"Sp{node}", fontsize=9)

    # UAV1 停在仓库
    depot = points[0]
    ax.scatter(depot[0], depot[1], depot[2] + 5.0,
               color=UAV_COLORS["UAV1"], marker="^", s=90,
               label="UAV1 stays at Sp0", depthshade=False)

    # 绘制 UAV2 / UAV3 的避障曲线
    for uav_name, segs in planned.items():
        if not segs:
            continue
        color = UAV_COLORS[uav_name]
        first_label = True
        for seg in segs:
            path = seg["smooth_path"]
            label = f"{uav_name} route" if first_label else None
            ax.plot(path[:, 0], path[:, 1], path[:, 2] + PLOT_Z_OFFSET,
                    color=color, linewidth=3.2, label=label)
            first_label = False

            # 可选：画出 PSO 的中间控制点，方便看避障规划结果
            raw = seg["raw_path"]
            ax.scatter(raw[1:-1, 0], raw[1:-1, 1], raw[1:-1, 2] + PLOT_Z_OFFSET,
                       color=color, s=12, alpha=0.35, depthshade=False)

    ax.set_xlabel("X", fontsize=12)
    ax.set_ylabel("Y", fontsize=12)
    ax.set_zlabel("Z", fontsize=12)
    ax.set_xlim(0, 105)
    ax.set_ylim(0, 105)
    ax.set_zlim(0, 90)
    ax.set_title("Multi-UAV Obstacle-Avoidance Flight Routes", fontsize=15)
    ax.view_init(elev=30, azim=-58)
    ax.grid(False)
    ax.legend(loc="upper left", fontsize=10)

    plt.tight_layout()
    fig.savefig(output_fig, dpi=300, bbox_inches="tight")
    print(f"\n图片已保存：{os.path.abspath(output_fig)}")

    # 如果你本机有图形界面，也可以取消下一行注释直接显示
    plt.show()


def main():
    if RANDOM_SEED is not None:
        np.random.seed(RANDOM_SEED)

    start_time = time.perf_counter()

    if not os.path.exists(DISTANCE_FILE):
        raise FileNotFoundError(f"没有找到 {DISTANCE_FILE}，请把脚本和 distance.xlsx 放在同一目录下。")

    points = load_points_from_distance(DISTANCE_FILE)
    X, Y, Z, terrain_interp = generate_terrain()

    planned = plan_all_routes(points, terrain_interp)
    plot_routes(points, planned, X, Y, Z, OUTPUT_FIG)

    elapsed = time.perf_counter() - start_time
    print(f"总耗时：{elapsed:.2f} 秒")


if __name__ == "__main__":
    main()
