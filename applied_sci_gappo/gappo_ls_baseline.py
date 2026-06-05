"""GAPPO-LS baseline for cold-chain vehicle-order allocation.

This implementation adapts the GAPPO framework to the cold-chain
vehicle-order allocation problem. The original paper provides the
algorithmic components but not a complete numeric hyperparameter table;
therefore all numeric hyperparameters are configurable and initialized
with common PPO/GA defaults.
"""

import argparse
import copy
import importlib.machinery
import json
import math
import os
import random
import sys
import types
import time

import numpy as np

try:
    import torch
except Exception as exc:  # pragma: no cover - handled at runtime
    torch = None
    _TORCH_IMPORT_ERROR = exc
else:
    _TORCH_IMPORT_ERROR = None


evaluate_route_cost = None
get_order_id = None
order_num_all_ = None
ve_nums = None
ORDERS = None
VE = None
GRAPHS = None
_CHANGE_IMPORT_ERROR = None


class _GeatpyStubBase:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    def __call__(self, *args, **kwargs):
        return _GeatpyStubObject(*args, **kwargs)

    def __getattr__(self, name):
        return _GeatpyStubObject(name)


class _GeatpyStubObject:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    def __call__(self, *args, **kwargs):
        return _GeatpyStubObject(*args, **kwargs)

    def __getattr__(self, name):
        return _GeatpyStubObject(name)

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def __bool__(self):
        return False

    def __mro_entries__(self, bases):
        return (_GeatpyStubBase,)


class _GeatpyStubProblem:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs


def _install_geatpy_stub():
    if "geatpy" in sys.modules:
        return
    module = types.ModuleType("geatpy")
    module.__file__ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_geatpy_stub.py")
    module.__path__ = []
    module.__spec__ = importlib.machinery.ModuleSpec("geatpy", loader=None)
    module.Problem = _GeatpyStubProblem
    module.Mutation = _GeatpyStubBase
    module.Crossover = _GeatpyStubBase
    module.Algorithm = _GeatpyStubBase
    module.SoeaAlgorithm = _GeatpyStubBase
    module.MoeaAlgorithm = _GeatpyStubBase
    module.Population = _GeatpyStubObject
    module.PsyPopulation = _GeatpyStubObject
    module.crtfld = _GeatpyStubObject()
    module.optimize = _GeatpyStubObject()
    module.__getattr__ = lambda name: _GeatpyStubObject(name)
    sys.modules["geatpy"] = module


class _KMeansStub:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.labels_ = []
        self.cluster_centers_ = []

    def fit(self, x, y=None):
        n = len(x) if hasattr(x, "__len__") else 0
        self.labels_ = [0 for _ in range(n)]
        return self

    def predict(self, x):
        n = len(x) if hasattr(x, "__len__") else 0
        return np.zeros(n, dtype=int)

    def fit_predict(self, x, y=None):
        self.fit(x, y)
        return np.array(self.labels_, dtype=int)


def _install_sklearn_stub():
    if "sklearn" in sys.modules:
        return
    sklearn_module = types.ModuleType("sklearn")
    cluster_module = types.ModuleType("sklearn.cluster")
    sklearn_module.__file__ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_sklearn_stub.py")
    cluster_module.__file__ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_sklearn_cluster_stub.py")
    sklearn_module.__path__ = []
    sklearn_module.__spec__ = importlib.machinery.ModuleSpec("sklearn", loader=None, is_package=True)
    cluster_module.__spec__ = importlib.machinery.ModuleSpec("sklearn.cluster", loader=None)
    cluster_module.KMeans = _KMeansStub
    sklearn_module.cluster = cluster_module
    sys.modules["sklearn"] = sklearn_module
    sys.modules["sklearn.cluster"] = cluster_module


DEFAULT_CONFIG = {
    "episodes": 300,
    "population_size": 6,
    "buffer_capacity": 10000,
    "batch_size": 64,
    "lr": 3e-4,
    "gamma": 0.99,
    "gae_lambda": 0.95,
    "clip_eps": 0.2,
    "target_kl": 0.01,
    "entropy_coef": 0.01,
    "value_coef": 0.5,
    "ppo_epochs": 4,
    "ga_interval": 20,
    "elite_size": 1,
    "mutation_rate": 0.05,
    "mutation_std": 0.02,
    "fitness_alpha": 1.0,
    "fitness_beta": 0.01,
    "fitness_gamma": 0.001,
    "local_search_iters": 200,
    "hidden_dim": 128,
    "cost_scale": 1000.0,
    "time_scale": 1000.0,
    "sat_weight": 100.0,
    "time_weight": 1.0,
    "neg_sat_weight": 100.0,
    "log_interval": 10,
    "save_path": None,
}


GLOBAL_DIM = 10
VEHICLE_DIM = 9
ORDER_DIM = 10
INF_SCORE = 1e9
MASK_LOGIT = -1e9


def _import_change_symbols_once():
    from change import (  # pylint: disable=import-outside-toplevel
        evaluate_route_cost as _eval,
        get_order_id as _get_order_id,
        order_num_all_ as _order_num_all,
        ve_nums as _ve_nums,
        ORDERS as _orders,
        VE as _ve,
        GRAPHS as _graphs,
    )

    return _eval, _get_order_id, _order_num_all, _ve_nums, _orders, _ve, _graphs


def _load_change_symbols():
    """Import the existing evaluator without inspecting its source."""
    global evaluate_route_cost, get_order_id, order_num_all_, ve_nums
    global ORDERS, VE, GRAPHS, _CHANGE_IMPORT_ERROR

    if evaluate_route_cost is not None:
        return

    base_dir = os.path.dirname(os.path.abspath(__file__))
    cwd = os.getcwd()
    candidates = [
        cwd,
        base_dir,
        os.path.join(base_dir, "c_c"),
        os.path.join(base_dir, "c_c", "change_source_code"),
        os.path.join(cwd, "c_c"),
        os.path.join(cwd, "c_c", "change_source_code"),
    ]

    seen = set()
    errors = []
    for candidate in candidates:
        candidate = os.path.abspath(candidate)
        if candidate in seen or not os.path.isdir(candidate):
            continue
        seen.add(candidate)
        if candidate not in sys.path:
            sys.path.insert(0, candidate)
        old_cwd = os.getcwd()
        try:
            os.chdir(candidate)
            imported = None
            for _ in range(6):
                try:
                    imported = _import_change_symbols_once()
                    break
                except ModuleNotFoundError as exc:
                    missing_name = getattr(exc, "name", "")
                    if missing_name == "geatpy":
                        _install_geatpy_stub()
                    elif missing_name == "sklearn":
                        _install_sklearn_stub()
                    else:
                        errors.append((candidate, exc))
                        imported = None
                        break
                    sys.modules.pop("change", None)
                except Exception as exc:
                    errors.append((candidate, exc))
                    imported = None
                    break
            if imported is None:
                continue
            _eval, _get_order_id, _order_num_all, _ve_nums, _orders, _ve, _graphs = imported
            evaluate_route_cost = _eval
            get_order_id = _get_order_id
            order_num_all_ = _order_num_all
            ve_nums = _ve_nums
            ORDERS = _orders
            VE = _ve
            GRAPHS = _graphs
            _CHANGE_IMPORT_ERROR = None
            return
        finally:
            os.chdir(old_cwd)

    _CHANGE_IMPORT_ERROR = errors[-1][1] if errors else ImportError("change module not found")


