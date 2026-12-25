/* Poll Mixer ("Build Your Own CORS"): client-side interactive CORS tuner.
   Replays any season in window.RH_DATA through window.CorsEngine with user-chosen
   parameters, updates the URL hash, and renders a shareable PNG receipt card. */
(function () {
  "use strict";

  var D = window.RH_DATA;
  var E = window.CorsEngine;
  if (!$("pm-app")) return;
  if (!D || !E || (!D.choose && D.seasons.some(function (s) { return s.hash; }))) {
    var warning = el("p", "pm-warning", "Could not load season data. Check your connection and try again. ");
    warning.setAttribute("role", "alert");
    var retry = el("button", "pm-btn", "Retry");
    retry.addEventListener("click", function () { window.location.reload(); });
    $("pm-season-note").replaceWith(add(warning, retry));
    $("pm-verdict-h").textContent = "Rankings unavailable";
    return;
  }

  var DEFAULTS = E.DEFAULTS || {
    preseasonWeight: 1.0,
    marginCap: null,
    sigmaWk: 1.3,
    hfaOverride: null,
    useFcs: true,
    winOnly: false
  };

  var PRESETS = {
    "standard": {
      label: "Standard CORS",
      params: { preseasonWeight: 1.0, marginCap: null, sigmaWk: 1.3, hfaOverride: null, useFcs: true, winOnly: false }
    },
    "zero-preseason": {
      label: "Zero Preseason",
      params: { preseasonWeight: 0.0, marginCap: null, sigmaWk: 1.3, hfaOverride: null, useFcs: true, winOnly: false }
    },
    "cap-14": {
      label: "No Style Points (Cap 14)",
      params: { preseasonWeight: 1.0, marginCap: 14, sigmaWk: 1.3, hfaOverride: null, useFcs: true, winOnly: false }
    },
    "recency": {
      label: "What Have You Done Lately?",
      params: { preseasonWeight: 1.0, marginCap: null, sigmaWk: 3.5, hfaOverride: null, useFcs: true, winOnly: false }
    },
    "win-only": {
      label: "Win/Loss Only",
      params: { preseasonWeight: 1.0, marginCap: null, sigmaWk: 1.3, hfaOverride: null, useFcs: true, winOnly: true }
    },
    "zero-pre-cap-14": {
      label: "Zero Preseason + Cap 14",
      params: { preseasonWeight: 0.0, marginCap: 14, sigmaWk: 1.3, hfaOverride: null, useFcs: true, winOnly: false }
    }
  };
  var PRESET_KEYS = Object.keys(PRESETS);
  var ALLOWED_CAPS = [7, 14, 21, 28];

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function add(parent) {
    for (var i = 1; i < arguments.length; i++) {
      var child = arguments[i];
      if (child === null || child === undefined) continue;
      parent.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return parent;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; }

  function signedPoints(value) {
    var rounded = Math.round(value * 100);
    if (rounded === 0) return "0.00";
    return (rounded > 0 ? "+" : "−") + (Math.abs(rounded) / 100).toFixed(2);
  }
  function formatRating(value) {
    var rounded = Math.round(value * 100);
    if (rounded === 0) return "0.00";
    return (rounded < 0 ? "−" : "") + (Math.abs(rounded) / 100).toFixed(2);
  }
  function recordText(out, i) {
    return out.wins[i] + "-" + out.losses[i] + (out.ties[i] ? "-" + out.ties[i] : "");
  }
  function rankDeltaText(move) {
    if (move > 0) return "▲" + move;
    if (move < 0) return "▼" + (-move);
    return "–";
  }
  function rankDeltaTone(move) {
    return move > 0 ? "rise" : (move < 0 ? "fall" : "same");
  }
  function leadOf(out) {
    return Math.round((out.cors[out.order[0]] - out.cors[out.order[1]]) * 100) / 100;
  }

  /* ---------- Season decoding & baseline cache ---------- */

  var yearToSi = {};
  D.seasons.forEach(function (raw, si) { yearToSi[raw.y] = si; });
  var latestSi = D.seasons.length - 1;
  var latestYear = D.seasons[latestSi].y;

  function decodeFloats(text) {
    var binary = atob(text), bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new Float64Array(bytes.buffer);
  }

  function nameAt(raw, local) {
    var k = raw.t.length;
    return D.names[local < k ? raw.t[local] : raw.x[local - k]];
  }

  var decoded = {}, decodedOrder = [], baseCache = {};

  function getSeason(si) {
    if (decoded[si]) return decoded[si];
    var raw = D.seasons[si], k = raw.t.length, seed = decodeFloats(raw.seed);
    var games = [], weeks = [];
    for (var p = 0, i = 0; p < raw.g.length; p += 6, i++) {
      var flags = raw.g[p + 5], hd = (flags >> 1) & 3, ad = (flags >> 3) & 3;
      var h = raw.g[p + 1], a = raw.g[p + 2];
      var game = {
        i: i, week: raw.g[p],
        home: hd === 0 && h < k ? h : -1,
        away: ad === 0 && a < k ? a : -1,
        hd: hd, ad: ad, hs: raw.g[p + 3], as: raw.g[p + 4],
        neutral: !!(flags & 1),
        hn: nameAt(raw, h), an: nameAt(raw, a)
      };
      games.push(game);
      (weeks[game.week] = weeks[game.week] || []).push(game);
    }
    var seen = new Int32Array(k);
    for (var t = 0; t < k; t++) seen[t] = raw.away[t] ? raw.y - raw.away[t] : 0;
    var S = {
      si: si, year: raw.y, genesis: D.meta.first, final: !!raw.fin, k: k,
      names: raw.t.map(function (id) { return D.names[id]; }),
      ids: raw.t,
      state: {
        fast: seed.subarray(0, k), slow: seed.subarray(k, 2 * k), variance: seed.subarray(2 * k, 3 * k), seen: seen,
        fcsMean: seed[3 * k], fcsVar: seed[3 * k + 1], otherMean: seed[3 * k + 2], otherVar: seed[3 * k + 3],
        hfa: seed[3 * k + 4], hfaN: seed[3 * k + 5]
      },
      maxWeek: raw.mw, games: games, weeks: weeks, raw: raw
    };
    decoded[si] = S;
    decodedOrder.push(si);
    if (decodedOrder.length > 8) {
      var evicted = decodedOrder.shift();
      delete decoded[evicted];
      delete baseCache[evicted];
    }
    return S;
  }

  function getBaseline(S) {
    if (!baseCache[S.si]) baseCache[S.si] = E.replay(S);
    return baseCache[S.si];
  }

  /* ---------- Parameter helpers & labels ---------- */

  var state = {
    si: latestSi,
    preseasonWeight: DEFAULTS.preseasonWeight,
    marginCap: DEFAULTS.marginCap,
    sigmaWk: DEFAULTS.sigmaWk,
    hfaOverride: DEFAULTS.hfaOverride,
    useFcs: DEFAULTS.useFcs,
    winOnly: DEFAULTS.winOnly,
    showAll: false,
    search: ""
  };

  var lastRun = null;

  function near(a, b) { return Math.abs(a - b) < 1e-6; }

  function sameParams(a, b) {
    return near(a.preseasonWeight, b.preseasonWeight) &&
      a.marginCap === b.marginCap &&
      near(a.sigmaWk, b.sigmaWk) &&
      ((a.hfaOverride === null && b.hfaOverride === null) ||
        (a.hfaOverride !== null && b.hfaOverride !== null && near(a.hfaOverride, b.hfaOverride))) &&
      a.useFcs === b.useFcs &&
      a.winOnly === b.winOnly;
  }

  function activePresetKey() {
    for (var i = 0; i < PRESET_KEYS.length; i++) {
      var key = PRESET_KEYS[i];
      if (sameParams(state, PRESETS[key].params)) return key;
    }
    return null;
  }

  function isStandard() { return sameParams(state, DEFAULTS); }

  function styleModeValue() {
    if (state.winOnly) return "win";
    if (state.marginCap !== null) return String(state.marginCap);
    return "full";
  }

  function preseasonLabel(w) {
    var pct = Math.round(w * 100);
    if (pct === 0) return "0% · Blank slate";
    if (pct === 100) return "100% · Standard";
    if (pct < 100) return pct + "% · Lighter prior";
    if (pct >= 140) return pct + "% · Sticky";
    return pct + "% · Stickier";
  }

  function styleLabel() {
    if (state.winOnly) return "Win/Loss only";
    if (state.marginCap !== null) return "Cap " + state.marginCap + " pts";
    return "Full Margin";
  }

  function recencyLabel(sw) {
    var v = Math.round(sw * 10);
    if (v === 0) return "Steady (equal weeks)";
    if (v <= 10) return "Light recency";
    if (v === 13) return "Standard";
    if (v <= 16) return "Near standard";
    if (v <= 24) return "Moderate recency";
    if (v <= 31) return "Strong recency";
    return "Heavy recency";
  }

  function hfaLabel(S) {
    if (state.hfaOverride === null) {
      return "Season standard (" + S.state.hfa.toFixed(2) + " pts)";
    }
    return "Custom (" + state.hfaOverride.toFixed(2) + " pts)";
  }

  function recipeSummary(S) {
    var preset = activePresetKey();
    if (preset === "standard") return "Published CORS " + D.meta.model;
    var parts = [];
    var pct = Math.round(state.preseasonWeight * 100);
    if (pct !== 100) parts.push(pct === 0 ? "Zero preseason" : "Preseason " + pct + "%");
    if (state.winOnly) parts.push("Win/Loss only");
    else if (state.marginCap !== null) parts.push("Cap " + state.marginCap + " pts");
    if (!near(state.sigmaWk, DEFAULTS.sigmaWk)) parts.push(recencyLabel(state.sigmaWk));
    if (state.hfaOverride !== null) parts.push("HFA " + state.hfaOverride.toFixed(2) + " pts");
    if (!state.useFcs) parts.push("No FCS");
    return parts.join(" · ") || "Published CORS " + D.meta.model;
  }

  function fullRecipeLine(S) {
    var pct = Math.round(state.preseasonWeight * 100);
    var hfaStr = state.hfaOverride === null ? S.state.hfa.toFixed(2) + " std" : state.hfaOverride.toFixed(2) + " custom";
    return "Preseason: " + pct + "%  ·  Style: " + styleLabel() + "  ·  Recency: " + recencyLabel(state.sigmaWk) +
      "  ·  HFA: " + hfaStr + "  ·  FCS: " + (state.useFcs ? "On" : "Off");
  }

  /* ---------- URL hash & initial attribute parsing ---------- */

  function parseParamsMap(map) {
    var next = {
      si: state.si,
      preseasonWeight: DEFAULTS.preseasonWeight,
      marginCap: DEFAULTS.marginCap,
      sigmaWk: DEFAULTS.sigmaWk,
      hfaOverride: DEFAULTS.hfaOverride,
      useFcs: DEFAULTS.useFcs,
      winOnly: DEFAULTS.winOnly
    };
    if (map.year !== undefined) {
      var y = parseInt(map.year, 10);
      if (yearToSi[y] !== undefined) next.si = yearToSi[y];
    }
    if (map.pre !== undefined) {
      var pre = parseFloat(map.pre);
      if (isFinite(pre) && pre >= 0 && pre <= 150) {
        next.preseasonWeight = Math.round(pre / 5) * 5 / 100;
      }
    }
    if (map.win === "1" || map.win === "true") {
      next.winOnly = true;
      next.marginCap = null;
    } else if (map.cap !== undefined) {
      var cap = parseInt(map.cap, 10);
      if (ALLOWED_CAPS.indexOf(cap) >= 0) next.marginCap = cap;
    }
    if (map.rec !== undefined) {
      var rec = parseFloat(map.rec);
      if (isFinite(rec) && rec >= 0 && rec <= 4.0) {
        next.sigmaWk = Math.round(rec * 10) / 10;
      }
    }
    if (map.hfa !== undefined && map.hfa !== "std" && map.hfa !== "") {
      var hfa = parseFloat(map.hfa);
      if (isFinite(hfa) && hfa >= 0 && hfa <= 6.0) {
        next.hfaOverride = Math.round(hfa * 4) / 4;
      }
    }
    if (map.fcs === "0" || map.fcs === "false") next.useFcs = false;
    else if (map.fcs === "1" || map.fcs === "true") next.useFcs = true;
    return next;
  }

  function safeDecode(text) {
    try { return decodeURIComponent(text); } catch (e) { return text; }
  }

  function parseHash() {
    var raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) return null;
    var map = {};
    raw.split("&").forEach(function (pair) {
      if (!pair) return;
      var eq = pair.indexOf("=");
      if (eq < 0) return;
      var k = safeDecode(pair.slice(0, eq)).trim();
      var v = safeDecode(pair.slice(eq + 1)).trim();
      map[k] = v;
    });
    return Object.keys(map).length ? map : null;
  }

  function readInitAttrs() {
    var root = $("pm-app"), map = {};
    ["year", "pre", "cap", "win", "rec", "hfa", "fcs"].forEach(function (key) {
      var val = root.getAttribute("data-init-" + key);
      if (val !== null && val !== "") map[key] = val;
    });
    return Object.keys(map).length ? map : null;
  }

  function buildHashString(alwaysIncludeYear) {
    var S = getSeason(state.si);
    var parts = [];
    var nonDefault = !isStandard();
    if (alwaysIncludeYear || nonDefault || S.year !== latestYear) {
      parts.push("year=" + S.year);
    }
    var prePct = Math.round(state.preseasonWeight * 100);
    if (prePct !== 100) parts.push("pre=" + prePct);
    if (state.winOnly) parts.push("win=1");
    else if (state.marginCap !== null) parts.push("cap=" + state.marginCap);
    if (!near(state.sigmaWk, DEFAULTS.sigmaWk)) parts.push("rec=" + state.sigmaWk.toFixed(1));
    if (state.hfaOverride !== null) parts.push("hfa=" + state.hfaOverride.toFixed(2).replace(/\.?0+$/, ""));
    if (!state.useFcs) parts.push("fcs=0");
    return parts.length ? "#" + parts.join("&") : "";
  }

  function writeHash() {
    var hash = buildHashString(false);
    var target = window.location.pathname + hash;
    try {
      if (window.location.search || window.location.hash !== hash) {
        window.history.replaceState(null, "", target);
      }
    } catch (e) { /* Ignore in restricted frames */ }
  }

  function permalinkUrl() {
    var base = window.location.origin + window.location.pathname;
    return base + buildHashString(true);
  }

  /* ---------- Control synchronization ---------- */

  function populateSeasons() {
    var select = $("pm-season");
    clear(select);
    for (var i = D.seasons.length - 1; i >= 0; i--) {
      var raw = D.seasons[i];
      var opt = el("option", null, raw.y + (raw.fin ? "" : " (in progress)"));
      opt.value = String(i);
      select.appendChild(opt);
    }
  }

  function syncControls(S) {
    $("pm-season").value = String(state.si);
    $("pm-prev-year").disabled = state.si <= 0;
    $("pm-next-year").disabled = state.si >= D.seasons.length - 1;

    var prePct = Math.round(state.preseasonWeight * 100);
    $("pm-preseason").value = String(prePct);
    $("pm-preseason-out").textContent = preseasonLabel(state.preseasonWeight);

    var mode = styleModeValue();
    $("pm-style-out").textContent = styleLabel();
    var styleBtns = $("pm-style-group").querySelectorAll("button[data-style]");
    for (var i = 0; i < styleBtns.length; i++) {
      styleBtns[i].setAttribute("aria-pressed", styleBtns[i].getAttribute("data-style") === mode ? "true" : "false");
    }

    $("pm-recency").value = String(Math.round(state.sigmaWk * 10));
    $("pm-recency-out").textContent = recencyLabel(state.sigmaWk);

    var autoHfa = state.hfaOverride === null;
    $("pm-hfa-auto").checked = autoHfa;
    $("pm-hfa").value = String(autoHfa ? Math.round(S.state.hfa * 4) / 4 : state.hfaOverride);
    $("pm-hfa-out").textContent = hfaLabel(S);

    $("pm-fcs-out").textContent = state.useFcs ? "Included" : "Excluded";
    var fcsBtns = $("pm-fcs-group").querySelectorAll("button[data-fcs]");
    for (var j = 0; j < fcsBtns.length; j++) {
      var isOn = fcsBtns[j].getAttribute("data-fcs") === (state.useFcs ? "1" : "0");
      fcsBtns[j].setAttribute("aria-pressed", isOn ? "true" : "false");
    }

    var activePreset = activePresetKey();
    var presetBtns = $("pm-presets").querySelectorAll("button[data-preset]");
    for (var p = 0; p < presetBtns.length; p++) {
      presetBtns[p].setAttribute("aria-pressed", presetBtns[p].getAttribute("data-preset") === activePreset ? "true" : "false");
    }

    $("pm-reset").disabled = isStandard();
  }

  /* ---------- Analysis & Rendering ---------- */

  function analyze(S, base, alt) {
    var baseTop12 = {}, altTop12 = {};
    var i;
    for (i = 0; i < Math.min(12, S.k); i++) {
      baseTop12[base.order[i]] = true;
      altTop12[alt.order[i]] = true;
    }
    var inTop12 = [], outTop12 = [];
    for (i = 0; i < Math.min(12, S.k); i++) {
      var tAlt = alt.order[i];
      if (!baseTop12[tAlt]) inTop12.push(tAlt);
      var tBase = base.order[i];
      if (!altTop12[tBase]) outTop12.push(tBase);
    }

    var risers = [];
    for (i = 0; i < Math.min(25, S.k); i++) {
      var idx = alt.order[i];
      var delta = base.rank[idx] - alt.rank[idx];
      if (delta > 0) {
        risers.push({ idx: idx, delta: delta, dCors: alt.cors[idx] - base.cors[idx] });
      }
    }
    risers.sort(function (a, b) {
      return b.delta - a.delta || b.dCors - a.dCors || alt.rank[a.idx] - alt.rank[b.idx];
    });

    var fallers = [];
    for (i = 0; i < Math.min(25, S.k); i++) {
      var bIdx = base.order[i];
      var bDelta = base.rank[bIdx] - alt.rank[bIdx];
      if (bDelta < 0) {
        fallers.push({ idx: bIdx, delta: bDelta, dCors: alt.cors[bIdx] - base.cors[bIdx] });
      }
    }
    fallers.sort(function (a, b) {
      return a.delta - b.delta || a.dCors - b.dCors || base.rank[a.idx] - base.rank[b.idx];
    });

    var top12OrderChanged = false;
    for (i = 0; i < Math.min(12, S.k); i++) {
      if (alt.order[i] !== base.order[i]) { top12OrderChanged = true; break; }
    }

    return {
      baseTop12: baseTop12,
      altTop12: altTop12,
      inTop12: inTop12,
      outTop12: outTop12,
      top12OrderChanged: top12OrderChanged,
      risers: risers,
      fallers: fallers
    };
  }

  function renderSeasonNote(S, base) {
    var top = S.names[base.order[0]];
    var runner = S.names[base.order[1]];
    var lead = leadOf(base).toFixed(2);
    $("pm-season-note").textContent = S.final
      ? S.year + " final archive (" + S.k + " FBS teams · season HFA " + S.state.hfa.toFixed(2) + " pts). Standard CORS #1: " +
        top + " (" + recordText(base, base.order[0]) + "), " + lead + " ahead of " + runner + "."
      : S.year + " in progress through Week " + S.maxWeek + " (" + S.k + " FBS teams · season HFA " + S.state.hfa.toFixed(2) +
        " pts). Standard CORS leader: " + top + " (" + recordText(base, base.order[0]) + "), " + lead + " ahead of " + runner + ".";
  }

  function renderVerdict(S, base, alt, info) {
    var oldTop = base.order[0], newTop = alt.order[0];
    var changed = newTop !== oldTop;
    var std = isStandard();
    var verdict = $("pm-verdict");
    var badge = $("pm-top1-badge");
    verdict.classList.toggle("is-changed", changed);
    verdict.classList.toggle("is-standard", std);

    if (std) {
      badge.textContent = "Standard CORS";
      badge.className = "pm-badge neutral";
    } else if (changed) {
      badge.textContent = "#1 Changed";
      badge.className = "pm-badge changed";
    } else {
      badge.textContent = "#1 Unchanged";
      badge.className = "pm-badge steady";
    }

    var presetKey = activePresetKey();
    $("pm-recipe").textContent = presetKey && presetKey !== "standard"
      ? PRESETS[presetKey].label + " · " + recipeSummary(S)
      : recipeSummary(S);

    var verb = S.final ? "finishes #1" : "leads after Week " + S.maxWeek;
    var newLead = leadOf(alt), oldLead = leadOf(base);
    var runner = alt.order[1];
    if (std) {
      $("pm-verdict-h").textContent = S.year + " Standard CORS: " + S.names[oldTop] + " " + verb;
      $("pm-verdict-sub").textContent = S.names[oldTop] + " (" + recordText(base, oldTop) + ", " +
        formatRating(base.cors[oldTop]) + ") sits " + oldLead.toFixed(2) + " pts ahead of #2 " + S.names[base.order[1]] +
        ". Pick a preset or move any dial above to build your own ranking.";
    } else if (changed) {
      $("pm-verdict-h").textContent = S.names[newTop] + " replaces " + S.names[oldTop] + " at #1";
      $("pm-verdict-sub").textContent = S.names[newTop] + " (" + recordText(alt, newTop) + ", was #" + base.rank[newTop] +
        ") takes the top spot by " + newLead.toFixed(2) + " pts over #2 " + S.names[runner] + ". Standard CORS #1 " +
        S.names[oldTop] + " drops to #" + alt.rank[oldTop] + ".";
    } else {
      $("pm-verdict-h").textContent = S.names[oldTop] + " stays #1 in " + S.year;
      var runnerNote = runner === base.order[1]
        ? S.names[runner]
        : S.names[runner] + " (was #" + base.rank[runner] + ")";
      $("pm-verdict-sub").textContent = "Lead moves from " + oldLead.toFixed(2) + " pts (" + S.names[base.order[1]] +
        ") to " + newLead.toFixed(2) + " pts over #2 " + runnerNote + ". " +
        (info.inTop12.length ? info.inTop12.length + " of 12 CFP Top-12 spots swapped." : "All 12 CFP teams stay inside the Top 12.");
    }
  }

  function renderMoverList(container, items, S, base, alt, emptyText, isFaller) {
    clear(container);
    if (!items.length) {
      add(container, el("li", "pm-empty-item", emptyText));
      return;
    }
    items.slice(0, 5).forEach(function (m) {
      var li = el("li", "pm-mover-row");
      var left = el("div", "pm-mover-team");
      var nameLine = el("strong", null, S.names[m.idx]);
      var meta = el("span", "pm-mover-meta", recordText(alt, m.idx) + " · #" + base.rank[m.idx] + " → #" + alt.rank[m.idx]);
      if (isFaller && base.rank[m.idx] <= 12 && alt.rank[m.idx] > 12) {
        add(left, nameLine, " ", el("span", "pm-pill out", "Out of Top 12"), meta);
      } else if (!isFaller && base.rank[m.idx] > 12 && alt.rank[m.idx] <= 12) {
        add(left, nameLine, " ", el("span", "pm-pill in", "In Top 12"), meta);
      } else {
        add(left, nameLine, meta);
      }
      var right = el("div", "pm-mover-delta");
      add(right,
        el("span", "pm-delta-rank " + rankDeltaTone(m.delta), rankDeltaText(m.delta)),
        el("span", "pm-delta-pts", signedPoints(m.dCors))
      );
      add(li, left, right);
      container.appendChild(li);
    });
  }

  function renderChurn(S, base, alt, info) {
    var summary = $("pm-churn-summary");
    var box = clear($("pm-churn-lists"));
    var n = info.inTop12.length;
    if (isStandard()) {
      summary.textContent = "0 of 12 spots changed (Standard CORS baseline).";
      add(box, el("p", "pm-empty-item", "Try Cap 14, Win/Loss Only, or Zero Preseason to see who enters and exits the 12-team field."));
      return;
    }
    if (n === 0) {
      summary.textContent = info.top12OrderChanged
        ? "0 teams swapped — same 12 teams, new seeding order."
        : "Same 12 teams in the exact same order.";
      add(box, el("p", "pm-empty-item", info.top12OrderChanged
        ? "No team crossed the #12 cutline, though seeds inside the Top 12 shifted."
        : "Top 12 order is unchanged under these dials."));
      return;
    }
    summary.textContent = n + " of 12 playoff spots swapped" + (S.year < 2024 ? " (12-team cutline applied retroactively)." : ".");

    function group(heading, cls, teams) {
      var wrap = el("div", "pm-churn-group");
      add(wrap, el("h4", cls, heading));
      var ul = el("ul");
      teams.forEach(function (idx) {
        var li = el("li");
        add(li, el("strong", null, S.names[idx]), " ",
          el("span", "pm-churn-move", "#" + base.rank[idx] + " → #" + alt.rank[idx] + " (" + recordText(alt, idx) + ")"));
        ul.appendChild(li);
      });
      return add(wrap, ul);
    }

    add(box,
      group("In Top 12", "rise", info.inTop12),
      group("Out of Top 12", "fall", info.outTop12)
    );
  }

  function renderTable(S, base, alt, info) {
    var tbody = clear($("pm-tbody"));
    var query = state.search.trim().toLowerCase();
    var limit = query ? S.k : (state.showAll ? S.k : Math.min(25, S.k));
    var rows = [];
    for (var pos = 0; pos < S.k; pos++) {
      var idx = alt.order[pos];
      if (query) {
        if (S.names[idx].toLowerCase().indexOf(query) < 0) continue;
        rows.push(idx);
      } else if (pos < limit) {
        rows.push(idx);
      }
    }

    $("pm-table-h").textContent = query
      ? "Search results (" + rows.length + ")"
      : (state.showAll ? "Full FBS Reshuffle (" + S.k + " teams)" : "Top 25 Reshuffle");

    $("pm-table-note").textContent = isStandard()
      ? "Showing Standard CORS " + S.year + ". Adjust any dial above to highlight risers, fallers, and playoff churn."
      : "Comparing your custom " + S.year + " poll against Standard CORS. Positive deltas (▲ / +) mean a team climbed under your rules.";

    var toggle = $("pm-toggle-all");
    toggle.setAttribute("aria-pressed", state.showAll ? "true" : "false");
    toggle.textContent = state.showAll ? "Show Top 25" : "Show all " + S.k + " FBS";

    if (!rows.length) {
      var emptyRow = el("tr");
      var td = el("td", "pm-empty-cell", "No FBS team matches “" + state.search.trim() + "” in " + S.year + ".");
      td.colSpan = 7;
      tbody.appendChild(add(emptyRow, td));
      return;
    }

    rows.forEach(function (idx, rowNum) {
      var newRank = alt.rank[idx];
      var oldRank = base.rank[idx];
      var rankMove = oldRank - newRank;
      var ratingMove = alt.cors[idx] - base.cors[idx];
      var inCfp = newRank <= 12;
      var wasCfp = oldRank <= 12;

      if (!query && newRank === 13 && rowNum > 0) {
        var cut = el("tr", "pm-cutline");
        var cutTd = el("td", null, "12-team CFP cutline");
        cutTd.colSpan = 7;
        tbody.appendChild(add(cut, cutTd));
      }

      var tr = el("tr");
      if (inCfp) tr.classList.add("pm-cfp");
      if (newRank === 1 && !isStandard() && alt.order[0] !== base.order[0]) tr.classList.add("pm-new-top1");
      if (!wasCfp && inCfp && !isStandard()) tr.classList.add("pm-entered-cfp");

      var rankCell = el("td", "num pm-rank-cell");
      add(rankCell, el("span", "pm-rank-num", String(newRank)));
      if (inCfp) add(rankCell, " ", el("span", "pm-cfp-dot", "CFP"));

      var moveCell = el("td", "num pm-move " + rankDeltaTone(rankMove), rankDeltaText(rankMove));

      var teamCell = el("th", "pm-team-cell");
      teamCell.scope = "row";
      add(teamCell, el("span", "pm-team-name", S.names[idx]));
      if (!isStandard()) {
        if (newRank === 1 && oldRank !== 1) add(teamCell, " ", el("span", "pm-pill crown", "New #1"));
        else if (!wasCfp && inCfp) add(teamCell, " ", el("span", "pm-pill in", "In Top 12"));
        else if (wasCfp && !inCfp) add(teamCell, " ", el("span", "pm-pill out", "Out of Top 12"));
        else if (oldRank > 25 && newRank <= 25) add(teamCell, " ", el("span", "pm-pill new", "New"));
      }

      var recCell = el("td", "num", recordText(alt, idx));
      var ratingCell = el("td", "num pm-rating", formatRating(alt.cors[idx]));
      var dRatingCell = el("td", "num " + (ratingMove > 0.004 ? "rise" : (ratingMove < -0.004 ? "fall" : "same")), signedPoints(ratingMove));
      var stdCell = el("td", "num pm-std", "#" + oldRank + " · " + formatRating(base.cors[idx]));

      add(tr, rankCell, moveCell, teamCell, recCell, ratingCell, dRatingCell, stdCell);
      tbody.appendChild(tr);
    });

    $("pm-cfp-footnote").textContent = (S.year < 2024
      ? "The 12-team CFP cutline is applied retroactively to " + S.year + " for comparison. "
      : "The dashed rule marks the 12-team CFP cutline. ") +
      "Ratings are expected neutral-field points above an average FBS team in " + S.year + ".";
  }

  function runReplay(skipHash) {
    var S = getSeason(state.si);
    var base = getBaseline(S);
    var alt = isStandard() ? base : E.replay(S, null, {
      params: {
        preseasonWeight: state.preseasonWeight,
        marginCap: state.marginCap,
        sigmaWk: state.sigmaWk,
        hfaOverride: state.hfaOverride,
        useFcs: state.useFcs,
        winOnly: state.winOnly
      }
    });
    var info = analyze(S, base, alt);
    lastRun = { S: S, base: base, alt: alt, info: info };

    syncControls(S);
    renderSeasonNote(S, base);
    renderVerdict(S, base, alt, info);
    renderMoverList($("pm-risers"), info.risers, S, base, alt,
      "No Top 25 risers yet — adjust the dials or pick a preset.", false);
    renderMoverList($("pm-fallers"), info.fallers, S, base, alt,
      "No Standard Top 25 fallers yet — adjust the dials or pick a preset.", true);
    renderChurn(S, base, alt, info);
    renderTable(S, base, alt, info);
    if (!skipHash) writeHash();
  }

  var pendingRaf = 0;
  function scheduleReplay() {
    if (pendingRaf) return;
    pendingRaf = window.requestAnimationFrame(function () {
      pendingRaf = 0;
      runReplay(false);
    });
  }

  /* ---------- PNG Receipt Card (uses SportsRankCard if loaded, else standalone fallback) ---------- */

  function localDrawText(ctx, text, x, y, opts) {
    var size = opts.size, width = opts.width;
    var color = opts.color || "#252a23";
    var face = opts.face || '"SportsRank Serif", Georgia, serif';
    var align = opts.align || "left";
    var weight = opts.weight || "bold";
    ctx.fillStyle = color;
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.font = weight + " " + size + "px " + face;
    while (size > 14 && ctx.measureText(text).width > width) {
      size -= 1;
      ctx.font = weight + " " + size + "px " + face;
    }
    ctx.fillText(text, x, y, width);
  }

  function cardDrawText(ctx, text, x, y, opts) {
    if (typeof SportsRankCard !== "undefined" && SportsRankCard.drawText && (!opts.weight || opts.weight === "bold")) {
      SportsRankCard.drawText(ctx, text, x, y, opts);
    } else {
      localDrawText(ctx, text, x, y, opts);
    }
  }

  function receiptFilename() {
    var S = lastRun ? lastRun.S : getSeason(state.si);
    var preset = activePresetKey() || "custom";
    return "sportsrank-poll-mixer-" + S.year + "-" + preset + ".png";
  }

  function renderReceiptBlob() {
    var run = lastRun;
    if (!run) return Promise.reject(new Error("No poll ready"));
    var S = run.S, base = run.base, alt = run.alt, info = run.info;

    var canvas = document.createElement("canvas");
    canvas.width = 1080;
    canvas.height = 1220;
    var ctx = canvas.getContext("2d");
    var paper = "#faf7ef", ink = "#252a23", muted = "#565b50", rust = "#823b27", pine = "#195348";
    var stripe = "#f1eee3", rule = "#cfcbbb", strongRule = "#a6a08f";
    var sans = "Arial, Helvetica, sans-serif";
    var serif = '"SportsRank Serif", Georgia, serif';
    var L = 64, R = 1016, W = R - L;

    var fontReady = (document.fonts && document.fonts.load)
      ? document.fonts.load('bold 52px "SportsRank Serif"').catch(function () {})
      : Promise.resolve();

    return fontReady.then(function () {
      /* Paper + top rust masthead bar */
      ctx.fillStyle = paper;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.fillStyle = rust;
      ctx.fillRect(0, 0, canvas.width, 12);

      /* Masthead */
      cardDrawText(ctx, "sportsrank.top", L, 56, { size: 34, width: 320, color: rust, face: serif });
      cardDrawText(ctx, "BUILD YOUR OWN CORS · " + S.year + (S.final ? "" : " (W" + S.maxWeek + ")"), R, 56,
        { size: 22, width: 580, align: "right", color: muted, face: sans });

      ctx.fillStyle = ink;
      ctx.fillRect(L, 90, W, 3);
      ctx.fillRect(L, 96, W, 1);

      /* Headline & badge */
      var presetKey = activePresetKey();
      var title = presetKey ? PRESETS[presetKey].label : "Custom CORS Poll";
      var oldTop = base.order[0], newTop = alt.order[0];
      var topChanged = newTop !== oldTop;
      var badgeText = isStandard() ? "STANDARD CORS" : (topChanged ? "#1 CHANGED" : "#1 UNCHANGED");
      var badgeBg = isStandard() ? ink : (topChanged ? rust : pine);

      cardDrawText(ctx, title, L, 146, { size: 48, width: W - 260, color: ink, face: serif });
      ctx.fillStyle = badgeBg;
      ctx.fillRect(R - 230, 124, 230, 42);
      cardDrawText(ctx, badgeText, R - 115, 146, { size: 20, width: 210, align: "center", color: paper, face: sans });

      localDrawText(ctx, fullRecipeLine(S), L, 194, { size: 19, width: W, color: muted, face: sans, weight: "normal" });

      /* Verdict strip */
      ctx.fillStyle = stripe;
      ctx.fillRect(L, 224, W, 86);
      ctx.fillStyle = topChanged ? rust : pine;
      ctx.fillRect(L, 224, 6, 86);

      var vTitle = topChanged
        ? S.names[newTop] + " takes #1 from " + S.names[oldTop] + " (#" + base.rank[newTop] + " → #1)"
        : "#1 " + S.names[newTop] + " (" + recordText(alt, newTop) + ", " + formatRating(alt.cors[newTop]) + ")";
      var vSub = "Lead: " + leadOf(alt).toFixed(2) + " pts over #2 " + S.names[alt.order[1]] +
        "  ·  Top-12 CFP churn: " + info.inTop12.length + " of 12 spots swapped";
      cardDrawText(ctx, vTitle, L + 22, 254, { size: 28, width: W - 38, color: ink, face: serif });
      localDrawText(ctx, vSub, L + 22, 289, { size: 19, width: W - 38, color: muted, face: sans, weight: "normal" });

      /* Top 12 Table */
      var yHead = 354;
      ctx.fillStyle = "#e8e2d2";
      ctx.fillRect(L, yHead - 22, W, 42);
      ctx.fillStyle = ink;
      ctx.fillRect(L, yHead - 24, W, 2);
      ctx.fillStyle = strongRule;
      ctx.fillRect(L, yHead + 20, W, 1);

      var colRank = L + 50, colDelta = L + 145, colTeam = L + 185, colRec = R - 320, colRat = R - 170, colDRat = R - 16;
      cardDrawText(ctx, "RK", colRank, yHead, { size: 18, width: 55, align: "right", color: ink, face: sans });
      cardDrawText(ctx, "Δ RK", colDelta, yHead, { size: 18, width: 75, align: "right", color: ink, face: sans });
      cardDrawText(ctx, "CFP TOP 12", colTeam, yHead, { size: 18, width: 420, color: ink, face: sans });
      cardDrawText(ctx, "REC", colRec, yHead, { size: 18, width: 95, align: "right", color: ink, face: sans });
      cardDrawText(ctx, "RATING", colRat, yHead, { size: 18, width: 120, align: "right", color: ink, face: sans });
      cardDrawText(ctx, "Δ CORS", colDRat, yHead, { size: 18, width: 120, align: "right", color: ink, face: sans });

      var rowH = 48;
      var count = Math.min(12, S.k);
      for (var r = 0; r < count; r++) {
        var idx = alt.order[r];
        var yTop = yHead + 21 + r * rowH;
        var yMid = yTop + rowH / 2;
        if (r % 2 === 1) {
          ctx.fillStyle = stripe;
          ctx.fillRect(L, yTop, W, rowH);
        }
        ctx.fillStyle = rule;
        ctx.fillRect(L, yTop + rowH - 1, W, 1);

        var move = base.rank[idx] - alt.rank[idx];
        var dColor = move > 0 ? pine : (move < 0 ? rust : muted);
        var dRating = alt.cors[idx] - base.cors[idx];
        var rColor = dRating > 0.004 ? pine : (dRating < -0.004 ? rust : muted);
        var tag = (!isStandard() && base.rank[idx] > 12) ? "  [IN]" : "";

        cardDrawText(ctx, String(r + 1), colRank, yMid, { size: 24, width: 55, align: "right", color: ink, face: sans });
        cardDrawText(ctx, rankDeltaText(move), colDelta, yMid, { size: 22, width: 80, align: "right", color: dColor, face: sans });
        cardDrawText(ctx, S.names[idx] + tag, colTeam, yMid, { size: 25, width: 430, color: ink, face: serif });
        localDrawText(ctx, recordText(alt, idx), colRec, yMid, { size: 21, width: 95, align: "right", color: muted, face: sans, weight: "normal" });
        cardDrawText(ctx, formatRating(alt.cors[idx]), colRat, yMid, { size: 23, width: 120, align: "right", color: ink, face: sans });
        cardDrawText(ctx, signedPoints(dRating), colDRat, yMid, { size: 22, width: 125, align: "right", color: rColor, face: sans });
      }

      /* Movers summary strip */
      var yMovers = yHead + 21 + count * rowH + 22;
      var topRiser = info.risers[0];
      var topFaller = info.fallers[0];
      var boxW = (W - 24) / 2;

      ctx.fillStyle = stripe;
      ctx.fillRect(L, yMovers, boxW, 88);
      ctx.fillStyle = pine;
      ctx.fillRect(L, yMovers, 5, 88);
      cardDrawText(ctx, "BIGGEST TOP-25 RISER", L + 18, yMovers + 24, { size: 15, width: boxW - 28, color: pine, face: sans });
      cardDrawText(ctx, topRiser
        ? S.names[topRiser.idx] + "  #" + base.rank[topRiser.idx] + " → #" + alt.rank[topRiser.idx] + " (▲" + topRiser.delta + ")"
        : "No Top-25 movement",
        L + 18, yMovers + 58, { size: 24, width: boxW - 28, color: ink, face: serif });

      var xRight = L + boxW + 24;
      ctx.fillStyle = stripe;
      ctx.fillRect(xRight, yMovers, boxW, 88);
      ctx.fillStyle = rust;
      ctx.fillRect(xRight, yMovers, 5, 88);
      cardDrawText(ctx, "BIGGEST FALLER / FRAUD", xRight + 18, yMovers + 24, { size: 15, width: boxW - 28, color: rust, face: sans });
      cardDrawText(ctx, topFaller
        ? S.names[topFaller.idx] + "  #" + base.rank[topFaller.idx] + " → #" + alt.rank[topFaller.idx] + " (▼" + (-topFaller.delta) + ")"
        : "No Top-25 movement",
        xRight + 18, yMovers + 58, { size: 24, width: boxW - 28, color: ink, face: serif });

      /* Pine green footer bar */
      ctx.fillStyle = pine;
      ctx.fillRect(0, canvas.height - 108, canvas.width, 108);
      cardDrawText(ctx, "Build your own poll at sportsrank.top/cfb/poll-mixer", L, canvas.height - 64,
        { size: 28, width: W, color: paper, face: serif });
      localDrawText(ctx, "Custom client-side CORS replay · Published CORS " + D.meta.model + " stays unchanged",
        L, canvas.height - 28, { size: 18, width: W, color: "#dce8e3", face: sans, weight: "normal" });

      return new Promise(function (resolve, reject) {
        canvas.toBlob(function (blob) {
          if (blob) resolve(blob);
          else reject(new Error("Could not encode poll receipt image"));
        }, "image/png");
      });
    });
  }

  function setupShareActions() {
    var status = $("pm-status");
    var copyBtn = $("pm-copy-link");
    var saveBtn = $("pm-save-card");
    var shareBtn = $("pm-share-card");

    function flash(msg) { status.textContent = msg; }

    copyBtn.addEventListener("click", function () {
      var url = permalinkUrl();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(function () {
          flash("Link copied.");
        }, function () {
          flash("Copy this link from your address bar: " + url);
        });
      } else {
        flash("Copy this link from your address bar: " + url);
      }
    });

    if (!HTMLCanvasElement.prototype.toBlob) return;

    saveBtn.hidden = false;
    saveBtn.addEventListener("click", function () {
      saveBtn.disabled = true;
      if (shareBtn) shareBtn.disabled = true;
      flash("Preparing image…");
      renderReceiptBlob().then(function (blob) {
        var url = URL.createObjectURL(blob);
        var a = document.createElement("a");
        a.href = url;
        a.download = receiptFilename();
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
        flash("Receipt PNG saved.");
      }, function () {
        flash("Couldn’t save image. Try again or copy the link.");
      }).then(function () {
        saveBtn.disabled = false;
        if (shareBtn) shareBtn.disabled = false;
      });
    });

    if (shareBtn && navigator.share && navigator.canShare && typeof File !== "undefined") {
      try {
        var probe = new File(["png"], "poll-mixer.png", { type: "image/png" });
        if (navigator.canShare({ files: [probe] })) {
          shareBtn.hidden = false;
          shareBtn.addEventListener("click", function () {
            saveBtn.disabled = true;
            shareBtn.disabled = true;
            flash("Preparing image…");
            renderReceiptBlob().then(function (blob) {
              var file = new File([blob], receiptFilename(), { type: "image/png" });
              if (!navigator.canShare({ files: [file] })) {
                shareBtn.hidden = true;
                flash("Use Save image to share this file.");
                return;
              }
              return navigator.share({
                files: [file],
                title: "Build Your Own CORS (" + lastRun.S.year + ")",
                text: $("pm-verdict-h").textContent
              }).then(function () { flash(""); });
            }).catch(function (err) {
              flash(err && err.name === "AbortError" ? "" : "Couldn’t share image. Try Save image or Copy link.");
            }).then(function () {
              saveBtn.disabled = false;
              shareBtn.disabled = false;
            });
          });
        }
      } catch (e) { /* File sharing unsupported */ }
    }
  }

  /* ---------- Event wiring ---------- */

  // Keep the poll (including its share link and dials) on the last completed season.
  function chooseSeason(si, params) {
    function ready() {
      if (params) Object.assign(state, params);
      state.si = si;
      runReplay(!!params);
    }
    if (D.choose) D.choose(si, state.si, ready);
    else ready(); // A cached page with the original, complete archive.
  }

  function bindEvents() {
    $("pm-season").addEventListener("change", function () {
      var si = parseInt(this.value, 10);
      if (si >= 0 && si < D.seasons.length) chooseSeason(si);
    });
    $("pm-prev-year").addEventListener("click", function () {
      var si = +$("pm-season").value;
      if (si > 0) chooseSeason(si - 1);
    });
    $("pm-next-year").addEventListener("click", function () {
      var si = +$("pm-season").value;
      if (si < latestSi) chooseSeason(si + 1);
    });

    $("pm-presets").addEventListener("click", function (ev) {
      var btn = ev.target.closest("button[data-preset]");
      if (!btn) return;
      var preset = PRESETS[btn.getAttribute("data-preset")];
      if (!preset) return;
      state.preseasonWeight = preset.params.preseasonWeight;
      state.marginCap = preset.params.marginCap;
      state.sigmaWk = preset.params.sigmaWk;
      state.hfaOverride = preset.params.hfaOverride;
      state.useFcs = preset.params.useFcs;
      state.winOnly = preset.params.winOnly;
      runReplay(false);
    });

    $("pm-preseason").addEventListener("input", function () {
      state.preseasonWeight = Number(this.value) / 100;
      $("pm-preseason-out").textContent = preseasonLabel(state.preseasonWeight);
      scheduleReplay();
    });

    $("pm-style-group").addEventListener("click", function (ev) {
      var btn = ev.target.closest("button[data-style]");
      if (!btn) return;
      var val = btn.getAttribute("data-style");
      if (val === "win") {
        state.winOnly = true;
        state.marginCap = null;
      } else if (val === "full") {
        state.winOnly = false;
        state.marginCap = null;
      } else {
        var cap = parseInt(val, 10);
        if (ALLOWED_CAPS.indexOf(cap) >= 0) {
          state.winOnly = false;
          state.marginCap = cap;
        }
      }
      runReplay(false);
    });

    $("pm-recency").addEventListener("input", function () {
      state.sigmaWk = Number(this.value) / 10;
      $("pm-recency-out").textContent = recencyLabel(state.sigmaWk);
      scheduleReplay();
    });

    $("pm-hfa-auto").addEventListener("change", function () {
      if (this.checked) {
        state.hfaOverride = null;
      } else {
        state.hfaOverride = Number($("pm-hfa").value);
      }
      runReplay(false);
    });

    $("pm-hfa").addEventListener("input", function () {
      state.hfaOverride = Number(this.value);
      $("pm-hfa-auto").checked = false;
      $("pm-hfa-out").textContent = "Custom (" + state.hfaOverride.toFixed(2) + " pts)";
      scheduleReplay();
    });

    $("pm-fcs-group").addEventListener("click", function (ev) {
      var btn = ev.target.closest("button[data-fcs]");
      if (!btn) return;
      state.useFcs = btn.getAttribute("data-fcs") === "1";
      runReplay(false);
    });

    $("pm-reset").addEventListener("click", function () {
      state.preseasonWeight = DEFAULTS.preseasonWeight;
      state.marginCap = DEFAULTS.marginCap;
      state.sigmaWk = DEFAULTS.sigmaWk;
      state.hfaOverride = DEFAULTS.hfaOverride;
      state.useFcs = DEFAULTS.useFcs;
      state.winOnly = DEFAULTS.winOnly;
      runReplay(false);
    });

    $("pm-team-search").addEventListener("input", function () {
      state.search = this.value;
      if (lastRun) renderTable(lastRun.S, lastRun.base, lastRun.alt, lastRun.info);
    });

    $("pm-toggle-all").addEventListener("click", function () {
      state.showAll = !state.showAll;
      if (lastRun) renderTable(lastRun.S, lastRun.base, lastRun.alt, lastRun.info);
    });

    window.addEventListener("hashchange", function () {
      var map = parseHash();
      if (!map) return;
      var parsed = parseParamsMap(map);
      chooseSeason(parsed.si, parsed);
    });
  }

  /* ---------- Boot ---------- */

  populateSeasons();
  bindEvents();
  setupShareActions();
  var initial = parseParamsMap(parseHash() || readInitAttrs() || {});
  if (D.seasons[initial.si].hash) runReplay(true);
  chooseSeason(initial.si, initial);
})();
