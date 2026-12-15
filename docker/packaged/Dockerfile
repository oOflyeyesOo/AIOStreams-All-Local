# Images used by compose.manager.yml. No checkout or host-side build is needed.
FROM python:3.15-alpine AS portal
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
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

FROM docker:29-cli AS docker-cli
FROM python:3.15-alpine AS controller
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN apk add --no-cache ca-certificates
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY docker/controller/controller.py /controller.py
COPY tools/release_manager.py /tools/release_manager.py
COPY tools/docker_transport.py /tools/docker_transport.py
COPY tools/usenet_config.py /tools/usenet_config.py
COPY tools/usenet_backbones.py /tools/usenet_backbones.py
COPY tools/env_secrets.py /tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
ENTRYPOINT ["python3", "-u", "/controller.py"]

FROM ghcr.io/viren070/aiostreams:v2.39.1 AS aiostreams
COPY docker/aiostreams/entrypoint.sh /entrypoint.sh
COPY docker/aiostreams/wait-for-prowlarr.js /wait-for-prowlarr.js
COPY templates/builtin /app/resources/templates

FROM python:3.15-alpine AS bootstrap
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 WEB_ROOT=/app
COPY init/bootstrap /init
COPY tools/usenet_config.py /init/tools/usenet_config.py
COPY tools/usenet_backbones.py /init/tools/usenet_backbones.py
COPY tools/env_secrets.py /init/tools/env_secrets.py
COPY init/service_inventory.py /init/service_inventory.py
COPY templates /templates
COPY tests/check_stack.py tests/check_streams.py tests/check_playback.py /

# Yomi — lean self-hosted Jikan v4-compatible API (Node + SQLite, single
# process, no Mongo/Typesense sidecars). Our fork of AN0NCER/kagami-api,
# fetched from the fork at a pinned commit, mirroring how
# docker/anime-kitsu/Dockerfile pins its upstream ref. Keep in sync with
# docker/yomi/Dockerfile, which builds the same image for the source stack.
FROM node:24-alpine AS yomi-build
RUN apk add --no-cache git
WORKDIR /src
ARG YOMI_REF=a2478782e16729a10e105d8ff51ff380c668d319
RUN git init . && git remote add origin https://github.com/oOflyeyesOo/yomi-api.git && \
    git fetch --depth=1 origin "$YOMI_REF" && git checkout --detach FETCH_HEAD && rm -rf .git
RUN --mount=type=cache,target=/root/.npm \
    npm ci --omit=dev --omit=optional --ignore-scripts

FROM alpine:3.22 AS jikan-api
LABEL org.opencontainers.image.title="yomi-api" \
      org.opencontainers.image.description="Self-hosted Jikan v4-compatible MyAnimeList API (Node + SQLite)" \
      org.opencontainers.image.source="https://github.com/oOflyeyesOo/yomi-api" \
      org.opencontainers.image.licenses="MIT"

# Node on musl needs these two shared libraries; nothing else is installed.
RUN apk add --no-cache libstdc++ libgcc \
 && addgroup -g 1000 node \
 && adduser -u 1000 -G node -s /sbin/nologin -D node

COPY --from=yomi-build /usr/local/bin/node /usr/local/bin/node
ENV NODE_ENV=production \
    PORT=8080 \
    DB_PATH=/app/data/cache.db \
    INDEXER_ENABLED=false
WORKDIR /app

COPY --from=yomi-build --chown=node:node /src/node_modules ./node_modules
COPY --from=yomi-build --chown=node:node /src/package.json ./
COPY --from=yomi-build --chown=node:node /src/src ./src
COPY --from=yomi-build --chown=node:node /src/public ./public

# Only the data volume needs to be writable; app files stay root-owned.
RUN install -d -o node -g node /app/data
USER node

