from __future__ import annotations

import time

"""
Route-based MILP solver for the uploaded cold-chain VRP variant.

Why this formulation?
---------------------
Your original script has state-dependent travel time and energy:
- speed = speed_empty - alpha * current_load
- outbound fuel rate = vfuel_base + beta * current_load
- service at a customer = unload + pickup + remain_time
- customer satisfaction depends on delivery-complete time

Direct arc-based MILP would require heavy linearization of d / (v - alpha*w).
For the very small target instance (10 orders, 3 heterogeneous vehicles), a
route-based exact decomposition is cleaner:

1) For each vehicle and each order subset, enumerate all non-dominated feasible
   routes exactly with DP (respecting your script semantics).
2) Use a true MILP master problem to choose at most one route for each vehicle
   and cover every order exactly once.

So this is a genuine solver model with explicit binary variables and explicit
constraints, while still preserving your current script semantics.

Dependencies
------------
- Python >= 3.10
- openpyxl
- numpy
- scipy (for scipy.optimize.milp / HiGHS)

Run examples
------------
python milp_route_solver_cold_chain.py --data data.zip --mode weighted --theta 0.5
python milp_route_solver_cold_chain.py --data data --mode lexicographic
"""

from dataclasses import dataclass
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Tuple
import argparse
import heapq
import json
import math
import os
import shutil
import tempfile
import zipfile

import numpy as np
import openpyxl
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import csc_matrix, vstack

# ps_env.py alignment constants
DISTANCE_SCALE_KM_PER_UNIT = 0.1
BATTERY_SWAP_TIME_MIN = 5.0
RANGE_CONSTRAINT_PENALTY = 10000.0


# =========================
# Data structures
# =========================

@dataclass(frozen=True)
class OrderTask:
    order_id: int
    address: str
    buy_total: float
    back_total: float
    desired_start: float
    desired_end: float
    accept_early: float
    accept_late: float
    remain_time: float
    buyitem_raw: Dict[str, float]
    nback_raw: Dict[str, float]


@dataclass(frozen=True)
class VehicleSpec:
    vid: int
    vtype: str
    capacity: float
    speed_empty: float
    vcost: float
    vfix: float
    vfuel_base: float
    vrange: float


@dataclass
class SolverConfig:
    # match current script by default
    service_time_per_ton: float = 3.0
    depot_loading_time_per_ton: float = 3.0
    speed_load_coeff: float = 0.1
    leg_fuel_load_coeff: float = 0.01
    return_fuel_load_coeff: float = 0.1
    fuel_price_per_L: float = 0.5
    theta: float = 0.5
    min_speed: float = 1e-6
    strict_return_fuel_formula: bool = True
    strict_script_satisfaction: bool = True
    undirected_graph: bool = True
    cost_tolerance_for_lexicographic: float = 1e-9


@dataclass
class Label:
    time_after_service_and_wait: float
    move_fuel_L: float
    sat_sum: float
    distance: float
    remaining_range: float
    range_penalty: float
    swap_time_total: float
    swap_count: int
    path: Tuple[int, ...]


@dataclass
class RouteRecord:
    vehicle_index: int
    subset_mask: int
    cost: float
    sat_sum: float
    seq: List[int]
    distance: float
    total_time: float
    range_penalty: float
    swap_time_total: float
    swap_count: int
    remaining_range_end: float


@dataclass
class RouteSimulation:
    cost: float
    sat_sum: float
    avg_sat: float
    total_distance: float
    total_time: float
    move_fuel_L: float
    return_fuel_L: float
    range_penalty: float
    swap_time_total: float
    swap_count: int
    remaining_range_end: float
    order_details: List[Dict[str, float]]


@dataclass
class MasterSolution:
    mode: str
    objective_value: float
    total_cost: float
    total_sat_sum: float
    avg_sat: float
    selected_route_indices: List[int]
    selected_routes: List[RouteRecord]


# =========================
# Graph helper
# =========================

class ShortestPathGraph:
    def __init__(self, graph_rows: List[dict], undirected: bool = True):
        self.adj: Dict[str, List[Tuple[str, float]]] = defaultdict(list)
        for row in graph_rows:
            a = str(row["gfrom"])
            b = str(row["gto"])
            w = float(row["weight"])
            self.adj[a].append((b, w))
            if undirected:
                self.adj[b].append((a, w))

    def dijkstra(self, start: str, end: str) -> Tuple[float, List[str]]:
        pq: List[Tuple[float, str]] = [(0.0, start)]
        best: Dict[str, float] = {start: 0.0}
        parent: Dict[str, str] = {}

        while pq:
            du, u = heapq.heappop(pq)
            if du != best[u]:
                continue
            if u == end:
                break
            for v, w in self.adj.get(u, []):
                nd = du + w
                if nd < best.get(v, float("inf")):
                    best[v] = nd
                    parent[v] = u
                    heapq.heappush(pq, (nd, v))

        if end not in best:
            raise ValueError(f"No path from {start} to {end}")

        path = [end]
        cur = end
        while cur != start:
            cur = parent[cur]
            path.append(cur)
        path.reverse()
        return best[end], path


# =========================
# I/O helpers
# =========================

def load_xlsx_as_dicts(path: str) -> List[dict]:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(x) for x in rows[0]]
    out: List[dict] = []
    for row in rows[1:]:
        if all(v is None for v in row):
            continue
        item = {}
        for h, v in zip(headers, row):
            item[h] = v
        out.append(item)
    return out


