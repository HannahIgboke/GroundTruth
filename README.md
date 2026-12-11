# Groundtruth

**Check a code change against your team's past decisions before you make it: code, history, decisions and people in one Relate graph, for humans and AI coding agents.**

**Try it now, nothing to install: [open the viewer](https://HannahIgboke.github.io/groundtruth/)** (loads LangChain's graph in your browser in about 5 seconds). Or run it locally in two commands: `pip install -e .` then `groundtruth demo`.

![Panel collapsed](docs/img/check-collapsed.png)

![Why is it like this](docs/img/why.png)

## Use case

AI coding agents, and new contributors, can read every file in a repository and still make the change the team already rejected, because the reasons live somewhere else: in a pull request, a release note, a migration guide or a maintainer's head. In LangChain, for example, version 1.0 moved `LLMChain` out of the main package and made `create_agent` the standard way to build agents. Nothing in the code of `create_agent` tells you that.

Groundtruth answers one question before any edit:

> **If I change this, what breaks, which past decisions does it go against, who should I ask, and which tests do I run first?**

**Who it is for**
- **Developers using AI coding agents** (Claude Code, Cursor, …): the agent checks Groundtruth before editing, stops on a conflict and explains it, and records new decisions so the next agent, in any tool, knows them.
- **New contributors**: see why the code is the way it is, and who to ask, before opening a PR the team will reject.
- **Maintainers and reviewers**: decisions stop living only in people's heads, and every one links to its evidence.

**The relationships that matter**

| Relationship | The question it answers |
|---|---|
| `Function -CALLS-> Function` | What breaks if I change this? (callers of callers) |
| `Decision -ABOUT-> Function / File / Package` | Which past decisions apply to this code? |
| `Decision -REJECTED-> Option`, `-CHOSE-> Option` | Does my plan bring back something the team said no to? |
| `Decision -SUPERSEDES-> Decision` | Is that decision still in force, or was it replaced? |
| `Person -OWNS-> File` | Who knows this code best? |
| `File -CO_CHANGES- File` | Which files usually change with this one, even without calling it? |
| `Function:Test -CALLS-> …` | Which tests should I run first? |

## How it uses Relate

- **Mode: single file** (`.rl`), written with Relate's JSON snapshot codec.
- **Why this mode:** a project's knowledge should travel with its code. One file sits in the repository next to the code it describes, can be reviewed in a pull request, and can be downloaded and opened by anyone with `pip install relate-db`. A directory store spreads its data over many files, and an in-memory store disappears when the program stops, so neither can be committed and inspected. We use the JSON codec because it is the format Relate's browser build reads. (This choice is itself recorded as a decision in Groundtruth's own graph, `.groundtruth/graph.rl`.)
- **What the graph models:** four connected layers of one project.

  | Layer | Nodes | Comes from |
  |---|---|---|
  | **Code** | `File`, `Function`, `Function:Test`, `Package` (outside library) | the Python source, parsed without running it |
  | **History & people** | `Commit`, `Person` | `git log`: who changed what, ownership, files that change together |
  | **Decisions** | `Decision`, `Option`, `Evidence` | seed files, the CLI, or an AI agent through MCP |
  | **Conventions** | `Convention` | the team's rules, e.g. LangChain's `AGENTS.md` |

  ```mermaid
  graph LR
    Person -- AUTHORED --> Commit -- TOUCHED --> File
    Person -- OWNS --> File
    File -- CO_CHANGES --- File
    File -- DEFINES --> Function
    Function -- CALLS --> Function
    Function -- USES --> Package
    File -- IMPORTS --> File
    Decision -- ABOUT --> File & Function & Package
    Decision -- CHOSE --> Option
    Decision -- REJECTED --> Option
    Decision -- SUPERSEDES --> Decision
    Decision -- DECIDED_BY --> Person
    Decision -- BACKED_BY --> Evidence
    Person -- PREFERS --> Convention -- APPLIES_TO --> File
  ```

  Every node also carries the `:GT` label and a unique `id` (a uniqueness constraint), so any node is one indexed lookup away.
- **Where Relate runs:** embedded in three places, with the same graph and the same Cypher:
  1. the **CLI** (`groundtruth check / why / decide / query`), through the `relate-db` Python library;
  2. the **MCP server** that coding agents call before and after edits;
  3. the **browser viewer**, which runs Relate's **WebAssembly** build in the page, with no server.
- **The answers are Cypher over relationships, not text search.** [`groundtruth/queries.py`](groundtruth/queries.py) holds every query: the blast radius (callers of callers over `CALLS`, one step at a time), decisions `ABOUT` the affected code and the libraries it `USES`, owners through `OWNS`, hidden coupling through `CO_CHANGES`, history through `SUPERSEDES`. The queries ship inside the web export, so the browser runs the same statements, and a test checks that its answers match Python's.

## Setup and run

**Prerequisites:** Python 3.9 or newer (Relate has ready-made packages for macOS, Windows and Linux) and Git. The browser viewer needs an internet connection, because it loads Relate's WebAssembly build and the drawing library from public CDNs. Node.js is only needed to run the browser test.

```bash
git clone https://github.com/<you>/groundtruth
cd groundtruth
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .                   # installs relate-db 1.6.0 and pyyaml, and the `groundtruth` command
groundtruth demo                   # serves the viewer and opens it in your browser
```

**First result (browser):** the map of LangChain builds in about 5 seconds, then the first example runs by itself: planning to *"Build the new summary feature with LLMChain instead of create_agent"* gives **Stop and talk to the team first**, with the two decisions it goes against, how big the change is (1 piece of code, 20 others that rely on it, 497 tests) and who to ask. Click the other examples, **Hide panel** to give the map the whole width, or open **Why is it like this?** and **Ask your own question**.

**First result (terminal):**

```text
$ groundtruth --store stores/langchain.rl check create_agent \
    -p "Build the new summary feature with LLMChain instead of create_agent"

[!!] create_agent  risk: HIGH
     1 functions in 1 files change  ->  20 dependent functions, 497 tests, 67 files reached

CONFLICTS WITH PAST DECISIONS
  x Keep the langchain package lean; move legacy chains to langchain-classic  (2025-10-04, Eugene Yurtsev)
    that decision rejected 'LLMChain': LangChain 1.0 narrows the langchain package to the building blocks ...
    evidence: https://github.com/langchain-ai/langchain/pull/33256
  x Make create_agent the standard way to build agents  (2025-09-02, Sydney Runkle)
    that decision chose 'create_agent': A revamped agent landed in the langchain package ...
    evidence: https://github.com/langchain-ai/langchain/pull/32789
  ~ superseded: Build agents with LangGraph's create_react_agent instead of AgentExecutor  ->  Make create_agent the standard ...

WHO TO ASK
  - Sydney Runkle: 24 commits on libs/langchain_v1/langchain/agents/factory.py (last 2026-04-27)
USUALLY CHANGES TOGETHER (not visible in the call graph)
  - libs/langchain_v1/langchain/agents/middleware/types.py  (27x with libs/langchain_v1/langchain/agents/factory.py)
TESTS TO RUN FIRST
  pytest libs/langchain_v1/tests/unit_tests/agents/middleware/core/test_decorators.py::test_all_decorators_integration
  ...
```

More commands:

```bash
groundtruth --store stores/langchain.rl check create_agent -p "Replace create_agent with AgentExecutor"
groundtruth --store stores/langchain.rl check pydantic -p "Use pydantic.v1 models for the new tool schemas"
groundtruth --store stores/langchain.rl why python          # three decisions, each replacing the one before
groundtruth --store stores/langchain.rl query "MATCH (d:Decision)-[:SUPERSEDES]->(o) RETURN d.title, o.title"
groundtruth --store stores/langchain.rl stats
groundtruth check open_store -p "use a directory store instead"   # Groundtruth's own graph guards its own decisions
```

`check` accepts an outside library (`pydantic`), a file (`libs/core/pyproject.toml`), a function (`create_agent`, `init_chat_model`) or `path::qualname`.

### Connect an AI coding agent (MCP)

Groundtruth's MCP server exposes five tools: `check_change`, `why`, `record_decision`, `context_for`, `query_graph`. Its instructions tell the agent to check before editing, stop and explain conflicts, and record the decisions the user makes.

```bash
# Claude Code, inside a clone of LangChain
claude mcp add groundtruth -- groundtruth --store /path/to/groundtruth/stores/langchain.rl mcp
```

Cursor or any MCP client (`mcp.json`):

```json
{ "mcpServers": { "groundtruth": {
    "command": "groundtruth", "args": ["--store", "/path/to/groundtruth/stores/langchain.rl", "mcp"] } } }
```

This repository also ships a project-scoped [`.mcp.json`](.mcp.json): open it in Claude Code and the agent gets Groundtruth's own graph. Decisions an agent records are tagged `recorded_by: agent:<client name>` and linked to the code they affect; when one replaces an earlier decision (`supersedes`), the old one is marked superseded and stops raising conflicts.

### Use it on your own repository

```bash
cd your-repo
groundtruth index .                               # code + git history -> .groundtruth/graph.rl
groundtruth index . --roots libs/core libs/app    # a monorepo: one import root per package
groundtruth decide "Use Postgres, not MongoDB" --why "We need joins for billing" \
    --about billing/invoices.py db/models.py --chose postgres --rejected mongodb --by "Your Name"
groundtruth seed decisions.yaml                   # or load many from YAML (see seeds/)
groundtruth check db/models.py -p "move billing to mongodb"
groundtruth export-web web/data/your-repo.json && groundtruth demo --data your-repo.json
```

## Where the data lives

| Path | What | Size |
|---|---|---|
| [`stores/langchain.rl`](stores/langchain.rl) | **The demo store.** LangChain at commit [`044f21a`](https://github.com/langchain-ai/langchain/commit/044f21ae568e54843150efb90db9fe2ce9aa12ce): `libs/core`, `libs/langchain_v1`, `libs/partners/openai`, `libs/partners/anthropic` (711 files, 9,015 functions of which 4,701 tests, 3,152 commits, 413 people), 9 decisions, 5 conventions | ~30 MB |
| [`.groundtruth/graph.rl`](.groundtruth/graph.rl) | Groundtruth's own code, history and the 14 design decisions made while building it | small |
| [`web/data/langchain.json`](web/data/langchain.json) | an export of `stores/langchain.rl` for the browser viewer (commits left out; ownership and co-change kept) | ~10 MB |
| [`seeds/langchain.yaml`](seeds/langchain.yaml) | the LangChain decisions and conventions, each with its evidence links | small |

Inspect a store with plain Relate, no Groundtruth needed:

```python
import relate
conn = relate.connect("stores/langchain.rl", read_only=True)
for r in conn.execute("MATCH (d:Decision)-[:REJECTED]->(o) RETURN d.title AS decision, o.name AS rejected"):
    print(r.decision, "->", r.rejected)
```

Rebuild the demo store from scratch with `bash scripts/build_demo.sh` (clones LangChain at the pinned commit, indexes, seeds, exports; about 20 seconds after the clone).


## Layout

```
groundtruth/
  store.py        open the .rl store (JSON codec), batched MERGE helpers
  index_code.py   Python AST -> files, functions, calls, imports, packages, tests (monorepo roots)
  index_git.py    git log -> commits, people, ownership, co-change
  decisions.py    decisions, options, evidence, supersede chains, conventions, demo presets
  resolve.py      turn "pydantic" / "pyproject.toml" / "create_agent" into nodes
  queries.py      the Cypher (shared with the browser) + check_change, why, context_for
  mcp_server.py   stdio MCP server, no SDK dependency
  export.py       graph -> JSON for the viewer
  demo.py         `groundtruth demo`: serve the viewer and open the browser
  cli.py          the `groundtruth` command
web/              viewer: index.html + gt-engine.js (Relate WASM), data/langchain.json
seeds/            langchain.yaml (real public decisions), groundtruth.yaml (our own)
stores/           langchain.rl
.groundtruth/     graph.rl (this repo's own graph)
docs/             demo video script, Devpost text, screenshots
```

Built for the [Relate by Neo4j Hackathon](https://relate.devpost.com/). Apache-2.0.
