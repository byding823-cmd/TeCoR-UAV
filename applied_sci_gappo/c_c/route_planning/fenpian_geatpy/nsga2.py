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
from utils_script import orders_distr
from tools.MySqlConn import getdata
from tools.GraphUtil import Graph
from ps_env import ColdChainEnv
from tools.common import load_config
from tools.return_all_num import return_all_num
from route_planning.fenpian_geatpy.new_temp_nsga2 import moea_NSGA2_templet

globe_order_unm, ve_nums_ = return_all_num()
ORDERS, VE, GRAPHS, GOODS, STORES, BOX = getdata()

def get_shortest_path_distance(start, end):
    graph = Graph()
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    graph.creategraph(graphs)
    route_len, path = graph.dijkstra(start, end)
    return ps_env.to_physical_distance(route_len), path


def find_ve_by_id(id):
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    return next(v for v in ve if v["vid"] == id)


def find_order_by_id(id):
    orders, ve, graphs, goods, stores, box = ORDERS, VE, GRAPHS, GOODS, STORES, BOX
    return next(o for o in orders if o["id"] == id)


def com_all_time_and_satisfaction(all_dict):
    need_times = []
    _satisfaction = []
    all_order = all_dict["orders"]
    for item in all_order:
        if 'need_times' in item:
            need_times.append(float(str(item['need_times']).split('m')[0]))
        _satisfaction.append(item['satisfaction'])
    need_time_total = max(need_times)
    _satisfaction_total = round(sum(_satisfaction), 3)
    return need_time_total, _satisfaction_total


def one_order_all_distacne(order_list):
    paths = ["WareHouse"]
    all_distance = 0
    for order_id in order_list:
        order = find_order_by_id(order_id)
        address = order["address"]
        d, p = get_shortest_path_distance(paths[len(paths) - 1], address)
        print(d)
        all_distance += d
        paths.append(address)
    return all_distance

def evaluate_route_cost(route, v_id, order_list):
    route = route.tolist()
    route = [int(x) for x in route]
    route = [order_list[idx] for idx in route]
    all_com = {}
    config = load_config()
    env = ps_env.ColdChainEnv(config)
    action_distribution = ("distribution", {"vehicle_id": v_id, "order_ids": route})
    try:
        observation, reward, done, info = env.step(action_distribution)
    except ps_env.DistributionException as e:
        causer: ps_env.VehicleFulledException = e.causer
    action_distribution_orders = action_distribution[1]['order_ids']
    for i in range(len(action_distribution_orders)):
        orders = env._get_order_by_id(action_distribution_orders[i])
        action_move = ("move", {"vehicle_id": v_id, "order_id": orders['id']})
        observation_move, reward, done, info = env.step(action_move)
        action_unload = ("unload", {"vehicle_id": v_id, "order_id": orders['id']})
        try:
            observation_end, reward, done, info = env.step(action_unload)
            all_com = observation_end
        except ps_env.UnloadException as e:
            causer: ps_env.ItemNotEnoughException = e.causer
    # 璁＄畻鎬昏窛绂诲拰鎬绘弧鎰忓害
    need_time_total, all_satisfaction = com_all_time_and_satisfaction(all_com)
    all_cost = 0
    for v in env.vehicles:
        all_time, distribution_time, back_time, all_ve_cost, fuel_cost = env.used_ve_cost(v["vid"])
        if all_time != '0.0min':
            all_cost += all_ve_cost
    return need_time_total, -all_satisfaction, all_cost



