# -*- coding: utf-8 -*-
"""
@filename:cold_chain_env.py
@Author  : DY
@Software: PyCharm
@Date    : 2025/1/12 15:33
"""
import copy

import numpy as np
import pandas as pd
import json
import os
import math
import uuid
import gym
from gym import spaces
from dataclasses import dataclass
from tools.common import sum_ve, find_ve_vfuel_by_id_config, order_all_ton, all_fuel, all_back, sum_ve_and_back
from tools.GraphUtil import Graph

# 姣弅g璐у鍔犵殑娌硅€?
add_ton_fule = 0.01
location_one_step = 30
fuel_one_L = 0.5
one_ton_time = 3

# graph weight values are map units; convert using 0.1 km/unit for physical travel distance.
DISTANCE_SCALE_KM_PER_UNIT = 0.1
BATTERY_SWAP_TIME_MIN = 5
# Keep the same magnitude as existing hard feasibility punishment used by GA scripts.
RANGE_CONSTRAINT_PENALTY = 10000

def to_physical_distance(raw_distance):
    return raw_distance * DISTANCE_SCALE_KM_PER_UNIT


@dataclass
class VehicleFulledException(Exception):
    pass


@dataclass
class ItemNotEnoughException(Exception):
    pass


@dataclass
class DistributionException(Exception):
    causer: Exception


@dataclass
class UnloadException(Exception):
    causer: Exception


