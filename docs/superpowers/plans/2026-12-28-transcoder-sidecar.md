# FFmpeg Transcode-Proxy Sidecar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an always-on lightweight FFmpeg transcoding reverse-proxy sidecar (`transcoder`) on port `3001` in front of `aiostreams:3000` so Chrome and other browsers automatically get audio + video transcoding in `/watch/` while native apps keep Direct Play.

**Architecture:** `transcoder` (`docker/transcoder/`) is a Node.js + `ffmpeg`/`ffprobe` HTTP/WebSocket reverse proxy listening on container port `3001` (exposed as `${AIOSTREAMS_BIND_IP:-${INTERNAL_BIND_IP:-127.0.0.1}}:${PORT_AIOSTREAMS:-3001}:3001`, while `aiostreams` remains internal on `stremio-net:3000`). Non-Jellyfin routes and native Jellyfin/Stremio clients pass straight through to `http://aiostreams:3000`. Browser `/jellyfin/Items/:itemId/PlaybackInfo` responses are inspected via `ffprobe`: browser-safe streams (`h264` 8-bit + `aac`/`opus`/`mp3`/`flac`) stay Direct Play; unsupported audio (`ac3`/`eac3`/`dts`/`truehd`) remuxes video (`-c:v copy`) + transcodes audio (`-c:a aac`); unsupported video (`hevc`/10-bit/etc.) transcodes video (`h264_vaapi` when `/dev/dri` is available, else `libx264 -preset veryfast`) + audio (`aac`) into seekable HLS segments served from `/tmp/transcode-cache`.

**Tech Stack:** Node.js 22 (built-in `http`, `http2`, `child_process`, `fs`), `ffmpeg` + `ffprobe` (Alpine/Debian slim), Docker Compose, `node:test` / `unittest`.

## Global Constraints
- Bind `transcoder` to `${AIOSTREAMS_BIND_IP:-${INTERNAL_BIND_IP:-127.0.0.1}}:${PORT_AIOSTREAMS:-3001}:3001`; `aiostreams` keeps container port `3000` on `stremio-net` (no host port conflict).
- Never create an open SSRF proxy: only probe/transcode upstream stream URLs resolved by `http://aiostreams:3000` for the active `/jellyfin/` item/session.
- Bound concurrent `ffmpeg` processes (`TRANSCODER_MAX_JOBS`, default `2`) and idle-reap processes/segment dirs after `TRANSCODER_IDLE_SECONDS` (default `60`).
- Keep `compose.manager.yml` in sync via `python scripts/generate_manager_compose.py`.
- Keep `init/service_inventory.py`, `tests/test_reachability.py`, and `tests/check_stack.py` consistent with the `3001` entry port.

---

### Task 1: Implement `docker/transcoder/` Proxy, Codec Analyzer, and HLS Manager
- [ ] Create `docker/transcoder/codec_policy.js`: pure functions for `isBrowserUserAgent(ua)`, `needsAudioTranscode(codec)`, `needsVideoTranscode(videoStream, ua)`, `buildFfmpegArgs({ inputUrl, startSeconds, transcodeVideo, transcodeAudio, useVaapi, outputDir })`, and `rewritePlaybackInfoForBrowser(payload, { itemId, sessionId, needsVideo, needsAudio })`.
- [ ] Create `docker/transcoder/server.js`:
  - Transparent HTTP + WebSocket proxy to `UPSTREAM_URL` (`http://aiostreams:3000`).
  - Intercepts `GET`/`POST` `/jellyfin/Items/:itemId/PlaybackInfo` (and `/Items/:itemId/PlaybackInfo` when forwarded) for browser User-Agents, runs bounded `ffprobe` (5s timeout) on the candidate `/jellyfin/Videos/:itemId/stream` upstream URL, and rewrites `MediaSources` to `SupportsTranscoding: true`, `SupportsDirectPlay: false`, `TranscodingUrl: /jellyfin/Videos/<itemId>/transcode/master.m3u8?...` only when transcoding is needed.
  - Serves `/jellyfin/Videos/:itemId/transcode/master.m3u8`, `index.m3u8`, and `seg_*.ts` (with `-ss` seek support, concurrency cap, and idle reaper).
  - `/health` endpoint returning `200 {"status":"ok"}`.
- [ ] Create `docker/transcoder/Dockerfile` (`node:22-alpine` + `ffmpeg` + `wget`, non-root `node` user `uid 1000`, `HEALTHCHECK` on `/health`).
- [ ] Write `tests/transcoder.test.cjs` testing `codec_policy.js` (browser vs native UA detection, AAC/H.264 passthrough, AC3/DTS/TrueHD audio-only copy, HEVC/10-bit video+audio transcode, `PlaybackInfo` rewriting, path/session sanitization). Run `node --test tests/transcoder.test.cjs`.

### Task 2: Wire `transcoder` into Compose, Packaged, Inventory, Portal, and CI
- [ ] Update `docker-compose.yml`:
  - Remove host `ports:` from `aiostreams` (stays on `stremio-net:3000`).
  - Add `transcoder` service (`build: ./docker/transcoder`, `image: aio-transcoder:latest`, `ports: ["${AIOSTREAMS_BIND_IP:-${INTERNAL_BIND_IP:-127.0.0.1}}:${PORT_AIOSTREAMS:-3001}:3001"]`, `depends_on: aiostreams (service_healthy)`, `stremio-net` alias `transcoder`, optional `/dev/dri` device or `TRANSCODER_HWACCEL`).
- [ ] Update `init/service_inventory.py`:
  - Add `("Transcoder", "transcoder", 3001, "Core")` / `SERVICE_PORT_MAP["transcoder"] = (3001, 3001, "PORT_AIOSTREAMS")` and update `"aiostreams"` host-port mapping so `test_reachability.py` and `check_stack.py` validate `transcoder` on `3001` and `aiostreams` on `3000`.
- [ ] Update `docker/all-in-one/portal_server.py` (`WATCH_UPSTREAM_URL` / `/watch/` proxy) to route `/watch/` through `http://transcoder:3001` when `TRANSCODER_URL` is available (falling back to `AIOSTREAMS_URL`).
- [ ] Update `scripts/generate_manager_compose.py`, `docker/packaged/Dockerfile` (add `transcoder` target), `.github/workflows/build-manager-images.yml` (add `transcoder` to matrix), and regenerate `compose.manager.yml`.
- [ ] Run `node --test tests/*.test.cjs`, `python scripts/generate_manager_compose.py --check`, `docker compose --env-file .env.example config --quiet`, and `python -m unittest tests.test_reachability tests.test_portal`.
