/* Replays seasons with the page engine so the Python side can compare them with the model.

   stdin:  {"seasons": [engine season, ...],          consecutive seasons, oldest first
            "flips": [{"season": position, "scores": {gameIndex: [home, away]},
                       "full": bool, "chain": seasons to follow}, ...]}
   stdout: {"baseline": [{"cors": [...hundredths], "rank": [...], "record": [...]}, ...],
            "flips":    [{"cors": [...], "rank": [...],
                          "later": [{"top": position, "lead": hundredths}, ...]}, ...]} */
"use strict";
const engine = require("../website/cfb/assets/rewrite-history-engine.js");

function prepare(season) {
  const weeks = [];
  for (const game of season.games) (weeks[game.week] = weeks[game.week] || []).push(game);
  return Object.assign({}, season, {weeks});
}

function cents(values) {
  return Array.from(values, (value) => Math.round(value * 100));
}

function record(out, i) {
  return out.ties[i] ? `${out.wins[i]}-${out.losses[i]}-${out.ties[i]}` : `${out.wins[i]}-${out.losses[i]}`;
}

/* The archive's #1 for a season, and how far ahead of everyone else it is in a rewritten table. */
function leadOf(out, champion) {
  const table = cents(out.cors);
  let best = -Infinity;
  for (let i = 0; i < table.length; i++) if (i !== champion && table[i] > best) best = table[i];
  return table[champion] - best;
}

let text = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { text += chunk; });
process.stdin.on("end", () => {
  const input = JSON.parse(text);
  const seasons = input.seasons.map(prepare);
  const runs = seasons.map((season) => engine.replay(season, null, {snapshots: true}));
  const baseline = runs.map((out, s) => ({
    cors: cents(out.cors),
    rank: Array.from(out.rank),
    record: seasons[s].names.map((_, i) => record(out, i)),
  }));
  const flips = (input.flips || []).map((flip) => {
    const season = seasons[flip.season];
    /* Resume from the week of the earliest rewritten game, as the page does. */
    let first = Infinity;
    for (const index of Object.keys(flip.scores)) first = Math.min(first, season.games[index].week);
    const resumed = engine.replay(season, flip.scores, {from: runs[flip.season].snapshots[first]});
    if (flip.full) {
      const full = engine.replay(season, flip.scores);
      for (let i = 0; i < season.k; i++) {
        if (full.cors[i] !== resumed.cors[i] || full.rank[i] !== resumed.rank[i] ||
            full.end.fast[i] !== resumed.end.fast[i] || full.end.variance[i] !== resumed.end.variance[i]) {
          throw new Error(`resumed replay differs from a full one in ${season.year}`);
        }
      }
      if (full.end.hfa !== resumed.end.hfa) throw new Error(`resumed home-field estimate differs in ${season.year}`);
    }
    const later = [];
    const book = engine.ledger();
    engine.record(book, season, resumed);
    for (let step = 1; step <= (flip.chain || 0); step++) {
      const next = seasons[flip.season + step];
      const out = engine.replay(next, null, {state: engine.stateFor(next, book)});
      engine.record(book, next, out);
      later.push({top: out.order[0], lead: leadOf(out, runs[flip.season + step].order[0])});
    }
    return {cors: cents(resumed.cors), rank: Array.from(resumed.rank), later};
  });
  process.stdout.write(JSON.stringify({baseline, flips}));
});