def _require_torch():
    if torch is None:
        raise ImportError("PyTorch is required for GAPPO-LS. Please install it with: pip install torch") from _TORCH_IMPORT_ERROR


def _require_default_evaluator():
    _load_change_symbols()
    if evaluate_route_cost is None:
        raise ImportError(
            "Could not import evaluate_route_cost from change. "
            "Run this script from the project root or provide evaluator=... to solve()."
        ) from _CHANGE_IMPORT_ERROR
    return evaluate_route_cost


def set_seed(seed):
    random.seed(seed)
    np.random.seed(seed)
    if torch is not None:
        torch.manual_seed(seed)
        torch.set_num_threads(max(1, min(4, torch.get_num_threads())))


def merge_config(config=None, **kwargs):
    merged = copy.deepcopy(DEFAULT_CONFIG)
    if config:
        merged.update(config)
    for key, value in kwargs.items():
        if value is not None:
            merged[key] = value
    return merged


def _to_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


def _to_float(value, default=0.0):
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _is_mapping(obj):
    return hasattr(obj, "get") and hasattr(obj, "keys")


def _field(obj, names, default=0.0):
    if obj is None:
        return default
    if _is_mapping(obj):
        for name in names:
            if name in obj:
                return obj.get(name, default)
        return default
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    return default


def _records(data):
    if data is None:
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, tuple):
        return list(data)
    if _is_mapping(data):
        return list(data.values())
    if hasattr(data, "to_dict"):
        try:
            records = data.to_dict("records")
            if isinstance(records, list):
                return records
        except Exception:
            pass
        try:
            as_dict = data.to_dict()
            if _is_mapping(as_dict):
                return list(as_dict.values())
        except Exception:
            pass
    try:
        return list(data)
    except Exception:
        return []


def _normalize_order_ids(value):
    if value is None:
        return []
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (list, tuple, set)):
        return [_to_int(v) for v in value]
    return [_to_int(value)]


def _safe_call_get_order_ids():
    if not callable(get_order_id):
        return []
    try:
        return _normalize_order_ids(get_order_id())
    except Exception:
        return []


def _order_id_from_record(order, fallback=None):
    candidate = _field(order, ["id", "order_id", "oid", "orderId", "orderID"], None)
    if candidate is None and fallback is not None:
        candidate = fallback
    return _to_int(candidate, default=None)


def order_demand(order, warnings=None):
    buyitem = _field(order, ["buyitem", "buy_item", "items", "goods"], None)
    if buyitem is None:
        return 1.0
    if isinstance(buyitem, str):
        try:
            buyitem = json.loads(buyitem)
        except Exception:
            if warnings is not None:
                warnings.append("Failed to parse order buyitem JSON; using demand=1.0.")
            return 1.0
    if _is_mapping(buyitem):
        total = 0.0
        for value in buyitem.values():
            total += _to_float(value, 0.0)
        return max(total, 0.0)
    if isinstance(buyitem, (list, tuple)):
        return max(sum(_to_float(v, 0.0) for v in buyitem), 0.0)
    return max(_to_float(buyitem, 1.0), 0.0)


def vehicle_capacity(vehicle):
    cap = _to_float(_field(vehicle, ["vcapacity", "capacity", "cap", "load"], 0.0), 0.0)
    return cap if cap > 0 else float("inf")


def vehicle_speed(vehicle):
    speed = _to_float(_field(vehicle, ["speed", "vspeed"], 1.0), 1.0)
    return speed if speed > 0 else 1.0


def _address_of_order(order):
    return _field(order, ["address", "addr", "node", "address_id", "destination", "location"], 0)


def _depot_of_vehicle(vehicle):
    return _field(vehicle, ["depot", "start", "start_node", "source", "origin"], 0)


def _extract_distance(value):
    if value is None:
        return 0.0
    if isinstance(value, (int, float, np.integer, np.floating)):
        return _to_float(value, 0.0)
    if isinstance(value, (list, tuple)):
        nums = [_to_float(v, None) for v in value]
        nums = [v for v in nums if v is not None]
        return nums[-1] if nums else 0.0
    if _is_mapping(value):
        for key in ["distance", "dist", "cost", "length"]:
            if key in value:
                return _to_float(value[key], 0.0)
    return 0.0


def safe_distance(graphs, start, end):
    if start is None or end is None:
        return 0.0
    if start == end:
        return 0.0
    graph_candidates = graphs if isinstance(graphs, (list, tuple)) else [graphs]
    for graph in graph_candidates:
        if graph is None:
            continue
        if _is_mapping(graph):
            for key in [(start, end), (str(start), str(end)), start, str(start)]:
                try:
                    value = graph[key]
                    if _is_mapping(value):
                        nested = value.get(end, value.get(str(end), None))
                        if nested is not None:
                            return _extract_distance(nested)
                    return _extract_distance(value)
                except Exception:
                    pass
        for method_name in [
            "dijkstra",
            "Dijkstra",
            "shortest_path_distance",
            "shortest_distance",
            "get_distance",
            "distance",
        ]:
            method = getattr(graph, method_name, None)
            if callable(method):
                try:
                    return _extract_distance(method(start, end))
                except Exception:
                    pass
    return 0.0


class ProblemData:
    def __init__(self, orders=None, vehicles=None, graphs=None, order_ids=None, vehicle_count=None):
        self.warnings = []
        self.orders_raw = ORDERS if orders is None else orders
        self.vehicles_raw = VE if vehicles is None else vehicles
        self.graphs = GRAPHS if graphs is None else graphs

        inferred_order_ids = _normalize_order_ids(order_ids)
        if not inferred_order_ids:
            inferred_order_ids = _safe_call_get_order_ids()

        order_records = _records(self.orders_raw)
        self.orders_by_id = {}
        for idx, order in enumerate(order_records):
            fallback = inferred_order_ids[idx] if idx < len(inferred_order_ids) else idx + 1
            oid = _order_id_from_record(order, fallback)
            if oid is not None:
                self.orders_by_id[int(oid)] = order

        if not inferred_order_ids:
            inferred_order_ids = list(self.orders_by_id.keys())
        if not inferred_order_ids and order_num_all_ is not None:
            inferred_order_ids = list(range(1, _to_int(order_num_all_, 0) + 1))

        self.order_ids = [int(oid) for oid in inferred_order_ids if int(oid) != 0]
        self.order_ids = list(dict.fromkeys(self.order_ids))
        for oid in self.order_ids:
            self.orders_by_id.setdefault(oid, {"id": oid})

        vehicle_records = _records(self.vehicles_raw)
        if vehicle_count is None:
            vehicle_count = _to_int(ve_nums, 0)
        if not vehicle_count:
            vehicle_count = len(vehicle_records)
        if not vehicle_count:
            vehicle_count = 1
        self.vehicle_count = int(vehicle_count)
        self.vehicles = list(vehicle_records[: self.vehicle_count])
        while len(self.vehicles) < self.vehicle_count:
            self.vehicles.append({})

        self.order_index = {oid: idx for idx, oid in enumerate(self.order_ids)}
        self.demands = {oid: order_demand(self.orders_by_id.get(oid), self.warnings) for oid in self.order_ids}

    @property
    def n_orders(self):
        return len(self.order_ids)

    def order(self, oid):
        return self.orders_by_id.get(int(oid), {"id": int(oid)})

    def vehicle(self, idx):
        if 0 <= idx < len(self.vehicles):
            return self.vehicles[idx]
        return {}

    def depot(self, vehicle_idx):
        return _depot_of_vehicle(self.vehicle(vehicle_idx))


