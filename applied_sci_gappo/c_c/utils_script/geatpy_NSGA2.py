# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import randomss

import ps_env
from tools.common import load_config
import orders_distr


def main():
    # 读配置
    config = load_config()

    # 激活环境
    env = ps_env.ColdChainEnv(config)

    action_distribution_config = orders_distr.geatpy_distribution([10, 31, 28, 5, 43, 41, 2, 19, 0, 17, 24, 27, 25, 26, 18, 22, 0, 21, 42, 13, 4, 9, 0, 6, 40, 44, 49, 37, 20, 35, 32, 0, 34, 48, 30, 33, 50, 47, 39, 29, 0, 38, 1, 36, 45, 8, 3, 23, 0, 14, 11, 7, 16, 12, 15, 46])
    for a in action_distribution_config:
        action_distribution = ("distribution",{"vehicle_id": a['vid'], "order_ids": a['pre_mounted']})
        try:
            observation, reward, done, info = env.step(action_distribution)
        except ps_env.DistributionException as e:
            causer: ps_env.VehicleFulledException = e.causer
        # 根据订单移动
        action_distribution_orders = action_distribution[1]['order_ids']
        for i in range(len(action_distribution_orders)):
            orders = env._get_order_by_id(action_distribution_orders[i])
            action_move = ("move", {"vehicle_id": a['vid'],"order_id": orders['id']})
            observation_move, reward, done, info = env.step(action_move)
            action_unload = ("unload", {"vehicle_id": a['vid'], "order_id": orders['id']})
            try:
                observation, reward, done, info = env.step(action_unload)
            except ps_env.UnloadException as e:
                causer: ps_env.ItemNotEnoughException = e.causer
    # env.render(mode="human")

    print(env.render_all_vehicles("遗传算法_NSGA2"))
    print(env.all_order_render("遗传算法_NSGA2"))
if __name__ == '__main__':
    main()