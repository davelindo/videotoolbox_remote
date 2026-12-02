# syntax=docker/dockerfile:1
# Prebuilt Ubuntu 24.04 (glibc 2.39) CI build environments for Linux jobs.
# Built natively per architecture (amd64 and arm64) and cached in GHCR.

FROM ubuntu:24.04 AS base
LABEL org.opencontainers.image.source="https://github.com/davelindo/videotoolbox_remote"
LABEL org.opencontainers.image.licenses="LGPL-2.1-or-later"

RUN --mount=type=bind,source=scripts/ci_apt_install.sh,target=/tmp/vtremote-apt/ci_apt_install.sh,readonly \
    --mount=type=bind,source=scripts/ci-apt,target=/tmp/vtremote-apt/ci-apt,readonly \
    --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean \
    && DEBIAN_FRONTEND=noninteractive apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates \
    && bash /tmp/vtremote-apt/ci_apt_install.sh \
        build-essential cmake ninja-build pkg-config ccache \
        python3 git curl binutils perl tar gzip xz-utils zstd sudo \
        liblz4-dev libzstd-dev

FROM base AS ci-ffmpeg
ARG VMAF_VERSION=3.0.0
ARG SVT_AV1_VERSION=4.0.1

RUN --mount=type=bind,source=scripts/ci_apt_install.sh,target=/tmp/vtremote-apt/ci_apt_install.sh,readonly \
    --mount=type=bind,source=scripts/ci-apt,target=/tmp/vtremote-apt/ci-apt,readonly \
    --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    bash /tmp/vtremote-apt/ci_apt_install.sh \
        yasm nasm meson gh \
        libaom-dev libdav1d-dev \
        libopus-dev libvorbis-dev libmp3lame-dev libx264-dev libx265-dev libvpx-dev \
        libass-dev libfreetype6-dev libfontconfig1-dev libfribidi-dev libharfbuzz-dev \
        libxml2-dev libzimg-dev libwebp-dev libsdl2-dev

RUN git clone --depth=1 --branch "v${VMAF_VERSION}" https://github.com/Netflix/vmaf.git /tmp/vmaf \
    && meson setup /tmp/vmaf-build /tmp/vmaf/libvmaf --buildtype release --prefix=/usr/local \
    && ninja -C /tmp/vmaf-build install \
    && ldconfig \
    && rm -rf /tmp/vmaf /tmp/vmaf-build

RUN git clone --depth=1 --branch "v${SVT_AV1_VERSION}" https://gitlab.com/AOMediaCodec/SVT-AV1.git /tmp/svt-av1 \
    && cmake -S /tmp/svt-av1 -B /tmp/svt-av1-build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/opt/vtremote-svtav1 \
        -DCMAKE_INSTALL_LIBDIR=lib \
        -DBUILD_SHARED_LIBS=OFF \
        -DBUILD_APPS=OFF \
        -DBUILD_TESTING=OFF \
        -DSVT_AV1_LTO=OFF \
    && ninja -C /tmp/svt-av1-build install \
    && rm -rf /tmp/svt-av1 /tmp/svt-av1-build

ENV PKG_CONFIG_PATH="/opt/vtremote-svtav1/lib/pkgconfig:/usr/local/lib/pkgconfig:/usr/local/share/pkgconfig"

# Static-only libSvtAv1Enc.a needs its private math/pthread deps in Libs so
# FFmpeg's non-static pkg-config probe links cleanly when SVT_AV1_LTO=OFF.
RUN awk '/^Libs\.private:/ { priv = substr($0, index($0, ":") + 1); next } /^Libs:/ { libs = $0; next } { print } END { extra = priv; if (extra !~ /(^|[ \t])-lm([ \t]|$)/) extra = extra " -lm"; if (extra !~ /(^|[ \t])-l?pthread([ \t]|$)/) extra = extra " -lpthread"; print libs extra }' \
        /opt/vtremote-svtav1/lib/pkgconfig/SvtAv1Enc.pc > /tmp/SvtAv1Enc.pc.tmp \
    && mv /tmp/SvtAv1Enc.pc.tmp /opt/vtremote-svtav1/lib/pkgconfig/SvtAv1Enc.pc \
    && pkg-config --modversion libvmaf SvtAv1Enc \
    && test -f /opt/vtremote-svtav1/lib/libSvtAv1Enc.a \
    && ! ls /opt/vtremote-svtav1/lib/libSvtAv1Enc.so* >/dev/null 2>&1 \
    && ! readelf -S /opt/vtremote-svtav1/lib/libSvtAv1Enc.a | grep -q '\.gnu\.lto' \
    && printf '#include <EbSvtAv1Enc.h>\nint main(void) { return (int)(long)svt_av1_enc_init_handle; }\n' \
        | gcc -x c - $(pkg-config --cflags --libs SvtAv1Enc) -o /tmp/svt_probe \
    && rm -f /tmp/svt_probe \
    && test -x /usr/lib/ccache/gcc \
    && test -x /usr/lib/ccache/g++

