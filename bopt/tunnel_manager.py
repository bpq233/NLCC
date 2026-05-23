#!/usr/bin/env python3

import os
from os import path
import sys
import signal
from subprocess import Popen, PIPE


# ----------- Utilities (replacement for helpers.utils) ---------------

def kill_proc_group(proc):
    """Kill a whole process group cleanly."""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        pass


# ------------------------------ MAIN ---------------------------------

def main():
    prompt = ''
    procs = {}

    def stop_signal_handler(signum, frame):
        for tun_id, proc in list(procs.items()):
            kill_proc_group(proc)
        sys.exit(f'tunnel_manager: caught signal {signum} and cleaned up\n')

    signal.signal(signal.SIGINT, stop_signal_handler)
    signal.signal(signal.SIGTERM, stop_signal_handler)

    sys.stdout.write('tunnel manager is running\n')
    sys.stdout.flush()

    while True:
        input_cmd = sys.stdin.readline()
        if not input_cmd:
            break

        input_cmd = input_cmd.strip()
        if not input_cmd:
            continue

        if prompt:
            sys.stderr.write(prompt + ' ')
        sys.stderr.write(input_cmd + '\n')
        sys.stderr.flush()

        cmd = input_cmd.split()
        if not cmd:
            continue

        if cmd[0] == 'tunnel':
            if len(cmd) < 3:
                sys.stderr.write('error: usage: tunnel ID CMD...\n')
                sys.stderr.flush()
                continue

            try:
                tun_id = int(cmd[1])
            except ValueError:
                sys.stderr.write('error: usage: tunnel ID CMD...\n')
                sys.stderr.flush()
                continue

            cmd_to_run = ' '.join(cmd[2:])

            if cmd[2] in ('mm-tunnelclient', 'mm-tunnelserver', '/bin/bash'):
                # expand env variables
                cmd_list = path.expandvars(cmd_to_run).split()

                # expand ~ for logs
                for i in range(len(cmd_list)):
                    if '--ingress-log=' in cmd_list[i] or '--egress-log=' in cmd_list[i]:
                        key, val = cmd_list[i].split('=', 1)
                        cmd_list[i] = key + '=' + path.expanduser(val)

                procs[tun_id] = Popen(
                    cmd_list,
                    stdin=PIPE,
                    stdout=PIPE,
                    preexec_fn=os.setsid
                )

            elif cmd[2] == 'python' or cmd[2] == 'iperf':
                if tun_id not in procs:
                    sys.stderr.write('error: run tunnel client/server first\n')
                    sys.stderr.flush()
                    continue

                proc = procs[tun_id]
                try:
                    proc.stdin.write((cmd_to_run + '\n').encode())
                    proc.stdin.flush()
                except BrokenPipeError:
                    sys.stderr.write(f'error: tunnel {tun_id} stdin closed\n')
                    sys.stderr.flush()

            elif cmd[2] == 'readline':
                if tun_id not in procs:
                    sys.stderr.write('error: run tunnel client/server first\n')
                    sys.stderr.flush()
                    continue

                line = procs[tun_id].stdout.readline()
                if line:
                    sys.stdout.write(line.decode(errors='replace'))
                sys.stdout.flush()

            else:
                sys.stderr.write('unknown tunnel command: %s\n' % cmd_to_run)
                sys.stderr.flush()
                continue

        elif cmd[0] == 'prompt':
            if len(cmd) != 2:
                sys.stderr.write('error: usage: prompt STR\n')
                sys.stderr.flush()
                continue
            prompt = cmd[1]

        elif cmd[0] == 'halt':
            for tun_id, proc in list(procs.items()):
                kill_proc_group(proc)
            sys.exit(0)

        else:
            sys.stderr.write('unknown command: %s\n' % input_cmd)
            sys.stderr.flush()


if __name__ == '__main__':
    main()
