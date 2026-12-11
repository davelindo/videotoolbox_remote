#!/usr/bin/env python3
"""Measure raw upload and remote decode return on a representative video sample."""

import argparse
from contextlib import nullcontext
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

from bench_sustained import probe, reap
from media_relay import relay

WIRES = ("none", "lz4", "zstd")


def recommend(results, target):
    # Leave some room for scheduling jitter. With a tight budget prefer the
    # fastest measured option and identify it as marginal in the report.
    comfortable = [row for row in results if row["fps"] >= target * 1.1]
    if comfortable:
        return min(comfortable, key=lambda row: row["cpu_ms"])
    fastest = max(results, key=lambda row: row["fps"], default=None)
    return fastest if fastest and fastest["fps"] >= target else None


def remote_options(endpoint, wire):
    return ["-vt_remote_host", endpoint, "-vt_remote_wire_compression", wire]


def measure(args, sample, info, raw, direction, wire, endpoint):
    directory = sample.parent
    output = directory / "encoded.mkv"
    progress = directory / "progress"
    log = directory / "ffmpeg.log"
    common = [args.ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-nostats", "-xerror",
              "-y", "-progress", str(progress)]
    remote = remote_options(endpoint, wire)
    if direction == "upload":
        size = f"{info['width']}x{info['height']}"
        encode = ["-c:v", "hevc_videotoolbox_remote", *remote, "-bf", "0", "-b:v", "8M"]
        command = [*common, "-f", "rawvideo", "-pixel_format", args.format, "-video_size", size,
                   "-framerate", str(args.fps), "-i", str(raw), *encode, str(output)]
    else:
        decode = ["-c:v", info["codec_name"] + "_videotoolbox_remote", *remote]
        command = [*common, *decode, "-i", str(sample), "-map", "0:v:0", "-fps_mode", "passthrough",
                   "-c:v", "wrapped_avframe", "-f", "null", "-"]
    progress.unlink(missing_ok=True)
    with log.open("w") as stream:
        start = time.monotonic()
        process = subprocess.Popen(command, stderr=stream)
        usage = reap(process, timeout=180)
        elapsed = time.monotonic() - start
    text = log.read_text()
    counts = re.findall(r"^frame=(\d+)$", progress.read_text() if progress.exists() else "", re.M)
    if usage["exit_code"] or not counts or int(counts[-1]) != args.frames:
        raise ValueError("incomplete FFmpeg run\n" + "\n".join(text.splitlines()[-5:]))
    stats = re.findall(r"VT remote (?:decode )?summary: .*?frames=(\d+) .*?bytes_in=(\d+) bytes_out=(\d+)", text)
    if not stats or int(stats[-1][0]) != args.frames:
        raise ValueError("missing complete remote frame accounting")
    if direction == "upload":
        result = probe(args.ffprobe, str(output))
        if int(result["nb_read_frames"]) != args.frames or result["codec_name"] != "hevc":
            raise ValueError("encoded video failed independent frame count")
    elif not re.search(r"Video: wrapped_avframe,\s*" + args.format + r"\b", text):
        raise ValueError(f"remote decoder did not return {args.format}")
    total = int(stats[-1][1 if direction == "upload" else 2])
    return dict(wire=wire, fps=args.frames / elapsed, cpu_ms=usage["cpu_seconds"] * 1000 / args.frames,
                mbps=total * 8 * args.fps / args.frames / 1e6, ratio=raw.stat().st_size / total)


def example(args, direction, codec, wire):
    options = remote_options(args.host, wire)
    if direction == "upload":
        return [args.ffmpeg, "-i", args.input, "-map", "0:v:0", "-pix_fmt", args.format,
                "-c:v", "hevc_videotoolbox_remote", *options, "-bf", "0", "-b:v", "8M", "encoded.mkv"]
    return [args.ffmpeg, "-c:v", codec + "_videotoolbox_remote", *options, "-i", args.input,
            "-map", "0:v:0", "-c:v", "wrapped_avframe", "-f", "null", "-"]


