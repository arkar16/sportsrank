/* Search the unedited season. One step is a swap of a decided FBS game's final score. */
(function (root, factory) {
  "use strict";
  if (typeof module !== "undefined" && module.exports) module.exports = factory(require("./rewrite-history-engine.js"));
  else root.ShortestPath = factory(root.CorsEngine);
})(typeof self !== "undefined" ? self : this, function (engine) {
  "use strict";

  function margin(game) { return Math.abs(game.hs - game.as); }
  function compareGames(a, b) { return margin(a) - margin(b) || a.i - b.i; }

  function standing(out, team) {
    const rival = out.order[out.order[0] === team ? 1 : 0];
    return {
      rank: out.rank[team], rating: out.cors[team],
      lead: rival === undefined ? 0 : engine.rounded(out.cors[team] - out.cors[rival])
    };
  }

  function swaps(games) {
    const scores = {};
    for (const g of games) scores[g.i] = [g.as, g.hs];
    return scores;
  }

  // Compare paths at the same depth. Stable iteration breaks ties on equal costs.
  function cost(a, b) { return a.wide - b.wide || a.swing - b.swing; }
  function byLead(a, b) { return b.lead - a.lead || a.rank - b.rank || cost(a, b); }

  function* combinations(games, size, start = 0, prefix = []) {
    if (!size) { yield prefix; return; }
    for (let i = start; i <= games.length - size; i++) {
      yield* combinations(games, size - 1, i + 1, prefix.concat(games[i]));
    }
  }

  // Extend several promising paths with the games that most improved the target's
  // gap on their own. Distinct orders of the same changes use just one replay.
  function* extensions(previous, singles) {
    const seen = new Set();
    for (const game of singles.slice(0, 16)) {
      for (const path of previous.slice(0, 6)) {
        if (path.games.includes(game)) continue;
        const games = path.games.concat(game).sort(compareGames);
        const key = games.map(g => g.i).join(",");
        if (seen.has(key)) continue;
        seen.add(key);
        yield games;
      }
    }
  }

  // maxReplays counts candidate rewrites, excluding the original and the final
  // independent verification. It can never truncate the mandatory single-flip scan.
  async function search(season, target, options = {}) {
    const {maxMargin = 14, maxFlips = 6, signal, onProgress} = options;
    const eligible = season.games.filter(g => g.hd === 0 && g.ad === 0 && g.hs !== g.as &&
      (maxMargin === null || margin(g) <= maxMargin)).sort(compareGames);
    const n = eligible.length, limit = Math.min(n, maxFlips);
    const budget = Math.max(n, options.maxReplays ?? Math.max(600, n + 180));
    const stats = {eligible: n, maxMargin, maxFlips, replays: 0, exhaustiveDepth: 0};
    const base = engine.replay(season, null, {snapshots: true});
    const before = standing(base, target);
    function result(status, exact, flips = [], scores = {}, after = null) {
      return {status, exact, target, before, after, flips, scores, stats};
    }
    if (base.order[0] === target) return result("already_first", true, [], {}, before);

    let previous, singles, size = 1;
    let until = 0;
    for (let depth = 1; depth <= limit && stats.replays < budget; depth++) {
      size = Math.round(size * (n - depth + 1) / depth);
      const remaining = budget - stats.replays;
      const full = size <= remaining;
      // Leave room to try deeper paths when this entire layer won't fit.
      const allowance = full ? size : Math.ceil(remaining / (limit - depth + 1));
      const paths = full ? combinations(eligible, depth) : extensions(previous, singles);
      const layer = [];
      let winner = null;
      for (const games of paths) {
        if (stats.replays % 8 === 0 || performance.now() >= until) {
          if (onProgress) onProgress({...stats, depth});
          await new Promise(resolve => setTimeout(resolve, 0));
          until = performance.now() + 12;
        }
        if (signal && signal.aborted) return result("cancelled", false);
        const first = Math.min(...games.map(g => g.week));
        const out = engine.replay(season, swaps(games), {from: base.snapshots[first]});
        stats.replays++;
        const path = {
          games, ...standing(out, target),
          wide: games.filter(g => margin(g) > 8).length,
          swing: games.reduce((total, g) => total + 2 * margin(g), 0)
        };
        layer.push(path);
        if (out.order[0] === target && (!winner || cost(path, winner) < 0)) winner = path;
        if (layer.length >= allowance) break;
      }
      // A partial layer can prove length (e.g. two after every single failed),
      // but it cannot prove that its winner is the cheapest at that length.
      const shortest = stats.exhaustiveDepth === depth - 1;
      if (shortest && layer.length === size) stats.exhaustiveDepth = depth;
      if (winner) {
        const scores = swaps(winner.games);
        const verified = engine.replay(season, scores);
        if (verified.order[0] !== target) throw Error("Full replay did not put the selected team first");
        const flips = winner.games.map(g => ({
          i: g.i, week: g.week, actual: [g.hs, g.as], rewritten: scores[g.i],
          margin: margin(g), swing: 2 * margin(g)
        }));
        return result("found", shortest, flips, scores, standing(verified, target));
      }
      previous = layer.sort(byLead);
      if (depth === 1) singles = previous.map(path => path.games[0]);
    }
    return result("no_path", stats.exhaustiveDepth === limit);
  }

  return {search};
});
