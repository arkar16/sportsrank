/* stdin: {season: engine season, target: team index, options?: search limits}.
   Compare the solver to independent full replays of every subset on tiny seasons. */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const engine = require("../website/cfb/assets/rewrite-history-engine.js");
const solver = require("../website/cfb/assets/shortest-path.js");

async function check({season, target, options = {}}) {
  season.weeks = [];
  for (const game of season.games) (season.weeks[game.week] ||= []).push(game);
  const {maxMargin = 14, maxFlips = 6} = options;
  const games = season.games.filter(g => !g.hd && !g.ad && g.hs !== g.as &&
    (maxMargin === null || Math.abs(g.hs - g.as) <= maxMargin));
  assert.ok(games.length <= 12, "Brute force is only for tiny seasons");
  const solutions = [];
  for (let mask = 0; mask < 2 ** games.length; mask++) {
    const chosen = games.filter((_, i) => mask & (1 << i));
    if (chosen.length > maxFlips) continue;
    const scores = Object.fromEntries(chosen.map(g => [g.i, [g.as, g.hs]]));
    if (engine.replay(season, scores).order[0] === target) solutions.push(chosen.map(g => g.i));
  }
  solutions.sort((a, b) => a.length - b.length);
  // Observe the solver before making our own independent verification call.
  const replay = engine.replay;
  const calls = [];
  engine.replay = (s, scores, opts) => {
    calls.push({scores, resumed: Boolean(opts?.from)});
    return replay(s, scores, opts);
  };
  const result = await solver.search(season, target, options);
  if (result.status === "found") {
    assert.deepEqual(calls.at(-1), {scores: result.scores, resumed: false});
    assert.equal(calls.length, result.stats.replays + 2);
    const out = replay(season, result.scores);
    assert.equal(out.order[0], target);
    assert.equal(out.cors[target], result.after.rating);
    assert.equal(result.after.rank, 1);
    for (const flip of result.flips) {
      const g = season.games[flip.i];
      assert.deepEqual(flip.actual, [g.hs, g.as]);
      assert.deepEqual(flip.rewritten, [g.as, g.hs]);
      assert.deepEqual(result.scores[flip.i], flip.rewritten);
      assert.equal(flip.week, g.week);
      assert.equal(flip.swing, 2 * Math.abs(g.hs - g.as));
    }
  }
  process.stdout.write(JSON.stringify({result, solutions}));
}

check(JSON.parse(fs.readFileSync(0, "utf8"))).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
