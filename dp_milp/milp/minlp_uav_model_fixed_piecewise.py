"""
Mixed Integer Non‑linear Programming model for a cold‑chain UAV/vehicle delivery problem.

This script implements a multi‑UAV delivery problem inspired by the “Modelling of the
Multi‑UAV Delivery Problem” section in the provided Scientific Reports template.  The
model jointly decides which orders are served by which vehicle, the order of visits
for each vehicle, the departure and arrival times, payload dynamics, energy
consumption and a fuzzy satisfaction score based on customer time windows.  It uses
Pyomo to formulate the MINLP and requires an MINLP capable solver such as COUENNE
or BONMIN (via the `pyomo.solvers.plugins.solvers` interface) to obtain solutions.

Data for customers, vehicles and the road network are loaded from a collection
of Excel workbooks.  The script assumes the following files exist in the same
directory as the script:

* ``graph.xlsx``   – Contains columns ``id``, ``gfrom``, ``gto``, ``weight``.
  Each row describes a directed edge from location ``gfrom`` to ``gto`` with
  distance ``weight``.  Locations include a depot labelled ``WareHouse`` and
  customer locations labelled ``Sp#``.
* ``orders.xlsx``  – Contains customer specific information.  Columns used
  include
    - ``id``:             integer identifier matching the order sequence.
    - ``address``:        string name of the store location (e.g. ``Sp1``).
    - ``timestage``:      fuzzy delivery window formatted as ``start-end``.
      The left endpoint of this string is interpreted as the start of the
      preferred time window and the right endpoint is the end of the
      preferred window.
    - ``dtime``:          latest acceptable delivery time (deadline).
    - ``nback``:          JSON encoded dictionary mapping commodity type to
      pickup quantities at the customer (returned goods).  The sum of these
      quantities yields the pickup weight ``r_i`` in tonnes.
    - ``buyitem``:        JSON encoded dictionary mapping commodity type to
      delivery quantities (goods bought at the depot).  The sum yields the
      delivery weight ``q_i`` in tonnes.
    - ``early_time``:     earliest acceptable arrival time (before this the
      customer is not ready).  This becomes the left tail of the fuzzy
      satisfaction function.
    - ``remain_time``:    a non‑negative waiting time in minutes that the
      driver must stay at the customer after unloading and loading.  Service
      time is proportional to the total quantity delivered and picked up.
* ``ve.xlsx``     – Contains vehicle information with columns
    - ``vid``:     identifier of the vehicle.
    - ``vtype``:   descriptive type (unused by the model but preserved).
    - ``vcapacity``: maximum payload capacity in tonnes.
    - ``speed``:   empty load speed in km/h.
    - ``vcost``:   per‑use maintenance cost (currency units).  This script
      interprets this as a maintenance cost added when a vehicle is used.
    - ``vfix``:    activation cost (currency units) incurred when a vehicle is
      dispatched.
    - ``vfuel``:   base fuel consumption rate (litres per 10 km) when empty.

The script constructs a complete directed graph where each node represents either
the depot (index 0), a customer (1..N) or the terminal depot (index N+1).  The
terminal depot is a copy of the start depot.  Distances between all pairs of
locations are computed via Dijkstra’s algorithm using the road network from
``graph.xlsx``.  Service times are computed as

::

    service_time_i = (q_i + r_i) * SERVICE_TIME_PER_TON

where ``SERVICE_TIME_PER_TON`` is a user‑supplied constant in minutes.  The
waiting time ``remain_time`` from the orders file is added after service.

Payload dependent speed and energy consumption follow the same linear forms as in
the referenced article: given vehicle ``k`` with empty speed ``v0_k`` and base
fuel rate ``e0_k``, the speed on arc ``(i,j)`` with current payload ``W_k,i``
is

::

    v_k,ij = v0_k - ALPHA * W_k,i

and the per‑distance energy rate (litres per 10 km) on the same arc is

::

    eta_k,ij = e0_k + BETA * W_k,i

The total energy consumed on arc ``(i,j)`` is ``distance_ij/10 * eta_k,ij`` if
the vehicle travels that arc.

Departure time from the depot for vehicle ``k`` is

::

    B_k0 = DEPOT_LOADING_TIME_PER_TON * sum_i q_i * z_k,i

where ``z_k,i`` is a binary variable indicating customer ``i`` is serviced by
vehicle ``k``.  Arrival times, service start and completion times propagate
through the route via big‑M constraints.  A fuzzy trapezoidal satisfaction
function is implemented through Pyomo’s Piecewise component with breakpoints
``(early_time, time_window_start, time_window_end, deadline)`` and values
``(0,1,1,0)``.

The objective can be either a weighted sum of normalized total cost and the
negative of total satisfaction (when ``theta`` is between 0 and 1), or a
lexicographic bi‑objective solved in two stages (when ``lexicographic=True``).
Total cost comprises energy cost, fixed activation cost and maintenance cost.  A
user parameter ``fuel_price_per_L`` converts litres to currency.  The
satisfaction objective rewards higher satisfaction values.  Note that the
overall satisfaction is the average of customer satisfaction values.

To solve the model you need a solver capable of handling mixed integer
non‑linear programs.  COUENNE and BONMIN are open source solvers compatible
with Pyomo.  You may need to install them separately and make them available
through Pyomo’s SolverFactory.  For example, after installing the COIN‑OR
Bonmin binaries you can solve via

::

    python minlp_uav_model.py --solver bonmin

or

    python minlp_uav_model.py --solver couenne

If no solver name is supplied, the script will simply build the model and
report the number of variables and constraints.

Note: Pyomo is required to run this script.  It is not installed by
default in this environment but can be installed via pip by the user.

"""

