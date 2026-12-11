// Runs the viewer's engine under Node against the exported graph and checks it
// agrees with the Python implementation (tests/expected_check.json).
//   npm install @relate/relate-wasm@1.6.0 && node tests/test_web_engine.mjs web/data/langchain.json
import fs from "node:fs";
import path from "node:path";
import { createEngine, loadGraph, checkChange, why } from "../web/gt-engine.js";

const pkgDir = path.resolve("node_modules/@relate/relate-wasm");
const relate = await import(path.join(pkgDir, "relate.js"));
const db = await createEngine(relate, fs.readFileSync(path.join(pkgDir, "relate_bg.wasm")));

const data = JSON.parse(fs.readFileSync(process.argv[2] || "web/data/langchain.json", "utf8"));
const info = loadGraph(db, data);
console.log("loaded", info);

let failed = 0;
const expect = (cond, msg) => { console.log(`${cond ? "ok  " : "FAIL"} ${msg}`); if (!cond) failed++; };

const expected = JSON.parse(fs.readFileSync(new URL("./expected_check.json", import.meta.url), "utf8"));
for (const e of expected) {
  const t0 = performance.now();
  const r = checkChange(db, data.queries, data.depth, e.target, e.proposal);
  const ms = Math.round(performance.now() - t0);
  expect(JSON.stringify(r.summary) === JSON.stringify(e.summary),
    `check_change(${e.target}, ${JSON.stringify(e.proposal)}) summary matches Python (${ms} ms) ${JSON.stringify(r.summary)}`);
  expect(JSON.stringify(r.conflicts.map((c) => c.id).sort()) === JSON.stringify(e.conflicts),
    `  conflicts ${JSON.stringify(r.conflicts.map((c) => c.id))}`);
}
expect(why(db, data.queries, "pydantic").length >= 2, "why(pydantic) finds the bridge and the Pydantic 2 decision");
process.exit(failed ? 1 : 0);
