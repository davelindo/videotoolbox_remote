#!/usr/bin/env bash
set -euo pipefail

# Run the standard integration suite in order.
# Optional env toggles:
#   VTREMOTE_SKIP_SPEED=1     skip speed tests
#   VTREMOTE_RUN_MATRIX=1     include speed matrix runner
#   VTREMOTE_RUN_BENCH=1      include bench_vtremote.sh
#   VTREMOTE_RUN_LONG=1       include long vtremote_transcode test (10min by default)
#   VTREMOTE_RUN_OBS_PLUGIN=1 include obs-plugin smoke + libobs integration tests
#   VTREMOTE_RUN_OPTION_PARITY=1 include local-vs-remote encoder option parity check
#   VTREMOTE_RUN_INTERLACED=1  include synthetic interlaced H.264 checks
#   VTREMOTE_RUN_PAFF=1       include PAFF conformance fixtures (downloads on first run)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

export FFMPEG_BIN="${FFMPEG_BIN:-${ROOT}/ffmpeg/ffmpeg}"
export FFMPEG="${FFMPEG:-${ROOT}/ffmpeg/ffmpeg}"
export FFPROBE_BIN="${FFPROBE_BIN:-${ROOT}/ffmpeg/ffprobe}"
export FFPROBE="${FFPROBE:-${ROOT}/ffmpeg/ffprobe}"

# Prefer the newest vtremoted binary (debug vs release) unless explicitly overridden.
if [[ -z "${VTREMOTED:-}" ]]; then
  VTREMOTED_DEBUG="${ROOT}/vtremoted/.build/debug/vtremoted"
  VTREMOTED_RELEASE="${ROOT}/vtremoted/.build/release/vtremoted"
  if [[ -x "$VTREMOTED_RELEASE" && -x "$VTREMOTED_DEBUG" ]]; then
    if [[ "$VTREMOTED_RELEASE" -nt "$VTREMOTED_DEBUG" ]]; then
      export VTREMOTED="$VTREMOTED_RELEASE"
    else
      export VTREMOTED="$VTREMOTED_DEBUG"
    fi
  elif [[ -x "$VTREMOTED_RELEASE" ]]; then
    export VTREMOTED="$VTREMOTED_RELEASE"
  else
    export VTREMOTED="$VTREMOTED_DEBUG"
  fi
fi

echo "Using vtremoted: ${VTREMOTED}"

run_step() {
  local name="$1"; shift
  echo "STEP: ${name}"
  "$@"
}

run_step "encoder_signed_strides" python3 "${ROOT}/tests/integration/run_encode_negative_stride.py"
run_step "configure_ack"       python3 "${ROOT}/tests/integration/run_configure_ack.py"
run_step "mock_roundtrip"      bash "${ROOT}/tests/integration/run_mock_roundtrip.sh"
run_step "mock_wire_compression" bash "${ROOT}/tests/integration/run_mock_wire_compression.sh"
run_step "mock_pts_dts"        bash "${ROOT}/tests/integration/run_mock_pts_dts_semantics.sh"
run_step "mock_transcode_pts_dts" bash "${ROOT}/tests/integration/run_mock_transcode_pts_dts_semantics.sh"
run_step "mock_transcode_no_output_ack" bash "${ROOT}/tests/integration/run_mock_transcode_no_output_ack.sh"
run_step "mock_transcode_cli_options" python3 "${ROOT}/tests/integration/run_mock_transcode_cli_options.py"
run_step "mock_transcode_seek" python3 "${ROOT}/tests/integration/run_mock_transcode_seek.py"
run_step "mock_hdr_to_sdr" python3 "${ROOT}/tests/integration/run_mock_hdr_to_sdr.py"
run_step "mock_transcode_hvc1_hdr" bash "${ROOT}/tests/integration/run_mock_transcode_hvc1_hdr_signaling.sh"
run_step "mock_decode"         bash "${ROOT}/tests/integration/run_mock_decode.sh"
run_step "mock_protocol_capabilities" bash "${ROOT}/tests/integration/run_mock_protocol_capabilities.sh"
run_step "mock_side_data_roundtrip" bash "${ROOT}/tests/integration/run_mock_side_data_roundtrip.sh"
run_step "mock_transcode_eof" bash "${ROOT}/tests/integration/run_mock_transcode_no_output_ack.sh"
run_step "mock_hevc_pixfmt_negotiation" bash "${ROOT}/tests/integration/run_mock_hevc_pixfmt_negotiation.sh"
if [[ "${VTREMOTE_RUN_OBS_PLUGIN:-0}" != "0" ]]; then
  run_step "obs_plugin_client_mock" bash "${ROOT}/tests/integration/run_obs_plugin_client_mock.sh"
  run_step "obs_plugin_libobs_integration" bash "${ROOT}/tests/integration/run_obs_plugin_integration.sh"
