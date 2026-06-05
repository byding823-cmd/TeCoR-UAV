# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import random

import numpy as np
import pandas as pd
from tools.MySqlConn import database_op

def generate_order(order_num):
    id = [i + 1 for i in range(order_num)]
    address = [f"Sp{i}" for i in id]
    time_windows = []
    etime_list = []
    dtime_list = []
    for i in range(order_num):
        if i < 7:
            time1 = random.randint(60, 100)
        elif 7 <= i < 14:
            time1 = random.randint(100, 200)
        elif 14 <= i < 21:
            time1 = random.randint(200, 300)
        elif 21 <= i < 28:
            time1 = random.randint(300, 400)
        elif 28 <= i < 35:
            time1 = random.randint(400, 500)
        else:
            time1 = random.randint(500, 600)
        time2 = random.randint(90, 120)
        time_stage = str(time1) + "-" + str(time1 + time2)
        time_windows.append(time_stage)
        etime = max(time1 - random.randint(70, 90), 0)
        dtime = time1 + time2 + random.randint(70, 90)
        etime_list.append(etime)
        dtime_list.append(dtime)
    print(time_windows)
    print(dtime_list)
    combined = list(zip(time_windows, etime_list, dtime_list))
    random.shuffle(combined)
    time_windows, etime_list, dtime_list = zip(*combined)
    print(time_windows)
    print(dtime_list)
    data = {
        "id": id,
        "address": address,
        "time_windows": time_windows,
        "etime": etime_list,
        "dtime": dtime_list
    }
    df = pd.DataFrame(data)
    df.to_excel("order_new.xlsx", index=False)

if __name__ == '__main__':
    generate_order(40)