# 閬椾紶绠楁硶閫傚簲搴﹁瘎浼板嚱鏁?
class MyProblem(ea.Problem):
    def __init__(self, o_num, v_num, order_list, v_id):
        name = 'MyProblem'  # 闂鍚嶇О
        M = 2  # 鐩爣缁存暟锛堝弻鐩爣锛?
        maxormins = [1, 1]  # 鐩爣鏈€灏忓寲鏍囪鍒楄〃锛?琛ㄧず鏈€灏忓寲锛?1琛ㄧず鏈€澶у寲
        Dim = o_num + v_num - 1  # 鍐崇瓥鍙橀噺缁存暟锛堟煋鑹蹭綋闀垮害锛?
        varTypes = [1] * Dim  # 鍐崇瓥鍙橀噺绫诲瀷锛?琛ㄧず绂绘暎鍨?
        lb = [0] * Dim  # 鍐崇瓥鍙橀噺涓嬬晫
        ub = [Dim - 1] * Dim  # 鍐崇瓥鍙橀噺涓婄晫锛?1 浠ｈ〃 0锛?
        lbin = [1] + [1] * (Dim - 1)  # 鍐崇瓥鍙橀噺涓嬭竟鐣岋紙寮€澶翠笉鑳戒负0锛?
        ubin = [1] * Dim  # 鍐崇瓥鍙橀噺涓婅竟鐣?
        self.order_list = order_list
        self.v_id = v_id
        # 璋冪敤鐖剁被鏋勯€犳柟娉?
        ea.Problem.__init__(self, name, M, maxormins, Dim, varTypes, lb, ub, lbin, ubin)

    def aimFunc(self, pop):
        """
        鐩爣鍑芥暟锛岃绠楃缇や腑姣忎釜涓綋鐨勯€傚簲搴﹀€?
        """
        Vars = pop.Phen  # 鑾峰彇绉嶇兢琛ㄧ幇鍨嬬煩闃碉紙鏌撹壊浣擄級
        pop_size = Vars.shape[0]  # 绉嶇兢澶у皬
        ObjV = np.zeros((pop_size, self.M))  # 鍒濆鍖栫洰鏍囧嚱鏁板€肩煩闃?
        for i in range(pop_size):
            chromosome = Vars[i, :]
            need_time_total, all_satisfaction, all_cost = evaluate_route_cost(chromosome, self.v_id, self.order_list)  # 璁＄畻閫傚簲搴﹀€?
            ObjV[i, 0] = all_cost  # 绗竴涓洰鏍囧嚱鏁板€?
            ObjV[i, 1] = all_satisfaction  # 绗簩涓洰鏍囧嚱鏁板€?
        pop.ObjV = ObjV  # 璧嬪€肩粰绉嶇兢鐨勭洰鏍囧嚱鏁板€肩煩闃?

    def calReferObjV(self):
        """
        璁＄畻鍏ㄥ眬鏈€浼樿В锛堝弬鑰冪偣锛?
        """
        N = 100  # 鐢熸垚100涓弬鑰冪偣
        Vars = np.zeros((N, self.Dim))
        for i in range(N):
            end_list = [i for i in range(self.Dim)]
            chromosome = np.array(end_list)
            Vars[i, :] = chromosome
        ObjV = np.zeros((N, self.M))
        for i in range(N):
            need_time_total, all_satisfaction, all_cost = evaluate_route_cost(Vars[i, :], self.v_id, self.order_list)
            ObjV[i, 0] = round(all_cost, 2)
            ObjV[i, 1] = round(all_satisfaction, 2)
        return ObjV

def fenpian(ok_chromosome):
    # [0, 1, 6, 2, 4, 0, 7, 5, 3, 8, 10, 9]
    res_data = []
    for i in range(ve_nums_):
        res_data.append([])
    i = 0
    for num in ok_chromosome:
        if num > globe_order_unm or num == 0:
            i += 1
            continue
        else:
            res_data[i].append(num)
    return res_data


def normalize_list(data):
    min_val = min(data)
    max_val = max(data)
    if max_val == min_val:
        return [0.0 for _ in data]
    return [(x - min_val) / (max_val - min_val) for x in data]


