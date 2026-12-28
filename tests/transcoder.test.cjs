'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const {
  analyzeStreams,
  buildFfmpegArgs,
  buildVodPlaylist,
  isBrowserUserAgent,
  needsAudioTranscode,
  needsVideoTranscode,
  rewritePlaybackInfoForBrowser,
  sanitizeId,
  selectBestAudioStream,
} = require('../docker/transcoder/codec_policy.js');

test('isBrowserUserAgent distinguishes browsers from native media clients', () => {
  assert.equal(isBrowserUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36'), true);
  assert.equal(isBrowserUserAgent('Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0'), true);
  assert.equal(isBrowserUserAgent('JellyfinMediaPlayer/1.11.1'), false);
  assert.equal(isBrowserUserAgent('Infuse/8.0 CFNetwork/1498 Darwin/23.6.0'), false);
  assert.equal(isBrowserUserAgent('Stremio/4.4.168'), false);
  assert.equal(isBrowserUserAgent(''), false);
});

test('selectBestAudioStream prefers browser-safe preferred language over surround', () => {
  const streams = [
    { index: 1, codec_type: 'audio', codec_name: 'eac3', tags: { language: 'eng' } },
    { index: 2, codec_type: 'audio', codec_name: 'aac', tags: { language: 'eng' } },
    { index: 3, codec_type: 'audio', codec_name: 'aac', tags: { language: 'jpn' } },
  ];
  const picked = selectBestAudioStream(streams, ['eng', 'en']);
  assert.equal(picked.index, 2);

  const surroundOnly = selectBestAudioStream([streams[0], streams[2]], ['eng', 'en']);
  assert.equal(surroundOnly.index, 1);
});

test('analyzeStreams keeps browser-safe h264+aac as direct play and flags ac3/hevc', () => {
  const safe = analyzeStreams({
    format: { duration: '5400.5' },
    streams: [
      { index: 0, codec_type: 'video', codec_name: 'h264', pix_fmt: 'yuv420p', profile: 'High' },
      { index: 1, codec_type: 'audio', codec_name: 'aac', tags: { language: 'eng' } },
    ],
  });
  assert.equal(safe.transcodeVideo, false);
  assert.equal(safe.transcodeAudio, false);
  assert.equal(safe.durationSeconds, 5400.5);

  const audioOnly = analyzeStreams({
    streams: [
      { index: 0, codec_type: 'video', codec_name: 'h264', pix_fmt: 'yuv420p' },
      { index: 1, codec_type: 'audio', codec_name: 'eac3', tags: { language: 'eng' } },
    ],
  });
  assert.equal(audioOnly.transcodeVideo, false);
  assert.equal(audioOnly.transcodeAudio, true);
  assert.equal(audioOnly.audioIndex, 1);

  const both = analyzeStreams({
    streams: [
      { index: 0, codec_type: 'video', codec_name: 'hevc', pix_fmt: 'yuv420p10le' },
      { index: 1, codec_type: 'audio', codec_name: 'dts' },
    ],
  });
  assert.equal(both.transcodeVideo, true);
  assert.equal(both.transcodeAudio, true);
  assert.equal(needsVideoTranscode({ codec_name: 'h264', pix_fmt: 'yuv420p10le' }), true);
  assert.equal(needsAudioTranscode({ codec_name: 'opus' }), false);
});

test('buildVodPlaylist emits full seekable VOD playlist with exact tail duration', () => {
  const m3u8 = buildVodPlaylist(10.5, 'MediaSourceId=ms1&v=0&a=1', 4);
  assert.ok(m3u8.includes('#EXT-X-PLAYLIST-TYPE:VOD'));
  assert.ok(m3u8.includes('#EXT-X-ENDLIST'));
  assert.ok(m3u8.includes('seg_00000.ts?MediaSourceId=ms1&v=0&a=1'));
  assert.ok(m3u8.includes('#EXTINF:2.500,\nseg_00002.ts?MediaSourceId=ms1&v=0&a=1'));
  assert.equal(buildVodPlaylist(0), null);
});

test('buildFfmpegArgs builds copy-video/aac-audio, follow-seek, and vaapi/x264 HLS commands', () => {
  const audioArgs = buildFfmpegArgs({
    inputUrl: 'http://aiostreams:3000/jellyfin/Videos/abc/stream',
    audioStreamIndex: 2,
    transcodeVideo: false,
    transcodeAudio: true,
    outputDir: '/tmp/transcode-cache/s1',
  });
  assert.ok(audioArgs.includes('0:2?'));
  assert.ok(audioArgs.includes('-c:v') && audioArgs[audioArgs.indexOf('-c:v') + 1] === 'copy');
  assert.ok(audioArgs.includes('-c:a') && audioArgs[audioArgs.indexOf('-c:a') + 1] === 'aac');

  const vaapiArgs = buildFfmpegArgs({
    inputUrl: 'http://aiostreams:3000/jellyfin/Videos/abc/stream',
    startSeconds: 120,
    startNumber: 30,
    transcodeVideo: true,
    transcodeAudio: true,
    useVaapi: true,
    outputDir: '/tmp/transcode-cache/s2',
  });
  assert.ok(vaapiArgs.includes('-ss') && vaapiArgs[vaapiArgs.indexOf('-ss') + 1] === '120');
  assert.ok(vaapiArgs.includes('-output_ts_offset') && vaapiArgs[vaapiArgs.indexOf('-output_ts_offset') + 1] === '120');
  assert.ok(vaapiArgs.includes('-start_number') && vaapiArgs[vaapiArgs.indexOf('-start_number') + 1] === '30');
  assert.ok(vaapiArgs.includes('h264_vaapi'));
});

test('rewritePlaybackInfoForBrowser sets HLS TranscodingUrl with duration and audioIndex', () => {
  const orig = {
    MediaSources: [{ Id: 'ms1', SupportsDirectPlay: true, SupportsTranscoding: false }],
  };
  const untouched = rewritePlaybackInfoForBrowser(orig, {
    itemId: 'item1',
    transcodeVideo: false,
    transcodeAudio: false,
  });
  assert.equal(untouched.MediaSources[0].SupportsDirectPlay, true);

  const rewritten = rewritePlaybackInfoForBrowser(orig, {
    itemId: 'item1',
    transcodeVideo: false,
    transcodeAudio: true,
    durationSeconds: 3600,
    audioIndex: 2,
    apiKey: 'tok123',
  });
  assert.equal(rewritten.MediaSources[0].SupportsDirectPlay, false);
  assert.equal(rewritten.MediaSources[0].SupportsTranscoding, true);
  assert.equal(
    rewritten.MediaSources[0].TranscodingUrl,
    '/jellyfin/Videos/item1/transcode/master.m3u8?MediaSourceId=ms1&v=0&a=1&dur=3600.000&aidx=2&api_key=tok123'
  );
  assert.equal(sanitizeId('../etc/passwd'), null);
  assert.equal(sanitizeId('item_123-abc'), 'item_123-abc');
});
