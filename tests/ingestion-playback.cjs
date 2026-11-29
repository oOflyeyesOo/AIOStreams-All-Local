'use strict';
// Synthetic native-player probe. Coordination is confined to the disposable /coord volume.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const coord = '/coord';
let stage = 'fixture validation';
let browser;
let report = {passed: false};
const write = (name, value) => {
  const temp = `${coord}/${name}.tmp`;
  fs.writeFileSync(temp, JSON.stringify(value));
  fs.renameSync(temp, `${coord}/${name}`);
};

(async () => {
  assert.equal(process.env.AIO_FRESH_INSTALL_TEST, 'true');
  assert(!fs.existsSync(`${coord}/done.json`), 'Coordination volume must be fresh');
  const profile = JSON.parse(fs.readFileSync('/fixture/aiostreams_install.json', 'utf8'));
  assert.equal(profile.password, 'package-test-only-password');
  const token = profile.encrypted_password || profile.encryptedPassword;
  assert(profile.uuid && token);
  const base = `http://aiostreams:3000/stremio/${encodeURIComponent(profile.uuid)}/${encodeURIComponent(token)}`;
  stage = 'stream lookup';
  const response = await fetch(`${base}/stream/movie/tt0000001.json`, {signal: AbortSignal.timeout(30000)});
  assert.equal(response.status, 200);
  const data = await response.json();
  assert(data.streams.some(s => s.url === 'http://media-fixture:8099/media/fixture.webm'));

  browser = await chromium.launch({headless: true});
  const context = await browser.newContext();
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    return ['aiostreams', 'media-fixture'].includes(url.hostname) ? route.continue() : route.abort();
  });
  const page = await context.newPage();
  stage = 'native sign-in';
  const native = await page.goto(`http://aiostreams:3000/jellyfin/${encodeURIComponent(profile.uuid)}/${encodeURIComponent(token)}/web/`, {waitUntil: 'domcontentloaded', timeout: 30000});
  assert.equal(native.status(), 200);
  await page.getByRole('button', {name: /Post-setup acceptance fixture/}).click();
  await page.locator('input[type=password]').fill('package-test-only-password');
  await page.getByRole('button', {name: 'Sign in', exact: true}).click();
  await page.getByText('Generated acceptance video', {exact: true}).first().click();
  stage = 'native playback';
  const playClicked = performance.now();
  await page.getByRole('button', {name: /^(Play|Resume from\b)/}).click();
  const choice = page.getByRole('button', {name: /Local fixture/});
  await page.locator('video:visible').or(choice).first().waitFor({state: 'visible'});
  if (await choice.isVisible()) await choice.click();
  await page.waitForFunction(() => {
    const v = document.querySelector('video');
    return v && v.currentTime > 0 && v.getVideoPlaybackQuality().totalVideoFrames > 0 && !v.error;
  }, null, {timeout: 20000});
  const firstDecodeMs = performance.now() - playClicked;
  await page.evaluate(() => { document.querySelector('video').loop = false; });
  await page.waitForFunction(() => document.querySelector('video').currentTime > 2, null, {timeout: 10000});

  await page.evaluate(() => {
    const v = document.querySelector('video');
    const initialQuality = v.getVideoPlaybackQuality();
    const state = {start: performance.now(), last: v.currentTime, progress: 0, loops: 0,
      waitingEvents: 0, stalledEvents: 0, waitingMs: 0, waitingSince: null,
      errorCode: null, replaced: false, pausedSamples: 0, lowReadySamples: 0,
      frameStart: initialQuality.totalVideoFrames, droppedStart: initialQuality.droppedVideoFrames};
    const sample = () => {
      if (document.querySelector('video') !== v) state.replaced = true;
      if (v.error) state.errorCode = v.error.code;
      let delta = v.currentTime - state.last;
      if (delta < 0 && Number.isFinite(v.duration) && state.last > v.duration - 1 && v.currentTime < 1) {
        delta += v.duration;
        state.loops++;
      }
      if (delta >= 0) state.progress += delta;
      state.last = v.currentTime;
      if (v.paused) state.pausedSamples++;
      if (v.readyState < 3) state.lowReadySamples++;
    };
    v.addEventListener('waiting', () => {
      state.waitingEvents++;
      if (state.waitingSince === null) state.waitingSince = performance.now();
    });
    v.addEventListener('stalled', () => state.stalledEvents++);
    v.addEventListener('playing', () => {
      if (state.waitingSince !== null) state.waitingMs += performance.now() - state.waitingSince;
      state.waitingSince = null;
    });
    const timer = setInterval(sample, 100);
    window.finishIngestionPlayback = () => {
      clearInterval(timer);
      sample();
      const now = performance.now();
      const q = v.getVideoPlaybackQuality();
      return {wallSeconds: (now - state.start) / 1000, mediaSeconds: state.progress,
        frames: q.totalVideoFrames - state.frameStart, droppedFrames: q.droppedVideoFrames - state.droppedStart,
        loops: state.loops, waitingEvents: state.waitingEvents, stalledEvents: state.stalledEvents,
        waitingSeconds: (state.waitingMs + (state.waitingSince === null ? 0 : now - state.waitingSince)) / 1000,
        errorCode: state.errorCode, replaced: state.replaced, pausedSamples: state.pausedSamples,
        lowReadySamples: state.lowReadySamples, playbackRate: v.playbackRate};
    };
  });
  stage = 'concurrent ingestion window';
  write('ready.json', {ready: true, firstDecodeMs, startedAt: new Date().toISOString()});
  const deadline = Date.now() + 180000;
  while (!fs.existsSync(`${coord}/done.json`) && Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  const completed = fs.existsSync(`${coord}/done.json`);
  const stats = await page.evaluate(() => window.finishIngestionPlayback());
  report = {passed: false, firstDecodeMs, ingestionCompleted: completed, ...stats,
    scope: 'Native AIOStreams player decoding a rate-limited synthetic 360p local stream during ingestion; not remote-provider or high-bitrate validation.'};
  assert(completed, 'Ingestion completion marker timed out');
  assert(stats.wallSeconds >= 5, 'Ingestion window too short');
  assert(!stats.errorCode && !stats.replaced, 'Media error or video element replaced');
  assert.equal(stats.playbackRate, 1);
  assert(stats.frames > 10, 'No sustained decoded frames');
  assert(stats.mediaSeconds >= stats.wallSeconds * 0.8, 'Playback made insufficient progress');
  report.passed = true;
})().catch(error => {
  report = {...report, passed: false, stage, errorType: error.name};
  process.exitCode = 1;
}).finally(async () => {
  try { write('playback.json', report); console.log(JSON.stringify(report)); }
  finally { if (browser) await browser.close(); }
});