import argparse
import json
import os
import sys
from typing import Dict, List, Tuple

import pandas as pd
import networkx as nx

try:
    import pyomo.environ as pyo
    from pyomo.environ import Var, RangeSet, Param, Set, Constraint, Objective, Binary, NonNegativeReals
    from pyomo.environ import SolverFactory, value
except ImportError as exc:  # pragma: no cover
    raise RuntimeError(
        "Pyomo is required to run this script. Please install pyomo via pip: pip install pyomo"
    )


# ---------------------------------------------------------------------------
# Constants – these may be tuned by the user
# ---------------------------------------------------------------------------

# Cost of a litre of fuel in monetary units
FUEL_PRICE_PER_L = 1.0

# Rate (minutes per tonne) to load at the depot before departure
DEPOT_LOADING_TIME_PER_TON = 3.0

# Rate (minutes per tonne) to unload and load goods at customers
SERVICE_TIME_PER_TON = 3.0

# Linear coefficient: decrease in speed (km/h) per tonne of payload
ALPHA = 0.1

# Linear coefficient: increase in fuel rate (litres/10km) per tonne of payload
BETA = 0.01

# Big‑M for time and payload constraints.  Should be sufficiently large.
BIG_M_TIME = 1e6
BIG_M_PAYLOAD = 1e6


def parse_orders(orders_path: str) -> pd.DataFrame:
    """Load orders from Excel and process JSON fields.

    Returns a DataFrame with columns:
    ``id``, ``location``, ``q_i`` (delivery weight), ``r_i`` (pickup weight),
    ``early`` (earliest arrival), ``start`` (start of preferred window),
    ``end`` (end of preferred window), ``deadline`` (latest arrival),
    ``wait`` (extra waiting time), and ``service_time`` (minutes per visit).
    """
    orders_raw = pd.read_excel(orders_path)
    processed = []
    for _, row in orders_raw.iterrows():
        order_id = int(row["id"])
        location = row["address"].strip()
        # Parse delivery weight (sum of quantities from buyitem dictionary)
        buy_dict = json.loads(row["buyitem"]) if isinstance(row["buyitem"], str) else {}
        q_i = sum(buy_dict.values()) if buy_dict else 0.0
        # Parse pickup weight (sum of quantities from nback dictionary)
        back_dict = json.loads(row["nback"]) if isinstance(row["nback"], str) else {}
        r_i = sum(back_dict.values()) if back_dict else 0.0
        # Extract preferred time window start and end from timestage
        # Format is something like "491.99999999999994-822.0"
        try:
            start_str, end_str = str(row["timestage"]).split("-")
            start = float(start_str)
            end = float(end_str)
        except Exception:
            # fallback: use same value for start and end
            start = float(row["timestage"])
            end = start
        # earliest arrival time (before this is not allowed)
        early = float(row["early_time"])
        # latest permissible arrival time (deadline)
        deadline = float(row["dtime"])
        wait = float(row["remain_time"])
        # compute service time (unload+load) in minutes
        service_time = (q_i + r_i) * SERVICE_TIME_PER_TON
        processed.append({
            "id": order_id,
            "location": location,
            "q_i": q_i,
            "r_i": r_i,
            "early": early,
            "start": start,
            "end": end,
            "deadline": deadline,
            "wait": wait,
            "service_time": service_time,
        })
    return pd.DataFrame(processed)


