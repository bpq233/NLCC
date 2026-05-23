import subprocess, time, json
from utils import postprocess_x_from_continuous
from run_iperf import run_iperf

MODULE_NAME = "bbr_a"

# 项目定义的全量参数（顺序固定）
PARAM_NAMES = ["init_cwnd_m","high_gain_m","pacing_gain_m","drain_gain_m", "pacing_drain_m", "bbr_cwnd_min_target"]
PARAM_PATHS = {name: f"/sys/module/{MODULE_NAME}/parameters/{name}" for name in PARAM_NAMES}

# 活动参数（可被 main.py 设为子集；默认即为全量）
ACTIVE_PARAM_NAMES = list(PARAM_NAMES)
def set_active_param_names(names: list[str]):
    """
    设置当前优化/评估所使用的参数名子集。
    未在 PARAM_NAMES 中的名称会抛错。
    """
    global ACTIVE_PARAM_NAMES
    if not names:
        ACTIVE_PARAM_NAMES = list(PARAM_NAMES)
        return
    for n in names:
        if n not in PARAM_NAMES:
            raise ValueError(f"未知参数名: {n}. 允许值: {PARAM_NAMES}")
    # 按全量顺序稳定排序
    name_set = set(names)
    ACTIVE_PARAM_NAMES = [n for n in PARAM_NAMES if n in name_set]

WAIT_DELAY = 1
UPDATE_DELAY = 10

thr_std = None
retrans_std = None

def write_param(path, value):
    subprocess.run(f"echo {value} | sudo tee {path} > /dev/null", shell=True, check=True)

TCP_METRICS_PATH = "/proc/tcp_metrics"


def _run_iperf_once():
    """
    启动 iperf -s，当作 server；
    然后执行一次 mahimahi 仿真命令；
    仿真结束后关闭 server。
    """
    # 启动 iperf server
    server = subprocess.Popen(["iperf", "-s"])
    try:
        # 等 server 真正起来（不再是固定 10s，而是很短的保护）
        time.sleep(1.0)

        mm_cmd = [
            "mm-delay", "130",
            "mm-loss", "uplink", "0.006",
            "mm-link", "/home/bpq/pantheon/sa/3.04mbps.trace", "/home/bpq/pantheon/sa/3.04mbps.trace",
            "--uplink-queue=droptail",
            '--uplink-queue-args=packets=426',
            "--downlink-queue=droptail",
            '--downlink-queue-args=packets=426',
            "--",
            "bash", "-c",
            "iperf -Z bbr-a -c $MAHIMAHI_BASE -t 10"
        ]

        # 跑一轮仿真，阻塞等待结束
        subprocess.run(mm_cmd, check=True)
    finally:
        # 尝试优雅关闭 server
        server.terminate()
        try:
            server.wait(timeout=3)
        except subprocess.TimeoutExpired:
            server.kill()


def _read_tcp_metrics():
    """
    从 /proc/tcp_metrics 读取 JSON：
    形如 {"send":..., "throughput":..., "avg_delay":..., "retrans":...}
    返回 (send, throughput, delay, retrans)
    """
    with open(TCP_METRICS_PATH, "r") as f:
        data = json.loads(f.read().strip())

    send = float(data.get("send", 0.0))
    # 有的字段叫 avg_delay，有的可能叫 delay，这里兼容一下
    delay = float(data.get("avg_delay", data.get("delay", 0.0)))
    retrans = float(data.get("retrans", 0.0))
    throughput = send - retrans

    return send, throughput, delay, retrans

