# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import json
import random
from copy import deepcopy

import numpy as np
import geatpy as ea
from matplotlib import pyplot as plt

import ps_env
from change_source_code.fenceng import cs
from utils_script import orders_distr
from tools.MySqlConn import getdata
from tools.GraphUtil import Graph
from ps_env import ColdChainEnv
from tools.common import load_config
from tools.return_all_num import return_all_num
from moea_NSGA2_tems import moea_NSGA2_templetss
order_num_all_, ve_nums = return_all_num()
ORDERS, VE, GRAPHS, GOODS, STORES, BOX = getdata()


# 璁＄畻鏈€鐭矾寰勮窛绂?鍥撅紝璧凤紝缁?
def get_shortest_path_distance(start, end):
    graph = Graph()
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    graph.creategraph(graphs)
    route_len, path = graph.dijkstra(start, end)
    return ps_env.to_physical_distance(route_len), path


def distribution_by_route(route):
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    # 鎸夌収鏌撹壊浣撳垎杞︼細
    for v in ve:
        v.update({"pre_mounted": []})
    counts = 0
    for i in range(len(route)):
        # 鎹㈣溅閫昏緫
        if route[i] > 0:
            ve[counts]["pre_mounted"].append(route[i])
        elif route[i] == 0:
            counts += 1
            continue
    res_data = []
    for v in ve:
        res_dict = {}
        res_dict["vid"] = v["vid"]
        res_dict["pre_mounted"] = v["pre_mounted"]
        res_data.append(res_dict)
    return res_data


def distribution_judgment(distribution_result):
    for i in range(len(distribution_result)):
        pre_mounted = distribution_result[i]["pre_mounted"]
        vid = distribution_result[i]["vid"]
        ve = find_ve_by_id(vid)
        alls = 0
        for order in pre_mounted:
            alls_one = com_all_by_order_id(order)
            alls = alls + alls_one
        if alls <= ve["vcapacity"]:
            distribution_result[i].update({"isok": True})
        else:
            distribution_result[i].update({"isok": False})
    return all(item['isok'] for item in distribution_result)


def com_all_by_order_id(id):
    alls = 0
    order = find_order_by_id(id)
    buy_items = json.loads(order['buyitem'])
    for v in buy_items.values():
        alls += v
    return alls


def find_ve_by_id(id):
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    return next(v for v in ve if v["vid"] == id)


def find_order_by_id(id):
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    return next(o for o in orders if o["id"] == id)


def com_all_time_and_satisfaction(all_dict):
    all_order = all_dict["orders"]
    need_time_total = max(float(str(item['need_times']).split('m')[0]) for item in all_order)
    all_satisfaction = round(sum(item['satisfaction'] for item in all_order), 2)
    return need_time_total, all_satisfaction


def one_order_all_distacne(order_list):
    paths = ["WareHouse"]
    all_distance = 0
    for order_id in order_list:
        order = find_order_by_id(order_id)
        address = order["address"]
        d, p = get_shortest_path_distance(paths[len(paths) - 1], address)
        all_distance += d
        paths.append(address)
    return all_distance


# 璁＄畻璁㈠崟鎬昏矾寰?route鏄竴鏉℃煋鑹蹭綋锛岃绠楁€昏窛绂诲拰婊℃剰搴︾殑鍑芥暟锛岃皟鐢ㄥ喎閾剧郴缁熷氨琛?
def evaluate_route_cost(route):
    route = route.tolist()
    route = [int(x) for x in route]
    all_com = {}
    all_distance = []
    # 灏?11 杩樺師涓?0
    route = [0 if order_num_all_+1 <= x <= order_num_all_+ve_nums else x for x in route]
    distribution_result = distribution_by_route(route)
    if distribution_judgment(distribution_result):
        # 璋冪敤鍐烽摼绯荤粺璁＄畻鎬昏矾寰勯暱搴﹀拰鎬昏鍗曟弧鎰忓害
        config = load_config()
        env = ps_env.ColdChainEnv(config)
        for item in distribution_result:
            # 璁＄畻姣忎竴杈嗚溅鐨勬€昏窛绂?
            all_distance.append(one_order_all_distacne(item['pre_mounted']))
            action_distribution = ("distribution", {"vehicle_id": item['vid'], "order_ids": item['pre_mounted']})
            try:
                observation, reward, done, info = env.step(action_distribution)
            except ps_env.DistributionException as e:
                causer: ps_env.VehicleFulledException = e.causer
            action_distribution_orders = action_distribution[1]['order_ids']
            for i in range(len(action_distribution_orders)):
                orders = env._get_order_by_id(action_distribution_orders[i])
                action_move = ("move", {"vehicle_id": item['vid'], "order_id": orders['id']})
                observation_move, reward, done, info = env.step(action_move)
                action_unload = ("unload", {"vehicle_id": item['vid'], "order_id": orders['id']})
                try:
                    observation_end, reward, done, info = env.step(action_unload)
                    all_com = observation_end
                except ps_env.UnloadException as e:
                    causer: ps_env.ItemNotEnoughException = e.causer
        # 璁＄畻鎬昏窛绂诲拰鎬绘弧鎰忓害
        need_time_total, all_satisfaction = com_all_time_and_satisfaction(all_com)
        all_distances = sum(all_distance)
        all_cost = 0
        for v in env.vehicles:
            all_time, distribution_time, back_time, all_ve_cost, fuel_cost = env.used_ve_cost(v["vid"])
            if all_time != '0.0min':
                all_cost += all_ve_cost
        return need_time_total, -all_satisfaction, all_cost
    else:
        # 杞﹂兘瑁呬笉涓嬶紝閬椾紶绠楁硶鐨勯€傚簲搴﹀嚱鏁版暣鎴愭渶鍨冨溇鐨?
        return 10000, 10000, 10000


