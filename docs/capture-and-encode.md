---
title: Remote encoding for any PC
description: "Capture video on a PC and use a Mac for encoding. Send NV12 or P010 frames from cameras, desktop capture and applications over Thunderbolt or fast Ethernet."
---

# Capture here. Encode on your Mac.

Keep capture and your main application on the PC. Send its frames to a Mac's dedicated media hardware for H.264 or HEVC encoding. This works for desktop capture, cameras, recording systems, kiosks, mini PCs, SBCs and video applications that want encoding off the source machine.

The source application sends **NV12 or P010 frames → Mac encoder → H.264 or HEVC packets**. It receives the encoded packets for recording or broadcast and continues to handle audio and output delivery. There is no intermediate video encode on the source PC.

FFmpeg clients run on Linux, Windows and macOS. Start with the [installation guide](getting-started.html), then choose the input your capture application supplies.

## Feed raw NV12 frames

For a 1080p60 NV12 capture or frame producer:

```bash
ffmpeg -f rawvideo -pixel_format nv12 -video_size 1920x1080 -framerate 60 \
  -i capture.nv12 -an \
  -c:v h264_videotoolbox_remote -vt_remote_host "${MAC_HOST}:5555" \
  -vt_remote_wire_compression none -vt_remote_inflight 32 \
  -b:v 8M -g 120 -bf 0 output.mkv
```

Set `MAC_HOST` to the Mac endpoint. Use `pipe:0` instead of `capture.nv12` when your producer writes raw frames to standard input. Set the format, dimensions and frame rate to the frames it supplies. The application can mux or stream the returned packets using its normal output path.

For a Linux capture device that supplies NV12:

```bash
ffmpeg -f v4l2 -input_format nv12 -video_size 1920x1080 -framerate 60 \
  -i /dev/video0 -an \
  -c:v h264_videotoolbox_remote -vt_remote_host "${MAC_HOST}:5555" \
  -vt_remote_wire_compression none -vt_remote_inflight 32 \
  -b:v 8M -g 120 -bf 0 output.mkv
```

## Send 10-bit frames

P010 carries 10-bit 4:2:0 video in 16-bit samples. Use `p010le` and HEVC Main 10:

```bash
ffmpeg -f rawvideo -pixel_format p010le -video_size 3840x2160 -framerate 30 \
  -i capture.p010 -an \
  -c:v hevc_videotoolbox_remote -vt_remote_host "${MAC_HOST}:5555" \
  -vt_remote_wire_compression none -vt_remote_inflight 32 \
  -pix_fmt p010le -profile:v main10 -b:v 20M -g 60 -bf 0 output.mkv
```

## Choose wire compression for the link

On Thunderbolt networking or fast Ethernet, **None** sends raw frames directly and saves the source CPU from compressing them. **LZ4** reduces frame traffic; it is the default in FFmpeg and OBS. The format and frame rate determine the raw payload:

| Video | NV12 | P010 |
| --- | ---: | ---: |
| 1080p60 | 1.49 Gb/s | 2.99 Gb/s |
| 4K30 | 2.99 Gb/s | 5.97 Gb/s |
| 4K60 | 5.97 Gb/s | 11.94 Gb/s |

These are frame payload rates before network headers. NV12 uses 1.5 bytes per pixel; P010 uses 3. Thunderbolt networking presents an IP interface: use the Mac's address on that link as the endpoint.

### Measure your own link

