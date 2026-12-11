// Groundtruth in the browser: Relate (WebAssembly) + the same Cypher as the Python side.
// Works in the page and in Node (used by tests/test_web_engine.mjs).

export async function createEngine(relateModule, wasmSource) {
  const { default: init, RelateDb } = relateModule;
  await init(wasmSource ? { module_or_path: wasmSource } : undefined);
  return new RelateDb();
}

function run(db, query, params) {
  const env = JSON.parse(db.execute(query, params ? JSON.stringify(params) : null));
  if (env.error) throw new Error(`${env.error}\n--- in ---\n${query}`);
  return env;
}

export function rows(db, query, params) {
  return run(db, query, params).rows;
}

// Rebuild the exported graph inside Relate, batch by label set and relationship type.
export function loadGraph(db, data, onProgress = () => {}) {
  const t0 = performance.now();
  run(db, "CREATE CONSTRAINT gt_id IF NOT EXISTS FOR (n:GT) REQUIRE n.id IS UNIQUE");
  const byLabels = new Map();
  for (const n of data.nodes) {
    const key = n.labels.slice().sort().join(":");
    if (!byLabels.has(key)) byLabels.set(key, []);
    byLabels.get(key).push(n.props);
  }
  for (const [labels, list] of byLabels) {
    for (let i = 0; i < list.length; i += 2000) {
      run(db, `UNWIND $rows AS r CREATE (n:GT:${labels}) SET n = r`, { rows: list.slice(i, i + 2000) });
    }
    onProgress(`nodes: ${labels}`);
  }
  const byType = new Map();
  for (const r of data.rels) {
    if (!byType.has(r.t)) byType.set(r.t, []);
    byType.get(r.t).push(r);
  }
  for (const [type, list] of byType) {
    for (let i = 0; i < list.length; i += 2000) {
      run(db, `UNWIND $rows AS r MATCH (a:GT {id: r.s}) MATCH (b:GT {id: r.d}) CREATE (a)-[x:${type}]->(b) SET x = r.p`,
        { rows: list.slice(i, i + 2000) });
    }
    onProgress(`relationships: ${type}`);
  }
  return { ms: Math.round(performance.now() - t0), nodes: data.nodes.length, rels: data.rels.length };
}

// ---- the questions (mirrors groundtruth/queries.py) ----

const STOP = new Set("a an the of to by for with in on and or as at be it is are we our so that this again use using add make".split(" "));
const AWAY = "(?:replace|replacing|remove|removing|drop|dropping|ditch|rip out|get rid of|migrate (?:away )?from|" +
  "migrating (?:away )?from|switch (?:away )?from|switching (?:away )?from|move (?:away )?(?:from|off)|" +
  "moving (?:away )?(?:from|off)|instead of|deprecate)";
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function tokens(text) {
  const out = new Set();
  for (let t of text.toLowerCase().replace(/-/g, " ").match(/[a-z0-9][a-z0-9._]*/g) || []) {
    t = t.replace(/\.+$/, "");
    if (STOP.has(t)) continue;
    if (t.length > 3 && t.endsWith("s") && !t.endsWith("ss")) t = t.slice(0, -1);
    out.add(t);
  }
  return out;
}
function mentions(text, option) {
  if (new RegExp(`(?<![\\w.-])${esc(option.toLowerCase())}(?![\\w-])`).test(text.toLowerCase())) return true;
  const want = tokens(option), have = tokens(text);
  return want.size > 0 && [...want].every((t) => have.has(t));
}
function movesAwayFrom(text, option) {
  return new RegExp(`${AWAY}\\W+(?:\\w+\\W+){0,1}${esc(option.toLowerCase())}(?![\\w-])`).test(text.toLowerCase());
}

export function findConflicts(decisions, proposal) {
  if (!proposal) return [];
  const out = [];
  for (const d of decisions) {
    if (d.status !== "active") continue;
    let hit = null;
    for (const o of d.rejected) if (!hit && mentions(proposal, o)) hit = ["revives-rejected-option", o];
    for (const o of d.chose) if (!hit && movesAwayFrom(proposal, o)) hit = ["reverses-choice", o];
    if (hit) out.push({ decision: d.title, id: d.id, kind: hit[0], option: hit[1], why: d.rationale,
      decided_by: d.decided_by, date: d.date, evidence: d.evidence });
  }
  return out;
}

const isTestPath = (p) => { const parts = p.split("/"); const b = parts.at(-1);
  return parts.includes("tests") || parts.includes("test") || b.startsWith("test_") || b.endsWith("_test.py"); };

