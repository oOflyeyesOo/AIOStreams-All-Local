# syntax=docker/dockerfile:1
# BttrSubs subtitle addon, rebased with a slim ffmpeg/ffprobe pair.
#
# Upstream (ghcr.io/jager-gg/bttrsubs:1) ships mwader static ffmpeg 8.1.2:
# ~140MB per binary, ~267MiB total for two tools BttrSubs only uses to
# probe containers, decode audio to PCM for speech-detection sync, and
# extract subtitle tracks as ASS. All maintained prebuilt static builds
# are that size or larger, so we build our own --disable-everything
# static pair (~10MB each) whitelisted to exactly those invocations.
#
# The rebase matters: FROM upstream + COPY-ing replacement binaries
# would keep upstream's ~106MiB (compressed) ffmpeg layer in the pull.
# Instead the app is copied onto a clean node base, dropping that layer.
# FFmpeg 8.1.x is required (BttrSubs passes ffprobe
# -initial_request_size, absent before 8.1); do not bump to 9.x casually
# (9.0 changed TLS certificate verification defaults).
# Keep in sync with the bttrsubs stage in docker/packaged/Dockerfile.

FROM debian:trixie-slim AS ffbuild
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential nasm libssl-dev zlib1g-dev libzstd-dev curl xz-utils pkg-config \
    && rm -rf /var/lib/apt/lists/*
ADD https://ffmpeg.org/releases/ffmpeg-8.1.2.tar.xz /tmp/ff.tar.xz
RUN echo "464beb5e7bf0c311e68b45ae2f04e9cc2af88851abb4082231742a74d97b524c  /tmp/ff.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/ff.tar.xz -C /tmp && cd /tmp/ffmpeg-8.1.2 && \
    ./configure --prefix=/slim \
      --disable-everything --enable-small --disable-doc --disable-ffplay --disable-debug \
      --enable-network --enable-openssl --disable-autodetect \
      --enable-protocol=http,https,tcp,tls,crypto,pipe,file,udp \
      --enable-demuxer=matroska,mov,mp4,m4a,avi,mpegts,aac,ac3,eac3,dts,flac,ogg,wav,mp3 \
      --enable-decoder=aac,ac3,eac3,dca,truehd,mlp,flac,opus,vorbis,mp3,pcm_s16le,pcm_s24le,pcm_f32le,ass,ssa,subrip,webvtt,mov_text,text \
      --enable-parser=aac,aac_latm,ac3,dca,mlp,mpegaudio,opus,vorbis,flac \
      --enable-filter=atrim,aresample,aformat,anull,null \
      --enable-muxer=ass,pcm_s16le,null,wav \
      --enable-encoder=ass,pcm_s16le \
      --enable-bsf=null,aac_adtstoasc \
      --extra-ldflags=-static --extra-libs="-lz -lzstd" \
    && make -j"$(nproc)" && make install \
    && /slim/bin/ffmpeg -hide_banner -muxers 2>/dev/null | grep -qw s16le \
    && /slim/bin/ffmpeg -hide_banner -muxers 2>/dev/null | grep -qw ass \
    && /slim/bin/ffmpeg -hide_banner -encoders 2>/dev/null | grep -qw ass

FROM ghcr.io/jager-gg/bttrsubs@sha256:e2819ed5872de55cf74f796d167b0e38af57846e5e7a43a118e379b12e85a262 AS upstream

FROM node:26.15.0-bookworm-slim AS bttrsubs
ENV NODE_ENV=production \
    PORT=7000 \
    CACHE_DIR=cache \
    MALLOC_TRIM_THRESHOLD_=131072 \
    MALLOC_ARENA_MAX=2 \
    ORT_DISABLE_TELEMETRY=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/cache && chown node:node /app/cache
COPY --from=ffbuild /slim/bin/ffmpeg /slim/bin/ffprobe /usr/local/bin/
COPY --from=upstream /app /app
VOLUME ["/app/cache"]
USER node
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:' + (process.env.PORT || 7000) + '/manifest.json').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["node", "dist/server.js"]
