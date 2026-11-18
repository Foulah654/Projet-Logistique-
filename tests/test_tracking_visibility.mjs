// Run with: node --test tests/test_tracking_visibility.mjs
// Execute the actual polling effect bodies with a hidden document and fake timers.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

function effects(filename) {
  const source = readFileSync(new URL(`../frontend/src/${filename}`, import.meta.url), "utf8");
  return [...source.matchAll(/useEffect\(\(\) => \{([\s\S]*?)\n  \}, \[/g)]
    .map((match) => match[1]).filter((body) => body.includes("async function poll"));
}

test("GPS activation samples once while hidden, pauses later samples and ignores late callbacks", async () => {
  const source = readFileSync(new URL("../frontend/src/TrackingPanel.jsx", import.meta.url), "utf8");
  const body = [...source.matchAll(/useEffect\(\(\) => \{([\s\S]*?)\n  \}, \[/g)]
    .map((match) => match[1]).find((text) => text.includes("function sample("));
  const timers = new Map();
  let sequence = 0;
  let samples = 0;
  let publish = 0;
  let revoked = 0;
  let callback;
  const document = { hidden: true };
  const pending = { current: Promise.resolve() };
  const context = {
    driver: true, sharingCurrent: true, id: "mission", simulation: false,
    document, pending, config: { publish_interval_seconds: 15 },
    setError() {}, setSharing() {},
    navigator: { geolocation: { getCurrentPosition(success) { samples++; callback = success; } } },
    window: {
      setTimeout(fn) { const id = ++sequence; timers.set(id, fn); return id; },
      clearTimeout(id) { timers.delete(id); },
    },
    trackingApi: async (id, options) => { if (options.method === "PUT") publish++; else revoked++; },
  };
  const cleanup = vm.runInNewContext(`(() => {${body}\n})()`, context);
  const fix = { coords: { latitude: 33, longitude: -7, accuracy: 5 }, timestamp: Date.now() };
  assert.equal(samples, 1, "activation must start a fix even while hidden");
  callback(fix);
  await pending.current;
  assert.equal(publish, 1);
  function tick() { const [id, fn] = timers.entries().next().value; timers.delete(id); fn(); }
  tick();
  assert.equal(samples, 1, "later hidden samples must pause");
  document.hidden = false;
  tick();
  assert.equal(samples, 2, "visible samples must resume");
  cleanup();
  callback(fix);
  await pending.current;
  assert.equal(publish, 1, "late callback after cleanup must never publish");
  assert.equal(revoked, 1);
  assert.equal(timers.size, 0);
});

for (const filename of ["DriverSpace.jsx", "ClientSpace.jsx", "TrackingPanel.jsx"]) {
  for (const [index, body] of effects(filename).entries()) {
    test(`${filename} polling ${index + 1}: first hidden read, later pause, visible resume, cleanup`, async () => {
      let reads = 0;
      let sequence = 0;
      const timers = new Map();
      const noop = () => {};
      const data = { items: [], position: null, status: "in_transit", source: "gps" };
      const read = async () => { reads++; return data; };
      const document = { hidden: true };
      const context = {
        document, AbortController, URLSearchParams,
        window: {
          setTimeout(callback, delay) { const id = ++sequence; timers.set(id, { callback, delay }); return id; },
          clearTimeout(id) { timers.delete(id); },
        },
        loadMissions: read, loadOrders: read, driverApi: read, clientApi: read, trackingApi: read,
        fetch: async () => { reads++; return { ok: true, json: async () => data }; },
        id: "mission", simulation: false, mode: "gps", scenario: "demo",
        config: { poll_interval_seconds: 15 },
        setRefreshError: noop, setRouteError: noop, setRoutes: noop, setProducts: noop,
        setLoading: noop, setPosition: noop, setEta: noop, setError: noop,
        setSharing: noop, setSnapshot: noop,
      };
      const cleanup = vm.runInNewContext(`(() => {${body}\n})()`, context);
      const flush = () => new Promise((resolve) => setImmediate(resolve));
      function runNextTimer() {
        const [id, timer] = [...timers.entries()].sort((a, b) => a[1].delay - b[1].delay)[0];
        timers.delete(id);
        timer.callback();
      }
      if (!reads) runNextTimer(); // Driver effects defer their first load to a zero-delay task.
      await flush();
      assert.ok(reads > 0, "first read must execute even while hidden");
      const initialReads = reads;
      runNextTimer();
      await flush();
      assert.equal(reads, initialReads, "subsequent hidden poll must not read");
      document.hidden = false;
      runNextTimer();
      await flush();
      assert.ok(reads > initialReads, "visible poll must resume reads");
      assert.equal(timers.size, 1, "only one next poll should be scheduled");
      cleanup();
      assert.equal(timers.size, 0, "unmount must clear polling timers");
    });
  }
}