VOLUME ["/app/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||8080)+'/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "src/server.js"]

# Anime Meta (internal) — Stremio catalog+meta addon backed by local Yomi.
# Dependency-free Node server (node:http + global fetch only). Keep in sync
# with docker/anime-meta/Dockerfile, which builds the same image for the
# source stack.
FROM node:24-alpine AS anime-meta-build
RUN apk add --no-cache git python3
WORKDIR /build
# Fribb anime-lists crosswalk, pinned by commit (owner-authorized;
# attribution in docker/anime-meta/scripts/extract-crosswalk.js).
ARG FRIBB_REF=aeaaf9b5b1647be4aa20541b669c017d127d22a8
ARG OTAKU_REF=58f5e5799c3513fc047f308ce54c9c5435befed9
RUN git init fribb && cd fribb && git remote add origin https://github.com/Fribb/anime-lists.git && \
    git fetch --depth=1 origin "$FRIBB_REF" && git checkout --detach FETCH_HEAD && rm -rf .git
COPY docker/anime-meta/scripts/extract-crosswalk.js ./extract-crosswalk.js
COPY docker/anime-meta/scripts/merge-crosswalk.py ./merge-crosswalk.py
COPY docker/anime-meta/data/crosswalk-edits.json ./crosswalk-edits.json
RUN git init otaku && cd otaku && git remote add origin https://github.com/Goldenfreddy0703/Otaku-Mappings.git && \
    git fetch --depth=1 origin "$OTAKU_REF" && git checkout --detach FETCH_HEAD && rm -rf .git
RUN node extract-crosswalk.js fribb/anime-list-full.json fribb-tuples.json \
    && python3 merge-crosswalk.py fribb-tuples.json otaku/anime_mappings.db crosswalk.json crosswalk-edits.json

FROM alpine:3.22 AS anime-meta
LABEL org.opencontainers.image.title="anime-meta" \
      org.opencontainers.image.description="Internal Yomi-backed anime catalog/meta addon for AIOStreams" \
      org.opencontainers.image.licenses="MIT"

RUN apk add --no-cache libstdc++ libgcc \
 && addgroup -g 1000 node \
 && adduser -u 1000 -G node -s /sbin/nologin -D node

COPY --from=anime-meta-build /usr/local/bin/node /usr/local/bin/node
ENV NODE_ENV=production \
    PORT=7006 \
    YOMI_BASE_URL=http://jikan-api:8080/v4
WORKDIR /app

COPY --chown=node:node docker/anime-meta/src ./src
COPY --from=anime-meta-build --chown=node:node /build/crosswalk.json ./src/data/crosswalk.json
COPY --chown=node:node docker/anime-meta/data/crosswalk-edits.json ./src/data/crosswalk-edits.json

RUN install -d -o node -g node /app/data

USER node
EXPOSE 7006
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||7006)+'/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "src/server.js"]

# BttrSubs with slim ffmpeg/ffprobe (~10MB each vs upstream's ~140MB
# mwader statics), rebased onto node:22.24.0-bookworm-slim so the large
# upstream ffmpeg layer is dropped, not shadowed. Keep in sync with
# docker/bttrsubs/Dockerfile, which builds the same image for the
# source stack.
FROM debian:trixie-slim AS bttr-ffbuild
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential nasm libssl-dev zlib1g-dev libzstd-dev curl xz-utils pkg-config \
    && rm -rf /var/lib/apt/lists/*
ADD https://ffmpeg.org/releases/ffmpeg-8.1.2.tar.xz /tmp/ff.tar.xz
RUN tar -xJf /tmp/ff.tar.xz -C /tmp && cd /tmp/ffmpeg-8.1.2 && \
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

FROM ghcr.io/jager-gg/bttrsubs@sha256:e2819ed5872de55cf74f796d167b0e38af57846e5e7a43a118e379b12e85a262 AS bttr-upstream

FROM node:22.24.0-bookworm-slim AS bttrsubs
ENV NODE_ENV=production \
    PORT=7000 \
    CACHE_DIR=cache \
    MALLOC_TRIM_THRESHOLD_=131072 \
    MALLOC_ARENA_MAX=2 \
    ORT_DISABLE_TELEMETRY=1
WORKDIR /app
COPY --from=bttr-ffbuild /slim/bin/ffmpeg /slim/bin/ffprobe /usr/local/bin/
COPY --from=bttr-upstream /app /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/cache && chown node:node /app/cache
VOLUME ["/app/cache"]
USER node
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:' + (process.env.PORT || 7000) + '/manifest.json').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["node", "dist/server.js"]


