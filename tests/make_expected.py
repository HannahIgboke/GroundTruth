"""Write tests/expected_check.json from the Python implementation (the browser engine must agree)."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from groundtruth.store import open_store
from groundtruth.queries import check_change

CASES = [
    ("create_agent", "Build the new summary feature with LLMChain instead of create_agent"),
    ("create_agent", "Replace create_agent with AgentExecutor in the support bot"),
    ("pydantic", "Use pydantic.v1 models for the new tool schemas"),
    ("libs/core/pyproject.toml", "Bring back Python 3.10 support"),
    ("init_chat_model", None),
]
store = sys.argv[1] if len(sys.argv) > 1 else "stores/langchain.rl"
out = []
with open_store(store, read_only=True) as conn:
    for target, proposal in CASES:
        r = check_change(conn, target, proposal)
        out.append({"target": target, "proposal": proposal, "summary": r["summary"],
                    "conflicts": sorted(c["id"] for c in r["conflicts"])})
json.dump(out, open(os.path.join(os.path.dirname(__file__), "expected_check.json"), "w"), indent=1)
print(json.dumps(out, indent=1))
