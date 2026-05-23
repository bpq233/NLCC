#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
高并发多线程 HTTP 动态对象服务器。

不需要提前创建文件。
客户端通过 size 参数指定请求大小。

启动示例：
    python3 server.py --host 0.0.0.0 --port 8060 --threads 512 --backlog 8192 --quiet

Mahimahi 内部访问：
    http://$MAHIMAHI_BASE:8060/obj?size=1048576&flow=1
"""

import argparse
import socket
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer
from urllib.parse import urlparse, parse_qs


CHUNK = b"\0" * (64 * 1024)


class ThreadPoolHTTPServer(TCPServer):
    allow_reuse_address = True

    def __init__(self, server_address, RequestHandlerClass, threads=256, backlog=8192, quiet=False):
        self.request_queue_size = backlog
        self.quiet = quiet
        self.executor = ThreadPoolExecutor(max_workers=threads)
        self.threads = threads
        super().__init__(server_address, RequestHandlerClass)

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        try:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass

        super().server_bind()

    def process_request(self, request, client_address):
        """
        把每个连接提交到线程池。
        """
        self.executor.submit(self.process_request_thread, request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)

    def handle_error(self, request, client_address):
        exc_type, exc, tb = sys.exc_info()

        if exc_type in (
            ConnectionResetError,
            BrokenPipeError,
            ConnectionAbortedError,
        ):
            return

        super().handle_error(request, client_address)

    def server_close(self):
        super().server_close()
        self.executor.shutdown(wait=True)


class DynamicObjectHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()

        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass

    def finish(self):
        try:
            super().finish()
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass

    def log_message(self, fmt, *args):
        if getattr(self.server, "quiet", False):
            return

        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path == "/":
            self.send_text(
                "Dynamic object server is running.\n"
                "Use /obj?size=BYTES&flow=ID\n"
            )
            return

        if parsed.path != "/obj":
            self.send_error(404, "use /obj?size=BYTES")
            return

        qs = parse_qs(parsed.query)

        try:
            size = int(qs.get("size", ["0"])[0])
        except ValueError:
            self.send_error(400, "size must be integer bytes")
            return

        if size < 0:
            self.send_error(400, "size must be >= 0")
            return

        flow_id = qs.get("flow", ["-"])[0]

        start = time.monotonic()

        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Flow-Id", flow_id)
        self.end_headers()

        self.close_connection = True

        remain = size
        sent = 0

        try:
            while remain > 0:
                n = min(remain, len(CHUNK))
                self.wfile.write(CHUNK[:n])
                remain -= n
                sent += n

        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

        finally:
            elapsed = time.monotonic() - start

            if not getattr(self.server, "quiet", False):
                self.log_message(
                    "flow=%s client=%s size=%d sent=%d elapsed=%.6f",
                    flow_id,
                    self.client_address[0],
                    size,
                    sent,
                    elapsed,
                )

    def send_text(self, text: str):
        data = text.encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

        self.close_connection = True

        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8060)
    parser.add_argument("--threads", type=int, default=512)
    parser.add_argument("--backlog", type=int, default=8192)
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--thread-stack-kb",
        type=int,
        default=256,
        help="reduce per-thread stack memory, default 256 KB",
    )

    args = parser.parse_args()

    if args.thread_stack_kb > 0:
        threading.stack_size(args.thread_stack_kb * 1024)

    httpd = ThreadPoolHTTPServer(
        (args.host, args.port),
        DynamicObjectHandler,
        threads=args.threads,
        backlog=args.backlog,
        quiet=args.quiet,
    )

    print(f"Multithread dynamic server listening on http://{args.host}:{args.port}")
    print(f"threads={args.threads}")
    print(f"backlog={args.backlog}")
    print(f"quiet={args.quiet}")
    print(f"Example: http://127.0.0.1:{args.port}/obj?size=1048576")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nserver stopped")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()