def get_order_id():
    res_data = []
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    for o in orders:
        res_data.append(o["id"])
    return res_data


def fix_chromosome(chromosome):
    for i in range(1, len(chromosome)):
        if chromosome[i] == 0 and chromosome[i - 1] == 0:
            # 濡傛灉鍙戠幇杩炵画0锛屽垯灏嗗綋鍓?鏇挎崲涓洪潪0鍊?
            chromosome[i] = random.randint(1, len(chromosome))  # 鍋囪鍩哄洜鐨勫彇鍊艰寖鍥存槸 [1, Dim]
    return chromosome


def is_zero_contiune(chromosome):
    for i in range(1, len(chromosome)):
        if chromosome[i] == 0 and chromosome[i - 1] == 0:
            return True
        return False


# 閬椾紶绠楁硶閫傚簲搴﹁瘎浼板嚱鏁?
class MyProblem(ea.Problem):
    def __init__(self, o_num, v_num):
        name = 'MyProblem'
        M = 2
        maxormins = [1, 1]
        Dim = o_num + v_num - 1
        varTypes = [1] * Dim
        lb = [1] * Dim
        ub = [Dim] * Dim
        lbin = [1] + [1] * (Dim - 1)
        ubin = [1] * Dim
        ea.Problem.__init__(self, name, M, maxormins, Dim, varTypes, lb, ub, lbin, ubin)
        self.alls_cost = []
        self.alls_satisfaction = []
        self.best_cost = []
        self.best_satisfaction = []

    def aimFunc(self, pop):
        Vars = pop.Phen
        pop_size = Vars.shape[0]
        ObjV = np.zeros((pop_size, self.M))
        for i in range(pop_size):
            chromosome = Vars[i, :]
            need_time_total, all_satisfaction, all_cost = evaluate_route_cost(chromosome)  # 璁＄畻閫傚簲搴﹀€?
            ObjV[i, 0] = all_cost
            ObjV[i, 1] = all_satisfaction / order_num_all_
        now_cost = round(np.min(ObjV[:, 0]), 4)
        now_satisfaction = round(np.min(ObjV[:, 1]), 4)
        self.best_cost.append(now_cost if not self.best_cost else min(now_cost, self.best_cost[-1]))
        self.best_satisfaction.append(
            now_satisfaction if not self.best_satisfaction else min(now_satisfaction, self.best_satisfaction[-1]))
        self.alls_cost.append(round(np.min(ObjV[:, 0]), 4))
        self.alls_satisfaction.append(round(np.min(ObjV[:, 1]), 4))
        pop.ObjV = ObjV

    # def calReferObjV(self):
    #     """
    #     璁＄畻鍏ㄥ眬鏈€浼樿В锛堝弬鑰冪偣锛?
    #     """
    #     N = 100  # 鐢熸垚100涓弬鑰冪偣
    #     Vars = np.zeros((N, self.Dim))
    #     for i in range(N):
    #         methods_ok_kmean = initial_chromosome_by_kmeans.generate_ok_chroms(order_num_all_, 25)
    #         methods_ok_fenqu = initial_chroms_mothods.get_end_initial_chrom(25, orders_all_nums_=order_num_all_)
    #         chromosome = methods_ok_kmean + methods_ok_fenqu
    #         Vars[i, :] = chromosome
    #     ObjV = np.zeros((N, self.M))
    #     for i in range(N):
    #         need_time_total, all_satisfaction, all_cost = evaluate_route_cost(Vars[i, :])
    #         ObjV[i, 0] = round(all_cost, 2)
    #         ObjV[i, 1] = round(all_satisfaction / order_num_all_, 2)
    #     return ObjV