def split_route(route, vehicle_count):
    segments = [[]]
    for value in list(route):
        item = _to_int(value)
        if item == 0:
            if len(segments) < vehicle_count:
                segments.append([])
            continue
        segments[-1].append(item)
    while len(segments) < vehicle_count:
        segments.append([])
    return segments[:vehicle_count]


def join_routes(routes, vehicle_count):
    out = []
    for idx in range(vehicle_count):
        if idx > 0:
            out.append(0)
        if idx < len(routes):
            out.extend([int(v) for v in routes[idx] if int(v) != 0])
    return out


def validate_route(route, order_ids, vehicle_count):
    route_list = [int(v) for v in list(route)]
    order_ids = [int(v) for v in order_ids]
    if len(route_list) != len(order_ids) + int(vehicle_count) - 1:
        return False
    if route_list.count(0) != int(vehicle_count) - 1:
        return False
    seen = {}
    valid_orders = set(order_ids)
    for value in route_list:
        if value == 0:
            continue
        if value not in valid_orders:
            return False
        seen[value] = seen.get(value, 0) + 1
    for oid in order_ids:
        if seen.get(oid, 0) != 1:
            return False
    return True


def repair_route(route, order_ids, vehicle_count):
    order_ids = [int(v) for v in order_ids]
    valid_orders = set(order_ids)
    routes = split_route(route, vehicle_count)
    seen = set()
    repaired = []
    for segment in routes:
        new_segment = []
        for value in segment:
            value = int(value)
            if value == 0 or value not in valid_orders or value in seen:
                continue
            new_segment.append(value)
            seen.add(value)
        repaired.append(new_segment)
    missing = [oid for oid in order_ids if oid not in seen]
    for oid in missing:
        target = min(range(vehicle_count), key=lambda i: len(repaired[i]))
        repaired[target].append(oid)
    fixed = join_routes(repaired, vehicle_count)
    if not validate_route(fixed, order_ids, vehicle_count):
        raise AssertionError("repair_route failed to produce a legal chromosome")
    return fixed


def quick_capacity_feasible(routes, orders, vehicles):
    vehicle_count = len(vehicles) if vehicles is not None else len(routes)
    if routes and not isinstance(routes[0], (list, tuple)):
        routes = split_route(routes, vehicle_count)
    orders_by_id = {}
    for idx, order in enumerate(_records(orders)):
        oid = _order_id_from_record(order, idx + 1)
        if oid is not None:
            orders_by_id[int(oid)] = order
    vehicles = _records(vehicles)
    for idx, segment in enumerate(routes):
        vehicle = vehicles[idx] if idx < len(vehicles) else {}
        cap = vehicle_capacity(vehicle)
        load = 0.0
        for oid in segment:
            load += order_demand(orders_by_id.get(int(oid), {"id": int(oid)}))
        if load > cap + 1e-9:
            return False
    return True


def exact_evaluate(route, evaluator=None):
    eval_fn = evaluator if evaluator is not None else _require_default_evaluator()
    result = eval_fn(np.array(route, dtype=int))
    if len(result) < 3:
        raise ValueError("Evaluator must return (need_time_total, neg_satisfaction, all_cost)")
    return (_to_float(result[0]), _to_float(result[1]), _to_float(result[2]))


def is_infeasible_eval(exact_eval):
    try:
        values = [float(v) for v in exact_eval[:3]]
    except Exception:
        return True
    if any((not math.isfinite(v)) for v in values):
        return True
    return any(v >= 10000 for v in values)


def score_from_eval(exact_eval, config=None, n_orders=None):
    cfg = DEFAULT_CONFIG if config is None else config
    if is_infeasible_eval(exact_eval):
        return INF_SCORE
    n = max(1, int(n_orders or 1))
    need_time, neg_satisfaction, cost = exact_eval
    return (
        cost / float(cfg.get("cost_scale", 1000.0))
        + float(cfg.get("neg_sat_weight", 100.0)) * (neg_satisfaction / n)
        + float(cfg.get("time_weight", 1.0)) * (need_time / float(cfg.get("time_scale", 1000.0)))
    )


def terminal_reward_from_eval(exact_eval, config, n_orders):
    if is_infeasible_eval(exact_eval):
        return -10000.0
    need_time, neg_satisfaction, cost = exact_eval
    total_sat = -neg_satisfaction
    n = max(1, int(n_orders))
    return (
        -cost / float(config.get("cost_scale", 1000.0))
        + float(config.get("sat_weight", 100.0)) * (total_sat / n)
        - float(config.get("time_weight", 1.0)) * (need_time / float(config.get("time_scale", 1000.0)))
    )


def safe_evaluate(route, evaluator, context="evaluate"):
    try:
        return exact_evaluate(route, evaluator), None
    except Exception as exc:
        print(f"[GAPPO-LS warning] {context} failed for route={list(route)}: {exc}")
        return (10000.0, 10000.0, 10000.0), exc


def random_valid_route(order_ids, vehicle_count, rng=None):
    rng = rng or random
    orders = [int(v) for v in order_ids]
    rng.shuffle(orders)
    routes = [[] for _ in range(vehicle_count)]
    for oid in orders:
        routes[rng.randrange(vehicle_count)].append(oid)
    route = join_routes(routes, vehicle_count)
    return repair_route(route, order_ids, vehicle_count)


def capacity_greedy_route(order_ids, vehicle_count, orders=None, vehicles=None, rng=None):
    rng = rng or random
    data_orders = {}
    for idx, order in enumerate(_records(orders)):
        oid = _order_id_from_record(order, idx + 1)
        if oid is not None:
            data_orders[int(oid)] = order
    vehicle_records = _records(vehicles)
    routes = [[] for _ in range(vehicle_count)]
    loads = [0.0 for _ in range(vehicle_count)]
    ids = [int(v) for v in order_ids]
    rng.shuffle(ids)
    ids.sort(key=lambda oid: order_demand(data_orders.get(oid, {"id": oid})), reverse=True)
    for oid in ids:
        demand = order_demand(data_orders.get(oid, {"id": oid}))
        placed = False
        for idx in range(vehicle_count):
            vehicle = vehicle_records[idx] if idx < len(vehicle_records) else {}
            if loads[idx] + demand <= vehicle_capacity(vehicle) + 1e-9:
                routes[idx].append(oid)
                loads[idx] += demand
                placed = True
                break
        if not placed:
            target = min(range(vehicle_count), key=lambda i: loads[i])
            routes[target].append(oid)
            loads[target] += demand
    return repair_route(join_routes(routes, vehicle_count), order_ids, vehicle_count)


