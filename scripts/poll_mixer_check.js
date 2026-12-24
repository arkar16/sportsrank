/* Verification script for the Poll Mixer ("Build Your Own CORS") engine overrides.

   Verifies:
   1. Default options (omitted, {}, explicit DEFAULTS, and {params: DEFAULTS}) reproduce
      the baseline CORS engine and archived ratings bit-for-bit across sample seasons.
   2. Parameter edge-case invariants (marginCap, preseasonWeight, winOnly, useFcs,
      hfaOverride, sigmaWk, and {params} vs top-level option shapes).
   3. Real-data preset sanity checks on website/cfb/assets/rewrite-history-data.js for
      2023 and 2026, printing exact observed #1s, Top-12 churn, and biggest movers. */
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.resolve(__dirname, "..");
const engine = require(path.join(ROOT, "website/cfb/assets/rewrite-history-engine.js"));
const dataPath = path.join(ROOT, "website/cfb/assets/rewrite-history-data.js");

function loadData() {
  const ctx = { window: {} };
  vm.runInNewContext(fs.readFileSync(dataPath, "utf8"), ctx);
  assert(ctx.window.RH_DATA && Array.isArray(ctx.window.RH_DATA.seasons), "RH_DATA missing");
  return ctx.window.RH_DATA;
}

function decodeFloats(base64) {
  const buf = Buffer.from(base64, "base64");
  return new Float64Array(buf.buffer, buf.byteOffset, buf.byteLength / 8);
}

function decodeSeason(D, year) {
  const si = D.seasons.findIndex((s) => s.y === year);
  assert(si >= 0, `Season ${year} not found in RH_DATA`);
  const raw = D.seasons[si];
  const k = raw.t.length;
  const seed = decodeFloats(raw.seed);
  const games = [];
  const weeks = [];
  for (let p = 0, i = 0; p < raw.g.length; p += 6, i++) {
    const flags = raw.g[p + 5];
    const hd = (flags >> 1) & 3;
    const ad = (flags >> 3) & 3;
    const h = raw.g[p + 1];
    const a = raw.g[p + 2];
    const game = {
      i,
      week: raw.g[p],
      home: hd === 0 && h < k ? h : -1,
      away: ad === 0 && a < k ? a : -1,
      hd,
      ad,
      hs: raw.g[p + 3],
      as: raw.g[p + 4],
      neutral: !!(flags & 1),
    };
    games.push(game);
    (weeks[game.week] = weeks[game.week] || []).push(game);
  }
  const seen = new Int32Array(k);
  for (let t = 0; t < k; t++) seen[t] = raw.away[t] ? raw.y - raw.away[t] : 0;
  return {
    si,
    year: raw.y,
    genesis: D.meta.first,
    final: !!raw.fin,
    k,
    names: raw.t.map((id) => D.names[id]),
    ids: raw.t,
    state: {
      fast: seed.subarray(0, k),
      slow: seed.subarray(k, 2 * k),
      variance: seed.subarray(2 * k, 3 * k),
      seen,
      fcsMean: seed[3 * k],
      fcsVar: seed[3 * k + 1],
      otherMean: seed[3 * k + 2],
      otherVar: seed[3 * k + 3],
      hfa: seed[3 * k + 4],
      hfaN: seed[3 * k + 5],
    },
    maxWeek: raw.mw,
    games,
    weeks,
    raw,
  };
}

