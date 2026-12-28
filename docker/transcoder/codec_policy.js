'use strict';

const BROWSER_SAFE_AUDIO = new Set(['aac', 'mp3', 'opus', 'vorbis', 'flac']);
const BROWSER_SAFE_VIDEO = new Set(['h264', 'vp8', 'vp9', 'av1']);
const NATIVE_CLIENT_RE = /(jellyfin|infuse|kodi|mpv|vlc|stremio|okhttp|lavf|dalvik|cfnetwork|exoplayer)/i;
const BROWSER_UA_RE = /(mozilla\/.*(chrome|firefox|safari|edg|opr))/i;
const SEGMENT_DURATION = 4;

function isBrowserUserAgent(ua) {
  if (!ua || typeof ua !== 'string') return false;
  if (NATIVE_CLIENT_RE.test(ua)) return false;
  return BROWSER_UA_RE.test(ua);
}

function needsAudioTranscode(audioStream) {
  if (!audioStream || !audioStream.codec_name) return false;
  const codec = String(audioStream.codec_name).toLowerCase();
  return !BROWSER_SAFE_AUDIO.has(codec);
}

function needsVideoTranscode(videoStream) {
  if (!videoStream || !videoStream.codec_name) return false;
  const codec = String(videoStream.codec_name).toLowerCase();
  if (!BROWSER_SAFE_VIDEO.has(codec)) return true;
  const pixFmt = String(videoStream.pix_fmt || '').toLowerCase();
  if (pixFmt.includes('10') || pixFmt.includes('12')) return true;
  const profile = String(videoStream.profile || '').toLowerCase();
  if (profile.includes('10')) return true;
  return false;
}

function normalizeLangList(raw) {
  return String(raw || 'eng,en')
    .split(',')
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
}

function selectBestAudioStream(audioStreams, preferredLangs = ['eng', 'en']) {
  if (!Array.isArray(audioStreams) || !audioStreams.length) return null;
  const langs = Array.isArray(preferredLangs) ? preferredLangs : normalizeLangList(preferredLangs);
  const matchesLang = (s) => {
    const lang = String(s?.tags?.language || '').trim().toLowerCase();
    return Boolean(lang && langs.some((p) => lang === p || lang.startsWith(p)));
  };
  const isSafe = (s) => !needsAudioTranscode(s);

  return (
    audioStreams.find((s) => matchesLang(s) && isSafe(s)) ||
    audioStreams.find((s) => matchesLang(s)) ||
    audioStreams.find((s) => isSafe(s)) ||
    audioStreams.find((s) => s?.disposition?.default) ||
    audioStreams[0]
  );
}

function analyzeStreams(probeJson, preferredLangs = ['eng', 'en']) {
  const streams = Array.isArray(probeJson?.streams) ? probeJson.streams : [];
  const video = streams.find((s) => s && s.codec_type === 'video') || null;
  const audioStreams = streams.filter((s) => s && s.codec_type === 'audio');
  const audio = selectBestAudioStream(audioStreams, preferredLangs);
  const durationRaw = Number(probeJson?.format?.duration || video?.duration || 0);
  const durationSeconds = Number.isFinite(durationRaw) && durationRaw > 0 ? durationRaw : 0;
  return {
    videoCodec: video?.codec_name || null,
    audioCodec: audio?.codec_name || null,
    audioIndex: Number.isInteger(audio?.index) ? audio.index : null,
    audioLanguage: audio?.tags?.language || null,
    durationSeconds,
    transcodeVideo: needsVideoTranscode(video),
    transcodeAudio: needsAudioTranscode(audio),
  };
}

function sanitizeId(raw) {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!/^[A-Za-z0-9_.-]{1,128}$/.test(trimmed) || trimmed.includes('..')) return null;
  return trimmed;
}

function buildVodPlaylist(durationSeconds, querySuffix = '', segDuration = SEGMENT_DURATION) {
  const total = Number(durationSeconds);
  if (!Number.isFinite(total) || total <= 0) return null;
  const count = Math.max(1, Math.ceil(total / segDuration));
  const lines = [
    '#EXTM3U',
    '#EXT-X-VERSION:3',
    `#EXT-X-TARGETDURATION:${segDuration}`,
    '#EXT-X-MEDIA-SEQUENCE:0',
    '#EXT-X-PLAYLIST-TYPE:VOD',
  ];
  const qs = querySuffix ? `?${querySuffix}` : '';
  for (let i = 0; i < count; i++) {
    const remaining = total - i * segDuration;
    const dur = i === count - 1 ? Math.max(0.1, Number(remaining.toFixed(3))) : segDuration;
    const num = String(i).padStart(5, '0');
    lines.push(`#EXTINF:${dur.toFixed(3)},`);
    lines.push(`seg_${num}.ts${qs}`);
  }
  lines.push('#EXT-X-ENDLIST', '');
  return lines.join('\n');
}