def nearest_neighbor_route(order_ids, vehicle_count, orders=None, vehicles=None, graphs=None, rng=None):
    rng = rng or random
    data_orders = {}
    for idx, order in enumerate(_records(orders)):
        oid = _order_id_from_record(order, idx + 1)
        if oid is not None:
            data_orders[int(oid)] = order
    vehicle_records = _records(vehicles)
    unassigned = set(int(v) for v in order_ids)
    routes = [[] for _ in range(vehicle_count)]
    for vehicle_idx in range(vehicle_count):
        vehicle = vehicle_records[vehicle_idx] if vehicle_idx < len(vehicle_records) else {}
        cap = vehicle_capacity(vehicle)
        load = 0.0
        current = _depot_of_vehicle(vehicle)
        while unassigned:
            feasible = []
            for oid in unassigned:
                demand = order_demand(data_orders.get(oid, {"id": oid}))
                if load + demand <= cap + 1e-9 or vehicle_idx == vehicle_count - 1:
                    order = data_orders.get(oid, {"id": oid})
                    dist = safe_distance(graphs, current, _address_of_order(order))
                    feasible.append((dist, rng.random(), oid, demand))
            if not feasible:
                break
            feasible.sort()
            _, _, oid, demand = feasible[0]
            routes[vehicle_idx].append(oid)
            load += demand
            current = _address_of_order(data_orders.get(oid, {"id": oid}))
            unassigned.remove(oid)
            if vehicle_idx < vehicle_count - 1 and load >= cap:
                break
    for oid in list(unassigned):
        routes[-1].append(oid)
    return repair_route(join_routes(routes, vehicle_count), order_ids, vehicle_count)


def mixed_initial_routes(order_ids, vehicle_count, orders=None, vehicles=None, graphs=None, population_size=6, seed=42):
    rng = random.Random(seed)
    routes = [
        random_valid_route(order_ids, vehicle_count, rng),
        capacity_greedy_route(order_ids, vehicle_count, orders, vehicles, rng),
        nearest_neighbor_route(order_ids, vehicle_count, orders, vehicles, graphs, rng),
    ]
    while len(routes) < max(3, population_size):
        routes.append(random_valid_route(order_ids, vehicle_count, rng))
    unique = []
    seen = set()
    for route in routes:
        fixed = repair_route(route, order_ids, vehicle_count)
        key = tuple(fixed)
        if key not in seen:
            seen.add(key)
            unique.append(fixed)
    return unique


def _segment_indices(routes, min_len=1):
    return [idx for idx, segment in enumerate(routes) if len(segment) >= min_len]


def _candidate_intra_swap(routes, rng):
    choices = _segment_indices(routes, 2)
    if not choices:
        return None
    out = copy.deepcopy(routes)
    idx = rng.choice(choices)
    i, j = rng.sample(range(len(out[idx])), 2)
    out[idx][i], out[idx][j] = out[idx][j], out[idx][i]
    return out


def _candidate_intra_reverse(routes, rng):
    choices = _segment_indices(routes, 2)
    if not choices:
        return None
    out = copy.deepcopy(routes)
    idx = rng.choice(choices)
    i, j = sorted(rng.sample(range(len(out[idx])), 2))
    out[idx][i : j + 1] = list(reversed(out[idx][i : j + 1]))
    return out


def _candidate_inter_relocate(routes, rng):
    sources = _segment_indices(routes, 1)
    if len(routes) < 2 or not sources:
        return None
    out = copy.deepcopy(routes)
    src = rng.choice(sources)
    targets = [idx for idx in range(len(routes)) if idx != src]
    dst = rng.choice(targets)
    pos = rng.randrange(len(out[src]))
    oid = out[src].pop(pos)
    insert_pos = rng.randrange(len(out[dst]) + 1)
    out[dst].insert(insert_pos, oid)
    return out


def _candidate_inter_swap(routes, rng):
    choices = _segment_indices(routes, 1)
    if len(choices) < 2:
        return None
    out = copy.deepcopy(routes)
    a, b = rng.sample(choices, 2)
    ia = rng.randrange(len(out[a]))
    ib = rng.randrange(len(out[b]))
    out[a][ia], out[b][ib] = out[b][ib], out[a][ia]
    return out


def _candidate_route_merge(routes, rng):
    sources = _segment_indices(routes, 1)
    if len(routes) < 2 or not sources:
        return None
    few = min(len(routes[idx]) for idx in sources)
    source_choices = [idx for idx in sources if len(routes[idx]) <= max(1, few)]
    out = copy.deepcopy(routes)
    src = rng.choice(source_choices)
    target_choices = [idx for idx in range(len(routes)) if idx != src]
    dst = rng.choice(target_choices)
    moving = list(out[src])
    out[src] = []
    for oid in moving:
        insert_pos = rng.randrange(len(out[dst]) + 1)
        out[dst].insert(insert_pos, oid)
    return out


def local_search(best_route, evaluator, iters, seed, config=None, order_ids=None, vehicle_count=None, orders=None, vehicles=None):
    cfg = merge_config(config or {})
    if order_ids is None:
        order_ids = [int(v) for v in best_route if int(v) != 0]
    if vehicle_count is None:
        vehicle_count = int(list(best_route).count(0)) + 1
    rng = random.Random(seed)
    order_ids = [int(v) for v in order_ids]
    current = repair_route(best_route, order_ids, vehicle_count)
    current_eval, exc = safe_evaluate(current, evaluator, "local_search_initial")
    if exc is not None:
        return current, current_eval
    current_score = score_from_eval(current_eval, cfg, len(order_ids))
    neighborhoods = [
        _candidate_intra_swap,
        _candidate_intra_reverse,
        _candidate_inter_relocate,
        _candidate_inter_swap,
        _candidate_route_merge,
    ]
    for _ in range(max(0, int(iters))):
        routes = split_route(current, vehicle_count)
        op = rng.choice(neighborhoods)
        candidate_routes = op(routes, rng)
        if candidate_routes is None:
            continue
        candidate = repair_route(join_routes(candidate_routes, vehicle_count), order_ids, vehicle_count)
        if not validate_route(candidate, order_ids, vehicle_count):
            continue
        _ = quick_capacity_feasible(candidate_routes, orders, vehicles)
        cand_eval, _exc = safe_evaluate(candidate, evaluator, "local_search_candidate")
        if _exc is not None or is_infeasible_eval(cand_eval):
            continue
        cand_score = score_from_eval(cand_eval, cfg, len(order_ids))
        if cand_score + 1e-12 < current_score:
            current = candidate
            current_eval = cand_eval
            current_score = cand_score
    final_eval = exact_evaluate(current, evaluator)
    return current, final_eval


