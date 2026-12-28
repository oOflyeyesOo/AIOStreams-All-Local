'use strict';

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { spawn, execFile } = require('node:child_process');
const { URL } = require('node:url');

const {
  SEGMENT_DURATION,
  analyzeStreams,
  buildFfmpegArgs,
  buildVodPlaylist,
  isBrowserUserAgent,
  normalizeLangList,
  rewritePlaybackInfoForBrowser,
  sanitizeId,
} = require('./codec_policy');

const PORT = Number(process.env.PORT || 3001);
const UPSTREAM_URL = new URL(process.env.UPSTREAM_URL || 'http://aiostreams:3000');
const CACHE_ROOT = process.env.TRANSCODER_CACHE_DIR || '/tmp/transcode-cache';
const MAX_JOBS = Math.max(1, Number(process.env.TRANSCODER_MAX_JOBS || 2));
const IDLE_MS = Math.max(15000, Number(process.env.TRANSCODER_IDLE_SECONDS || 60) * 1000);
const CACHE_CAP_BYTES = Math.max(256, Number(process.env.TRANSCODER_CACHE_MB || 1536)) * 1024 * 1024;
const PREFERRED_LANGS = normalizeLangList(process.env.TRANSCODER_PREFERRED_LANG || 'eng,en');
const HAS_VAAPI = fs.existsSync('/dev/dri/renderD128') && process.env.TRANSCODER_HWACCEL !== 'none';

fs.mkdirSync(CACHE_ROOT, { recursive: true });

// sessionKey -> { proc, dir, lastAccess, transcodeVideo, transcodeAudio, audioIndex, inputUrl, startSegment }
const sessions = new Map();

function stopProc(session) {
  try {
    if (session?.proc && !session.proc.killed) session.proc.kill('SIGKILL');
  } catch (_) {}
}

function cleanupSession(key) {
  const s = sessions.get(key);
  if (!s) return;
  sessions.delete(key);
  stopProc(s);
  try {
    fs.rmSync(s.dir, { recursive: true, force: true });
  } catch (_) {}
}

function pruneCacheIfNeeded() {
  try {
    const entries = [];
    let totalBytes = 0;
    for (const s of sessions.values()) {
      if (!fs.existsSync(s.dir)) continue;
      for (const name of fs.readdirSync(s.dir)) {
        if (!/^seg_\d{5}\.ts$/.test(name)) continue;
        const full = path.join(s.dir, name);
        const st = fs.statSync(full);
        totalBytes += st.size;
        entries.push({ full, size: st.size, mtimeMs: st.mtimeMs });
      }
    }
    if (totalBytes <= CACHE_CAP_BYTES) return;
    entries.sort((a, b) => a.mtimeMs - b.mtimeMs);
    for (const e of entries) {
      if (totalBytes <= CACHE_CAP_BYTES * 0.8) break;
      try {
        fs.unlinkSync(e.full);
        totalBytes -= e.size;
      } catch (_) {}
    }
  } catch (_) {}
}

setInterval(() => {
  const now = Date.now();
  for (const [key, s] of sessions.entries()) {
    if (now - s.lastAccess > IDLE_MS) cleanupSession(key);
  }
  pruneCacheIfNeeded();
}, 15000).unref();

function evictOldestIfNeeded() {
  while (sessions.size >= MAX_JOBS) {
    let oldestKey = null;
    let oldestTime = Infinity;
    for (const [k, s] of sessions.entries()) {
      if (s.lastAccess < oldestTime) {
        oldestTime = s.lastAccess;
        oldestKey = k;
      }
    }
    if (oldestKey) cleanupSession(oldestKey);
    else break;
  }
}

function probeUpstreamStream(streamUrl, authHeaders = {}) {
  return new Promise((resolve) => {
    const headerLines = Object.entries(authHeaders)
      .filter(([k, v]) => /^(authorization|x-emby-token|x-mediabrowser-token)$/i.test(k) && typeof v === 'string')
      .map(([k, v]) => `${k}: ${v}`)
      .join('\r\n');
    const args = [
      '-v', 'quiet',
      '-print_format', 'json',
      '-show_format',
      '-show_streams',
      '-analyzeduration', '2000000',
      '-probesize', '2000000',
    ];
    if (headerLines) args.push('-headers', `${headerLines}\r\n`);
    args.push(streamUrl);
    execFile('ffprobe', args, { timeout: 7000, maxBuffer: 1024 * 1024 }, (err, stdout) => {
      if (err || !stdout) return resolve(null);
      try {
        resolve(analyzeStreams(JSON.parse(stdout), PREFERRED_LANGS));
      } catch (_) {
        resolve(null);
      }
    });
  });
}

