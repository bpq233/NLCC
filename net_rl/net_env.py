import gym
from gym import spaces
from gym.utils import seeding
from gym.envs.registration import register
import numpy as np
import ast
import heapq
import time
import random
import json
import socket
import os
import sys
import inspect
import threading
import math
import subprocess
from datetime import datetime
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from utils.simple_arg_parse import arg_or_default
from utils import sender_obs
from utils import running_stats


# Rates should be in mbps
MIN_RATIO = 1.0
MAX_RATIO = 1.5
cur = arg_or_default("--run-len", default=10)
read_file = arg_or_default("--data-file", default="/proc/tcp_metrics")
log_file = arg_or_default("--log-file", default="./log.csv")
dev = arg_or_default("--dev", default="enp97s0f1")


DELTA_SCALE = 0.25
RESET_INTERVAL = 1

def scale_to_range(current_value, min_value, max_value):
    """
    将当前值线性缩放到 [-1, 1] 区间，超出范围的值会被截断。
    
    参数:
        current_value: 待缩放的数值
        min_value: 最小值（对应输出-1）
        max_value: 最大值（对应输出1）
    
    返回:
        缩放后的值，范围在 [-1, 1] 之间

    """
    
    # 将当前值限制在 [min_value, max_value] 范围内
    clamped_value = max(min(current_value, max_value), min_value)
    
    # 线性缩放公式
    normalized = 2.0 * (clamped_value - min_value) / (max_value - min_value) - 1.0
    return normalized


import subprocess
import re
import shlex
import time
REMOTE_HOST = "10.102.34.150"
REMOTE_WORKDIR = "/home/bpq/pro/mahipro"
REMOTE_TIMEOUT = 7200

def _parse_metric(text, names, default=None):
    """
    从 summarize_dual_mahimahi.py 的输出中解析指标。
    """
    if isinstance(names, str):
        names = [names]

    for name in names:
        pattern = rf"^{re.escape(name)}:\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*$"
        m = re.search(pattern, text, flags=re.MULTILINE)
        if m:
            return float(m.group(1))

    return default