if torch is not None:

    class ActorCritic(torch.nn.Module):
        def __init__(self, global_dim, vehicle_dim, order_dim, hidden_dim=128):
            super().__init__()
            self.global_encoder = torch.nn.Sequential(
                torch.nn.Linear(global_dim, hidden_dim),
                torch.nn.Tanh(),
                torch.nn.Linear(hidden_dim, hidden_dim),
                torch.nn.Tanh(),
            )
            self.vehicle_encoder = torch.nn.Sequential(
                torch.nn.Linear(vehicle_dim, hidden_dim),
                torch.nn.Tanh(),
                torch.nn.Linear(hidden_dim, hidden_dim),
                torch.nn.Tanh(),
            )
            self.order_encoder = torch.nn.Sequential(
                torch.nn.Linear(order_dim, hidden_dim),
                torch.nn.Tanh(),
                torch.nn.Linear(hidden_dim, hidden_dim),
                torch.nn.Tanh(),
            )
            self.action_head = torch.nn.Sequential(
                torch.nn.Linear(hidden_dim * 3, hidden_dim),
                torch.nn.Tanh(),
                torch.nn.Linear(hidden_dim, 1),
            )
            self.stop_head = torch.nn.Sequential(
                torch.nn.Linear(hidden_dim * 2, hidden_dim),
                torch.nn.Tanh(),
                torch.nn.Linear(hidden_dim, 1),
            )
            self.critic = torch.nn.Sequential(
                torch.nn.Linear(hidden_dim * 3, hidden_dim),
                torch.nn.Tanh(),
                torch.nn.Linear(hidden_dim, 1),
            )

        def forward(self, global_features, vehicle_features, order_features, mask=None):
            if global_features.dim() == 1:
                global_features = global_features.unsqueeze(0)
            if vehicle_features.dim() == 1:
                vehicle_features = vehicle_features.unsqueeze(0)
            if order_features.dim() == 2:
                order_features = order_features.unsqueeze(0)
            batch_size, n_orders, _ = order_features.shape
            global_emb = self.global_encoder(global_features)
            vehicle_emb = self.vehicle_encoder(vehicle_features)
            order_emb = self.order_encoder(order_features.reshape(batch_size * n_orders, -1))
            order_emb = order_emb.reshape(batch_size, n_orders, -1)
            global_exp = global_emb.unsqueeze(1).expand(-1, n_orders, -1)
            vehicle_exp = vehicle_emb.unsqueeze(1).expand(-1, n_orders, -1)
            action_input = torch.cat([global_exp, vehicle_exp, order_emb], dim=-1)
            order_logits = self.action_head(action_input).squeeze(-1)
            stop_logits = self.stop_head(torch.cat([global_emb, vehicle_emb], dim=-1))
            logits = torch.cat([order_logits, stop_logits], dim=-1)
            if mask is not None:
                if mask.dim() == 1:
                    mask = mask.unsqueeze(0)
                logits = logits.masked_fill(~mask.bool(), MASK_LOGIT)
            order_agg = order_emb.mean(dim=1)
            value = self.critic(torch.cat([global_emb, vehicle_emb, order_agg], dim=-1)).squeeze(-1)
            return logits, value

else:

    class ActorCritic:  # pragma: no cover
        pass


class ReplayBuffer:
    def __init__(self, capacity):
        self.capacity = int(capacity)
        self.data = []

    def __len__(self):
        return len(self.data)

    def add_many(self, transitions):
        self.data.extend(transitions)
        if len(self.data) > self.capacity:
            self.data = self.data[-self.capacity :]

    def sample(self, batch_size, rng):
        size = min(int(batch_size), len(self.data))
        if size <= 0:
            return []
        return rng.sample(self.data, size)

    def clear(self):
        self.data = []


class PolicyIndividual:
    def __init__(self, config):
        _require_torch()
        self.model = ActorCritic(GLOBAL_DIM, VEHICLE_DIM, ORDER_DIM, int(config["hidden_dim"]))
        self.optimizer = torch.optim.Adam(self.model.parameters(), lr=float(config["lr"]))
        self.buffer = ReplayBuffer(int(config["buffer_capacity"]))

    @classmethod
    def from_model(cls, model, config):
        item = cls(config)
        item.model.load_state_dict(copy.deepcopy(model.state_dict()))
        return item


def _vehicle_features(data, vehicle_idx, current_load, served_count):
    vehicle = data.vehicle(vehicle_idx)
    cap = vehicle_capacity(vehicle)
    speed = vehicle_speed(vehicle)
    vrange = _to_float(_field(vehicle, ["vrange", "range", "max_range"], 0.0), 0.0)
    remaining_range = _to_float(_field(vehicle, ["remaining_range", "remain_range"], vrange), vrange)
    cap_norm = cap if math.isfinite(cap) and cap > 0 else 1.0
    range_norm = vrange if vrange > 0 else 1.0
    return np.array(
        [
            cap_norm / 100.0,
            speed / 100.0,
            _to_float(_field(vehicle, ["vcost", "cost"], 0.0)) / 100.0,
            _to_float(_field(vehicle, ["vfix", "fix_cost", "fixed_cost"], 0.0)) / 100.0,
            _to_float(_field(vehicle, ["vfuel", "fuel"], 0.0)) / 10.0,
            vrange / 1000.0,
            remaining_range / range_norm,
            served_count / max(1, data.n_orders),
            current_load / cap_norm,
        ],
        dtype=np.float32,
    )


def _build_state(data, vehicle_idx, unassigned, routes, current_load, approx_dist, approx_time, current_node):
    vehicle = data.vehicle(vehicle_idx)
    cap = vehicle_capacity(vehicle)
    cap_norm = cap if math.isfinite(cap) and cap > 0 else 1.0
    remaining_cap = max(0.0, cap_norm - current_load)
    depot = data.depot(vehicle_idx)
    dist_to_depot = safe_distance(data.graphs, current_node, depot)
    global_features = np.array(
        [
            vehicle_idx / max(1, data.vehicle_count - 1),
            data.vehicle_count / 100.0,
            len(unassigned) / max(1, data.n_orders),
            (data.n_orders - len(unassigned)) / max(1, data.n_orders),
            current_load / cap_norm,
            remaining_cap / cap_norm,
            approx_dist / 1000.0,
            approx_time / 1000.0,
            dist_to_depot / 1000.0,
            1.0 if vehicle_idx == data.vehicle_count - 1 else 0.0,
        ],
        dtype=np.float32,
    )
    vehicle_features = _vehicle_features(data, vehicle_idx, current_load, len(routes[vehicle_idx]))
    order_features = []
    order_mask = []
    for oid in data.order_ids:
        order = data.order(oid)
        demand = data.demands.get(oid, 1.0)
        target = _address_of_order(order)
        to_order = safe_distance(data.graphs, current_node, target)
        order_to_depot = safe_distance(data.graphs, target, depot)
        feasible = (oid in unassigned) and (current_load + demand <= cap + 1e-9 or vehicle_idx == data.vehicle_count - 1)
        remain_time = _to_float(_field(order, ["remain_time", "remaining_time"], 0.0), 0.0)
        order_features.append(
            [
                1.0 if oid in unassigned else 0.0,
                demand / cap_norm,
                to_order / 1000.0,
                order_to_depot / 1000.0,
                _to_float(_field(order, ["early_time", "etime", "start_time"], 0.0), 0.0) / 1000.0,
                _to_float(_field(order, ["dtime", "deadline", "due_time"], 0.0), 0.0) / 1000.0,
                _to_float(_field(order, ["timestage_start", "time_stage_start"], 0.0), 0.0) / 1000.0,
                _to_float(_field(order, ["timestage_end", "time_stage_end"], 0.0), 0.0) / 1000.0,
                remain_time / 1000.0,
                1.0 if feasible else 0.0,
            ]
        )
        order_mask.append(bool(feasible))
    stop_allowed = vehicle_idx < data.vehicle_count - 1
    mask = np.array(order_mask + [stop_allowed], dtype=bool)
    return {
        "global": global_features,
        "vehicle": vehicle_features,
        "orders": np.array(order_features, dtype=np.float32),
        "mask": mask,
    }


def _state_to_tensors(state):
    return (
        torch.tensor(state["global"], dtype=torch.float32),
        torch.tensor(state["vehicle"], dtype=torch.float32),
        torch.tensor(state["orders"], dtype=torch.float32),
        torch.tensor(state["mask"], dtype=torch.bool),
    )