class ColdChainEnv(gym.Env):
    def __init__(self, config: dict):
        super(ColdChainEnv, self).__init__()
        self.config = config
        self.graph = Graph()
        self.graph.creategraph(self.config["graph"])
        self.reset()

    def reset(self):
        self._steps = []
        self.tick = 0

        self.vehicles = self._initialize_vehicles()
        self.orders = self.config["orders"]
        for order in self.orders:
            order.update({"delivered": False})
            order.update({"satisfaction": 0})
        self.stores = {store["name"]: store.copy() for store in self.config["stores"]}
        for store in self.stores.values():
            store.update(
                {
                    "satisfaction": 0,
                }
            )

    def step(self, action: tuple[str, dict] = None):
        self.tick += 1
        # 鏈夊姩浣?
        if action:
            action_name, action_config = action
            self._steps.append((action_name, action_config))
            if action_name == "distribution":
                self._handle_distribution(action_config)
            elif action_name == "move":
                self._handle_move(action_config)
            elif action_name == "unload":
                self._handle_unload(action_config)

        return self._get_observation(), 0, True, {}  # TODO: rewards?

    def _initialize_vehicles(self):
        vehicles = []
        for _vehicle in self.config["vehicles"]:
            vehicle = _vehicle.copy()
            vehicle_vrange = float(vehicle.get("vrange", 0) or 0)
            # 缁欐墍鏈夌殑杞﹀姞5涓睘鎬?缁欒溅鍔犺礋杞藉拰閫熷害灞炴€?
            vehicle.update(
                {
                    "vrange": vehicle_vrange,
                    "remaining_range": vehicle_vrange,
                    "range_penalty": 0,
                    "range_violation_count": 0,
                    "orders": [],
                    "location": {'0': 'WareHouse'},
                    "mounted": [],
                    # 杞︽寕杞藉父娓╃殑璐?
                    "mounted_normal": {},
                    # 杞︽寕杞戒簡鍚勫晢瀹剁殑閫€璐?
                    "mounted_back": []
                }
            )
            vehicles.append(vehicle)
        return vehicles

    def _mark_range_infeasible(self, vehicle):
        vehicle["range_violation_count"] += 1
        vehicle["range_penalty"] += RANGE_CONSTRAINT_PENALTY

    def _append_time_event(self, vehicle, delta_min, event_suffix=''):
        if delta_min <= 0:
            return
        last_time = float(list(vehicle['location'].keys())[-1].split('m')[0])
        current_node = list(vehicle['location'].values())[-1]
        vehicle['location'].update({str(round(last_time + delta_min, 2)) + 'min' + event_suffix: current_node})

    def apply_range_and_swap(self, vehicle, current_node, next_node, remaining_range):
        """
        In this scenario, customer/store nodes represent terminal logistics agents that support battery swapping.
        """
        raw_distance, path = self.graph.dijkstra(current_node, next_node)
        distance_km = to_physical_distance(raw_distance)
        full_range = float(vehicle["vrange"])
        swap_time_min = 0
        infeasible = False
        updated_remaining_range = max(float(remaining_range), 0)
        if distance_km > full_range:
            infeasible = True
            return distance_km, updated_remaining_range, swap_time_min, infeasible, path
        if updated_remaining_range < distance_km:
            swap_time_min = BATTERY_SWAP_TIME_MIN
            updated_remaining_range = full_range
        if updated_remaining_range < distance_km:
            infeasible = True
            updated_remaining_range = 0
            return distance_km, updated_remaining_range, swap_time_min, infeasible, path
        updated_remaining_range -= distance_km
        return distance_km, updated_remaining_range, swap_time_min, infeasible, path

    """宸茬粡鏀瑰ソ浜嗭紒锛侊紒锛?"""

    def _vehicle_can_accept_order(self, vehicle, order):
        all_new = 0
        all_back = 0
        all_normal = 0
        need_ = json.loads(order['buyitem'])
        need_back = json.loads(order['nback'])
        for n in need_.keys():
            all_new += need_[n]
        for ton in need_back.values():
            all_back += ton
        if len(vehicle['mounted_normal']) == 0:
            all_normal = 0
        else:
            # 'mounted_normal': {'Sp7': 'rice-0.5', 'Sp5': 'rice-0.5'}
            for v in vehicle['mounted_normal'].values():
                part = str(v).split("-")
                num = float(part[1])
                all_normal += num
        if all_back >= all_new:
            sum_all = sum([box["ton"] for box in vehicle["mounted"]]) + all_normal + all_back
        else:
            sum_all = sum([box["ton"] for box in vehicle["mounted"]]) + all_normal + all_new
        return (
            # 宸叉寕杞藉喎鐩掑瓙鐨勫惃
                sum_all <= vehicle["vcapacity"]
        )

    def _vehicle_can_unload(self, vehicle, order):
        buy_item = json.loads(order['buyitem'])
        isok = []
        for k, v in buy_item.items():
            v_list = []
            for box in vehicle['mounted']:
                if box['goodname'] == k and box['store'] == order['address']:
                    v_list.append(box['ton'])
            if sum(v_list) == v:
                isok.append(True)
        return all(isok)

    """宸茬粡鏀瑰ソ浜嗭紒锛侊紒锛?"""

    def _handle_distribution(self, action_config):
        vehicle = self._get_vehicle_by_id(action_config["vehicle_id"])
        vehicle["remaining_range"] = float(vehicle["vrange"])
        vehicle["range_penalty"] = 0
        vehicle["range_violation_count"] = 0
        for order_id in action_config["order_ids"]:
            order = self._get_order_by_id(order_id)
            if not self._vehicle_can_accept_order(vehicle, order):
                raise DistributionException(VehicleFulledException())
            self._distribute_order_to_vehicle(order, vehicle)
        new_fuel = find_ve_vfuel_by_id_config(self.config["vehicles"], action_config["vehicle_id"]) + sum_ve(
            vehicle) * add_ton_fule
        vehicle.update({"vfuel": new_fuel})
        all_ton = sum_ve(vehicle)
        vehicle['location'].update({str(all_ton * one_ton_time) + 'min(瑁呰揣)': 'WareHouse'})

    """宸茬粡鏀瑰ソ浜嗭紒锛侊紒锛?"""

    def _distribute_order_to_vehicle(self, order, vehicle):
        order["delivered"] = False
        address = order['address']
        buy_item = json.loads(order["buyitem"])
        for good_name, good_num in buy_item.items():
            good = self._get_item_by_name(good_name)
            if good['gtype'] == 'frozen' or good['gtype'] == 'refrigeration':
                box = self._get_box_for_item(good)
                if good_num == box['ton']:
                    self._mount_boxes_on_vehicle(1, box["ton"], box, good, vehicle, address)
                shengxiade = good_num % box["ton"]
                self._mount_boxes_on_vehicle(math.ceil(good_num / box["ton"]), shengxiade, box, good, vehicle, address)
            else:
                vehicle['mounted_normal'].update(
                    {address: good_name + '-' + str(good_num)}
                )
        nback = json.loads(order["nback"])
        if len(nback) != 0:
            for good_names, good_nums in nback.items():
                good = self._get_item_by_name(good_names)
                if good['gtype'] == 'frozen' or good['gtype'] == 'refrigeration':
                    box = self._get_box_for_item(good)
                    self._mount_none_boxes_on_vehicle(math.ceil(good_nums / box["ton"]), box, good, vehicle, address)
        vehicle["orders"].append(order)
        vehicle['location'].update({'0': 'WareHouse'})

    """搴旇宸茬粡鏀瑰ソ浜嗭紒锛侊紒"""

    def _update_satisfaction(self, order):
        # 鐪嬬湅鏃堕棿鍒板簳鍦ㄤ笉鍦ㄨ寖鍥村唴锛屽湪楂橈紝涓嶅湪浣?
        current_time = str(order['need_times']).split('m')[0]
        current_time = float(current_time)
        desired_time_min = str(order['timestage']).split('-')[0]
        desired_time_max = str(order['timestage']).split('-')[1]
        zuizao = float(order["early_time"])
        latest_need_time = order['dtime']
        interval = float(latest_need_time) - float(desired_time_max)
        lowing_rate = 1 / interval
        interval_early = float(desired_time_min) - zuizao
        if interval_early == 0:
            l_r = 10000
        else:
            l_r = 1 / interval_early
        satisfaction = 0
        if current_time > float(latest_need_time) or current_time < float(zuizao):
            satisfaction = 0
        elif float(zuizao) <= current_time < float(desired_time_min):
            satisfaction = 1 - (current_time - float(zuizao)) * l_r
        elif float(desired_time_max) <= current_time <= float(latest_need_time):
            satisfaction = 1 - (current_time - float(desired_time_max)) * lowing_rate
        elif float(desired_time_max) >= current_time >= float(desired_time_min):
            satisfaction = 1
        if satisfaction < 0 or satisfaction > 1:
            satisfaction = 0
        order["satisfaction"] = satisfaction
        self.get_store_by_address(order['address'])['satisfaction'] = satisfaction

    def _get_item_by_name(self, name):
        return next(item for item in self.config["goods"] if item["gname"] == name)

    """宸茬粡鏀瑰ソ浜嗭紒锛侊紒锛?"""

    def _get_box_for_item(self, item):
        #
        return next(
            box
            for box in self.config["box"]
            if box["type"] == item["gtype"]
        )

    """宸茬粡鏀瑰ソ浜嗭紒锛侊紒锛?"""

    def _mount_boxes_on_vehicle(self, box_count, shengxiade, box, good, vehicle, address):
        for cishu in range(int(box_count)):
            box_copy = box.copy()
            item_copy = good.copy()
            box_copy['id'] = str(uuid.uuid4())
            box_copy["goodname"] = item_copy["gname"]
            box_copy["box_types"] = "閫佽揣"
            if cishu == int(box_count) - 1:
                box_copy.update({"ton": round(shengxiade, 4)})
                box_copy["orgprice"] = item_copy["gprice"] * shengxiade
                box_copy["curprice"] = item_copy["gprice"] * shengxiade
            else:
                box_copy["orgprice"] = item_copy["gprice"] * box['ton']
                box_copy["curprice"] = item_copy["gprice"] * box['ton']
            box_copy["store"] = address
            if box_copy["ton"] != 0:
                vehicle["mounted"].append(box_copy)

    def _mount_none_boxes_on_vehicle(self, count, box, good, vehicle, address):
        for _ in range(int(count)):
            box_copy = box.copy()
            item_copy = good.copy()
            box_copy['id'] = str(uuid.uuid4())
            box_copy.update({"ton": 0})
            box_copy["goodname"] = item_copy["gname"]
            box_copy["store"] = address
            box_copy["box_types"] = "装退货"
            vehicle["mounted_back"].append(box_copy)

    def _remove_boxes_on_vehicle(self, box_count, item, vehicle):
        boxes_with_target_item = [
            box for box in vehicle["mounted"] if box["item"]["name"] == item["name"]
        ]
        for i in range(box_count):
            vehicle["mounted"].remove(boxes_with_target_item[i])

    def _handle_move(self, action_config):
        vehicle = self._get_vehicle_by_id(action_config["vehicle_id"])
        from_ = list(vehicle['location'].values())[-1]
        orders = self._get_order_by_id(action_config['order_id'])
        if orders:
            self._move_vehicle_to_store(vehicle, from_, orders, action_config['order_id'])

    """搴旇宸茬粡鏀瑰ソ浜嗭紒锛侊紒"""

    # TODO: Action logic? Use the store as a target or more free?
    def _move_vehicle_to_store(self, vehicle, from_, store, order_id):
        all_ton_now = sum_ve_and_back(vehicle)
        speed = vehicle["speed"] - all_ton_now * 0.1
        target_location = store["address"]
        distance_km, updated_remaining_range, swap_time_min, infeasible, paths = self.apply_range_and_swap(
            vehicle, from_, target_location, vehicle["remaining_range"]
        )
        vehicle["remaining_range"] = updated_remaining_range
        if swap_time_min > 0:
            self._append_time_event(vehicle, swap_time_min, '(battery_swap)')
        if infeasible:
            self._mark_range_infeasible(vehicle)
        order = self._get_order_by_id(order_id)
        unload_time, upload_time = order_all_ton(order)
        last0 = list(vehicle['location'].keys())[-1].split('m')[0]
        last0 = float(last0)
        travel_time_min = distance_km / speed * 60
        order.update({"need_times": str(round(travel_time_min, 2) + last0 + unload_time) + 'min'})
        order.update({"fuel": str(round(distance_km * vehicle['vfuel'], 4)) + 'L'})
        step_num = math.ceil(round(travel_time_min, 2) / location_one_step)
        dis_step_one = location_one_step / 60 * speed
        now = 0
        last1 = list(vehicle['location'].keys())[-1].split('m')[0]
        last1 = float(last1)
        for i in range(1, step_num + 1):
            self._corruption_items()
            now += dis_step_one
            if now < distance_km:
                ns = str(round(now / distance_km * 100, 2)) + '%' + order['address'] + ' 杩涘害'
                vehicle['location'].update({str(i * location_one_step + last1) + 'min': ns})
            else:
                vehicle['location'].update({str(round(travel_time_min + last1, 2)) + 'min': target_location})

    # action_unload = ("unload", {"vehicle_id": 1, "order_id": 1})
    def _handle_unload(self, action_config):  # TODO: Return logic hasn't been written yet(
        vehicle = self._get_vehicle_by_id(action_config["vehicle_id"])
        order = self._get_order_by_id(action_config['order_id'])
        if self._vehicle_can_unload(vehicle, order):
            self._unload_order_from_vehicle(order, vehicle)
        else:
            raise UnloadException(ItemNotEnoughException())

    def _unload_order_from_vehicle(self, order, vehicle):
        unload_time, upload_time = order_all_ton(order)
        last = list(vehicle['location'].keys())[-1].split('m')[0]
        last = float(last)
        address = order["address"]
        filtered_mounted = [item for item in vehicle['mounted'] if item['store'] != address]
        vehicle['mounted'].clear()
        vehicle['mounted'] = filtered_mounted
        # 鍗歌揣鏃堕棿鍜宭ocation鏇存柊
        vehicle['location'].update({str(last + unload_time) + 'min(鍗歌揣杩囩▼)': address})
        if address in vehicle['mounted_normal']:
            del vehicle['mounted_normal'][address]

        # 瑕佹敼鐨勫湴鏂?
        if len(order['nback']) > 0:
            # 1-鎵惧埌閫€璐х洅瀛愶紝2-鎶婇€€璐т緷娆℃斁鍏ラ€€璐х洅瀛愶紝3-鏇存柊瑁呮嫋璐ц繃绋嬶紝4-鍔犱笂鍋滅暀鐨勬椂闂?
            box_list = self.get_cur_order_back_box(order, vehicle)
            self.update_box_price(vehicle, order, box_list)
            vehicle['location'].update({str(last + unload_time + upload_time) + 'min(瑁呴€€璐ц繃绋?': address})
        order.update({"delivered": True})
        last1 = list(vehicle['location'].keys())[-1].split('m')[0]
        last1 = float(last1)
        vehicle['location'].update({str(last1 + float(order["remain_time"])) + 'min(璁㈠崟瀹屾垚绛夊緟鏃堕棿)': address})
        new_fuel = find_ve_vfuel_by_id_config(self.config["vehicles"], vehicle['vid']) + sum_ve_and_back(
            vehicle) * add_ton_fule
        vehicle.update({"vfuel": round(new_fuel, 4)})
        self._update_satisfaction(order)

    def get_cur_order_back_box(self, order, vehicle):
        res_list = []
        for box in vehicle['mounted_back']:
            if box['store'] == order['address']:
                res_list.append(box)
        return res_list

    def update_box_price(self, ve, order, box_list):
        order_back = json.loads(order['nback'])
        for good_name, good_num in order_back.items():
            good = self._get_item_by_name(good_name)
            if good['gtype'] == 'frozen' or good['gtype'] == 'refrigeration':
                # 鍦ㄩ€€鍥炲垪琛ㄤ腑鎵惧埌鍐峰喕锛屾洿鏂版椂闂村幓
                frozen_box_list = self.find_frozen_box(good['gtype'], box_list)
                if len(box_list) == 1:
                    frozen_box_list[0].update({"ton": good_num})
                    frozen_box_list[0].update({'orgprice': good["gprice"] * good_num})
                    frozen_box_list[0].update({'curprice': good["gprice"] * good_num})
                else:
                    shengxiade = good_num % 0.05
                    for i in range(len(frozen_box_list)):
                        if i == len(frozen_box_list) - 1 and shengxiade != 0:
                            frozen_box_list[i].update({"ton": shengxiade})
                            frozen_box_list[i].update({'orgprice': good["gprice"] * shengxiade})
                            frozen_box_list[i].update({'curprice': good["gprice"] * shengxiade})
                        else:
                            frozen_box_list[i].update({"ton": 0.05})
                            frozen_box_list[i].update({'orgprice': good["gprice"] * frozen_box_list[i]["ton"]})
                            frozen_box_list[i].update({'curprice': good["gprice"] * frozen_box_list[i]["ton"]})
            else:
                # 姝ｅ父鐨勬寕杞藉埌甯告俯鍒楄〃涓婏紝鏇存柊浠锋牸
                normal_dict = {"goodname": good_name, "store": order['address'], "orgprice": good["gprice"] * good_num,
                               "curprice": good["gprice"] * good_num, "ton": good_num}
                ve["mounted_back"].append(normal_dict)

    def _get_vehicle_by_id(self, vehicle_id):
        return next(vehicle for vehicle in self.vehicles if vehicle["vid"] == vehicle_id)

    def _get_order_by_id(self, order_id):
        return next(order for order in self.orders if order["id"] == order_id)

    def _get_order_by_address(self, address):
        return next(order for order in self.orders if order['address'] == address)

    def get_store_by_address(self, address):
        for k, v in self.stores.items():
            if k == address:
                return v

    def _get_observation(self):
        return {
            "tick": self.tick,
            "orders": self.orders,
            "stores": list(self.stores.values()),
            "vehicles": self.vehicles,
        }

    def _corruption_items(self):
        for vehicle in self.vehicles:
            for box in vehicle["mounted"]:
                goodname = box["goodname"]
                goods = self._get_item_by_name(goodname)
                if box["curprice"] - box["orgprice"] * goods["gcorate"] > 0:
                    box["curprice"] = round(box["curprice"] - box["orgprice"] * goods["gcorate"], 2)
                else:
                    box["curprice"] = 0
            for item in vehicle["mounted_back"]:
                if item["curprice"] is not None:
                    goods = self._get_item_by_name(item["goodname"])
                    if item["curprice"] - item["orgprice"] * goods["gcorate"] > 0:
                        item["curprice"] = round(item["curprice"] - item["orgprice"] * goods["gcorate"], 2)
                    else:
                        item["curprice"] = 0

    def used_ve_cost(self, vid):
        # 鎵惧埌杞︼紝缁熻杞︽补鑰楋紝缁熻閰嶉€佹椂闂?
        vehicle = self._get_vehicle_by_id(vid)
        last = list(vehicle["location"].keys())[-1].split("m")[0]
        address = list(vehicle["location"].values())[-1]
        back_distance_km, back_remaining_range, swap_time_min, back_infeasible, p = self.apply_range_and_swap(
            vehicle, address, 'WareHouse', vehicle["remaining_range"]
        )
        # 閰嶉€佹椂闂?
        all_ton_now = sum_ve_and_back(vehicle)
        speed_now = vehicle['speed'] - all_ton_now * 0.1
        back_time = round(swap_time_min + back_distance_km / speed_now * 60, 2)
        all_time = str(round(float(last) + back_time, 2)) + 'min'
        distribution_time = round(float(last), 2)
        all_fuels = all_fuel(vehicle)
        # all_back(vehicle)杩旂▼鐨刦uel + 鍘熷fuel
        fuel_back = all_back(vehicle) + find_ve_vfuel_by_id_config(self.config["vehicles"], vid)
        range_penalty = vehicle["range_penalty"]
        if back_infeasible:
            range_penalty += RANGE_CONSTRAINT_PENALTY
        # all_fuels鎵€鏈夎鍗曠殑娌硅€?
        all_ve_cost = round(
            float(all_fuels + fuel_back * back_distance_km) * fuel_one_L
            + vehicle["vcost"] + vehicle["vfix"] + range_penalty,
            4
        )
        fuel_cost = round(float(all_fuels + fuel_back * back_distance_km) * fuel_one_L, 4)
        return all_time, distribution_time, back_time, all_ve_cost, fuel_cost

    def render_all_vehicles(self, methods: str):
        all_time_list = []
        distribution_time_list = []
        back_time_list = []
        all_ve_cost_list = []
        fuel_cost_list = []
        vid_list = []
        maintenance_cost_list = []
        driver_cost = []
        speed_list = []
        ve_capacity_list = []
        for vehicle in self.vehicles:
            all_time, distribution_time, back_time, all_ve_cost, fuel_cost = self.used_ve_cost(vehicle["vid"])
            if all_time != '0.0min':
                all_time_list.append(float(all_time.split('m')[0]))
                distribution_time_list.append(distribution_time)
                back_time_list.append(back_time)
                all_ve_cost_list.append(all_ve_cost)
                fuel_cost_list.append(fuel_cost)
                vid_list.append(vehicle["vid"])
                maintenance_cost_list.append(vehicle["vfix"])
                driver_cost.append(vehicle["vcost"])
                speed_list.append(vehicle["speed"])
                ve_capacity_list.append(vehicle["vcapacity"])

        all_time_list_all = sum(all_time_list)
        distribution_time_list_all = sum(distribution_time_list)
        back_time_list_all = sum(back_time_list)
        all_ve_cost_list_all = sum(all_ve_cost_list)
        fuel_cost_list_all = sum(fuel_cost_list)
        maintenance_cost_list_all = sum(maintenance_cost_list)
        driver_cost_list_all = sum(driver_cost)
        all_time_list.append(all_time_list_all)
        all_time_list.append(all_time_list_all / (len(all_time_list) - 1))
        distribution_time_list.append(distribution_time_list_all)
        distribution_time_list.append(distribution_time_list_all / (len(distribution_time_list) - 1))
        back_time_list.append(back_time_list_all)
        back_time_list.append(back_time_list_all / (len(back_time_list) - 1))
        all_ve_cost_list.append(all_ve_cost_list_all)
        all_ve_cost_list.append(all_ve_cost_list_all / (len(all_ve_cost_list) - 1))
        fuel_cost_list.append(fuel_cost_list_all)
        fuel_cost_list.append(fuel_cost_list_all / (len(fuel_cost_list) - 1))
        maintenance_cost_list.append(maintenance_cost_list_all)
        maintenance_cost_list.append(maintenance_cost_list_all / (len(maintenance_cost_list) - 1))
        driver_cost.append(driver_cost_list_all)
        driver_cost.append(driver_cost_list_all / (len(driver_cost) - 1))
        vid_list.append(0)
        vid_list.append(0)
        speed_list.append(0)
        speed_list.append(0)
        ve_capacity_list.append(0)
        ve_capacity_list.append(0)

        data = {
            'vid': vid_list,
            'speed_empty': speed_list,
            'capacity': ve_capacity_list,
            'all_time': all_time_list,
            'distribution_time': distribution_time_list,
            'back_time': back_time_list,
            'all_ve_cost': all_ve_cost_list,
            'fuel_cost': fuel_cost_list,
            'maintenance_cost': maintenance_cost_list,
            'driver_cost': driver_cost
        }
        df = pd.DataFrame(data)
        df.to_excel(f'{methods}.xlsx', index=False)
        return 'ok'

    def all_order_render(self, methods: str):
        oid_list = []
        o_address_list = []
        o_status = []
        o_need_time_list = []
        o_need_fuel_list = []
        o_satisfaction_list = []
        for order in self.orders:
            oid_list.append(order["id"])
            o_address_list.append(order["address"])
            o_status.append("Delivered" if order["delivered"] else "Pending")
            o_need_time_list.append(order["need_times"])
            o_need_fuel_list.append(order["fuel"])
            o_satisfaction_list.append(order["satisfaction"])
        o_satisfaction_list.append(sum(o_satisfaction_list) / len(o_satisfaction_list))
        oid_list.append(0)
        o_address_list.append(0)
        o_status.append(0)
        o_need_time_list.append(0)
        o_need_fuel_list.append(0)
        datas = {
            "订单id": oid_list,
            "订单地址": o_address_list,
            "订单状态": o_status,
            "订单需要时间": o_need_time_list,
            "订单油耗": o_need_fuel_list,
            "订单满意度": o_satisfaction_list
        }
        df = pd.DataFrame(datas)
        df.to_excel(f'{methods}_orders.xlsx', index=False)
        return "ok"

    def render(self, mode="human"):  # TODO: GUI?
        os.system("cls" if os.name == "nt" else "clear")
        print(f"Tick: {self.tick}")

        # 娓叉煋杞﹁締淇℃伅
        print("\nVehicles:")
        for vehicle in self.vehicles:
            orders = ", ".join([str(order["id"]) for order in vehicle["orders"]])
            print(f"  Vehicle {vehicle['vid']} (Type: {vehicle['vtype']}):")
            print(f"    Location: {vehicle['location']}")
            print(f"    Orders: {orders if orders else 'No orders'}")
            print(f"    Mounted Cold Items: {len(vehicle['mounted'])} items")
            print(f'    Mounted Normal Items: {len(vehicle["mounted_normal"])} items')

            # 鏄剧ず杞﹁締鎸傝浇鐨勮揣鐗?
            if vehicle["mounted"]:
                print(f"    Boxes:")
                for box in vehicle["mounted"]:
                    item_name = box["goodname"]
                    item_count = box["ton"]  # 姣忎釜 box 閮芥湁鍞竴鐨?boxid
                    print(
                        f"      - {item_name}: {item_count}tons (Box ID: {box['id']}, Price: {box['curprice']:.2f}, For:{box['store']})"
                    )
            else:
                print(f"    Boxes: No items loaded.")

            if vehicle['mounted_normal']:
                # {'Sp4': 0.5, 'Sp6': 'rice-1'}
                print("    Normal:")
                for k, v in vehicle['mounted_normal'].items():
                    if isinstance(v, str):
                        item_name = str(v).split('-')[0]
                        item_ton = str(v).split('-')[1]
                        print(
                            f"      - {item_name}: {item_ton}tons (For:{k})"
                        )
                    else:
                        print(
                            f"      - {k}退货: {v}tons"
                        )
            else:
                print(f"    Normal: No items loaded.")

        # 娓叉煋鍟嗗簵淇℃伅
        print("\nStores:")
        for store_name, store in self.stores.items():
            print(f"  Store {store_name}:")
            print(f"    Satisfaction: {store['satisfaction'] * 100:.2f}%")
            print(f"    Address: {store['name']}")

        # 娓叉煋璁㈠崟淇℃伅
        print("\nOrders:")
        for order in self.orders:
            items = json.loads(order['buyitem'])
            status = "Delivered" if order["delivered"] else "Pending"

            print(f"  Order {order['id']} for Store {order['address']}:")
            print(f"    Status: {status}")
            if 'need_times' in order:
                print(f"    NeedTime: {order['need_times']}")
            if 'fuel' in order:
                print(f"    NeedFuel: {order['fuel']}")
            print(
                f"    Items: {', '.join([item + '(' + str(ton) + 'tons)' for item, ton in items.items()])}"
            )
            print(f"    Desired Time Range(min): {order['timestage']}")
            print(f"    Latest Time(min): {order['dtime']}")

    def find_frozen_box(self, good_type, box_list):
        res_list = []
        for box in box_list:
            if box["type"] == good_type:
                res_list.append(box)
        return res_list




