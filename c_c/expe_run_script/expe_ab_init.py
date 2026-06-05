# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import os

from change_source_code import only_init, change_xiao_init
from matplotlib import pyplot as plt


def run_xiao_():
    all_component = only_init.run(100)
    xiao_init = change_xiao_init.run(100)
    mab_and_init_cost = all_component["成本"]
    mab_and_init_sa = [abs(num) for num in all_component["满意度"]]

    xiao_init_cost = xiao_init["成本"]
    xiao_init_sa = [abs(num) for num in xiao_init["满意度"]]

    res_datass = {
        "only_init": {
            "solution": all_component["最优解"],
            "objection_value": all_component["最优目标函数值"],
            "routes": all_component["路径"],
            "cost": all_component["成本"],
            "satisfaction": all_component["满意度"]
        },
        "xiao_init": {
            "solution": xiao_init["最优解"],
            "objection_value": xiao_init["最优目标函数值"],
            "routes": xiao_init["路径"],
            "cost": xiao_init["成本"],
            "satisfaction": xiao_init["满意度"]
        }
    }

    plt.scatter(mab_and_init_cost, mab_and_init_sa, label="Population Initialization + MAB", color="blue", marker='o')
    if xiao_init["最优目标函数值"][0] != 10000.0:
        plt.scatter(xiao_init_cost, xiao_init_sa, label="Removing Population Initialization", color="purple", marker='*')

    plt.title("Ablation Experiment Result Figure")
    plt.xlabel("Cost")
    plt.ylabel("Satisfaction")
    plt.legend(bbox_to_anchor=(1.05, 1), loc='upper left',
               prop={'size': 8}, markerscale=0.8, handlelength=1.5)
    plt.tight_layout()
    plt.subplots_adjust(right=0.75)  # 可选，让右边更宽
    os.makedirs("Ablation_Experiment", exist_ok=True)
    plt.savefig("Ablation_Experiment/xiao_init_result1.png", dpi=300, bbox_inches="tight")  # 保存为PNG
    return res_datass


if __name__ == '__main__':
    print(run_xiao_())