def build_distance_matrix(graph_path: str, orders_df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[int, str]]:
    """Compute all pairs shortest path distances and return a DataFrame.

    Nodes include the warehouse (index 0), each customer (1..N) and a terminal node
    (index N+1).  Distances are symmetric: the road network is considered
    undirected.  The function returns a DataFrame with index and columns as
    integers representing node indices and a mapping from node index to
    location name.
    """
    # Build graph
    graph_df = pd.read_excel(graph_path)
    G = nx.DiGraph()
    for _, row in graph_df.iterrows():
        G.add_edge(row["gfrom"], row["gto"], weight=row["weight"])
    # Also add reverse edges if missing (assume undirected roads)
    for u, v, data in list(G.edges(data=True)):
        if not G.has_edge(v, u):
            G.add_edge(v, u, weight=data["weight"])
    # Build mapping of node indices to location names
    mapping: Dict[int, str] = {}
    mapping[0] = "WareHouse"
    # Customers 1..N
    for idx, row in orders_df.iterrows():
        mapping[row["id"]] = row["location"]
    # Terminal node N+1 is the same as the warehouse (return depot)
    mapping[len(orders_df) + 1] = "WareHouse"
    # Compute all pairs shortest paths among these nodes
    nodes = [mapping[i] for i in range(len(mapping))]
    distances = pd.DataFrame(index=range(len(mapping)), columns=range(len(mapping)))
    for i, u in enumerate(nodes):
        # shortest path lengths from node u
        lengths = nx.single_source_dijkstra_path_length(G, u, weight="weight")
        for j, v in enumerate(nodes):
            if u == v:
                distances.iloc[i, j] = 0.0
            else:
                distances.iloc[i, j] = lengths.get(v, 1e9)
    return distances.astype(float), mapping


def parse_vehicles(ve_path: str) -> pd.DataFrame:
    """Load vehicle information and rename columns to match model notation.

    Returns a DataFrame with columns: ``k`` (vehicle id), ``Q_k`` (capacity in
    tonnes), ``v0_k`` (empty speed km/h), ``maint_k`` (maintenance cost),
    ``fix_k`` (activation cost) and ``e0_k`` (base fuel rate in litres per 10 km).
    """
    ve_raw = pd.read_excel(ve_path)
    processed = []
    for _, row in ve_raw.iterrows():
        processed.append({
            "k": int(row["vid"]),
            "Q_k": float(row["vcapacity"]),
            "v0_k": float(row["speed"]),
            "maint_k": float(row["vcost"]),
            "fix_k": float(row["vfix"]),
            "e0_k": float(row["vfuel"]),
        })
    return pd.DataFrame(processed)


