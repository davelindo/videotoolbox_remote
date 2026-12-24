#!/usr/bin/env python3
"""Compare one offline HEVC video job with a single change, checking every output."""

import argparse
from contextlib import nullcontext
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import time

from bench_sustained import ROOT, identity, probe, reap, slots_released, start_daemon, summaries
from media_relay import relay


def command(args, route, endpoint, output):
    """Keep the output contract fixed. Only the split baseline needs a raw return."""
    cmd = [args.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-xerror"]
    remote = ["-vt_remote_host", endpoint, "-vt_remote_wire_compression", args.wire]
    if route == "split":
        cmd += ["-c:v", args.codec + "_videotoolbox_remote", *remote]
    cmd += ["-i", str(args.input), "-map", "0:v:0", "-an"]
    if route == "packet":
        host, port = endpoint.rsplit(":", 1)
        fmt = 2 if args.ten_bit else 1
        # Explicit SAR matters even for square pixels (HEVC VUI signaling).
        bsf = (
            f"vtremote_transcode=vt_remote_host={host}:vt_remote_port={port}"
            f":vt_remote_out_codec=hevc:vt_remote_profile={fmt}:vt_remote_pix_fmt={fmt}"
            f":vt_remote_bitrate={args.bitrate}:vt_remote_maxrate={args.bitrate}"
            f":vt_remote_sar_num={args.sar[0]}:vt_remote_sar_den={args.sar[1]}"
            ":vt_remote_gop=60:vt_remote_max_b_frames=0:vt_remote_realtime=0"
            ":vt_remote_allow_sw=0:vt_remote_inflight=16"
        )
        cmd += ["-c:v", "copy", "-bsf:v", bsf]
    else:
        # Packet credits and the raw encoder's outstanding frames are independent.
        depth = args.inflight if route == "candidate" else 16
        cmd += ["-fps_mode", "passthrough", "-c:v", "hevc_videotoolbox_remote", *remote,
                "-vt_remote_inflight", str(depth), "-pix_fmt", "p010le" if args.ten_bit else "nv12",
                "-profile:v", "main10" if args.ten_bit else "main", "-b:v", str(args.bitrate),
                "-maxrate", str(args.bitrate), "-g", "60", "-bf", "0", "-realtime", "0",
                "-allow_sw", "0"]
    return cmd + [str(output)]


def fingerprint(args, output):
    """Compare decoded pictures and timing separately from compressed packet structure."""
    data = subprocess.check_output(
        [args.ffmpeg, "-v", "error", "-nostdin", "-xerror", "-err_detect", "explode",
         "-i", str(output), "-map", "0:v:0", "-fps_mode", "passthrough",
         "-f", "framehash", "-hash", "sha256", "-"], timeout=300)
    rows = [row for row in data.splitlines() if not row.startswith(b"#")]
    info = json.loads(subprocess.check_output(
        [args.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "packet=pts,dts,duration,flags,size:stream=codec_name,profile,level,width,height,pix_fmt,"
         "sample_aspect_ratio,time_base,color_range,color_space,color_transfer,color_primaries,"
         "chroma_location,field_order,extradata_hash:stream_side_data:packet_side_data",
         "-show_data_hash", "sha256", "-of", "json", str(output)], timeout=60))
    if not info.get("streams") or not info.get("packets"):
        raise ValueError(f"missing video or packets in {output}")
    stream = info["streams"][0]
    packets = info["packets"]
    if len(rows) != args.frames or len(packets) != args.frames:
        raise ValueError(f"expected {args.frames} pictures, got {len(rows)} frames and {len(packets)} packets")
    if (stream["codec_name"] != "hevc" or (stream["width"], stream["height"]) != args.size
            or stream.get("profile") != ("Main 10" if args.ten_bit else "Main")
            or stream["pix_fmt"] != ("yuv420p10le" if args.ten_bit else "yuv420p")
            or not stream.get("extradata_hash")):
        raise ValueError(f"unexpected output format or missing HEVC configuration in {output}")
    if any(not {"pts", "dts", "duration", "flags", "size"} <= p.keys() for p in packets):
        raise ValueError(f"incomplete output packet timing in {output}")
    return {
        "stream": stream,
        "frames": hashlib.sha256(b"\n".join(rows)).hexdigest(),
        "packets": hashlib.sha256(json.dumps(packets, sort_keys=True).encode()).hexdigest(),
    }


def expected_modes(route):
    return {"split": ["decode", "encode"], "packet": ["transcode"]}.get(route, ["encode"])


def client_traffic(log, route, frames):
    """Sum both sessions of a split job, excluding empty FFmpeg probes."""
    active = []
    for mode, fields in re.findall(r"VT remote (?:(decode|transcode) )?summary: (.*)", log):
        row = {k: int(v) for k, v in re.findall(r"\b(\w+)=(\d+)\b", fields)}
        if not row.get("frames", row.get("packets_in", 0)):
            continue
        counts = ("packets_in", "packets_out") if mode == "transcode" else ("frames", "packets")
        if (any(row.get(key) != frames for key in counts)
                or not row.get("bytes_in") or not row.get("bytes_out")):
            raise ValueError("incomplete client frame or byte counts")
        active.append((mode or "encode", row))
    if sorted(mode for mode, _ in active) != expected_modes(route):
        raise ValueError("missing or unexpected client summaries, check the FFmpeg build")
    return {"to_mac_bytes": sum(row["bytes_in"] for _, row in active),
            "from_mac_bytes": sum(row["bytes_out"] for _, row in active)}


def server_metrics(log, route, frames, traffic):
    # Probing may create an empty decoder session. Count only sessions with media.
    active = [row for row in summaries(log)[0] if row.get("frames_in", row.get("packets_in", 0))]
    if sorted(row["mode"] for row in active) != expected_modes(route):
        raise ValueError("missing or unexpected active daemon sessions")
    for stage in (["DECODE", "ENCODE"] if route in ("packet", "split") else ["ENCODE"]):
        flags = re.findall(rf"\b{stage} codec=\S+ hardware=(\S+)", log)
        if not flags or any(flag not in ("1", "Optional(1)") for flag in flags):
            raise ValueError(f"unconfirmed hardware {stage.lower()}")
    for row in active:
        if (row.get("frames_in", row.get("packets_in")) != frames
                or row.get("frames_out", row.get("packets_out")) != frames
                or row.get("latency_samples") != frames
                or not {"in", "out", "drain_ms", "server_p95_ms", "server_p99_ms"} <= row.keys()):
            raise ValueError("incomplete daemon accounting or drain")
    if (sum(r["in"] for r in active) != traffic["to_mac_bytes"]
            or sum(r["out"] for r in active) != traffic["from_mac_bytes"]):
        raise ValueError("client and daemon disagree on protocol byte counts")
    metrics = {}
    # Split decode and encode overlap. Neither p95 represents the complete pipeline.
    for row in active:
        for key in ("server_p95_ms", "server_p99_ms", "drain_ms"):
            metrics[f"{row['mode']}_{key}"] = row[key]
    return metrics


def trial(args, route, directory):
    directory.mkdir()
    output = directory / "video.mp4"
    server = None
    try:
        if args.host:
            host, port = args.host.rsplit(":", 1)
            port = int(port)
        else:
            host = "127.0.0.1"
            with (directory / "server.log").open("w") as log:
                server, port = start_daemon(args.daemon, 2, log)
        try:
            peer = (relay(host, port, args.delay_ms, args.limit_mbps)
                    if args.delay_ms or args.limit_mbps else nullcontext())
            with peer as local_port, (directory / "client.log").open("w") as log:
                endpoint = f"127.0.0.1:{local_port}" if local_port else f"{host}:{port}"
                cmd = command(args, route, endpoint, output)
                started = time.monotonic()
                process = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
                client = reap(process)
                seconds = time.monotonic() - started
                if client["exit_code"]:
                    raise ValueError(f"FFmpeg failed, see {directory / 'client.log'}")
            if server and not slots_released(port):
                raise ValueError("daemon did not release session slots")
        finally:
            if server:
                server.terminate()
                usage = reap(server, timeout=5)
        metrics = client_traffic((directory / "client.log").read_text(), route, args.frames)
        if server:
            metrics.update(server_metrics((directory / "server.log").read_text(), route, args.frames, metrics))
            metrics.update(daemon_cpu_ms=usage["cpu_seconds"] * 1000 / args.frames,
                           daemon_peak_mib=usage["peak_rss_bytes"] / 2**20)
        metrics.update(fps=args.frames / seconds, client_cpu_ms=client["cpu_seconds"] * 1000 / args.frames,
                       client_peak_mib=client["peak_rss_bytes"] / 2**20)
        return {"route": route, "command": cmd, "seconds": seconds, "metrics": metrics,
                "output": fingerprint(args, output)}
    finally:
        output.unlink(missing_ok=True)


def summarize(results):
    """Flag observed trade-offs without treating two overlapping stages as one."""
    medians = {
        route: {key: statistics.median(row[key] for row in runs) for key in runs[0]}
        for route, runs in results.items()
    }
    baseline, candidate = medians.values()
    worse = [key for key in baseline if key in candidate and
             (candidate[key] < baseline[key] if key == "fps" else candidate[key] > baseline[key])]
    return {
        "medians": medians,
        "worse": worse,
        "throughput_ratio": candidate["fps"] / baseline["fps"],
        "traffic_ratio": (candidate["to_mac_bytes"] + candidate["from_mac_bytes"])
                         / (baseline["to_mac_bytes"] + baseline["from_mac_bytes"]),
    }


def compare(args):
    routes = ("split", "packet") if args.compare == "packet" else ("baseline", "candidate")
    results = {route: [] for route in routes}
    reference = None
    for repeat in range(args.repeats):
        for route in (routes if repeat % 2 == 0 else reversed(routes)):
            directory = args.output / f"{repeat + 1}-{route}"
            result = trial(args, route, directory)
            (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
            if reference is None:
                reference = result["output"]
            differences = [key for key in reference if reference[key] != result["output"][key]]
            if differences:
                raise ValueError(f"{directory.name} differs from the first baseline in {', '.join(differences)}")
            results[route].append(result["metrics"])
            print(f"{directory.name}  {result['metrics']['fps']:.2f} fps", flush=True)
    summary = summarize(results)
    (args.output / "comparison.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"\nMatched {args.frames} frames per run. Median results for {args.repeats} paired trials.")
    print(f"{'metric':30} {routes[0]:>16} {routes[1]:>16}")
    baseline, candidate = summary["medians"].values()
    for key in {**baseline, **candidate}:
        cells = [f"{m[key]:16,.2f}" if key in m else f"{'-':>16}" for m in (baseline, candidate)]
        print(f"{key:30} {' '.join(cells)}")
    print(f"Throughput ratio {summary['throughput_ratio']:.3f}x")
    print(f"Traffic ratio {summary['traffic_ratio']:.4f}x")
    if args.host:
        print("External daemon. Check hardware, session summaries and daemon resource use on the Mac.")
    if summary["worse"]:
        print("Keep the baseline pending review. Worse observed medians include " + ", ".join(summary["worse"]))
        return
    print("Check the complete job and resource budgets before adopting a change.")
    if not args.host:
        print("Replace MAC_HOST and the port with your test endpoint.")
    print("Candidate video command for a test daemon")
    print(shlex.join(command(args, routes[1], args.host or "MAC_HOST:5555", "candidate.mp4")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", required=True, choices=("packet", "upload"))
    parser.add_argument("--input", required=True, type=Path, help="short representative video sample")
    parser.add_argument("--output", required=True, type=Path, help="new private directory outside Git")
    parser.add_argument("--wire", choices=("none", "lz4", "zstd"), default="lz4")
    parser.add_argument("--inflight", type=int, help="upload candidate depth (default 4, baseline 16)")
    parser.add_argument("--bitrate", type=int, default=20_000_000, help="HEVC target and maximum in bits/s")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--delay-ms", type=float, default=0, help="delay each media reply")
    parser.add_argument("--limit-mbps", type=float, help="pace each connection in each direction")
    parser.add_argument("--ffmpeg", default=str(ROOT / "ffmpeg/ffmpeg"))
    parser.add_argument("--ffprobe", default=str(ROOT / "ffmpeg/ffprobe"))
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--host", help="external test daemon HOST:PORT, client measurements only")
    target.add_argument("--daemon", default=str(ROOT / "vtremoted/.build/release/vtremoted"))
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.input = args.input.resolve()
    if any((p / ".git").exists() for p in (args.output, *args.output.parents)):
        parser.error("keep captures outside Git")
    if args.host is not None and (not re.fullmatch(r"[\w.-]+:[0-9]{1,5}", args.host)
                                  or not 1 <= int(args.host.rsplit(":", 1)[1]) <= 65535):
        parser.error("use a DNS name or IPv4 address and port for the test daemon")
    if args.inflight is not None and (args.compare != "upload" or not 1 <= args.inflight < 16):
        parser.error("--inflight requires an upload comparison and a depth from 1 through 15")
    args.inflight = args.inflight or 4
    if (args.repeats <= 0 or not 0 < args.bitrate < 2**31 or not math.isfinite(args.delay_ms)
            or args.delay_ms < 0 or (args.limit_mbps is not None
                                     and (not math.isfinite(args.limit_mbps) or args.limit_mbps <= 0))):
        parser.error("use positive repeats, bitrate and link limit and a nonnegative delay")
    binaries = {}
    for name in (("ffmpeg", "ffprobe") if args.host else ("ffmpeg", "ffprobe", "daemon")):
        binary = shutil.which(getattr(args, name))
        if not binary:
            parser.error(f"cannot find executable for {name}")
        binaries[name] = identity(binary)
    try:
        info = probe(args.ffprobe, args.input)
    except IndexError:
        parser.error("the sample contains no video stream")
    args.codec = info["codec_name"]
    args.frames = int(info.get("nb_read_frames", 0))
    args.size = (info["width"], info["height"])
    args.ten_bit = info.get("pix_fmt") == "yuv420p10le"
    if (args.codec not in ("h264", "hevc") or args.frames < 1
            or info.get("pix_fmt") not in ("yuv420p", "yuv420p10le")):
        parser.error("use a decodable 8-bit or 10-bit 4:2:0 H.264/HEVC sample")
    sar = info.get("sample_aspect_ratio", "")
    args.sar = sar.split(":") if re.fullmatch(r"[0-9]+:[0-9]+", sar) else ("0", "0")
    args.output.mkdir(parents=True, mode=0o700)
    metadata = {"source": identity(args.input), "binaries": binaries, "stream": info, "settings": vars(args)}
    (args.output / "input.json").write_text(json.dumps(metadata, default=str, indent=2) + "\n")
    compare(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"Offline comparison failed. {error}")
