/* Draw the team card through the deployed scripts and inspect its crop-safe layout. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const library = fs.readFileSync(path.join(__dirname, "../website/cfb/assets/spread-card.js"), "utf8");
const script = fs.readFileSync(path.join(__dirname, "../website/cbb/assets/team-card.js"), "utf8");
const draws = [];
const ctx = {
  measureText(text) {
    return {width: parseInt(this.font.match(/\d+px/)[0]) * text.length * 0.55};
  },
  fillText(label, x, y, maxWidth) {
    const width = Math.min(maxWidth, this.measureText(label).width);
    const left = this.textAlign === "right" ? x - width : x;
    const height = parseInt(this.font.match(/\d+px/)[0]);
    draws.push({label, left, top: y - height / 2, right: left + width, bottom: y + height / 2});
  },
  drawImage(image, left, top, width, height) {
    draws.push({label: "mark", left, top, right: left + width, bottom: top + height});
  },
  fillRect() {},
};

const node = textContent => ({textContent});
function row(label, value) {
  return {querySelector: tag => node(tag === "dt" ? label : value)};
}

function page({mark = true, outlook = [], sheet = null, projected = null, meta = {}, record = "19–5",
               name = "Saint Mary's", rank = "#5", rating = "27.41"} = {}) {
  const image = mark ? {naturalWidth: 0, naturalHeight: 0, async decode() { this.naturalWidth = this.naturalHeight = 500; }} : null;
  const selectors = {
    "#team-link": {href: "https://sportsrank.top/cbb/teams/saint-marys/2027"},
    "h1 .team-title": {dataset: {program: name}, querySelector: () => image},
    ".season-snapshot .trend-rank > strong": node(rank),
    ".season-snapshot .trend-rating > strong": node(rating),
    ".season-snapshot .season-stats > div:last-child > strong": node(record),
    "#projected-season-record strong": projected === null ? null : node(projected),
  };
  for (const [name, content] of Object.entries(meta)) selectors['meta[name="sportsrank:' + name + '"]'] = {content};
  const all = {
    ".team-outlook dl > div": outlook.map(([label, value]) => row(label, value)),
    ".team-sheet-table thead th": sheet ? ["WAB", "D-I record", "Q1", "Q2", "Q3", "Q4"].map(node) : [],
    ".team-sheet-table tbody td": sheet ? sheet.map(node) : [],
  };
  return {querySelector: selector => selectors[selector] ?? null, querySelectorAll: selector => all[selector] ?? []};
}

async function draw(options) {
  draws.length = 0;
  const document = page(options);
  const canvas = {getContext: () => ctx, toBlob: (done, type) => done({type})};
  const download = {click() { this.clicked = true; }, remove() {}};
  const save = {hidden: true, addEventListener(event, handler) { this[event] = handler; }};
  const controls = {"#save-card": save, "#share-status": {}};
  const query = document.querySelector;
  document.querySelector = key => controls[key] || query(key);
  document.createElement = tag => tag === "canvas" ? canvas : download;
  document.body = {append() {}};
  const context = vm.createContext({
    document, navigator: {}, HTMLCanvasElement: {prototype: canvas},
    URL: {createObjectURL(blob) { assert.equal(blob.type, "image/png"); return "blob:card"; }}, setTimeout() {},
  });
  vm.runInContext(library, context);
  vm.runInContext(script, context);
  assert.equal(save.hidden, false);
  await save.click();
  assert.equal(download.clicked, true);
  assert.equal(download.download, "saint-marys-2027.png");
  assert.deepEqual([canvas.width, canvas.height], [960, 540]);
  // Every label sits inside the 3:2 and 1.91:1 center crops of the 960 by 540 image.
  for (const aspect of [808 / 454, 3 / 2, 1.91]) {
    const cropX = Math.max(0, (960 - 540 * aspect) / 2);
    const cropY = Math.max(0, (540 - 960 / aspect) / 2);
    for (const {label, left, top, right, bottom} of draws) {
      assert.ok(left >= cropX && right <= 960 - cropX && top >= cropY && bottom <= 540 - cropY, label + " is cropped");
    }
  }
  return draws.map(item => item.label);
}

const meta = {"season": "2026–27", "conference": "West Coast", "as-of": "Live ranking · Dec 12, 2026"};

(async () => {
  // A full snapshot: every available fact, and nothing overlaps its neighbor.
  const full = await draw({
    meta, projected: "26.8–5.2", sheet: ["+3.21", "19–5", "4–3", "6–1", "5–1", "4–0"],
    outlook: [["West Coast projection", "#1 · 15.2–2.8"], ["Conference No. 1 seed", "61%"],
              ["Projected NCAA field", "In"], ["Seed", "6 South"], ["National title", "1.2%"]],
  });
  assert.deepEqual(full, [
    "sportsrank.top", "MBB · Live ranking · Dec 12, 2026", "mark", "Saint Mary's", "2026–27 · West Coast",
    "CORS rank", "#5", "CORS rating", "27.41", "Record", "19–5",
    "NCAA projection · In · Seed 6 South", "Projected 26.8–5.2 · WAB +3.21 · Q1 4–3",
  ]);
  const box = label => draws.find(item => item.label === label);
  assert.ok(box("mark").right < box("Saint Mary's").left, "mark and name overlap");
  assert.ok(box("#5").right < box("27.41").left && box("27.41").right < box("19–5").left, "stats overlap");
  assert.ok(box("MBB · Live ranking · Dec 12, 2026").left > box("sportsrank.top").right, "header overlap");

  // A team outside the projected field keeps its status and has no seed.
  const out = await draw({meta, outlook: [["Projected NCAA field", "First four out"]], sheet: ["-0.40", "15–9", "1–6", "3–2", "5–1", "6–0"]});
  assert.ok(out.includes("NCAA projection · First four out"));
  assert.ok(out.includes("WAB -0.40 · Q1 1–6"));

  // Optional facts never appear when the page lacks them, and the name takes the mark's place.
  const bare = await draw({mark: false, projected: "—", record: "—", meta: {"season": "2026–27", "as-of": "Week 3 ranking"}});
  assert.deepEqual(bare, [
    "sportsrank.top", "MBB · Week 3 ranking", "Saint Mary's", "2026–27",
    "CORS rank", "#5", "CORS rating", "27.41", "Men’s college basketball",
  ]);
  assert.equal(box("Saint Mary's").left, 80);

  // Projected record alone leads the band.
  const projectedOnly = await draw({meta, projected: "20.1–11.9"});
  assert.deepEqual(projectedOnly.slice(-1), ["Projected 20.1–11.9"]);

  const long = await draw({meta, name: "Mississippi Valley State", rating: "-19.22", rank: "#363", record: "0–9"});
  for (const label of ["Mississippi Valley State", "-19.22", "#363", "0–9"]) assert.ok(long.includes(label));

  // The ordinary team link still works if the shared library could not load.
  vm.runInNewContext(script, {document: page()});
  vm.runInNewContext(script, {SportsRankCard: {}, document: {querySelector: () => null}});
})().catch(error => { console.error(error); process.exitCode = 1; });