def unpack_dataset(path: str) -> Tuple[str, Optional[str]]:
    if os.path.isdir(path):
        if os.path.isdir(os.path.join(path, "data")):
            return os.path.join(path, "data"), None
        return path, None

    if not path.lower().endswith(".zip"):
        raise ValueError("data path must be a folder or a .zip file")

    temp_dir = tempfile.mkdtemp(prefix="cold_chain_data_")
    with zipfile.ZipFile(path, "r") as zf:
        zf.extractall(temp_dir)

    if os.path.isdir(os.path.join(temp_dir, "data")):
        return os.path.join(temp_dir, "data"), temp_dir
    return temp_dir, temp_dir


def json_to_dict(x) -> Dict[str, float]:
    if x is None:
        return {}
    if isinstance(x, dict):
        return {str(k): float(v) for k, v in x.items()}
    if isinstance(x, str):
        s = x.strip()
        if not s:
            return {}
        return {str(k): float(v) for k, v in json.loads(s).items()}
    raise TypeError(f"Unsupported JSON field type: {type(x)}")


def parse_orders(order_rows: List[dict]) -> List[OrderTask]:
    tasks: List[OrderTask] = []
    for row in sorted(order_rows, key=lambda x: int(x["id"])):
        desired_left, desired_right = str(row["timestage"]).split("-")
        buyitem = json_to_dict(row["buyitem"])
        nback = json_to_dict(row["nback"])
        tasks.append(
            OrderTask(
                order_id=int(row["id"]),
                address=str(row["address"]),
                buy_total=sum(buyitem.values()),
                back_total=sum(nback.values()),
                desired_start=float(desired_left),
                desired_end=float(desired_right),
                accept_early=float(row["early_time"]),
                accept_late=float(row["dtime"]),
                remain_time=float(row["remain_time"]),
                buyitem_raw=buyitem,
                nback_raw=nback,
            )
        )
    return tasks


def parse_vehicles(vehicle_rows: List[dict]) -> List[VehicleSpec]:
    vehicles: List[VehicleSpec] = []
    for row in sorted(vehicle_rows, key=lambda x: int(x["vid"])):
        if "vrange" not in row or row["vrange"] is None:
            raise ValueError(
                f"ve.xlsx is missing required column/value 'vrange' for vid={row.get('vid')}; "
                "new environment logic requires range constraints."
            )
        vrange = float(row["vrange"])
        if vrange <= 0.0:
            raise ValueError(f"ve.xlsx has non-positive vrange={vrange} for vid={row.get('vid')}")
        vehicles.append(
            VehicleSpec(
                vid=int(row["vid"]),
                vtype=str(row["vtype"]),
                capacity=float(row["vcapacity"]),
                speed_empty=float(row["speed"]),
                vcost=float(row["vcost"]),
                vfix=float(row["vfix"]),
                vfuel_base=float(row["vfuel"]),
                vrange=vrange,
            )
        )
    return vehicles


def load_dataset(data_path: str, undirected_graph: bool = True):
    data_dir, temp_dir = unpack_dataset(data_path)
    try:
        graph_rows = load_xlsx_as_dicts(os.path.join(data_dir, "graph.xlsx"))
        order_rows = load_xlsx_as_dicts(os.path.join(data_dir, "orders.xlsx"))
        vehicle_rows = load_xlsx_as_dicts(os.path.join(data_dir, "ve.xlsx"))

        tasks = parse_orders(order_rows)
        vehicles = parse_vehicles(vehicle_rows)
        graph = ShortestPathGraph(graph_rows, undirected=undirected_graph)

        return {
            "graph_rows": graph_rows,
            "orders_raw": order_rows,
            "vehicles_raw": vehicle_rows,
            "tasks": tasks,
            "vehicles": vehicles,
            "graph": graph,
            "temp_dir": temp_dir,
        }
    except Exception:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
        raise


# =========================
# math helpers
# =========================

def popcount(x: int) -> int:
    return x.bit_count()


def mask_to_list(mask: int, n: int) -> List[int]:
    return [i for i in range(n) if (mask >> i) & 1]


def speed_under_load(vehicle: VehicleSpec, current_load: float, cfg: SolverConfig) -> float:
    return max(cfg.min_speed, vehicle.speed_empty - cfg.speed_load_coeff * current_load)


def outbound_fuel_rate(vehicle: VehicleSpec, current_load: float, cfg: SolverConfig) -> float:
    return vehicle.vfuel_base + cfg.leg_fuel_load_coeff * current_load


def return_fuel_rate(vehicle: VehicleSpec, pickup_load: float, cfg: SolverConfig) -> float:
    base = vehicle.vfuel_base
    if pickup_load <= 1e-9:
        return base
    return base + cfg.return_fuel_load_coeff * pickup_load


def apply_range_and_swap(distance_km: float, full_range: float, remaining_range: float) -> Tuple[float, float, bool]:
    swap_time_min = 0.0
    infeasible = False
    updated_remaining = max(float(remaining_range), 0.0)

    if distance_km > full_range:
        infeasible = True
        return updated_remaining, swap_time_min, infeasible

    if updated_remaining < distance_km:
        swap_time_min = BATTERY_SWAP_TIME_MIN
        updated_remaining = full_range

    if updated_remaining < distance_km:
        infeasible = True
        updated_remaining = 0.0
        return updated_remaining, swap_time_min, infeasible

    updated_remaining -= distance_km
    return updated_remaining, swap_time_min, infeasible


