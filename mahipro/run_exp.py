#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
运行多流 Mahimahi 实验。

新设计：
1. 不是每条流一个 Mahimahi；
2. 而是每个 Mahimahi 里面启动多条 curl 流；
3. 可以控制最多同时存在多少个 Mahimahi；
4. 可以控制全局最多并发多少条流；
5. 每个 Mahimahi 有一组随机网络参数：
   - 下行带宽 Kbps
   - 一程延迟 ms
   - 瓶颈队列 packets
6. 每条 curl 流有自己的随机请求大小；
7. 支持不输出 mm_log；
8. 支持不输出 CSV。

运行前先启动服务端：

    python3 server.py --host 0.0.0.0 --port 8060 --threads 1024 --backlog 8192 --quiet

示例：

    python3 run_exp.py \
      --server-port 8060 \
      --total-requests 10000 \
      --max-concurrency 1000 \
      --max-mahimahi 50 \
      --flows-per-mm-min 5 \
      --flows-per-mm-max 30 \
      --mm-launch-concurrency 2 \
      --bw-min 5000 \
      --bw-max 100000 \
      --bw-step-kbps 1000 \
      --delay-min 5 \
      --delay-max 100 \
      --queue-min 100 \
      --queue-max 1000 \
      --size-min 10240 \
      --size-max 10485760 \
      --size-dist loguniform \
      --connect-timeout 60 \
      --max-time 1800 \
      --start-jitter-ms 10000 \
      --inner-start-jitter-ms 1000 \
      --out results/test.csv
