#!/usr/bin/env python3
import subprocess
import os
import re
from pathlib import Path
from time import sleep
import numpy as np

class Manager:
    """
    封装一个 tunnel_manager 进程（tsm 或 tcm），提供：
    - 发送命令（send）
    - 读 stdout 一行（read_stdout）
    - 清理 stderr 日志（drain_stderr）
    - 发送 halt 并退出（halt）
    """
    def __init__(self, name: str, cmd: list[str]):
        """
        name: 'tsm' 或 'tcm'，仅用于打印前缀
        cmd: 启动 tunnel_manager 的完整命令行列表
             例如：['python', '/home/bpq/pantheon/src/experiments/tunnel_manager.py']
             或   ['mm-loss', 'uplink', '0.006', 'mm-delay', ... , 'python', 'tunnel_manager.py']
        """
        self.name = name
        print(f"[{self.name}] 启动: {' '.join(cmd)}")
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1
        )
        # 第一行应该是 "tunnel manager is running"
        self.read_stdout()

        # 设置 prompt
        self.send(f"prompt [{self.name}]")

    def send(self, line: str):
        #print(f"[{self.name}] >>> {line}")
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()

    def read_stdout(self) -> str:
        if not self.proc.stdout:
            return ""
        line = self.proc.stdout.readline()
        # if line:
        #     print(f"[{self.name}] [STDOUT] {line.rstrip()}")
        # else:
        #     print(f"[{self.name}] [STDOUT] <no output>")
        return line

    def drain_stderr(self):
        if not self.proc.stderr:
            return
        while True:
            line = self.proc.stderr.readline()
            if not line:
                break
            #print(f"[{self.name}] [STDERR] {line.rstrip()}")

    def halt(self):
        self.send("halt")
        # halt 一般不会有 stdout，但读一下避免堵
        # self.read_stdout()
        # self.drain_stderr()
        # try:
        #     self.proc.wait(timeout=5)
        # except subprocess.TimeoutExpired:
        #     print(f"[{self.name}] tunnel_manager 退出超时")
        # print(f"[{self.name}] 退出码: {self.proc.returncode}")