def satisfaction_value(delivery_complete_time: float, task: OrderTask, cfg: SolverConfig) -> float:
    zuizao = task.accept_early
    desired_min = task.desired_start
    desired_max = task.desired_end
    latest = task.accept_late

    if cfg.strict_script_satisfaction:
        interval_late = latest - desired_max
        lowing_rate = 10000.0 if abs(interval_late) < 1e-12 else 1.0 / interval_late
        interval_early = desired_min - zuizao
        early_rate = 10000.0 if abs(interval_early) < 1e-12 else 1.0 / interval_early

        if delivery_complete_time > latest or delivery_complete_time < zuizao:
            sat = 0.0
        elif zuizao <= delivery_complete_time < desired_min:
            # exactly mimic your current script, even though it is counter-intuitive
            sat = 1.0 - (delivery_complete_time - zuizao) * early_rate
        elif desired_max <= delivery_complete_time <= latest:
            sat = 1.0 - (delivery_complete_time - desired_max) * lowing_rate
        elif desired_max >= delivery_complete_time >= desired_min:
            sat = 1.0
        else:
            sat = 0.0

        if sat < 0.0 or sat > 1.0:
            sat = 0.0
        return sat

    # natural monotone version
    if delivery_complete_time < zuizao or delivery_complete_time > latest:
        return 0.0
    if zuizao <= delivery_complete_time < desired_min:
        if abs(desired_min - zuizao) < 1e-12:
            return 1.0
        return (delivery_complete_time - zuizao) / (desired_min - zuizao)
    if desired_min <= delivery_complete_time <= desired_max:
        return 1.0
    if desired_max < delivery_complete_time <= latest:
        if abs(latest - desired_max) < 1e-12:
            return 1.0
        return (latest - delivery_complete_time) / (latest - desired_max)
    return 0.0


def compute_distance_matrix(tasks: List[OrderTask], graph: ShortestPathGraph) -> List[List[float]]:
    n = len(tasks)
    depot_idx = n
    dist = [[0.0] * (n + 1) for _ in range(n + 1)]
    for i, task in enumerate(tasks):
        raw_distance, _ = graph.dijkstra("WareHouse", task.address)
        distance_km = raw_distance * DISTANCE_SCALE_KM_PER_UNIT
        dist[depot_idx][i] = distance_km
        dist[i][depot_idx] = distance_km
    for i, ti in enumerate(tasks):
        for j, tj in enumerate(tasks):
            if i == j:
                continue
            raw_distance, _ = graph.dijkstra(ti.address, tj.address)
            dist[i][j] = raw_distance * DISTANCE_SCALE_KM_PER_UNIT
    return dist


def dominates_label(a: Label, b: Label, eps: float = 1e-9) -> bool:
    return (
        a.time_after_service_and_wait <= b.time_after_service_and_wait + eps
        and a.move_fuel_L <= b.move_fuel_L + eps
        and a.range_penalty <= b.range_penalty + eps
        and a.sat_sum >= b.sat_sum - eps
        and a.remaining_range >= b.remaining_range - eps
        and (
            a.time_after_service_and_wait < b.time_after_service_and_wait - eps
            or a.move_fuel_L < b.move_fuel_L - eps
            or a.range_penalty < b.range_penalty - eps
            or a.sat_sum > b.sat_sum + eps
            or a.remaining_range > b.remaining_range + eps
        )
    )


def add_nondominated_label(front: List[Label], cand: Label) -> None:
    for ex in front:
        if dominates_label(ex, cand):
            return
    kept = [ex for ex in front if not dominates_label(cand, ex)]
    kept.append(cand)
    front[:] = kept


def route_dominates(a: RouteRecord, b: RouteRecord, eps: float = 1e-9) -> bool:
    return (
        a.cost <= b.cost + eps
        and a.sat_sum >= b.sat_sum - eps
        and (a.cost < b.cost - eps or a.sat_sum > b.sat_sum + eps)
    )


def pareto_prune_routes(routes: List[RouteRecord]) -> List[RouteRecord]:
    front: List[RouteRecord] = []
    for cand in routes:
        dominated = False
        kept: List[RouteRecord] = []
        for ex in front:
            if route_dominates(ex, cand):
                dominated = True
                kept.append(ex)
            elif route_dominates(cand, ex):
                continue
            else:
                kept.append(ex)
        if not dominated:
            kept.append(cand)
        front = kept
    front.sort(key=lambda r: (r.cost, -r.sat_sum, r.total_time))
    return front


# =========================
# single-vehicle exact DP
# =========================