function assertOutputsIdentical(a, b, label) {
  assert.strictEqual(a.cors.length, b.cors.length, `${label}: length mismatch`);
  for (let i = 0; i < a.cors.length; i++) {
    assert.strictEqual(a.cors[i], b.cors[i], `${label}: cors[${i}] differs (${a.cors[i]} vs ${b.cors[i]})`);
    assert.strictEqual(a.rank[i], b.rank[i], `${label}: rank[${i}] differs`);
    assert.strictEqual(a.order[i], b.order[i], `${label}: order[${i}] differs`);
    assert.strictEqual(a.wins[i], b.wins[i], `${label}: wins[${i}] differs`);
    assert.strictEqual(a.losses[i], b.losses[i], `${label}: losses[${i}] differs`);
    assert.strictEqual(a.ties[i], b.ties[i], `${label}: ties[${i}] differs`);
    assert.strictEqual(a.end.fast[i], b.end.fast[i], `${label}: end.fast[${i}] differs`);
    assert.strictEqual(a.end.slow[i], b.end.slow[i], `${label}: end.slow[${i}] differs`);
    assert.strictEqual(a.end.variance[i], b.end.variance[i], `${label}: end.variance[${i}] differs`);
  }
  assert.strictEqual(a.end.fcsMean, b.end.fcsMean, `${label}: end.fcsMean differs`);
  assert.strictEqual(a.end.fcsVar, b.end.fcsVar, `${label}: end.fcsVar differs`);
  assert.strictEqual(a.end.otherMean, b.end.otherMean, `${label}: end.otherMean differs`);
  assert.strictEqual(a.end.otherVar, b.end.otherVar, `${label}: end.otherVar differs`);
  assert.strictEqual(a.end.hfa, b.end.hfa, `${label}: end.hfa differs`);
  assert.strictEqual(a.end.hfaN, b.end.hfaN, `${label}: end.hfaN differs`);
}

function assertFiniteAndRecordsIntact(base, alt, label) {
  let diffCors = 0;
  let diffRank = 0;
  for (let i = 0; i < base.cors.length; i++) {
    assert(Number.isFinite(alt.cors[i]), `${label}: non-finite cors[${i}]`);
    assert(Number.isFinite(alt.end.variance[i]) && alt.end.variance[i] > 0, `${label}: invalid variance[${i}]`);
    assert.strictEqual(alt.wins[i], base.wins[i], `${label}: wins[${i}] mutated`);
    assert.strictEqual(alt.losses[i], base.losses[i], `${label}: losses[${i}] mutated`);
    assert.strictEqual(alt.ties[i], base.ties[i], `${label}: ties[${i}] mutated`);
    if (alt.cors[i] !== base.cors[i]) diffCors++;
    if (alt.rank[i] !== base.rank[i]) diffRank++;
  }
  return { diffCors, diffRank };
}

function recordOf(out, i) {
  return out.ties[i] ? `${out.wins[i]}-${out.losses[i]}-${out.ties[i]}` : `${out.wins[i]}-${out.losses[i]}`;
}

function summarizePreset(S, base, alt) {
  const top1 = alt.order[0];
  const baseTop1 = base.order[0];
  const top1Changed = top1 !== baseTop1;
  const baseTop12 = new Set(base.order.slice(0, 12));
  const altTop12 = new Set(alt.order.slice(0, 12));
  const inTop12 = alt.order.slice(0, 12).filter((i) => !baseTop12.has(i));
  const outTop12 = base.order.slice(0, 12).filter((i) => !altTop12.has(i));

  const risers = alt.order
    .slice(0, 25)
    .map((i) => ({ i, delta: base.rank[i] - alt.rank[i], dCors: alt.cors[i] - base.cors[i] }))
    .filter((m) => m.delta > 0)
    .sort((a, b) => b.delta - a.delta || b.dCors - a.dCors);

  const fallers = base.order
    .slice(0, 25)
    .map((i) => ({ i, delta: base.rank[i] - alt.rank[i], dCors: alt.cors[i] - base.cors[i] }))
    .filter((m) => m.delta < 0)
    .sort((a, b) => a.delta - b.delta || a.dCors - b.dCors);

  return {
    top1: { idx: top1, name: S.names[top1], cors: alt.cors[top1], record: recordOf(alt, top1), baseRank: base.rank[top1] },
    top1Changed,
    lead: Number((alt.cors[alt.order[0]] - alt.cors[alt.order[1]]).toFixed(2)),
    top5: alt.order.slice(0, 5).map((i, r) => `#${r + 1} ${S.names[i]} (${alt.cors[i].toFixed(2)}, ${recordOf(alt, i)})`),
    churnCount: inTop12.length,
    inTop12: inTop12.map((i) => `${S.names[i]} (#${base.rank[i]}->#${alt.rank[i]})`),
    outTop12: outTop12.map((i) => `${S.names[i]} (#${base.rank[i]}->#${alt.rank[i]})`),
    risers: risers.slice(0, 3).map((m) => `${S.names[m.i]} (#${base.rank[m.i]}->#${alt.rank[m.i]}, +${m.delta})`),
    fallers: fallers.slice(0, 3).map((m) => `${S.names[m.i]} (#${base.rank[m.i]}->#${alt.rank[m.i]}, ${m.delta})`),
  };
}