def simulate_full_pantheon_bbr():
    """
    尽量一比一模拟你那段 Pantheon 日志的流程：
      - tsm: python tunnel_manager.py
      - tcm: mm-loss uplink 0.006 mm-delay 130 mm-link ... python tunnel_manager.py
      - tsm: tunnel 1 mm-tunnelserver ...
             tunnel 1 readline   (获取 server ip/port)
      - tcm: tunnel 1 mm-tunnelclient $MAHIMAHI_BASE <port> <server_ip> <client_ip> ...
             tunnel 1 readline
      - tsm: tunnel 1 python bbr-adapt.py receiver 35331
      - tcm: tunnel 1 python bbr-adapt.py sender $MAHIMAHI_BASE 35331
      - 两边 halt
    """

    tman_path = "/home/bpq/src/bopt/tunnel_manager.py"
    trace_path = "/home/bpq/pantheon/sa/3.04mbps.trace"

    # ==== 1. 启动 tsm（server 侧的 tunnel_manager） ====
    tsm_cmd = ["python3", str(tman_path)]
    tsm = Manager("tsm", tsm_cmd)

    # ==== 2. 启动 tcm（client 侧：mm-loss + mm-delay + mm-link + python tunnel_manager.py） ====
    # 对应日志：
    # [tunnel client manager (tcm)] $ mm-loss uplink 0.006 mm-delay 130 mm-link 3.04mbps.trace 3.04mbps.trace ...
    uplink_log = "./log/bbr-adapt_mm_datalink_run1.log"
    downlink_log = "./log/bbr-adapt_mm_acklink_run1.log"

    tcm_cmd = [
        "mm-loss", "uplink", "0.006",
        "mm-delay", "130",
        "mm-link", str(trace_path), str(trace_path),
        "--uplink-queue=droptail",
        "--uplink-queue-args=packets=426",
        "--downlink-queue=droptail",
        "--downlink-queue-args=packets=426",
        f"--uplink-log={uplink_log}",
        f"--downlink-log={downlink_log}",
        "python3", str(tman_path),
    ]
    tcm = Manager("tcm", tcm_cmd)

    # ==== 3. tsm: 创建 mm-tunnelserver 并读取一行，拿到 ip/port ====
    ingress_log = "./log/bbr-adapt_datalink_run1_flow1.log.ingress"
    egress_log = "./log/bbr-adapt_acklink_run1_flow1.log.egress"

    tsm.send(
        f"tunnel 1 mm-tunnelserver "
        f"--ingress-log={ingress_log} "
        f"--egress-log={egress_log}"
    )

    # 按日志里的下一行：
    # [tsm] tunnel 1 readline
    tsm.send("tunnel 1 readline")
    line = tsm.read_stdout()

    # 这里我们尝试从这行里解析出 server_ip / port / client_ip
    # 实际输出可能类似：
    # "Tunnelserver listening on 100.64.0.4 46512 100.64.0.3\n"
    server_ip = None
    client_ip = None
    port = None
    pattern = r"mm-tunnelclient\s+(?:localhost|\d+\.\d+\.\d+\.\d+)\s+(\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)"

    m = re.search(pattern, line)
    #print(line, m)
    if m:
        server_ip = m.group(3)
        port = m.group(1)
        client_ip = m.group(2)
        #(f"[parse] server_ip={server_ip}, port={port}, client_ip={client_ip}")
    else:
        #print("[WARN] 没能从 tunnelserver 的输出解析出 IP/端口，"
        #      "下面会用日志里的示例常量代替。")
        # 用你日志里的那串作示例：
        port = "46512"
        server_ip = "100.64.0.4"
        client_ip = "100.64.0.3"

    # ==== 4. tcm: 创建 mm-tunnelclient，使用 $MAHIMAHI_BASE + 上面的端口/IP ====
    # 日志里是：
    # [tcm] tunnel 1 mm-tunnelclient $MAHIMAHI_BASE 46512 100.64.0.4 100.64.0.3 --ingress-log=... --egress-log=...
    cli_ing_log = "./log/bbr-adapt_acklink_run1_flow1.log.ingress"
    cli_egr_log = "./log/bbr-adapt_datalink_run1_flow1.log.egress"

    tcm.send(
        "tunnel 1 mm-tunnelclient "
        f"$MAHIMAHI_BASE {port} {client_ip} {server_ip} "
        f"--ingress-log={cli_ing_log} "
        f"--egress-log={cli_egr_log}"
    )

    tsm.send(f"tunnel 1 iperf -s")

    tcm.send(f"tunnel 1 iperf -Z bbr-a -c {server_ip} -t 12")

    sleep(12)
    #tcm.read_stdout()

    # ==== 6. 对两边发 halt（对应 [tsm] [tcm] halt） ====
    #("\n===== 发送 halt，结束实验 =====")
    tsm.halt()
    tcm.halt()



