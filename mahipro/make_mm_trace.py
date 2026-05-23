#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
生成 Mahimahi mm-link trace。

单位：Kbps

Mahimahi trace 语义：
    每一行是一个 packet delivery opportunity 的时间戳，单位 ms。

换算：
    1 ms 一个发送机会
    = 1500 * 8 bit / 1 ms
    = 12 Mbps
    = 12000 Kbps
"""

import argparse
from pathlib import Path


KBPS_PER_OPPORTUNITY_PER_MS = 12000.0


def write_constant_rate_trace(path: str, kbps: float, duration_ms: int = 10000):
    if kbps <= 0:
        raise ValueError("kbps must be > 0")

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    opportunities_per_ms = kbps / KBPS_PER_OPPORTUNITY_PER_MS

    acc = 0.0

    with p.open("w") as f:
        for t in range(duration_ms):
            acc += opportunities_per_ms
            n = int(acc)
            acc -= n

            for _ in range(n):
                f.write(f"{t}\n")

    if p.stat().st_size == 0:
        with p.open("w") as f:
            f.write("0\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output")
    parser.add_argument("--kbps", type=float, required=True)
    parser.add_argument("--duration-ms", type=int, default=10000)
    args = parser.parse_args()

    write_constant_rate_trace(args.output, args.kbps, args.duration_ms)


if __name__ == "__main__":
    main()