"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// Exercise the controller without starting the rest of the page.
const source = fs.readFileSync(path.join(__dirname, "../website/cfb/assets/rewrite-history.js"), "utf8");
const timers = [];
let target, calls = 0;
const engine = {
  DEFAULTS: {winOnly: false},
  replay(season, scores, options) {
    calls++;
    const [index] = Object.keys(scores);
    const game = season.games[index];
    assert.equal(options.from.week, game.week);
    assert.equal(scores[index][0], game.hs);
    const changes = index === "0" && !this.DEFAULTS.winOnly && scores[index][1] >= game.hs;
    return {order: changes ? [1, 0] : [0, 1], cors: [1, 1]};
  }
};

const window = {CorsEngine: engine, RH_DATA: {seasons: [], dec: [], aft: []}};
vm.runInNewContext(source.replace("function whatItTakes()", "window.test = {lab, whatItTakes}; return; $&"), {
  window, document: {getElementById: () => target},
  performance: {now: () => 50 * calls}, setTimeout: fn => timers.push(fn)
});
const {lab, whatItTakes} = window.test;
function open(name) {
  lab.base = {order: [0, 1], snapshots: [{week: 0}, {week: 1}]};
  lab.S = {names: ["A", name], games: [0, 1].map(week => ({week, hs: 7, as: 0, hn: "A", an: name}))};
}
function edit(picks, score = 10) {
  lab.job++;
  lab.picks = picks;
  lab.scores = Object.fromEntries(picks.map(i => [i, [score, 0]]));
  target = {textContent: ""};
  whatItTakes();
}
function finish() {
  while (timers.length) timers.shift()();
  return target.textContent;
}

open("B");
edit([0]);
timers.shift()(); // A partial search cannot populate the memo.
assert.equal(calls, 1); // Yield after a single slow replay.
edit([0, 1]);
assert.equal(finish(), "");
assert.equal(calls, 1);
edit([0]);
const first = finish();
assert.equal(calls, 8);
assert.match(first, /a tie.*7 points.*B first on the tiebreak/);
calls = 0;
edit([0], 24);
assert.equal(timers.length, 0);
assert.equal(finish(), first);
assert.equal(calls, 0);

// Exercise the scheduler as well as the timer fallback above.
let posted = 0;
window.scheduler = {
  postTask(fn, options) {
    assert.equal(options.priority, "background");
    posted++;
    timers.push(fn);
  }
};
edit([1]);
const none = finish();
assert.match(none, /Nothing up to a 60-point B win/);
assert.ok(posted > 0);
assert.equal(calls, 67);
edit([0, 1]);
assert.equal(finish(), "");
edit([1], 27);
assert.equal(finish(), none);
assert.equal(calls, 67);
edit([]);
assert.equal(finish(), "");
edit([0]);
assert.equal(finish(), first);
assert.equal(calls, 67);

lab.S.games[0].as = 4;
edit([0]);
assert.match(finish(), /3 points/);
engine.DEFAULTS.winOnly = true;
edit([0]);
assert.equal(finish(), none);
engine.DEFAULTS.winOnly = false;
open("C");
edit([0]);
assert.match(finish(), /C first/);
