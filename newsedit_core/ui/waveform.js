"use strict";
/* Pure helpers for the sync waveform view (no DOM here, so they can be tested in Node). */
(function (root) {
  const W = {};

  W.fpsValue = function (fps) {            // "30000/1001" or "25/1" or 25
    if (typeof fps === "number") return fps;
    const [n, d] = String(fps).split("/");
    return Number(n) / Number(d || 1);
  };
  W.msToFrames = (ms, fps) => Math.round((ms / 1000) * W.fpsValue(fps));
  W.framesToMs = (frames, fps) => (frames / W.fpsValue(fps)) * 1000;

  W.formatLag = function (ms, fps) {
    const frames = W.msToFrames(ms, fps);
    const off = ms - W.framesToMs(frames, fps);
    const sign = (v) => (v > 0 ? "+" : v < 0 ? "-" : "");
    const txt = sign(ms) + Math.abs(ms).toFixed(ms % 1 ? 1 : 0) + " ms (" + sign(frames) + Math.abs(frames) + " frames";
    return txt + (Math.abs(off) >= 0.5 ? ", " + sign(off) + Math.abs(off).toFixed(1) + " ms off the frame grid" : "") + ")";
  };

  /* Picture-clip time covered by both clips when the sound clip runs `lagMs` later. */
  W.overlap = function (lagMs, durRef, durTarget) {
    const lag = lagMs / 1000;
    const lo = Math.max(0, -lag), hi = Math.min(durRef, durTarget - lag);
    return [lo, Math.max(lo, hi)];
  };

  /* A window of `span` seconds around `center`, kept inside [0, total]. */
  W.windowFor = function (center, span, total) {
    const dur = Math.min(span, total);
    const start = Math.min(Math.max(center - dur / 2, 0), Math.max(total - dur, 0));
    return { start: start, dur: dur };
  };

  /* For each pixel column, the [min, max] of the buckets that fall in it (null where there is no data).
     peaks: [[min,max],...] in -100..100; bucket i covers [i*bucketSeconds, (i+1)*bucketSeconds) + offsetSeconds. */
  W.columns = function (peaks, bucketSeconds, offsetSeconds, viewStart, viewDur, width) {
    const cols = new Array(width).fill(null);
    if (!peaks || !peaks.length || viewDur <= 0 || width <= 0) return cols;
    const scale = width / viewDur;
    for (let i = 0; i < peaks.length; i++) {
      const t0 = i * bucketSeconds + offsetSeconds;
      const x0 = Math.floor((t0 - viewStart) * scale);
      const x1 = Math.max(x0, Math.ceil((t0 + bucketSeconds - viewStart) * scale) - 1);
      if (x1 < 0 || x0 >= width) continue;
      const lo = peaks[i][0], hi = peaks[i][1];
      for (let x = Math.max(x0, 0); x <= Math.min(x1, width - 1); x++) {
        const c = cols[x];
        if (c === null) cols[x] = [lo, hi];
        else { if (lo < c[0]) c[0] = lo; if (hi > c[1]) c[1] = hi; }
      }
    }
    return cols;
  };

  /* Draw a lane into a 2D context: columns from W.columns, centred on the lane's middle line. */
  W.drawLane = function (ctx, cols, top, height, color) {
    const mid = top + height / 2, half = height / 2 - 1;
    ctx.fillStyle = color;
    for (let x = 0; x < cols.length; x++) {
      const c = cols[x];
      if (!c) continue;
      const y1 = mid - (c[1] / 100) * half, y2 = mid - (c[0] / 100) * half;
      ctx.fillRect(x, y1, 1, Math.max(1, y2 - y1));
    }
  };

  root.Waveform = W;
  if (typeof module !== "undefined" && module.exports) module.exports = W;
})(typeof window !== "undefined" ? window : globalThis);