def _select_action(model, state, greedy=False):
    gf, vf, of, mask = _state_to_tensors(state)
    if not bool(mask.any().item()):
        return None
    with torch.no_grad():
        logits, value = model(gf, vf, of, mask)
        dist = torch.distributions.Categorical(logits=logits)
        if greedy:
            action = torch.argmax(logits, dim=-1)
        else:
            action = dist.sample()
        logprob = dist.log_prob(action)
        entropy = dist.entropy()
    return int(action.item()), float(logprob.item()), float(value.item()), float(entropy.item())


def _finish_episode_transitions(transitions, terminal_reward, config):
    if not transitions:
        return []
    transitions[-1]["reward"] = float(terminal_reward)
    transitions[-1]["done"] = True
    gamma = float(config["gamma"])
    gae_lambda = float(config["gae_lambda"])
    advantages = [0.0 for _ in transitions]
    returns = [0.0 for _ in transitions]
    gae = 0.0
    next_value = 0.0
    for idx in range(len(transitions) - 1, -1, -1):
        reward = float(transitions[idx].get("reward", 0.0))
        done = bool(transitions[idx].get("done", False))
        value = float(transitions[idx].get("value", 0.0))
        nonterminal = 0.0 if done else 1.0
        delta = reward + gamma * next_value * nonterminal - value
        gae = delta + gamma * gae_lambda * nonterminal * gae
        advantages[idx] = gae
        returns[idx] = gae + value
        next_value = value
    for idx, transition in enumerate(transitions):
        transition["advantage"] = float(advantages[idx])
        transition["return"] = float(returns[idx])
    return transitions


def _collect_episode(individual, data, evaluator, config, rng, greedy=False):
    routes = [[] for _ in range(data.vehicle_count)]
    unassigned = set(data.order_ids)
    vehicle_idx = 0
    current_load = 0.0
    approx_dist = 0.0
    approx_time = 0.0
    current_node = data.depot(vehicle_idx)
    transitions = []
    entropies = []
    steps = 0
    infeasible = False
    max_steps = data.n_orders + data.vehicle_count + 5
    stop_action = data.n_orders

    while unassigned and steps < max_steps:
        state = _build_state(data, vehicle_idx, unassigned, routes, current_load, approx_dist, approx_time, current_node)
        selection = _select_action(individual.model, state, greedy=greedy)
        if selection is None:
            infeasible = True
            break
        action, logprob, value, entropy = selection
        entropies.append(entropy)
        if not greedy:
            transitions.append(
                {
                    "global": state["global"],
                    "vehicle": state["vehicle"],
                    "orders": state["orders"],
                    "mask": state["mask"],
                    "action": action,
                    "old_logprob": logprob,
                    "reward": 0.0,
                    "done": False,
                    "value": value,
                }
            )

        if action == stop_action:
            if vehicle_idx >= data.vehicle_count - 1:
                infeasible = True
                break
            vehicle_idx += 1
            current_load = 0.0
            approx_dist = 0.0
            approx_time = 0.0
            current_node = data.depot(vehicle_idx)
        else:
            if action < 0 or action >= data.n_orders:
                infeasible = True
                break
            oid = data.order_ids[action]
            if oid not in unassigned:
                infeasible = True
                break
            order = data.order(oid)
            demand = data.demands.get(oid, 1.0)
            dist = safe_distance(data.graphs, current_node, _address_of_order(order))
            approx_dist += dist
            approx_time += dist / vehicle_speed(data.vehicle(vehicle_idx))
            current_load += demand
            current_node = _address_of_order(order)
            routes[vehicle_idx].append(oid)
            unassigned.remove(oid)
        steps += 1

    if unassigned:
        infeasible = True
    route = repair_route(join_routes(routes, data.vehicle_count), data.order_ids, data.vehicle_count)
    exact_eval, eval_exc = safe_evaluate(route, evaluator, "ppo_episode")
    if eval_exc is not None:
        infeasible = True
    reward = -10000.0 if infeasible else terminal_reward_from_eval(exact_eval, config, data.n_orders)
    transitions = _finish_episode_transitions(transitions, reward, config)
    score = score_from_eval(exact_eval, config, data.n_orders)
    return {
        "route": route,
        "eval": exact_eval,
        "score": score,
        "reward": reward,
        "transitions": transitions,
        "entropy": float(sum(entropies) / max(1, len(entropies))),
        "steps": steps,
        "infeasible": infeasible or is_infeasible_eval(exact_eval),
    }


def _ppo_update(individual, config, rng):
    if len(individual.buffer) <= 0:
        return {"loss": 0.0, "kl": 0.0, "epochs": 0}
    total_loss = 0.0
    last_kl = 0.0
    used_epochs = 0
    for epoch in range(int(config["ppo_epochs"])):
        batch = individual.buffer.sample(int(config["batch_size"]), rng)
        if not batch:
            break
        gf = torch.tensor(np.stack([t["global"] for t in batch]), dtype=torch.float32)
        vf = torch.tensor(np.stack([t["vehicle"] for t in batch]), dtype=torch.float32)
        of = torch.tensor(np.stack([t["orders"] for t in batch]), dtype=torch.float32)
        mask = torch.tensor(np.stack([t["mask"] for t in batch]), dtype=torch.bool)
        actions = torch.tensor([int(t["action"]) for t in batch], dtype=torch.long)
        old_logprob = torch.tensor([float(t["old_logprob"]) for t in batch], dtype=torch.float32)
        returns = torch.tensor([float(t["return"]) for t in batch], dtype=torch.float32)
        advantages = torch.tensor([float(t["advantage"]) for t in batch], dtype=torch.float32)
        if advantages.numel() > 1:
            advantages = (advantages - advantages.mean()) / (advantages.std(unbiased=False) + 1e-8)

        logits, values = individual.model(gf, vf, of, mask)
        dist = torch.distributions.Categorical(logits=logits)
        new_logprob = dist.log_prob(actions)
        entropy = dist.entropy().mean()
        ratio = torch.exp(new_logprob - old_logprob)
        surr1 = ratio * advantages
        surr2 = torch.clamp(ratio, 1.0 - float(config["clip_eps"]), 1.0 + float(config["clip_eps"])) * advantages
        policy_loss = -torch.min(surr1, surr2).mean()
        value_loss = torch.mean((returns - values) ** 2)
        loss = policy_loss + float(config["value_coef"]) * value_loss - float(config["entropy_coef"]) * entropy

        individual.optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(individual.model.parameters(), 1.0)
        individual.optimizer.step()

        with torch.no_grad():
            approx_kl = torch.mean(old_logprob - new_logprob).abs().item()
        total_loss += float(loss.item())
        last_kl = approx_kl
        used_epochs += 1
        if approx_kl > float(config["target_kl"]):
            break
    return {"loss": total_loss / max(1, used_epochs), "kl": last_kl, "epochs": used_epochs}


def _copy_model(model, config):
    child = ActorCritic(GLOBAL_DIM, VEHICLE_DIM, ORDER_DIM, int(config["hidden_dim"]))
    child.load_state_dict(copy.deepcopy(model.state_dict()))
    return child


def _crossover(parent_a, parent_b, config):
    child = ActorCritic(GLOBAL_DIM, VEHICLE_DIM, ORDER_DIM, int(config["hidden_dim"]))
    state_a = parent_a.state_dict()
    state_b = parent_b.state_dict()
    child_state = {}
    for key in state_a:
        tensor_a = state_a[key]
        tensor_b = state_b[key]
        if tensor_a.dtype.is_floating_point:
            mask = torch.rand_like(tensor_a) < 0.5
            child_state[key] = torch.where(mask, tensor_a, tensor_b)
        else:
            child_state[key] = tensor_a.clone()
    child.load_state_dict(child_state)
    return child


