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

    action_distribution_config = orders_distr.geatpy_distribution([0, 3, 7, 1, 8, 4, 9, 10, 0, 2, 6, 5])
    for a in action_distribution_config:
        action_distribution = ("distribution", {"vehicle_id": a['vid'], "order_ids": a['pre_mounted']})
        try:
            observation, reward, done, info = env.step(action_distribution)
        except ps_env.DistributionException as e:
            causer: ps_env.VehicleFulledException = e.causer
        # 根据订单移动
        action_distribution_orders = action_distribution[1]['order_ids']
        for i in range(len(action_distribution_orders)):
            orders = env._get_order_by_id(action_distribution_orders[i])
            action_move = ("move", {"vehicle_id": a['vid'], "order_id": orders['id']})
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
