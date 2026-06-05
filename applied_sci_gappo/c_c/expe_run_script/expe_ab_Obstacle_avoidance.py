# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
from tools import data_insert
from change_source_code.fenceng import methods_expe1
from utils_script.geatpy_awGA import main
from tools.MySqlConn import database_op

def main_run1():
    data_insert.sql_insert_graph_con_expe("theo_distance")

def main_run2():
    best_, best_fun = methods_expe1.get_end_data()
    print("最优解 = ", best_)
    print("最优目标函数 = ", best_fun)
    return best_, best_fun

def main_run3():
    database_op("DELETE FROM graph")
    data_insert.sql_insert_graph_con_expe("real_distance")

def main_run4(best_fun):
    main(best_fun)

if __name__ == '__main__':
    # database_op("DELETE FROM graph")

    # 插入理论距离
    # main_run1()

    # 根据理论距离运行
    # print(main_run2())

    # 删除理论加入真实距离
    # main_run3()

    main_run4([19, 23, 7, 37, 2, 4, 43, 12, 47, 27, 0, 26, 18, 11, 20, 32, 14, 50, 0, 6, 8, 22, 17, 0, 13, 25, 34, 36, 40, 38, 42, 31, 0, 49, 21, 10, 46, 35, 28, 0, 9, 30, 24, 44, 41, 45, 33, 29, 0, 1, 3, 5, 16, 39, 15, 48])


