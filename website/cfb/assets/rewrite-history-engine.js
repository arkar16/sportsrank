/* CORS v1.1.0 season replay for the Rewrite History page.

   A line-for-line port of replay_seasons in cfb/cors_v1.py: the preseason seeding,
   the weekly fit and the end-of-season carryover. It starts each season from the
   ratings the Python model carried into it, so it never replays earlier history.
   The generator checks this port against the Python model before it writes the page. */
(function (root) {
  "use strict";

  var NU = 14.0;
  var VAR_GAME = 15.0 * 15.0;
  var VAR_FCS = 22.0 * 22.0;
  var VAR_OTHER = 24.0 * 24.0;
  var VAR_WEEK = 1.6900000000000002;            /* SIGMA_WK ** 2 */
  var VAR_OFFSEASON = 56.25;                    /* SIGMA_OFF ** 2 */
  var VAR_INITIAL = 144.0;                      /* INITIAL_SD ** 2 */
  var VAR_TIER_OFFSEASON = 16.0;
  var RETURN_DECAY = 0.7224999999999999;        /* RETURN_VAR_DECAY ** 2 */
  var CARRY = [1.0, 0.96, 0.9216, 0.8847359999999999]; /* CARRY_TOTAL ** years away */
  var W_SLOW = 0.5;
  var ALPHA_SLOW = 0.28;
  var ENTRANT_PRIOR = -10.0;
  var HFA_MEMORY = 0.65;
  var FCS_MIN_YEAR = 2003;
  var FCS_BLOWOUT_MARGIN = 35.0;
  var FCS_MARGIN_HEADROOM = 7.0;
  var FBS = 0, FCS = 1;

  /* numpy's pairwise summation, so a mean here is the mean numpy returns. */
  function pairwise(a, start, n) {
    var i, res;
    if (n < 8) {
      res = 0.0;
      for (i = 0; i < n; i++) res += a[start + i];
      return res;
    }
    if (n <= 128) {
      var r0 = a[start], r1 = a[start + 1], r2 = a[start + 2], r3 = a[start + 3];
      var r4 = a[start + 4], r5 = a[start + 5], r6 = a[start + 6], r7 = a[start + 7];
      var stop = n - (n % 8);
      for (i = 8; i < stop; i += 8) {
        r0 += a[start + i]; r1 += a[start + i + 1]; r2 += a[start + i + 2]; r3 += a[start + i + 3];
        r4 += a[start + i + 4]; r5 += a[start + i + 5]; r6 += a[start + i + 6]; r7 += a[start + i + 7];
      }
      res = ((r0 + r1) + (r2 + r3)) + ((r4 + r5) + (r6 + r7));
      for (; i < n; i++) res += a[start + i];
      return res;
    }
    var half = Math.floor(n / 2);
    half -= half % 8;
    return pairwise(a, start, half) + pairwise(a, start + half, n - half);
  }

  function fbsMean(mu, k) {
    return k > 0 ? (0.0 + pairwise(mu, 0, k)) / k : 0.0;
  }

  /* Python's sum() of floats: Neumaier's compensated summation. */
  function compensatedSum(values) {
    var total = 0.0, lost = 0.0;
    for (var i = 0; i < values.length; i++) {
      var x = values[i], t = total + x;
      if (Math.abs(total) >= Math.abs(x)) lost += (total - t) + x;
      else lost += (x - t) + total;
      total = t;
    }
    if (lost && isFinite(lost)) total += lost;
    return total;
  }

  /* Round half away from zero to two places, as the published tables do. */
  function rounded(value) {
    var out = Math.floor(Math.abs(value) * 100.0 + 0.5) / 100.0;
    if (out === 0) return 0;
    return value < 0 ? -out : out;
  }

  /* Preseason means and variances from a carried state.
     state: {fast, slow, variance, seen} by team position (seen is 0 for a program with no history)
            plus fcsMean, fcsVar, otherMean, otherVar, hfa, hfaN. */
  function seed(season, state) {
    var k = season.k, mu0 = new Float64Array(k), var0 = new Float64Array(k), i;
    for (i = 0; i < k; i++) {
      if (state.seen[i]) {
        var away = season.year - state.seen[i];
        if (away === 1) {
          mu0[i] = CARRY[1] * ((1.0 - W_SLOW) * state.fast[i] + W_SLOW * state.slow[i]);
          var0[i] = RETURN_DECAY * state.variance[i] + VAR_OFFSEASON;
        } else {
          var gap = Math.min(away, 3);
          mu0[i] = CARRY[gap] * state.slow[i];
          var0[i] = Math.min(VAR_INITIAL, state.variance[i] + gap * VAR_OFFSEASON);
        }
      } else {
        mu0[i] = season.year === season.genesis ? 0.0 : ENTRANT_PRIOR;
        var0[i] = VAR_INITIAL;
      }
    }
    var mean = fbsMean(mu0, k);
    for (i = 0; i < k; i++) mu0[i] -= mean;
    return {
      mu0: mu0, var0: var0,
      fcsMean: state.fcsMean, fcsVar: state.fcsVar + VAR_TIER_OFFSEASON,
      otherMean: state.otherMean, otherVar: state.otherVar + VAR_TIER_OFFSEASON,
      hfa: state.hfa
    };
  }

  /* Every game is weighted from the state before the week, then the week is fitted. */
  function fitWeek(mu, cov, dim, obs, direction, gain) {
    var count = obs.length, noise = new Float64Array(count), n, i, j, o;
    for (n = 0; n < count; n++) {
      o = obs[n];
      var h = o.home, a = o.away;
      var predictive = cov[h * dim + h] + cov[a * dim + a] - 2 * cov[h * dim + a] + o.variance;
      var residual = o.margin - (mu[h] - mu[a]);
      var z2 = residual * residual / Math.max(predictive, 1e-6);
      var weight = (NU + 1.0) / (NU + z2);
      noise[n] = o.variance / weight;
    }
    for (n = 0; n < count; n++) {
      o = obs[n];
      var home = o.home, away = o.away;
      for (i = 0; i < dim; i++) direction[i] = cov[i * dim + home] - cov[i * dim + away];
      var denominator = direction[home] - direction[away] + noise[n];
      for (i = 0; i < dim; i++) gain[i] = direction[i] / denominator;
      var miss = o.margin - (mu[home] - mu[away]);
      for (i = 0; i < dim; i++) mu[i] = mu[i] + gain[i] * miss;
      for (i = 0; i < dim; i++) {
        var g = gain[i], row = i * dim;
        for (j = 0; j < dim; j++) cov[row + j] = cov[row + j] - g * direction[j];
      }
    }
  }

  /* The home-field sample is read in the order the model lists a week's spreads:
     by home team, then away team. Team positions are already in name order. */
  function homeFieldOrder(season) {
    if (season.hfaOrder) return season.hfaOrder;
    var order = [];
    for (var w = 0; w <= season.maxWeek; w++) {
      order[w] = (season.weeks[w] || []).filter(function (game) {
        return game.hd === FBS && game.ad === FBS && !game.neutral;
      }).sort(function (a, b) { return a.home - b.home || a.away - b.away; });
    }
    season.hfaOrder = order;
    return order;
  }

  /* season: {year, genesis, k, names, state, maxWeek, weeks: [[game, ...], ...]}
     game:   {i, week, home, away, hd, ad, hs, as, neutral}; home and away are team
             positions, or -1 for a side outside the season's FBS field.
     scores: optional {gameIndex: [homeScore, awayScore]} replacing final scores.
     options.state:     start from this carried state instead of the archive's.
     options.from:      a snapshot from an earlier run of the same start, to resume at its week.
     options.snapshots: keep a snapshot before every week.
     options.leaders:   note who is first after every week. */
  function replay(season, scores, options) {
    options = options || {};
    var k = season.k, dim = k + 2, idxFcs = k, idxOther = k + 1, i, w;
    var mu, cov, wins, losses, ties, residuals, startWeek = 0;
    var resume = options.from;
    var start = options.state || season.state;
    var hfa;
    if (resume) {
      mu = new Float64Array(resume.mu);
      cov = new Float64Array(resume.cov);
      wins = new Int16Array(resume.wins);
      losses = new Int16Array(resume.losses);
      ties = new Int16Array(resume.ties);
      residuals = resume.residuals.slice();
      startWeek = resume.week;
      hfa = resume.hfa;
    } else {
      var seeded = seed(season, start);
      mu = new Float64Array(dim);
      cov = new Float64Array(dim * dim);
      for (i = 0; i < k; i++) {
        mu[i] = seeded.mu0[i];
        cov[i * dim + i] = seeded.var0[i];
      }
      mu[idxFcs] = seeded.fcsMean;
      cov[idxFcs * dim + idxFcs] = seeded.fcsVar;
      mu[idxOther] = seeded.otherMean;
      cov[idxOther * dim + idxOther] = seeded.otherVar;
      wins = new Int16Array(k);
      losses = new Int16Array(k);
      ties = new Int16Array(k);
      residuals = [];
      hfa = seeded.hfa;
    }
    var direction = new Float64Array(dim), gain = new Float64Array(dim);
    var snapshots = options.snapshots ? [] : null;
    var leaders = options.leaders ? [] : null;
    var hfaOrder = homeFieldOrder(season);

    for (w = startWeek; w <= season.maxWeek; w++) {
      if (snapshots) {
        snapshots[w] = {
          week: w, hfa: hfa, mu: new Float64Array(mu), cov: new Float64Array(cov),
          wins: new Int16Array(wins), losses: new Int16Array(losses), ties: new Int16Array(ties),
          residuals: residuals.slice()
        };
      }
      var sample = hfaOrder[w], n, game, hs, as;
      for (n = 0; n < sample.length; n++) {
        game = sample[n]; hs = game.hs; as = game.as;
        if (scores && scores[game.i]) { hs = scores[game.i][0]; as = scores[game.i][1]; }
        residuals.push((hs - as) - (mu[game.home] - mu[game.away]));
      }
      if (w > 0) for (i = 0; i < k; i++) cov[i * dim + i] += VAR_WEEK;
      var games = season.weeks[w] || [], obs = [], uncapped = null;
      for (n = 0; n < games.length; n++) {
        game = games[n]; hs = game.hs; as = game.as;
        if (scores && scores[game.i]) { hs = scores[game.i][0]; as = scores[game.i][1]; }
        var margin = hs - as, hd = game.hd, ad = game.ad;
        if (hd === FBS && ad === FBS) {
          obs.push({home: game.home, away: game.away, margin: margin - (game.neutral ? 0.0 : hfa), variance: VAR_GAME});
        } else if ((hd === FBS) !== (ad === FBS)) {
          var homeIsFbs = hd === FBS, school = homeIsFbs ? game.home : game.away;
          if (school >= 0) {
            var fbsMargin = homeIsFbs ? margin : -margin;
            var sign = game.neutral ? 0.0 : (homeIsFbs ? 1.0 : -1.0);
            if ((homeIsFbs ? ad : hd) === FCS && season.year >= FCS_MIN_YEAR) {
              var site = sign * hfa;
              var expected = mu[school] - mu[idxFcs] + site;
              var ceiling = Math.max(FCS_BLOWOUT_MARGIN, expected + FCS_MARGIN_HEADROOM);
              if (expected > 0 && fbsMargin > ceiling) {
                if (!uncapped) uncapped = {};
                uncapped[obs.length] = {home: school, away: idxFcs, margin: fbsMargin - site, variance: VAR_FCS};
                fbsMargin = ceiling;
              }
              obs.push({home: school, away: idxFcs, margin: fbsMargin - site, variance: VAR_FCS});
            } else {
              obs.push({home: school, away: idxOther, margin: fbsMargin - sign * hfa, variance: VAR_OTHER});
            }
          }
        }
        if (hd === FBS && game.home >= 0) {
          if (hs > as) wins[game.home]++; else if (hs < as) losses[game.home]++; else ties[game.home]++;
        }
        if (ad === FBS && game.away >= 0) {
          if (as > hs) wins[game.away]++; else if (as < hs) losses[game.away]++; else ties[game.away]++;
        }
      }
      if (obs.length) {
        var rawTier = 0.0;
        if (uncapped) {
          /* The shared FCS mean alone reads the uncapped scores. */
          var raw = obs.map(function (item, index) { return uncapped[index] || item; });
          var rawMu = new Float64Array(mu), rawCov = new Float64Array(cov);
          fitWeek(rawMu, rawCov, dim, raw, direction, gain);
          rawTier = rawMu[idxFcs] - fbsMean(rawMu, k);
        }
        fitWeek(mu, cov, dim, obs, direction, gain);
        if (uncapped) mu[idxFcs] = rawTier + fbsMean(mu, k);
      }
      if (leaders) leaders[w] = table(mu, k, wins, losses, ties, season.names).order[0];
    }
    var out = table(mu, k, wins, losses, ties, season.names);
    out.snapshots = snapshots;
    out.leaders = leaders;

    /* What the model carries into the next season. */
    var mean = fbsMean(mu, k), end = {
      fast: new Float64Array(k), slow: new Float64Array(k), variance: new Float64Array(k),
      fcsMean: start.fcsMean, fcsVar: start.fcsVar, otherMean: mu[idxOther] - mean,
      otherVar: cov[idxOther * dim + idxOther], hfa: start.hfa, hfaN: start.hfaN
    };
    for (i = 0; i < k; i++) {
      var value = mu[i] - mean;
      end.fast[i] = value;
      end.slow[i] = start.seen[i] ? (1.0 - ALPHA_SLOW) * start.slow[i] + ALPHA_SLOW * value : value;
      end.variance[i] = cov[i * dim + i];
    }
    if (season.year >= FCS_MIN_YEAR) {
      end.fcsMean = mu[idxFcs] - mean;
      end.fcsVar = cov[idxFcs * dim + idxFcs];
    }
    if (residuals.length && season.year > season.genesis) {
      var old = HFA_MEMORY * start.hfaN, fresh = residuals.length;
      end.hfa = (old * start.hfa + compensatedSum(residuals)) / (old + fresh);
      end.hfaN = old + fresh;
    }
    out.end = end;
    return out;
  }

  /* A ledger holds what a rewritten history carries forward, keyed by program. */
  function ledger() { return {teams: {}, shared: null}; }
  function record(book, season, out) {
    for (var i = 0; i < season.k; i++) {
      book.teams[season.ids[i]] = {
        fast: out.end.fast[i], slow: out.end.slow[i], variance: out.end.variance[i], seen: season.year
      };
    }
    book.shared = out.end;
  }
  /* The state a later season starts from: rewritten where the ledger has it, archived elsewhere. */
  function stateFor(season, book) {
    var k = season.k, base = season.state, shared = book.shared || base;
    var state = {
      fast: new Float64Array(k), slow: new Float64Array(k), variance: new Float64Array(k), seen: new Int32Array(k),
      fcsMean: shared.fcsMean, fcsVar: shared.fcsVar, otherMean: shared.otherMean, otherVar: shared.otherVar,
      hfa: shared.hfa, hfaN: shared.hfaN
    };
    for (var i = 0; i < k; i++) {
      var entry = book.teams[season.ids[i]];
      if (entry) {
        state.fast[i] = entry.fast; state.slow[i] = entry.slow; state.variance[i] = entry.variance; state.seen[i] = entry.seen;
      } else {
        state.fast[i] = base.fast[i]; state.slow[i] = base.slow[i]; state.variance[i] = base.variance[i]; state.seen[i] = base.seen[i];
      }
    }
    return state;
  }

  /* Final table: CORS to two places, then the model's order (rating, wins, fewer losses, name). */
  function table(mu, k, wins, losses, ties, names) {
    var mean = fbsMean(mu, k), cors = new Float64Array(k), order = [], i;
    for (i = 0; i < k; i++) {
      cors[i] = rounded(mu[i] - mean);
      order.push(i);
    }
    order.sort(function (a, b) {
      if (cors[a] !== cors[b]) return cors[b] - cors[a];
      if (wins[a] !== wins[b]) return wins[b] - wins[a];
      if (losses[a] !== losses[b]) return losses[a] - losses[b];
      return names[a] < names[b] ? -1 : (names[a] > names[b] ? 1 : 0);
    });
    var rank = new Int16Array(k);
    for (i = 0; i < k; i++) rank[order[i]] = i + 1;
    return {
      cors: cors, rank: rank, order: order,
      wins: new Int16Array(wins), losses: new Int16Array(losses), ties: new Int16Array(ties)
    };
  }

  /* For each season an aftershock changes, the flip that reaches it from furthest back. A flip can change
     several seasons, so every one of its events counts and not just the last. `only` keeps to one season. */
  function furthestPerSeason(flips, only) {
    var best = {};
    flips.forEach(function (flip) {
      flip.events.forEach(function (event) {
        var held = best[event.year];
        if (only && event.year !== only) return;
        if (!held || flip.year < held.year || (flip.year === held.year && flip.g.margin < held.g.margin)) best[event.year] = flip;
      });
    });
    return Object.keys(best).map(function (year) { return best[year]; })
      .filter(function (flip, i, all) { return all.indexOf(flip) === i; });
  }

  var api = {furthestPerSeason: furthestPerSeason, replay: replay, rounded: rounded, ledger: ledger, record: record, stateFor: stateFor};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.CorsEngine = api;
})(typeof self !== "undefined" ? self : this);