def build_model(
    orders_df: pd.DataFrame,
    vehicles_df: pd.DataFrame,
    distances: pd.DataFrame,
    theta: float = 0.5,
    lexicographic: bool = False,
    fuel_price_per_L: float = FUEL_PRICE_PER_L,
) -> Tuple[pyo.ConcreteModel, Dict[int, str]]:
    """Construct the MINLP model.

    Parameters
    ----------
    orders_df : DataFrame
        Processed orders with columns described in :func:`parse_orders`.
    vehicles_df : DataFrame
        Processed vehicles with columns described in :func:`parse_vehicles`.
    distances : DataFrame
        Square matrix of distances between nodes (indices 0..N+1).
    theta : float, optional
        Weight parameter for the weighted objective.  0 < theta < 1.  Only
        relevant when lexicographic is False.
    lexicographic : bool, optional
        If True, the model will treat objectives lexicographically (minimize
        cost first, then maximize satisfaction subject to near‑optimal cost).
        The script handles lexicographic mode in a two‑stage solve if a
        suitable solver is available.
    fuel_price_per_L : float, optional
        Monetary cost per litre of fuel.

    Returns
    -------
    model : ConcreteModel
        A Pyomo ConcreteModel instance containing variables, constraints and
        objectives.  The caller must attach a solver and solve the model.
    node_map : dict
        Mapping from node index to location name, useful for interpreting
        results.
    """
    # Create model
    model = pyo.ConcreteModel()

    # Set of customers (1..n).  Node 0 is the start depot, node n+1 is end depot.
    n_customers = len(orders_df)
    model.I = Set(initialize=list(range(1, n_customers + 1)))  # customers
    model.Vehicles = Set(initialize=vehicles_df["k"].tolist())
    # Node indices 0..n+1
    model.Nodes = Set(initialize=list(range(0, n_customers + 2)))
    # Build mapping from node index to name
    node_map = {0: "Depot"}
    for _, row in orders_df.iterrows():
        node_map[int(row["id"])] = row["location"]
    node_map[n_customers + 1] = "Depot_return"

    # Parameters for orders: q_i (delivery weight), r_i (pickup), service_time, wait,
    # and fuzzy time window breakpoints (early, start, end, deadline)
    model.q = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "q_i"].values[0])
    model.r = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "r_i"].values[0])
    model.service_time = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "service_time"].values[0])
    model.wait = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "wait"].values[0])
    model.early = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "early"].values[0])
    model.start = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "start"].values[0])
    model.end = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "end"].values[0])
    model.deadline = Param(model.I, initialize=lambda model, i: orders_df.loc[orders_df["id"] == i, "deadline"].values[0])

    # Parameters for vehicles
    model.Q = Param(model.Vehicles, initialize=lambda model, k: vehicles_df.loc[vehicles_df["k"] == k, "Q_k"].values[0])
    model.v0 = Param(model.Vehicles, initialize=lambda model, k: vehicles_df.loc[vehicles_df["k"] == k, "v0_k"].values[0])
    model.e0 = Param(model.Vehicles, initialize=lambda model, k: vehicles_df.loc[vehicles_df["k"] == k, "e0_k"].values[0])
    model.maint = Param(model.Vehicles, initialize=lambda model, k: vehicles_df.loc[vehicles_df["k"] == k, "maint_k"].values[0])
    model.fix = Param(model.Vehicles, initialize=lambda model, k: vehicles_df.loc[vehicles_df["k"] == k, "fix_k"].values[0])

    # Distances between nodes (including depot and return depot).  Access via (i,j)
    def dist_init(model, i, j):
        return float(distances.iloc[i, j])
    model.dist = Param(model.Nodes, model.Nodes, initialize=dist_init)

    # Decision variables
    # x[k,i,j] = 1 if vehicle k travels from i to j.  j and i can be 0..n+1.
    model.x = Var(model.Vehicles, model.Nodes, model.Nodes, domain=Binary)

    # z[k,i] = 1 if customer i is served by vehicle k
    model.z = Var(model.Vehicles, model.I, domain=Binary)

    # y[k] = 1 if vehicle k is activated (used)
    model.y = Var(model.Vehicles, domain=Binary)

    # Sequencing variable for sub‑tour elimination (MTZ formulation).  Defined for
    # each vehicle and each customer.  Continuous variable in [1, n]
    model.u = Var(model.Vehicles, model.I, within=NonNegativeReals)

    # Departure time from depot for each vehicle
    model.B0 = Var(model.Vehicles, within=NonNegativeReals)

    # Arrival time at customer i.  Shared across vehicles: if multiple vehicles
    # service different customers they share A[i]; big‑M ensures correct linking.
    model.A = Var(model.I, within=NonNegativeReals)

    # Service completion time at customer i (including unloading and loading but
    # before waiting).  We call this T_i.
    model.T = Var(model.I, within=NonNegativeReals)

    # Departure time from customer i (after wait).  B_i.
    model.B = Var(model.I, within=NonNegativeReals)

    # Arrival time at return depot for each vehicle
    model.A_return = Var(model.Vehicles, within=NonNegativeReals)

    # Payload leaving node i for vehicle k.  For the depot start (node 0) and
    # customers.  Not defined for return depot.
    model.W = Var(model.Vehicles, model.Nodes, within=NonNegativeReals)

    # Energy consumed on arc (i,j) by vehicle k (litres)
    model.E = Var(model.Vehicles, model.Nodes, model.Nodes, within=NonNegativeReals)

    # Satisfaction variable for each customer i
    model.s = Var(model.I, bounds=(0, 1))

    # -----------------------------------------------------------------------
    # Constraints
    # -----------------------------------------------------------------------

    # (14) Each customer is served exactly once across all vehicles
    def one_service_rule(model, i):
        return sum(model.z[k, i] for k in model.Vehicles) == 1
    model.one_service = Constraint(model.I, rule=one_service_rule)

    # (15) Flow conservation: if vehicle k serves customer i then exactly one
    # outgoing arc and one incoming arc must be selected on i
    def flow_out_rule(model, k, i):
        # For customers and depot start: flow out equals z or y
        if i == 0:
            return sum(model.x[k, i, j] for j in model.Nodes if j != i) == model.y[k]
        elif i == n_customers + 1:
            # No outgoing flow from return depot
            return sum(model.x[k, i, j] for j in model.Nodes if j != i) == 0
        else:
            return sum(model.x[k, i, j] for j in model.Nodes if j != i) == model.z[k, i]
    model.flow_out = Constraint(model.Vehicles, model.Nodes, rule=flow_out_rule)

    def flow_in_rule(model, k, j):
        if j == 0:
            # No incoming flow to start depot
            return sum(model.x[k, i, j] for i in model.Nodes if i != j) == 0
        elif j == n_customers + 1:
            return sum(model.x[k, i, j] for i in model.Nodes if i != j) == model.y[k]
        else:
            return sum(model.x[k, i, j] for i in model.Nodes if i != j) == model.z[k, j]
    model.flow_in = Constraint(model.Vehicles, model.Nodes, rule=flow_in_rule)

    # Disallow loops: x[k,i,i] = 0
    def no_loop_rule(model, k, i):
        return model.x[k, i, i] == 0
    model.no_loops = Constraint(model.Vehicles, model.Nodes, rule=no_loop_rule)

    # Subtour elimination (MTZ).  Only defined on customers (not depot nodes).
    def mtz_rule(model, k, i, j):
        if i == j:
            return pyo.Constraint.Skip
        return model.u[k, i] - model.u[k, j] + n_customers * model.x[k, i, j] <= n_customers - 1
    model.subtour = Constraint(model.Vehicles, model.I, model.I, rule=mtz_rule)

    # MTZ bounds: if customer i is not served by vehicle k, u[k,i] must be 0
    def mtz_lower_rule(model, k, i):
        return model.u[k, i] >= 0
    def mtz_upper_rule(model, k, i):
        return model.u[k, i] <= n_customers * model.z[k, i]
    model.mtz_lower = Constraint(model.Vehicles, model.I, rule=mtz_lower_rule)
    model.mtz_upper = Constraint(model.Vehicles, model.I, rule=mtz_upper_rule)

    # (5) Departure time from depot: B0[k] = DEPOT_LOADING_TIME_PER_TON * sum_i q[i] * z[k,i]
    def depot_depart_time_rule(model, k):
        return model.B0[k] == DEPOT_LOADING_TIME_PER_TON * sum(model.q[i] * model.z[k, i] for i in model.I)
    model.depot_depart_time = Constraint(model.Vehicles, rule=depot_depart_time_rule)

    # (9) Service completion time T[i] = A[i] + service_time[i]
    def service_complete_rule(model, i):
        return model.T[i] == model.A[i] + model.service_time[i]
    model.service_complete = Constraint(model.I, rule=service_complete_rule)

    # (10) Departure from customer i: B[i] = T[i] + wait[i]
    def departure_time_rule(model, i):
        return model.B[i] == model.T[i] + model.wait[i]
    model.departure_time = Constraint(model.I, rule=departure_time_rule)

    # (6) Arrival time to first customer: A[j] >= B0[k] + dist[0,j]/speed - M (1 - x[k,0,j])
    def arrival_from_depot_rule(model, k, j):
        if j == 0 or j == n_customers + 1:
            return pyo.Constraint.Skip
        # Speed: v0_k - ALPHA * W[k,0]
        return model.A[j] >= model.B0[k] + (model.dist[0, j] / (model.v0[k] - ALPHA * model.W[k, 0])) - BIG_M_TIME * (1 - model.x[k, 0, j])
    model.arrival_from_depot = Constraint(model.Vehicles, model.I, rule=arrival_from_depot_rule)

    # (7) Arrival time propagation between customers: A[j] >= B[i] + dist[i,j]/speed - M (1 - x[k,i,j])
    def arrival_between_rule(model, k, i, j):
        # Skip invalid pairs and depot nodes
        if i == 0 or j == 0 or i == n_customers + 1:
            return pyo.Constraint.Skip
        if i == j:
            return pyo.Constraint.Skip
        return model.A[j] >= model.B[i] + (model.dist[i, j] / (model.v0[k] - ALPHA * model.W[k, i])) - BIG_M_TIME * (1 - model.x[k, i, j])
    model.arrival_between = Constraint(model.Vehicles, model.I, model.I, rule=arrival_between_rule)

    # (8) Arrival at return depot: A_return[k] >= B[i] + dist[i,n+1]/speed - M (1 - x[k,i,n+1])
    def arrival_return_rule(model, k, i):
        if i == 0 or i == n_customers + 1:
            return pyo.Constraint.Skip
        return model.A_return[k] >= model.B[i] + (model.dist[i, n_customers + 1] / (model.v0[k] - ALPHA * model.W[k, i])) - BIG_M_TIME * (1 - model.x[k, i, n_customers + 1])
    model.arrival_return = Constraint(model.Vehicles, model.I, rule=arrival_return_rule)

    # Payload dynamics
    # (23) Initial payload at depot: W[k,0] = sum_i q[i] * z[k,i]
    def initial_payload_rule(model, k):
        return model.W[k, 0] == sum(model.q[i] * model.z[k, i] for i in model.I)
    model.initial_payload = Constraint(model.Vehicles, rule=initial_payload_rule)

    # (24)(25) Payload update and capacity constraints
    def payload_evolution_rule1(model, k, i, j):
        # i and j must be customers
        if i == j:
            return pyo.Constraint.Skip
        if i == 0 or j == 0 or i == n_customers + 1:
            return pyo.Constraint.Skip
        return model.W[k, j] >= model.W[k, i] - model.q[j] + model.r[j] - BIG_M_PAYLOAD * (1 - model.x[k, i, j])
    model.payload_evolution1 = Constraint(model.Vehicles, model.I, model.I, rule=payload_evolution_rule1)
    def payload_evolution_rule2(model, k, i, j):
        if i == j:
            return pyo.Constraint.Skip
        if i == 0 or j == 0 or i == n_customers + 1:
            return pyo.Constraint.Skip
        return model.W[k, j] <= model.W[k, i] - model.q[j] + model.r[j] + BIG_M_PAYLOAD * (1 - model.x[k, i, j])
    model.payload_evolution2 = Constraint(model.Vehicles, model.I, model.I, rule=payload_evolution_rule2)

    # Capacity: W[k,i] <= Q[k] * z[k,i] for customers; at depot W[k,0] <= Q[k] * y[k]
    def payload_capacity_customers(model, k, i):
        return model.W[k, i] <= model.Q[k] * model.z[k, i]
    model.payload_capacity_cust = Constraint(model.Vehicles, model.I, rule=payload_capacity_customers)
    def payload_capacity_depot(model, k):
        return model.W[k, 0] <= model.Q[k] * model.y[k]
    model.payload_capacity_depot = Constraint(model.Vehicles, rule=payload_capacity_depot)

    # Energy consumption: E[k,i,j] equals dist/10 * (e0 + BETA * W[k,i]) when x[k,i,j]=1; otherwise 0
    def energy_lower_rule(model, k, i, j):
        # Skip self arcs
        if i == j:
            return model.E[k, i, j] == 0
        return model.E[k, i, j] >= (model.dist[i, j] / 10.0) * (model.e0[k] + BETA * model.W[k, i]) - BIG_M_PAYLOAD * (1 - model.x[k, i, j])
    def energy_upper_rule(model, k, i, j):
        if i == j:
            return model.E[k, i, j] == 0
        return model.E[k, i, j] <= (model.dist[i, j] / 10.0) * (model.e0[k] + BETA * model.W[k, i]) + BIG_M_PAYLOAD * (1 - model.x[k, i, j])
    model.energy_lower = Constraint(model.Vehicles, model.Nodes, model.Nodes, rule=energy_lower_rule)
    model.energy_upper = Constraint(model.Vehicles, model.Nodes, model.Nodes, rule=energy_upper_rule)

    # Satisfaction piecewise function: s[i] = trapezoidal function over A[i]
    # Breakpoints: early -> start -> end -> deadline with values 0, 1, 1, 0
    # Use Pyomo Piecewise component.  This enforces s[i] == f(A[i]) and is linear.
    # The satisfaction function is trapezoidal over the arrival time A[i] with
    # breakpoints (early, start, end, deadline) and corresponding values (0,1,1,0).
    # Pyomo’s Piecewise utility constructs linear interpolation between these points.
    # We use the 'CC' (convex combination) representation to avoid extra binary
    # variables.  The piecewise function below explicitly encodes the trapezoidal
    # form for each customer i.
    for i in model.I:
        early = orders_df.loc[orders_df["id"] == i, "early"].values[0]
        start = orders_df.loc[orders_df["id"] == i, "start"].values[0]
        end = orders_df.loc[orders_df["id"] == i, "end"].values[0]
        deadline = orders_df.loc[orders_df["id"] == i, "deadline"].values[0]
        # Define a Python function mapping arrival time to satisfaction
        def s_func(x, early=early, start=start, end=end, deadline=deadline):  # noqa: B902
            # This function is evaluated only at breakpoints by Piecewise; full
            # behaviour is defined by linear interpolation between these points.
            if x <= early:
                return 0.0
            elif x <= start:
                return (x - early) / (start - early) if start > early else 1.0
            elif x <= end:
                return 1.0
            elif x <= deadline:
                return (deadline - x) / (deadline - end) if deadline > end else 1.0
            else:
                return 0.0
        # Create piecewise component linking A[i] to s[i]
        pyo.Piecewise(
            model,
            model.s[i],
            model.A[i],
            pw_pts=[early, start, end, deadline],
            pw_constr_type="EQ",
            f_rule=s_func,
            pw_repn="CC",
        )

    # Additional linking constraints for A[i] to ensure service sequence:
    # If vehicle k serves i then its arrival time must be at least the arrival time; big‑M linking.
    def arrival_link_rule1(model, k, i):
        # skip depot and return depot
        if i == 0 or i == n_customers + 1:
            return pyo.Constraint.Skip
        # If z[k,i] = 1, then B0[k] <= A[i]
        return model.A[i] >= model.B0[k] - BIG_M_TIME * (1 - model.z[k, i])
    model.arrival_link1 = Constraint(model.Vehicles, model.I, rule=arrival_link_rule1)

    # Also link A_return with vehicle usage: if y[k]=1, A_return[k] >= B0[k]
    def arrival_return_link_rule(model, k):
        return model.A_return[k] >= model.B0[k] - BIG_M_TIME * (1 - model.y[k])
    model.arrival_return_link = Constraint(model.Vehicles, rule=arrival_return_link_rule)

    # -----------------------------------------------------------------------
    # Objective functions
    # -----------------------------------------------------------------------
    # Total fuel in litres for each vehicle = sum E[k,i,j]
    def total_fuel(model, k):
        return sum(model.E[k, i, j] for i in model.Nodes for j in model.Nodes if i != j)

    # Total cost = fuel_cost + maint + fix over used vehicles
    def total_cost_expr(model):
        return sum(
            (total_fuel(model, k) * fuel_price_per_L) + model.maint[k] + model.fix[k]
            for k in model.Vehicles
        )

    # Total satisfaction (sum of s[i])
    def total_satisfaction_expr(model):
        return sum(model.s[i] for i in model.I)

    if not lexicographic:
        # Weighted single objective.  Normalize cost and satisfaction by maximum possible values.
        # For normalization, estimate an upper bound on cost: if all customers are served by the most
        # expensive vehicle and all arcs selected.  This is a rough bound but acceptable for weighting.
        # Similarly satisfaction is maximized at 1 for each customer.
        # Compute cost upper bound
        cost_ub = 0.0
        max_cost_vehicle = max((model.maint[k] + model.fix[k] for k in model.Vehicles))
        # assume worst case fuel: all distances visited by one vehicle and at base rate
        worst_fuel = sum(model.dist[i, j] for i in model.Nodes for j in model.Nodes if i != j) / 10.0
        cost_ub = max_cost_vehicle + worst_fuel * fuel_price_per_L
        # Normalization factors
        C_scale = cost_ub
        S_scale = n_customers  # maximum satisfaction sum
        model.obj = Objective(
            expr=theta * (total_cost_expr(model) / C_scale) - (1 - theta) * (total_satisfaction_expr(model) / S_scale),
            sense=pyo.minimize,
        )
    else:
        # Lexicographic: Stage 1 – minimize total cost; Stage 2 – maximize total satisfaction
        # Pyomo does not support true lexicographic optimization directly.  We implement a two‑stage
        # approach in the main script outside the model.
        model.obj_cost = Objective(expr=total_cost_expr(model), sense=pyo.minimize)
        # satisfaction objective will be added in the second stage

    return model, node_map