def solve_vehicle_subset_exact(
    vehicle_index: int,
    vehicle: VehicleSpec,
    tasks: List[OrderTask],
    dist_mat: List[List[float]],
    subset_mask: int,
    cfg: SolverConfig,
    buy_sum_mask: List[float],
    back_sum_mask: List[float],
) -> List[RouteRecord]:
    n = len(tasks)
    depot_idx = n

    if subset_mask == 0:
        return []

    total_buy = buy_sum_mask[subset_mask]
    total_pick = back_sum_mask[subset_mask]

    if total_buy > vehicle.capacity + 1e-9:
        return []
    if total_pick > vehicle.capacity + 1e-9:
        return []

    start_time = cfg.depot_loading_time_per_ton * total_buy
    state_labels: Dict[Tuple[int, int], List[Label]] = defaultdict(list)
    task_ids = mask_to_list(subset_mask, n)

    # depot -> first customer
    for j in task_ids:
        load_before_leg = total_buy
        speed = speed_under_load(vehicle, load_before_leg, cfg)
        leg_distance = dist_mat[depot_idx][j]
        remaining_after_leg, swap_time, infeasible = apply_range_and_swap(
            leg_distance, vehicle.vrange, vehicle.vrange
        )
        travel_time = leg_distance / speed * 60.0

        delivery_complete = (
            start_time
            + swap_time
            + travel_time
            + cfg.service_time_per_ton * tasks[j].buy_total
        )
        sat = satisfaction_value(delivery_complete, tasks[j], cfg)

        depart_after_service_and_wait = (
            start_time
            + swap_time
            + travel_time
            + cfg.service_time_per_ton * (tasks[j].buy_total + tasks[j].back_total)
            + tasks[j].remain_time
        )

        load_after_service = total_buy - tasks[j].buy_total + tasks[j].back_total
        if load_after_service > vehicle.capacity + 1e-9:
            continue

        fuel_L = leg_distance * outbound_fuel_rate(vehicle, load_before_leg, cfg)
        range_penalty = RANGE_CONSTRAINT_PENALTY if infeasible else 0.0
        swap_count = 1 if swap_time > 0.0 else 0

        add_nondominated_label(
            state_labels[(1 << j, j)],
            Label(
                time_after_service_and_wait=depart_after_service_and_wait,
                move_fuel_L=fuel_L,
                sat_sum=sat,
                distance=leg_distance,
                remaining_range=remaining_after_leg,
                range_penalty=range_penalty,
                swap_time_total=swap_time,
                swap_count=swap_count,
                path=(j,),
            ),
        )

    # expand partial paths
    masks = [m for m in range(1, 1 << n) if (m & ~subset_mask) == 0 and m != 0]
    masks.sort(key=popcount)

    for visited_mask in masks:
        if visited_mask == subset_mask:
            continue

        visited_buy = buy_sum_mask[visited_mask]
        visited_pick = back_sum_mask[visited_mask]
        current_load_before_next_leg = total_buy - visited_buy + visited_pick
        if current_load_before_next_leg > vehicle.capacity + 1e-9:
            continue

        speed = speed_under_load(vehicle, current_load_before_next_leg, cfg)
        fuel_rate = outbound_fuel_rate(vehicle, current_load_before_next_leg, cfg)

        for last in task_ids:
            labels = state_labels.get((visited_mask, last))
            if not labels:
                continue
            for nxt in task_ids:
                if (visited_mask >> nxt) & 1:
                    continue
                leg_distance = dist_mat[last][nxt]
                for lab in labels:
                    remaining_after_leg, swap_time, infeasible = apply_range_and_swap(
                        leg_distance, vehicle.vrange, lab.remaining_range
                    )
                    travel_time = leg_distance / speed * 60.0

                    delivery_complete = (
                        lab.time_after_service_and_wait
                        + swap_time
                        + travel_time
                        + cfg.service_time_per_ton * tasks[nxt].buy_total
                    )
                    sat = lab.sat_sum + satisfaction_value(delivery_complete, tasks[nxt], cfg)

                    depart_after_service_and_wait = (
                        lab.time_after_service_and_wait
                        + swap_time
                        + travel_time
                        + cfg.service_time_per_ton * (tasks[nxt].buy_total + tasks[nxt].back_total)
                        + tasks[nxt].remain_time
                    )

                    new_visited = visited_mask | (1 << nxt)
                    load_after_service = total_buy - buy_sum_mask[new_visited] + back_sum_mask[new_visited]
                    if load_after_service > vehicle.capacity + 1e-9:
                        continue

                    fuel_L = lab.move_fuel_L + leg_distance * fuel_rate
                    distance = lab.distance + leg_distance
                    range_penalty = lab.range_penalty + (RANGE_CONSTRAINT_PENALTY if infeasible else 0.0)
                    swap_count = lab.swap_count + (1 if swap_time > 0.0 else 0)

                    add_nondominated_label(
                        state_labels[(new_visited, nxt)],
                        Label(
                            time_after_service_and_wait=depart_after_service_and_wait,
                            move_fuel_L=fuel_L,
                            sat_sum=sat,
                            distance=distance,
                            remaining_range=remaining_after_leg,
                            range_penalty=range_penalty,
                            swap_time_total=lab.swap_time_total + swap_time,
                            swap_count=swap_count,
                            path=lab.path + (nxt,),
                        ),
                    )

    finals: List[RouteRecord] = []
    for last in task_ids:
        for lab in state_labels.get((subset_mask, last), []):
            load_return = total_pick
            speed_return = speed_under_load(vehicle, load_return, cfg)
            back_distance = dist_mat[last][depot_idx]
            remaining_after_return, swap_time, infeasible = apply_range_and_swap(
                back_distance, vehicle.vrange, lab.remaining_range
            )
            back_time = swap_time + back_distance / speed_return * 60.0
            back_rate = return_fuel_rate(vehicle, load_return, cfg)
            if cfg.strict_return_fuel_formula:
                return_fuel_L = back_rate * back_distance
            else:
                return_fuel_L = back_rate * back_distance

            total_range_penalty = lab.range_penalty + (RANGE_CONSTRAINT_PENALTY if infeasible else 0.0)
            total_cost = (
                (lab.move_fuel_L + return_fuel_L) * cfg.fuel_price_per_L
                + vehicle.vcost
                + vehicle.vfix
                + total_range_penalty
            )

            finals.append(
                RouteRecord(
                    vehicle_index=vehicle_index,
                    subset_mask=subset_mask,
                    cost=total_cost,
                    sat_sum=lab.sat_sum,
                    seq=list(lab.path),
                    distance=lab.distance + back_distance,
                    total_time=lab.time_after_service_and_wait + back_time,
                    range_penalty=total_range_penalty,
                    swap_time_total=lab.swap_time_total + swap_time,
                    swap_count=lab.swap_count + (1 if swap_time > 0.0 else 0),
                    remaining_range_end=remaining_after_return,
                )
            )

    return pareto_prune_routes(finals)


