/* Drive Save image and inspect the marks and labels inside a center-cropped attachment. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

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
    draws.push({label: image.alt, left, top, right: left + width, bottom: top + height});
  },
  fillRect() {},
};

function team(name, rank, record, score, impact) {
  const cells = {
    ".school": {textContent: name}, ".rank": {textContent: rank}, td: {textContent: record},
    ".pregame": {textContent: "Pregame " + rank + " · " + record},
    ".score": {textContent: score}, ".impact": {textContent: impact},
    img: {alt: name + " logo", naturalWidth: 500, naturalHeight: 500, decode: async () => {}},
  };
  return {querySelector: selector => cells[selector]};
}

async function checkDownload(bev, grade = null, pathname = "/cfb/picks/2026/week-13/auburn-at-alabama",
                             final = false, withImpact = false) {
  draws.length = 0;
  const canvas = {getContext: () => ctx, toBlob: (done, type) => done({type})};
  const save = {addEventListener: (event, handler) => { save[event] = handler; }};
  const share = {hidden: true, addEventListener: (event, handler) => { share[event] = handler; }};
  const download = {click() { this.clicked = true; }, remove() {}};
  const selectors = {
    'meta[name="sportsrank:bev"]': bev === null ? null : {content: bev},
    'meta[name="sportsrank:bev-grade"]': grade === null ? null : {content: grade},
    "#game-link": {}, "#save-card": save, "#share-status": {}, "#share-card": share,
    ".edition": {textContent: "CFB · 2026 · Week 13"},
    ".pick strong": {textContent: "Alabama by 17.75 · 89% to win", dataset: {}},
    ".game-details": {textContent: "Conference (SEC) · @ Alabama"},
  };
  if (final) {
    selectors['meta[name="sportsrank:aev"]'] = {content: "0.0"};
    selectors['meta[name="sportsrank:aev-grade"]'] = {content: "F"};
    selectors[".edition"].dataset = {imageEdition: "CFB · 2026 · Week 13 · Neutral site · Final"};
    selectors[".estimate-label"] = {textContent: "Pregame CORS estimate"};
    selectors[".outcome"] = {textContent: "Auburn won by 8, 25.75 points better than expected."};
    if (withImpact) selectors[".impact-label"] = {textContent: "Live CORS impact"};
  }
  const rows = [team("Auburn", "#29", "7-4 (4-4)", "108", "+1.25"), team("Alabama", "#3", "9-2 (6-2)", "100", "-0.87")];
  const document = {
    querySelector: selector => selectors[selector],
    querySelectorAll: () => rows,
    createElement: tag => tag === "canvas" ? canvas : download,
    fonts: {load: async () => {}}, body: {append() {}},
  };
  const script = path.join(__dirname, "../website/cfb/assets/spread-card.js");
  let sent;
  const navigator = final ? {
    canShare: ({files}) => files[0].type === "image/png",
    share: async ({files}) => { sent = files[0]; },
  } : {};
  class File {
    constructor(parts, name, {type}) { Object.assign(this, {parts, name, type}); }
  }
  vm.runInNewContext(fs.readFileSync(script, "utf8"), {
    document, navigator, File, HTMLCanvasElement: {prototype: canvas}, location: {pathname},
    URL: {createObjectURL(blob) { assert.equal(blob.type, "image/png"); return "blob:card"; }}, setTimeout() {},
  });
  await save.click();
  assert.ok(download.clicked);
  assert.deepEqual([canvas.width, canvas.height], [960, 540]);
  assert.equal(download.download, "auburn-at-alabama.png");
  const labels = draws.map(item => item.label);
  const scoreLabel = "BEV " + bev + (grade ? " (" + grade + ")" : "");
  assert.deepEqual(labels.filter(label => label.startsWith("BEV ")), bev === null ? [] : [scoreLabel]);
  if (bev !== null && !final) {
    const score = draws.find(item => item.label === scoreLabel);
    const venue = draws.find(item => item.label.startsWith("Conference (SEC)"));
    assert.ok(venue.right < score.left, "venue and BEV overlap");
  }
  const fields = final ? ["108", "100", "Pregame #29 · 7-4 (4-4)", "Pregame #3 · 9-2 (6-2)",
    "CFB · 2026 · Week 13 · Neutral site · Final", "AEV 0.0 (F)", "Pregame CORS estimate",
    "Auburn won by 8, 25.75 points better than expected."] :
    ["#29", "7-4 (4-4)", "#3", "9-2 (6-2)", "Conference (SEC) · @ Alabama", "CFB · 2026 · Week 13"];
  for (const label of ["Auburn logo", "Auburn", "Alabama logo", "Alabama", "Alabama by 17.75 · 89% to win",
                       "sportsrank.top", ...fields]) {
    assert.ok(labels.includes(label), label);
  }
  assert.ok(!labels.includes("CORS rank"));
  for (const item of ["Live CORS impact", "+1.25", "-0.87"]) assert.equal(labels.includes(item), withImpact);
  if (final) {
    for (const [i, a] of draws.entries()) {
      for (const b of draws.slice(i + 1)) {
        assert.ok(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top,
          a.label + " overlaps " + b.label);
      }
    }
  }
  for (const aspect of [808 / 454, 3 / 2, 1.91]) {
    const cropX = Math.max(0, (canvas.width - canvas.height * aspect) / 2);
    const cropY = Math.max(0, (canvas.height - canvas.width / aspect) / 2);
    for (const {label, left, top, right, bottom} of draws) {
      assert.ok(left >= cropX && right <= canvas.width - cropX &&
                top >= cropY && bottom <= canvas.height - cropY, label + " is cropped");
    }
  }
  assert.equal(share.hidden, !final);
  if (final) {
    await share.click();
    assert.equal(sent.name, download.download);
    assert.equal(sent.parts[0].type, "image/png");
    download.clicked = false;
    navigator.share = async () => { throw {name: "AbortError"}; };
    await share.click();
    assert.equal(selectors["#share-status"].textContent, "");
    assert.equal(download.clicked, false);
    navigator.share = async () => { throw {name: "NotAllowedError"}; };
    await share.click();
    assert.match(selectors["#share-status"].textContent, /save the image/);
    assert.equal(save.disabled, false);
  }
}

checkDownload("52.5", "B-", "/auburn-at-alabama.html").then(() => checkDownload("100.0", "A+")).then(() => checkDownload("0.0", "F"))
  .then(() => checkDownload("52.5")).then(() => checkDownload(null))
  .then(() => checkDownload("100.0", "A+", undefined, true, true))
  .then(() => checkDownload(null, null, undefined, true))
  .catch(error => { console.error(error); process.exitCode = 1; });
