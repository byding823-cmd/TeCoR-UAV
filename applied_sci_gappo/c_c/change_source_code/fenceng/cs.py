# -*- coding: UTF-8 -*-
"""
@filename:python_01.py
@author:DY
@time:2024-06-24
"""
import random
import os
import pickle
from pathlib import Path
from tools.return_all_num import return_all_num
from utils_script import orders_distr
from change_source_code.fenceng import initial_chromosome_by_kmeans
from change_source_code.fenceng import initial_chroms_mothods

order_num_all_, ve_nums = return_all_num()
BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
CACHE_FILE = CACHE_DIR / "methods_ok_prior.pkl"


def get_ok_chromosomes_random(methods:str):
    if methods == 'sjf':
        res_data = orders_distr.ve_sort_distribution()
    elif methods == 'fifo':
        res_data = orders_distr.ve_sequence_distribution()
    elif methods == 'prior':
        res_data = orders_distr.prior_distribution()
    elif methods == 'path':
        res_data = orders_distr.path_distribution()
    else:
        res_data = orders_distr.random_distribution_main()
    return res_data


def generate_qifashi_chroms(res_data, duoshao):
    all_res_chroms = []
    if res_data[0]:
        sorted_data = sorted(res_data[1], key=lambda x: x['vid'])
        for _ in range(duoshao):
            res_chromosomes = []  # 姣忚疆閮藉垵濮嬪寲涓€娆?
            count = order_num_all_
            for i in range(len(sorted_data)):
                new_xulie = sorted_data[i]['pre_mounted'][:]  # 鍒涘缓鍓湰
                random.shuffle(new_xulie)
                res_chromosomes += new_xulie
                res_chromosomes.append(count + 1)
                count += 1
            all_res_chroms.append(res_chromosomes[:-1])  # 鏈€鍚庝竴涓鏁颁笉瑕佷簡
    return all_res_chroms


def save_cache():
    methods_ok_kmean = initial_chromosome_by_kmeans.generate_ok_chroms(order_num_all_, 13)

    methods_ok_fenqu = initial_chroms_mothods.get_end_initial_chrom(
        13,
        orders_all_nums_=order_num_all_
    )

    qifashi_sjf = generate_qifashi_chroms(get_ok_chromosomes_random("sjf"), 12)
    qifashi_fifo = generate_qifashi_chroms(get_ok_chromosomes_random("fifo"), 12)

    methods_ok_prior = (
        methods_ok_fenqu
        + methods_ok_kmean
        + qifashi_sjf
        + qifashi_fifo
    )

    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    with open(CACHE_FILE, "wb") as f:
        pickle.dump(methods_ok_prior, f)

    return methods_ok_prior


def load_cache():
    with open(CACHE_FILE, "rb") as f:
        methods_ok_prior = pickle.load(f)

    return methods_ok_prior


def get_methods_ok_prior(use=True):
    if use and os.path.exists(CACHE_FILE):
        return load_cache()
    else:
        return save_cache()


if __name__ == "__main__":
    save_cache()
    methods_ok_prior = get_methods_ok_prior(use=True)
    print(methods_ok_prior)