def parse_mm_link_log(logfile):
    arrivals = {}      # flow_id -> total arrival bits
    departures = {}    # flow_id -> total departure bits
    delays = {}        # flow_id -> list of per-packet delays

    # 每个 flow 的首/末 departure 时间，用来算 per-flow 吞吐
    first_departure_ts = {}
    last_departure_ts = {}

    # 总 arrival / departure / delay
    total_arrivals = 0
    total_departures = 0
    total_delays = []

    # 全局首/末 departure 时间，用来算总体吞吐
    total_first_departure_ts = None
    total_last_departure_ts = None

    f = open(logfile)
    for line in f:
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        items = line.split()
        ts = float(items[0])
        event = items[1]
        bytes_ = int(items[2])
        bits = bytes_ * 8

        # + event: 进入队列（注入链路）
        if event == '+':
            if len(items) == 4:
                flow_id = int(items[3])
            else:
                flow_id = 0

            arrivals[flow_id] = arrivals.get(flow_id, 0) + bits
            total_arrivals += bits

        # - event: 离开队列（真正发上链路），同时带有 delay
        elif event == '-':
            if len(items) == 5:
                delay = float(items[3])
                flow_id = int(items[4])
            else:
                delay = float(items[3])
                flow_id = 0

            departures[flow_id] = departures.get(flow_id, 0) + bits
            delays.setdefault(flow_id, []).append(delay)

            # per-flow departure 时间段
            if flow_id not in first_departure_ts:
                first_departure_ts[flow_id] = ts
                last_departure_ts[flow_id] = ts
            else:
                if ts < first_departure_ts[flow_id]:
                    first_departure_ts[flow_id] = ts
                if ts > last_departure_ts[flow_id]:
                    last_departure_ts[flow_id] = ts

            # 全局 departure 时间段
            if total_first_departure_ts is None or ts < total_first_departure_ts:
                total_first_departure_ts = ts
            if total_last_departure_ts is None or ts > total_last_departure_ts:
                total_last_departure_ts = ts

            total_departures += bits
            total_delays.append(delay)

        else:
            # '#' 等事件这里忽略（只影响 capacity 阴影，不影响吞吐/丢包/延迟）
            continue

    f.close()

    # ---- 构造结果 ----
    result = {}

    # Per-flow data
    per_flow = {}
    flow_ids = set(arrivals.keys()) | set(departures.keys())

    for fid in flow_ids:
        a = arrivals.get(fid, 0)
        d = departures.get(fid, 0)

        # 丢包率
        if a > 0:
            loss = 1.0 - float(d) / float(a)
        else:
            loss = None

        # 95 分位延迟
        if fid in delays:
            p95 = float(np.percentile(delays[fid], 95, interpolation="nearest"))
        else:
            p95 = None

        # 吞吐量：bits / (duration_us)，单位 = bit/μs = Mbit/s
        if fid in departures and fid in first_departure_ts and first_departure_ts[fid] != last_departure_ts[fid]:
            duration_us = 1000.0 * (last_departure_ts[fid] - first_departure_ts[fid])
            throughput_Mbps = float(d) / duration_us   # 和 Pantheon 一致的单位
        else:
            throughput_Mbps = None

        per_flow[fid] = {
            "arrivals_bits": a,
            "departures_bits": d,
            "loss_rate": loss,             # 丢包率 (0~1)
            "delay_p95_ms": p95,           # 95 分位延迟 (ms)
            "throughput_Mbps": throughput_Mbps,  # 平均吞吐 (Mbit/s)
        }

    # ---- 总体统计 ----
    # 总丢包率
    if total_arrivals > 0:
        total_loss = 1.0 - float(total_departures) / float(total_arrivals)
    else:
        total_loss = None

    # 总延迟的 95 分位
    if total_delays:
        total_delay_p95 = float(np.percentile(total_delays, 95, interpolation="nearest"))
    else:
        total_delay_p95 = None

    # 总吞吐量：所有 departure bits / 整个 departure 时间段
    if (total_first_departure_ts is not None and
            total_last_departure_ts is not None and
            total_first_departure_ts != total_last_departure_ts):
        total_duration_us = 1000.0 * (total_last_departure_ts - total_first_departure_ts)
        total_throughput_Mbps = float(total_departures) / total_duration_us
    else:
        total_throughput_Mbps = None

    # 填充 result
    result["flows"] = per_flow

    result["total_arrivals_bits"] = total_arrivals
    result["total_departures_bits"] = total_departures

    result["loss_rate"] = total_loss           # 丢包率 (0~1)
    result["delay_p95_ms"] = total_delay_p95   # 95 分位延迟 (ms)
    result["throughput"] = total_throughput_Mbps  # 平均吞吐 (Mbit/s)

    return result

