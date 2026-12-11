#!/usr/bin/env python3
"""Loopback test relay. Delay media replies or pace each direction independently."""

import argparse
from contextlib import contextmanager, suppress
import socket
import socketserver
import struct
import subprocess
import threading
import time

from run_transport_regressions import read_exact


def forward(source, sink, delay, mbps):
    # Read only the envelope. Stream large frames in bounded chunks, including
    # when TCP splits a header or coalesces multiple replies.
    try:
        while True:
            header = read_exact(source, 12)
            magic, version, kind, remaining = struct.unpack(">IHHI", header)
            if magic != 0x56545231 or version != 1:
                raise ValueError("unexpected VTR header")
            if delay and kind in (5, 6):
                time.sleep(delay)
            sink.sendall(header)
            deadline = time.monotonic()
            while remaining:
                part = source.recv(min(remaining, 256 * 1024))
                if not part:
                    return
                if mbps:
                    deadline += len(part) * 8 / (mbps * 1e6)
                    wait = deadline - time.monotonic()
                    if wait > 0:
                        time.sleep(wait)
                sink.sendall(part)
                remaining -= len(part)
    except (ConnectionError, TimeoutError, EOFError):
        pass
    finally:
        with suppress(OSError):
            sink.shutdown(socket.SHUT_WR)


@contextmanager
def relay(host, port, delay_ms=0, mbps=None):
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            with socket.create_connection((host, port), 30) as upstream:
                for peer in (self.request, upstream):
                    peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    peer.settimeout(30)
                upload = threading.Thread(target=forward, args=(self.request, upstream, 0, mbps))
                upload.start()
                try:
                    forward(upstream, self.request, delay_ms / 1000, mbps)
                finally:
                    with suppress(OSError):
                        self.request.shutdown(socket.SHUT_RD)
                    upload.join()

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--delay-ms", type=float, required=True)
    parser.add_argument("command", nargs="+")
    args = parser.parse_args()
    if args.delay_ms < 0 or "{port}" not in args.command:
        parser.error("pass a nonnegative delay and a command with a {port} argument")
    with relay(args.host, args.port, args.delay_ms) as port:
        command = [str(port) if item == "{port}" else item for item in args.command]
        raise SystemExit(subprocess.call(command))