def solve_model(model: pyo.ConcreteModel, solver_name: str = None, lexicographic: bool = False, tolerance: float = 1e-4) -> Dict[str, float]:
    """Solve the constructed Pyomo model and return results.

    If ``lexicographic`` is True, a two‑stage optimization is performed: first
    minimize cost, then maximize satisfaction subject to a cost limit of
    ``(1 + tolerance) * cost_opt``.  The solver must support warm starting or
    successive solves with additional constraints.  The satisfaction objective
    is added to the model before the second solve.

    Parameters
    ----------
    model : ConcreteModel
        Model built by :func:`build_model`.
    solver_name : str, optional
        Name of the solver to use.  If None, the model will not be solved.
    lexicographic : bool, optional
        Whether to perform lexicographic optimization.
    tolerance : float, optional
        Relative tolerance on cost when switching to satisfaction maximization.

    Returns
    -------
    results : dict
        A dictionary summarizing objective values, cost, satisfaction and
        solution details.  If the model is not solved, returns an empty dict.
    """
    results = {}
    if solver_name is None:
        print("No solver specified. Returning unsolved model.")
        return results
    solver = SolverFactory(solver_name)
    if not solver.available():  # pragma: no cover
        print(f"Solver '{solver_name}' is not available.")
        return results
    # Stage 1: minimize cost
    if lexicographic:
        print("Solving stage 1: minimizing total cost...")
        res1 = solver.solve(model, tee=True)
        cost_opt = pyo.value(model.obj_cost)
        print(f"Stage 1 optimal cost: {cost_opt}")
        # Add cost constraint for stage 2
        model.cost_limit = Constraint(expr=model.obj_cost <= cost_opt * (1 + tolerance))
        # Define satisfaction objective (maximize total satisfaction)
        model.obj_sat = Objective(expr=sum(model.s[i] for i in model.I), sense=pyo.maximize)
        # Remove previous objective to avoid conflict
        model.del_component(model.obj_cost)
        # Solve stage 2
        print("Solving stage 2: maximizing satisfaction...")
        res2 = solver.solve(model, tee=True)
        sat_opt = sum(pyo.value(model.s[i]) for i in model.I)
        print(f"Stage 2 optimal satisfaction: {sat_opt}")
        results["total_cost"] = cost_opt
        results["total_satisfaction"] = sat_opt
    else:
        # Single objective
        print("Solving weighted objective...")
        res = solver.solve(model, tee=True)
        results["objective_value"] = pyo.value(model.obj)
        # Compute total cost and satisfaction from variables
        total_cost_val = 0.0
        for k in model.Vehicles:
            # Sum fuel consumption for vehicle k
            fuel_k = sum(model.E[k, i, j].value for i in model.Nodes for j in model.Nodes if i != j)
            total_cost_val += fuel_k * FUEL_PRICE_PER_L
            total_cost_val += pyo.value(model.maint[k]) + pyo.value(model.fix[k])
        total_sat_val = sum(model.s[i].value for i in model.I)
        results["total_cost"] = total_cost_val
        results["total_satisfaction"] = total_sat_val
        results["average_satisfaction"] = total_sat_val / len(model.I)
    return results


