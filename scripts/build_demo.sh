#!/usr/bin/env bash
# Rebuild the LangChain demo store from scratch, reproducibly.
#   bash scripts/build_demo.sh   -> stores/langchain.rl + web/data/langchain.json
set -euo pipefail
cd "$(dirname "$0")/.."

LC_SHA=044f21ae568e54843150efb90db9fe2ce9aa12ce   # langchain-ai/langchain master, 2026-12-09
SRC=${LC_SRC:-.cache/langchain}
ROOTS="libs/core libs/langchain_v1 libs/partners/openai libs/partners/anthropic"

if [ ! -d "$SRC/.git" ]; then
  git clone https://github.com/langchain-ai/langchain "$SRC"
fi
git -C "$SRC" checkout -q "$LC_SHA"

rm -f stores/langchain.rl
python -m groundtruth.cli --store stores/langchain.rl index "$SRC" --name LangChain --roots $ROOTS --max-commits 20000
python -m groundtruth.cli --store stores/langchain.rl seed seeds/langchain.yaml
python -m groundtruth.cli --store stores/langchain.rl export-web web/data/langchain.json
python -m groundtruth.cli --store stores/langchain.rl stats
