# -*- coding: UTF-8 -*-
"""
并行运行 10 次对比实验。

终端最终只输出：
run1：res_compare
run2：res_compare
...
run10：res_compare

图片保存为：
expe5/compare-1.png
expe5/compare-2.png
...
expe5/compare-10.png

运行方式：
python expe_compare_parallel_10.py
"""

import contextlib
import json
import multiprocessing as mp
import os
import random
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed


RUN_TIMES = 10
MAX_WORKERS = 10
ITERATIONS = 100
OUTPUT_DIR = "expe5"
LOG_DIR = os.path.join(OUTPUT_DIR, "logs")


def _set_seed(run_id: int) -> int:
    """
    每个独立运行使用不同 seed。
    如果算法内部写死随机种子，这里不会覆盖算法内部写死的 seed。
    """
    seed = int(time.time() * 1_000_000) % 2_000_000_000
    seed = seed + os.getpid() + run_id * 10007
    random.seed(seed)

    try:
        import numpy as np
        np.random.seed(seed % (2**32 - 1))
    except Exception:
        pass

    return seed


def _to_builtin(obj):
    """
    将 numpy 类型、tuple、dict 等转换成 json 可输出的 Python 原生类型。
    """
    try:
        import numpy as np

        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.bool_):
            return bool(obj)
    except Exception:
        pass

    if isinstance(obj, dict):
        return {str(k): _to_builtin(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_builtin(x) for x in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj

    return str(obj)


def _first_number(value, default=None):
    try:
        if isinstance(value, (list, tuple)) and len(value) > 0:
            return float(value[0])
        return float(value)
    except Exception:
        return default


def draw_compare_figure(
    hega_cost,
    hega_sa,
    eswa_cost,
    eswa_sa,
    nsga2_cost,
    nsga2_sa,
    nsga2_best_obj,
    save_path: str,
) -> None:
    """
    每个进程单独画图并保存，避免并行时共享 plt 状态。
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.family"] = "SimHei"
    plt.rcParams["axes.unicode_minus"] = False

    fig, ax = plt.subplots(figsize=(7, 5))

    ax.scatter(
        hega_cost,
        hega_sa,
        label="Hierarchical Enhanced GA",
        color="red",
        marker="o",
    )
    ax.scatter(
        eswa_cost,
        eswa_sa,
        label="NSGA-II-VRPD",
        color="blue",
        marker="s",
    )

    nsga2_best_cost = _first_number(nsga2_best_obj, default=10000)
    if nsga2_best_cost is not None and nsga2_best_cost < 9999:
        ax.scatter(
            nsga2_cost,
            nsga2_sa,
            label="NSGA-II",
            color="#9467bd",
            marker="v",
        )

    ax.set_title("Comparison of different algorithms")
    ax.set_xlabel("Cost")
    ax.set_ylabel("Satisfaction")
    ax.legend(
        bbox_to_anchor=(1.05, 1),
        loc="upper left",
        prop={"size": 8},
        markerscale=0.8,
        handlelength=1.5,
    )

    fig.tight_layout()
    fig.subplots_adjust(right=0.75)
    fig.savefig(save_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def run_one_compare(run_id: int) -> dict:
    """
    独立运行一次实验，并返回 res_compare。
    子进程内部所有 print 都写入 log，不在终端输出。
    """
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)

    log_path = os.path.join(LOG_DIR, f"run{run_id}.log")

    with open(log_path, "w", encoding="utf-8") as log_f:
        with contextlib.redirect_stdout(log_f), contextlib.redirect_stderr(log_f):
            try:
                seed = _set_seed(run_id)

                # 放在函数内部导入，便于把导入阶段的输出也写进 log
                from change_source_code.fenvsdan.methods import get_end_data
                from compare.eswa_compare.main_run import run
                from route_planning.get_cost_and_sa_data import new_nsga2

                # 1. TeCoR-UAV
                start_fga = time.perf_counter()
                res_end_list_fga = get_end_data()
                end_fga = time.perf_counter()

                # 2. NSGA-II-VRPD / ESWA
                start_eswa = time.perf_counter()
                eswa_res_end_list = run(ITERATIONS)
                end_eswa = time.perf_counter()

                # 3. NSGA-II
                start_nsga2 = time.perf_counter()
                res_end_nsga2 = new_nsga2.run(ITERATIONS)
                end_nsga2 = time.perf_counter()

                hega_cost = res_end_list_fga[1]["成本"]
                hega_sa_for_plot = [abs(num) for num in res_end_list_fga[1]["满意度"]]

                eswa_cost = eswa_res_end_list["成本"]
                eswa_sa_for_plot = [abs(num) for num in eswa_res_end_list["满意度"]]

                nsga2_cost = res_end_nsga2["成本"]
                nsga2_sa_for_plot = [abs(num) for num in res_end_nsga2["满意度"]]

                save_path = os.path.join(OUTPUT_DIR, f"compare-{run_id}.png")
                draw_compare_figure(
                    hega_cost=hega_cost,
                    hega_sa=hega_sa_for_plot,
                    eswa_cost=eswa_cost,
                    eswa_sa=eswa_sa_for_plot,
                    nsga2_cost=nsga2_cost,
                    nsga2_sa=nsga2_sa_for_plot,
                    nsga2_best_obj=res_end_nsga2["最优目标函数值"],
                    save_path=save_path,
                )

                # 保持你原始脚本中的 res_compare 字段结构
                res_compare = {
                    "tecor-uav": {
                        "best_sol": res_end_list_fga[1]["最优目标函数值"],
                        "object_func": res_end_list_fga[1]["最优解"],
                        "cost": res_end_list_fga[1]["成本"],
                        "sa": res_end_list_fga[1]["满意度"],
                        "route": res_end_list_fga[1]["路径"],
                        "time": res_end_list_fga[0].get("_times", end_fga - start_fga),
                    },
                    "eswa": {
                        "best_sol": eswa_res_end_list["最优解"],
                        "object_func": eswa_res_end_list["最优目标函数值"],
                        "cost": eswa_cost,
                        "sa": eswa_sa_for_plot,
                        "route": [],
                        "time": end_eswa - start_eswa,
                    },
                    "naga2": {
                        "best_sol": res_end_nsga2["最优目标函数值"],
                        "object_func": res_end_nsga2["最优解"],
                        "cost": res_end_nsga2["成本"],
                        "sa": res_end_nsga2["满意度"],
                        "route": res_end_nsga2["路径"],
                        "time": end_nsga2 - start_nsga2,
                    },
                }

                return {
                    "ok": True,
                    "run_id": run_id,
                    "seed": seed,
                    "figure": save_path,
                    "res_compare": _to_builtin(res_compare),
                }

            except Exception:
                traceback.print_exc()
                return {
                    "ok": False,
                    "run_id": run_id,
                    "log": log_path,
                    "error": traceback.format_exc(),
                }


def main() -> None:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)

    # Windows 下必须使用 spawn，并且入口必须放在 if __name__ == "__main__" 中。
    ctx = mp.get_context("spawn")

    results = []
    with ProcessPoolExecutor(max_workers=MAX_WORKERS, mp_context=ctx) as executor:
        futures = {
            executor.submit(run_one_compare, run_id): run_id
            for run_id in range(1, RUN_TIMES + 1)
        }

        for future in as_completed(futures):
            run_id = futures[future]
            try:
                result = future.result()
            except Exception:
                result = {
                    "ok": False,
                    "run_id": run_id,
                    "log": os.path.join(LOG_DIR, f"run{run_id}.log"),
                    "error": traceback.format_exc(),
                }
            results.append(result)

    results.sort(key=lambda x: x.get("run_id", 0))

    # 终端最终只输出 run1 到 run10 的 res_compare
    for result in results:
        run_id = result.get("run_id")
        if result.get("ok"):
            res_compare = result["res_compare"]
            print(
                f"run{run_id}："
                + json.dumps(res_compare, ensure_ascii=False, default=str)
            )
        else:
            # 正常情况下不会输出；如果某次失败，至少告诉你对应日志。
            print(f"run{run_id}：FAILED，log={result.get('log')}")


if __name__ == "__main__":
    mp.freeze_support()
    main()
