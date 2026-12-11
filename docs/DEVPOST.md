# Devpost submission text

**Name:** Groundtruth

**Tagline:** Your project's code, decisions and people in one Relate graph, so coding agents check before they change things.

## Inspiration

Coding agents are very good at reading code and very bad at knowing *why* it is the way it is. The reasons live in a pull request from last year, a release note, a migration guide, a maintainer's head. So agents confidently bring back the pattern the team retired, depend on a library version the team dropped, or build on an API that was replaced. The missing piece is not more text. It is the **relationships** between code, history, decisions and people.

## What it does

Groundtruth builds one graph per project, stored as a single Relate `.rl` file committed next to the code, and answers the question that matters before any edit:

> If I change this, what breaks, which past decisions does it go against, who should I ask, and which tests do I run first?

**What connects to what:**
- **Code:** `File -DEFINES-> Function -CALLS-> Function`, `Function -USES-> Package`, `File -IMPORTS-> File`; tests are `Function:Test`.
- **History & people:** `Person -AUTHORED-> Commit -TOUCHED-> File`, `Person -OWNS-> File` (main contributors), `File -CO_CHANGES- File` (hidden coupling mined from git).
- **Decisions:** `Decision -ABOUT-> File|Function|Package`, `-CHOSE->` / `-REJECTED-> Option`, `-SUPERSEDES-> Decision`, `-DECIDED_BY-> Person`, `-BACKED_BY-> Evidence` (PR, release note, migration guide links).
- **Conventions:** `Person -PREFERS-> Convention -APPLIES_TO-> File|Repo`.

A check walks up `CALLS` from the changed functions, one level at a time (the blast radius), collects the decisions `ABOUT` the changed code and the libraries it `USES`, flags any whose rejected option the plan brings back (or whose chosen option it moves away from), and adds owners, files that change together, the quickest tests to run and the team's rules.

It is used three ways:
1. **MCP server** for Claude Code, Cursor and other agents: `check_change`, `why`, `record_decision`, `context_for`, `query_graph`. The agent checks before editing, stops on conflicts, and records new decisions, which replace old ones, so the next agent, in any tool, gets the current answer and its history.
2. **CLI:** `groundtruth check | why | decide | context | query`.
3. **Browser viewer:** Relate running as WebAssembly in the page. It speaks plain language: one answer first (*Stop and talk to the team first*), the reasons in one sentence each, how big the change is and who to ask, with a collapsible panel and a map that reads left to right from past decisions to the people who know the code.

**Demo on a real project:** LangChain (its core, main package and two provider packages: 9,015 functions, 3,152 commits, 413 people) with nine real decisions from its public history and five team rules from its own `AGENTS.md`. Groundtruth catches "build the summary feature with LLMChain instead of create_agent" (LangChain 1.0 moved legacy chains to `langchain-classic`, and `create_agent` became the standard), "use pydantic.v1 models" (the move to Pydantic 2 in v0.3), and "bring back Python 3.10 support" (a decision that replaced two earlier ones).

## How we built it, and how we use Relate

- **Relate is embedded everywhere.** The `relate-db` Python library powers the indexer, CLI and MCP server; `@relate/relate-wasm` runs the same graph in the browser. No server anywhere.
- **Storage mode: single file (`.rl`) with the JSON snapshot codec.** One file per project travels with the repo, can be reviewed in a PR and opened by anyone with Relate. We chose it over a directory store and in-memory. JSON is the codec Relate's browser build reads.
- **All questions are Cypher**, kept in one place and shipped to the browser with the export, so the CLI, the agent tools and the viewer cannot disagree. A Node test runs the WASM engine on LangChain and checks it returns the same answers as Python.
- **Indexing:** Python `ast` for the call graph (cautious matching: never guess between same-named functions; decorators and callbacks count), one import root per package for monorepos, `git log --numstat` for history, ownership and co-change, and YAML or the agent for decisions.
- **MCP:** a small hand-written JSON-RPC server, like Relate's own MCP surface, so nothing beyond Relate needs installing.

## Challenges

- **Scale.** A single variable-length path query (`CALLS*1..6`) enumerated every path and took tens of seconds on large packages. Asking for the unseen callers one level at a time gives the same answer in well under a second, in Python and in the browser.
- **Monorepos.** LangChain keeps several packages in one repo, each with a `tests` folder of the same module names. Each package is now indexed as its own import root, with its tests kept apart.
- **Opening a `.rl` file in the browser:** Relate's docs describe `openBundle`, but the published 1.6.0 packages don't include it yet. We load an export into an in-memory Relate WASM database instead, and already write stores in the browser-readable codec so the switch will be trivial. (Recorded as a decision in Groundtruth's own graph.)
- **Making it readable.** The first viewer was full of graph jargon. We redesigned it around one plain answer, one sentence per reason, three numbers and named people, with everything else under "More details" and a panel that collapses to give the map room.

## Accomplishments

- Real conflicts caught on real history, each linked to its evidence.
- The same Cypher answers identically in Python and in a browser tab, on a 9,000-function codebase.
- Groundtruth's own design decisions live in its own `.groundtruth/graph.rl`: ask it to "switch the viewer back to a force-directed layout" and it tells you why we didn't.

## What we learned

The value is not in any single layer; a call graph, a git log and a migration guide each exist already. It is in the edges *between* them: a decision is only useful at the moment someone touches the code it is `ABOUT`.

## What's next

Mine decisions automatically from PR discussions, release notes and ADRs (with human approval), link method calls through type information, more languages, a CI check that comments the blast radius and conflicts on every PR, and opening the committed `.rl` directly in the browser once `openBundle` ships.

## Links

- Repo: https://github.com/<you>/groundtruth (topics: `relate`, `relate-neo4j-hackathon`)
- Viewer: https://<you>.github.io/groundtruth/
- Stores: `stores/langchain.rl`, `.groundtruth/graph.rl`
