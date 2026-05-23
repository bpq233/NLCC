#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import argparse
import heapq

############################################################
# Detect new mahimahi log format
############################################################

def is_new_mahimahi_format(line: str) -> bool:
    """
    New format examples:
        40 # 1504
        40 + 80
        41 - 80 1
    """
    parts = line.strip().split()
    return len(parts) >= 2 and parts[1] in ('#', '+', '-')


############################################################
# Convert new mahimahi format -> old Pantheon format
# Output fields: (timestamp, capacity, queue, drops)
############################################################

def convert_new_mahimahi_to_old_format(lines):
    result = []

    for line in lines:
        line = line.strip()
        if not line or line.startswith('#'):
            continue

        parts = line.split()

        # t # cap
        if parts[1] == '#':
            ts = float(parts[0])
            cap = int(parts[2])
            queue = 0
            drops = 0
            result.append((ts, cap, queue, drops))

        # t - n drops
        elif parts[1] == '-':
            ts = float(parts[0])
            drops = int(parts[3]) if len(parts) >= 4 else 0
            result.append((ts, 0, 0, drops))

        # t + size (send event) → ignored
        elif parts[1] == '+':
            continue

    return result


############################################################
# Parse old mahimahi log line
############################################################

def parse_old_mahimahi_line(line):
    parts = line.strip().split()
    if len(parts) != 4:
        return None
    return (float(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]))


############################################################
# Single mode hepler functions
############################################################

def parse_arguments():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest='mode')

    single_parser = subparsers.add_parser('single')
    single_parser.add_argument('-i', required=True)
    single_parser.add_argument('-e', required=True)
    single_parser.add_argument('-o', required=True)

    multiple_parser = subparsers.add_parser('multiple')
    multiple_parser.add_argument('--link-log')
    multiple_parser.add_argument('tunnel_logs', nargs='+')
    multiple_parser.add_argument('-o', required=True)

    return parser.parse_args()


############################################################
# SINGLE MODE (Pantheon original)
############################################################

def parse_line(line):
    ts, uid, size = line.split('-')
    return (float(ts), int(uid), int(size))


def single_mode(args):
    recv_log = open(args.i, encoding='utf-8')
    send_log = open(args.e, encoding='utf-8')
    output_log = open(args.o, 'w', encoding='utf-8')

    line = send_log.readline()
    if not line:
        sys.exit('Warning: egress log is empty\n')

    send_init_ts = float(line.rsplit(':', 1)[-1])
    recv_init_ts = float(recv_log.readline().rsplit(':', 1)[-1])

    min_init_ts = min(send_init_ts, recv_init_ts)
    send_cal = send_init_ts - min_init_ts
    recv_cal = recv_init_ts - min_init_ts

    output_log.write('# init timestamp: %.3f\n' % min_init_ts)

    send_pkts = {}
    for line in send_log:
        (ts, uid, size) = parse_line(line)
        send_pkts[uid] = (ts + send_cal, size)

    # reset send file pointer
    send_log.seek(0)
    send_log.readline()

    recv_l = recv_log.readline()
    send_l = send_log.readline()

    if send_l:
        (send_ts, send_uid, send_size) = parse_line(send_l)
    if recv_l:
        (recv_ts, recv_uid, recv_size) = parse_line(recv_l)

    while send_l or recv_l:
        send_ts_cal = send_ts + send_cal if send_l else None
        recv_ts_cal = recv_ts + recv_cal if recv_l else None

        if send_l and (not recv_l or send_ts_cal <= recv_ts_cal):
            output_log.write('%.3f + %s\n' % (send_ts_cal, send_size))
            send_l = send_log.readline()
            if send_l:
                (send_ts, send_uid, send_size) = parse_line(send_l)
        else:
            (paired_ts, paired_size) = send_pkts[recv_uid]
            delay = recv_ts_cal - paired_ts
            output_log.write('%.3f - %s %.3f\n' %
                             (recv_ts_cal, recv_size, delay))
            recv_l = recv_log.readline()
            if recv_l:
                (recv_ts, recv_uid, recv_size) = parse_line(recv_l)

    recv_log.close()
    send_log.close()
    output_log.close()


############################################################
# MULTIPLE MODE (Pantheon original + new trace support)
############################################################

def multiple_mode(args):
    tunnel_logs = [open(x, encoding='utf-8') for x in args.tunnel_logs]

    parsed_tunnel = []
    init_ts_list = []

    # Read init timestamps for each tunnel
    for f in tunnel_logs:
        first_line = ""
        while True:
            l = f.readline()
            if not l:
                sys.exit("Tunnel log empty")
            if l.startswith("# init timestamp"):
                first_line = l
                break

        init_ts = float(first_line.split(":")[1])
        init_ts_list.append(init_ts)
        parsed_tunnel.append(f)

    # Parse link log
    link_events = []
    if args.link_log:
        raw = open(args.link_log, encoding='utf-8').read().splitlines()

        if any(is_new_mahimahi_format(l) for l in raw):
            link_events = convert_new_mahimahi_to_old_format(raw)
        else:
            for l in raw:
                if l.startswith('#'): 
                    continue
                ev = parse_old_mahimahi_line(l)
                if ev:
                    link_events.append(ev)

    # Compute global init timestamp
    if link_events:
        min_init_ts = min(init_ts_list + [link_events[0][0]])
    else:
        min_init_ts = min(init_ts_list)

    # Output file
    out = open(args.o, "w", encoding='utf-8')
    out.write("# init timestamp: %.3f\n" % min_init_ts)

    heap = []

    # Add link events
    for (ts, cap, q, d) in link_events:
        heapq.heappush(heap, (ts - min_init_ts, -1,
                              (ts - min_init_ts, cap, q, d)))

    # Add tunnel events
    for idx, f in enumerate(tunnel_logs):
        for line in f:
            if line.startswith('#'):
                continue
            parts = line.strip()
            if not parts:
                continue

            ts = float(parts.split()[0])
            heapq.heappush(heap, (ts - init_ts_list[idx], idx, parts))

    # Merge output
    while heap:
        ts, idx, payload = heapq.heappop(heap)

        if idx == -1:
            # link
            ts2, cap, q, d = payload
            out.write("%.3f %d %d %d\n" % (ts2, cap, q, d))
        else:
            # tunnel
            out.write("%s %d\n" % (payload, idx + 1))

    out.close()


############################################################
# ENTRY
############################################################

if __name__ == '__main__':
    args = parse_arguments()
    if args.mode == 'single':
        single_mode(args)
    else:
        multiple_mode(args)
