# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import os
import time

from change_source_code.fenvsdan.methods import get_end_data
from route_planning.get_cost_and_sa_data import new_awGA, new_nsga2, new_nsga3
from compare.eswa_compare.main_run import run
import matplotlib.pyplot as plt
plt.rcParams['font.family'] = 'SimHei'  # 替换为你选择的字体

def get_compare_result():
    start_fga = time.perf_counter()  # 获取开始时间戳
    res_end_list_fga = get_end_data()
    end_fga = time.perf_counter()
    start_eswa = time.perf_counter()
    eswa_res_end_list = run(100)
    end_eswa = time.perf_counter()
    start2 = time.perf_counter()  # 获取开始时间戳
    res_end_nsga2 = new_nsga2.run(100)
    end2 = time.perf_counter()  # 获取结束时间戳

    hega_cost = res_end_list_fga[1]["成本"]
    hega_sa = [abs(num) for num in res_end_list_fga[1]["满意度"]]

    # eswa
    eswa_cost = eswa_res_end_list["成本"]
    eswa_sa = [abs(num) for num in eswa_res_end_list["满意度"]]

    nsga2_cost = res_end_nsga2["成本"]
    nsga2_sa = [abs(num) for num in res_end_nsga2["满意度"]]

    res_compare = {
        "tecor-uav": {"best_sol": res_end_list_fga[1]["最优目标函数值"], "object_func": res_end_list_fga[1]["最优解"], "cost": res_end_list_fga[1]["成本"],
                      "sa": res_end_list_fga[1]["满意度"], "route": res_end_list_fga[1]["路径"], "time": res_end_list_fga[0]["_times"]},
        "eswa": {"best_sol": eswa_res_end_list["最优解"], "object_func": eswa_res_end_list["最优目标函数值"], "cost": eswa_cost,
                      "sa": eswa_sa, "route": [], "time": end_eswa - start_eswa},
        "naga2": {"best_sol": res_end_nsga2["最优目标函数值"], "object_func": res_end_nsga2["最优解"], "cost": res_end_nsga2["成本"],
                      "sa": res_end_nsga2["满意度"], "route": res_end_nsga2["路径"], "time": end2 - start2}
    }

    print('te-time = ', end_fga - start_fga)
    print('eswa-time = ', end_eswa - start_eswa)
    print('naga2-time = ', end2 - start2)

    plt.scatter(hega_cost, hega_sa, label="Hierarchical Enhanced GA", color="red", marker='o')
    plt.scatter(eswa_cost, eswa_sa, label="NSGA-II-VRPD", color="blue", marker='s')
    if res_end_nsga2["最优目标函数值"][0] != 10000:
        plt.scatter(nsga2_cost, nsga2_sa, label="NSGA-II", color="#9467bd", marker='v')

    plt.title("Comparison of different algorithms")
    plt.xlabel("Cost")
    plt.ylabel("Satisfaction")
    plt.legend(bbox_to_anchor=(1.05, 1), loc='upper left',
               prop={'size': 8}, markerscale=0.8, handlelength=1.5)
    plt.tight_layout()
    plt.subplots_adjust(right=0.75)  # 可选，让右边更宽
    os.makedirs("expe5", exist_ok=True)
    plt.savefig("expe5/对比eswa1.png", dpi=300, bbox_inches="tight")  # 保存为PNG
    plt.clf()
    return res_end_list_fga, res_compare


if __name__ == '__main__':
    res_end_list_fga, res_compare = get_compare_result()
    print(res_compare)