def merge_all():
    import subprocess
    from pathlib import Path

    BASE = Path("/home/bpq/src/bopt")
    MERGE = BASE / "merge.py"
    LOG   = BASE / "log"

    # ---- 输入文件（全部写死） ----
    datalink_ing = LOG / "bbr-adapt_datalink_run1_flow1.log.ingress"
    datalink_egr = LOG / "bbr-adapt_datalink_run1_flow1.log.egress"
    acklink_ing  = LOG / "bbr-adapt_acklink_run1_flow1.log.ingress"
    acklink_egr  = LOG / "bbr-adapt_acklink_run1_flow1.log.egress"

    mm_datalink  = LOG / "bbr-adapt_mm_datalink_run1.log"
    mm_acklink   = LOG / "bbr-adapt_mm_acklink_run1.log"

    # ---- 中间文件 ----
    datalink_merged = LOG / "datalink_merged.log"
    acklink_merged  = LOG / "acklink_merged.log"

    # ---- 最终输出 ----
    final_datalink = LOG / "bbr-adapt_datalink_run1.log"
    final_acklink  = LOG / "bbr-adapt_acklink_run1.log"

    # ---- 内部运行函数 ----
    def run(cmd_list):
        #print(">>>", " ".join(str(c) for c in cmd_list))
        subprocess.check_call(cmd_list)

    run([
        "python3", str(MERGE), "single",
        "-i", str(datalink_ing),
        "-e", str(datalink_egr),
        "-o", str(datalink_merged),
    ])

    run([
        "python3", str(MERGE), "single",
        "-i", str(acklink_ing),
        "-e", str(acklink_egr),
        "-o", str(acklink_merged),
    ])

    run([
        "python3", str(MERGE), "multiple",
        "--link-log", str(mm_datalink),
        str(datalink_merged),
        "-o", str(final_datalink),
    ])

    run([
        "python3", str(MERGE), "multiple",
        "--link-log", str(mm_acklink),
        str(acklink_merged),
        "-o", str(final_acklink),
    ])


def run_iperf():
    simulate_full_pantheon_bbr()
    merge_all()
    log = "./log/bbr-adapt_datalink_run1.log"
    r = parse_mm_link_log(log)

    # print("th:   %.2f" % r['throughput'])
    # print("delay(p95): %d" % r['delay_p95_ms'])
    # print("Loss rate:       %.3f %%" % (r['loss_rate'] * 100))
    return r

# #run_iperf()



# #!/usr/bin/env python3
# # -*- coding: utf-8 -*-

# """
# 把 mm-tunnelserver 放到云服务器上跑（ssh 登录：ssh -p 20022 8.130.120.170），
# 本地跑 mm-link + mm-tunnelclient + iperf client，然后 scp 拉回远端 tunnel 日志做 merge+统计。

# ⚠️安全提醒：把 SSH 密码写进代码非常不安全；这是你明确要求我这么做才写的。
# """

# import os
# import re
# import time
# import select
# import subprocess
# from pathlib import Path
# from time import sleep
# import shlex

# import numpy as np


# # =========================
# # 配置区：按需修改
# # =========================

# REMOTE_HOST = "8.130.120.170"
# REMOTE_SSH_PORT = 20022
# REMOTE_SSH_USER = "bpq"              # 形如 "root" / "ubuntu"；你命令里没写用户就保持 None
# SSH_PASSWORD = "bpq123"       # ✅你要求写进代码里，就写这里

# # 为了全自动不被 host key 提示卡住，默认关闭严格校验（不安全，但省事）
# SSH_AUTO_ACCEPT_HOSTKEY = True

# # 远端/本地 tunnel_manager.py 路径（确保远端确实存在该文件）
# REMOTE_TMAN_PATH = "/home/bpq/pantheon/src/experiments/tunnel_manager.py"
# LOCAL_TMAN_PATH = "/home/bpq/src/bopt/tunnel_manager.py"

# BASE_DIR = Path("/home/bpq/src/bopt")
# LOG_DIR = BASE_DIR / "log"

# REMOTE_LOG_DIR = "/tmp/bbr_a_tunnel_logs"

# # iperf 参数
# IPERF_CC = "bbr-a"
# IPERF_TIME_S = 10


# # =========================
# # SSH / SCP helpers (sshpass)
# # =========================

# def _ssh_target(host: str, user: str | None) -> str:
#     return f"{user}@{host}" if user else host


# def _ssh_common_opts():
#     opts = [
#         "-o", "ServerAliveInterval=15",
#         "-o", "ServerAliveCountMax=3",
#     ]
#     if SSH_AUTO_ACCEPT_HOSTKEY:
#         opts += [
#             "-o", "StrictHostKeyChecking=no",
#             "-o", "UserKnownHostsFile=/dev/null",
#         ]
#     return opts