export function resolve(db, target, limit = 10) {
  const t = (target || "").trim();
  if (!t) return [];
  const ret = `RETURN n.id AS id, labels(n) AS labels, coalesce(n.qualname, n.path, n.name, n.title, n.text) AS name LIMIT ${limit}`;
  const q = (c, p) => rows(db, `${c} ${ret}`, p);
  if (/^(fn|file|pkg|dec|person|conv|opt|commit|repo):/.test(t)) return q("MATCH (n:GT {id: $t})", { t });
  let h = q("MATCH (n:Package) WHERE toLower(n.name) = toLower($t)", { t }); if (h.length) return h;
  if (t.includes("::")) return q("MATCH (n:GT {id: $id})", { id: `fn:${t}` });
  if (t.endsWith(".py") || t.includes("/")) {
    h = q("MATCH (n:File {path: $t})", { t });
    return h.length ? h : q("MATCH (n:File) WHERE n.path ENDS WITH $s", { s: "/" + t.replace(/^\//, "") });
  }
  for (const c of ["MATCH (n:Function) WHERE n.qualname = $t AND n.is_test = false",
                   "MATCH (n:Function) WHERE n.name = $t AND n.is_test = false",
                   "MATCH (n:Function) WHERE n.qualname = $t OR n.name = $t"]) {
    h = q(c, { t }); if (h.length) return h;
  }
  return q("MATCH (n:Decision) WHERE toLower(n.title) CONTAINS toLower($t)", { t });
}

// plain code-point order, like Python's sort (localeCompare would differ)
const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

// Blast radius one level at a time (mirrors queries.blast_radius).
export function blastRadius(db, Q, fids, depth) {
  const seen = new Set(fids), out = [];
  let frontier = [...fids];
  for (let distance = 1; distance <= depth && frontier.length; distance++) {
    const level = rows(db, Q.callers, { frontier, seen: [...seen].sort(cmp) });
    level.sort((a, b) => cmp(a.path, b.path) || cmp(a.qualname, b.qualname));
    for (const r of level) { r.distance = distance; seen.add(r.id); }
    out.push(...level);
    frontier = level.map((r) => r.id);
  }
  return out;
}

export function checkChange(db, Q, depth, target, proposal) {
  const seeds = resolve(db, target);
  if (!seeds.length) return { target, error: `Nothing in the graph matches '${target}'.` };
  const ids = seeds.map((s) => s.id);
  const seedFns = rows(db, Q.seed_functions, { ids });
  const fids = seedFns.map((f) => f.id);
  const impact = blastRadius(db, Q, fids, depth);
  const seedPaths = [...new Set([...seedFns.map((f) => f.path),
    ...seeds.filter((s) => s.labels.includes("File")).map((s) => s.name)])].sort();
  const impactedPaths = [...new Set(impact.map((i) => i.path))].sort();
  const pkgs = fids.length ? rows(db, Q.seed_packages, { fids }) : [];
  const scope = [...new Set([...ids, ...fids, ...seedPaths.map((p) => `file:${p}`), ...pkgs.map((p) => p.id)])].sort();
  const decisions = rows(db, Q.decisions, { scope });
  const conflicts = findConflicts(decisions, proposal);
  const prod = impact.filter((i) => !i.is_test);
  // quick offline tests first (mirrors queries._slow_test)
  const slow = (p) => ["integration_tests/", "integration/", "benchmarks/", "e2e/"].some((s) => p.includes(s)) ? 1 : 0;
  const tests = [...impact, ...seedFns].filter((i) => i.is_test)
    .sort((a, b) => slow(a.path) - slow(b.path) || (a.distance || 0) - (b.distance || 0) || cmp(a.path, b.path) || cmp(a.qualname, b.qualname));
  let risk = "low";
  if (conflicts.length) risk = "high"; else if (prod.length > 25 || seedPaths.length > 5) risk = "medium";
  return {
    target, proposal, resolved: seeds, risk,
    summary: {
      functions_changed: seedFns.filter((f) => !f.is_test).length,
      files_changed: seedPaths.filter((p) => !isTestPath(p)).length,
      dependent_functions: prod.length, tests_affected: tests.length, files_reached: impactedPaths.length,
      active_decisions: decisions.filter((d) => d.status === "active").length, conflicts: conflicts.length,
    },
    conflicts, decisions,
    owners: rows(db, Q.owners, { paths: seedPaths }),
    conventions: rows(db, Q.conventions, { scope }),
    hidden_coupling: rows(db, Q.co_changes, { paths: seedPaths, impacted_paths: impactedPaths }),
    seed_functions: seedFns, impact, files: seedPaths, packages: pkgs,
    tests_to_run: tests.slice(0, 25).map((t) => `${t.path}::${t.qualname.replaceAll(".", "::")}`),
  };
}

export function why(db, Q, topic) {
  const q = topic.trim().toLowerCase();
  let hits = rows(db, Q.why, { q });
  if (!hits.length) {
    const seen = new Map();
    for (const w of q.match(/[a-z0-9_.-]{4,}/g) || []) for (const h of rows(db, Q.why, { q: w })) if (!seen.has(h.id)) seen.set(h.id, h);
    hits = [...seen.values()];
  }
  return hits;
}
