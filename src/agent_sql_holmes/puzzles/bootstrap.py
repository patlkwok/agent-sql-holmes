from __future__ import annotations

import argparse

from agent_sql_holmes.config import settings
from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.storage import RuntimePaths


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate and validate a local SQL mystery")
    parser.add_argument("--game-id", type=int, default=0)
    parser.add_argument(
        "--seed",
        help="Optional reproducibility seed. It is stored privately and is not printed.",
    )
    arguments = parser.parse_args()

    runtime_paths = RuntimePaths.from_root(settings.runtime_root)
    manifest, report = build_puzzle(
        arguments.game_id,
        runtime_paths,
        seed=arguments.seed,
    )
    print(
        f"Generated puzzle_{manifest.game_id}.db "
        f"({manifest.plan.family} {manifest.plan.family_version}); "
        f"validation checksum {report.database_checksum[:12]}…"
    )


if __name__ == "__main__":
    main()
