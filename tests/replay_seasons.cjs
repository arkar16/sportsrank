/* Run the shipped season loader against the complete public archive with a controllable network. */
"use strict";
const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {gzipSync} = require("node:zlib");
const asset = name => fs.readFileSync(path.join(__dirname, "../website/cfb/assets", name), "utf8");
const archive = asset("rewrite-history-data.js");
const original = JSON.parse(archive.slice("window.RH_DATA=".length, -2));

async function verify(file, home) {
  const source = asset(file);
  let bytes = gzipSync(source).length;
  const select = {}, status = {
    setAttribute() {}, remove() {}, appendChild(button) { this.button = button; }
  };
  const context = vm.createContext({
    window: {CorsEngine: {}},
    document: {
      getElementById: id => id.endsWith("-season") ? select : {before() {}},
      createElement: tag => tag === "p" ? status : {addEventListener(_, fn) { this.click = fn; }}
    },
    fetch: async () => { throw Error("offline"); }
  });
  vm.runInContext(source, context);
  vm.runInContext(asset("replay-seasons.js"), context);
  const data = context.window.RH_DATA;
  assert.equal(data.seasons.filter(s => s.seed).length, 1);
  assert.equal(data.seasons[home].y, original.seasons[home].y);
  assert.ok(bytes < gzipSync(archive).length / 10);

  const shown = [];
  data.choose(0, home, si => shown.push(si));
  assert.match(status.textContent, /Loading/);
  await data.load(0).catch(() => {});
  assert.equal(select.value, String(home));
  assert.match(status.textContent, /Could not load/);
  assert.deepEqual(shown, []);

  const fetched = new Set();
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  context.fetch = async (url, options) => {
    assert.ok(url.startsWith("/cfb/assets/replay/"));
    const body = asset(url.slice("/cfb/assets/".length));
    const digest = createHash("sha256").update(body).digest();
    assert.ok(url.endsWith("-" + digest.toString("base64url") + ".js"));
    assert.equal(options.integrity, "sha256-" + digest.toString("base64"));
    assert.equal(options.cache, fetched.size ? "default" : "reload");
    assert.ok(!fetched.has(url));
    fetched.add(url);
    bytes += gzipSync(body).length;
    if (fetched.size === 1) await gate;
    return {ok: true, json: async () => JSON.parse(body)};
  };
  status.button.click();
  const slow = data.load(0);
  data.choose(1, home, si => shown.push(si));
  await data.load(1);
  release();
  await slow;
  assert.deepEqual(shown, [1]);

  for (let i = 0; i < original.seasons.length; i++) {
    await data.load(i);
    assert.equal(JSON.stringify(data.seasons[i]), JSON.stringify(original.seasons[i]), original.seasons[i].y);
  }
  assert.equal(fetched.size, original.seasons.length - 1);
  assert.ok(bytes < gzipSync(archive).length * 1.05);
}

(async () => {
  await verify(process.argv[2], original.seasons.length - 1);
  await verify(process.argv[3], original.dec[0][0]);
})().catch(error => { console.error(error); process.exitCode = 1; });