# def _bash_lc(cmd: str) -> str:
#     # 关键：把整条命令变成 bash -lc 的“一个字符串参数”
#     return f"bash -lc {shlex.quote(cmd)}"


# def _need_sshpass():
#     if subprocess.call(["bash", "-lc", "command -v sshpass >/dev/null 2>&1"]) != 0:
#         raise RuntimeError("未找到 sshpass：请先 `sudo apt-get install -y sshpass`")


# def ssh_run(host: str, ssh_port: int, user: str | None, remote_cmd: str):
#     """非交互执行一条远端命令（修复：远端命令必须作为一个整体字符串传递）"""
#     target = _ssh_target(host, user)
#     cmd = (
#         ["sshpass", "-e", "ssh"]
#         + _ssh_common_opts()
#         + ["-p", str(ssh_port), target, _bash_lc(remote_cmd)]
#     )
#     env = dict(os.environ)
#     env["SSHPASS"] = SSH_PASSWORD
#     subprocess.check_call(cmd, env=env)


# def scp_from(host: str, ssh_port: int, user: str | None, remote_path: str, local_path: str):
#     """从远端拷贝文件到本地"""
#     target = _ssh_target(host, user)
#     src = f"{target}:{remote_path}"
#     cmd = (["sshpass", "-e", "scp"] +
#            _ssh_common_opts() +
#            ["-P", str(ssh_port), src, local_path])
#     env = dict(os.environ)
#     env["SSHPASS"] = SSH_PASSWORD
#     subprocess.check_call(cmd, env=env)


# # =========================
# # tunnel_manager 交互封装
# # =========================

# class Manager:
#     """
#     封装一个 tunnel_manager 进程（tsm 或 tcm），提供：
#     - send(line)
#     - read_stdout_line(timeout)
#     - read_until(substr/regex, timeout)
#     - halt()
#     """
#     def __init__(self, name: str, popen_cmd: list[str], popen_env=None):
#         self.name = name
#         print(f"[{self.name}] 启动: {' '.join(popen_cmd)}")
#         self.proc = subprocess.Popen(
#             popen_cmd,
#             stdin=subprocess.PIPE,
#             stdout=subprocess.PIPE,
#             stderr=subprocess.PIPE,
#             text=True,
#             bufsize=1,
#             env=popen_env,
#         )

#         # tunnel_manager 启动时可能有额外输出（ssh MOTD 等），等到关键行
#         ok = self.read_until("tunnel manager is running", timeout=12)
#         if not ok:
#             # 兜底：不强制失败，但一般说明远端 python 没跑起来/被卡住
#             print(f"[{self.name}] WARN: 未等到 'tunnel manager is running'，继续尝试执行后续命令（可能会失败）")

#         self.send(f"prompt [{self.name}]")

#     def send(self, line: str):
#         if self.proc.stdin and not self.proc.stdin.closed:
#             self.proc.stdin.write(line + "\n")
#             self.proc.stdin.flush()

#     def read_stdout_line(self, timeout: float = 0.0) -> str:
#         if not self.proc.stdout:
#             return ""
#         r, _, _ = select.select([self.proc.stdout], [], [], timeout)
#         if not r:
#             return ""
#         return self.proc.stdout.readline()

#     def read_until(self, needle, timeout: float = 6.0) -> str:
#         """
#         needle: str 或 re.Pattern
#         返回匹配到的那一行（去掉 \n），匹配不到返回 ""
#         """
#         end = time.time() + timeout
#         while time.time() < end:
#             line = self.read_stdout_line(timeout=0.3)
#             if not line:
#                 continue
#             s = line.rstrip("\n")
#             if isinstance(needle, re.Pattern):
#                 if needle.search(s):
#                     return s
#             else:
#                 if needle in s:
#                     return s
#         return ""

#     def halt(self):
#         self.send("halt")


# class SSHManager(Manager):
#     """通过 ssh 在远端启动 tunnel_manager（保持 stdin/stdout 交互）"""
#     def __init__(self, name: str, host: str, ssh_port: int = 22, user: str | None = None, remote_cmd: str = ""):
#         _need_sshpass()
#         target = _ssh_target(host, user)