def generate_candidate_routes(
    tasks: List[OrderTask],
    vehicles: List[VehicleSpec],
    graph: ShortestPathGraph,
    cfg: SolverConfig,
) -> Tuple[List[RouteRecord], List[List[RouteRecord]], List[List[float]]]:
    n = len(tasks)
    if n != 10:
        raise ValueError("This script is intentionally scoped to 25 tasks")
    if len(vehicles) != 3:
        raise ValueError("This script is intentionally scoped to 4 vehicles")

    dist_mat = compute_distance_matrix(tasks, graph)

    buy = [t.buy_total for t in tasks]
    back = [t.back_total for t in tasks]
    buy_sum_mask = [0.0] * (1 << n)
    back_sum_mask = [0.0] * (1 << n)
    for mask in range(1, 1 << n):
        lsb = mask & -mask
        i = lsb.bit_length() - 1
        prev = mask ^ lsb
        buy_sum_mask[mask] = buy_sum_mask[prev] + buy[i]
        back_sum_mask[mask] = back_sum_mask[prev] + back[i]

    routes_by_vehicle: List[List[RouteRecord]] = []
    all_routes: List[RouteRecord] = []
    for k, vehicle in enumerate(vehicles):
        cur_routes: List[RouteRecord] = []
        for subset_mask in range(1, 1 << n):
            front = solve_vehicle_subset_exact(
                vehicle_index=k,
                vehicle=vehicle,
                tasks=tasks,
                dist_mat=dist_mat,
                subset_mask=subset_mask,
                cfg=cfg,
                buy_sum_mask=buy_sum_mask,
                back_sum_mask=back_sum_mask,
            )
            cur_routes.extend(front)
        # deduplicate identical sequences if any numerical ties produced duplicates
        seen = set()
        unique_routes: List[RouteRecord] = []
        for r in cur_routes:
            key = (
                r.subset_mask,
                tuple(r.seq),
                round(r.cost, 10),
                round(r.sat_sum, 10),
                round(r.range_penalty, 10),
                r.swap_count,
            )
            if key in seen:
                continue
            seen.add(key)
            unique_routes.append(r)
        unique_routes.sort(key=lambda r: (popcount(r.subset_mask), r.cost, -r.sat_sum, r.total_time))
        routes_by_vehicle.append(unique_routes)
        all_routes.extend(unique_routes)
    return all_routes, routes_by_vehicle, dist_mat


# =========================
# master MILP
# =========================

def build_route_cover_matrix(all_routes: List[RouteRecord], n_orders: int) -> np.ndarray:
    A = np.zeros((n_orders, len(all_routes)), dtype=float)
    for j, r in enumerate(all_routes):
        for i in range(n_orders):
            if (r.subset_mask >> i) & 1:
                A[i, j] = 1.0
    return A


def build_vehicle_matrix(all_routes: List[RouteRecord], n_vehicles: int) -> np.ndarray:
    A = np.zeros((n_vehicles, len(all_routes)), dtype=float)
    for j, r in enumerate(all_routes):
        A[r.vehicle_index, j] = 1.0
    return A


def weighted_objective_coefficients(
    all_routes: List[RouteRecord],
    routes_by_vehicle: List[List[RouteRecord]],
    n_orders: int,
    theta: float,
) -> np.ndarray:
    # simple linear normalization constants
    # cost scale = sum of max route cost per vehicle; sat scale = n_orders
    cost_scale = sum(max((r.cost for r in rv), default=1.0) for rv in routes_by_vehicle)
    cost_scale = max(cost_scale, 1e-9)
    sat_scale = max(float(n_orders), 1e-9)

    coeff = np.array(
        [theta * (r.cost / cost_scale) - (1.0 - theta) * (r.sat_sum / sat_scale) for r in all_routes],
        dtype=float,
    )
    return coeff


