import json
import shutil
import subprocess
from pathlib import Path

CONFIG_PATH = Path("config.json")
LOG_PATH = Path("log.csv")
SAVE_DIR = Path("batch_logs")

SAVE_DIR.mkdir(exist_ok=True)

# 跑几轮
repeat_times = 5

# 7 组参数
# settings = [
#     {"timeout_sec": 10, "num_mahimahi": 30,  "requests_per_mahimahi": 20,  "loss_max": 0},
#     {"timeout_sec": 10, "num_mahimahi": 20,  "requests_per_mahimahi": 20,  "loss_max": 0},
#     {"timeout_sec": 10, "num_mahimahi": 10,  "requests_per_mahimahi": 20,  "loss_max": 0},
#     {"timeout_sec": 10, "num_mahimahi": 100, "requests_per_mahimahi": 100, "loss_max": 0},
#     {"timeout_sec": 10, "num_mahimahi": 50,  "requests_per_mahimahi": 30,  "loss_max": 0},
#     # {"timeout_sec": 6, "num_mahimahi": 5,   "requests_per_mahimahi": 20,  "loss_max": 0.05},
#     # {"timeout_sec": 5, "num_mahimahi": 1,   "requests_per_mahimahi": 20,  "loss_max": 0.05},
# ]

settings = [
    {"timeout_sec": 10, "num_mahimahi": 100,  "requests_per_mahimahi": 50,  "loss_max": 0},
    {"timeout_sec": 10, "num_mahimahi": 100,  "requests_per_mahimahi": 30,  "loss_max": 0},
    {"timeout_sec": 10, "num_mahimahi": 100,  "requests_per_mahimahi": 20,  "loss_max": 0},
    {"timeout_sec": 10, "num_mahimahi": 100,  "requests_per_mahimahi": 10,  "loss_max": 0},
    {"timeout_sec": 10, "num_mahimahi": 50,   "requests_per_mahimahi": 10,  "loss_max": 0},
    {"timeout_sec": 10, "num_mahimahi": 10,   "requests_per_mahimahi": 10,  "loss_max": 0},

]



total_runs = repeat_times * len(settings)
run_id = 0

for repeat_idx in range(1, repeat_times + 1):
    print("#" * 80)
    print(f"[Repeat {repeat_idx}/{repeat_times}] start")

    for setting_idx, params in enumerate(settings, start=1):
        run_id += 1

        timeout_sec = params["timeout_sec"]
        num_mahimahi = params["num_mahimahi"]
        requests_per_mahimahi = params["requests_per_mahimahi"]
        loss_max = params["loss_max"]

        print("=" * 80)
        print(
            f"[Run {run_id}/{total_runs}] "
            f"repeat={repeat_idx}, setting={setting_idx}, "
            f"timeout_sec={timeout_sec}, "
            f"num_mahimahi={num_mahimahi}, "
            f"requests_per_mahimahi={requests_per_mahimahi}, "
            f"loss_max={loss_max}"
        )

        # 读取原 config，避免覆盖其他字段
        with open(CONFIG_PATH, "r") as f:
            cfg = json.load(f)

        # 修改 config.json 中的参数
        cfg["timeout_sec"] = timeout_sec
        cfg["num_mahimahi"] = num_mahimahi
        cfg["requests_per_mahimahi"] = requests_per_mahimahi
        cfg["loss_max"] = loss_max

        # 可选：写入当前实验编号，方便 main.py 内部也能读取
        cfg["repeat_idx"] = repeat_idx
        cfg["setting_idx"] = setting_idx
        cfg["run_id"] = run_id

        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2)

        print(f"[Run {run_id}/{total_runs}] config.json updated")

        # 如果上一轮残留 log.csv，可以先删除，避免误保存旧文件
        if LOG_PATH.exists():
            LOG_PATH.unlink()

        # 执行 main.py
        ret = subprocess.run(["python3", "main.py"])

        print(
            f"[Run {run_id}/{total_runs}] "
            f"main.py finished, return code = {ret.returncode}"
        )

        # 保存当前目录下的 log.csv
        if LOG_PATH.exists():
            save_name = (
                f"log_"
                f"repeat{repeat_idx}_"
                f"setting{setting_idx}_"
                f"timeout{timeout_sec}_"
                f"mahimahi{num_mahimahi}_"
                f"req{requests_per_mahimahi}_"
                f"loss{loss_max}.csv"
            )

            save_path = SAVE_DIR / save_name
            shutil.copy2(LOG_PATH, save_path)

            print(f"[Run {run_id}/{total_runs}] log.csv saved to {save_path}")
        else:
            print(f"[Run {run_id}/{total_runs}] WARNING: log.csv not found")

        # 如果失败就停止，取消下面注释
        # if ret.returncode != 0:
        #     print(f"[Run {run_id}/{total_runs}] failed, stop.")
        #     raise SystemExit(ret.returncode)