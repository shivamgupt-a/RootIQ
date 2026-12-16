// Exercise the offline player's own handlers with a tiny document and a simulated clock.
// Run with node --test tests/replay_player.test.cjs. No browser or dataset is needed.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  children = [];
  value = "";
  textContent = "";
  append(child) { this.children.push(child); }
  replaceChildren() { this.children = []; }
  setAttribute(key, value) { this[key] = value; }
  get text() { return [this.textContent, ...this.children.map(c => c.text)].join(" "); }
}

function player() {
  const html = fs.readFileSync(path.join(__dirname, "../scripts/replay.html"), "utf8");
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const elements = {};
  for (const [, id] of html.matchAll(/\sid="(\w+)"/g)) {
    assert(!elements[id]);
    elements[id] = new Element();
  }
  const signal = {direction: "up", reference_median: 1, threshold: 0.6, bin_medians: [5,5,5,5,5,5]};
  const alert = {kind: "alert", alert_id: "A001", second: 270, estimated_onset_s: 240,
                 diagnosis_due_s: 420, signals: {api_cpu: signal}};
  const diagnosis = {kind: "diagnosis", alert_id: "A001", second: 420,
    result: {leaders: ["api"], explanation: "Shift in api_cpu", services: [], next_checks: [],
             outcome: "ranked"}};
  const events = [alert, {...alert, alert_id: "A002", second: 420, estimated_onset_s: 390,
                           diagnosis_due_s: 570}, diagnosis];
  const recording = {incident_id: "inc_01234567", duration_s: 450, checks: [], events};
  elements.data.textContent = JSON.stringify({
    protocol: {reference_s: 240, support_s: 30, bin_s: 5},
    runs: [recording, {...recording, events: [], incident_id: "inc_89abcdef"}]
  });
  let tick, stamp = 0;
  vm.runInNewContext(script, {
    document: {getElementById: id => elements[id], createElement: () => new Element()},
    performance: {now: () => stamp},
    setInterval: fn => { tick = fn; return 1; },
    clearInterval: () => { tick = null; }
  });
  return {ui: elements, advance(ms) { stamp += ms; if (tick) tick(); }};
}

test("both events at one second are selectable and rewinding hides future evidence", () => {
  const {ui} = player();
  assert.match(ui.detail.text, /Alert A001/);
  ui.next.onclick();
  assert.match(ui.detail.text, /Alert A002/);
  ui.next.onclick();
  assert.match(ui.detail.text, /Diagnosis A001/);
  ui.position.oninput({target: {value: "419"}});
  assert.equal(ui.history.children.length, 1);
  assert.doesNotMatch(ui.detail.text, /Shift in api_cpu/);
  ui.diagnosis.onclick();
  assert.match(ui.detail.text, /Shift in api_cpu/);
  ui.recording.value = "1";
  ui.recording.onchange();
  assert.match(ui.detail.text, /No events/);
  assert.equal(ui.position.value, 0);
});

test("restart, speed, pause and stop at recording end", () => {
  const {ui, advance} = player();
  ui.restart.onclick();
  ui.speed.value = "30";
  ui.play.onclick();
  advance(1000);
  assert.equal(ui.position.value, 30);
  ui.play.onclick();
  advance(2000);
  assert.equal(ui.position.value, 30);
  ui.play.onclick();
  advance(20000);
  assert.equal(ui.position.value, 450);
  assert.equal(ui.play.textContent, "Play");
});