For a file that only needs decode, resize and encoding, start with [packet
transcoding](getting-started.html#packet-transcoding-for-batch-jobs). For live
input or local filters, run this optional check on the source machine. Use a
representative H.264 or HEVC clip at the intended resolution and bit depth.
The example assumes a private test endpoint and Python 3.11+ on Linux or macOS.
Run it from the checkout with the release FFmpeg and ffprobe on your path.

```bash
python3 tests/integration/bench_transport.py --host "${MAC_HOST}:5555" \
  --input sample.mp4 --format nv12 --fps 30 --frames 90
```

Use `--format p010le` with HEVC Main 10. The check prepares a short raw
sample in temporary storage, then tests upload and decoder return separately.
It reports measured fps, headroom, client CPU milliseconds per frame, the
raw-to-wire byte ratio and traffic at the requested rate. Upload timing
excludes local decode. Return timing ends at an FFmpeg frame sink. A real
filter or capture application can add work.

The suggested commands favor the lowest client CPU cost among modes with
at least 10% headroom. A tighter result gets a warning. If no setting keeps
up in either direction the check exits with status 1. Use `--upload-wire none`
or `--return-wire lz4` to pin a direction. `--limit-mbps 480` adds a local
rate-limited relay for a constrained-link experiment. Its overhead is included
in elapsed time and excluded from FFmpeg CPU time. The check leaves client
and server defaults unchanged.

### Compare offline HEVC jobs

Use a short, representative H.264 or HEVC file with progressive 8-bit or
10-bit 4:2:0 video. Choose the comparison that matches the work.

| Existing job | Comparison | What changes |
|---|---|---|
| Remote decode followed by remote encode, with no client video processing | `packet` | The Mac keeps the decoded pictures and returns compressed packets. |
| Local decode followed by raw HEVC upload | `upload` | The encoder allows four outstanding frames instead of sixteen. Use `--inflight` to test another smaller window. |

Both comparisons use the first video stream at its original dimensions,
HEVC Main or Main 10, a 60-frame GOP, zero B frames and a matching target
and maximum bitrate in bits per second. The tool processes the entire sample.
It cannot qualify local filters, presentation windows, audio, subtitles,
HDR conversion or live capture. Keep those operations in the real workflow
and verify the full job separately.

From the source checkout on a Mac with Python 3.11+, build the client and
release daemon, then run the relevant command. Use a new private results
directory outside Git for each comparison.

```bash
python3 tests/integration/qualify_offline.py --compare packet \
  --input sample.mp4 --wire lz4 --bitrate 20000000 \
  --output "$HOME/Benchmarks/packet-comparison"

python3 tests/integration/qualify_offline.py --compare upload \
  --input sample.mp4 --wire lz4 --inflight 4 --bitrate 20000000 \
  --output "$HOME/Benchmarks/upload-comparison"
```

The default starts an isolated daemon for each run. It checks hardware use,
session release, drain and agreement between the two endpoints' byte counts.
For a physical link, run on the Linux or macOS client with
`--host "${MAC_HOST}:5555"` against a dedicated test daemon on a trusted
network. The split path needs two simultaneous slots. Use `--ffmpeg` and
`--ffprobe` to select matching binaries. The client needs the packet summary
support in this checkout. With an external daemon, check hardware, CPU, peak
memory and server timings on the Mac separately.

To simulate constraints, `--limit-mbps` paces each direction of each connection
and `--delay-ms` pauses before each media reply. The relay adds elapsed time.
Its CPU cost is outside the two measured processes. Recheck on the actual link.

The runner alternates the order over three pairs by default. It software-decodes
each output and checks every run against the first baseline. A mismatch in
decoded frames, timestamps, packet sizes, flags, color tags or HEVC configuration
stops the comparison. Temporary video is removed. Keep the logs and JSON
private because they include commands, paths and endpoint details.

Read `comparison.json` alongside the individual runs. Ratios divide the candidate
by the baseline. Lower traffic can leave throughput unchanged when the codec
is already busy. CPU is milliseconds per frame and peak memory is per process.
Server latency runs from submission to completed send. The two split stages
overlap, so adding their percentiles would misstate end-to-end latency.
If any comparable median worsens, the runner flags it and withholds the example
command. Small differences can be noise. A zero exit means the comparison
completed with matching video. Review the resource budget and repeat under
representative load before adopting a setting. Defaults stay unchanged.

### Share a Mac with background jobs

When capture latency matters, try `-re` **before the file input** on competing
FFmpeg conversions. It paces those files at their recorded rate. Leave live
devices on their own clock. Check `server_p95_ms` and `over_budget` in the
encode summary. A stream can average 30 fps while individual frames take
longer than 33 ms to return. The encoder's `-realtime 1` hint alone does
not pace background work.

At log level 2, `vtremoted` reports the requested and effective socket-buffer sizes. The OS can cap the request. On macOS, inspect `sysctl kern.ipc.maxsockbuf` when tuning system buffer limits.

## Filter locally, encode remotely

An existing video input can use remote decode, local filters and remote encode. The two directions can use different compression settings. In the measured 4K filter workflow, **LZ4 for decoded frames returning to Linux and no compression for uploads to the encoder** delivered the highest throughput:

```bash
ffmpeg -c:v h264_videotoolbox_remote \
  -vt_remote_host "${MAC_HOST}:5555" -vt_remote_wire_compression lz4 \
  -i input.mkv -map 0:v:0 -an -vf hflip -fps_mode passthrough \
  -c:v hevc_videotoolbox_remote \
  -vt_remote_host "${MAC_HOST}:5555" -vt_remote_wire_compression none \
  -vt_remote_inflight 32 -pix_fmt nv12 -b:v 20M -g 60 -bf 0 output.mkv
```

For jobs whose video operations run entirely on the Mac, [packet transcoding](getting-started.html#packet-transcoding-for-batch-jobs) sends compressed packets in both directions.

## Use your existing application

- **OBS Studio:** choose a [remote encoder](obs-plugin.html), keep composition, audio and streaming in OBS, and select **Wire Compression → None** for a fast link. H.264 uses NV12; HEVC also supports P010.
- **Stock Linux VA-API applications:** the [VA-API driver](vaapi-driver.html) supplies a remote hardware encoder through the application's existing VA-API output.
- **Custom applications:** the [C SDK]({{ site.repository_url }}/blob/main/vaapi-driver/README.md#experimental-c-sdk) accepts frame uploads and returns encoded packets.

{% include transport-performance.md %}