def run_iperf1():
    """
    远程 SSH 到 10.102.34.150，运行双层 Mahimahi 实验。

    返回：
        throughput:
            使用 return_bottleneck_throughput_mbps

        loss_rate:
            使用 return_loss_rate，范围 0~1

        delay_p95_ms:
            为了兼容原 evaluate，这里放 return_queue_delay_ms
    """
    with open("config.json", "r") as f:
        cfg = json.load(f)
    timeout_sec = int(cfg["timeout_sec"])
    num_mahimahi = int(cfg["num_mahimahi"])
    requests_per_mahimahi = int(cfg["requests_per_mahimahi"])
    loss_max = int(cfg["loss_max"])

    inner_cmd = fr"""
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY all_proxy ALL_PROXY
timeout --kill-after=1s {timeout_sec}s python3 run_exp.py \
  --server-host 10.102.0.228 \
  --server-port 8060 \
  --num-mahimahi {num_mahimahi} \
  --flows-per-mahimahi 10 \
  --requests-per-mahimahi {requests_per_mahimahi} \
  --bandwidth-dist loguniform \
  --bandwidth-min-kbps 5000 \
  --bandwidth-max-kbps 30000 \
  --bandwidth-step-kbps 1000 \
  --delay-dist uniform \
  --delay-min-ms 10 \
  --delay-max-ms 100 \
  --delay-step-ms 5 \
  --loss-dist uniform \
  --loss-min-rate 0 \
  --loss-max-rate {loss_max} \
  --loss-step-rate 0.005 \
  --loss-direction downlink \
  --queue-pkts 100 \
  --size-file /home/bpq/data/trace_stats_all_no_mkl/request_sizes_bytes.txt \
  --connect-timeout 5 \
  --max-time 10 \
  --curl-retries 1 \
  --seed 1 \
  --out results/inner/test.csv || true
"""

    remote_cmd = f"""
set +e
cd {shlex.quote(REMOTE_WORKDIR)}

rm -rf results
mkdir -p results/outer/mm_logs results/inner/mm_logs generated_mm_traces

mm-delay 10 \\
mm-link \\
  --uplink-log=results/outer/mm_logs/shared.up.log \\
  --downlink-log=results/outer/mm_logs/shared.down.log \\
  --uplink-queue=droptail \\
  --uplink-queue-args=packets=300 \\
  --downlink-queue=droptail \\
  --downlink-queue-args=packets=300 \\
  generated_mm_traces/shared.up \\
  generated_mm_traces/shared.down \\
  -- bash -lc {shlex.quote(inner_cmd)}


python3 summarize_dual_mahimahi.py \\
  --csv results/inner/test.csv \\
  --inner-log-dir results/inner/mm_logs \\
  --outer-log results/outer/mm_logs/shared.down.log

"""

    ssh_cmd = [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        REMOTE_HOST,
        "bash -lc " + shlex.quote(remote_cmd),
    ]

    time.sleep(3)

    print("[Remote] start dual-layer Mahimahi experiment on", REMOTE_HOST)
    start = time.time()
     
    try:
        p = subprocess.run(
            ssh_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=REMOTE_TIMEOUT,
        )
    except subprocess.TimeoutExpired as e:
        output = e.stdout or ""
        print("[Error] remote experiment timeout")
        print(output[-5000:])

        return {
            "throughput": 0.0,
            "loss_rate": 1.0,
            "delay_p95_ms": 1e9,
            "mean_queue_delay_ms": 1e9,
            "raw_output": output,
        }

    elapsed = time.time() - start

    
    output = p.stdout or ""

    print(f"[Remote] finished, elapsed={elapsed:.2f}s, returncode={p.returncode}")

    if p.returncode != 0:
        print("[Error] remote command failed")
        print(output[-5000:])

        return {
            "throughput": 0.0,
            "loss_rate": 1.0,
            "delay_p95_ms": 1e9,
            "mean_queue_delay_ms": 1e9,
            "raw_output": output,
        }

    bottleneck_throughput = _parse_metric(
        output,
        ["return_bottleneck_throughput_mbps"],
        default=0.0,
    )

    aggregate_goodput_mbps_by_walltime = _parse_metric(
        output,
        ["aggregate_goodput_mbps_by_walltime"],
        default=0.0,
    )
    

    queue_delay_ms = _parse_metric(
        output,
        ["return_queue_delay_ms"],
        default=1e9,
    )

    loss_rate = _parse_metric(
        output,
        ["return_loss_rate"],
        default=1.0,
    )

    # 可选：同时解析一些分层指标，方便打印调试
    avg_request_throughput = _parse_metric(
        output,
        ["return_avg_request_throughput_mbps", "mean_per_request_goodput_mbps"],
        default=0.0,
    )

    inner_queue_delay = _parse_metric(
        output,
        ["inner_mean_queue_delay_ms"],
        default=0.0,
    )

    outer_queue_delay = _parse_metric(
        output,
        ["outer_mean_queue_delay_ms"],
        default=0.0,
    )

    inner_loss = _parse_metric(
        output,
        ["inner_overflow_drop_ratio"],
        default=0.0,
    )

    outer_loss = _parse_metric(
        output,
        ["outer_overflow_drop_ratio"],
        default=0.0,
    )


    print(f"[Metric] th={bottleneck_throughput:.6f} Mbps")
    print(f"[Metric] aggregate_goodput_mbps_by_walltime={aggregate_goodput_mbps_by_walltime:.6f} Mbps")
    print(f"[Metric] bottleneck_throughput={bottleneck_throughput:.6f} Mbps")
    print(f"[Metric] avg_request_throughput={avg_request_throughput:.6f} Mbps")
    print(f"[Metric] queue_delay_ms={queue_delay_ms:.6f} ms")
    print(f"[Metric] loss_rate={loss_rate:.8f}")

    print(f"[Metric] inner_queue_delay={inner_queue_delay:.6f} ms")
    print(f"[Metric] outer_queue_delay={outer_queue_delay:.6f} ms")
    print(f"[Metric] inner_loss={inner_loss:.8f}")
    print(f"[Metric] outer_loss={outer_loss:.8f}")

    return {
        # 这里按你的要求，throughput 使用瓶颈链路吞吐量
        "throughput": bottleneck_throughput,

        # 这里是双层估计溢出丢包率，范围 0~1
        "loss_rate": loss_rate,

        # 为兼容旧 evaluate，这里放总平均排队延迟
        "delay_p95_ms": queue_delay_ms,

        "mean_queue_delay_ms": queue_delay_ms,
        "bottleneck_throughput": bottleneck_throughput,
        "avg_request_throughput": avg_request_throughput,
        "inner_queue_delay_ms": inner_queue_delay,
        "outer_queue_delay_ms": outer_queue_delay,
        "inner_loss_rate": inner_loss,
        "outer_loss_rate": outer_loss,
        "raw_output": output,
    }