function waitForFile(filePath, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve) => {
    const check = () => {
      if (fs.existsSync(filePath) && fs.statSync(filePath).size > 0) return resolve(true);
      if (Date.now() >= deadline) return resolve(false);
      setTimeout(check, 200);
    };
    check();
  });
}

function spawnFfmpegForSession(session, startSegment) {
  stopProc(session);
  const startSeconds = Math.max(0, startSegment * SEGMENT_DURATION);
  const args = buildFfmpegArgs({
    inputUrl: session.inputUrl,
    startSeconds,
    startNumber: startSegment,
    audioStreamIndex: session.audioIndex,
    transcodeVideo: session.transcodeVideo,
    transcodeAudio: session.transcodeAudio,
    useVaapi: HAS_VAAPI,
    outputDir: session.dir,
  });
  const proc = spawn('ffmpeg', args, { stdio: ['ignore', 'ignore', 'pipe'] });
  proc.stderr?.on('data', (chunk) => {
    const msg = String(chunk).trim();
    if (msg) console.error(`[transcoder:${session.key}] ${msg}`);
  });
  proc.on('exit', () => {
    if (session.proc === proc) session.exited = true;
  });
  session.proc = proc;
  session.startSegment = startSegment;
  session.exited = false;
}

function ensureTranscodeSession({
  key,
  inputUrl,
  transcodeVideo,
  transcodeAudio,
  audioIndex = null,
  requestedSegment = 0,
}) {
  let session = sessions.get(key);
  if (session) {
    session.lastAccess = Date.now();
    const segFile = path.join(session.dir, `seg_${String(requestedSegment).padStart(5, '0')}.ts`);
    if (!fs.existsSync(segFile)) {
      const ahead = requestedSegment - session.startSegment;
      if (ahead < 0 || ahead > 8 || session.exited) {
        spawnFfmpegForSession(session, requestedSegment);
      }
    }
    return session;
  }
  evictOldestIfNeeded();
  const dir = path.join(CACHE_ROOT, key);
  fs.mkdirSync(dir, { recursive: true });
  session = {
    key,
    proc: null,
    dir,
    lastAccess: Date.now(),
    transcodeVideo,
    transcodeAudio,
    audioIndex,
    inputUrl,
    startSegment: requestedSegment,
    exited: false,
  };
  sessions.set(key, session);
  spawnFfmpegForSession(session, requestedSegment);
  return session;
}

function proxyRequest(req, res) {
  const options = {
    hostname: UPSTREAM_URL.hostname,
    port: UPSTREAM_URL.port || 80,
    path: req.url,
    method: req.method,
    headers: {
      ...req.headers,
      host: req.headers.host || `${UPSTREAM_URL.hostname}:${UPSTREAM_URL.port || 80}`,
    },
  };
  const upstreamReq = http.request(options, (upstreamRes) => {
    res.writeHead(upstreamRes.statusCode || 502, upstreamRes.headers);
    upstreamRes.pipe(res);
  });
  upstreamReq.on('error', (err) => {
    if (!res.headersSent) {
      res.writeHead(502, { 'Content-Type': 'application/json' });
    }
    res.end(JSON.stringify({ error: 'Upstream aiostreams unreachable', detail: err.message }));
  });
  req.pipe(upstreamReq);
}

