import json
import shutil
import subprocess
from pathlib import Path

CONFIG_PATH = Path("config.json")
LOG_PATH = Path("log.csv")
SAVE_DIR = Path("batch_logs")

SAVE_DIR.mkdir(exist_ok=True)

# =========================
# bbr-a 参数配置
# =========================

MODULE_NAME = "bbr_a"

PARAM_NAMES = [
    "init_cwnd_m",
    "high_gain_m",
    "pacing_gain_m",
    "drain_gain_m",
    "pacing_drain_m",
    "bbr_cwnd_min_target",
]

PARAM_PATHS = {
    name: f"/sys/module/{MODULE_NAME}/parameters/{name}"
    for name in PARAM_NAMES
}

# bbr-a 参数，对应 settings
bbr_a_params = [
    [12, 322, 278, 89, 130, 72],
    [11, 340, 285, 103, 186, 189],
    [12, 510, 294, 188, 151, 79],
    [6, 500, 300, 147, 204, 90],
    [4, 320, 279, 164, 144, 105],
    [22, 501, 300, 89, 225, 202],
    [25, 490, 278, 89, 189, 256],
]

# =========================
# 实验场景参数
# =========================

settings = [
    {"timeout_sec": 10, "num_mahimahi": 100, "requests_per_mahimahi": 100, "loss_max": 0},
    {"timeout_sec": 10, "num_mahimahi": 50,  "requests_per_mahimahi": 30,  "loss_max": 0},
    {"timeout_sec": 10, "num_mahimahi": 30, "requests_per_mahimahi": 20, "loss_max": 0.0},
    {"timeout_sec": 10, "num_mahimahi": 20, "requests_per_mahimahi": 20, "loss_max": 0.0},
    {"timeout_sec": 10, "num_mahimahi": 10, "requests_per_mahimahi": 20, "loss_max": 0.0},
    # {"timeout_sec": 10, "num_mahimahi": 5,  "requests_per_mahimahi": 20, "loss_max": 0.05},
    # {"timeout_sec": 10, "num_mahimahi": 1,  "requests_per_mahimahi": 20, "loss_max": 0.05},
]

# =========================
# 5 轮拥塞控制算法
# =========================

cca_list = [
    {
        "label": "bbr",
        "sysctl_name": "bbr",
        "module": "tcp_bbr",
        "need_params": False,
    },
    {
        "label": "cubic",
        "sysctl_name": "cubic",
        "module": "tcp_cubic",
        "need_params": False,
    },
    {
        "label": "vegas",
        "sysctl_name": "vegas",
        "module": "tcp_vegas",
        "need_params": False,
    },
    {
        "label": "reno",
        "sysctl_name": "reno",
        "module": None,
        "need_params": False,
    },
    {
        "label": "bbr-a",
        "sysctl_name": "bbr-a",
        "module": "bbr_a",
        "need_params": True,
    },
]


def run_cmd(cmd, check=True):
    print("[CMD]", " ".join(cmd))
    return subprocess.run(cmd, check=check)


