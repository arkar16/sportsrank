/* Rewrite History page. Lists come from the precomputed sweep; the lab replays seasons live. */
(function () {
  "use strict";

  var D = window.RH_DATA;
  var E = window.CorsEngine;
  if (!D || !E || (!D.choose && D.seasons.some(function (s) { return s.hash; }))) {
    var warning = el("p", "rh-warning", "Could not load season data. Check your connection and try again. ");
    warning.setAttribute("role", "alert");
    var retry = el("button", "rh-btn", "Retry");
    retry.addEventListener("click", function () { window.location.reload(); });
    $("deciders").before(add(warning, retry));
    $("rh-count").textContent = "";
    return;
  }
  var M = D.meta;
  var KIND_TAGS = ["Head to head", "#1 vs. someone else", "#1 was not playing", "Neither was playing"];
  var KIND_COUNTS = {
    "0": ["game", "games", " between the #1 and the team that takes its place."],
    "1": ["game", "games", " the #1 played against someone else. The flip hands #1 to a third team."],
    "away": ["game", "games", " the #1 did not play."],
    "3": ["game", "games", " that neither the #1 nor the team that takes its place played."]
  };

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
  function points(hundredths) { return (hundredths / 100).toFixed(2); }
  function signed(hundredths) {
    if (hundredths === 0) return "0.00";
    return (hundredths > 0 ? "+" : "−") + (Math.abs(hundredths) / 100).toFixed(2);
  }
  function count(n, noun, plural) { return n.toLocaleString("en-US") + " " + (n === 1 ? noun : (plural || noun + "s")); }
  function reducedMotion() { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; }
  function reveal(node) { node.scrollIntoView({behavior: reducedMotion() ? "auto" : "smooth", block: "start"}); }
  /* Below this width the result sits under the game list, a screen or more down. */
  function stacked() { return window.matchMedia("(max-width: 62rem)").matches; }

  /* ---------- data access ---------- */

  var yearIndex = {};
  D.seasons.forEach(function (raw, si) { yearIndex[raw.y] = si; });

  function nameAt(raw, local) {
    var k = raw.t.length;
    return D.names[local < k ? raw.t[local] : raw.x[local - k]];
  }
  function teamName(si, position) { return D.names[D.seasons[si].t[position]]; }

  /* One game straight from the packed rows, without decoding the season. */
  function gameLite(si, gi) {
    var raw = D.seasons[si], g = raw.games ? raw.games[gi] : raw.g, p = raw.games ? 0 : gi * 6;
    var hs = g[p + 3], as = g[p + 4], homeWon = hs > as;
    var hn = nameAt(raw, g[p + 1]), an = nameAt(raw, g[p + 2]);
    return {
      week: g[p], hn: hn, an: an, hs: hs, as: as, neutral: !!(g[p + 5] & 1), homeWon: homeWon,
      winner: homeWon ? hn : an, loser: homeWon ? an : hn,
      ws: Math.max(hs, as), ls: Math.min(hs, as), margin: Math.abs(hs - as)
    };
  }
  function siteNote(g) { return g.neutral ? "neutral site" : "at " + g.hn; }
  function scoreLine(g) {
    if (g.hs === g.as) return g.hn + " " + g.hs + ", " + g.an + " " + g.as;
    return g.winner + " " + g.ws + ", " + g.loser + " " + g.ls;
  }

  function floats(text) {
    var binary = atob(text), bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new Float64Array(bytes.buffer);
  }

  var decoded = {}, decodedOrder = [];
  function season(si) {
    if (decoded[si]) return decoded[si];
    var raw = D.seasons[si], k = raw.t.length, seed = floats(raw.seed);
    var games = [], weeks = [], flippable = [];
    for (var p = 0, i = 0; p < raw.g.length; p += 6, i++) {
      var flags = raw.g[p + 5], hd = (flags >> 1) & 3, ad = (flags >> 3) & 3;
      var h = raw.g[p + 1], a = raw.g[p + 2];
      var game = {
        i: i, week: raw.g[p], home: hd === 0 && h < k ? h : -1, away: ad === 0 && a < k ? a : -1,
        hd: hd, ad: ad, hs: raw.g[p + 3], as: raw.g[p + 4], neutral: !!(flags & 1),
        hn: nameAt(raw, h), an: nameAt(raw, a), f: -1
      };
      if (hd === 0 && ad === 0 && game.hs !== game.as) { game.f = flippable.length; flippable.push(i); }
      games.push(game);
      (weeks[game.week] = weeks[game.week] || []).push(game);
    }
    var seen = new Int32Array(k);
    for (var t = 0; t < k; t++) seen[t] = raw.away[t] ? raw.y - raw.away[t] : 0;
    var S = {
      si: si, year: raw.y, genesis: M.first, final: !!raw.fin, k: k,
      names: raw.t.map(function (id) { return D.names[id]; }),
      /* A team's name id doubles as its program id when a rewrite is carried into later seasons. */
      ids: raw.t,
      /* What the archive carried into this season: last season's ratings and their uncertainty. */
      state: {
        fast: seed.subarray(0, k), slow: seed.subarray(k, 2 * k), variance: seed.subarray(2 * k, 3 * k), seen: seen,
        fcsMean: seed[3 * k], fcsVar: seed[3 * k + 1], otherMean: seed[3 * k + 2], otherVar: seed[3 * k + 3],
        hfa: seed[3 * k + 4], hfaN: seed[3 * k + 5]
      },
      maxWeek: raw.mw, games: games, weeks: weeks, flippable: flippable, raw: raw
    };
    decoded[si] = S;
    decodedOrder.push(si);
    if (decodedOrder.length > 8) delete decoded[decodedOrder.shift()];
    return S;
  }

  /* ---------- deciding games: a swap of the score changes the season's #1 ---------- */

  /* Rows arrive in page order: close games first, seasons mixed. Each row: season, game, new #1 after
     the swap, who was playing, then the smallest change that takes #1 away: the lead it erases, the real
     rank of the swap's new #1, its size and who gets #1. Last comes the team the new #1 is level with on
     rating when only the tiebreak put it first, or -1. */
  var deciders = D.dec.map(function (row, n) {
    var g = gameLite(row[0], row[1]);
    return {
      place: n + 1, si: row[0], gi: row[1], year: D.seasons[row[0]].y, g: g, kind: row[3],
      erased: row[4], newRankBefore: row[5], tip: row[6],
      oldName: teamName(row[0], D.seasons[row[0]].top), newName: teamName(row[0], row[2]),
      tipName: teamName(row[0], row[7]), levelWith: row[8] >= 0 ? teamName(row[0], row[8]) : ""
    };
  });

  /* CORS is published to two places. Level there, the ranking lists more wins first, then fewer losses. */
  function heatNote(first, other, old) {
    return (other === old ? "The two finish" : first + " and " + other + " finish") +
      " level on rating, and the ranking’s tiebreak lists " + first + " first.";
  }
  function tiebreak(out, first, second) {
    if (out.wins[first] !== out.wins[second]) return "more wins";
    if (out.losses[first] !== out.losses[second]) return "fewer losses";
    return "alphabetical order";
  }

  function changeNeeded(g, tip) {
    if (tip < g.margin) return g.winner + " wins by " + (g.margin - tip) + ", not " + g.margin;
    if (tip === g.margin) return "the game ends in a tie";
    return g.loser + " wins by " + (tip - g.margin);
  }
  function changeClause(g, tip) {
    if (tip < g.margin) return g.winner + " winning by " + (g.margin - tip) + " instead of " + g.margin;
    if (tip === g.margin) return "a tie";
    return g.loser + " winning by " + (tip - g.margin);
  }

  function stat(label, value, small) {
    var box = el("div"), dd = el("dd", null, value);
    if (small) add(dd, el("small", null, small));
    return add(box, el("dt", null, label), dd);
  }

  function labButton(si, gi, label, followTo) {
    var button = el("button", "rh-btn quiet", label || "Replay it in the lab");
    button.type = "button";
    button.addEventListener("click", function () { openInLab(si, [gi], true, followTo); });
    return button;
  }

  function deciderCard(d) {
    var item = el("li", "rh-card"), body = el("div");
    var kicker = el("p", "rh-kicker");
    add(kicker, el("span", null, d.year + " · Week " + d.g.week),
        el("span", "rh-tag" + (d.kind >= 2 ? " surprise" : ""), KIND_TAGS[d.kind]),
        d.levelWith ? el("span", "rh-tag", "Dead heat") : null);
    var title = el("h3", null, scoreLine(d.g) + " ");
    add(title, el("span", null, siteNote(d.g)));
    var what = el("p", "rh-what");
    add(what, "Swap the score and ", el("strong", null, d.newName),
        d.newRankBefore > 2 ? ", #" + d.newRankBefore + " in the real ranking," : "",
        " finishes #1 instead of ", el("strong", null, d.oldName), ".");
    if (d.kind === 1) add(what, " " + d.newName + " was not playing.");
    if (d.kind === 2) add(what, " " + d.oldName + " was not playing.");
    if (d.kind === 3) add(what, " Neither team was playing.");
    if (d.levelWith) add(what, " " + heatNote(d.newName, d.levelWith, d.oldName));
    add(body, kicker, title, what);
    if (d.tipName !== d.newName) {
      var less = el("p", "rh-what rh-less");
      add(less, "A smaller change gets there first: " + changeClause(d.g, d.tip) + " puts ",
          el("strong", null, d.tipName), " at #1.");
      add(body, less);
    }
    var nums = el("dl", "rh-nums");
    add(nums,
        stat("Lead erased", points(d.erased), d.oldName + " over " + d.tipName),
        stat("Smallest change", count(d.tip, "point"), changeNeeded(d.g, d.tip)));
    return add(item, el("div", "rh-place", String(d.place)), body, add(el("div", "rh-side"), nums, labButton(d.si, d.gi)));
  }

  var listState = {shown: 12, kind: "all"};
  function filteredDeciders() {
    var form = $("rh-filters"), kind = listState.kind, era = form.era.value, year = form.year.value;
    var team = form.team.value.trim().toLowerCase(), sort = form.sort.value;
    var from = 0, to = 9999;
    if (era !== "all") { from = +era.split("-")[0]; to = +era.split("-")[1]; }
    var rows = deciders.filter(function (d) {
      if (kind === "away" ? d.kind < 2 : (kind !== "all" && d.kind !== +kind)) return false;
      if (d.year < from || d.year > to) return false;
      if (year !== "all" && d.year !== +year) return false;
      if (team) {
        var hay = (d.g.winner + "|" + d.g.loser + "|" + d.oldName + "|" + d.newName).toLowerCase();
        if (hay.indexOf(team) < 0) return false;
      }
      return true;
    });
    if (sort === "small") rows.sort(function (a, b) { return a.tip - b.tip || b.erased - a.erased || a.place - b.place; });
    else if (sort === "lead") rows.sort(function (a, b) { return b.erased - a.erased || a.place - b.place; });
    else if (sort === "close") rows.sort(function (a, b) { return a.g.margin - b.g.margin || a.place - b.place; });
    else if (sort === "new") rows.sort(function (a, b) { return b.year - a.year || b.g.week - a.g.week || a.place - b.place; });
    else if (sort === "old") rows.sort(function (a, b) { return a.year - b.year || a.g.week - b.g.week || a.place - b.place; });
    return rows;
  }
  function renderDeciders() {
    var rows = filteredDeciders(), list = clear($("rh-cards"));
    rows.slice(0, listState.shown).forEach(function (d) { list.appendChild(deciderCard(d)); });
    var form = $("rh-filters"), words = KIND_COUNTS[listState.kind];
    var narrowed = form.era.value !== "all" || form.year.value !== "all" || form.team.value.trim();
    $("rh-count").textContent = (rows.length === deciders.length
      ? "All " + count(rows.length, "deciding game") + "."
      : words && !narrowed
        ? count(rows.length, words[0], words[1]) + words[2]
        : count(rows.length, "game") + " of " + deciders.length.toLocaleString("en-US") + " match.");
    var more = $("rh-more"), left = rows.length - listState.shown;
    more.hidden = left <= 0;
    more.textContent = "Show " + Math.min(left, 24) + " more";
  }
  function setupDeciders() {
    var form = $("rh-filters"), years = {}, teams = {};
    deciders.forEach(function (d) {
      years[d.year] = (years[d.year] || 0) + 1;
      [d.g.winner, d.g.loser, d.oldName, d.newName].forEach(function (name) { teams[name] = 1; });
    });
    Object.keys(years).sort().forEach(function (year) {
      var option = el("option", null, year + " (" + years[year] + ")");
      option.value = year;
      form.year.appendChild(option);
    });
    Object.keys(teams).sort().forEach(function (name) {
      var option = el("option");
      option.value = name;
      $("rh-teams").appendChild(option);
    });
    function changed() { listState.shown = 12; renderDeciders(); }
    var chips = $("rh-chips").querySelectorAll("button");
    function pickKind(kind) {
      listState.kind = kind;
      Array.prototype.forEach.call(chips, function (chip) {
        chip.setAttribute("aria-pressed", chip.getAttribute("data-kind") === kind ? "true" : "false");
      });
    }
    Array.prototype.forEach.call(chips, function (chip) {
      var kind = chip.getAttribute("data-kind");
      var matching = deciders.filter(function (d) {
        return kind === "all" || (kind === "away" ? d.kind >= 2 : d.kind === +kind);
      }).length;
      add(chip, " ", el("span", null, matching.toLocaleString("en-US")));
      chip.addEventListener("click", function () { pickKind(kind); changed(); });
    });
    listState.pickKind = pickKind;
    form.addEventListener("input", changed);
    form.addEventListener("reset", function () { pickKind("all"); setTimeout(changed, 0); });
    form.addEventListener("submit", function (event) { event.preventDefault(); });
    $("rh-more").addEventListener("click", function () {
      var before = $("rh-cards").children.length;
      listState.shown += 24;
      renderDeciders();
      var next = $("rh-cards").children[before];
      if (next) { var button = next.querySelector("button"); if (button) button.focus(); }
    });
    renderDeciders();
  }
  function showSeasonGames(year) {
    var form = $("rh-filters");
    form.reset();
    listState.pickKind("all");
    form.year.value = String(year);
    listState.shown = 12;
    renderDeciders();
    reveal($("deciders"));
    $("deciders-h").setAttribute("tabindex", "-1");
    $("deciders-h").focus({preventScroll: true});
  }

  /* ---------- season by season ---------- */

  var seasonRows = D.seasons.filter(function (raw) { return raw.fin; }).map(function (raw) {
    var si = yearIndex[raw.y], closest = raw.closest;
    if (raw.f) {
      closest = Infinity;
      for (var p = 0; p < raw.f.length; p += 3) if (raw.f[p] < closest) closest = raw.f[p];
    }
    var played = raw.k[0] + raw.k[1], absent = raw.k[2] + raw.k[3];
    return {
      si: si, year: raw.y, top: teamName(si, raw.top), second: teamName(si, raw.second), lead: raw.lead,
      played: played, absent: absent, total: played + absent, flips: raw.f ? raw.f.length / 3 : raw.flips,
      closest: closest === Infinity ? null : closest
    };
  });

  function seasonSentence(row) {
    var text = row.top + " finished " + points(row.lead) + " ahead of " + row.second + ". ";
    if (!row.total) {
      return text + "None of its " + count(row.flips, "decided game") + " changes that when flipped" +
        (row.closest === null ? "." : ". The most damaging flip still leaves " + row.top + " " + points(row.closest) + " ahead.");
    }
    return text + count(row.total, "result") + " out of " + row.flips.toLocaleString("en-US") + " would have changed #1" +
      (row.absent ? ", " + row.absent + " of them in games " + row.top + " did not play." : ".");
  }

  var chart = {selected: -1, hits: []};
  function selectSeason(n, focusCard) {
    if (n < 0 || n >= seasonRows.length) return;
    if (chart.hits[chart.selected]) chart.hits[chart.selected].classList.remove("on");
    chart.selected = n;
    chart.hits[n].classList.add("on");
    var scroller = $("rh-chart"), view = scroller.getBoundingClientRect(), at = chart.hits[n].getBoundingClientRect();
    if (at.left < view.left || at.right > view.right) scroller.scrollLeft += at.left - view.left - view.width / 2;
    var row = seasonRows[n], card = clear($("rh-season-card"));
    add(card, el("h3", null, row.year + ": " + (row.total ? count(row.total, "deciding game") : "an iron crown")),
        el("p", null, seasonSentence(row)));
    var actions = el("p");
    if (row.total) {
      var show = el("button", "rh-btn quiet", "Show these games");
      show.type = "button";
      show.addEventListener("click", function () { showSeasonGames(row.year); });
      add(actions, show, " ");
    }
    var open = el("button", "rh-btn quiet", "Open " + row.year + " in the lab");
    open.type = "button";
    open.addEventListener("click", function () { openInLab(row.si, [], true); });
    add(card, add(actions, open));
    if (focusCard) reveal(card);
  }

  function svg(tag, attrs, text) {
    var node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (var key in attrs) node.setAttribute(key, attrs[key]);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function renderChart() {
    var W = 960, H = 300, left = 34, right = 8, top = 16, bottom = 26;
    var plotW = W - left - right, plotH = H - top - bottom, n = seasonRows.length;
    var totals = seasonRows.map(function (r) { return r.total; }).sort(function (a, b) { return a - b; });
    var peak = totals[n - 1], high = totals[Math.floor(n * 0.97)];
    /* A few photo-finish seasons dwarf the rest, so the axis stops short of them and they are labeled. */
    var cap = peak > high * 1.6 ? niceCeil(high * 1.15) : niceCeil(peak);
    var step = plotW / n, bar = Math.max(2, Math.min(24, step - 2));
    var root = svg("svg", {viewBox: "0 0 " + W + " " + H, role: "img", "aria-labelledby": "rh-chart-cap"});
    var ticks = niceTicks(cap);
    ticks.forEach(function (value) {
      var y = top + plotH - (value / cap) * plotH;
      root.appendChild(svg("line", {class: "grid", x1: left, x2: W - right, y1: y, y2: y}));
      root.appendChild(svg("text", {class: "axis", x: left - 6, y: y + 4, "text-anchor": "end"}, String(value)));
    });
    var clipped = [];
    seasonRows.forEach(function (row, i) {
      var x = left + i * step + (step - bar) / 2, base = top + plotH;
      if (row.year % 10 === 0) {
        root.appendChild(svg("text", {class: "axis", x: x + bar / 2, y: H - 8, "text-anchor": "middle"}, String(row.year)));
        root.appendChild(svg("line", {class: "grid", x1: x + bar / 2, x2: x + bar / 2, y1: base, y2: base + 4}));
      }
      if (!row.total) {
        root.appendChild(svg("rect", {class: "none", x: x, y: base - 2, width: bar, height: 2}));
      } else {
        var shown = Math.min(row.total, cap), scale = shown / row.total;
        var playedH = (row.played * scale / cap) * plotH, absentH = (row.absent * scale / cap) * plotH;
        var gap = row.played && row.absent && playedH > 3 && absentH > 3 ? 1 : 0;
        if (row.played) root.appendChild(svg("rect", {class: "played", x: x, y: base - playedH, width: bar, height: Math.max(playedH - gap, 1)}));
        if (row.absent) root.appendChild(svg("rect", {class: "absent", x: x, y: base - playedH - absentH, width: bar, height: Math.max(absentH, 1)}));
        if (row.total > cap) clipped.push({row: row, x: x + bar / 2});
      }
    });
    clipped.forEach(function (item, index) {
      var prev = clipped[index - 1], stagger = prev && item.x - prev.x < 46 ? 1 : 0;
      item.level = stagger && prev.level === 0 ? 1 : 0;
      root.appendChild(svg("text", {class: "mark-label", x: item.x, y: top - 4 + item.level * 11, "text-anchor": "middle"},
        item.row.year + ": " + item.row.total));
    });
    seasonRows.forEach(function (row, i) {
      var hit = svg("rect", {class: "hit", x: left + i * step, y: top, width: step, height: plotH + 6});
      hit.addEventListener("pointerenter", function (event) { showTip(i, event); });
      hit.addEventListener("pointermove", function (event) { showTip(i, event); });
      hit.addEventListener("pointerleave", hideTip);
      hit.addEventListener("click", function () { selectSeason(i, false); });
      chart.hits[i] = hit;
      root.appendChild(hit);
    });
    var box = clear($("rh-chart"));
    box.appendChild(root);
    box.addEventListener("keydown", function (event) {
      var move = {ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10}[event.key];
      if (event.key === "Home") move = -chart.selected;
      if (event.key === "End") move = n - 1 - chart.selected;
      if (move === undefined) return;
      event.preventDefault();
      selectSeason(Math.max(0, Math.min(n - 1, chart.selected + move)), false);
    });
    $("rh-chart-note").textContent = (clipped.length
      ? "The scale stops at " + cap + ". " + count(clipped.length, "season") + " above it " + (clipped.length === 1 ? "is" : "are") + " labeled with the full count. "
      : "") + "Select a season, or focus the chart and use the arrow keys." +
      (box.scrollWidth > box.clientWidth + 4 ? " Swipe the chart sideways to see every season." : "");
  }
  function niceCeil(value) {
    var steps = [5, 10, 20, 25, 40, 50, 60, 80, 100, 150, 200, 250, 300, 400, 500];
    for (var i = 0; i < steps.length; i++) if (steps[i] >= value) return steps[i];
    return Math.ceil(value / 100) * 100;
  }
  function niceTicks(cap) {
    var step = cap <= 10 ? 2 : cap <= 25 ? 5 : cap <= 60 ? 10 : cap <= 100 ? 20 : cap <= 250 ? 50 : 100, out = [];
    for (var value = 0; value <= cap; value += step) out.push(value);
    return out;
  }
  function showTip(i, event) {
    var row = seasonRows[i], tip = clear($("rh-tip"));
    add(tip, el("strong", null, row.year + ": " + count(row.total, "deciding game")),
        el("span", null, "#1 " + row.top + ", " + points(row.lead) + " ahead of " + row.second),
        row.total ? el("span", null, row.played + " with the #1 playing, " + row.absent + " without") : null);
    tip.hidden = false;
    var width = tip.offsetWidth, x = event.pageX + 14;
    if (x + width > window.scrollX + document.documentElement.clientWidth - 8) x = event.pageX - width - 14;
    tip.style.left = Math.max(window.scrollX + 4, x) + "px";
    tip.style.top = (event.pageY + 16) + "px";
  }
  function hideTip() { $("rh-tip").hidden = true; }

  function seasonLine(row, detail) {
    var item = el("li"), text = el("span");
    add(text, el("strong", null, String(row.year)), " " + row.top + " · " + detail);
    var button = el("button", "rh-link", "Details");
    button.type = "button";
    button.setAttribute("aria-label", "Details for " + row.year);
    button.addEventListener("click", function () { selectSeason(seasonRows.indexOf(row), true); });
    return add(item, text, button);
  }

  function renderSeasons() {
    var withGames = seasonRows.filter(function (r) { return r.total; });
    var iron = seasonRows.filter(function (r) { return !r.total; });
    var paper = withGames.slice().sort(function (a, b) { return b.total - a.total || a.lead - b.lead; });
    var topShare = paper.slice(0, 5).reduce(function (sum, r) { return sum + r.total; }, 0);
    $("rh-seasons-sub").textContent = "In " + count(iron.length, "season") + " no single flip changes #1. " +
      "When the top two finish nearly level, almost any result can: the five shakiest seasons hold " +
      Math.round(100 * topShare / deciders.length) + "% of all deciding games.";
    renderChart();
    paper.slice(0, 8).forEach(function (row) {
      $("rh-paper").appendChild(seasonLine(row, count(row.total, "game") + ", led by " + points(row.lead)));
    });
    iron.sort(function (a, b) { return b.closest - a.closest; }).slice(0, 8).forEach(function (row) {
      $("rh-iron").appendChild(seasonLine(row, "never closer than " + points(row.closest)));
    });
    var escape = iron[iron.length - 1];
    if (escape && iron.length > 8) {
      var details = el("button", "rh-link", "Details");
      details.type = "button";
      details.setAttribute("aria-label", "Details for " + escape.year);
      details.addEventListener("click", function () { selectSeason(seasonRows.indexOf(escape), true); });
      add($("rh-iron-note"), "Narrowest escape: " + escape.year + " " + escape.top + ", which led by " + points(escape.lead) +
          " and is still " + points(escape.closest) + " ahead after its most damaging flip. ", details);
    }
    var table = el("table"), head = el("tr"), body = el("tbody");
    ["Season", "CORS #1", "Runner-up", "Lead", "Flips tested", "Changed #1", "#1 not playing", "Lead after worst flip"].forEach(function (label, i) {
      var th = el("th", i >= 3 ? "num" : null, label);
      th.scope = "col";
      head.appendChild(th);
    });
    seasonRows.slice().reverse().forEach(function (row) {
      var tr = el("tr"), th = el("th", null, String(row.year));
      th.scope = "row";
      add(tr, th, el("td", null, row.top), el("td", null, row.second), el("td", "num", points(row.lead)),
          el("td", "num", String(row.flips)), el("td", "num", String(row.total)), el("td", "num", String(row.absent)),
          el("td", "num", row.closest === null ? "—" : signed(row.closest)));
      body.appendChild(tr);
    });
    add(table, add(el("thead"), head), body);
    $("rh-season-table").appendChild(table);
    selectSeason(seasonRows.indexOf(paper[0]), false);
  }

  /* ---------- aftershocks ---------- */

  var aftershocks = D.aft.map(function (row) {
    var g = gameLite(row[0], row[1]), year = D.seasons[row[0]].y;
    var events = row[3].map(function (e) {
      /* The real #1's lead after the flip is zero when the two finish level and the tiebreak decides. */
      return {si: e[0], year: D.seasons[e[0]].y, newName: teamName(e[0], e[1]), oldName: teamName(e[0], D.seasons[e[0]].top),
              level: e[2] === 0};
    });
    return {si: row[0], gi: row[1], year: year, g: g, own: !!row[2], events: events,
            reach: events[events.length - 1].year - year};
  });
  var afterState = {shown: 8};
  function filteredAftershocks() {
    var form = $("rh-after-filters"), view = form.view.value, lands = form.lands.value;
    var rows = aftershocks.filter(function (a) {
      if (view === "multi" && a.events.length + (a.own ? 1 : 0) < 2) return false;
      if (view === "clear" && a.events[a.events.length - 1].level) return false;
      if (lands !== "all" && !a.events.some(function (e) { return e.year === +lands; })) return false;
      return true;
    });
    if (view === "close") rows.sort(function (a, b) { return a.g.margin - b.g.margin || b.reach - a.reach || a.year - b.year; });
    else rows.sort(function (a, b) { return b.reach - a.reach || a.g.margin - b.g.margin || a.year - b.year; });
    if (view === "best") {
      var kept = E.furthestPerSeason(rows, lands === "all" ? null : +lands);
      rows = rows.filter(function (a) { return kept.indexOf(a) !== -1; });
    }
    return rows;
  }
  function aftershockCard(a) {
    var item = el("li", "rh-card"), body = el("div"), kicker = el("p", "rh-kicker");
    add(kicker, el("span", null, a.year + " · Week " + a.g.week),
        el("span", "rh-tag surprise", a.reach === 1 ? "Lands the next season" : "Lands " + a.reach + " seasons later"),
        a.events[a.events.length - 1].level ? el("span", "rh-tag", "Dead heat") : null);
    var title = el("h3", null, scoreLine(a.g) + " ");
    add(title, el("span", null, siteNote(a.g)));
    var what = el("p", "rh-what");
    add(what, "Swap the score and ");
    a.events.forEach(function (e, i) {
      if (i) add(what, i === a.events.length - 1 ? " and " : ", ");
      add(what, el("strong", null, e.newName), " finishes #1 in " + e.year + " instead of ", el("strong", null, e.oldName));
    });
    add(what, a.own ? ". It changes " + a.year + "’s own #1 as well." : ". " + a.year + "’s own #1 stays put.");
    a.events.forEach(function (e) {
      if (e.level) add(what, " In " + e.year + " " + heatNote(e.newName, e.oldName, e.oldName).replace("The two", "the two"));
    });
    add(body, kicker, title, what);
    return add(item, el("div", "rh-place", "+" + a.reach), body,
               add(el("div", "rh-side"), labButton(a.si, a.gi, "Follow it in the lab", a.events[a.events.length - 1].si)));
  }
  function renderAftershocks() {
    var rows = filteredAftershocks(), list = clear($("rh-after"));
    rows.slice(0, afterState.shown).forEach(function (a) { list.appendChild(aftershockCard(a)); });
    $("rh-after-count").textContent = count(rows.length, "flip") + " listed out of " + aftershocks.length.toLocaleString("en-US") +
      " found. The number on each is how many seasons later it lands.";
    var more = $("rh-after-more"), left = rows.length - afterState.shown;
    more.hidden = left <= 0;
    more.textContent = "Show " + Math.min(left, 16) + " more";
  }
  function setupAftershocks() {
    var landing = {};
    aftershocks.forEach(function (a) {
      a.events.forEach(function (e) { landing[e.year] = (landing[e.year] || 0) + 1; });
    });
    var form = $("rh-after-filters");
    Object.keys(landing).sort().forEach(function (year) {
      var option = el("option", null, year + " (" + landing[year] + ")");
      option.value = year;
      form.lands.appendChild(option);
    });
    var busiest = Object.keys(landing).sort(function (a, b) { return landing[b] - landing[a]; })[0];
    var busy = seasonRows.filter(function (row) { return row.year === +busiest; })[0];
    $("rh-after-sub").textContent = aftershocks.length
      ? "Part of every CORS rating carries into the next season, so a flip can change #1 years later. We found " +
        count(aftershocks.length, "flip") + " that do, and " + landing[busiest].toLocaleString("en-US") + " of them land on " +
        busiest + (busy ? ", when " + busy.top + " led by just " + points(busy.lead) + "." : ".")
      : "CORS carries part of every rating into the next season, but no flip we followed changes a later season’s #1.";
    function changed() { afterState.shown = 8; renderAftershocks(); }
    form.addEventListener("input", changed);
    form.addEventListener("submit", function (event) { event.preventDefault(); });
    $("rh-after-more").addEventListener("click", function () { afterState.shown += 16; renderAftershocks(); });
    renderAftershocks();
  }

  /* ---------- the lab ---------- */

  var lab = {S: null, base: null, alt: null, scores: {}, picks: [], team: -1, order: "threat", shown: 40, rows: {}, job: 0,
             followTo: 0, forward: null};
  var FOLLOW = 3;

  function isSwap(game, score) { return score[0] === game.as && score[1] === game.hs; }
  function rewrittenLine(game, score) {
    if (score[0] === score[1]) return game.hn + " " + score[0] + ", " + game.an + " " + score[1];
    return score[0] > score[1] ? game.hn + " " + score[0] + ", " + game.an + " " + score[1]
                               : game.an + " " + score[1] + ", " + game.hn + " " + score[0];
  }
  function actualLine(game) { return rewrittenLine(game, [game.hs, game.as]); }
  function recordText(out, i) {
    return out.wins[i] + "-" + out.losses[i] + (out.ties[i] ? "-" + out.ties[i] : "");
  }
  function replayWith(scores) {
    var S = lab.S, first = Infinity;
    for (var key in scores) first = Math.min(first, S.games[key].week);
    if (first === Infinity) return lab.base;
    return E.replay(S, scores, {from: lab.base.snapshots[first], leaders: true});
  }
  function leadOf(out) { return Math.round((out.cors[out.order[0]] - out.cors[out.order[1]]) * 100); }

  function openSeason(si) {
    var S = season(si);
    lab.S = S;
    lab.base = E.replay(S, null, {snapshots: true, leaders: true});
    lab.alt = null; lab.scores = {}; lab.picks = []; lab.team = -1; lab.shown = 40; lab.job++;
    lab.forward = null; lab.pin = -1;
    var matches = 0;
    for (var i = 0; i < S.k; i++) if (Math.round(lab.base.cors[i] * 100) === S.raw.c[i]) matches++;
    lab.sound = matches === S.k;
    $("rh-season").value = String(si);
    var teamSelect = clear($("rh-team"));
    var all = el("option", null, "All teams");
    all.value = "-1";
    teamSelect.appendChild(all);
    S.names.map(function (name, position) { return {name: name, position: position}; })
      .sort(function (a, b) { return a.name < b.name ? -1 : 1; })
      .forEach(function (team) {
        var option = el("option", null, team.name + " (#" + lab.base.rank[team.position] + ")");
        option.value = String(team.position);
        teamSelect.appendChild(option);
      });
    var top = S.names[lab.base.order[0]];
    $("rh-season-note").textContent = S.final
      ? S.year + " final ranking: #1 " + top + ", " + points(leadOf(lab.base)) + " ahead of " + S.names[lab.base.order[1]] + "."
      : S.year + " is in progress. Data runs through Week " + S.maxWeek + ", before the bowls. " + top + " leads, and that is not a final #1.";
    $("rh-prev").disabled = si === 0;
    $("rh-next").disabled = si === D.seasons.length - 1;
    renderGames();
    renderResult();
  }

  function visibleGames() {
    var S = lab.S, f = S.raw.f, rows;
    if (lab.team >= 0) rows = S.games.filter(function (g) { return g.home === lab.team || g.away === lab.team; });
    else rows = S.games.filter(function (g) { return g.f >= 0; });
    var order = lab.order;
    rows.sort(function (a, b) {
      /* A game opened from a card or a link leads the list, so it is there to see and undo. */
      if ((a.i === lab.pin) !== (b.i === lab.pin)) return a.i === lab.pin ? -1 : 1;
      if ((a.f < 0) !== (b.f < 0)) return a.f < 0 ? 1 : -1;
      if (a.f >= 0 && order === "threat") return f[a.f * 3] - f[b.f * 3] || a.week - b.week || a.i - b.i;
      if (a.f >= 0 && order === "close") return Math.abs(a.hs - a.as) - Math.abs(b.hs - b.as) || a.week - b.week || a.i - b.i;
      return a.week - b.week || a.i - b.i;
    });
    return rows;
  }

  function renderGames() {
    var S = lab.S, f = S.raw.f, rows = visibleGames(), limit = lab.team >= 0 ? rows.length : lab.shown;
    var table = el("table"), head = el("tr"), body = el("tbody");
    [["Wk", "wk"], ["Result", ""], [S.final ? "#1’s lead if flipped" : "Leader’s margin if flipped", "lead"], ["", "act"]].forEach(function (column) {
      var th = el("th", column[1] || null, column[0]);
      th.scope = "col";
      if (!column[0]) add(th, el("span", "rh-sr", "Flip"));
      head.appendChild(th);
    });
    lab.rows = {};
    rows.slice(0, limit).forEach(function (g) {
      var tr = el("tr"), result = el("td");
      add(tr, el("td", "wk", "W" + g.week));
      if (g.hs === g.as) add(result, g.hn + " " + g.hs + ", " + g.an + " " + g.as);
      else {
        var homeWon = g.hs > g.as;
        add(result, el("strong", null, (homeWon ? g.hn : g.an) + " " + Math.max(g.hs, g.as)), ", " + (homeWon ? g.an : g.hn) + " " + Math.min(g.hs, g.as));
      }
      add(result, el("small", null, g.neutral ? "neutral site" : "at " + g.hn));
      tr.appendChild(result);
      if (g.f < 0) {
        tr.className = "off";
        var why = el("td", "off", g.hs === g.as ? "A tie has nothing to flip" : "Opponent is not FBS");
        why.colSpan = 2;
        tr.appendChild(why);
      } else {
        var lead = el("td", "lead"), newTop = f[g.f * 3 + 2];
        if (newTop >= 0) add(lead, el("span", "rh-swing", "New #1"), el("small", null, S.names[newTop] + (f[g.f * 3] === 0 ? ", dead heat" : "")));
        else add(lead, points(f[g.f * 3]));
        var cell = el("td", "act"), button = el("button", "rh-btn", "Flip");
        button.type = "button";
        button.addEventListener("click", function () { toggleFlip(g.i); });
        tr.appendChild(lead);
        tr.appendChild(add(cell, button));
        lab.rows[g.i] = {tr: tr, button: button, game: g};
      }
      body.appendChild(tr);
    });
    add(table, add(el("thead"), head), body);
    var box = clear($("rh-games"));
    box.appendChild(table);
    box.scrollTop = 0;
    var note = clear($("rh-games-note"));
    if (rows.length > limit) {
      var more = el("button", "rh-link", "Show all " + rows.length + " games");
      more.type = "button";
      more.addEventListener("click", function () { lab.shown = rows.length; renderGames(); });
      add(note, "Showing " + limit + " of " + rows.length + " decided FBS games. ", more);
    } else {
      add(note, lab.team >= 0 ? count(rows.length, "game") + " for " + S.names[lab.team] + "." : count(rows.length, "decided FBS game") + ".");
    }
    add(note, " The third column is where the real #1 would stand after that one flip. It finished " + points(leadOf(lab.base)) + " ahead.");
    syncRows();
  }

  function syncRows() {
    for (var key in lab.rows) {
      var row = lab.rows[key], on = lab.scores[key] !== undefined;
      row.tr.classList.toggle("flipped", on);
      row.button.textContent = on ? "Undo" : "Flip";
      row.button.setAttribute("aria-pressed", on ? "true" : "false");
      row.button.setAttribute("aria-label", (on ? "Undo the flip of " : "Flip ") + "Week " + row.game.week + ": " + actualLine(row.game));
    }
  }

  function setRewrite(picks, scores) {
    lab.picks = picks;
    lab.scores = scores;
    lab.job++;
    lab.alt = picks.length ? replayWith(scores) : null;
    syncRows();
    renderResult();
    writeHash();
  }
  function toggleFlip(gi) {
    var scores = {}, picks = lab.picks.filter(function (pick) { return pick !== gi; }), key;
    for (key in lab.scores) if (+key !== gi) scores[key] = lab.scores[key];
    if (picks.length === lab.picks.length) {
      var game = lab.S.games[gi];
      scores[gi] = [game.as, game.hs];
      picks.push(gi);
    }
    setRewrite(picks, scores);
    if (stacked() && picks.length) reveal($("rh-result"));
  }

  function rankCell(before, after) {
    var cell = el("td", "num"), move = before - after;
    add(cell, "#" + before + " → #" + after + " ");
    add(cell, el("span", move > 0 ? "rise" : move < 0 ? "fall" : "same", move > 0 ? "▲" + move : move < 0 ? "▼" + (-move) : "–"));
    return cell;
  }
  function deltaCell(hundredths) {
    return el("td", "num " + (hundredths > 0 ? "rise" : hundredths < 0 ? "fall" : "same"), signed(hundredths));
  }
  function header(labels, numericFrom) {
    var row = el("tr");
    labels.forEach(function (label, i) {
      var th = el("th", i >= numericFrom ? "num" : null, label);
      th.scope = "col";
      row.appendChild(th);
    });
    return add(el("thead"), row);
  }
  function scrollBox(table, label) {
    var box = el("div", "table-scroll");
    box.tabIndex = 0;
    box.setAttribute("role", "region");
    box.setAttribute("aria-label", label);
    return add(box, table);
  }

  function leaderSpans(leaders, names) {
    var spans = [];
    for (var w = 0; w < leaders.length; w++) {
      if (leaders[w] === undefined) continue;
      var last = spans[spans.length - 1];
      if (last && last.team === leaders[w]) last.to = w;
      else spans.push({team: leaders[w], from: w, to: w});
    }
    return spans.map(function (span) {
      return names[span.team] + " (" + (span.from === span.to ? "W" + span.from : "W" + span.from + "–" + span.to) + ")";
    }).join(" → ");
  }

  function renderResult() {
    var box = $("rh-result"), S = lab.S, base = lab.base, alt = lab.alt;
    var focusKey = document.activeElement && document.activeElement.getAttribute("data-key");
    clear(box);
    add(box, el("h3", null, "2. See what changes"));
    if (!lab.sound) add(box, el("p", "rh-warning", "This browser’s replay of " + S.year + " does not match the published ranking, so the results below may be off."));
    var verb = S.final ? "finishes #1" : "leads after Week " + S.maxWeek;
    if (!alt) {
      add(box, el("p", "rh-empty", "Press Flip on any game. Until then this is the real " + S.year + (S.final ? " final ranking." : " ranking through Week " + S.maxWeek + ".")));
      var plain = el("table"), plainBody = el("tbody");
      base.order.slice(0, 10).forEach(function (position) {
        var tr = el("tr"), th = el("th", null, S.names[position]);
        th.scope = "row";
        add(tr, el("td", "num", String(base.rank[position])), th, el("td", "num", recordText(base, position)), el("td", "num", base.cors[position].toFixed(2)));
        plainBody.appendChild(tr);
      });
      add(plain, header(["Rank", "Team", "Record", "CORS"], 2), plainBody);
      plain.querySelector("th").className = "num";
      add(box, scrollBox(plain, "Real ranking"));
      return;
    }
    var oldTop = base.order[0], newTop = alt.order[0], verdict = el("div", "rh-verdict");
    var second = alt.order[1], altLead = leadOf(alt);
    add(verdict, el("p", "rh-kicker", "Rewritten " + S.year + (S.final ? "" : " · in progress")));
    if (newTop !== oldTop) {
      add(verdict, el("h3", null, S.names[newTop] + " " + verb),
          el("p", null, S.names[oldTop] + " drops to #" + alt.rank[oldTop] + ". In the real season " + S.names[newTop] +
            " finished #" + base.rank[newTop] + ", " + points(Math.round((base.cors[oldTop] - base.cors[newTop]) * 100)) +
            " behind. " + (altLead === 0
              ? "Now it is level on rating with " + S.names[second] + " and listed first on the ranking’s tiebreak (" +
                tiebreak(alt, newTop, second) + ")."
              : "Now it is " + points(altLead) + " ahead of #2 " + S.names[second] + ".")));
    } else {
      add(verdict, el("h3", null, S.names[oldTop] + " still " + verb),
          el("p", null, "Its lead over #2 goes from " + points(leadOf(base)) + " (" + S.names[base.order[1]] + ") to " +
            points(altLead) + " (" + S.names[second] + ")." + (altLead === 0
              ? " The two are level on rating, and " + S.names[oldTop] + " stays first on the ranking’s tiebreak (" +
                tiebreak(alt, oldTop, second) + ")."
              : "")));
    }
    if (!S.final) add(verdict, el("p", "rh-note", "The season is unfinished, so nobody here is a final #1."));
    var echo = el("p", "rh-echo");
    echo.id = "rh-echo";
    echo.hidden = true;
    add(box, add(verdict, echo));

    var list = el("ul", "rh-rewrites"), involved = {};
    lab.picks.forEach(function (gi) {
      var game = S.games[gi], score = lab.scores[gi], item = el("li"), text = el("span");
      involved[game.home] = 1;
      involved[game.away] = 1;
      add(text, "W" + game.week + ": ", el("s", null, actualLine(game)), " → ", el("strong", null, rewrittenLine(game, score)));
      if (!isSwap(game, score)) add(text, " ", el("span", "rh-tag", "Custom score, not the swap"));
      var edit = el("span", "rh-score");
      [[game.hn, 0], [game.an, 1]].forEach(function (side) {
        var input = el("input");
        input.type = "number"; input.min = "0"; input.max = "300"; input.step = "1"; input.inputMode = "numeric";
        input.value = String(score[side[1]]);
        input.setAttribute("aria-label", side[0] + " score");
        input.setAttribute("data-key", gi + ":" + side[1]);
        input.addEventListener("change", function () {
          var value = Math.max(0, Math.min(300, Math.round(+input.value || 0)));
          var scores = {}, key;
          for (key in lab.scores) scores[key] = lab.scores[key].slice();
          scores[gi][side[1]] = value;
          setRewrite(lab.picks.slice(), scores);
        });
        add(edit, el("span", null, side[0]), input);
      });
      var undo = el("button", "rh-btn quiet", "Undo");
      undo.type = "button";
      undo.setAttribute("aria-label", "Undo the rewrite of " + actualLine(game));
      undo.addEventListener("click", function () { toggleFlip(gi); });
      add(list, add(item, text, edit, undo));
    });
    add(box, el("h3", null, lab.picks.length === 1 ? "Your rewrite" : "Your rewrite: " + lab.picks.length + " games"), list);
    var tools = el("p");
    if (lab.picks.length > 1) {
      var reset = el("button", "rh-btn quiet", "Undo all");
      reset.type = "button";
      reset.addEventListener("click", function () { setRewrite([], {}); });
      add(tools, reset);
    }
    add(box, tools, el("p", "rh-note", "Flip swaps the two scores. Edit a score to try any other result, such as a one-point loss. " +
      "The page address now links to this rewrite."));
    var takes = el("p", "rh-note");
    takes.id = "rh-takes";
    add(box, takes);

    var teams = el("table"), teamsBody = el("tbody");
    Object.keys(involved).map(Number).sort(function (a, b) { return base.rank[a] - base.rank[b]; }).forEach(function (position) {
      var tr = el("tr"), th = el("th", null, S.names[position]);
      th.scope = "row";
      var change = Math.round((alt.cors[position] - base.cors[position]) * 100);
      add(tr, th, rankCell(base.rank[position], alt.rank[position]),
          el("td", "num", base.cors[position].toFixed(2) + " → " + alt.cors[position].toFixed(2)), deltaCell(change),
          el("td", "num", recordText(base, position) + " → " + recordText(alt, position)));
      teamsBody.appendChild(tr);
    });
    add(teams, header(["Team", "Rank", "CORS", "Change", "Record"], 1), teamsBody);
    add(box, el("h3", null, lab.picks.length === 1 ? "The two teams" : "The teams in those games"), scrollBox(teams, "Teams in the rewritten games"));

    var movers = [], moved = 0, shifted = 0;
    for (var i = 0; i < S.k; i++) {
      if (involved[i]) continue;
      var rankMove = base.rank[i] - alt.rank[i], ratingMove = Math.round((alt.cors[i] - base.cors[i]) * 100);
      if (rankMove) moved++;
      if (ratingMove) shifted++;
      if (rankMove || ratingMove) movers.push({position: i, rank: rankMove, rating: ratingMove});
    }
    movers.sort(function (a, b) {
      return Math.abs(b.rank) - Math.abs(a.rank) || Math.abs(b.rating) - Math.abs(a.rating) || base.rank[a.position] - base.rank[b.position];
    });
    add(box, el("h3", null, "Teams that were not playing"));
    var others = S.k - Object.keys(involved).length;
    add(box, el("p", "rh-note", moved
      ? count(moved, "other team") + " out of " + others + " changed rank, and " + shifted + " changed rating, without playing a different game."
      : shifted ? "No other team changed rank. " + count(shifted, "rating") + " moved slightly." : "No other team moved at all."));
    if (movers.length) {
      var moverTable = function (rows) {
        var table = el("table"), body = el("tbody");
        rows.forEach(function (m) {
          var tr = el("tr"), th = el("th", null, S.names[m.position]);
          th.scope = "row";
          add(tr, th, rankCell(base.rank[m.position], alt.rank[m.position]), deltaCell(m.rating));
          body.appendChild(tr);
        });
        return add(table, header(["Team", "Rank", "CORS change"], 1), body);
      };
      add(box, scrollBox(moverTable(movers.slice(0, 8)), "Biggest moves among teams that were not playing"));
      if (movers.length > 8) {
        var allMovers = el("details");
        add(allMovers, el("summary", null, "All " + movers.length + " teams that moved"));
        allMovers.addEventListener("toggle", function () {
          if (allMovers.open && allMovers.children.length === 1) add(allMovers, scrollBox(moverTable(movers), "Every team that moved without playing"));
        });
        add(box, allMovers);
      }
    }

    var rankTable = function (limit) {
      var table = el("table"), body = el("tbody");
      alt.order.slice(0, limit).forEach(function (position) {
        var tr = el("tr"), th = el("th", null, S.names[position]);
        th.scope = "row";
        if (involved[position]) tr.className = "playing";
        var move = base.rank[position] - alt.rank[position];
        add(tr, el("td", "num", String(alt.rank[position])),
            el("td", "num " + (move > 0 ? "rise" : move < 0 ? "fall" : "same"), move > 0 ? "▲" + move : move < 0 ? "▼" + (-move) : "–"),
            th, el("td", "num", recordText(alt, position)), el("td", "num", alt.cors[position].toFixed(2)),
            deltaCell(Math.round((alt.cors[position] - base.cors[position]) * 100)));
        body.appendChild(tr);
      });
      add(table, header(["Rank", "Move", "Team", "Record", "CORS", "Change"], 3), body);
      table.querySelectorAll("thead th")[0].className = "num";
      table.querySelectorAll("thead th")[1].className = "num";
      return table;
    };
    add(box, el("h3", null, "The rewritten top 25"), scrollBox(rankTable(25), "Rewritten top 25"),
        el("p", "rh-note", "* played in a rewritten game."));
    if (S.k > 25) {
      var full = el("details");
      add(full, el("summary", null, "All " + S.k + " teams"));
      full.addEventListener("toggle", function () {
        if (full.open && full.children.length === 1) add(full, scrollBox(rankTable(S.k), "Rewritten ranking, every team"));
      });
      add(box, full);
    }

    var first = Infinity;
    lab.picks.forEach(function (gi) { first = Math.min(first, S.games[gi].week); });
    var altLeaders = base.leaders.slice(0, first).concat(alt.leaders.slice(first));
    var realText = leaderSpans(base.leaders, S.names), newText = leaderSpans(altLeaders, S.names);
    add(box, el("h3", null, "Who was #1, week by week"));
    if (realText === newText) add(box, el("p", "rh-note", "The same team leads after every week in both versions: " + realText + "."));
    else {
      var weekly = el("dl", "rh-nums");
      add(weekly, stat("Real season", realText), stat("Rewritten", newText));
      weekly.style.display = "block";
      add(box, weekly);
    }
    var forwardHead = el("h3", null, "Aftershocks: the seasons after " + S.year);
    forwardHead.id = "rh-forward-h";
    forwardHead.tabIndex = -1;
    add(box, forwardHead);
    var forward = el("div");
    forward.id = "rh-forward";
    add(box, forward);
    if (focusKey) {
      var again = box.querySelector('[data-key="' + focusKey + '"]');
      if (again) again.focus();
    }
    whatItTakes();
    startForward();
  }

  /* Follow the rewrite into later seasons. Each one starts from what the rewritten season before it hands on. */
  function leadOver(out, position) {
    var best = -Infinity;
    for (var i = 0; i < out.cors.length; i++) if (i !== position && out.cors[i] > best) best = out.cors[i];
    return Math.round((out.cors[position] - best) * 100);
  }
  function startForward() {
    var S = lab.S, last = D.seasons.length - 1;
    var state = {job: lab.job, book: E.ledger(), next: S.si + 1, rows: [], busy: false,
                 until: Math.min(last, Math.max(lab.followTo, S.si + FOLLOW))};
    lab.forward = state;
    lab.followTo = 0;
    E.record(state.book, S, lab.alt);
    renderForward();
    if (state.next <= state.until) stepForward(state);
  }
  function stepForward(state) {
    if (state.job !== lab.job || lab.forward !== state) return;
    state.busy = true;
    renderForward();
    var si = state.next;
    if (D.seasons[si].hash) {
      D.load(si).then(replayNext, function () {
        if (state.job !== lab.job || lab.forward !== state) return;
        D.failure(state.progress, "Could not load " + D.seasons[si].y + " for aftershocks.", function () {
          stepForward(state);
        });
      });
    } else setTimeout(replayNext, 20);
    function replayNext() {
      if (state.job !== lab.job || lab.forward !== state) return;
      var next = season(si), raw = next.raw;
      var out = E.replay(next, null, {state: E.stateFor(next, state.book)});
      E.record(state.book, next, out);
      var biggest = 0, who = -1;
      for (var i = 0; i < next.k; i++) {
        var change = Math.abs(Math.round(out.cors[i] * 100) - raw.c[i]);
        if (change > biggest) { biggest = change; who = i; }
      }
      state.rows.push({
        year: next.year, final: next.final, top: next.names[raw.top], newTop: next.names[out.order[0]],
        changed: out.order[0] !== raw.top, lead: raw.lead, newLead: leadOver(out, raw.top),
        biggest: biggest, who: who < 0 ? "" : next.names[who]
      });
      state.next = si + 1;
      state.busy = false;
      if (state.next <= state.until) stepForward(state);
      else {
        renderForward();
        if (state.refocus) {
          /* The button that was pressed has been redrawn, so hand the keyboard back to it or to the table. */
          var target = $("rh-forward").querySelector("button") || $("rh-forward").querySelector(".table-scroll");
          if (target) target.focus({preventScroll: true});
          state.refocus = false;
        }
      }
    }
  }
  function renderForward() {
    var box = $("rh-forward"), state = lab.forward, S = lab.S, last = D.seasons.length - 1;
    if (!box || !state) return;
    clear(box);
    if (S.si === last) {
      add(box, el("p", "rh-note", S.year + " is the latest season in the archive, so there is nothing after it to follow."));
      return;
    }
    add(box, el("p", "rh-note", "CORS carries part of every rating into the next season, so a rewrite does not stop in January. " +
      "Each season below is replayed from what your rewritten " + S.year + " hands on."));
    var hits = state.rows.filter(function (row) { return row.changed; });
    if (state.rows.length) {
      var table = el("table", "rh-wrap"), body = el("tbody"), quiet = [];
      var flush = function () {
        if (!quiet.length) return;
        var tr = el("tr", "gap"), cell = el("td", null, quiet.length === 1
          ? quiet[0].year + ": same #1"
          : quiet[0].year + "–" + quiet[quiet.length - 1].year + ": same #1 in all " + quiet.length + " seasons");
        cell.colSpan = 5;
        body.appendChild(add(tr, cell));
        quiet = [];
      };
      state.rows.forEach(function (row, i) {
        /* A long chain shows its start, its end and every season where #1 changes. */
        if (state.rows.length > 8 && i >= 3 && i < state.rows.length - 1 && !row.changed) { quiet.push(row); return; }
        flush();
        var tr = el("tr"), th = el("th", null, String(row.year)), now = el("td");
        th.scope = "row";
        if (!row.final) add(th, el("small", null, " in progress"));
        if (row.changed) {
          tr.className = "swing";
          add(now, el("strong", null, row.newTop), " ", el("span", "rh-swing", row.final ? "New #1" : "New leader"));
          if (row.newLead === 0) add(now, el("small", "rh-heat", "dead heat, on the tiebreak"));
        }
        else add(now, "Same");
        add(tr, th, el("td", null, row.top), now,
            el("td", "num", points(row.lead) + " → " + (row.newLead < 0 ? signed(row.newLead) : points(row.newLead))),
            el("td", "num", row.biggest ? points(row.biggest) : "0.00"));
        if (row.biggest) add(tr.lastChild, el("small", null, " " + row.who));
        body.appendChild(tr);
      });
      flush();
      add(table, header(["Season", "Real #1", "In your rewrite", "Real #1’s lead", "Biggest rating change"], 3), body);
      add(box, scrollBox(table, "Later seasons after this rewrite"));
      var done = state.rows[state.rows.length - 1];
      if (!state.busy) {
        add(box, el("p", "rh-note", hits.length
          ? "Your rewrite changes #1 in " + count(hits.length, "later season") + " of the " + state.rows.length + " followed."
          : done.biggest
            ? "No later #1 changes in the " + count(state.rows.length, "season") + " followed. By " + done.year + " the largest leftover is " + points(done.biggest) + " rating points."
            : "No later #1 changes, and by " + done.year + " no rating differs by even 0.01."));
      }
    }
    var echo = $("rh-echo");
    if (echo) {
      clear(echo);
      echo.hidden = state.busy || !hits.length;
      if (!echo.hidden) {
        add(echo, el("strong", null, "Aftershock. "), hits.slice(0, 3).map(function (row) {
          return row.newTop + (row.final ? " finishes #1 in " + row.year : " leads " + row.year + ", still in progress,") + " instead of " + row.top +
            (row.newLead === 0 ? " (a dead heat on rating, settled by the tiebreak)" : "");
        }).join("; ") + (hits.length > 3 ? "; and " + (hits.length - 3) + " more" : "") + ". ");
        var jump = el("button", "rh-link", "See the seasons after");
        jump.type = "button";
        jump.addEventListener("click", function () {
          reveal($("rh-forward-h"));
          $("rh-forward-h").focus({preventScroll: true});
        });
        add(echo, jump);
      }
    }
    if (state.busy) {
      state.progress = el("p", "rh-note", "Replaying " + D.seasons[state.next].y + "…");
      add(box, state.progress);
    } else if (state.next <= last) {
      var more = el("button", "rh-btn quiet", "Follow " + Math.min(5, last - state.next + 1) + " more " + (last - state.next ? "seasons" : "season"));
      more.type = "button";
      more.addEventListener("click", function () {
        state.until = Math.min(last, state.next + 4);
        state.refocus = true;
        writeHash();
        stepForward(state);
      });
      add(box, add(el("p"), more));
    } else add(box, el("p", "rh-note", "That is every season in the archive."));
  }

  /* How small a change in the one rewritten game still changes #1: the loser gets a point at a time. */
  function whatItTakes() {
    var target = $("rh-takes");
    if (!target || lab.picks.length !== 1) return;
    var S = lab.S, gi = lab.picks[0], game = S.games[gi], job = lab.job;
    if (game.hs === game.as) return;
    /* The scan starts from the real score, never the visitor's edit. A new season gets a fresh baseline. */
    var tips = lab.base.tips || (lab.base.tips = {});
    var key = JSON.stringify([gi, game.hs, game.as, E.DEFAULTS]);
    if (tips[key]) {
      target.textContent = tips[key];
      return;
    }
    var homeWon = game.hs > game.as, margin = Math.abs(game.hs - game.as), limit = margin + 60, change = 1;
    var winner = homeWon ? game.hn : game.an, loser = homeWon ? game.an : game.hn, oldTop = lab.base.order[0];
    target.textContent = "Checking how little it would take…";
    function step() {
      if (job !== lab.job) return;
      /* Give input a turn after a slow replay instead of running six in a row. */
      var until = performance.now() + 12;
      do {
        var scores = {};
        scores[gi] = homeWon ? [game.hs, game.as + change] : [game.hs + change, game.as];
        var trial = replayWith(scores);
        if (trial.order[0] !== oldTop) {
          var how = change < margin ? winner + " winning by " + (margin - change) + " instead of " + margin
            : change === margin ? "a tie" : loser + " winning by " + (change - margin);
          target.textContent = tips[key] = "How little would it take? #1 first changes with " + how + ". That is a swing of " +
            count(change, "point") + ", and it puts " + S.names[trial.order[0]] + " first" +
            (leadOf(trial) === 0 ? " on the tiebreak" : "") + ".";
          return;
        }
        change++;
      } while (change <= limit && performance.now() < until);
      if (change > limit) {
        target.textContent = tips[key] = "How little would it take? Nothing up to a 60-point " + loser + " win changes #1 on its own.";
        return;
      }
      if (window.scheduler && window.scheduler.postTask) window.scheduler.postTask(step, {priority: "background"});
      else setTimeout(step, 0);
    }
    setTimeout(step, 30);
  }

  /* Keep the path picker independent of lab edits until the reader loads a result. */
  function setupPath() {
    var year = $("rh-path-season"), team = $("rh-path-team"), mode = $("rh-path-mode");
    var go = $("rh-path-go"), cancel = $("rh-path-cancel"), status = $("rh-path-status");
    var box = $("rh-path-result"), initial = lab.S.si, current, controller, request = 0;
    if (!window.ShortestPath) {
      go.disabled = true;
      status.textContent = "The path finder could not load. Refresh the page to try again.";
      return;
    }
    function clearSearch() {
      if (controller) controller.abort();
      controller = null;
      cancel.hidden = true;
      go.disabled = !current;
      clear(box);
      clear(status);
      $("rh-path-rule").textContent = (mode.value === "any"
        ? "All decided FBS games, regardless of margin."
        : "Decided FBS games with a final margin of 14 points or fewer.") +
        " Among paths of equal length, we favor one-score games and smaller swings.";
    }
    async function pickSeason() {
      var si = +year.value, token = ++request;
      current = null;
      clearSearch();
      clear(team);
      team.disabled = mode.disabled = true;
      if (D.seasons[si].hash) {
        status.textContent = "Loading " + D.seasons[si].y + "…";
        try {
          await D.load(si);
        } catch (error) {
          if (token !== request) return;
          clear(status);
          D.failure(box.appendChild(el("p")), "Could not load " + D.seasons[si].y + ".", pickSeason);
          return;
        }
        if (token !== request) return;
      }
      current = season(si);
      var base = lab.S.si === si ? lab.base : E.replay(current);
      base.order.forEach(function (position, i) {
        team.add(new Option("#" + (i + 1) + " " + current.names[position], position));
      });
      team.value = String(base.order[1] ?? base.order[0]);
      team.disabled = mode.disabled = go.disabled = false;
      clear(status);
    }
    async function find(event) {
      event.preventDefault();
      if (go.disabled) return;
      clearSearch();
      var S = current, target = +team.value, nextUpdate = 0, lastDepth = 0;
      controller = new AbortController();
      var signal = controller.signal;
      go.disabled = true;
      cancel.hidden = false;
      try {
        var result = await window.ShortestPath.search(S, target, {
          maxMargin: mode.value === "any" ? null : 14,
          signal: signal,
          onProgress: function (stats) {
            if (stats.depth === lastDepth && performance.now() < nextUpdate) return;
            lastDepth = stats.depth;
            nextUpdate = performance.now() + 250;
            status.textContent = "Trying " + count(stats.depth, "flip") + " · " +
              count(stats.replays, "replay") + " checked · " + count(stats.eligible, "eligible game");
          }
        });
        if (signal.aborted) return;
        controller = null;
        clearSearch();
        showPath(box, S, result);
      } catch (error) {
        if (signal.aborted) return;
        clearSearch();
        status.textContent = "Could not verify this search. Try again or pick another season.";
      }
    }
    Array.from($("rh-season").options).forEach(function (opt) { year.add(opt.cloneNode(true)); });
    year.addEventListener("change", pickSeason);
    team.addEventListener("change", clearSearch);
    mode.addEventListener("change", clearSearch);
    $("rh-path-controls").addEventListener("submit", find);
    cancel.addEventListener("click", function () {
      clearSearch();
      status.textContent = "Search cancelled.";
      go.focus({preventScroll: true});
    });
    function reset() {
      year.value = String(initial);
      mode.value = "plausible";
      pickSeason();
    }
    $("rh-path-reset").addEventListener("click", reset);
    reset();
  }

  function showPath(box, S, result) {
    var stats = result.stats, plausible = stats.maxMargin !== null;
    var title = S.year + " " + S.names[result.target] + (S.final ? "" : " through Week " + S.maxWeek);
    var panel = el("div", "rh-verdict");
    var label = result.exact ? "Proven shortest" : "Heuristic path";
    if (result.status === "no_path") label = result.exact ? "All combinations checked" : "Limited search";
    var kicker = add(el("p", "rh-kicker"), el("span", "rh-tag surprise", label),
      plausible ? "Plausible flips · 14 points or fewer" : "Any FBS flip");
    add(box, add(panel, kicker, el("h3", null, title)));
    if (result.status === "no_path") {
      var message = result.exact
        ? "No path to #1 exists with up to " + count(stats.maxFlips, "flip") + " under this rule."
        : "No path to #1 found. We checked every single flip, but only some combinations.";
      add(panel, el("p", null, message + (plausible ? " Try Any FBS flip." : "")));
    } else if (result.status === "already_first") {
      add(panel, el("p", null, "Already #1 — 0 flips needed."));
    } else {
      var before = result.before, after = result.after;
      var detail = "";
      if (!result.exact) detail = " We checked a limited set of combinations. A shorter path may exist.";
      else if (stats.exhaustiveDepth < result.flips.length) detail = " Other paths this short may have closer games.";
      add(panel, el("p", null, "Verified at #1 with " + count(result.flips.length, "flip") + "." + detail));
      add(panel, add(el("dl", "rh-nums"),
        stat("Rank", "#" + before.rank + " → #1"),
        stat("CORS", before.rating.toFixed(2) + " → " + after.rating.toFixed(2)),
        stat("Lead over best rival", signed(Math.round(before.lead * 100)) + " → " + signed(Math.round(after.lead * 100)),
          after.lead === 0 ? "First on the tiebreak" : "")));
      var list = el("ol", "rh-path-games");
      result.flips.forEach(function (flip) {
        var game = S.games[flip.i];
        add(list, add(el("li"), el("span", "rh-note", "Week " + flip.week + " · " + flip.margin +
          "-point margin · " + flip.swing + "-point swing"),
          el("span", null, rewrittenLine(game, flip.actual) + " → "),
          el("strong", null, rewrittenLine(game, flip.rewritten))));
      });
      var load = el("button", "rh-btn", "Load into lab");
      load.type = "button";
      load.addEventListener("click", function () {
        openInLab(S.si, result.flips.map(function (flip) { return flip.i; }), true);
      });
      add(box, list, load, el("span", "rh-note", " Replaces any edits in the lab."));
    }
    add(box, el("p", "rh-note", count(stats.replays, "replay") + " checked · " +
      count(stats.eligible, "eligible game") + " · Up to " + count(stats.maxFlips, "flip")));
  }

  function writeHash() {
    var hash = "#lab=" + lab.S.year + (lab.picks.length ? "." + lab.picks.map(function (gi) {
      var score = lab.scores[gi], game = lab.S.games[gi];
      return isSwap(game, score) ? gi : gi + "_" + score[0] + "_" + score[1];
    }).join(".") : "");
    /* A link can also say how far forward to follow the rewrite. */
    var reach = lab.forward && lab.picks.length ? lab.forward.until - lab.S.si : 0;
    if (reach > FOLLOW) hash += ".to" + D.seasons[lab.forward.until].y;
    if (history.replaceState) history.replaceState(null, "", hash);
  }
  function chooseSeason(si, ready) {
    if (D.choose) D.choose(si, lab.S.si, ready);
    else ready(); // A cached page with the original, complete archive.
  }
  function readHash(initial) {
    var match = /^#lab=(\d{4})((?:\.\d+(?:_\d+_\d+)?)*)(?:\.to(\d{4}))?$/.exec(location.hash);
    if (!match || yearIndex[match[1]] === undefined) return;
    var si = yearIndex[match[1]];
    if (D.seasons[si].hash) reveal($("lab"));
    chooseSeason(si, function () {
      applyHash(si, match);
      if (initial) setTimeout(function () { labTarget(lab.picks.length).scrollIntoView(); }, 0);
      else reveal(labTarget(lab.picks.length));
    });
  }
  function applyHash(si, match) {
    var S = season(si), picks = [], scores = {};
    match[2].split(".").forEach(function (part) {
      if (!part) return;
      var bits = part.split("_").map(Number), game = S.games[bits[0]];
      if (!game || game.f < 0 || scores[bits[0]]) return;
      scores[bits[0]] = bits.length === 3 ? [Math.min(bits[1], 300), Math.min(bits[2], 300)] : [game.as, game.hs];
      picks.push(bits[0]);
    });
    openSeason(si);
    if (picks.length) {
      if (match[3] && yearIndex[match[3]] > si) lab.followTo = yearIndex[match[3]];
      showGame(picks[0]);
      setRewrite(picks, scores);
    }
  }
  /* Narrow the list to one of the game's teams, so a rewritten game is there to see and undo. */
  function showGame(gi) {
    var game = lab.S.games[gi];
    lab.pin = gi;
    lab.team = game.home;
    $("rh-team").value = String(game.home);
    renderGames();
  }
  function openInLab(si, picks, scroll, followTo) {
    if (scroll && D.seasons[si].hash) reveal($("lab"));
    chooseSeason(si, function () { showInLab(si, picks, scroll, followTo); });
  }
  function showInLab(si, picks, scroll, followTo) {
    openSeason(si);
    lab.followTo = followTo || 0;
    if (picks.length) {
      var scores = {};
      picks.forEach(function (gi) { scores[gi] = [lab.S.games[gi].as, lab.S.games[gi].hs]; });
      showGame(picks[0]);
      setRewrite(picks, scores);
    } else writeHash();
    if (scroll) {
      var target = labTarget(picks.length), heading = target === $("lab") ? $("lab-h") : target;
      reveal(target);
      heading.setAttribute("tabindex", "-1");
      heading.focus({preventScroll: true});
    }
  }
  /* Where a rewrite opens: the lab when list and result sit side by side, else the result itself. */
  function labTarget(rewritten) { return rewritten && stacked() ? $("rh-result") : $("lab"); }

  function setupLab() {
    var select = $("rh-season");
    D.seasons.slice().reverse().forEach(function (raw) {
      var option = el("option", null, raw.y + (raw.fin ? "" : " (in progress)"));
      option.value = String(yearIndex[raw.y]);
      select.appendChild(option);
    });
    select.addEventListener("change", function () { openInLab(+select.value, []); });
    $("rh-prev").addEventListener("click", function () { if (+select.value > 0) openInLab(+select.value - 1, []); });
    $("rh-next").addEventListener("click", function () { if (+select.value < D.seasons.length - 1) openInLab(+select.value + 1, []); });
    $("rh-team").addEventListener("change", function () { lab.team = +$("rh-team").value; renderGames(); });
    $("rh-order").addEventListener("change", function () { lab.order = $("rh-order").value; renderGames(); });
    $("rh-lab-controls").addEventListener("submit", function (event) { event.preventDefault(); });
    window.addEventListener("hashchange", function () { readHash(false); });
    openSeason(deciders.length ? deciders[0].si : yearIndex[M.lastFinal]);
    readHash(true);
  }

  setupDeciders();
  setupLab();
  setupPath();
  renderSeasons();
  setupAftershocks();
})();
