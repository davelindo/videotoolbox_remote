#!/usr/bin/env python3
"""Qualify an explicit FFmpeg/daemon pair on a Mac with VideoToolbox hardware."""

import argparse
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CHECKS = ("metadata", "transcode_seek", "hevc_leading_frames", "padded_encode", "hdr_to_sdr")


def inspect_log(path, case):
    log = path.read_text()
    evidence = []
    for stage in ("ENCODE", "DECODE"):
        if case == "padded_encode" and stage == "DECODE":
            continue
        flags = re.findall(rf"\b{stage} codec=\S+ hardware=(\S+)", log)
        if not flags or any(value not in ("1", "Optional(1)") for value in flags):
            raise ValueError(f"{stage} hardware use unconfirmed: {flags}")
        evidence.append(f"{stage.lower()}_hw={len(flags)}")
    if case in ("transcode_seek", "metadata"):
        rows = [dict(re.findall(r"(\w+)=(\S+)", line)) for line in log.splitlines()
                if "SUMMARY mode=transcode " in line and "packets_out=0 " not in line]
        expected = 36 if case == "transcode_seek" else 6
        if not any(int(row["packets_in"]) > int(row["packets_out"]) == expected for row in rows):
            raise ValueError("missing bounded transcode")
        for row in rows:
            if row.get("latency_samples") != row["packets_out"] or "drain_ms" not in row:
                raise ValueError("incomplete retained-picture timing")
    return " ".join(evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--ffprobe", required=True)
    parser.add_argument("--daemon", required=True)
    parser.add_argument("--fixture-ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("requires a Mac with VideoToolbox")
    if sys.flags.optimize:
        parser.error("Python assertions must be enabled")
    scratch = Path(tempfile.gettempdir()).resolve()
    if any((p / ".git").exists() for p in (scratch, *scratch.parents)):
        parser.error("set TMPDIR outside Git for generated media and logs")
    print(f"macOS {platform.mac_ver()[0]} {platform.machine()}", flush=True)
    for name, value in vars(args).items():
        binary = shutil.which(value)
        if not binary:
            parser.error(f"cannot execute {name}")
        option = "--version" if name == "daemon" else "-version"
        version = subprocess.check_output([binary, option], text=True).splitlines()[0]
        with open(binary, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        print(f"{name} {version} sha256={digest}", flush=True)
    env = dict(os.environ, FFMPEG=args.ffmpeg, FFMPEG_BIN=args.ffmpeg, VTREMOTED=args.daemon,
               FFPROBE=args.ffprobe, FFPROBE_LOCAL_BIN=args.ffprobe,
               FIXTURE_FFMPEG=args.fixture_ffmpeg, FFMPEG_LOCAL_BIN=args.fixture_ffmpeg)
    failures = []
    for case in CHECKS:
        if case == "hdr_to_sdr" and int(platform.mac_ver()[0].split(".")[0]) < 15:
            print("SKIP hdr_to_sdr requires macOS 15 or newer")
            continue
        result = subprocess.run([sys.executable, HERE / f"run_vtremoted_{case}.py"],
                                text=True, stdout=subprocess.PIPE, env=env)
        print(result.stdout, end="")
        try:
            result.check_returncode()
            directory = re.search(r"^(?:Logs and generated samples|Results): (.+)$", result.stdout, re.M)
            if not directory:
                raise ValueError("missing run directory")
            evidence = inspect_log(Path(directory[1]) / "daemon.log", case)
            print(f"PASS {case} {evidence}", flush=True)
        except (subprocess.CalledProcessError, ValueError, OSError, KeyError) as error:
            failures.append(case)
            print(f"FAIL {case} {error}", flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