def compare(args, directory):
    sample = directory / "sample.mkv"
    raw = directory / "sample.raw"
    base = [args.ffmpeg, "-nostdin", "-v", "error", "-xerror"]
    subprocess.run([*base, "-i", args.input, "-map", "0:v:0", "-frames:v", str(args.frames),
                    "-c:v", "copy", str(sample)], check=True, timeout=60)
    info = probe(args.ffprobe, str(sample))
    if int(info.get("nb_read_frames", 0)) != args.frames or info["codec_name"] not in ("h264", "hevc"):
        raise ValueError("use a decodable H.264/HEVC clip with at least the requested frame count")
    fmt = "p010le" if "10" in info["pix_fmt"] else "nv12"
    if args.format and args.format != fmt:
        raise ValueError(f"use a matching input for both directions, this clip returns {fmt}")
    args.format = fmt
    subprocess.run([*base, "-i", str(sample), "-fps_mode", "passthrough", "-pix_fmt", fmt,
                    "-threads:v", "1", "-f", "rawvideo", str(raw)], check=True, timeout=90)
    print(f"{info['width']}x{info['height']} {fmt} {args.frames} frames, target {args.fps:g} fps")
    if args.limit_mbps:
        print(f"Test relay limited to {args.limit_mbps:g} Mb/s per direction")
    host, port = args.host.rsplit(":", 1)
    peer = relay(host, int(port), mbps=args.limit_mbps) if args.limit_mbps else nullcontext()
    success = True
    with peer as local_port:
        endpoint = f"127.0.0.1:{local_port}" if local_port else args.host
        for direction in ("upload", "return"):
            explicit = getattr(args, direction + "_wire")
            rows = []
            print(f"\n{direction:8}   fps   headroom  CPU ms/frame  raw/wire  Mb/s at target")
            for wire in (explicit,) if explicit else WIRES:
                try:
                    row = measure(args, sample, info, raw, direction, wire, endpoint)
                except (ValueError, subprocess.CalledProcessError) as error:
                    print(f"{wire:8} unavailable ({error})")
                    continue
                rows.append(row)
                margin = row["fps"] / args.fps - 1
                print(f"{wire:8} {row['fps']:5.1f}  {margin:+8.1%}  {row['cpu_ms']:12.2f}"
                      f"  {row['ratio']:7.2f}x  {row['mbps']:13.1f}", flush=True)
            choice = recommend(rows, args.fps)
            if choice is None:
                print(f"WARNING no successful {direction} setting met the target")
                success = False
            else:
                if choice["fps"] < 1.1 * args.fps:
                    print("WARNING less than 10% headroom")
                print(shlex.join(example(args, direction, info["codec_name"], choice["wire"])))
    return 0 if success else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="test daemon HOST:PORT")
    parser.add_argument("--input", required=True)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--fps", type=float, required=True)
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--format", choices=("nv12", "p010le"), help="require this decoded format")
    parser.add_argument("--upload-wire", choices=WIRES)
    parser.add_argument("--return-wire", choices=WIRES)
    parser.add_argument("--limit-mbps", type=float, help="simulate a slower link with a local relay")
    args = parser.parse_args()
    if args.frames <= 0 or not math.isfinite(args.fps) or args.fps <= 0:
        parser.error("frames and fps must be positive")
    if args.limit_mbps is not None and (not math.isfinite(args.limit_mbps) or args.limit_mbps <= 0):
        parser.error("link limit must be finite and positive")
    scratch = Path(tempfile.gettempdir()).resolve()
    if any((p / ".git").exists() for p in (scratch, *scratch.parents)):
        parser.error("set TMPDIR outside Git")
    with tempfile.TemporaryDirectory(prefix="vtremote-wire-") as name:
        return compare(args, Path(name))


if __name__ == "__main__":
    sys.exit(main())
