#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import time
import signal
import sys
from collections import deque

TCP_METRICS_PATH = "/proc/tcp_metrics"
OUTPUT_PATH = "./metrics"
INTERVAL_SEC = 1.0
WINDOW_SEC = 10               # 滑动窗口大小（秒）
ROUND_DIGITS = 3              # 输出保留小数位（重传率/吞吐量/时延）

running = True

def handle_sigterm(signum, frame):
    global running
    running = False

signal.signal(signal.SIGINT, handle_sigterm)
signal.signal(signal.SIGTERM, handle_sigterm)

def safe_avg(values):
    return sum(values) / len(values) if values else 0.0

def read_tcp_metrics(path: str) -> dict:
    with open(path, "r") as f:
        text = f.read().strip()
    # 允许文件里带换行或前后空白
    return json.loads(text)

def format_json_no_spaces(obj: dict) -> str:
    # 按题意：无空格的紧凑 JSON
    return json.dumps(obj, separators=(',', ':'))

def main():
    # 三个指标的滑动窗口
    w_thpt = deque(maxlen=WINDOW_SEC)
    w_rtxr = deque(maxlen=WINDOW_SEC)
    w_delay = deque(maxlen=WINDOW_SEC)

    while running:
        t0 = time.time()
        try:
            data = read_tcp_metrics(TCP_METRICS_PATH)
            # 期望字段：send, avg_delay, retrans
            send = float(data.get("send", 0))
            retrans = float(data.get("retrans", 0))
            avg_delay = float(data.get("avg_delay", 0))

            # 计算吞吐量 Mb/s（按给定公式）
            throughput_mbps = (send - retrans) * 8.0 / 1000.0 / 1000.0
            if throughput_mbps < 0:
                # 极端情况下保护（例如统计抖动）
                throughput_mbps = 0.0

            # 计算重传率
            retrans_rate = (retrans / send) if send > 0 else 0.0
            if retrans_rate < 0:
                retrans_rate = 0.0

            # 更新滑动窗口
            w_thpt.append(throughput_mbps)
            w_rtxr.append(retrans_rate)
            w_delay.append(avg_delay)

            # 计算 10s 滑动平均
            out_obj = {
                "throughput": round(safe_avg(w_thpt), ROUND_DIGITS),
                "avg_delay": round(safe_avg(w_delay), ROUND_DIGITS),
                "retrans": round(safe_avg(w_rtxr), ROUND_DIGITS),  # 平均重传率
            }

            # 覆盖写入到 /proc/read_metrics
            try:
                with open(OUTPUT_PATH, "w") as f:
                    f.write(format_json_no_spaces(out_obj))
            except Exception as e:
                # 对 /proc 写失败时打印一次警告并继续运行
                print(f"[warn] write {OUTPUT_PATH} failed: {e}", file=sys.stderr)

        except json.JSONDecodeError as e:
            print(f"[warn] decode JSON from {TCP_METRICS_PATH} failed: {e}", file=sys.stderr)
        except FileNotFoundError:
            print(f"[error] {TCP_METRICS_PATH} not found", file=sys.stderr)
            time.sleep(INTERVAL_SEC)
            continue
        except PermissionError as e:
            print(f"[error] permission denied: {e}", file=sys.stderr)
        except Exception as e:
            print(f"[warn] unexpected error: {e}", file=sys.stderr)

        # 精准补足到 1s 采样周期
        elapsed = time.time() - t0
        sleep_left = INTERVAL_SEC - elapsed
        if sleep_left > 0:
            time.sleep(sleep_left)

if __name__ == "__main__":
    main()