#         # 注意：最后一个参数必须是一个“完整命令字符串”
#         cmd = (
#             ["sshpass", "-e", "ssh", "-T"]
#             + _ssh_common_opts()
#             + ["-p", str(ssh_port), target, _bash_lc(remote_cmd)]
#         )

#         env = dict(os.environ)
#         env["SSHPASS"] = SSH_PASSWORD

#         # 这里直接复用 Manager 的构造方式，但要把 env 传进 Popen
#         self.name = name
#         print(f"[{self.name}] 启动: {' '.join(cmd)}")
#         self.proc = subprocess.Popen(
#             cmd,
#             stdin=subprocess.PIPE,
#             stdout=subprocess.PIPE,
#             stderr=subprocess.PIPE,
#             text=True,
#             bufsize=1,
#             env=env,
#         )
#         # ok = self.read_until("tunnel manager is running", timeout=12)
#         # if not ok:
#         #     print(f"[{self.name}] WARN: 未等到 'tunnel manager is running'（可能会失败）")
#         self.send(f"prompt [{self.name}]")

# # =========================
# # 远端 server + 本地 client 的完整流程
# # =========================

# def simulate_remote_mmserver_and_local_client():
#     """
#     远端（tsm）：
#       - python tunnel_manager.py
#       - tunnel 1 mm-tunnelserver --interface=eth0 --ingress-log=... --egress-log=...
#       - tunnel 1 iperf -s

#     本地（tcm，在 mm-link 里）：
#       - mm-loss uplink ... mm-delay ... mm-link ... python tunnel_manager.py
#       - tunnel 1 mm-tunnelclient <REMOTE_PUBLIC_IP> <PORT> <CLIENT_PRIV> <SERVER_PRIV> --ingress-log=... --egress-log=...
#       - tunnel 1 iperf -Z bbr-a -c <SERVER_PRIV> -t 5

#     最后：scp 拉回远端的 datalink/acklink egress/ingress（merge_all 需要）
#     """
#     LOG_DIR.mkdir(parents=True, exist_ok=True)

#     # 远端准备目录
#     ssh_run(REMOTE_HOST, REMOTE_SSH_PORT, REMOTE_SSH_USER, f"mkdir -p -- {REMOTE_LOG_DIR}")

#     # ---- 1) 远端启动 tsm ----
#     tsm = SSHManager(
#         "tsm",
#         host=REMOTE_HOST,
#         ssh_port=REMOTE_SSH_PORT,
#         user=REMOTE_SSH_USER,
#         remote_cmd=f"PYTHONUNBUFFERED=1 python -u {REMOTE_TMAN_PATH}",
#     )


#     tcm_cmd = [
#         "python3", LOCAL_TMAN_PATH,
#     ]
#     tcm = Manager("tcm", tcm_cmd)

#     # ---- 3) 远端创建 mm-tunnelserver + 解析它吐出来的 mm-tunnelclient 行 ----
#     remote_datalink_ing = f"{REMOTE_LOG_DIR}/bbr-adapt_datalink_run1_flow1.log.ingress"
#     remote_acklink_egr  = f"{REMOTE_LOG_DIR}/bbr-adapt_acklink_run1_flow1.log.egress"

#     tsm.send(
#         "tunnel 1 mm-tunnelserver "
# #        "--interface=eth0 "
#         f"--ingress-log={remote_datalink_ing} "
#         f"--egress-log={remote_acklink_egr}"
#     )
#     tsm.send("tunnel 1 readline")

#     # 等远端输出：mm-tunnelclient <host> <port> <client_ip> <server_ip>
#     client_priv = None
#     server_priv = None
#     server_port = None

#     pat = re.compile(r"mm-tunnelclient\s+\S+\s+(\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)")
#     line = ""
#     for _ in range(300):
#         s = tsm.read_stdout_line(timeout=0.4)
#         if not s:
#             continue
#         if "mm-tunnelclient" not in s:
#             continue
#         line = s.strip()
#         m = pat.search(line)
#         if m:
#             server_port = m.group(1)
#             client_priv = m.group(2)
#             server_priv = m.group(3)
#             break