def set_congestion_control(cca_name):
    run_cmd([
        "sudo",
        "sysctl",
        "-w",
        f"net.ipv4.tcp_congestion_control={cca_name}",
    ])

    ret = subprocess.run(
        ["cat", "/proc/sys/net/ipv4/tcp_congestion_control"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )

    current = ret.stdout.strip()
    print(f"[Info] current congestion control = {current}")

    if current != cca_name:
        raise RuntimeError(
            f"Failed to switch congestion control: expected {cca_name}, got {current}"
        )


def write_bbr_a_params(values):
    if len(values) != len(PARAM_NAMES):
        raise ValueError(
            f"bbr-a 参数数量错误：收到 {len(values)} 个，"
            f"但需要 {len(PARAM_NAMES)} 个"
        )

    print("[Info] write bbr-a parameters:")

    for name, value in zip(PARAM_NAMES, values):
        path = PARAM_PATHS[name]

        print(f"  {name} = {value}")

        cmd = [
            "sudo",
            "bash",
            "-c",
            f"printf '%s' '{int(value)}' > {path}",
        ]
        run_cmd(cmd)


def update_config(
    timeout_sec,
    num_mahimahi,
    requests_per_mahimahi,
    loss_max,
    cca_label,
    cca_sysctl_name,
    cca_round_idx,
    setting_idx,
    run_id,
):
    with open(CONFIG_PATH, "r") as f:
        cfg = json.load(f)

    # 修改 config.json 中的实验参数
    cfg["timeout_sec"] = timeout_sec
    cfg["num_mahimahi"] = num_mahimahi
    cfg["requests_per_mahimahi"] = requests_per_mahimahi
    cfg["loss_max"] = loss_max

    # 方便 main.py 内部记录当前实验信息
    cfg["cca_label"] = cca_label
    cfg["cca_sysctl_name"] = cca_sysctl_name
    cfg["cca_round_idx"] = cca_round_idx
    cfg["setting_idx"] = setting_idx
    cfg["run_id"] = run_id

    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)

    print(f"[Run {run_id}] config.json updated")


# =========================
# 主循环
# =========================

total_runs = len(cca_list) * len(settings)
run_id = 0

for cca_round_idx, cca in enumerate(cca_list, start=1):
    cca_label = cca["label"]
    cca_sysctl_name = cca["sysctl_name"]
    need_params = cca["need_params"]

    print("#" * 80)
    print(f"[CCA Round {cca_round_idx}/{len(cca_list)}] {cca_label}")

    # 1. 切换拥塞控制算法
    set_congestion_control(cca_sysctl_name)

    for setting_idx, params in enumerate(settings, start=1):
        run_id += 1

        timeout_sec = params["timeout_sec"]
        num_mahimahi = params["num_mahimahi"]
        requests_per_mahimahi = params["requests_per_mahimahi"]
        loss_max = params["loss_max"]

        print("=" * 80)
        print(
            f"[Run {run_id}/{total_runs}] "
            f"cca={cca_label}, "
            f"setting={setting_idx}, "
            f"timeout_sec={timeout_sec}, "
            f"num_mahimahi={num_mahimahi}, "
            f"requests_per_mahimahi={requests_per_mahimahi}, "
            f"loss_max={loss_max}"
        )

        # 2. 如果是 bbr-a，则写入对应参数
        if need_params:
            if setting_idx > len(bbr_a_params):
                raise ValueError(
                    f"bbr_a_params 数量不足：setting_idx={setting_idx}, "
                    f"但只有 {len(bbr_a_params)} 组 bbr-a 参数"
                )

            current_bbr_a_params = bbr_a_params[setting_idx - 1]
            write_bbr_a_params(current_bbr_a_params)

        # 3. 修改 config.json
        update_config(
            timeout_sec=timeout_sec,
            num_mahimahi=num_mahimahi,
            requests_per_mahimahi=requests_per_mahimahi,
            loss_max=loss_max,
            cca_label=cca_label,
            cca_sysctl_name=cca_sysctl_name,
            cca_round_idx=cca_round_idx,
            setting_idx=setting_idx,
            run_id=run_id,
        )

        # 4. 删除上一轮残留 log.csv
        if LOG_PATH.exists():
            LOG_PATH.unlink()

        # 5. 执行 main.py
        ret = subprocess.run(["python3", "main.py"])

        print(
            f"[Run {run_id}/{total_runs}] "
            f"main.py finished, return code = {ret.returncode}"
        )

        # 6. 保存 log.csv
        if LOG_PATH.exists():
            save_name = (
                f"log_"
                f"{cca_label}_"
                f"round{cca_round_idx}_"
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

        # 如果失败就停止，可以取消下面注释
        # if ret.returncode != 0:
        #     print(f"[Run {run_id}/{total_runs}] failed, stop.")
        #     raise SystemExit(ret.returncode)

print("#" * 80)
print("[Done] all experiments finished")