# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import os
import time

from change_source_code.fenvsdan.methods import get_end_data
import matplotlib.pyplot as plt
plt.rcParams['font.family'] = 'SimHei'  # 替换为你选择的字体

def get_compare_result():
    start_fga = time.perf_counter()  # 获取开始时间戳
    res_end_list_fga = get_end_data()
    end_fga = time.perf_counter()
    res_compare = {
        "tecor-uav": {"best_sol": res_end_list_fga[1]["最优目标函数值"], "object_func": res_end_list_fga[1]["最优解"], "cost": res_end_list_fga[1]["成本"],
                      "sa": res_end_list_fga[1]["满意度"], "route": res_end_list_fga[1]["路径"], "time": end_fga - start_fga},
    }
    return res_end_list_fga, res_compare


if __name__ == '__main__':
    res_end_list_fga, res_compare = get_compare_result()
    print(res_compare)