#     # 兜底（实在解析不到就用你之前日志风格的示例）
#     if not (server_port and client_priv and server_priv):
#         print(f"[WARN] 未能从远端输出解析 mm-tunnelclient 行：{line!r}，使用兜底参数")
#         server_port = server_port or "46512"
#         client_priv = client_priv or "100.64.0.2"
#         server_priv = server_priv or "100.64.0.1"

#     # ---- 4) 本地创建 mm-tunnelclient（连接远端公网 IP:port）----
#     local_acklink_ing = str(LOG_DIR / "bbr-adapt_acklink_run1_flow1.log.ingress")
#     local_datalink_egr = str(LOG_DIR / "bbr-adapt_datalink_run1_flow1.log.egress")

#     tcm.send(
#         "tunnel 1 mm-tunnelclient "
#         f"{REMOTE_HOST} {server_port} {client_priv} {server_priv} "
#         f"--ingress-log={local_acklink_ing} "
#         f"--egress-log={local_datalink_egr}"
#     )
    
#     # ---- 5) 远端 iperf server，本地 iperf client ----
#     tsm.send("tunnel 1 iperf -s")
#     tcm.send(f"tunnel 1 iperf -Z {IPERF_CC} -c {server_priv} -t {IPERF_TIME_S} -P 10")
#     sleep(IPERF_TIME_S + 1)

#     # ---- 6) 停止两边 tunnel_manager ----
#     # tsm.send("tunnel 1 pkill -9 iperf")
#     tsm.halt()
#     tcm.halt()

#     try:
#        ssh_run(
#         REMOTE_HOST,
#         REMOTE_SSH_PORT,
#         REMOTE_SSH_USER,
#         "pkill -9 iperf || true"
#     )
#     except Exception as e:
#         print(f"[WARN] remote pkill iperf failed: {e}")
    
#     # ---- 7) scp 拉回远端 tunnel 日志到本地 LOG_DIR（merge_all 要这些文件）----
#     scp_from(REMOTE_HOST, REMOTE_SSH_PORT, REMOTE_SSH_USER,
#              remote_datalink_ing, str(LOG_DIR / Path(remote_datalink_ing).name))
#     scp_from(REMOTE_HOST, REMOTE_SSH_PORT, REMOTE_SSH_USER,
#              remote_acklink_egr, str(LOG_DIR / Path(remote_acklink_egr).name))
#     # sleep(5)

# # =========================
# # 统计：parse + merge（你原来的逻辑）
# # =========================

# def parse_mm_link_log(logfile: str):
#     arrivals = {}
#     departures = {}
#     delays = {}

#     first_departure_ts = {}
#     last_departure_ts = {}

#     total_arrivals = 0
#     total_departures = 0
#     total_delays = []

#     total_first_departure_ts = None
#     total_last_departure_ts = None

#     with open(logfile, "r") as f:
#         for line in f:
#             line = line.strip()
#             if not line or line.startswith("#"):
#                 continue

#             items = line.split()
#             ts = float(items[0])
#             event = items[1]
#             bytes_ = int(items[2])
#             bits = bytes_ * 8

#             if event == "+":
#                 flow_id = int(items[3]) if len(items) == 4 else 0
#                 arrivals[flow_id] = arrivals.get(flow_id, 0) + bits
#                 total_arrivals += bits

#             elif event == "-":
#                 if len(items) == 5:
#                     delay = float(items[3])
#                     flow_id = int(items[4])
#                 else:
#                     delay = float(items[3])
#                     flow_id = 0

#                 departures[flow_id] = departures.get(flow_id, 0) + bits
#                 delays.setdefault(flow_id, []).append(delay)

#                 if flow_id not in first_departure_ts:
#                     first_departure_ts[flow_id] = ts
#                     last_departure_ts[flow_id] = ts
#                 else:
#                     first_departure_ts[flow_id] = min(first_departure_ts[flow_id], ts)
#                     last_departure_ts[flow_id] = max(last_departure_ts[flow_id], ts)