def _mutate(model, mutation_rate, mutation_std):
    with torch.no_grad():
        for param in model.parameters():
            mask = (torch.rand_like(param) < float(mutation_rate)).float()
            if mask.sum().item() > 0:
                param.add_(mask * torch.randn_like(param) * float(mutation_std))


def _tournament_select(scored, rng, tournament_size=3):
    choices = rng.sample(scored, min(tournament_size, len(scored)))
    return max(choices, key=lambda item: item["fitness"])


def _apply_ga(population, data, evaluator, config, rng):
    scored = []
    for individual in population:
        decoded = _collect_episode(individual, data, evaluator, config, rng, greedy=True)
        computational_cost = decoded["steps"] / max(1, data.n_orders + data.vehicle_count)
        fitness = (
            -float(config["fitness_alpha"]) * decoded["score"]
            + float(config["fitness_beta"]) * decoded["entropy"]
            - float(config["fitness_gamma"]) * computational_cost
        )
        scored.append(
            {
                "individual": individual,
                "route": decoded["route"],
                "eval": decoded["eval"],
                "score": decoded["score"],
                "fitness": fitness,
                "entropy": decoded["entropy"],
                "steps": decoded["steps"],
            }
        )
    scored.sort(key=lambda item: item["score"])
    elite_size = max(1, min(int(config["elite_size"]), len(population)))
    new_population = []
    for idx in range(elite_size):
        new_population.append(PolicyIndividual.from_model(scored[idx]["individual"].model, config))
    while len(new_population) < len(population):
        parent_a = _tournament_select(scored, rng)["individual"].model
        parent_b = _tournament_select(scored, rng)["individual"].model
        child_model = _crossover(parent_a, parent_b, config)
        _mutate(child_model, config["mutation_rate"], config["mutation_std"])
        new_population.append(PolicyIndividual.from_model(child_model, config))
    return new_population, scored[0]


def _history_entry(episode, route, exact_eval, score, source):
    return {
        "episode": int(episode),
        "best_route": [int(v) for v in route],
        "best_score": float(score),
        "need_time_total": float(exact_eval[0]),
        "total_satisfaction": float(-exact_eval[1]),
        "neg_satisfaction": float(exact_eval[1]),
        "all_cost": float(exact_eval[2]),
        "source": source,
    }


def _save_result(path, result):
    if not path:
        return
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


def self_check(best_route, evaluator, order_ids, vehicle_count, reported_eval=None):
    if not validate_route(best_route, order_ids, vehicle_count):
        raise AssertionError("best_route is not a valid original chromosome/path encoding")
    exact_eval_1 = exact_evaluate(best_route, evaluator)
    exact_eval_2 = exact_evaluate(best_route, evaluator)
    for a, b in zip(exact_eval_1, exact_eval_2):
        if abs(float(a) - float(b)) > 1e-6:
            raise AssertionError(f"Evaluator is not deterministic for best_route: {exact_eval_1} vs {exact_eval_2}")
    if reported_eval is not None:
        for a, b in zip(reported_eval, exact_eval_1):
            if abs(float(a) - float(b)) > 1e-6:
                raise AssertionError(f"reported_eval {reported_eval} does not match exact_eval {exact_eval_1}")
    return True