def solve_master_weighted(
    all_routes: List[RouteRecord],
    routes_by_vehicle: List[List[RouteRecord]],
    n_orders: int,
    n_vehicles: int,
    theta: float,
) -> MasterSolution:
    nvar = len(all_routes)
    c = weighted_objective_coefficients(all_routes, routes_by_vehicle, n_orders, theta)

    A_cover = build_route_cover_matrix(all_routes, n_orders)
    A_vehicle = build_vehicle_matrix(all_routes, n_vehicles)

    constraints = [
        LinearConstraint(csc_matrix(A_cover), np.ones(n_orders), np.ones(n_orders)),
        LinearConstraint(csc_matrix(A_vehicle), -np.inf * np.ones(n_vehicles), np.ones(n_vehicles)),
    ]

    integrality = np.ones(nvar, dtype=int)
    bounds = Bounds(np.zeros(nvar), np.ones(nvar))

    res = milp(c=c, constraints=constraints, integrality=integrality, bounds=bounds)
    if not res.success:
        raise RuntimeError(f"Weighted MILP failed: {res.message}")

    x = np.asarray(res.x)
    chosen = [j for j, val in enumerate(x) if val >= 0.5]
    selected = [all_routes[j] for j in chosen]
    total_cost = float(sum(r.cost for r in selected))
    total_sat = float(sum(r.sat_sum for r in selected))
    return MasterSolution(
        mode="weighted",
        objective_value=float(res.fun),
        total_cost=total_cost,
        total_sat_sum=total_sat,
        avg_sat=total_sat / n_orders,
        selected_route_indices=chosen,
        selected_routes=selected,
    )


def solve_master_lexicographic(
    all_routes: List[RouteRecord],
    n_orders: int,
    n_vehicles: int,
    cost_tol: float = 1e-9,
) -> MasterSolution:
    nvar = len(all_routes)
    A_cover = build_route_cover_matrix(all_routes, n_orders)
    A_vehicle = build_vehicle_matrix(all_routes, n_vehicles)
    integrality = np.ones(nvar, dtype=int)
    bounds = Bounds(np.zeros(nvar), np.ones(nvar))

    cost_vec = np.array([r.cost for r in all_routes], dtype=float)
    sat_vec = np.array([r.sat_sum for r in all_routes], dtype=float)

    base_constraints = [
        LinearConstraint(csc_matrix(A_cover), np.ones(n_orders), np.ones(n_orders)),
        LinearConstraint(csc_matrix(A_vehicle), -np.inf * np.ones(n_vehicles), np.ones(n_vehicles)),
    ]

    # phase 1: min total cost
    res_cost = milp(c=cost_vec, constraints=base_constraints, integrality=integrality, bounds=bounds)
    if not res_cost.success:
        raise RuntimeError(f"Lexicographic phase-1 MILP failed: {res_cost.message}")
    best_cost = float(res_cost.fun)

    # phase 2: max total satisfaction subject to cost <= best_cost + tol
    phase2_constraints = list(base_constraints)
    phase2_constraints.append(
        LinearConstraint(cost_vec.reshape(1, -1), -np.inf, np.array([best_cost + cost_tol]))
    )
    res_sat = milp(c=-sat_vec, constraints=phase2_constraints, integrality=integrality, bounds=bounds)
    if not res_sat.success:
        raise RuntimeError(f"Lexicographic phase-2 MILP failed: {res_sat.message}")

    x = np.asarray(res_sat.x)
    chosen = [j for j, val in enumerate(x) if val >= 0.5]
    selected = [all_routes[j] for j in chosen]
    total_cost = float(sum(r.cost for r in selected))
    total_sat = float(sum(r.sat_sum for r in selected))
    return MasterSolution(
        mode="lexicographic",
        objective_value=-float(res_sat.fun),  # report max sat as positive number
        total_cost=total_cost,
        total_sat_sum=total_sat,
        avg_sat=total_sat / n_orders,
        selected_route_indices=chosen,
        selected_routes=selected,
    )


# =========================
# detailed simulation for reporting
# =========================

