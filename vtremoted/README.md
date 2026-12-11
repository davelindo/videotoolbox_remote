# vtremoted (macOS server)

`vtremoted` is the macOS daemon that runs VideoToolbox encode/decode on behalf of a remote FFmpeg client.

## Build

From the repository root, use the release target. It passes the active SDK
version and deployment target separately to the linker. Plain SwiftPM builds
can record the deployment target as the SDK version, changing Core Image's
HLG highlight handling on newer systems.

```bash
make build-vtremoted
cd vtremoted
```

The Swift package supports macOS 13 and newer. Building on macOS 27 or with a newer SDK keeps the binary's minimum OS at macOS 13 unless `MACOSX_DEPLOYMENT_TARGET` is explicitly overridden.

LZ4 and Zstd are runtime dependencies for wire compression. Default FFmpeg/OBS clients request LZ4, so install `lz4` for normal compressed sessions and `zstd` if clients use `-vt_remote_wire_compression zstd`.

Startup probes the H.264 encoder and logs failures. Each CONFIGURE validates the requested codec and mode independently.

## Run (foreground)

```bash
# Default is loopback-only (safe). For LAN clients, bind explicitly:
.build/release/vtremoted --listen 0.0.0.0:5555 --log-level 1
```

## Run (as a service)

```bash
./install_launchd.sh --bin /usr/local/bin/vtremoted --listen 0.0.0.0:5555
```

## Transcode mode

The server also supports packet-in/packet-out transcode sessions (decode + encode on the Mac).
From the client, add `-vt_remote_transcode` to a normal VideoToolbox encode command and provide
`-vt_remote_host`. Optional scaling/format conversion is applied on the server.

## Command-line options

| Option | Default | Description |
|--------|---------|-------------|
| `--listen` | `127.0.0.1:5555` | Address and port to listen on |
| `--token` | (none) | Require clients to authenticate with this token (avoid in production; leaks into process listings) |
| `--token-file` | (none) | Read token from a file (recommended) |
| `--token-env` | (none) | Read token from an environment variable |
| `--max-sessions` | `4` | Maximum concurrent sessions, including handshakes |
| `--handshake-timeout` | `10` | Seconds allowed for HELLO/CONFIGURE |
| `--idle-timeout` | `60` | Seconds allowed between messages before disconnect |
| `--max-message-bytes` | `268435456` | Hard cap on any single message body (prevents OOM) |
| `--log-level` | `1` | Verbosity: 0=error, 1=info, 2=debug |
| `--once` | (flag) | Exit after handling one client (for testing) |

## Performance

The server uses the client's VideoToolbox options:

- **PrioritizeEncodingSpeedOverQuality** is set only when the client explicitly passes `-prio_speed 0` or `-prio_speed 1`.
- **RealTime** defaults to disabled; `-realtime 1` requests realtime encoding independently of `-prio_speed`.
- **MaximizePowerEfficiency** defaults to disabled and can be requested with `-power_efficient 1`.
- **AllowFrameReordering** and **MaxFrameDelayCount** follow the requested B-frame count. Hardware may reject the delay hint; it is not a guaranteed pipeline depth.
- **ExpectedFrameRate** comes from the client's framerate.

Use release builds for throughput measurements. Compare the same input, codec,
bitrate, B-frame count and speed/quality settings on the same Mac, and validate
decoded output. See the [integration benchmarks](../tests/integration/README.md)
for sustained measurements and native VideoToolbox comparisons.

## Security notes

* Do not expose this directly to the public internet.
* Prefer token auth (`--token-file`) and/or SSH tunneling.
