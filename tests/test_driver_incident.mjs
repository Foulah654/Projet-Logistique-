import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../frontend/src/DriverSpace.jsx", import.meta.url), "utf8");
const start = source.indexOf("function incidentPayload(");
const end = source.indexOf("\nexport default", start);
const payload = vm.runInNewContext(source.slice(start, end) + "\nincidentPayload");

test("GPS sends explicit source without scenario or destination coordinates", () => {
  const result = JSON.parse(JSON.stringify(payload("gps", "old-scenario")));
  assert.deepEqual(result, { kind: "breakdown", description: "Panne signalée par le chauffeur", position_source: "gps" });
});

test("simulation sends only its explicit trimmed scenario", () => {
  const result = JSON.parse(JSON.stringify(payload("simulation", " demo-1 ")));
  assert.equal(result.position_source, "simulation");
  assert.equal(result.scenario_id, "demo-1");
  assert.equal("latitude" in result, false);
  assert.equal("longitude" in result, false);
});

test("missing or invalid scenario and unknown source are rejected", () => {
  for (const value of ["", " ", "../demo", "a".repeat(65)]) {
    assert.throws(() => payload("simulation", value));
  }
  assert.throws(() => payload("destination", "demo"));
});