def simulate_route(
    vehicle: VehicleSpec,
    seq: List[int],
    tasks: List[OrderTask],
    dist_mat: List[List[float]],
    cfg: SolverConfig,
) -> RouteSimulation:
    n = len(tasks)
    depot_idx = n

    if not seq:
        return RouteSimulation(
            cost=0.0,
            sat_sum=0.0,
            avg_sat=0.0,
            total_distance=0.0,
            total_time=0.0,
            move_fuel_L=0.0,
            return_fuel_L=0.0,
            range_penalty=0.0,
            swap_time_total=0.0,
            swap_count=0,
            remaining_range_end=vehicle.vrange,
            order_details=[],
        )

    total_buy = sum(tasks[i].buy_total for i in seq)
    total_pick = sum(tasks[i].back_total for i in seq)

    current_time = cfg.depot_loading_time_per_ton * total_buy
    current_load = total_buy
    current_node = depot_idx
    move_fuel_L = 0.0
    total_distance = 0.0
    sat_sum = 0.0
    range_penalty = 0.0
    swap_time_total = 0.0
    swap_count = 0
    remaining_range = vehicle.vrange
    details: List[Dict[str, float]] = []

    for idx in seq:
        task = tasks[idx]
        leg_distance = dist_mat[current_node][idx]
        speed = speed_under_load(vehicle, current_load, cfg)
        remaining_after_leg, swap_time, infeasible = apply_range_and_swap(
            leg_distance, vehicle.vrange, remaining_range
        )
        travel_time = leg_distance / speed * 60.0
        fuel_rate = outbound_fuel_rate(vehicle, current_load, cfg)
        leg_fuel = leg_distance * fuel_rate

        arrival = current_time + swap_time + travel_time
        unload_time = cfg.service_time_per_ton * task.buy_total
        upload_time = cfg.service_time_per_ton * task.back_total
        delivery_complete = arrival + unload_time
        sat = satisfaction_value(delivery_complete, task, cfg)

        current_time = arrival + unload_time + upload_time + task.remain_time
        current_load = current_load - task.buy_total + task.back_total
        remaining_range = remaining_after_leg
        total_distance += leg_distance
        move_fuel_L += leg_fuel
        sat_sum += sat
        if infeasible:
            range_penalty += RANGE_CONSTRAINT_PENALTY
        if swap_time > 0.0:
            swap_count += 1
            swap_time_total += swap_time

        details.append(
            {
                "order_id": float(task.order_id),
                "leg_distance": leg_distance,
                "speed": speed,
                "travel_time": travel_time,
                "arrival_time": arrival,
                "delivery_complete_time": delivery_complete,
                "unload_time": unload_time,
                "upload_time": upload_time,
                "wait_time": task.remain_time,
                "satisfaction": sat,
                "load_after_service": current_load,
                "leg_fuel_L": leg_fuel,
                "swap_time": swap_time,
                "range_infeasible": 1.0 if infeasible else 0.0,
                "remaining_range_after_leg": remaining_range,
            }
        )
        current_node = idx

    back_distance = dist_mat[current_node][depot_idx]
    speed_return = speed_under_load(vehicle, total_pick, cfg)
    remaining_after_return, back_swap_time, back_infeasible = apply_range_and_swap(
        back_distance, vehicle.vrange, remaining_range
    )
    back_time = back_swap_time + back_distance / speed_return * 60.0
    back_rate = return_fuel_rate(vehicle, total_pick, cfg)
    if cfg.strict_return_fuel_formula:
        return_fuel_L = back_rate * back_distance
    else:
        return_fuel_L = back_rate * back_distance

    total_distance += back_distance
    if back_infeasible:
        range_penalty += RANGE_CONSTRAINT_PENALTY
    if back_swap_time > 0.0:
        swap_count += 1
        swap_time_total += back_swap_time
    total_time = current_time + back_time
    cost = (move_fuel_L + return_fuel_L) * cfg.fuel_price_per_L + vehicle.vcost + vehicle.vfix + range_penalty

    return RouteSimulation(
        cost=cost,
        sat_sum=sat_sum,
        avg_sat=sat_sum / len(seq),
        total_distance=total_distance,
        total_time=total_time,
        move_fuel_L=move_fuel_L,
        return_fuel_L=return_fuel_L,
        range_penalty=range_penalty,
        swap_time_total=swap_time_total,
        swap_count=swap_count,
        remaining_range_end=remaining_after_return,
        order_details=details,
    )


# =========================
# output helpers
# =========================

def route_to_order_ids(route: List[int], tasks: List[OrderTask]) -> List[int]:
    return [tasks[i].order_id for i in route]


def format_solution_text(
    solution: MasterSolution,
    tasks: List[OrderTask],
    vehicles: List[VehicleSpec],
    dist_mat: List[List[float]],
    cfg: SolverConfig,
    routes_by_vehicle: List[List[RouteRecord]],
) -> str:
    lines: List[str] = []
    lines.append("=== Cold-chain MILP (route-based) solver result ===")
    lines.append(f"mode={solution.mode}")
    lines.append(f"objective_value={solution.objective_value:.10f}")
    lines.append(f"total_cost={solution.total_cost:.6f}")
    lines.append(f"total_satisfaction_sum={solution.total_sat_sum:.6f}")
    lines.append(f"average_satisfaction={solution.avg_sat:.6f}")
    lines.append("")
    lines.append("candidate route count by vehicle:")
    for k, vehicle in enumerate(vehicles):
        lines.append(f"  vehicle {vehicle.vid} ({vehicle.vtype}): {len(routes_by_vehicle[k])}")
    lines.append("")

    route_by_vehicle: Dict[int, RouteRecord] = {r.vehicle_index: r for r in solution.selected_routes}
    for k, vehicle in enumerate(vehicles):
        lines.append(f"Vehicle {vehicle.vid} ({vehicle.vtype})")
        r = route_by_vehicle.get(k)
        if r is None:
            lines.append("  unused")
            lines.append("")
            continue
        sim = simulate_route(vehicle, r.seq, tasks, dist_mat, cfg)
        lines.append(f"  subset_mask={r.subset_mask}")
        lines.append(f"  order_ids={route_to_order_ids(r.seq, tasks)}")
        lines.append(f"  route_cost={sim.cost:.6f}")
        lines.append(f"  route_sat_sum={sim.sat_sum:.6f}")
        lines.append(f"  route_total_distance={sim.total_distance:.6f}")
        lines.append(f"  route_total_time={sim.total_time:.6f} min")
        lines.append(f"  outbound_fuel={sim.move_fuel_L:.6f} L")
        lines.append(f"  return_fuel={sim.return_fuel_L:.6f} L")
        lines.append(f"  range_penalty={sim.range_penalty:.6f}")
        lines.append(f"  swap_time_total={sim.swap_time_total:.6f} min")
        lines.append(f"  swap_count={sim.swap_count}")
        lines.append(f"  remaining_range_end={sim.remaining_range_end:.6f}")
        lines.append("  order_details:")
        for item in sim.order_details:
            lines.append(
                "    "
                + f"order={int(item['order_id'])}, "
                + f"arrive={item['arrival_time']:.2f}, "
                + f"deliver_complete={item['delivery_complete_time']:.2f}, "
                + f"sat={item['satisfaction']:.6f}, "
                + f"load_after={item['load_after_service']:.4f}, "
                + f"leg_dist={item['leg_distance']:.2f}, "
                + f"leg_fuel={item['leg_fuel_L']:.6f}, "
                + f"swap_time={item['swap_time']:.2f}, "
                + f"range_infeasible={int(item['range_infeasible'])}, "
                + f"range_after={item['remaining_range_after_leg']:.6f}"
            )
        lines.append("")

    return "\n".join(lines)