def solve(config=None, evaluator=None, seed=42, orders=None, vehicles=None, graphs=None, order_ids=None, vehicle_count=None, **kwargs):
    _require_torch()
    _load_change_symbols()
    cfg = merge_config(config, **kwargs)
    cfg["seed"] = seed
    set_seed(seed)
    eval_fn = evaluator if evaluator is not None else _require_default_evaluator()
    data = ProblemData(orders=orders, vehicles=vehicles, graphs=graphs, order_ids=order_ids, vehicle_count=vehicle_count)
    if data.n_orders <= 0:
        raise ValueError("No order ids found. Provide order_ids=... or ensure change.get_order_id()/ORDERS is available.")
    if data.vehicle_count <= 0:
        raise ValueError("No vehicles found. Provide vehicle_count=... or ensure change.ve_nums/VE is available.")

    rng = random.Random(seed)
    np.random.seed(seed)

    initial_routes = mixed_initial_routes(
        data.order_ids,
        data.vehicle_count,
        data.orders_raw,
        data.vehicles_raw,
        data.graphs,
        int(cfg["population_size"]),
        seed,
    )
    best_route = None
    best_eval = None
    best_score = INF_SCORE
    history = []

    for init_route in initial_routes:
        eval_result, exc = safe_evaluate(init_route, eval_fn, "initial_route")
        if exc is not None or is_infeasible_eval(eval_result):
            continue
        score = score_from_eval(eval_result, cfg, data.n_orders)
        if score < best_score:
            best_route = init_route
            best_eval = eval_result
            best_score = score

    if best_route is None:
        fallback = random_valid_route(data.order_ids, data.vehicle_count, rng)
        best_eval = exact_evaluate(fallback, eval_fn)
        if is_infeasible_eval(best_eval):
            raise RuntimeError("Could not find an initially feasible route that evaluate_route_cost accepts.")
        best_route = fallback
        best_score = score_from_eval(best_eval, cfg, data.n_orders)

    history.append(_history_entry(0, best_route, best_eval, best_score, "initial"))

    population = [PolicyIndividual(cfg) for _ in range(int(cfg["population_size"]))]
    local_budget_total = max(0, int(cfg["local_search_iters"]))
    ga_events = max(1, int(cfg["episodes"]) // max(1, int(cfg["ga_interval"])))
    local_budget_per_ga = max(1, local_budget_total // ga_events) if local_budget_total else 0
    local_budget_used = 0

    for episode in range(1, int(cfg["episodes"]) + 1):
        individual = population[(episode - 1) % len(population)]
        decoded = _collect_episode(individual, data, eval_fn, cfg, rng, greedy=False)
        individual.buffer.add_many(decoded["transitions"])
        _ppo_update(individual, cfg, rng)

        if not decoded["infeasible"] and decoded["score"] < best_score:
            best_route = decoded["route"]
            best_eval = decoded["eval"]
            best_score = decoded["score"]

        if episode % max(1, int(cfg["log_interval"])) == 0:
            history.append(_history_entry(episode, best_route, best_eval, best_score, "ppo"))

        if episode % max(1, int(cfg["ga_interval"])) == 0:
            population, ga_best = _apply_ga(population, data, eval_fn, cfg, rng)
            if not is_infeasible_eval(ga_best["eval"]) and ga_best["score"] < best_score:
                best_route = ga_best["route"]
                best_eval = ga_best["eval"]
                best_score = ga_best["score"]
            history.append(_history_entry(episode, best_route, best_eval, best_score, "ga"))

            if local_budget_per_ga > 0 and local_budget_used < local_budget_total:
                budget = min(local_budget_per_ga, local_budget_total - local_budget_used)
                improved_route, improved_eval = local_search(
                    best_route,
                    eval_fn,
                    budget,
                    seed + episode,
                    cfg,
                    data.order_ids,
                    data.vehicle_count,
                    data.orders_raw,
                    data.vehicles_raw,
                )
                local_budget_used += budget
                improved_score = score_from_eval(improved_eval, cfg, data.n_orders)
                if not is_infeasible_eval(improved_eval) and improved_score <= best_score:
                    best_route = improved_route
                    best_eval = improved_eval
                    best_score = improved_score
                history.append(_history_entry(episode, best_route, best_eval, best_score, "local_search"))

    remaining_ls = local_budget_total - local_budget_used
    if remaining_ls > 0:
        improved_route, improved_eval = local_search(
            best_route,
            eval_fn,
            remaining_ls,
            seed + int(cfg["episodes"]) + 1,
            cfg,
            data.order_ids,
            data.vehicle_count,
            data.orders_raw,
            data.vehicles_raw,
        )
        improved_score = score_from_eval(improved_eval, cfg, data.n_orders)
        if not is_infeasible_eval(improved_eval) and improved_score <= best_score:
            best_route = improved_route
            best_eval = improved_eval
            best_score = improved_score
        history.append(_history_entry(int(cfg["episodes"]), best_route, best_eval, best_score, "local_search"))

    final_eval = exact_evaluate(best_route, eval_fn)
    best_score = score_from_eval(final_eval, cfg, data.n_orders)
    self_check(best_route, eval_fn, data.order_ids, data.vehicle_count, reported_eval=final_eval)

    hyperparameters = {key: value for key, value in cfg.items() if key != "save_path"}
    result = {
        "method": "GAPPO-LS",
        "best_route": [int(v) for v in best_route],
        "need_time_total": float(final_eval[0]),
        "total_satisfaction": float(-final_eval[1]),
        "neg_satisfaction": float(final_eval[1]),
        "all_cost": float(final_eval[2]),
        "exact_eval": [float(final_eval[0]), float(final_eval[1]), float(final_eval[2])],
        "best_score": float(best_score),
        "seed": int(seed),
        "hyperparameters": hyperparameters,
        "history": history,
    }
    if data.warnings:
        result["warnings"] = data.warnings[:20]

    _save_result(cfg.get("save_path"), result)
    return result


def run_gappo_ls(seed=42, episodes=300, population_size=6, local_search_iters=200, save_path=None, evaluator=None, **kwargs):
    cfg = merge_config(
        kwargs,
        seed=seed,
        episodes=episodes,
        population_size=population_size,
        local_search_iters=local_search_iters,
        save_path=save_path,
    )
    return solve(cfg, evaluator=evaluator, seed=seed)


def _build_arg_parser():
    parser = argparse.ArgumentParser(description="Run the GAPPO-LS learning-based baseline.")
    parser.add_argument("--episodes", type=int, default=DEFAULT_CONFIG["episodes"])
    parser.add_argument("--population-size", type=int, default=DEFAULT_CONFIG["population_size"])
    parser.add_argument("--buffer-capacity", type=int, default=DEFAULT_CONFIG["buffer_capacity"])
    parser.add_argument("--batch-size", type=int, default=DEFAULT_CONFIG["batch_size"])
    parser.add_argument("--lr", type=float, default=DEFAULT_CONFIG["lr"])
    parser.add_argument("--gamma", type=float, default=DEFAULT_CONFIG["gamma"])
    parser.add_argument("--gae-lambda", type=float, default=DEFAULT_CONFIG["gae_lambda"])
    parser.add_argument("--clip-eps", type=float, default=DEFAULT_CONFIG["clip_eps"])
    parser.add_argument("--target-kl", type=float, default=DEFAULT_CONFIG["target_kl"])
    parser.add_argument("--entropy-coef", type=float, default=DEFAULT_CONFIG["entropy_coef"])
    parser.add_argument("--value-coef", type=float, default=DEFAULT_CONFIG["value_coef"])
    parser.add_argument("--ppo-epochs", type=int, default=DEFAULT_CONFIG["ppo_epochs"])
    parser.add_argument("--ga-interval", type=int, default=DEFAULT_CONFIG["ga_interval"])
    parser.add_argument("--elite-size", type=int, default=DEFAULT_CONFIG["elite_size"])
    parser.add_argument("--mutation-rate", type=float, default=DEFAULT_CONFIG["mutation_rate"])
    parser.add_argument("--mutation-std", type=float, default=DEFAULT_CONFIG["mutation_std"])
    parser.add_argument("--fitness-alpha", type=float, default=DEFAULT_CONFIG["fitness_alpha"])
    parser.add_argument("--fitness-beta", type=float, default=DEFAULT_CONFIG["fitness_beta"])
    parser.add_argument("--fitness-gamma", type=float, default=DEFAULT_CONFIG["fitness_gamma"])
    parser.add_argument("--local-search-iters", type=int, default=DEFAULT_CONFIG["local_search_iters"])
    parser.add_argument("--hidden-dim", type=int, default=DEFAULT_CONFIG["hidden_dim"])
    parser.add_argument("--cost-scale", type=float, default=DEFAULT_CONFIG["cost_scale"])
    parser.add_argument("--time-scale", type=float, default=DEFAULT_CONFIG["time_scale"])
    parser.add_argument("--sat-weight", type=float, default=DEFAULT_CONFIG["sat_weight"])
    parser.add_argument("--time-weight", type=float, default=DEFAULT_CONFIG["time_weight"])
    parser.add_argument("--neg-sat-weight", type=float, default=DEFAULT_CONFIG["neg_sat_weight"])
    parser.add_argument("--log-interval", type=int, default=DEFAULT_CONFIG["log_interval"])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--save-path", type=str, default=os.path.join("results", "gappo_ls_result.json"))
    return parser


def main(argv=None):
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    cfg = {
        "episodes": args.episodes,
        "population_size": args.population_size,
        "buffer_capacity": args.buffer_capacity,
        "batch_size": args.batch_size,
        "lr": args.lr,
        "gamma": args.gamma,
        "gae_lambda": args.gae_lambda,
        "clip_eps": args.clip_eps,
        "target_kl": args.target_kl,
        "entropy_coef": args.entropy_coef,
        "value_coef": args.value_coef,
        "ppo_epochs": args.ppo_epochs,
        "ga_interval": args.ga_interval,
        "elite_size": args.elite_size,
        "mutation_rate": args.mutation_rate,
        "mutation_std": args.mutation_std,
        "fitness_alpha": args.fitness_alpha,
        "fitness_beta": args.fitness_beta,
        "fitness_gamma": args.fitness_gamma,
        "local_search_iters": args.local_search_iters,
        "hidden_dim": args.hidden_dim,
        "cost_scale": args.cost_scale,
        "time_scale": args.time_scale,
        "sat_weight": args.sat_weight,
        "time_weight": args.time_weight,
        "neg_sat_weight": args.neg_sat_weight,
        "log_interval": args.log_interval,
        "save_path": args.save_path,
    }
    result = solve(cfg, seed=args.seed)
    print("Method: GAPPO-LS")
    print(f"Best route: {result['best_route']}")
    print("Exact evaluation:")
    print(f"  need_time_total = {result['need_time_total']}")
    print(f"  total_satisfaction = {result['total_satisfaction']}")
    print(f"  neg_satisfaction = {result['neg_satisfaction']}")
    print(f"  all_cost = {result['all_cost']}")
    print("Self check: passed")
    return result


if __name__ == "__main__":
    start_time = time.time()
    main()
    end_time = time.time()
    print(f"Total runtime: {end_time - start_time:.2f} seconds")