"""

import argparse
import asyncio
import csv
import json
import math
import os
import random
import shlex
import time
from pathlib import Path
from typing import Dict, Tuple, List

from make_mm_trace import write_constant_rate_trace


CURL_FORMAT = (
    '{"http_code":%{http_code},'
    '"time_namelookup":%{time_namelookup},'
    '"time_connect":%{time_connect},'
    '"time_starttransfer":%{time_starttransfer},'
    '"time_total":%{time_total},'
    '"size_download":%{size_download},'
    '"speed_download":%{speed_download},'
    '"remote_ip":"%{remote_ip}"}\\n'
)


def sample_request_size(args, rng: random.Random) -> int:
    if args.size_min <= 0 or args.size_max <= 0:
        raise ValueError("request size must be positive")

    if args.size_min > args.size_max:
        raise ValueError("--size-min must be <= --size-max")

    if args.size_dist == "uniform":
        return rng.randint(args.size_min, args.size_max)

    if args.size_dist == "loguniform":
        log_min = math.log(args.size_min)
        log_max = math.log(args.size_max)
        return max(1, int(math.exp(rng.uniform(log_min, log_max))))

    raise ValueError(f"unknown size distribution: {args.size_dist}")


def empty_mm_stat() -> Dict[str, int]:
    return {
        "arrive_bytes": 0,
        "deliver_bytes": 0,
        "drop_packets": 0,
        "drop_bytes": 0,
        "unused_opportunities": 0,
    }


def parse_mm_log(path: str) -> Dict[str, int]:
    stat = empty_mm_stat()

    if not path or not os.path.exists(path):
        return stat

    with open(path, "r", errors="ignore") as f:
        for line in f:
            if not line or line.startswith("#"):
                continue

            parts = line.split()

            if len(parts) < 3:
                continue

            mark = parts[1]

            if mark == "+":
                stat["arrive_bytes"] += int(parts[2])
            elif mark == "-":
                stat["deliver_bytes"] += int(parts[2])
            elif mark == "d" and len(parts) >= 4:
                stat["drop_packets"] += int(parts[2])
                stat["drop_bytes"] += int(parts[3])
            elif mark == "#":
                stat["unused_opportunities"] += 1

    return stat


class TraceCache:
    """
    缓存 Mahimahi trace。

    输入单位：Kbps。
    """

    def __init__(
        self,
        trace_dir: str,
        duration_ms: int,
        uplink_ratio: float,
        bw_step_kbps: int,
    ):
        self.trace_dir = Path(trace_dir)
        self.duration_ms = duration_ms
        self.uplink_ratio = uplink_ratio
        self.bw_step_kbps = bw_step_kbps
        self.cache = {}

    def quantize(self, kbps: float) -> float:
        step = self.bw_step_kbps
        return max(1.0, round(float(kbps) / step) * step)

    def get(self, downlink_kbps: float) -> Tuple[str, str, float, float]:
        down_kbps = self.quantize(downlink_kbps)
        up_kbps = self.quantize(max(1.0, down_kbps * self.uplink_ratio))

        key = (up_kbps, down_kbps)

        if key in self.cache:
            return self.cache[key]

        self.trace_dir.mkdir(parents=True, exist_ok=True)

        up = self.trace_dir / f"{up_kbps:.0f}Kbps.up"
        down = self.trace_dir / f"{down_kbps:.0f}Kbps.down"

        if not up.exists():
            write_constant_rate_trace(str(up), up_kbps, self.duration_ms)

        if not down.exists():
            write_constant_rate_trace(str(down), down_kbps, self.duration_ms)

        self.cache[key] = (
            str(up.resolve()),
            str(down.resolve()),
            up_kbps,
            down_kbps,
        )

        return self.cache[key]


async def acquire_n(sem: asyncio.Semaphore, n: int):
    for _ in range(n):
        await sem.acquire()


def release_n(sem: asyncio.Semaphore, n: int):
    for _ in range(n):
        sem.release()


def build_group_bash_script(args, group_id: int, flow_specs: List[Dict]) -> str:
    """
    在一个 Mahimahi 里启动多条 curl。

    flow_specs:
        [
          {"flow_id": 1, "request_size": 12345, "start_sleep": 0.123},
          ...
        ]
    """

    curl_fmt = shlex.quote(CURL_FORMAT)
    server_host_override = shlex.quote(args.server_host)

    lines = []

    lines.append("set +e")
    lines.append("TMPDIR=$(mktemp -d)")
    lines.append("PIDS=''")
    lines.append(f"HOST_OVERRIDE={server_host_override}")

    lines.append('if [ -n "$HOST_OVERRIDE" ]; then')
    lines.append('  HOST="$HOST_OVERRIDE"')
    lines.append("else")
    lines.append('  HOST="${MAHIMAHI_BASE:-}"')
    lines.append('  if [ -z "$HOST" ]; then')
    lines.append("    HOST=$(ip route | awk '/default/ {print $3; exit}')")
    lines.append("  fi")
    lines.append("fi")

    lines.append("unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY all_proxy ALL_PROXY")
    lines.append(f'echo "group={group_id} HOST=$HOST flows={len(flow_specs)}" >&2')

    for spec in flow_specs:
        fid = spec["flow_id"]
        size = spec["request_size"]
        sleep_s = spec["start_sleep"]

        lines.append("(")
        lines.append(f"  sleep {sleep_s:.6f}")
        lines.append(f'  URL="http://$HOST:{args.server_port}/obj?size={size}&flow={fid}"')
        lines.append(f'  echo "group={group_id} flow={fid} URL=$URL" >&2')
        lines.append(f'  OUT="$TMPDIR/out_{fid}.json"')
        lines.append(f'  ERR="$TMPDIR/err_{fid}.txt"')
        lines.append(f'  RCFILE="$TMPDIR/rc_{fid}.txt"')
        lines.append("  RC=0")
        lines.append(f"  for ATTEMPT in $(seq 1 {args.curl_retries}); do")
        lines.append(f'    echo "group={group_id} flow={fid} attempt=$ATTEMPT" >&2')
        lines.append(
            '    curl --noproxy "*" -x "" -sS --http1.1 '
            '-H "Connection: close" -o /dev/null '
            f"--connect-timeout {args.connect_timeout} "
            f"--max-time {args.max_time} "
            f"-w {curl_fmt} "
            '"$URL" > "$OUT" 2>> "$ERR"'
        )
        lines.append("    RC=$?")
        lines.append('    if [ "$RC" -eq 0 ]; then')
        lines.append("      break")
        lines.append("    fi")
        lines.append(f"    sleep {args.retry_sleep}")
        lines.append("  done")
        lines.append('  echo "$RC" > "$RCFILE"')
        lines.append('  exit "$RC"')
        lines.append(") &")
        lines.append('PIDS="$PIDS $!"')

    lines.append("FAIL=0")
    lines.append("for P in $PIDS; do")
    lines.append('  wait "$P" || FAIL=1')
    lines.append("done")

    for spec in flow_specs:
        fid = spec["flow_id"]

        lines.append(f'RC=$(cat "$TMPDIR/rc_{fid}.txt" 2>/dev/null || echo 999)')
        lines.append(f'JSON=$(tail -n 1 "$TMPDIR/out_{fid}.json" 2>/dev/null || true)')
        lines.append('if [ -z "$JSON" ]; then')
        lines.append('  JSON="{}"')
        lines.append("fi")
        lines.append(f'ERR=$(cat "$TMPDIR/err_{fid}.txt" 2>/dev/null | tr "\\n" "|" | head -c 1000)')
        lines.append(f'printf "__FLOW_JSON__\\t{fid}\\t%s\\t%s\\n" "$RC" "$JSON"')
        lines.append(f'printf "__FLOW_ERR__\\t{fid}\\t%s\\n" "$ERR" >&2')

    lines.append('rm -rf "$TMPDIR"')
    lines.append('exit "$FAIL"')

    # 关键：必须用换行，不要用 "; " 拼接
    return "\n".join(lines)

def parse_group_stdout(stdout: bytes) -> Dict[int, Dict]:
    """
    解析一个 Mahimahi 里多条 curl 的输出。
    """

    results = {}

    text = stdout.decode("utf-8", errors="ignore").splitlines()

    for line in text:
        if not line.startswith("__FLOW_JSON__\t"):
            continue

        try:
            _, fid_s, rc_s, json_s = line.split("\t", 3)
            fid = int(fid_s)
            rc = int(rc_s)

            try:
                metrics = json.loads(json_s)
            except Exception:
                metrics = {}

            metrics["curl_returncode"] = rc
            results[fid] = metrics

        except Exception:
            continue

    return results


def parse_group_stderr(stderr: bytes) -> Dict[int, str]:
    """
    解析每条 curl 的 stderr。
    """

    errs = {}
    text = stderr.decode("utf-8", errors="ignore").splitlines()

    for line in text:
        if not line.startswith("__FLOW_ERR__\t"):
            continue

        try:
            _, fid_s, err = line.split("\t", 2)
            errs[int(fid_s)] = err[:1000]
        except Exception:
            continue

    return errs


async def run_one_group(
    group_id: int,
    args,
    trace_cache: TraceCache,
    flow_specs: List[Dict],
    network_spec: Dict,
    writer,
    csv_lock: asyncio.Lock,
    flow_sem: asyncio.Semaphore,
    mm_sem: asyncio.Semaphore,
    launch_sem: asyncio.Semaphore,
):
    """
    启动一个 Mahimahi，并在里面并发启动多条 curl 流。
    """

    group_size = len(flow_specs)

    await acquire_n(flow_sem, group_size)

    try:
        async with mm_sem:
            if args.start_jitter_ms > 0:
                group_rng = random.Random(args.seed + group_id * 99991)
                await asyncio.sleep(group_rng.uniform(0, args.start_jitter_ms) / 1000.0)

            downlink_kbps_random = network_spec["downlink_kbps"]
            delay_ms_random = network_spec["delay_ms"]
            queue_pkts = network_spec["queue_pkts"]

            up_trace, down_trace, up_kbps, down_kbps = trace_cache.get(downlink_kbps_random)

            out_dir = Path(args.out).resolve().parent

            if args.no_mm_log:
                up_log = None
                down_log = None
            else:
                mm_log_dir = out_dir / "mm_logs"
                mm_log_dir.mkdir(parents=True, exist_ok=True)

                up_log = mm_log_dir / f"group_{group_id}.up.log"
                down_log = mm_log_dir / f"group_{group_id}.down.log"

            bash_script = build_group_bash_script(args, group_id, flow_specs)

            cmd = [
                "mm-delay",
                str(int(round(delay_ms_random))),
                "mm-link",
            ]

            if not args.no_mm_log:
                cmd += [
                    f"--uplink-log={str(up_log)}",
                    f"--downlink-log={str(down_log)}",
                ]

            cmd += [
                "--uplink-queue=droptail",
                f"--uplink-queue-args=packets={queue_pkts}",
                "--downlink-queue=droptail",
                f"--downlink-queue-args=packets={queue_pkts}",
                up_trace,
                down_trace,
                "--",
                "bash",
                "-lc",
                bash_script,
            ]

            start_wall = time.time()
            start_mono = time.monotonic()

            stdout = b""
            stderr = b""
            timed_out = False
            proc_returncode = None

            for mm_attempt in range(1, args.mm_start_retries + 1):
                timed_out = False

                try:
                    async with launch_sem:
                        proc = await asyncio.create_subprocess_exec(
                            *cmd,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                        )

                        if args.mm_launch_hold_s > 0:
                            await asyncio.sleep(args.mm_launch_hold_s)

                    try:
                        stdout, stderr = await asyncio.wait_for(
                            proc.communicate(),
                            timeout=args.max_time + args.proc_extra_timeout,
                        )
                    except asyncio.TimeoutError:
                        timed_out = True
                        proc.kill()
                        stdout, stderr = await proc.communicate()

                    proc_returncode = proc.returncode
                    err_text = stderr.decode("utf-8", errors="ignore")

                    if (
                        "dnsmasq: did not start" in err_text
                        or "did not start after" in err_text
                        or "could not find free interface address" in err_text
                    ) and mm_attempt < args.mm_start_retries:
                        await asyncio.sleep(args.mm_retry_sleep * mm_attempt)
                        continue

                    break

                except Exception as e:
                    stderr = f"launch exception: {e}".encode("utf-8", errors="ignore")
                    proc_returncode = -1

                    if mm_attempt < args.mm_start_retries:
                        await asyncio.sleep(args.mm_retry_sleep * mm_attempt)
                        continue

                    break

            end_mono = time.monotonic()
            end_wall = time.time()

            flow_results = parse_group_stdout(stdout)
            flow_errs = parse_group_stderr(stderr)

            if args.no_mm_log:
                down_stat_group = empty_mm_stat()
                up_stat_group = empty_mm_stat()
            else:
                down_stat_group = parse_mm_log(str(down_log))
                up_stat_group = parse_mm_log(str(up_log))

            denom = down_stat_group["deliver_bytes"] + down_stat_group["drop_bytes"]

            if denom > 0:
                down_drop_ratio_group = down_stat_group["drop_bytes"] / denom
            else:
                down_drop_ratio_group = 0.0

            # 为了避免 summarize_results.py 汇总时重复计算同一个 group 的丢包，
            # 只把 group 级别的 mm_log 统计写到该 group 的第一条流；
            # 其他流的 drop 统计写 0。
            stat_owner_flow_id = flow_specs[0]["flow_id"]

            rows = []

            raw_stderr = stderr.decode("utf-8", errors="ignore").replace("\n", "\\n")[:2000]

            for spec in flow_specs:
                fid = spec["flow_id"]
                request_size = spec["request_size"]

                metrics = flow_results.get(fid, {})
                per_flow_err = flow_errs.get(fid, "")

                if fid == stat_owner_flow_id:
                    down_stat = down_stat_group
                    up_stat = up_stat_group
                    down_drop_ratio = down_drop_ratio_group
                else:
                    down_stat = empty_mm_stat()
                    up_stat = empty_mm_stat()
                    down_drop_ratio = 0.0

                row = {
                    "group_id": group_id,
                    "group_size": group_size,
                    "flow_id": fid,
                    "request_size_bytes": request_size,

                    "downlink_capacity_kbps": down_kbps,
                    "uplink_capacity_kbps": up_kbps,
                    "one_way_delay_ms": int(round(delay_ms_random)),
                    "queue_pkts": queue_pkts,

                    "start_wall": f"{start_wall:.6f}",
                    "end_wall": f"{end_wall:.6f}",
                    "elapsed_wall_s": f"{end_mono - start_mono:.6f}",

                    "returncode": metrics.get("curl_returncode", proc_returncode),
                    "timed_out": int(timed_out),
                    "http_code": metrics.get("http_code", ""),

                    "time_namelookup": metrics.get("time_namelookup", ""),
                    "time_connect": metrics.get("time_connect", ""),
                    "time_starttransfer": metrics.get("time_starttransfer", ""),
                    "time_total": metrics.get("time_total", ""),
                    "size_download": metrics.get("size_download", ""),
                    "speed_download": metrics.get("speed_download", ""),
                    "remote_ip": metrics.get("remote_ip", ""),

                    "down_deliver_bytes": down_stat["deliver_bytes"],
                    "down_drop_bytes": down_stat["drop_bytes"],
                    "down_drop_packets": down_stat["drop_packets"],
                    "down_drop_ratio": f"{down_drop_ratio:.8f}",

                    "up_deliver_bytes": up_stat["deliver_bytes"],
                    "up_drop_bytes": up_stat["drop_bytes"],

                    "stderr": (per_flow_err + " | " + raw_stderr)[:2000],
                }

                rows.append(row)

            if not args.no_csv:
                async with csv_lock:
                    for row in rows:
                        writer.writerow(row)

    finally:
        release_n(flow_sem, group_size)


def build_groups(args) -> List[Dict]:
    """
    生成所有 Mahimahi group。

    每个 group 包含随机数量的 flow。
    每个 group 有自己的随机网络参数。
    """

    rng = random.Random(args.seed)

    groups = []
    next_flow_id = 1
    group_id = 1

    while next_flow_id <= args.total_requests:
        remaining = args.total_requests - next_flow_id + 1

        max_group_size = min(args.flows_per_mm_max, args.max_concurrency, remaining)
        min_group_size = min(args.flows_per_mm_min, max_group_size)

        group_size = rng.randint(min_group_size, max_group_size)

        flow_specs = []

        for _ in range(group_size):
            flow_rng = random.Random(args.seed + next_flow_id * 1000003)

            start_sleep = 0.0
            if args.inner_start_jitter_ms > 0:
                start_sleep = flow_rng.uniform(0, args.inner_start_jitter_ms) / 1000.0

            flow_specs.append(
                {
                    "flow_id": next_flow_id,
                    "request_size": sample_request_size(args, flow_rng),
                    "start_sleep": start_sleep,
                }
            )

            next_flow_id += 1

        network_rng = random.Random(args.seed + group_id * 314159)

        network_spec = {
            "downlink_kbps": network_rng.uniform(args.bw_min, args.bw_max),
            "delay_ms": network_rng.uniform(args.delay_min, args.delay_max),
            "queue_pkts": network_rng.randint(args.queue_min, args.queue_max),
        }

        groups.append(
            {
                "group_id": group_id,
                "flow_specs": flow_specs,
                "network_spec": network_spec,
            }
        )

        group_id += 1

    return groups


async def main_async(args):
    if args.seed is None:
        args.seed = time.time_ns() % (2**31)

    print(f"random_seed: {args.seed}", flush=True)
    print(f"total_requests: {args.total_requests}", flush=True)
    print(f"max_concurrency: {args.max_concurrency}", flush=True)
    print(f"max_mahimahi: {args.max_mahimahi}", flush=True)
    print(f"flows_per_mm_min: {args.flows_per_mm_min}", flush=True)
    print(f"flows_per_mm_max: {args.flows_per_mm_max}", flush=True)
    print(f"mm_launch_concurrency: {args.mm_launch_concurrency}", flush=True)
    print(f"no_mm_log: {args.no_mm_log}", flush=True)
    print(f"no_csv: {args.no_csv}", flush=True)

    if not args.no_csv or not args.no_mm_log:
        Path(args.out).resolve().parent.mkdir(parents=True, exist_ok=True)

    groups = build_groups(args)

    total_flows = sum(len(g["flow_specs"]) for g in groups)

    print(f"total_groups: {len(groups)}", flush=True)
    print(f"total_flows_in_groups: {total_flows}", flush=True)

    trace_cache = TraceCache(
        trace_dir=args.trace_dir,
        duration_ms=args.mm_trace_ms,
        uplink_ratio=args.uplink_ratio,
        bw_step_kbps=args.bw_step_kbps,
    )

    fieldnames = [
        "group_id",
        "group_size",
        "flow_id",
        "request_size_bytes",

        "downlink_capacity_kbps",
        "uplink_capacity_kbps",
        "one_way_delay_ms",
        "queue_pkts",

        "start_wall",
        "end_wall",
        "elapsed_wall_s",

        "returncode",
        "timed_out",
        "http_code",

        "time_namelookup",
        "time_connect",
        "time_starttransfer",
        "time_total",
        "size_download",
        "speed_download",
        "remote_ip",

        "down_deliver_bytes",
        "down_drop_bytes",
        "down_drop_packets",
        "down_drop_ratio",

        "up_deliver_bytes",
        "up_drop_bytes",

        "stderr",
    ]

    flow_sem = asyncio.Semaphore(args.max_concurrency)
    mm_sem = asyncio.Semaphore(args.max_mahimahi)
    launch_sem = asyncio.Semaphore(args.mm_launch_concurrency)
    csv_lock = asyncio.Lock()

    async def create_tasks(writer):
        return [
            asyncio.create_task(
                run_one_group(
                    group_id=g["group_id"],
                    args=args,
                    trace_cache=trace_cache,
                    flow_specs=g["flow_specs"],
                    network_spec=g["network_spec"],
                    writer=writer,
                    csv_lock=csv_lock,
                    flow_sem=flow_sem,
                    mm_sem=mm_sem,
                    launch_sem=launch_sem,
                )
            )
            for g in groups
        ]

    async def wait_tasks(tasks):
        done_groups = 0
        done_flows = 0

        for fut in asyncio.as_completed(tasks):
            await fut
            done_groups += 1

            # 这里为了避免任务对象不好反查 group_size，简单按 group 完成打印
            if done_groups % max(1, args.progress_every) == 0:
                print(f"finished groups {done_groups}/{len(groups)}", flush=True)

        print(f"finished groups {done_groups}/{len(groups)}", flush=True)
        print(f"finished flows {total_flows}/{args.total_requests}", flush=True)

    if args.no_csv:
        writer = None
        tasks = await create_tasks(writer)
        await wait_tasks(tasks)
    else:
        with open(args.out, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()

            tasks = await create_tasks(writer)
            await wait_tasks(tasks)


def parse_args():
    parser = argparse.ArgumentParser()

    parser.add_argument("--server-port", type=int, default=8060)

    # 可选：固定宿主机地址。如果为空，则在 Mahimahi 内自动用 MAHIMAHI_BASE 或默认路由。
    parser.add_argument("--server-host", default="")

    parser.add_argument("--total-requests", type=int, default=1000)

    # 全局最多同时存在多少条 curl 流
    parser.add_argument("--max-concurrency", type=int, default=100)

    # 最多同时存在多少个 Mahimahi 实例
    parser.add_argument("--max-mahimahi", type=int, default=20)

    # 每个 Mahimahi 内随机启动多少条流
    parser.add_argument("--flows-per-mm-min", type=int, default=5)
    parser.add_argument("--flows-per-mm-max", type=int, default=20)

    # 限制 Mahimahi 同时启动数量，防止 dnsmasq did not start
    parser.add_argument("--mm-launch-concurrency", type=int, default=2)
    parser.add_argument("--mm-launch-hold-s", type=float, default=0.3)
    parser.add_argument("--mm-start-retries", type=int, default=5)
    parser.add_argument("--mm-retry-sleep", type=float, default=1.0)

    # group 级别启动抖动，避免所有 Mahimahi 同时启动
    parser.add_argument("--start-jitter-ms", type=int, default=1000)

    # 一个 Mahimahi 内部多条 curl 的启动抖动
    parser.add_argument("--inner-start-jitter-ms", type=int, default=1000)

    # curl 失败重试
    parser.add_argument("--curl-retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=0.5)

    # 瓶颈链路带宽，单位 Kbps
    parser.add_argument("--bw-min", type=float, default=5000.0)
    parser.add_argument("--bw-max", type=float, default=100000.0)

    # Mahimahi trace 的带宽量化步长，单位 Kbps
    parser.add_argument("--bw-step-kbps", type=int, default=1000)

    # 一程延迟，单位 ms
    parser.add_argument("--delay-min", type=float, default=5.0)
    parser.add_argument("--delay-max", type=float, default=100.0)

    # 瓶颈队列容量，单位 packets
    parser.add_argument("--queue-min", type=int, default=50)
    parser.add_argument("--queue-max", type=int, default=500)

    # 请求大小，单位 bytes
    parser.add_argument("--size-min", type=int, default=10 * 1024)
    parser.add_argument("--size-max", type=int, default=10 * 1024 * 1024)
    parser.add_argument(
        "--size-dist",
        choices=["uniform", "loguniform"],
        default="loguniform",
    )

    # 上行带宽 = 下行带宽 * uplink_ratio
    parser.add_argument("--uplink-ratio", type=float, default=1.0)

    parser.add_argument("--mm-trace-ms", type=int, default=10000)
    parser.add_argument("--trace-dir", default="./generated_mm_traces")

    parser.add_argument("--out", default="./results/run.csv")
    parser.add_argument("--seed", type=int, default=None)

    parser.add_argument("--connect-timeout", type=int, default=30)
    parser.add_argument("--max-time", type=int, default=1200)
    parser.add_argument("--proc-extra-timeout", type=int, default=120)

    parser.add_argument("--progress-every", type=int, default=50)

    parser.add_argument(
        "--no-mm-log",
        action="store_true",
        help="do not generate Mahimahi mm-link logs",
    )
    parser.add_argument(
        "--no-csv",
        action="store_true",
        help="do not write per-flow CSV results",
    )

    return parser.parse_args()


def main():
    args = parse_args()

    if args.total_requests <= 0:
        raise ValueError("--total-requests must be positive")

    if args.max_concurrency <= 0:
        raise ValueError("--max-concurrency must be positive")

    if args.max_mahimahi <= 0:
        raise ValueError("--max-mahimahi must be positive")

    if args.flows_per_mm_min <= 0 or args.flows_per_mm_max <= 0:
        raise ValueError("--flows-per-mm-min/max must be positive")

    if args.flows_per_mm_min > args.flows_per_mm_max:
        raise ValueError("--flows-per-mm-min must be <= --flows-per-mm-max")

    if args.flows_per_mm_min > args.max_concurrency:
        raise ValueError("--flows-per-mm-min must be <= --max-concurrency")

    if args.mm_launch_concurrency <= 0:
        raise ValueError("--mm-launch-concurrency must be positive")

    if args.mm_start_retries <= 0:
        raise ValueError("--mm-start-retries must be positive")

    if args.curl_retries <= 0:
        raise ValueError("--curl-retries must be positive")

    if args.bw_min <= 0 or args.bw_max <= 0:
        raise ValueError("bandwidth must be positive")

    if args.bw_min > args.bw_max:
        raise ValueError("--bw-min must be <= --bw-max")

    if args.bw_step_kbps <= 0:
        raise ValueError("--bw-step-kbps must be positive")

    if args.delay_min < 0 or args.delay_max < 0:
        raise ValueError("delay must be >= 0")

    if args.delay_min > args.delay_max:
        raise ValueError("--delay-min must be <= --delay-max")

    if args.queue_min <= 0 or args.queue_max <= 0:
        raise ValueError("queue size must be positive")

    if args.queue_min > args.queue_max:
        raise ValueError("--queue-min must be <= --queue-max")

    if args.size_min <= 0 or args.size_max <= 0:
        raise ValueError("request size must be positive")

    if args.size_min > args.size_max:
        raise ValueError("--size-min must be <= --size-max")

    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()