class NetworkEnv(gym.Env):
    def __init__(self, history_len=arg_or_default("--history-len", default=10)):
        self.viewer = None
        self.rand = None
        
        self.running_stats = running_stats.RunningStats(6)
        self.history_len = history_len
        self.history = sender_obs.SenderHistory(history_len)

        self.build_bw = arg_or_default("--build-bw", default=100)
        self.rate = self.build_bw
        
        single_obs_min_vec = sender_obs.get_min_obs_vector()
        single_obs_max_vec = sender_obs.get_max_obs_vector()
        self.observation_space = spaces.Box(np.tile(single_obs_min_vec, self.history_len),
                                            np.tile(single_obs_max_vec, self.history_len),
                                            dtype=np.float32)
        self.action_space = spaces.Box(np.array([-1]), np.array([1]), dtype=np.float32)

        self.steps_taken = 0
        self.reward_ewma = 0.0

        self.dev = dev
        self.is_set = False

        self.pre_send = 0
        self.pre_th = 0
        self.pre_retrans = 0
        self.pre_delay = 0

        self.min_send = 1e9
        self.min_th = 1e9
        self.min_retrans = 1e9
        self.min_delay = 1e9
        self.thc = 0
        self.nc = 0

        file_path = log_file
        if os.path.exists(file_path):  # 检查文件是否存在
            os.remove(file_path)       # 删除文件
            print(f"文件 {file_path} 存在，已删除")

        with open(read_file, 'r') as f:
            data = json.load(f)
            

    def apply_action(self, action):
        delta = action * DELTA_SCALE
        if delta >= 0.0:
            self.set_rate(self.rate * (1.0 + delta))
        else:
            self.set_rate(self.rate / (1.0 - delta))
        #command = f"sudo tc qdisc change dev {self.dev} root handle 1:0 netem rate 1000Mbit limit 1000000"
        # command = f"sudo tc class change dev {self.dev} parent 1:1 classid 1:10 htb rate {self.rate}Mbit ceil {self.rate}Mbit"
        # subprocess.run(command, shell=True)

        if self.is_set:
            command = f"sudo tc qdisc change dev {self.dev} root handle 1:0 netem delay 0ms rate {self.rate}Mbit limit 10000000 loss 0%"
            subprocess.run(command, shell=True)
        elif self.dev:
            command = f"sudo tc qdisc add dev {self.dev} root handle 1:0 netem delay 0ms rate {self.rate}Mbit limit 10000000 loss 0%"
            subprocess.run(command, shell=True)
            self.is_set = True
        
        
        
    def set_rate(self, new_rate):
        self.rate = new_rate
        if self.rate > self.build_bw * MAX_RATIO: 
            self.rate = self.build_bw * MAX_RATIO
        if self.rate < self.build_bw * MIN_RATIO:
            self.rate = self.build_bw * MIN_RATIO

    def seed(self, seed=None):
        self.rand, seed = seeding.np_random(seed)
        return [seed]

    def step(self, action):
        self.apply_action(action[0])

        while True:
            data = 0
            with open(read_file, 'r') as f:
                data = json.load(f)
            # time.sleep(cur)
            rr = run_iperf1()
            with open(read_file, 'r') as f:
                data = json.load(f)

            send = (data['send'] ) / 10 / 1000 / 1000 * 8
            avg_delay = data['avg_delay']
            retrans = (data['retrans']) / (data['send']) if (data['send'] ) != 0 else 0
            th = ((data['send']) - (data['retrans'])) / 10 / 1000 / 1000  * 8
            rth = th

            # if send < 15:
            #     continue

            th_ratio = th / self.pre_th if self.pre_th != 0 else 1 
            delay_ratio = avg_delay / self.pre_delay if self.pre_delay != 0 else 1
            retrans_ratio = (retrans + 1e-6) / (self.pre_retrans + 1e-6)
            send_ratio = send / self.pre_send if self.pre_send != 0 else 1 

            
            self.min_send = min(self.min_send, send)
            self.min_th = min(self.min_th, th)
            self.min_delay = min(self.min_delay, avg_delay)
            self.min_retrans = min(self.min_retrans, retrans)

            
            bit_rate = self.rate
            bit_ratio = bit_rate / self.build_bw

            p1 = avg_delay / (self.min_delay + 1e-6) 
            p2 = avg_delay / (self.pre_delay + 1e-6) 
            p3 = th / (send + 1e-6)
            p4 = retrans 
            p5 = bit_rate / self.build_bw 
            p6 = action[0]

            self.pre_send = send
            self.pre_th = th
            self.pre_delay = avg_delay
            self.pre_retrans = retrans

            self.thc = self.thc * (self.nc / (self.nc + 1)) + th / (self.nc + 1)
            th = th / self.thc * 100
            self.nc = self.nc + 1


            reward = (th * (1 - 2.0 * retrans) - self.build_bw * 0.8)
            self.running_stats.update([p1, p2, p3, p4, p5, reward])
            normalized_values = self.running_stats.normalize([p1, p2, p3, p4, p5, reward])
            reward = normalized_values[5]
            #reward = scale_to_range(reward, 0 - self.build_bw * 0.0, self.build_bw - self.build_bw * 0.8)
            self.reward_ewma *= 0.99
            self.reward_ewma += 0.01 * reward


            # print("Reward: %0.2f, Ewma Reward: %0.2f" % (reward, self.reward_ewma))
            with open(log_file, 'a') as file:
                print(
                    f"{self.reward_ewma:.2f}, {reward:.2f}, {normalized_values[5]:.2f}, {self.rate:.2f}, "
                    f"{send:.2f}, {th :.2f}, {retrans * 100:.2f}, {avg_delay:.2f}, {rth:.2f}, {rr['loss_rate'] * 100:.4f}, {rr['delay_p95_ms']:.2f}, "
                    f"{rr['inner_loss_rate']:.6f}, {rr['outer_loss_rate'] :.6f}, {rr['inner_queue_delay_ms']:.2f}, {rr['outer_queue_delay_ms']:.2f}", 
                    file=file
                )
            # self.history.step(sender_obs.SenderMonitorInterval(
            #     p1=normalized_values[0],
            #     p2=normalized_values[1],
            #     p3=normalized_values[2],
            #     p4=normalized_values[3],
            #     p5=normalized_values[4]
            # ))
            self.history.step(sender_obs.SenderMonitorInterval(
                p1=p1,
                p2=p2,
                p3=p3,
                p4=p4,
                p5=p5,
                p6=p6
            ))

            self.steps_taken += 1
            done = (self.steps_taken >= RESET_INTERVAL)
            # print(self.history.as_array())
            return self.history.as_array(), reward, done, {}

    def reset(self):
        self.steps_taken = 0
        return self.history.as_array()

    def render(self, mode='human'):
        pass

    def close(self):
        if self.viewer:
            self.viewer.close()
            self.viewer = None

register(id='Network-v0', entry_point='net_env:NetworkEnv')