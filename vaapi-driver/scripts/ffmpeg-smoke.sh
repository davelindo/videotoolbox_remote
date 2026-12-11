#!/bin/sh
# SPDX-License-Identifier: LGPL-2.1-or-later
set -eu

if [ "$#" -lt 3 ] || [ "$#" -gt 4 ]; then
    echo "usage: $0 DRIVER_DIR RENDER_NODE VTREMOTE_HOST [h264|hevc|hevc10]" >&2
    exit 2
fi

driver_dir=$1
render_node=$2
endpoint=$3
codec=${4:-h264}
work=$(mktemp -d "${TMPDIR:-/tmp}/vtremote-vaapi-smoke.XXXXXX")
trap 'rm -rf -- "$work"' EXIT INT TERM

case "$codec" in
    h264) encoder=h264_vaapi; pixel=nv12; profile_args= ;;
    hevc) encoder=hevc_vaapi; pixel=nv12; profile_args= ;;
    hevc10) encoder=hevc_vaapi; pixel=p010le; profile_args='-profile:v main10' ;;
    *) echo "unknown codec mode: $codec" >&2; exit 2 ;;
esac

export LIBVA_DRIVER_NAME=vtremote
export LIBVA_DRIVERS_PATH=$driver_dir
export VTREMOTE_HOST=$endpoint

# shellcheck disable=SC2086
ffmpeg -hide_banner -loglevel verbose \
    -init_hw_device "vaapi=remote:${render_node}" \
    -filter_hw_device remote \
    -f lavfi -i 'testsrc2=size=640x360:rate=30:duration=1' \
    -vf "format=${pixel},hwupload" \
    -c:v "$encoder" $profile_args -bf 0 -b:v 3M \
    -an "$work/video.ts"

# The driver returns in-band parameter sets. A second demux reads them
# before Matroska needs its global header.
ffmpeg -v error -xerror -i "$work/video.ts" -map 0:v:0 -c copy "$work/video.mkv"
ffmpeg -v error -xerror -err_detect explode -i "$work/video.mkv" -f null -
frames=$(ffprobe -v error -select_streams v:0 -count_frames \
    -show_entries stream=nb_read_frames -of csv=p=0 "$work/video.mkv")
if [ "$frames" != 30 ]; then
    echo "expected 30 decoded frames, got $frames" >&2
    exit 1
fi
echo "smoke encode succeeded: $codec, $frames frames decoded"