function main() {
  const D = loadData();
  const sampleYears = [1897, 1950, 2002, 2003, 2007, 2023, 2024, 2025, 2026];

  console.log("=== 1. Default bit-for-bit parity checks ===");
  for (const year of sampleYears) {
    const S = decodeSeason(D, year);
    const plain = engine.replay(S);
    const emptyOpts = engine.replay(S, null, {});
    const explicitTop = engine.replay(S, null, Object.assign({}, engine.DEFAULTS));
    const explicitNested = engine.replay(S, null, { params: Object.assign({}, engine.DEFAULTS) });
    assertOutputsIdentical(plain, emptyOpts, `${year} plain vs {}`);
    assertOutputsIdentical(plain, explicitTop, `${year} plain vs top-level DEFAULTS`);
    assertOutputsIdentical(plain, explicitNested, `${year} plain vs nested DEFAULTS`);

    for (let i = 0; i < S.k; i++) {
      assert.strictEqual(
        Math.round(plain.cors[i] * 100),
        S.raw.c[i],
        `${year}: team ${S.names[i]} baseline differs from archived RH_DATA.c`
      );
    }
    assert.strictEqual(plain.order[0], S.raw.top, `${year}: #1 differs from archived RH_DATA.top`);
  }
  console.log(`PASS: ${sampleYears.length} seasons (${sampleYears.join(", ")}) match baseline and archived RH_DATA bit-for-bit.`);

  console.log("\n=== 2. Parameter edge-case invariants ===");
  const S23 = decodeSeason(D, 2023);
  const base23 = engine.replay(S23);
  const S26 = decodeSeason(D, 2026);
  const base26 = engine.replay(S26);

  // 2a. marginCap = 14: blowout beyond cap must not affect output
  const blowout23 = S23.games.find((g) => g.hd === 0 && g.ad === 0 && Math.abs(g.hs - g.as) >= 35);
  assert(blowout23, "Expected an FBS blowout game in 2023");
  const extraMarginScores = {};
  if (blowout23.hs > blowout23.as) extraMarginScores[blowout23.i] = [blowout23.hs + 21, blowout23.as];
  else extraMarginScores[blowout23.i] = [blowout23.hs, blowout23.as + 21];
  const cap14a = engine.replay(S23, null, { marginCap: 14 });
  const cap14b = engine.replay(S23, extraMarginScores, { marginCap: 14 });
  const cap14Nested = engine.replay(S23, null, { params: { marginCap: 14 } });
  assertOutputsIdentical(cap14a, cap14b, "2023 marginCap=14 blowout invariance");
  assertOutputsIdentical(cap14a, cap14Nested, "2023 marginCap=14 top-level vs params");
  const cap14Stats = assertFiniteAndRecordsIntact(base23, cap14a, "2023 marginCap=14");
  assert(cap14Stats.diffRank > 20, "2023 marginCap=14 should move many teams");
  assert(
    cap14a.cors[cap14a.order[0]] < base23.cors[base23.order[0]],
    "2023 marginCap=14 should compress top rating spread"
  );

  // 2b. preseasonWeight = 0 vs 1.0 vs 1.5
  const pre0 = engine.replay(S23, null, { preseasonWeight: 0 });
  const pre15 = engine.replay(S23, null, { preseasonWeight: 1.5 });
  const pre0Stats = assertFiniteAndRecordsIntact(base23, pre0, "2023 preseasonWeight=0");
  const pre15Stats = assertFiniteAndRecordsIntact(base23, pre15, "2023 preseasonWeight=1.5");
  assert(pre0Stats.diffRank > 20, "2023 preseasonWeight=0 should reshuffle rankings");
  assert(pre15Stats.diffRank > 5, "2023 preseasonWeight=1.5 should shift rankings");
  assert.notStrictEqual(pre0.cors[0], pre15.cors[0], "preseasonWeight=0 and 1.5 must differ");

  // 2c. winOnly = true: changing margin while preserving winner produces identical output
  const fbsWin23 = S23.games.find((g) => g.hd === 0 && g.ad === 0 && g.hs !== g.as);
  assert(fbsWin23, "Expected a decided FBS game in 2023");
  const marginSwapScores = {};
  marginSwapScores[fbsWin23.i] = fbsWin23.hs > fbsWin23.as ? [70, 0] : [0, 70];
  const narrowWinScores = {};
  narrowWinScores[fbsWin23.i] = fbsWin23.hs > fbsWin23.as ? [1, 0] : [0, 1];
  const winOnlyBlowout = engine.replay(S23, marginSwapScores, { winOnly: true });
  const winOnlyNarrow = engine.replay(S23, narrowWinScores, { winOnly: true });
  const winOnlyBase = engine.replay(S23, null, { winOnly: true });
  assertOutputsIdentical(winOnlyBase, winOnlyBlowout, "2023 winOnly blowout margin invariance");
  assertOutputsIdentical(winOnlyBase, winOnlyNarrow, "2023 winOnly narrow margin invariance");
  const winOnlyStats = assertFiniteAndRecordsIntact(base23, winOnlyBase, "2023 winOnly");
  assert(winOnlyStats.diffRank > 30, "2023 winOnly should strongly reshuffle rankings");
  // Stability check on genesis 1897 with ties + winOnly
  const S1897 = decodeSeason(D, 1897);
  const base1897 = engine.replay(S1897);
  assertFiniteAndRecordsIntact(base1897, engine.replay(S1897, null, { winOnly: true, preseasonWeight: 0, sigmaWk: 4.0, hfaOverride: 0 }), "1897 extreme");

  // 2d. useFcs = false: changing FCS game score must not affect output
  const fcsGame23 = S23.games.find((g) => (g.hd === 0) !== (g.ad === 0));
  assert(fcsGame23, "Expected an FCS/non-FBS game in 2023");
  const fcsFlipScores = { [fcsGame23.i]: [fcsGame23.as + 50, fcsGame23.hs] };
  const noFcsA = engine.replay(S23, null, { useFcs: false });
  const noFcsB = engine.replay(S23, fcsFlipScores, { useFcs: false });
  assertOutputsIdentical(noFcsA, noFcsB, "2023 useFcs=false ignores FCS score changes");
  const noFcsStats = assertFiniteAndRecordsIntact(base23, noFcsA, "2023 useFcs=false");
  assert(noFcsStats.diffCors > 20, "2023 useFcs=false should shift ratings vs baseline");

  // 2e. hfaOverride = 0 and 6
  const hfa0 = engine.replay(S26, null, { hfaOverride: 0 });
  const hfa6 = engine.replay(S26, null, { hfaOverride: 6 });
  assert.strictEqual(hfa0.hfaUsed, 0, "hfaOverride=0 hfaUsed");
  assert.strictEqual(hfa6.hfaUsed, 6, "hfaOverride=6 hfaUsed");
  const hfa0Stats = assertFiniteAndRecordsIntact(base26, hfa0, "2026 hfaOverride=0");
  const hfa6Stats = assertFiniteAndRecordsIntact(base26, hfa6, "2026 hfaOverride=6");
  assert(hfa0Stats.diffCors > 50 && hfa6Stats.diffCors > 50, "hfaOverride should alter ratings");

  // 2f. sigmaWk = 0 vs 3.5: late-season flip should move ratings more under higher drift
  const lateGame23 = S23.games.slice().reverse().find((g) => g.hd === 0 && g.ad === 0 && g.week >= S23.maxWeek - 1 && g.hs !== g.as);
  assert(lateGame23, "Expected late-season FBS game in 2023");
  const lateFlip = { [lateGame23.i]: [lateGame23.as, lateGame23.hs] };
  const steadyBase = engine.replay(S23, null, { sigmaWk: 0 });
  const steadyFlip = engine.replay(S23, lateFlip, { sigmaWk: 0 });
  const recBase = engine.replay(S23, null, { sigmaWk: 3.5 });
  const recFlip = engine.replay(S23, lateFlip, { sigmaWk: 3.5 });
  const steadySwing = Math.abs(steadyFlip.cors[lateGame23.home] - steadyBase.cors[lateGame23.home]);
  const recSwing = Math.abs(recFlip.cors[lateGame23.home] - recBase.cors[lateGame23.home]);
  assert(recSwing > steadySwing, `Expected larger late-game swing under sigmaWk=3.5 (${recSwing}) than sigmaWk=0 (${steadySwing})`);
  console.log(`PASS: All edge-case invariants verified (late-game swing: sigmaWk=0 -> ${steadySwing.toFixed(2)} pts vs sigmaWk=3.5 -> ${recSwing.toFixed(2)} pts).`);

  console.log("\n=== 3. Preset sanity checks on real RH_DATA (2023 & 2026) ===");
  const PRESETS = [
    { name: "Standard CORS", params: {} },
    { name: "Zero Preseason", params: { preseasonWeight: 0 } },
    { name: "No Style Points (Cap 14)", params: { marginCap: 14 } },
    { name: "What Have You Done Lately?", params: { sigmaWk: 3.5 } },
    { name: "Win/Loss Only", params: { winOnly: true } },
    { name: "Zero Preseason + Cap 14", params: { preseasonWeight: 0, marginCap: 14 } },
  ];

  for (const year of [2023, 2026]) {
    const S = decodeSeason(D, year);
    const base = engine.replay(S);
    console.log(`\n--- ${year} (${S.final ? "Final" : `Live through W${S.maxWeek}`}, k=${S.k}, season HFA=${S.state.hfa.toFixed(2)}) ---`);
    for (const preset of PRESETS) {
      const alt = engine.replay(S, null, preset.params);
      const stats = assertFiniteAndRecordsIntact(base, alt, `${year} ${preset.name}`);
      if (preset.name === "Standard CORS") {
        assert.strictEqual(stats.diffCors, 0);
        assert.strictEqual(stats.diffRank, 0);
      } else {
        assert(stats.diffRank > 10, `${year} ${preset.name} expected meaningful rank reshuffle`);
      }
      const sum = summarizePreset(S, base, alt);
      console.log(`  [${preset.name}]`);
      console.log(`    #1: ${sum.top1.name} (${sum.top1.cors.toFixed(2)}, ${sum.top1.record}, was #${sum.top1.baseRank}) | #1 changed: ${sum.top1Changed ? "YES" : "NO"} | lead: ${sum.lead.toFixed(2)}`);
      console.log(`    Top 5: ${sum.top5.join(" | ")}`);
      console.log(`    Top-12 churn: ${sum.churnCount}/12 swapped` + (sum.churnCount ? ` | IN: ${sum.inTop12.join(", ")} | OUT: ${sum.outTop12.join(", ")}` : ""));
      if (sum.risers.length) console.log(`    Top-25 Risers:  ${sum.risers.join(", ")}`);
      if (sum.fallers.length) console.log(`    Top-25 Fallers: ${sum.fallers.join(", ")}`);
    }
  }

  console.log("\nALL POLL MIXER CHECKS PASSED.");
}

main();
