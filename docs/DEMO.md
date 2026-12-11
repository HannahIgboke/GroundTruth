# Demo video script (about 2 minutes)

Goal: show one connected graph changing what a coding agent does, then show the same graph in the browser.

## Setup (before recording)

```bash
git clone https://github.com/<you>/groundtruth && cd groundtruth
pip install -e .
git clone https://github.com/langchain-ai/langchain ../langchain
git -C ../langchain checkout 044f21ae568e54843150efb90db9fe2ce9aa12ce
cp stores/langchain.rl /tmp/langchain-demo.rl     # a scratch copy the agent can write to
cd ../langchain
claude mcp add groundtruth -- groundtruth --store /tmp/langchain-demo.rl mcp
```

Have open: a terminal with Claude Code in `../langchain`, a second terminal, and the viewer (the GitHub Pages link, or `groundtruth demo` in the groundtruth folder). Load the viewer once before recording so the map is ready.

## Shots

**0:00 – 0:12 · The problem.** LangChain repo on screen.
> "Coding agents can read every file in a repo, but not the reasons behind it. Those live in pull requests, release notes and people's heads. Groundtruth puts code, history, decisions and people into one Relate graph that agents check before they change anything."

**0:12 – 0:45 · The agent stops itself.** In Claude Code:
> `Add a summary feature to the agents package, built with LLMChain instead of create_agent.`

The agent calls `check_change` (show the tool call), then explains instead of editing:
- 1 function changes, 20 others rely on it, 497 tests reach it
- it goes against two decisions: LangChain 1.0 moved legacy chains like LLMChain to `langchain-classic` (PR #33256), and `create_agent` is the standard way to build agents (PR #32789)
- Sydney Runkle knows this code best; here are the quick tests to run first

> "It didn't guess. It walked the call graph out from create_agent and found the decisions linked to that code."

**0:45 – 1:05 · A new decision replaces an old one.**
> `OK. We've decided: the summary feature can use create_agent with a summarisation middleware. Record that.`

The agent calls `record_decision`, linked to `create_agent`.

**1:05 – 1:20 · The context moves between tools.** Second terminal (or Cursor with the same MCP server):
```bash
groundtruth --store /tmp/langchain-demo.rl why summary
```
Shows the decision recorded by `agent:claude-code`, with the code it covers. Any agent in any tool now gets the same answer.

**1:20 – 1:45 · The same graph in the browser.** Viewer:
- the answer first: *Stop and talk to the team first*, the two reasons in one sentence each, the three numbers, who to ask
- click **Hide panel**: the map gets the whole width; read it left to right, *past decisions → your change → files → could break → people*
- preset **Support Python 3.10 again** → goes against *Require Python 3.11 or newer*, which replaced two older version decisions
- **Why is it like this?** → `pydantic`: the bridge (2023), then Pydantic 2 everywhere (2024)

**1:45 – 2:00 · Close.**
> "One .rl file, committed with the code. Relate embedded in the CLI, in the MCP server agents talk to, and in the browser through WebAssembly. Same graph, same Cypher, everywhere."

## Fallback (no Claude Code)

Show the same flow with the CLI:

```bash
groundtruth --store /tmp/langchain-demo.rl check create_agent -p "Build the new summary feature with LLMChain instead of create_agent"
groundtruth --store /tmp/langchain-demo.rl decide "Build the summary feature on create_agent with summarisation middleware" \
  --why "Keeps the agent on the 1.x standard; no legacy chains" \
  --about create_agent --chose "create_agent with middleware" --rejected LLMChain --by "Your Name"
groundtruth --store /tmp/langchain-demo.rl why summary
```
