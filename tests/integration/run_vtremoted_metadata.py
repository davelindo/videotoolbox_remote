#!/usr/bin/env python3
"""Check that asynchronous transcode associates each caption with its own picture."""

import argparse
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time

from run_transport_regressions import hello, message, read_message, string

ROOT = Path(__file__).resolve().parents[2]
COUNT = 12


def fixture(ffmpeg, ffprobe, directory):
    source = directory / "clip.h264"
    subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                    "testsrc2=size=160x90:rate=12", "-frames:v", str(COUNT),
                    "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast",
                    "-bf", "0", "-g", "24", "-f", "h264", str(source)], check=True, timeout=30)
    sizes = subprocess.check_output([ffprobe, "-v", "error", "-show_entries", "packet=size",
                                     "-of", "csv=p=0", str(source)], timeout=15)
    with source.open("rb") as stream:
        packets = [stream.read(int(size)) for size in sizes.splitlines()]
        assert len(packets) == COUNT and not stream.read(1)
    return packets


def check(peer, packets, paired, trim):
    peer.sendall(hello())
    kind, ack = read_message(peer)
    assert kind == 2 and ack[0] == 0
    opts = {"mode": "transcode", "out_codec": "h264", "bitrate": "150000",
            "max_b_frames": "0", "decode_async": "1", "packet_ack.v1": "1"}
    if trim:
        opts.update(presentation_start_pts="3", presentation_end_pts="9")
    config = struct.pack(">IIBIIIIH", 160, 90, 1, 1, 12, 12, 1, len(opts))
    config += b"".join(string(k) + string(v) for k, v in opts.items())
    # The first Annex B access unit includes both parameter sets.
    config += struct.pack(">I", len(packets[0])) + packets[0]
    peer.sendall(message(3, config))
    kind, ack = read_message(peer)
    assert kind == 4 and ack[0] == 0, (kind, ack[:128])
    for index, packet in enumerate(packets):
        pts = index | 1 if paired else index
        header = struct.pack(">qqqII", pts, index, 1, int(index == 0), len(packet))
        marker = struct.pack(">BIIBBB", 1, 23, 3, 252, 128, index)  # AV_PKT_DATA_A53_CC
        peer.sendall(message(6, header + packet + marker))
    peer.sendall(message(7))
    tags = []
    accepted = 0
    while True:
        kind, body = read_message(peer)
        if kind == 8:
            assert not body
            break
        if kind == 12:
            accepted += 1
            continue
        assert kind == 6, (kind, body[:128])
        size = struct.unpack_from(">I", body, 28)[0]
        data = body[32 + size:]
        if data:
            assert struct.unpack(">BIIBB", data[:-1]) == (1, 23, 3, 252, 128)
        tags.append(data[-1] if data else None)
    expected = [i for i in range(COUNT) if not trim or 3 <= (i | 1 if paired else i) < 9]
    assert accepted == COUNT and tags == expected, (accepted, tags, expected)
    print(f"PASS paired={paired} trim={trim} accepted={accepted} retained={len(tags)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon", default=os.getenv("VTREMOTED", str(ROOT / "vtremoted/.build/release/vtremoted")))
    parser.add_argument("--fixture-ffmpeg", default=os.getenv("FFMPEG_LOCAL_BIN", "ffmpeg"))
    parser.add_argument("--ffprobe", default=os.getenv("FFPROBE", "ffprobe"))
    args = parser.parse_args()
    directory = Path(tempfile.mkdtemp(prefix="vtremote-metadata-"))
    print(f"Logs and generated samples: {directory}", flush=True)
    packets = fixture(args.fixture_ffmpeg, args.ffprobe, directory)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    with (directory / "daemon.log").open("w") as log:
        server = subprocess.Popen([args.daemon, "--listen", f"127.0.0.1:{port}"], stdout=log, stderr=log)
        try:
            for paired, trim in ((False, False), (True, False), (True, True)):
                for _ in range(100):
                    try:
                        peer = socket.create_connection(("127.0.0.1", port), timeout=10)
                        break
                    except ConnectionRefusedError:
                        if server.poll() is not None:
                            raise RuntimeError("daemon failed to start")
                        time.sleep(0.05)
                else:
                    raise TimeoutError("daemon did not listen")
                with peer:
                    check(peer, packets, paired, trim)
            # DONE is sent before the session teardown emits its final stats.
            deadline = time.monotonic() + 5
            while (directory / "daemon.log").read_text().count("SUMMARY mode=transcode ") < 3:
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("daemon did not finish three sessions")
                time.sleep(0.02)
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
