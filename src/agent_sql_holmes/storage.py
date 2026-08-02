from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RuntimePaths:
    """Canonical locations for generated, Git-ignored application data."""

    root: Path
    puzzles: Path
    results: Path
    state: Path
    results_database: Path
    state_database: Path
    settings_file: Path
    openrouter_key_file: Path
    active_game_file: Path

    @classmethod
    def from_root(cls, root: Path) -> RuntimePaths:
        resolved_root = root.expanduser().resolve()
        return cls(
            root=resolved_root,
            puzzles=resolved_root / "puzzles",
            results=resolved_root / "results",
            state=resolved_root / "state",
            results_database=resolved_root / "results" / "results.db",
            state_database=resolved_root / "state" / "app.db",
            settings_file=resolved_root / "state" / "settings.json",
            openrouter_key_file=resolved_root / "state" / "openrouter.key",
            active_game_file=resolved_root / "state" / "active_game.json",
        )

    def ensure_directories(self) -> None:
        for directory in (self.puzzles, self.results, self.state):
            directory.mkdir(parents=True, exist_ok=True)

    def puzzle_database(self, game_id: int) -> Path:
        if game_id < 0:
            raise ValueError("game_id must be non-negative")
        return self.puzzles / f"puzzle_{game_id}.db"

    def game_manifest(self, game_id: int) -> Path:
        if game_id < 0:
            raise ValueError("game_id must be non-negative")
        return self.state / f"manifest_{game_id}.json"

    def validation_report(self, game_id: int) -> Path:
        if game_id < 0:
            raise ValueError("game_id must be non-negative")
        return self.state / f"validation_{game_id}.json"