async function handlePlaybackInfo(req, res, parsedUrl, itemId) {
  const bodyChunks = [];
  for await (const chunk of req) bodyChunks.push(chunk);
  const bodyBuf = Buffer.concat(bodyChunks);

  const options = {
    hostname: UPSTREAM_URL.hostname,
    port: UPSTREAM_URL.port || 80,
    path: req.url,
    method: req.method,
    headers: {
      ...req.headers,
      host: req.headers.host || `${UPSTREAM_URL.hostname}:${UPSTREAM_URL.port || 80}`,
      'content-length': Buffer.byteLength(bodyBuf),
    },
  };

  const upstreamReq = http.request(options, (upstreamRes) => {
    const chunks = [];
    upstreamRes.on('data', (c) => chunks.push(c));
    upstreamRes.on('end', async () => {
      const raw = Buffer.concat(chunks);
      const isJson = String(upstreamRes.headers['content-type'] || '').includes('application/json');
      if (upstreamRes.statusCode !== 200 || !isJson || !isBrowserUserAgent(req.headers['user-agent'])) {
        res.writeHead(upstreamRes.statusCode || 200, upstreamRes.headers);
        res.end(raw);
        return;
      }
      let payload;
      try {
        payload = JSON.parse(raw.toString('utf8'));
      } catch (_) {
        res.writeHead(upstreamRes.statusCode, upstreamRes.headers);
        res.end(raw);
        return;
      }

      const firstMs = Array.isArray(payload?.MediaSources) ? payload.MediaSources[0] : null;
      const msId = sanitizeId(String(firstMs?.Id || itemId));
      if (!firstMs || !msId) {
        res.writeHead(upstreamRes.statusCode, upstreamRes.headers);
        res.end(raw);
        return;
      }

      const apiKey = parsedUrl.searchParams.get('api_key') || parsedUrl.searchParams.get('ApiKey') || '';
      const keyQs = apiKey ? `&api_key=${encodeURIComponent(apiKey)}` : '';
      const probeUrl = `${UPSTREAM_URL.origin}/jellyfin/Videos/${encodeURIComponent(itemId)}/stream?MediaSourceId=${encodeURIComponent(msId)}&Static=true${keyQs}`;
      const analysis = await probeUpstreamStream(probeUrl, req.headers);

      if (!analysis || (!analysis.transcodeVideo && !analysis.transcodeAudio)) {
        res.writeHead(upstreamRes.statusCode, upstreamRes.headers);
        res.end(raw);
        return;
      }

      const rewritten = rewritePlaybackInfoForBrowser(payload, {
        itemId,
        transcodeVideo: analysis.transcodeVideo,
        transcodeAudio: analysis.transcodeAudio,
        durationSeconds: analysis.durationSeconds,
        audioIndex: analysis.audioIndex,
        apiKey,
      });
      const out = Buffer.from(JSON.stringify(rewritten), 'utf8');
      const headers = { ...upstreamRes.headers };
      delete headers['content-length'];
      delete headers['content-encoding'];
      headers['content-type'] = 'application/json; charset=utf-8';
      headers['content-length'] = out.length;
      res.writeHead(200, headers);
      res.end(out);
    });
  });

  upstreamReq.on('error', (err) => {
    if (!res.headersSent) res.writeHead(502, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: 'Upstream aiostreams unreachable', detail: err.message }));
  });
  if (bodyBuf.length) upstreamReq.write(bodyBuf);
  upstreamReq.end();
}