#                 total_first_departure_ts = ts if total_first_departure_ts is None else min(total_first_departure_ts, ts)
#                 total_last_departure_ts = ts if total_last_departure_ts is None else max(total_last_departure_ts, ts)

#                 total_departures += bits
#                 total_delays.append(delay)

#             else:
#                 continue

#     result = {}
#     per_flow = {}
#     flow_ids = set(arrivals.keys()) | set(departures.keys())

#     for fid in flow_ids:
#         a = arrivals.get(fid, 0)
#         d = departures.get(fid, 0)

#         loss = (1.0 - float(d) / float(a)) if a > 0 else None

#         if fid in delays and delays[fid]:
#             # 兼容旧 numpy：用 interpolation 参数
#             p95 = float(np.percentile(delays[fid], 95, interpolation="nearest"))
#         else:
#             p95 = None

#         if fid in departures and fid in first_departure_ts and first_departure_ts[fid] != last_departure_ts[fid]:
#             duration_us = 1000.0 * (last_departure_ts[fid] - first_departure_ts[fid])
#             throughput_Mbps = float(d) / duration_us
#         else:
#             throughput_Mbps = None

#         per_flow[fid] = {
#             "arrivals_bits": a,
#             "departures_bits": d,
#             "loss_rate": loss,
#             "delay_p95_ms": p95,
#             "throughput_Mbps": throughput_Mbps,
#         }

#     total_loss = (1.0 - float(total_departures) / float(total_arrivals)) if total_arrivals > 0 else None
#     total_delay_p95 = float(np.percentile(total_delays, 95, interpolation="nearest")) if total_delays else None

#     if (total_first_departure_ts is not None and
#             total_last_departure_ts is not None and
#             total_first_departure_ts != total_last_departure_ts):
#         total_duration_us = 1000.0 * (total_last_departure_ts - total_first_departure_ts)
#         total_throughput_Mbps = float(total_departures) / total_duration_us
#     else:
#         total_throughput_Mbps = None

#     result["flows"] = per_flow
#     result["total_arrivals_bits"] = total_arrivals
#     result["total_departures_bits"] = total_departures
#     result["loss_rate"] = total_loss
#     result["delay_p95_ms"] = total_delay_p95
#     result["throughput"] = total_throughput_Mbps
#     return result


# def merge_all():
#     BASE = Path("/home/bpq/src/bopt")
#     MERGE = BASE / "merge.py"
#     LOG = BASE / "log"

#     datalink_ing = LOG / "bbr-adapt_datalink_run1_flow1.log.ingress"
#     datalink_egr = LOG / "bbr-adapt_datalink_run1_flow1.log.egress"
#     acklink_ing = LOG / "bbr-adapt_acklink_run1_flow1.log.ingress"
#     acklink_egr = LOG / "bbr-adapt_acklink_run1_flow1.log.egress"

#     datalink_merged = LOG / "datalink_merged.log"
#     acklink_merged = LOG / "acklink_merged.log"

#     final_datalink = LOG / "bbr-adapt_datalink_run1.log"
#     final_acklink = LOG / "bbr-adapt_acklink_run1.log"

#     def run(cmd_list):
#         subprocess.check_call(cmd_list)

#     run(["python3", str(MERGE), "single", "-i", str(datalink_ing), "-e", str(datalink_egr), "-o", str(datalink_merged)])
#     run(["python3", str(MERGE), "single", "-i", str(acklink_ing), "-e", str(acklink_egr), "-o", str(acklink_merged)])

#     run(["python3", str(MERGE), "multiple", "-o", str(final_datalink), str(datalink_merged)])
#     run(["python3", str(MERGE), "multiple", "-o", str(final_acklink), str(acklink_merged)])


# def run_iperf():
#     _need_sshpass()
#     simulate_remote_mmserver_and_local_client()
#     merge_all()

#     final_log = str(LOG_DIR / "bbr-adapt_datalink_run1.log")
#     r = parse_mm_link_log(final_log)
#     return r


# if __name__ == "__main__":
#     res = run_iperf()
#     print(res)
