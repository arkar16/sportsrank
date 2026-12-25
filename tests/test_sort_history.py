"""Exercise the published sorter through table headers and reordered DOM rows."""
from pathlib import Path
import shutil
import subprocess
import unittest


ASSET = Path(__file__).resolve().parents[1] / "cfb/assets/sort-history.js"
NODE = shutil.which("node")

HARNESS = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");
const source = fs.readFileSync(process.argv[1], "utf8");

class Element {
  constructor(...children) {
    this.children = children;
    this.attributes = new Map();
    this.classList = new Set();
    this.listeners = [];
  }
  get textContent() {
    return this.children.map(child => child instanceof Element ? child.textContent : child).join("");
  }
  set textContent(value) { this.children = [value]; }
  hasAttribute(name) { return this.attributes.has(name); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  setAttribute(name, value) { this.attributes.set(name, value); }
  removeAttribute(name) { this.attributes.delete(name); }
  replaceChildren(...children) { this.children = children; }
  append(child) { this.children.push(child); }
  addEventListener(type, handler) {
    assert.equal(type, "click");
    this.listeners.push(handler);
  }
  click() {
    for (const listener of this.listeners) listener();
  }
}
const link = label => new Element(label);
const el = (tag, attrs = {}, ...children) => {
  const node = new Element(...children);
  node.tagName = tag.toUpperCase();
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  return node;
};

function makeTable(fields, data, tableAttrs = {}) {
  const headers = fields.map(field => field instanceof Element ? field : new Element(field));
  const fieldNames = headers.map((header, index) => typeof fields[index] === "string"
    ? fields[index]
    : (header.getAttribute("data-sort-field") || header.textContent.trim()));
  const tableAttributes = new Map(Object.entries(tableAttrs));
  const row = (id, cells) => ({
    id, cells: cells.map(cell => cell instanceof Element ? cell : new Element(cell)),
  });
  const body = {
    rows: data.map(([id, ...cells]) => row(id, cells)),
    append(row) {
      this.rows.splice(this.rows.indexOf(row), 1);
      this.rows.push(row);
    },
  };
  return {
    headers,
    element: {
      tHead: { rows: [{ cells: headers }] },
      tBodies: [body],
      hasAttribute(name) { return tableAttributes.has(name); },
      getAttribute(name) { return tableAttributes.get(name) ?? null; },
      setAttribute(name, value) { tableAttributes.set(name, value); },
    },
    click(field) {
      const index = fieldNames.indexOf(field);
      assert.notEqual(index, -1, `Unknown field: ${field}`);
      headers[index].children[0].click();
    },
    order() { return body.rows.map(row => row.id).join(""); },
    sorts() {
      return Object.fromEntries(headers.flatMap((header, index) => {
        const direction = header.getAttribute("aria-sort");
        return direction ? [[fieldNames[index], direction]] : [];
      }));
    },
  };
}

function createElement(tag) {
  const node = new Element();
  node.tagName = (tag || "").toUpperCase();
  return node;
}

function setup(fields, data) {
  const table = makeTable(fields, data);
  const document = { querySelector: () => table.element, createElement };
  vm.runInNewContext(source, { document });
  return table;
}

function setupSortable(tables) {
  const document = {
    querySelectorAll(selector) {
      assert.equal(selector, "main table[data-sortable]");
      return tables.map(table => table.element);
    },
    createElement,
  };
  vm.runInNewContext(source, { document });
  return document;
}

function checkSort(table, field, first, forward, reverse) {
  table.click(field);
  assert.deepEqual(table.sorts(), { [field]: first });
  assert.equal(table.order(), forward);
  table.click(field);
  assert.deepEqual(table.sorts(), { [field]: first === "ascending" ? "descending" : "ascending" });
  assert.equal(table.order(), reverse);
}

const fields = ["Season", "As of", "National rank", "CORS rating", "Best rank", "Record", "Conference"];
for (const years of [
  ["2026", "2024", "2000", "1999", "1897", "1896"],
  ["2026–27", "2025–26", "1999–00", "1980–81", "1979–80", "1978–79"],
]) {
  test("team history with " + years[0] + " season labels", () => {
    const table = setup(fields, [
      ["a", link(years[0]), "Through Week 12", "12", "-16.59", "10", "14-1", link("Big Ten")],
      ["b", link(years[1]), "Final", "2", "0", "1", "14-0", link("ACC")],
      ["c", link(years[2]), "Through Week 4", "10", "8.25", "2", "11-2", link("big ten")],
      ["d", link(years[3]), "Through Week 0", "1", "-2.5", "1", "11-0", "—"],
      ["e", link(years[4]), "Preseason", "—", "—", "9", "0-0", link("SEC")],
      ["f", link(years[5]), "—", "", "", "", "—", ""],
    ]);
    assert.equal(table.order(), "abcdef");
    assert.deepEqual(table.sorts(), { Season: "descending" });
    checkSort(table, "Season", "ascending", "fedcba", "abcdef");
    checkSort(table, "As of", "ascending", "edcabf", "bacdef");
    checkSort(table, "National rank", "ascending", "dbcaef", "acbdef");
    checkSort(table, "CORS rating", "descending", "cbdaef", "adbcef");
    checkSort(table, "Best rank", "ascending", "bdceaf", "aecbdf");
    checkSort(table, "Record", "descending", "badcef", "ecdabf");
    checkSort(table, "Conference", "ascending", "bacedf", "eacbdf");
    checkSort(table, "Season", "descending", "abcdef", "fedcba");
  });
}

test("checkpoint labels with different casing and ties keep the archive order", () => {
  const table = setup(["As of"], [
    ["a", "Final"], ["b", "week 4"], ["c", "Unknown"], ["d", "THROUGH WEEK 4"], ["e", "final"], ["f", ""],
  ]);
  checkSort(table, "As of", "ascending", "bdaecf", "aebdcf");
});

test("records compare wins, fewer losses, then ties", () => {
  const table = setup(["Record"], [
    ["a", "14-1"], ["b", "11-0"], ["c", "8-4-0"], ["d", "14-0"], ["e", "11-2"],
    ["f", "8-4-1"], ["g", "35–3"], ["h", "0-0"], ["i", "—"], ["j", "0-12"],
    ["k", "0-1"], ["l", "10-2"], ["m", "10-0"], ["n", "8-4"], ["o", ""],
  ]);
  checkSort(table, "Record", "descending", "gdabemlfcnhkjio", "jkhcnflmebadgio");
});

test("football honors preserve ascending archive order for ties", () => {
  const table = setup(["year", "school", "conference", "record", "win_pct", "cors", "kind"], [
    ["a", "1897", link("Zeta"), link("West"), "8-0", "1", "3.25", "National champion"],
    ["b", "1898", link("alpha"), link("East"), "6-0", "1", "11.5", "National champion"],
    ["c", "1898", link("Alpha"), link("east"), "6-2", "0.75", "-3", "Worst team"],
    ["d", "1900", "—", "", "—", "0", "0", ""],
    ["e", "—", link("Beta"), link("South"), "0-8", "—", "—", "Worst team"],
  ]);
  assert.deepEqual(table.sorts(), { year: "ascending" });
  assert.equal(table.order(), "abcde");
  checkSort(table, "year", "descending", "dbcae", "abcde");
  checkSort(table, "school", "ascending", "bcead", "aebcd");
  checkSort(table, "conference", "ascending", "bcead", "aebcd");
  checkSort(table, "record", "descending", "abced", "ecbad");
  checkSort(table, "win_pct", "descending", "abcde", "dcabe");
  checkSort(table, "cors", "descending", "badce", "cdabe");
  checkSort(table, "kind", "ascending", "abced", "ceabd");
});

test("basketball champions and finishers use their published column labels", () => {
  const table = setup(["Season", "Team", "Final rank", "Record", "Win rate", "Conference", "CORS rating"], [
    ["a", "2021–22", link("Zeta"), "13", "0-7", "0", "West", "-9.4"],
    ["b", "2020–21", link("Alpha"), "9", "2-7", "0.22", "East", "-3"],
    ["c", "2019–20", link("Beta"), "11", "5-1", "0.83", "South", "3.6"],
  ]);
  checkSort(table, "Team", "ascending", "bca", "acb");
  checkSort(table, "Final rank", "ascending", "bca", "acb");
  checkSort(table, "Win rate", "descending", "cba", "abc");
});

test("tournament honors compare both scores at face value, including overtime", () => {
  const table = setup(["Season", "Tournament champion", "Runner-up", "Final score"], [
    ["a", "2023–24", link("Zeta"), link("East"), "75-68 (OT)"],
    ["b", "2022–23", link("Alpha"), link("West"), "75–64"],
    ["c", "2021–22", link("Beta"), link("South"), "80-79 (3OT)"],
    ["d", "2019–20", "Tournament canceled", "—", "—"],
    ["e", "2018–19", link("Beta"), link("south"), "75-68"],
  ]);
  checkSort(table, "Tournament champion", "ascending", "bceda", "adceb");
  checkSort(table, "Runner-up", "ascending", "acebd", "bcead");
  checkSort(table, "Final score", "descending", "caebd", "baecd");
});

test("win percent and win fraction labels start high to low", () => {
  checkSort(setup(["Win %"], [["a", "0.25"], ["b", "—"], ["c", "1"]]),
    "Win %", "descending", "cab", "acb");
  checkSort(setup(["Win fraction"], [["a", "0.50"], ["b", "—"], ["c", "0.95"]]),
    "Win fraction", "descending", "cab", "acb");
});

test("conference standings and opponent records sort independently", () => {
  const bestWin = (text, delta) => {
    const cell = new Element(text);
    cell.setAttribute("data-sort-value", delta);
    return cell;
  };
  const standings = makeTable(["National rank", "Conf", "Proj conf", "Best win (Δ CORS)"], [
    ["a", "#12", "10–2", "10.4–2.6", bestWin("W 80–60", "2.5")],
    ["b", "#2", "10–1", "9.6–1.4", bestWin("W 68–65", "5.0")],
    ["c", "—", "—", "—", "—"],
  ]);
  const opponents = makeTable(["Record", "Win %", "Avg margin"], [
    ["a", "10–2", "83.3%", "+10.0"], ["b", "10–1", "90.9%", "-2.0"], ["c", "—", "—", "—"],
  ]);
  const document = {
    querySelectorAll(selector) {
      assert.equal(selector, "main table[data-sortable]");
      return [standings.element, opponents.element];
    },
    createElement: () => new Element(),
  };
  vm.runInNewContext(source, { document });
  checkSort(standings, "National rank", "ascending", "bac", "abc");
  checkSort(standings, "Conf", "descending", "bac", "abc");
  checkSort(standings, "Proj conf", "descending", "bac", "abc");
  checkSort(standings, "Best win (Δ CORS)", "descending", "bac", "abc");
  assert.deepEqual(opponents.sorts(), {});
  checkSort(opponents, "Record", "descending", "bac", "abc");
  checkSort(opponents, "Win %", "descending", "bac", "abc");
  checkSort(opponents, "Avg margin", "descending", "abc", "bac");
  assert.deepEqual(standings.sorts(), { "Best win (Δ CORS)": "ascending" });
});

test("unordered, equal, or mid-null season keys have no initial indicator", () => {
  const unordered = setup(["Season"], [["a", "2026"], ["b", "2022"], ["c", "2025"]]);
  assert.deepEqual(unordered.sorts(), {});
  checkSort(unordered, "Season", "descending", "acb", "bca");

  const equal = setup(["Season"], [["a", "1999–00"], ["b", "—"], ["c", "1999–00"]]);
  assert.deepEqual(equal.sorts(), {});
  checkSort(equal, "Season", "descending", "acb", "acb");

  const midNull = setup(["Season"], [["a", "2026"], ["b", "—"], ["c", "2024"]]);
  assert.deepEqual(midNull.sorts(), {});
  checkSort(midNull, "Season", "descending", "acb", "cab");
});

test("empty and single-row tables initialize safely", () => {
  const empty = setup(["Season"], []);
  assert.deepEqual(empty.sorts(), {});
  assert.equal(empty.order(), "");

  const single = setup(["Season"], [["a", "2026"]]);
  assert.deepEqual(single.sorts(), {});
  checkSort(single, "Season", "descending", "a", "a");
});

test("weekly rankings table sorts typed fields, preserves rich headers, and respects initial Rank sort", () => {
  const rankHeader = el("th", { "aria-sort": "ascending" }, "Rank");
  const deltaCorsHeader = el(
    "th",
    {
      "data-sort-field": "delta cors",
      "aria-label": "Change in CORS rating versus Week 10",
    },
    el("abbr", { title: "Change in CORS rating" }, "Δ CORS"),
    el("small", {}, "vs Week 10"),
  );
  deltaCorsHeader.childNodes = [...deltaCorsHeader.children];
  const table = makeTable(
    [
      rankHeader,
      "Team",
      "Conference",
      "Rank change",
      deltaCorsHeader,
      "Record",
      "CORS rating",
      "Average margin",
      "Schedule strength",
    ],
    [
      ["a", "1", link("Zeta"), "West", "+2", "+1.50", "8-4", "+18.40", "+14.5", "+5.20"],
      ["b", "2", link("alpha"), "East", "−1", "−1.25", "7-0", "0.00", "−1.25", "−3.10"],
      ["c", "3", link("Beta"), "South", "—", "—", "10-2", "−2.10", "+0.00", "+1.00"],
    ],
    { "data-sortable": "rankings" },
  );
  setupSortable([table]);

  assert.equal(table.order(), "abc");
  assert.deepEqual(table.sorts(), { Rank: "ascending" });

  // Preserved <abbr> and <small> inside .sort-label and transferred aria-label onto <button>.
  const deltaBtn = deltaCorsHeader.children[0];
  assert.equal(deltaBtn.tagName, "BUTTON");
  assert.equal(deltaBtn.getAttribute("aria-label"), "Change in CORS rating versus Week 10");
  assert.equal(deltaCorsHeader.getAttribute("aria-label"), null);
  const sortLabel = deltaBtn.children[0];
  assert.equal(sortLabel.className, "sort-label");
  assert.equal(sortLabel.children.length, 2);
  assert.equal(sortLabel.children[0].tagName, "ABBR");
  assert.equal(sortLabel.children[0].getAttribute("title"), "Change in CORS rating");
  assert.equal(sortLabel.children[0].textContent, "Δ CORS");
  assert.equal(sortLabel.children[1].tagName, "SMALL");
  assert.equal(sortLabel.children[1].textContent, "vs Week 10");
  assert.equal(deltaBtn.children[1].className, "sort-indicator");
  assert.equal(deltaBtn.children[1].getAttribute("aria-hidden"), "true");

  // First click on Rank reverses initial ascending sort to descending.
  checkSort(table, "Rank", "descending", "cba", "abc");
  checkSort(table, "delta cors", "descending", "abc", "bac");
  checkSort(table, "Rank change", "descending", "abc", "bac");
  checkSort(table, "CORS rating", "descending", "abc", "cba");
  checkSort(table, "Record", "descending", "cab", "bac");
  checkSort(table, "Average margin", "descending", "acb", "bca");
  checkSort(table, "Schedule strength", "descending", "acb", "bca");
  checkSort(table, "Team", "ascending", "bca", "acb");
  checkSort(table, "Conference", "ascending", "bca", "acb");
});

test("legacy Rating change heading in rankings table defaults to descending", () => {
  const table = makeTable(
    ["Rank", "Team", "Rating change"],
    [
      ["a", "1", link("Alpha"), "−0.50"],
      ["b", "2", link("Beta"), "+2.25"],
      ["c", "3", link("Gamma"), "—"],
    ],
    { "data-sortable": "rankings" },
  );
  setupSortable([table]);
  checkSort(table, "Rating change", "descending", "bac", "abc");
});

test("numeric edge cases, explicit empty data-sort-value, missing markers, and stable ties", () => {
  const cellWithEmptyOverride = new Element("99.9");
  cellWithEmptyOverride.setAttribute("data-sort-value", "");
  const table = makeTable(
    ["Team", "CORS rating"],
    [
      ["a", link("Delta"), "-0.00"],
      ["b", link("Alpha"), "0.00"],
      ["c", link("Charlie"), "−1.25"],
      ["d", link("Echo"), "+1.50"],
      ["e", link("Bravo"), cellWithEmptyOverride],
      ["f", link("Foxtrot"), "—"],
      ["g", link("Golf"), "–"],
      ["h", link("Hotel"), "--"],
      ["i", link("India"), ""],
    ],
    { "data-sortable": "rankings" },
  );
  setupSortable([table]);

  // Sort by Team first to scramble row order before testing numeric tie stability.
  table.click("Team");
  assert.equal(table.order(), "becadfghi");

  // Missing values (e, f, g, h, i) must stay last in original published order in BOTH directions,
  // and equal keys (-0.00 in a, 0.00 in b) must always keep original published order (a before b).
  checkSort(table, "CORS rating", "descending", "dabcefghi", "cabdefghi");
});

test("weekly rankings Record sorts by wins first while conference Record sorts by win percentage", () => {
  const weekly = makeTable(
    ["Record"],
    [["a", "8-4"], ["b", "7-0"]],
    { "data-sortable": "rankings" },
  );
  const conference = makeTable(
    ["Record"],
    [["a", "8-4"], ["b", "7-0"]],
    { "data-sortable": "" },
  );
  setupSortable([weekly, conference]);

  checkSort(weekly, "Record", "descending", "ab", "ba");
  checkSort(conference, "Record", "descending", "ba", "ab");
});

test("homepage rankings table leaves data-unsortable headers untouched", () => {
  const lastGame = el("th", { "data-unsortable": "" }, "Last game");
  const nextGame = el("th", { "data-unsortable": "" }, "Next game");
  const home = makeTable(
    [
      el("th", { "aria-sort": "ascending" }, "Rank"),
      "Team",
      "Rank change",
      "Δ CORS",
      "Record",
      "CORS rating",
      "Schedule strength",
      lastGame,
      nextGame,
    ],
    [
      ["a", "1", link("Alpha"), "+1", "+2.00", "9-1", "+15.0", "+4.0", "W 28-14", "vs Beta"],
      ["b", "2", link("Beta"), "−1", "−1.00", "8-2", "+12.0", "+5.0", "L 14-28", "at Alpha"],
    ],
    { "data-sortable": "rankings" },
  );
  setupSortable([home]);

  for (let i = 0; i < 7; i++) {
    assert.equal(home.headers[i].scope, "col");
    assert.equal(home.headers[i].classList.has("sortable-column"), true);
    assert.equal(home.headers[i].children[0].tagName, "BUTTON");
  }
  for (const unsortable of [lastGame, nextGame]) {
    assert.equal(unsortable.classList.has("sortable-column"), false);
    assert.equal(unsortable.getAttribute("aria-sort"), null);
    assert.equal(unsortable.children.length, 1);
    assert.equal(typeof unsortable.children[0], "string");
  }
  checkSort(home, "Schedule strength", "descending", "ba", "ab");
});

test("duplicate initialization guard prevents double buttons or duplicate listeners", () => {
  const table = makeTable(
    ["Rank", "CORS rating"],
    [["a", "1", "+10.0"], ["b", "2", "+12.0"]],
    { "data-sortable": "rankings" },
  );
  const document = setupSortable([table]);
  assert.equal(table.element.getAttribute("data-sort-init"), "1");

  vm.runInNewContext(source, { document });
  assert.equal(table.headers[0].children.length, 1);
  assert.equal(table.headers[1].children.length, 1);
  assert.equal(table.headers[1].children[0].listeners.length, 1);

  checkSort(table, "CORS rating", "descending", "ba", "ab");
});

test("archived data-sr-field headers retain aria-label as button text", () => {
  const winPctHeader = el("th", { "data-sr-field": "", "aria-label": "Win rate" }, "win_pct");
  const table = setup(
    ["Season", winPctHeader],
    [
      ["a", "2020", "0.50"],
      ["b", "2021", "0.90"],
    ],
  );
  const button = winPctHeader.children[0];
  assert.equal(button.textContent, "Win rate");
  assert.equal(button.children[0], "Win rate");
  assert.equal(button.children[1].className, "sort-indicator");
  checkSort(table, "win_pct", "descending", "ba", "ab");
});

test("double tables sort Academic year and Status via data-sort-value and text fallback", () => {
  const cell = (text, sortVal) => {
    const node = new Element(text);
    if (sortVal !== undefined) node.setAttribute("data-sort-value", sortVal);
    return node;
  };
  const withAttrs = makeTable(
    ["Academic year", "Status", "Double score"],
    [
      ["a", cell("2026–27", "2026"), cell("Provisional", "0"), cell("+1.20", "1.20")],
      ["b", cell("2006–07", "2006"), cell("Final", "1"), cell("+2.10", "2.10")],
      ["c", cell("2025–26", "2025"), cell("Final", "1"), cell("+0.50", "0.50")],
    ],
    { "data-sortable": "rankings" },
  );
  const withoutAttrs = makeTable(
    ["Academic year", "Status"],
    [
      ["a", link("2026–27"), "Provisional"],
      ["b", link("2006–07"), "Final"],
      ["c", link("2025–26"), "Final"],
    ],
    { "data-sortable": "rankings" },
  );
  setupSortable([withAttrs, withoutAttrs]);
  checkSort(withAttrs, "Academic year", "descending", "acb", "bca");
  checkSort(withAttrs, "Status", "ascending", "abc", "bca");
  checkSort(withoutAttrs, "Academic year", "descending", "acb", "bca");
  checkSort(withoutAttrs, "Status", "ascending", "bca", "abc");
});

test("home-advantage era summaries sort decade labels and comma-grouped game counts", () => {
  const cell = (text, sortVal) => {
    const node = new Element(text);
    if (sortVal !== undefined) node.setAttribute("data-sort-value", sortVal);
    return node;
  };
  const withAttrs = makeTable(
    ["Era", "Home games", "Neutral games"],
    [
      ["a", cell("2020s (2020–2026)", "2020"), cell("24,500", "24500"), cell("1,450", "1450")],
      ["b", cell("1990s (1990–1999)", "1990"), cell("980", "980"), cell("90", "90")],
      ["c", cell("2010s (2010–2019)", "2010"), cell("42,315", "42315"), cell("2,100", "2100")],
    ],
    { "data-sortable": "rankings" },
  );
  const withoutAttrs = makeTable(
    ["Era", "Home games", "Neutral games"],
    [
      ["a", "2020s (2020–2026)", "24,500", "1,450"],
      ["b", "1990s (1990–1999)", "980", "90"],
      ["c", "2010s (2010–2019)", "42,315", "2,100"],
    ],
    { "data-sortable": "rankings" },
  );
  setupSortable([withAttrs, withoutAttrs]);
  checkSort(withAttrs, "Era", "descending", "acb", "bca");
  checkSort(withAttrs, "Home games", "ascending", "bac", "cab");
  checkSort(withAttrs, "Neutral games", "ascending", "bac", "cab");
  checkSort(withoutAttrs, "Era", "descending", "acb", "bca");
  checkSort(withoutAttrs, "Home games", "ascending", "bac", "cab");
  checkSort(withoutAttrs, "Neutral games", "ascending", "bac", "cab");
});
"""


class SortHistoryTests(unittest.TestCase):
    @unittest.skipUnless(NODE, "Node.js is required to exercise the browser script")
    def test_sort_history_dom_behavior(self):
        result = subprocess.run(
            [NODE, "-e", HARNESS, str(ASSET)], capture_output=True, text=True, check=False, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