def run(aspect_jie, maxgen):
    res_data_list = []
    ok_chromosome = aspect_jie
    fenpian_list = fenpian(ok_chromosome)
    print(fenpian_list)
    i = 1
    for f in fenpian_list:
        if len(f) > 0:
            res_dict = {}
            o_num = len(f)
            v_num = 1
            # 瀹炰緥鍖栭棶棰樺璞?
            problem = MyProblem(o_num, v_num, f, i)
            num = len(problem.order_list)
            custom_permutations = [
                [k for k in range(num)]
                for _ in range(5)
            ]
            remaining_count = 30 - len(custom_permutations)
            random_permutations = [np.random.permutation(num).tolist() for _ in range(remaining_count)]
            propopulation = custom_permutations + random_permutations
            random.shuffle(propopulation)
            Fields = np.vstack([
                np.zeros(num, dtype=int),  # 涓嬬晫锛堝叏0锛?
                np.full(num, num - 1, dtype=int),  # 涓婄晫锛坣um-1锛?
                np.ones(num, dtype=int)
            ])
            prophetPop = ea.Population(Encoding='P', NIND=30, Chrom=np.array(propopulation), Field=Fields)

            # 鏋勫缓澶氱洰鏍囦紭鍖栫畻娉?
            algorithm = moea_NSGA2_templet(
                problem,
                ea.Population(Encoding='P', NIND=30),  # 浣跨敤鎺掑垪缂栫爜锛圥锛?
                MAXGEN=maxgen,  # 鏈€澶ц繘鍖栦唬鏁?
                logTras=10,  # 姣忛殧澶氬皯浠ｈ褰曟棩蹇?
                trappedValue=1e-6,  # 鍗曠洰鏍囦紭鍖栧仠婊為槇鍊?
                maxTrappedCount=10,  # 杩涘寲鍋滄粸璁℃暟鍣ㄤ笂闄?
                prophetPop=prophetPop,
            )
            # 姹傝В
            res = ea.optimize(
                algorithm,
                verbose=True,  # 鎵撳嵃鏃ュ織
                drawing=0,  # 缁樺埗鍔ㄦ€佸浘
                outputMsg=True,  # 杈撳嚭缁撴灉淇℃伅
                drawLog=False,  # 缁樺埗鏃ュ織
                saveFlag=False  # 淇濆瓨缁撴灉
            )
            duiying_list = []
            for ks in range(len(res['ObjV'])):
                duiying_dict = {}
                duiying_dict.update({"target_data": res['ObjV'][ks], "routes": res['Vars'][ks]})
                duiying_list.append(duiying_dict)
            maxormins = np.array([1, 1])
            levels, _ = ea.ndsortESS(res['ObjV'], res['ObjV'].shape[0], None, None, maxormins)
            res_data = []
            for idg, (obj, lvl) in enumerate(zip(res['ObjV'], levels)):
                if lvl == 1.0:
                    res_data.append(list(obj))
            print_res = []
            for igggs in range(len(res_data)):
                for data in duiying_list:
                    res_dictssss = {}
                    if list(data["target_data"]) == res_data[igggs]:
                        res_dictssss.update({"target_data": list(data["target_data"]), "routes": list(data["routes"])})
                        print_res.append(res_dictssss)
                        break
            cost_end = [list_data_["target_data"][0] for list_data_ in print_res]
            sa_end = [list_data_["target_data"][1] for list_data_ in print_res]
            route_end = [list_data_["routes"] for list_data_ in print_res]
            end_check = []
            cost_all_end_new = normalize_list(cost_end)
            satisfaction_all_end_new = normalize_list(sa_end)
            for isss in range(len(cost_all_end_new)):
                end_check.append(cost_all_end_new[isss] * 0.5 + satisfaction_all_end_new[isss] * 0.5)
            best_perm_index = end_check.index(min(end_check))
            res_dict.update({"vid": i})
            best_perm_indices = route_end[best_perm_index]
            best_perm = [problem.order_list[idx] for idx in best_perm_indices]  # 灏嗙储寮曟槧灏勫埌瀹為檯鍊?
            res_dict.update({"最优解：": best_perm})
            resssss = [cost_end[best_perm_index], sa_end[best_perm_index]]
            rounded_values = [round(value, 3) for value in resssss]
            res_dict.update({"最优目标函数值：": rounded_values})
            routes = list(route_end)
            all_routes = []
            for route in routes:
                route = list(route)
                best_perm = [problem.order_list[idx] for idx in route]
                all_routes.append(best_perm)
            res_dict.update({"路径": all_routes})
            res_dict.update({"成本": cost_end})
            res_dict.update({"满意度": sa_end})
            res_data_list.append(res_dict)
            i += 1
        else:
            res_dict = {}
            res_dict.update({"vid": i})
            res_dict.update({"最优解：": [0]})
            res_dict.update({"最优目标函数值：": [0, 0]})
            res_data_list.append(res_dict)
            i += 1
            continue

    return res_data_list

def data_opss(datas):
    index = []
    data_list = []
    for data in datas:
        data_dict = {}
        if '路径' in data:
            data_dict['vid'] = data['vid']
            data_dict['length'] = len(data['路径'])
            data_dict['routes'] = data['路径']
            index.append(len(data['路径']))
            data_list.append(data_dict)
        else:
            data_dict['vid'] = data['vid']
            data_dict['length'] = 0
            data_dict['routes'] = []
            data_list.append(data_dict)
    indexs = min(index)
    for da in data_list:
        if da['length'] < indexs:
            # 濉厖瓒冲鐨?
            for j in range(indexs):
                da['routes'].append([0])
    # print(data_list)
    end_route_all = []
    for i in range(indexs):
        end_route = []
        for j in range(len(data_list)):
            end_route.extend(data_list[j]['routes'][i])
            if end_route[-1] != 0 and j != len(data_list) - 1:
                end_route.append(0)
        end_route_all.append(end_route)
    return end_route_all