def init_standard_params(STANDARD_PARAMS, n_repeat=1):
    """
    仅对“活动参数子集”写入 STANDARD_PARAMS（长度必须等于 len(ACTIVE_PARAM_NAMES)）。
    其他未参与优化的参数不触碰。

    改动：
    - 不再 sleep 10s。
    - 每次写完参数后，执行一轮：
        iperf -s   （在本函数内部后台启动）
        mm-delay 400 mm-loss uplink 0.0074 mm-link 42mbps.trace 42mbps.trace \
          --uplink-queue=droptail --uplink-queue-args="packets=1500" \
          --downlink-queue=droptail --downlink-queue-args="packets=1500" \
          -- bash -c 'iperf -Z bbr-a -c $MAHIMAHI_BASE -t 10'
      然后从 /proc/tcp_metrics 读出 send / delay / retrans / throughput。
    """
    global thr_std, retrans_std

    if len(STANDARD_PARAMS) != len(ACTIVE_PARAM_NAMES):
        raise ValueError(
            f"STANDARD_PARAMS 维度不匹配：收到 {len(STANDARD_PARAMS)}，"
            f"但活动参数数为 {len(ACTIVE_PARAM_NAMES)}（{ACTIVE_PARAM_NAMES}）"
        )

    x_int = postprocess_x_from_continuous(STANDARD_PARAMS)

    thr_list = []
    retrans_list = []
    send_list = []
    delay_list = []

    for _ in range(n_repeat):
        # 仅对活动参数写入
        for name, v in zip(ACTIVE_PARAM_NAMES, x_int):
            try:
                write_param(PARAM_PATHS[name], int(v))
            except Exception as e:
                print(f"[Warn] 无法写参数 {name}: {e}")

        # 跑一轮 iperf + mahimahi
        _run_iperf_once()

        # 跑完后读 /proc/tcp_metrics
        try:
            send, throughput, delay, retrans = _read_tcp_metrics()
        except Exception as e:
            print(f"[Warn] 读取 {TCP_METRICS_PATH} 失败: {e}")
            send, throughput, delay, retrans = 0.0, 0.0, 0.0, 0.0

        send_list.append(send)
        delay_list.append(delay)
        thr_list.append(throughput)
        retrans_list.append(retrans)

        print(f"[Sample] send={send}, thr={throughput}, delay={delay}, retrans={retrans}")

    # 仍然保持你原来的标准化方式：
    # thr_std: 流量基准
    # retrans_std: “重传/吞吐”的平均比值
    thr_std = (sum(thr_list) / len(thr_list)) if thr_list else 0.0
    retrans_std = (sum(retrans_list) / sum(thr_list)) if sum(thr_list) > 0 else 0.0

    avg_send = (sum(send_list) / len(send_list)) if send_list else 0.0
    avg_delay = (sum(delay_list) / len(delay_list)) if delay_list else 0.0

    print(
        f"[Init] thr_std={thr_std}, retrans_std={retrans_std}, "
        f"avg_send={avg_send}, avg_delay={avg_delay}"
    )

# def init_standard_params(STANDARD_PARAMS, n_repeat=1):
#     """
#     仅对“活动参数子集”写入 STANDARD_PARAMS（长度必须等于 len(ACTIVE_PARAM_NAMES)）。
#     其他未参与优化的参数不触碰。
#     """
#     global thr_std, retrans_std
#     if len(STANDARD_PARAMS) != len(ACTIVE_PARAM_NAMES):
#         raise ValueError(
#             f"STANDARD_PARAMS 维度不匹配：收到 {len(STANDARD_PARAMS)}，"
#             f"但活动参数数为 {len(ACTIVE_PARAM_NAMES)}（{ACTIVE_PARAM_NAMES}）"
#         )
#     x_int = postprocess_x_from_continuous(STANDARD_PARAMS)
#     thr_list, retrans_list = [], []
#     for _ in range(n_repeat):
#         # 仅对活动参数写入
#         for name, v in zip(ACTIVE_PARAM_NAMES, x_int):
#             try:
#                 write_param(PARAM_PATHS[name], int(v))
#             except Exception as e:
#                 print(f"[Warn] 无法写参数 {name}: {e}")
#         time.sleep(WAIT_DELAY)
#         # 两次读取，中间等待，以确保指标稳定
#         with open('./metrics','r') as f:
#             data = json.loads(f.read().strip())
#         time.sleep(UPDATE_DELAY)
#         with open('./metrics','r') as f:
#             data = json.loads(f.read().strip())
#         thr_list.append(float(data.get('throughput',0)))
#         retrans_list.append(float(data.get('retrans',0)))
#     thr_std = sum(thr_list) / len(thr_list) if len(thr_list) > 0 else 0.0
#     retrans_std = (sum(retrans_list)/sum(thr_list)) if sum(thr_list) > 0 else 0.0
#     print(f"[Init] thr_std={thr_std}, retrans_std={retrans_std}")