def main():
    parser = argparse.ArgumentParser(description="Solve a cold‑chain multi‑UAV delivery problem via MINLP")
    parser.add_argument("--orders", default="orders.xlsx", help="Path to orders.xlsx")
    parser.add_argument("--graph", default="graph.xlsx", help="Path to graph.xlsx")
    parser.add_argument("--vehicles", default="ve.xlsx", help="Path to vehicles.xlsx")
    parser.add_argument("--theta", type=float, default=0.5, help="Weighting parameter between cost and satisfaction (0 < theta < 1)")
    parser.add_argument("--lexicographic", action="store_true", help="Use lexicographic objective instead of weighted sum")
    parser.add_argument("--solver", default=None, help="Name of the solver to use (e.g. bonmin, couenne)")
    parser.add_argument("--tolerance", type=float, default=1e-4, help="Relative tolerance for cost in lexicographic mode")
    args = parser.parse_args()

    # Parse input data
    orders_df = parse_orders(args.orders)
    vehicles_df = parse_vehicles(args.vehicles)
    distances, node_map = build_distance_matrix(args.graph, orders_df)

    # Build model
    model, node_map = build_model(
        orders_df,
        vehicles_df,
        distances,
        theta=args.theta,
        lexicographic=args.lexicographic,
        fuel_price_per_L=FUEL_PRICE_PER_L,
    )

    # Solve model if solver provided
    results = solve_model(model, solver_name=args.solver, lexicographic=args.lexicographic, tolerance=args.tolerance)

    if results:
        print("\n=== Solution Summary ===")
        if args.lexicographic:
            print(f"Total cost: {results['total_cost']}")
            print(f"Total satisfaction: {results['total_satisfaction']}")
        else:
            print(f"Weighted objective value: {results['objective_value']}")
            print(f"Total cost: {results['total_cost']}")
            print(f"Average satisfaction: {results['average_satisfaction']}")


if __name__ == "__main__":
    main()
