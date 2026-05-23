#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
汇总 run_exp.py 生成的 CSV。

统计指标：
1. 请求成功率
2. 单流吞吐量
3. 实验整体吞吐量
4. TTFB 延迟
5. 流完成时间 FCT
6. Mahimahi 下行丢包率
"""

import argparse
import csv
import statistics


def to_float(x, default=0.0):
    try:
        if x is None or x == "":
            return default
        return float(x)
    except Exception:
        return default


def to_int(x, default=0):
    try:
        if x is None or x == "":
            return default
        return int(float(x))
    except Exception:
        return default


def percentile(xs, p):
    if not xs:
        return 0.0

    xs = sorted(xs)
    k = (len(xs) - 1) * p / 100.0

    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)

    frac = k - lo

    return xs[lo] * (1 - frac) + xs[hi] * frac


def mean(xs):
    return statistics.mean(xs) if xs else 0.0


def summarize(csv_file):
    rows = []

    with open(csv_file, newline="") as f:
        for r in csv.DictReader(f):
            rows.append(r)

    if not rows:
        print("empty csv")
        return

    ok = [
        r for r in rows
        if str(r.get("http_code")) == "200"
        and to_int(r.get("timed_out")) == 0
    ]

    failed = [r for r in rows if r not in ok]

    # =========================
    # 延迟指标
    # =========================

    ttfb = [
        to_float(r.get("time_starttransfer"))
        for r in ok
        if to_float(r.get("time_starttransfer")) > 0
    ]

    fct = [
        to_float(r.get("time_total"))
        for r in ok
        if to_float(r.get("time_total")) > 0
    ]

    connect_time = [
        to_float(r.get("time_connect"))
        for r in ok
        if to_float(r.get("time_connect")) > 0
    ]

    # =========================
    # 吞吐量指标
    # =========================
    # curl 的 speed_download 单位是 bytes/s
    # 转成 Mbps：bytes/s * 8 / 1e6

    per_flow_goodput_mbps = [
        to_float(r.get("speed_download")) * 8.0 / 1e6
        for r in ok
        if to_float(r.get("speed_download")) > 0
    ]

    downloaded_bytes = [
        to_float(r.get("size_download"))
        for r in ok
        if to_float(r.get("size_download")) > 0
    ]

    requested_bytes = [
        to_float(r.get("request_size_bytes"))
        for r in ok
        if to_float(r.get("request_size_bytes")) > 0
    ]

    start_times = [
        to_float(r.get("start_wall"))
        for r in ok
        if to_float(r.get("start_wall")) > 0
    ]

    end_times = [
        to_float(r.get("end_wall"))
        for r in ok
        if to_float(r.get("end_wall")) > 0
    ]

    if start_times and end_times and max(end_times) > min(start_times):
        experiment_duration_s = max(end_times) - min(start_times)
    else:
        experiment_duration_s = 0.0

    total_downloaded_bytes = sum(downloaded_bytes)

    if experiment_duration_s > 0:
        aggregate_goodput_mbps = total_downloaded_bytes * 8.0 / experiment_duration_s / 1e6
    else:
        aggregate_goodput_mbps = 0.0

    # =========================
    # Mahimahi 丢包指标
    # =========================

    down_deliver_bytes = sum(to_float(r.get("down_deliver_bytes")) for r in rows)
    down_drop_bytes = sum(to_float(r.get("down_drop_bytes")) for r in rows)
    down_drop_packets = sum(to_float(r.get("down_drop_packets")) for r in rows)

    if down_deliver_bytes + down_drop_bytes > 0:
        down_drop_ratio = down_drop_bytes / (down_deliver_bytes + down_drop_bytes)
    else:
        down_drop_ratio = 0.0

    up_deliver_bytes = sum(to_float(r.get("up_deliver_bytes")) for r in rows)
    up_drop_bytes = sum(to_float(r.get("up_drop_bytes")) for r in rows)

    if up_deliver_bytes + up_drop_bytes > 0:
        up_drop_ratio = up_drop_bytes / (up_deliver_bytes + up_drop_bytes)
    else:
        up_drop_ratio = 0.0

    # =========================
    # 随机网络条件统计
    # =========================

    bw_kbps = [
        to_float(r.get("downlink_capacity_kbps"))
        for r in rows
        if to_float(r.get("downlink_capacity_kbps")) > 0
    ]

    delay_ms = [
        to_float(r.get("one_way_delay_ms"))
        for r in rows
        if to_float(r.get("one_way_delay_ms")) >= 0
    ]

    queue_pkts = [
        to_float(r.get("queue_pkts"))
        for r in rows
        if to_float(r.get("queue_pkts")) > 0
    ]

    # =========================
    # 输出结果
    # =========================

    print("========== Basic ==========")
    print(f"csv_file: {csv_file}")
    print(f"total_flows: {len(rows)}")
    print(f"success_flows: {len(ok)}")
    print(f"failed_flows: {len(failed)}")
    print(f"success_ratio: {len(ok) / len(rows):.6f}")
    print(f"experiment_duration_s: {experiment_duration_s:.6f}")

    print()
    print("========== Request Size ==========")
    print(f"total_requested_bytes_ok: {sum(requested_bytes):.0f}")
    print(f"total_downloaded_bytes_ok: {total_downloaded_bytes:.0f}")
    print(f"mean_request_size_bytes: {mean(requested_bytes):.2f}")
    print(f"p50_request_size_bytes: {percentile(requested_bytes, 50):.2f}")
    print(f"p95_request_size_bytes: {percentile(requested_bytes, 95):.2f}")
    print(f"p99_request_size_bytes: {percentile(requested_bytes, 99):.2f}")

    print()
    print("========== Throughput / Goodput ==========")
    print(f"aggregate_goodput_mbps: {aggregate_goodput_mbps:.6f}")
    print(f"mean_goodput_mbps_per_flow: {mean(per_flow_goodput_mbps):.6f}")
    print(f"p50_goodput_mbps_per_flow: {percentile(per_flow_goodput_mbps, 50):.6f}")
    print(f"p95_goodput_mbps_per_flow: {percentile(per_flow_goodput_mbps, 95):.6f}")
    print(f"p99_goodput_mbps_per_flow: {percentile(per_flow_goodput_mbps, 99):.6f}")

    print()
    print("========== Latency ==========")
    print("TTFB = time_starttransfer, FCT = time_total")
    print(f"mean_ttfb_s: {mean(ttfb):.6f}")
    print(f"p50_ttfb_s: {percentile(ttfb, 50):.6f}")
    print(f"p95_ttfb_s: {percentile(ttfb, 95):.6f}")
    print(f"p99_ttfb_s: {percentile(ttfb, 99):.6f}")

    print(f"mean_fct_s: {mean(fct):.6f}")
    print(f"p50_fct_s: {percentile(fct, 50):.6f}")
    print(f"p95_fct_s: {percentile(fct, 95):.6f}")
    print(f"p99_fct_s: {percentile(fct, 99):.6f}")

    print(f"mean_connect_time_s: {mean(connect_time):.6f}")
    print(f"p95_connect_time_s: {percentile(connect_time, 95):.6f}")

    print()
    print("========== Mahimahi Drop ==========")
    print(f"down_deliver_bytes: {down_deliver_bytes:.0f}")
    print(f"down_drop_bytes: {down_drop_bytes:.0f}")
    print(f"down_drop_packets: {down_drop_packets:.0f}")
    print(f"down_drop_ratio: {down_drop_ratio:.8f}")

    print(f"up_deliver_bytes: {up_deliver_bytes:.0f}")
    print(f"up_drop_bytes: {up_drop_bytes:.0f}")
    print(f"up_drop_ratio: {up_drop_ratio:.8f}")

    print()
    print("========== Network Condition ==========")
    print(f"mean_downlink_capacity_kbps: {mean(bw_kbps):.2f}")
    print(f"p50_downlink_capacity_kbps: {percentile(bw_kbps, 50):.2f}")
    print(f"p95_downlink_capacity_kbps: {percentile(bw_kbps, 95):.2f}")

    print(f"mean_one_way_delay_ms: {mean(delay_ms):.2f}")
    print(f"p50_one_way_delay_ms: {percentile(delay_ms, 50):.2f}")
    print(f"p95_one_way_delay_ms: {percentile(delay_ms, 95):.2f}")

    print(f"mean_queue_pkts: {mean(queue_pkts):.2f}")
    print(f"p50_queue_pkts: {percentile(queue_pkts, 50):.2f}")
    print(f"p95_queue_pkts: {percentile(queue_pkts, 95):.2f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("csv_file")
    args = parser.parse_args()

    summarize(args.csv_file)


if __name__ == "__main__":
    main()