fi
run_step "complex_chain"       bash "${ROOT}/tests/integration/run_complex_chain_test.sh"
run_step "vtremoted_roundtrip" bash "${ROOT}/tests/integration/run_vtremoted_roundtrip.sh"
run_step "vtremoted_padded_encode" python3 "${ROOT}/tests/integration/run_vtremoted_padded_encode.py"
run_step "vtremoted_decode"    bash "${ROOT}/tests/integration/run_vtremoted_decode.sh"
run_step "vtremoted_transcode_seek" python3 "${ROOT}/tests/integration/run_vtremoted_transcode_seek.py"
run_step "vtremoted_metadata" python3 "${ROOT}/tests/integration/run_vtremoted_metadata.py" \
  --fixture-ffmpeg "${FFMPEG_LOCAL_BIN:-${FFMPEG_BIN}}"
run_step "vtremoted_hevc_leading_frames" python3 "${ROOT}/tests/integration/run_vtremoted_hevc_leading_frames.py" \
  --fixture-ffmpeg "${FFMPEG_LOCAL_BIN:-${FFMPEG_BIN}}"
run_step "vtremoted_hardware_ingest" bash "${ROOT}/tests/integration/run_vtremoted_hardware_ingest.sh"
run_step "vtremoted_decode_hardware_output" bash "${ROOT}/tests/integration/run_vtremoted_decode_hardware_output.sh"
run_step "vtremoted_transcode_hardware_ingest" bash "${ROOT}/tests/integration/run_vtremoted_transcode_hardware_ingest.sh"
run_step "vtremoted_hevc_pixfmts" bash "${ROOT}/tests/integration/run_vtremoted_hevc_pixfmts.sh"
run_step "vtremoted_hdr_side_data" bash "${ROOT}/tests/integration/run_vtremoted_hdr_side_data.sh"
run_step "vtremoted_hdr_to_sdr" python3 "${ROOT}/tests/integration/run_vtremoted_hdr_to_sdr.py"
run_step "transcode_test"      bash "${ROOT}/tests/integration/run_transcode_test.sh"
if [[ "${VTREMOTE_RUN_INTERLACED:-0}" != "0" ]]; then
  run_step "vtremoted_interlaced" bash "${ROOT}/tests/integration/run_vtremoted_interlaced.sh"
fi
if [[ "${VTREMOTE_RUN_PAFF:-0}" != "0" ]]; then
  run_step "vtremoted_paff" python3 "${ROOT}/tests/integration/run_vtremoted_paff.py" \
    --ffmpeg "$FFMPEG_BIN" --daemon "$VTREMOTED" \
    --local-ffmpeg "${FFMPEG_LOCAL_BIN:-ffmpeg}" --ffprobe "${FFPROBE_LOCAL_BIN:-ffprobe}"
fi
if [[ "${VTREMOTE_RUN_OPTION_PARITY:-0}" != "0" ]]; then
  run_step "option_surface_parity" bash "${ROOT}/tests/integration/run_option_surface_parity.sh"
fi

if [[ "${VTREMOTE_SKIP_SPEED:-0}" == "0" ]]; then
  run_step "speed_decode_async"  bash "${ROOT}/tests/integration/run_speed_decode_async.sh"
  if [[ "${VTREMOTE_RUN_MATRIX:-0}" != "0" ]]; then
    run_step "speed_decode_matrix" bash "${ROOT}/tests/integration/run_speed_decode_matrix.sh"
  fi
fi

if [[ "${VTREMOTE_RUN_BENCH:-0}" != "0" ]]; then
  run_step "bench_vtremote" bash "${ROOT}/tests/integration/bench_vtremote.sh"
fi

if [[ "${VTREMOTE_RUN_LONG:-0}" != "0" ]]; then
  run_step "vtremoted_transcode_bsf_long" bash "${ROOT}/tests/integration/run_vtremoted_transcode_bsf_long.sh"
fi

echo "OK: all integration tests passed"