def export_solution_json(
    out_path: str,
    solution: MasterSolution,
    tasks: List[OrderTask],
    vehicles: List[VehicleSpec],
    dist_mat: List[List[float]],
    cfg: SolverConfig,
    routes_by_vehicle: List[List[RouteRecord]],
) -> None:
    payload = {
        "solution": {
            "mode": solution.mode,
            "objective_value": solution.objective_value,
            "total_cost": solution.total_cost,
            "total_satisfaction_sum": solution.total_sat_sum,
            "average_satisfaction": solution.avg_sat,
            "selected_route_indices": solution.selected_route_indices,
        },
        "routes": [],
        "config": {
            "theta": cfg.theta,
            "service_time_per_ton": cfg.service_time_per_ton,
            "depot_loading_time_per_ton": cfg.depot_loading_time_per_ton,
            "speed_load_coeff": cfg.speed_load_coeff,
            "leg_fuel_load_coeff": cfg.leg_fuel_load_coeff,
            "return_fuel_load_coeff": cfg.return_fuel_load_coeff,
            "fuel_price_per_L": cfg.fuel_price_per_L,
            "strict_return_fuel_formula": cfg.strict_return_fuel_formula,
            "strict_script_satisfaction": cfg.strict_script_satisfaction,
        },
        "candidate_route_count_by_vehicle": {
            str(vehicles[k].vid): len(routes_by_vehicle[k]) for k in range(len(vehicles))
        },
    }

    route_by_vehicle: Dict[int, RouteRecord] = {r.vehicle_index: r for r in solution.selected_routes}
    for k, vehicle in enumerate(vehicles):
        r = route_by_vehicle.get(k)
        if r is None:
            payload["routes"].append({
                "vehicle_id": vehicle.vid,
                "vehicle_type": vehicle.vtype,
                "used": False,
                "order_ids": [],
            })
            continue
        sim = simulate_route(vehicle, r.seq, tasks, dist_mat, cfg)
        payload["routes"].append({
            "vehicle_id": vehicle.vid,
            "vehicle_type": vehicle.vtype,
            "used": True,
            "subset_mask": r.subset_mask,
            "order_ids": route_to_order_ids(r.seq, tasks),
            "route_cost": sim.cost,
            "route_sat_sum": sim.sat_sum,
            "route_total_distance": sim.total_distance,
            "route_total_time": sim.total_time,
            "outbound_fuel": sim.move_fuel_L,
            "return_fuel": sim.return_fuel_L,
            "range_penalty": sim.range_penalty,
            "swap_time_total": sim.swap_time_total,
            "swap_count": sim.swap_count,
            "remaining_range_end": sim.remaining_range_end,
            "order_details": sim.order_details,
        })

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


# =========================
# main
# =========================

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Route-based MILP solver for the cold-chain VRP variant")
    p.add_argument("--data", required=True, help="folder path or zip path containing box/goods/graph/orders/stores/ve xlsx files")
    p.add_argument("--mode", choices=["weighted", "lexicographic"], default="weighted")
    p.add_argument("--theta", type=float, default=0.5, help="only used in weighted mode")
    p.add_argument("--strict-return-fuel-formula", type=int, default=1)
    p.add_argument("--strict-script-satisfaction", type=int, default=1)
    p.add_argument("--undirected-graph", type=int, default=1)
    p.add_argument("--text-out", default="")
    p.add_argument("--json-out", default="")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = SolverConfig(
        theta=float(args.theta),
        strict_return_fuel_formula=bool(int(args.strict_return_fuel_formula)),
        strict_script_satisfaction=bool(int(args.strict_script_satisfaction)),
        undirected_graph=bool(int(args.undirected_graph)),
    )

    dataset = load_dataset(args.data, undirected_graph=cfg.undirected_graph)
    tasks: List[OrderTask] = dataset["tasks"]
    vehicles: List[VehicleSpec] = dataset["vehicles"]
    graph: ShortestPathGraph = dataset["graph"]

    all_routes, routes_by_vehicle, dist_mat = generate_candidate_routes(tasks, vehicles, graph, cfg)
    if not all_routes:
        raise RuntimeError("No feasible routes generated")

    if args.mode == "weighted":
        solution = solve_master_weighted(all_routes, routes_by_vehicle, len(tasks), len(vehicles), cfg.theta)
    else:
        solution = solve_master_lexicographic(all_routes, len(tasks), len(vehicles), cfg.cost_tolerance_for_lexicographic)

    text = format_solution_text(solution, tasks, vehicles, dist_mat, cfg, routes_by_vehicle)
    print(text)

    if args.text_out:
        with open(args.text_out, "w", encoding="utf-8") as f:
            f.write(text)
    if args.json_out:
        export_solution_json(args.json_out, solution, tasks, vehicles, dist_mat, cfg, routes_by_vehicle)

    temp_dir = dataset.get("temp_dir")
    if temp_dir is not None:
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    start_time = time.time()
    main()
    end_time = time.time()
    print(f"Runtime: {end_time - start_time}")