def op_duiqi(end_res):
    daizhevid = []
    for datas in end_res:
        daizheviddict = {}
        if "成本" in datas:
            daizheviddict.update({"vid": datas['vid'], "cost": datas['成本'], "sa": datas["满意度"], "routes": datas['路径']})
            daizhevid.append(daizheviddict)
    data_leagths = [len(c["cost"]) for c in daizhevid]
    max_leagth = max(data_leagths)
    copyed_list = []
    for j in range(len(daizhevid)):
        res_copy_dict = {}
        norm_cost = normalize_list(daizhevid[j]["cost"])
        norm_sa = normalize_list(daizhevid[j]["sa"])
        end_check = [norm_cost[m] * 0.5 + norm_sa[m] * 0.5 for m in range(len(daizhevid[j]["cost"]))]
        best_perm_index = end_check.index(min(end_check))
        res_copy_dict.update({"vid": daizhevid[j]["vid"], "copys_cost": daizhevid[j]["cost"][best_perm_index], "copys_sa": daizhevid[j]["sa"][best_perm_index], "copys_routes": daizhevid[j]["routes"][best_perm_index]})
        copyed_list.append(res_copy_dict)
    for p in range(len(end_res)):
        if "成本" in end_res[p] and len(end_res[p]['成本']) < max_leagth:
            num_add = max_leagth - len(end_res[p]['成本'])
            # 鎵惧埌褰撳墠瀵瑰簲鐨剉id
            copyed_datass = get_copy_data(copyed_list, end_res[p])
            new_cost_list = num_add * [copyed_datass['copys_cost']]
            new_sa_list = num_add * [copyed_datass['copys_sa']]
            new_routes_list = num_add * [copyed_datass['copys_routes']]
            old_cost_lists = end_res[p]["成本"]
            old_sa_lists = end_res[p]['满意度']
            old_routes_lists = end_res[p]['路径']
            end_res[p].update({"成本": new_cost_list + old_cost_lists, "满意度": new_sa_list + old_sa_lists, "路径": new_routes_list + old_routes_lists})
    return end_res

def get_copy_data(copyed_list, end_resp):
    res_copy_list = None
    for copydata in copyed_list:
        if copydata['vid'] == end_resp['vid']:
            res_copy_list = copydata
            break
    return res_copy_list


def end_run(aspect_jie, maxgen=20):
    end_r = run(aspect_jie, maxgen)
    print("end_r = ", end_r)
    # 瀵归綈瑙?
    end_res_new = op_duiqi(end_r)
    res_dict_return = {}
    end_cost_list = [data['成本'] for data in end_res_new if '成本' in data]
    end_sa_list = [data['满意度'] for data in end_res_new if '满意度' in data]
    summed_sa_lists = [sum(sa) / globe_order_unm for sa in zip(*end_sa_list)]
    summed_lists = [sum(costs) for costs in zip(*end_cost_list)]
    end_route = []
    Goal_function_value = []
    end_value = []
    end_road_ = data_opss(end_res_new)
    for i in range(len(end_res_new)):
        Goal_function_value.append(list(end_res_new[i]['最优目标函数值：']))
        if end_route and end_route[-1] != 0:
            end_route.append(0)
        end_route.extend(end_res_new[i]['最优解：'])
    cost = [item[0] for item in Goal_function_value]
    sati = [item[1] for item in Goal_function_value]
    end_value.append(sum(cost))
    end_value.append(sum(sati) / globe_order_unm)
    print("最终路径 = ", end_route)
    print("最优目标函数值列表 = ", end_value)
    print("合并的帕累托前沿：\n")
    print("成本 = ", summed_lists)
    print("满意度 = ", summed_sa_lists)
    print("路径 = ", end_road_)
    res_dict_return.update(
        {"最优解": end_route, "最优目标函数值": end_value, "路径": end_road_, "成本": summed_lists,
         "满意度": summed_sa_lists})
    return res_dict_return

