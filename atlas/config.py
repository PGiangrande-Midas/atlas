import os
from dotenv import load_dotenv

load_dotenv()

# Synthesis runs on Haiku (spec: Atlas is Opus, workers + synthesis are Haiku).
SYNTHESIS_MODEL = "claude-haiku-4-5-20251001"

# Recovery caps.
MAX_ATTEMPTS = 2            # per-subtask attempts before FAILED
MAX_WAVES = 50              # global cap: never run more waves than this
MAX_SUBTASK_EXECUTIONS = 200  # global cap: total run_agent_task invocations


def anthropic_key() -> str:
    return os.environ["ANTHROPIC_API_KEY"]


def synthesis_model() -> str:
    return os.environ.get("ATLAS_SYNTHESIS_MODEL", SYNTHESIS_MODEL)
