"use strict";
const assert = require("assert");
const W = require("../newsedit_core/ui/waveform.js");

// lag text
assert.strictEqual(W.formatLag(480, "25/1"), "+480 ms (+12 frames)");
assert.strictEqual(W.formatLag(-40, 25), "-40 ms (-1 frames)");
assert.strictEqual(W.formatLag(0, "25/1"), "0 ms (0 frames)");
assert.ok(W.formatLag(500, "25/1").includes("off the frame grid"));
assert.strictEqual(W.msToFrames(1001, "30000/1001"), 30);
assert.ok(Math.abs(W.framesToMs(30, "30000/1001") - 1001) < 1e-9);

// overlap and window
assert.deepStrictEqual(W.overlap(2000, 10, 20), [0, 10]);
assert.deepStrictEqual(W.overlap(-3000, 10, 5), [3, 8]);
assert.deepStrictEqual(W.overlap(30000, 10, 5), [0, 0]);
assert.deepStrictEqual(W.windowFor(1, 4, 10), { start: 0, dur: 4 });
assert.deepStrictEqual(W.windowFor(9.9, 4, 10), { start: 6, dur: 4 });
assert.deepStrictEqual(W.windowFor(5, 40, 10), { start: 0, dur: 10 });

// columns: buckets land in the right pixels, offset moves them, gaps stay empty
const peaks = [[-10, 10], [-50, 50], [-20, 20], [-100, 100]];
assert.deepStrictEqual(W.columns(peaks, 1, 0, 0, 4, 4), peaks);
assert.deepStrictEqual(W.columns(peaks, 1, 2, 0, 4, 4), [null, null, [-10, 10], [-50, 50]]);
assert.deepStrictEqual(W.columns(peaks, 1, -1, 0, 4, 4), [[-50, 50], [-20, 20], [-100, 100], null]);
assert.deepStrictEqual(W.columns(peaks, 1, 0, 0, 2, 4), [[-10, 10], [-10, 10], [-50, 50], [-50, 50]]);   // zoomed in
assert.deepStrictEqual(W.columns(peaks, 1, 0, 0, 4, 2), [[-50, 50], [-100, 100]]);                       // fewer pixels: min/max merge
assert.deepStrictEqual(W.columns(peaks, 1, 0, 0, 8, 2), [[-100, 100], null]);                           // zoomed out: data fills half the view
assert.deepStrictEqual(W.columns([], 1, 0, 0, 4, 3), [null, null, null]);
assert.deepStrictEqual(W.columns(peaks, 1, 100, 0, 4, 4), [null, null, null, null]);                    // entirely off screen

// drawLane paints one vertical bar per occupied column
const rects = [];
W.drawLane({ fillRect: (...a) => rects.push(a), set fillStyle(v) { this.c = v; } }, [[-100, 100], null, [0, 0]], 10, 40, "#fff");
assert.strictEqual(rects.length, 2);
assert.deepStrictEqual(rects[0].slice(0, 1), [0]);
assert.ok(rects[0][3] > 30);      // full-scale fills nearly the whole lane
assert.strictEqual(rects[1][3], 1);
console.log("waveform.js: all checks passed");