FROM base AS ci-vaapi
ARG LIBVA_VERSION=2.22.0
ARG LIBVA_SHA256=467c418c2640a178c6baad5be2e00d569842123763b80507721ab87eb7af8735
ARG PLEX_FFMPEG_VERSION=6.1.1
ARG PLEX_FFMPEG_SHA256=8684f4b00f94b85461884c3719382f1261f0d9eb3d59640a1f4ac0873616f968

RUN --mount=type=bind,source=scripts/ci_apt_install.sh,target=/tmp/vtremote-apt/ci_apt_install.sh,readonly \
    --mount=type=bind,source=scripts/ci-apt,target=/tmp/vtremote-apt/ci-apt,readonly \
    --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    bash /tmp/vtremote-apt/ci_apt_install.sh \
        ffmpeg meson \
        libdrm-dev libx11-dev libxext-dev libxfixes-dev \
        libx11-xcb-dev libxcb1-dev libxcb-dri3-dev

RUN curl -fL --retry 3 -o /tmp/libva.tar.gz \
        "https://github.com/intel/libva/archive/refs/tags/${LIBVA_VERSION}.tar.gz" \
    && echo "${LIBVA_SHA256}  /tmp/libva.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/libva.tar.gz -C /tmp \
    && meson setup /tmp/libva-build "/tmp/libva-${LIBVA_VERSION}" \
        --prefix=/usr/local --libdir=lib \
        -Dwith_x11=yes -Dwith_glx=no -Dwith_wayland=no -Denable_docs=false \
    && ninja -C /tmp/libva-build install \
    && ldconfig \
    && rm -rf /tmp/libva-build "/tmp/libva-${LIBVA_VERSION}" /tmp/libva.tar.gz

RUN mkdir -p /opt/vtremote-plex-ffmpeg \
    && curl -fL --retry 3 -o /tmp/ffmpeg.tar.xz \
        "https://ffmpeg.org/releases/ffmpeg-${PLEX_FFMPEG_VERSION}.tar.xz" \
    && echo "${PLEX_FFMPEG_SHA256}  /tmp/ffmpeg.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/ffmpeg.tar.xz -C /opt/vtremote-plex-ffmpeg \
    && cd "/opt/vtremote-plex-ffmpeg/ffmpeg-${PLEX_FFMPEG_VERSION}" \
    && ./configure --disable-everything --disable-x86asm --disable-doc --enable-bsf=h264_metadata \
    && make libavutil/ffversion.h \
    && rm /tmp/ffmpeg.tar.xz

ENV PKG_CONFIG_PATH="/usr/local/lib/pkgconfig" \
    VTREMOTE_PLEX_FFMPEG_SOURCE_DIR="/opt/vtremote-plex-ffmpeg/ffmpeg-${PLEX_FFMPEG_VERSION}" \
    CMAKE_GENERATOR="Ninja"

RUN pkg-config --atleast-version=1.22 libva \
    && test -f "${VTREMOTE_PLEX_FFMPEG_SOURCE_DIR}/libavutil/avconfig.h" \
    && test -f "${VTREMOTE_PLEX_FFMPEG_SOURCE_DIR}/libavutil/ffversion.h"

FROM base AS ci-obs
RUN --mount=type=bind,source=scripts/ci_apt_install.sh,target=/tmp/vtremote-apt/ci_apt_install.sh,readonly \
    --mount=type=bind,source=scripts/ci-apt,target=/tmp/vtremote-apt/ci-apt,readonly \
    --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    bash /tmp/vtremote-apt/ci_apt_install.sh \
        libobs-dev xvfb xauth

ENV CMAKE_GENERATOR="Ninja"

RUN pkg-config --exists libobs \
    && command -v xvfb-run >/dev/null