function buildFfmpegArgs({
  inputUrl,
  startSeconds = 0,
  startNumber = 0,
  audioStreamIndex = null,
  transcodeVideo = false,
  transcodeAudio = true,
  useVaapi = false,
  outputDir,
  segDuration = SEGMENT_DURATION,
}) {
  const args = ['-hide_banner', '-loglevel', 'warning'];
  if (Number.isFinite(startSeconds) && startSeconds > 0) {
    args.push('-ss', String(Math.floor(startSeconds)));
  }
  args.push(
    '-reconnect', '1',
    '-reconnect_streamed', '1',
    '-reconnect_delay_max', '5',
    '-i', inputUrl,
    '-map', '0:v:0?',
    '-map', Number.isInteger(audioStreamIndex) ? `0:${audioStreamIndex}?` : '0:a:0?'
  );
  if (transcodeVideo) {
    if (useVaapi) {
      args.push('-vaapi_device', '/dev/dri/renderD128', '-vf', 'format=nv12,hwupload', '-c:v', 'h264_vaapi', '-qp', '22');
    } else {
      args.push('-c:v', 'libx264', '-preset', 'veryfast', '-crf', '22', '-pix_fmt', 'yuv420p');
    }
  } else {
    args.push('-c:v', 'copy');
  }
  if (transcodeAudio) {
    args.push('-c:a', 'aac', '-ac', '2', '-b:a', '192k');
  } else {
    args.push('-c:a', 'copy');
  }
  if (Number.isFinite(startSeconds) && startSeconds > 0) {
    args.push('-output_ts_offset', String(Math.floor(startSeconds)));
  }
  args.push(
    '-f', 'hls',
    '-hls_time', String(segDuration),
    '-hls_list_size', '0',
    '-start_number', String(Math.max(0, Math.floor(startNumber))),
    '-hls_flags', 'independent_segments',
    '-hls_segment_filename', `${outputDir}/seg_%05d.ts`,
    `${outputDir}/index.m3u8`
  );
  return args;
}

function rewritePlaybackInfoForBrowser(
  payload,
  { itemId, transcodeVideo, transcodeAudio, durationSeconds = 0, audioIndex = null, apiKey = '' }
) {
  if (!payload || !Array.isArray(payload.MediaSources) || !payload.MediaSources.length) {
    return payload;
  }
  if (!transcodeVideo && !transcodeAudio) {
    return payload;
  }
  const cloned = JSON.parse(JSON.stringify(payload));
  const keyParam = apiKey ? `&api_key=${encodeURIComponent(apiKey)}` : '';
  const durParam = durationSeconds > 0 ? `&dur=${encodeURIComponent(durationSeconds.toFixed(3))}` : '';
  const audParam = Number.isInteger(audioIndex) ? `&aidx=${audioIndex}` : '';
  for (const ms of cloned.MediaSources) {
    const msId = sanitizeId(String(ms.Id || itemId)) || itemId;
    ms.SupportsDirectPlay = false;
    ms.SupportsDirectStream = false;
    ms.SupportsTranscoding = true;
    ms.TranscodingSubProtocol = 'hls';
    ms.TranscodingContainer = 'ts';
    ms.TranscodingUrl = `/jellyfin/Videos/${encodeURIComponent(itemId)}/transcode/master.m3u8?MediaSourceId=${encodeURIComponent(msId)}&v=${transcodeVideo ? 1 : 0}&a=${transcodeAudio ? 1 : 0}${durParam}${audParam}${keyParam}`;
  }
  return cloned;
}

module.exports = {
  SEGMENT_DURATION,
  analyzeStreams,
  buildFfmpegArgs,
  buildVodPlaylist,
  isBrowserUserAgent,
  needsAudioTranscode,
  needsVideoTranscode,
  normalizeLangList,
  rewritePlaybackInfoForBrowser,
  sanitizeId,
  selectBestAudioStream,
};