############################################################################################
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


read_file = "/proc/tcp_metrics"
import json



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
    loss_max = float(cfg["loss_max"])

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

    with open(read_file, 'r') as f:
        data = json.load(f)
    presend = data['send'] 
    preretrans = data['retrans']
     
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

    with open(read_file, 'r') as f:
        data = json.load(f)
    th = (data['send'] - data['retrans']) / timeout_sec / 1000 / 1000  * 8
    # th = ((data['send']-presend) - (data['retrans']-preretrans)) / timeout_sec / 1000 / 1000  * 8
    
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


    print(f"[Metric] th={th:.6f} Mbps")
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
        "throughput": th,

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

def evaluate(x_continuous):
    """
    仅对“活动参数子集”写入 x_continuous（长度 = len(ACTIVE_PARAM_NAMES)），
    然后跑一轮 iperf + mahimahi，从 /proc/tcp_metrics 读取结果，
    并返回 (throughput, retrans_rate, x_int)。
    """
    if len(x_continuous) != len(ACTIVE_PARAM_NAMES):
        raise ValueError(
            f"x_continuous 维度不匹配：收到 {len(x_continuous)}，"
            f"但活动参数数为 {len(ACTIVE_PARAM_NAMES)}（{ACTIVE_PARAM_NAMES}）"
        )

    # 连续 -> 整数
    x_int = postprocess_x_from_continuous(x_continuous)

    for name, v in zip(ACTIVE_PARAM_NAMES, x_int):
        try:
            write_param(PARAM_PATHS[name], int(v))
        except Exception as e:
            print(f"[Warn] 无法写参数 {name}: {e}")

    # # 跑一轮 iperf + mahimahi
    # _run_iperf_once()
    # try:
    #     send, throughput, delay, retrans = _read_tcp_metrics()
    # except Exception as e:
    #     print(f"[Warn] 读取 {TCP_METRICS_PATH} 失败: {e}")
    #     throughput, retrans = 0.0, 0.0

    # retrans_rate = retrans
    r = run_iperf1()
    # print("th:   %.2f" % r['throughput'])
    # print("delay(p95): %d" % r['delay_p95_ms'])
    # print("Loss rate:       %.3f %%" % (r['loss_rate'] * 100))


    return r['throughput'], r['loss_rate'] * 100, r['delay_p95_ms'], x_int, r['inner_loss_rate'], r['outer_loss_rate'], r['inner_queue_delay_ms'], r['outer_queue_delay_ms']



# def evaluate(x_continuous):
#     """
#     仅对“活动参数子集”写入 x_continuous（长度 = len(ACTIVE_PARAM_NAMES)），
#     并返回 (throughput, retrans_rate, x_int)。
#     """
#     if len(x_continuous) != len(ACTIVE_PARAM_NAMES):
#         raise ValueError(
#             f"x_continuous 维度不匹配：收到 {len(x_continuous)}，"
#             f"但活动参数数为 {len(ACTIVE_PARAM_NAMES)}（{ACTIVE_PARAM_NAMES}）"
#         )
#     x_int = postprocess_x_from_continuous(x_continuous)
#     # 仅对子集写入
#     for name, v in zip(ACTIVE_PARAM_NAMES, x_int):
#         try:
#             write_param(PARAM_PATHS[name], int(v))
#         except Exception as e:
#             print(f"[Warn] 无法写参数 {name}: {e}")
#     time.sleep(WAIT_DELAY)
#     # 两次读取，中间等待，以确保指标稳定
#     with open('../metrics','r') as f:
#         data = json.loads(f.read().strip())
#     time.sleep(UPDATE_DELAY)
#     with open('../metrics','r') as f:
#         data = json.loads(f.read().strip())
#     throughput = float(data.get('throughput',0))
#     retrans_rate = float(data.get('retrans',0))
#     return throughput, retrans_rate, 0, x_int, 0, 0, 0, 0