async function handleTranscodeRequest(req, res, parsedUrl, itemId, tail) {
  const msId = sanitizeId(parsedUrl.searchParams.get('MediaSourceId') || itemId);
  if (!msId) {
    res.writeHead(400);
    return res.end('Invalid MediaSourceId');
  }
  const transcodeVideo = parsedUrl.searchParams.get('v') === '1';
  const transcodeAudio = parsedUrl.searchParams.get('a') !== '0';
  const durationSeconds = Number(parsedUrl.searchParams.get('dur') || 0) || 0;
  const rawAidx = parsedUrl.searchParams.get('aidx');
  const audioIndex = rawAidx !== null && /^\d+$/.test(rawAidx) ? Number(rawAidx) : null;
  const apiKey = parsedUrl.searchParams.get('api_key') || '';
  const qs = `MediaSourceId=${encodeURIComponent(msId)}&v=${transcodeVideo ? 1 : 0}&a=${transcodeAudio ? 1 : 0}${durationSeconds > 0 ? `&dur=${encodeURIComponent(durationSeconds)}` : ''}${audioIndex !== null ? `&aidx=${audioIndex}` : ''}${apiKey ? `&api_key=${encodeURIComponent(apiKey)}` : ''}`;
  const sessionKey = `${itemId}_${msId}_v${transcodeVideo ? 1 : 0}_a${transcodeAudio ? 1 : 0}_i${audioIndex ?? 'd'}`;
  if (!sanitizeId(sessionKey)) {
    res.writeHead(400);
    return res.end('Invalid session');
  }

  if (tail === 'master.m3u8') {
    const master = [
      '#EXTM3U',
      '#EXT-X-VERSION:3',
      '#EXT-X-STREAM-INF:BANDWIDTH=8000000,CODECS="avc1.640028,mp4a.40.2"',
      `index.m3u8?${qs}`,
      '',
    ].join('\n');
    res.writeHead(200, {
      'Content-Type': 'application/vnd.apple.mpegurl',
      'Cache-Control': 'no-store',
    });
    return res.end(master);
  }

  const keyQs = apiKey ? `&api_key=${encodeURIComponent(apiKey)}` : '';
  const inputUrl = `${UPSTREAM_URL.origin}/jellyfin/Videos/${encodeURIComponent(itemId)}/stream?MediaSourceId=${encodeURIComponent(msId)}&Static=true${keyQs}`;

  if (tail === 'index.m3u8') {
    const vod = buildVodPlaylist(durationSeconds, qs);
    if (vod) {
      ensureTranscodeSession({
        key: sessionKey,
        inputUrl,
        transcodeVideo,
        transcodeAudio,
        audioIndex,
        requestedSegment: 0,
      });
      res.writeHead(200, {
        'Content-Type': 'application/vnd.apple.mpegurl',
        'Cache-Control': 'no-store',
      });
      return res.end(vod);
    }
    const session = ensureTranscodeSession({
      key: sessionKey,
      inputUrl,
      transcodeVideo,
      transcodeAudio,
      audioIndex,
      requestedSegment: 0,
    });
    const playlistPath = path.join(session.dir, 'index.m3u8');
    const ready = await waitForFile(playlistPath, 15000);
    if (!ready) {
      res.writeHead(504);
      return res.end('Transcode startup timed out');
    }
    const content = fs.readFileSync(playlistPath, 'utf8');
    res.writeHead(200, {
      'Content-Type': 'application/vnd.apple.mpegurl',
      'Cache-Control': 'no-store',
    });
    return res.end(content);
  }

  const segMatch = tail.match(/^seg_(\d{5})\.ts$/);
  if (segMatch) {
    const segNum = Number(segMatch[1]);
    const session = ensureTranscodeSession({
      key: sessionKey,
      inputUrl,
      transcodeVideo,
      transcodeAudio,
      audioIndex,
      requestedSegment: segNum,
    });
    const segPath = path.join(session.dir, tail);
    const ready = await waitForFile(segPath, 15000);
    if (!ready) {
      res.writeHead(404);
      return res.end('Segment not found');
    }
    res.writeHead(200, {
      'Content-Type': 'video/mp2t',
      'Cache-Control': 'no-store',
    });
    return fs.createReadStream(segPath).pipe(res);
  }

  res.writeHead(404);
  res.end('Not found');
}

const server = http.createServer((req, res) => {
  const parsedUrl = new URL(req.url, 'http://localhost');
  if (parsedUrl.pathname === '/health') {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    return res.end(JSON.stringify({
      status: 'ok',
      service: 'transcoder',
      vaapi: HAS_VAAPI,
      activeJobs: sessions.size,
      maxJobs: MAX_JOBS,
      preferredLangs: PREFERRED_LANGS,
    }));
  }

  const pbMatch = parsedUrl.pathname.match(/^\/(?:jellyfin\/)?Items\/([^/]+)\/PlaybackInfo$/i);
  if (pbMatch) {
    const itemId = sanitizeId(decodeURIComponent(pbMatch[1]));
    if (itemId) return handlePlaybackInfo(req, res, parsedUrl, itemId);
  }

  const tcMatch = parsedUrl.pathname.match(/^\/(?:jellyfin\/)?Videos\/([^/]+)\/transcode\/([^/]+)$/i);
  if (tcMatch) {
    const itemId = sanitizeId(decodeURIComponent(tcMatch[1]));
    const tail = tcMatch[2];
    if (itemId) return handleTranscodeRequest(req, res, parsedUrl, itemId, tail);
  }

  return proxyRequest(req, res);
});

server.on('upgrade', (req, socket, head) => {
  const net = require('node:net');
  const upstreamSocket = net.connect(Number(UPSTREAM_URL.port || 80), UPSTREAM_URL.hostname, () => {
    const rawHeaders = Object.entries(req.headers)
      .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : v}`)
      .join('\r\n');
    upstreamSocket.write(`${req.method} ${req.url} HTTP/${req.httpVersion}\r\n${rawHeaders}\r\n\r\n`);
    if (head && head.length) upstreamSocket.write(head);
    upstreamSocket.pipe(socket);
    socket.pipe(upstreamSocket);
  });
  upstreamSocket.on('error', () => socket.destroy());
  socket.on('error', () => upstreamSocket.destroy());
});

server.listen(PORT, '0.0.0.0', () => {
  console.log(`[transcoder] Listening on :${PORT} -> ${UPSTREAM_URL.origin} (vaapi=${HAS_VAAPI}, maxJobs=${MAX_JOBS})`);
});