def get_ok_chromosomes_random(methods:str):
    if methods == 'sjf':
        res_data = orders_distr.ve_sort_distribution()
    elif methods == 'fifo':
        res_data = orders_distr.ve_sequence_distribution()
    elif methods == 'prior':
        res_data = orders_distr.prior_distribution()
    elif methods == 'path':
        res_data = orders_distr.path_distribution()
    else:
        res_data = orders_distr.random_distribution_main()
    return res_data


def generate_qifashi_chroms(res_data, duoshao):
    all_res_chroms = []
    if res_data[0]:
        sorted_data = sorted(res_data[1], key=lambda x: x['vid'])
        for _ in range(duoshao):
            res_chromosomes = []  # 姣忚疆閮藉垵濮嬪寲涓€娆?
            count = order_num_all_
            for i in range(len(sorted_data)):
                new_xulie = sorted_data[i]['pre_mounted'][:]  # 鍒涘缓鍓湰
                random.shuffle(new_xulie)
                res_chromosomes += new_xulie
                res_chromosomes.append(count + 1)
                count += 1
            all_res_chroms.append(res_chromosomes[:-1])  # 鏈€鍚庝竴涓鏁颁笉瑕佷簡
    return all_res_chroms


def generate_qifashi_chroms_new(res_data):
    res_chromosomes = []
    if res_data[0]:
        sorted_data = sorted(res_data[1], key=lambda x: x['vid'])
        count = order_num_all_
        for i in range(len(sorted_data)):
            new_xulie = sorted_data[i]['pre_mounted'][:]  # 鍒涘缓鍓湰
            res_chromosomes += new_xulie
            res_chromosomes.append(count + 1)
            count += 1
    return [res_chromosomes[:-1]]


def normalize_list(data):
    min_val = min(data)
    max_val = max(data)
    if max_val == min_val:
        return [0.0 for _ in data]
    return [(x - min_val) / (max_val - min_val) for x in data]


def run(maxgen=100):
    problem = MyProblem(order_num_all_, ve_nums)
    lens_chrom = order_num_all_ + ve_nums - 1
    methods_ok_prior = cs.load_cache()
    print(methods_ok_prior)
    random.shuffle(methods_ok_prior)
    Fields = np.vstack([
        np.ones(lens_chrom, dtype=int),  # 涓嬬晫锛堝叏0锛?
        np.full(lens_chrom, lens_chrom, dtype=int),  # 涓婄晫锛坣um-1锛?
        np.ones(lens_chrom, dtype=int)
    ])
    prophetPop = ea.Population(Encoding='P', NIND=50, Chrom=np.array(methods_ok_prior), Field=Fields)
    algorithm = moea_NSGA2_templetss(
        problem,
        ea.Population(Encoding='P', NIND=50),
        MAXGEN=maxgen,
        logTras=10,
        trappedValue=1e-6,
        maxTrappedCount=10,
        prophetPop=prophetPop,
    )


    res = ea.optimize(
        algorithm,
        verbose=True,
        drawing=0,
        outputMsg=True,
        drawLog=False,
        saveFlag=False
    )

    res_dict_return = {}
    route_list = []
    routes_list = list(res['Vars'][0:])
    for item in routes_list:
        routes_now = list(item)
        routes_now_end = [0 if order_num_all_+1 <= x <= order_num_all_ + ve_nums - 1 else x for x in routes_now]
        route_list.append(routes_now_end)
    cost_all_end = list(res['ObjV'][:, 0])
    satisfaction_all_end = list(res['ObjV'][:, 1])
    integrated_cost_satisfaction = []
    cost_all_end_new = normalize_list(cost_all_end)
    satisfaction_all_end_new = normalize_list(satisfaction_all_end)
    for i in range(len(cost_all_end_new)):
        integrated_cost_satisfaction.append(cost_all_end_new[i] * 0.5 + satisfaction_all_end_new[i] * 0.5)
    min_value = min(integrated_cost_satisfaction)
    min_value = min(integrated_cost_satisfaction)
    min_index = integrated_cost_satisfaction.index(min_value)
    print('最优解：', route_list[min_index])
    ress = list(res['ObjV'][min_index])
    rounded_values = [round(value, 3) for value in ress]
    print('最优目标函数值：', rounded_values)
    print("路径 = ", route_list)
    print("成本 = ", cost_all_end)
    print("满意度 = ", satisfaction_all_end)
    res_dict_return.update({"最优解": route_list[min_index], "最优目标函数值": rounded_values, "路径": route_list, "成本": cost_all_end, "满意度": satisfaction_all_end})
    return res_dict_return

if __name__ == "__main__":
    run(100)
