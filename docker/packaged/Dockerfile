# syntax=docker/dockerfile:1
# Images used by compose.manager.yml. No checkout or host-side build is needed.
# docker-cli is defined first so both portal and controller can COPY --from it.
FROM docker:29-cli AS docker-cli

FROM python:3.15-alpine AS portal
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
# The portal normally reaches Docker through the controller socket, but
# backup/restore runs it in host mode (socket mounted) where
# tools/docker_transport.py shells out to `docker ...` and
# `docker compose ...` directly. Without the CLI + Compose plugin those
# runs die with FileNotFoundError: 'docker'.
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY index.html dashboard.html .env.example compose.manager.yml /opt/aio/
COPY assets /opt/aio/assets
COPY templates /opt/aio/templates
COPY init /opt/aio/init
COPY tools /opt/aio/tools
COPY docker/all-in-one/portal_server.py /usr/local/lib/aio/portal_server.py
COPY docker/packaged/portal_entrypoint.py /usr/local/lib/aio/entrypoint.py
RUN addgroup -S aioportal -g 1000 && adduser -S -u 1000 -G aioportal aioportal \
    && mkdir -p /app && chown -R aioportal:aioportal /opt/aio /app
USER aioportal:aioportal
ENTRYPOINT ["python3", "-u", "/usr/local/lib/aio/entrypoint.py"]

FROM python:3.15-alpine AS controller
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /
RUN apk add --no-cache ca-certificates
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/docker-buildx
COPY docker/controller/controller.py /controller.py
COPY tools/release_manager.py /tools/release_manager.py
COPY tools/docker_transport.py /tools/docker_transport.py
COPY tools/usenet_config.py /tools/usenet_config.py
COPY tools/usenet_backbones.py /tools/usenet_backbones.py
COPY tools/env_secrets.py /tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
ENTRYPOINT ["python3", "-u", "/controller.py"]

FROM ghcr.io/viren070/aiostreams:v2.39.2 AS aiostreams
WORKDIR /
COPY docker/aiostreams/entrypoint.sh /entrypoint.sh
COPY docker/aiostreams/wait-for-prowlarr.js /wait-for-prowlarr.js
COPY templates/builtin /app/resources/templates

FROM python:3.15-alpine AS bootstrap
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 WEB_ROOT=/app
WORKDIR /
COPY init/bootstrap /init
COPY tools/usenet_config.py /init/tools/usenet_config.py
COPY tools/usenet_backbones.py /init/tools/usenet_backbones.py
COPY tools/env_secrets.py /init/tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
COPY templates /templates
COPY tests/check_stack.py tests/check_streams.py tests/check_playback.py /

# Yomi (Jikan v4 API + anime-meta addon routes) is NOT built here: both
# Compose files pull ghcr.io/ooflyeyesoo/yomi directly (see the
# yomi service). Building it in this repo would drift from the
# published yomi image, which is the single source of truth.

# BttrSubs with slim ffmpeg/ffprobe (~10MB each vs upstream's ~140MB
# mwader statics), rebased onto node:26.15.0-bookworm-slim so the large
# upstream ffmpeg layer is dropped, not shadowed. Keep in sync with
# docker/bttrsubs/Dockerfile, which builds the same image for the
# source stack.
FROM debian:trixie-slim AS bttr-ffbuild
WORKDIR /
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

FROM ghcr.io/jager-gg/bttrsubs@sha256:2b91201be0bdfad9ad9bac2bba1f11a99d248deb217544a7df1caccb517961a7 AS bttr-upstream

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
COPY --from=bttr-ffbuild /slim/bin/ffmpeg /slim/bin/ffprobe /usr/local/bin/
COPY --from=bttr-upstream /app /app
VOLUME ["/app/cache"]
USER node
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:' + (process.env.PORT || 7000) + '/manifest.json').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["node", "dist/server.js"]

FROM node:22-alpine AS transcoder
RUN apk add --no-cache ffmpeg wget \
    && mkdir -p /app /tmp/transcode-cache \
    && chown -R node:node /app /tmp/transcode-cache
WORKDIR /app
COPY --chown=node:node docker/transcoder/codec_policy.js /app/codec_policy.js
COPY --chown=node:node docker/transcoder/server.js /app/server.js
USER node
EXPOSE 3001
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:3001/health >/dev/null 2>&1 || exit 1
CMD ["node", "/app/server.js"]


