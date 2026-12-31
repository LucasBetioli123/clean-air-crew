const test = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { decide, FALLBACK } = require("./rules.js");

const { runs } = JSON.parse(readFileSync(join(__dirname, "answers.json"), "utf8"));
const parts = text => text.split("; ").filter(Boolean).sort(); // the crew lists agents in the order they answered

test("the page reaches the same verdict and reasons as the Python crew in every recorded run", () => {
  for (const r of runs) {
    const got = decide(r.readings, { air: r.air === "off", weather: r.weather === "off" }), name = `${r.air} ${r.weather}`;
    assert.equal(got.verdict, r.verdict, name);
    assert.deepEqual(parts(got.reasons), parts(r.reasons), name);
    assert.deepEqual(got.missing, r.missing, name);
    assert.deepEqual([got.air, got.weather], [r.air, r.weather], name);
  }
});

test("every state the page can reach has one recorded run", { todo: runs.length < 52 && "recording in progress" }, () => {
  const seen = new Set(runs.map(r => `${r.air} ${r.weather}`));
  for (const aqi of [41, 120, 170, null]) for (const feels of [-5, 24, 35, 42, null]) for (const uv of [3, 9, 12]) for (const rain of [0, 1.5]) {
    const { air, weather } = decide({ aqi, feels, uv, rain });
    assert.ok(seen.has(`${air} ${weather}`), `${air} ${weather}`);
  }
  assert.equal(seen.size, runs.length);
});

test("limits are inclusive and ties round as in Python", () => {
  const calm = { aqi: 41, feels: 24, uv: 3, rain: 0 }, at = change => decide({ ...calm, ...change });
  assert.deepEqual([100, 101, 150, 151].map(aqi => at({ aqi }).verdict), ["OK", "CAUTION", "CAUTION", "AVOID"]);
  assert.deepEqual([31.9, 32, 39.9, 40].map(feels => at({ feels }).verdict), ["OK", "CAUTION", "CAUTION", "AVOID"]);
  assert.deepEqual([7.9, 8, 10.9, 11].map(uv => at({ uv }).verdict), ["OK", "CAUTION", "CAUTION", "AVOID"]);
  assert.deepEqual([0, 0.03].map(rain => at({ rain }).verdict), ["OK", "CAUTION"]);
  assert.match(at({ feels: 32.5 }).reasons, /feels like 32 °C/);
  assert.match(at({ feels: 33.5 }).reasons, /feels like 34 °C/);
});

test("advice is never shown for UNKNOWN, and rejected advice is the fixed text", () => {
  for (const r of runs) for (const a of r.advice) {
    if (r.verdict === "UNKNOWN" || a.source === "template") assert.equal(a.text, FALLBACK[r.verdict]);
  }
});
