# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import os

from change_source_code import change_xiao_s, all_conpoment
from matplotlib import pyplot as plt


"""
    相同初始解
"""

def run_xiao_(init_so):
    all_component = all_conpoment.run(init_so, 100)
    xiao_mab = change_xiao_s.run(init_so, 100)

    mab_and_init_cost = all_component["成本"]
    mab_and_init_sa = [abs(num) for num in all_component["满意度"]]

    xiao_mab_cost = xiao_mab["成本"]
    xiao_mab_sa = [abs(num) for num in xiao_mab["满意度"]]

    res_datass = {
        "init_and_op": {
            "solution": all_component["最优解"],
            "objection_value": all_component["最优目标函数值"],
            "routes": all_component["路径"],
            "cost": all_component["成本"],
            "satisfaction": all_component["满意度"]
        },
        "init": {
            "solution": xiao_mab["最优解"],
            "objection_value": xiao_mab["最优目标函数值"],
            "routes": xiao_mab["路径"],
            "cost": xiao_mab["成本"],
            "satisfaction": xiao_mab["满意度"]
        }
    }

    plt.scatter(mab_and_init_cost, mab_and_init_sa, label="Enhanced GA", color="blue", marker='o')
    plt.scatter(xiao_mab_cost, xiao_mab_sa, label="Enhanced GA Removal Improvement Operator", color="purple", marker='*')


    plt.title("Ablation Experiment Result Figure")
    plt.xlabel("Cost")
    plt.ylabel("Satisfaction")
    plt.legend(bbox_to_anchor=(1.05, 1), loc='upper left',
               prop={'size': 8}, markerscale=0.8, handlelength=1.5)
    plt.tight_layout()
    plt.subplots_adjust(right=0.75)  # 可选，让右边更宽
    os.makedirs("Ablation_Experiment", exist_ok=True)
    plt.savefig("Ablation_Experiment/result_xiao_mab1.png", dpi=300, bbox_inches="tight")  # 保存为PNG
    return res_datass


if __name__ == '__main__':
    print(run_xiao_([[11, 5, 7, 10, 9, 1, 6, 12, 3, 2, 8, 4], [11, 1, 7, 6, 9, 10, 5, 12, 8, 2, 3, 4], [11, 9, 6, 7, 5, 10, 1, 12, 2, 3, 4, 8], [11, 9, 6, 7, 1, 5, 10, 12, 8, 4, 2, 3], [11, 6, 1, 10, 7, 5, 9, 12, 3, 2, 8, 4], [11, 10, 6, 7, 1, 9, 5, 12, 4, 3, 8, 2], [11, 1, 5, 9, 10, 7, 6, 12, 3, 2, 4, 8], [11, 10, 1, 7, 6, 5, 9, 12, 4, 8, 3, 2], [11, 10, 5, 7, 1, 9, 6, 12, 4, 3, 2, 8], [11, 7, 10, 9, 6, 1, 5, 12, 8, 3, 2, 4], [11, 6, 5, 9, 1, 7, 10, 12, 4, 3, 2, 8], [11, 9, 6, 5, 1, 10, 7, 12, 3, 8, 2, 4], [11, 1, 6, 7, 5, 9, 10, 12, 4, 8, 2, 3], [11, 9, 7, 2, 10, 5, 6, 12, 1, 4, 3, 8], [11, 10, 5, 9, 7, 2, 6, 12, 4, 8, 1, 3], [11, 2, 6, 7, 5, 10, 9, 12, 4, 1, 8, 3], [11, 6, 10, 7, 9, 2, 5, 12, 8, 4, 1, 3], [11, 6, 7, 9, 2, 5, 10, 12, 1, 8, 4, 3], [11, 6, 9, 10, 5, 2, 7, 12, 3, 8, 4, 1], [11, 7, 6, 10, 5, 2, 9, 12, 3, 8, 4, 1], [11, 10, 2, 7, 6, 5, 9, 12, 4, 3, 8, 1], [11, 10, 2, 7, 9, 5, 6, 12, 3, 4, 8, 1], [11, 5, 6, 2, 10, 9, 7, 12, 8, 3, 1, 4], [11, 10, 9, 6, 2, 5, 7, 12, 8, 4, 1, 3], [11, 6, 7, 2, 5, 9, 10, 12, 1, 4, 8, 3], [11, 2, 7, 6, 9, 10, 5, 12, 1, 8, 4, 3], [11, 1, 6, 4, 5, 9, 12, 10, 2, 3, 8, 7], [11, 9, 5, 4, 6, 1, 12, 8, 7, 2, 3, 10], [11, 4, 6, 1, 5, 9, 12, 3, 7, 8, 10, 2], [11, 9, 4, 6, 5, 1, 12, 3, 8, 7, 2, 10], [11, 1, 6, 9, 4, 5, 12, 8, 2, 10, 3, 7], [11, 4, 5, 1, 6, 9, 12, 8, 3, 2, 7, 10], [11, 4, 1, 6, 9, 5, 12, 8, 3, 10, 7, 2], [11, 6, 1, 9, 5, 4, 12, 2, 8, 10, 3, 7], [11, 9, 6, 1, 5, 4, 12, 2, 10, 8, 3, 7], [11, 1, 6, 4, 5, 9, 12, 7, 10, 8, 3, 2], [11, 6, 1, 4, 9, 5, 12, 2, 8, 7, 3, 10], [11, 6, 1, 9, 5, 4, 12, 8, 10, 2, 3, 7], [6, 3, 2, 5, 7, 9, 1, 8, 4, 11, 10, 12], [7, 2, 9, 1, 6, 3, 4, 8, 5, 11, 10, 12], [7, 5, 8, 9, 2, 4, 1, 6, 3, 11, 10, 12], [2, 3, 1, 5, 8, 4, 7, 9, 6, 11, 10, 12], [9, 2, 5, 8, 6, 1, 7, 3, 4, 11, 10, 12], [2, 3, 4, 1, 8, 6, 9, 7, 5, 11, 10, 12], [4, 6, 9, 2, 5, 1, 3, 8, 7, 11, 10, 12], [3, 6, 7, 2, 4, 5, 8, 1, 9, 11, 10, 12], [6, 4, 9, 5, 8, 1, 3, 2, 7, 11, 10, 12], [6, 1, 5, 7, 9, 2, 8, 3, 4, 11, 10, 12], [6, 3, 2, 1, 8, 9, 4, 7, 5, 11, 10, 12], [1, 2, 5, 8, 3, 4, 9, 7, 6, 11, 10, 12]]
))