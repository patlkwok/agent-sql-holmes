from __future__ import annotations

from decimal import Decimal

BENCHMARK_PROTOCOL_VERSION = "controlled-sql-v1"
REFERENCE_AGENT_PROTOCOL_VERSION = "reference-agent-v1"
ACTION_SCHEMA_VERSION = "reference-actions-v1"

MODEL_PARAMETERS = {
    "temperature": 0,
    "max_tokens": 2_048,
    "tool_choice": "auto",
    "parallel_tool_calls": False,
}

MAX_MODEL_REQUESTS = 24
MAX_PROMPT_TOKENS = 80_000
MAX_COMPLETION_TOKENS = 20_000
MAX_TOTAL_TOKENS = 100_000
MAX_COST_USD = Decimal("10")
AGENT_WALL_CLOCK_SECONDS = 900
HUMAN_WALL_CLOCK_SECONDS = 3_600

