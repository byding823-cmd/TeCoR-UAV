import ps_env
from tools.common import load_config
import orders_distr


def main():
    # 读配置
    config = load_config()

    # 激活环境
    env = ps_env.ColdChainEnv(config)

    isok, action_distribution_config = orders_distr.prior_distribution()
    i = 0
    while not isok and i < 10:
        isok, action_distribution_config = orders_distr.prior_distribution()
        i += 1
    if i == 9 and isok == False:
        print('方案不可行')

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

    print(env.render_all_vehicles("优先级分配"))
    print(env.all_order_render("优先级分配"))
if __name__ == '__main__':
    main()