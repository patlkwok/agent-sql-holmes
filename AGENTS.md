# Agent SQL Holmes - Codex Instructions

## Source of truth

Before making architectural or behavioral changes, read:

1. `docs/benchmark-design.md`
2. `docs/evaluation-protocol.md`
3. `docs/agent-integration.md`
4. `docs/threat-model.md`
5. `docs/puzzle-validation.md`

These documents define the benchmark semantics. Do not silently change them.

## Core invariants

- Every game revision has exactly two sequential stages.
- Stage 2 instructions remain absent until Stage 1 is answered correctly.
- Each stage has exactly one valid stable-person-ID solution.
- At any time one fixed game revision is active; humans and agents use the same
  immutable puzzle database.
- Reshuffling generates and validates a whole new database. It never mutates a
  database or changes only the prompt.
- Generation is deterministic from a hidden seed and independently validated.
- The first release provides SQL only through the controlled read-only query service.
- Humans and the built-in reference agent use identical query and answer semantics.
- The reference model receives no shell, filesystem, arbitrary HTTP, direct database,
  or code-execution capability.
- OpenRouter is reached only by the local backend. A key may enter through the
  write-only loopback Settings form, but stored credentials are never returned to
  the browser, persisted in browser storage, or sent to model context.
- Expected answers, generator labels, seeds, validation output, evaluator internals,
  and prior-run traces must not be visible to the tested model.
- Human and agent leaderboards are separate and scoped to a game revision.
- All run outcomes are stored locally; only successful runs are ranked.
- Clear All History requires exact human confirmation, preserves settings, deletes
  every evaluation artifact, and begins a new history epoch at game ID 0.

## First-release boundaries

- Local, single-user application bound to loopback by default.
- Built-in OpenRouter reference agent only.
- One schema, at least four structurally distinct deterministic case-plan families,
  and `standard-v1` difficulty.
- No Docker requirement.
- No external or uploaded agents.
- No direct-database mode.
- No model-generated Python or shell execution.
- No Internet hosting, public leaderboard, or multi-user accounts.

## Working rules

- Keep puzzle databases immutable and under
  `runtime/puzzles/puzzle_[game_id].db`.
- Any future runtime filename containing a game ID must separate the resource name
  and numeric ID with an underscore, for example `manifest_12.json`.
- Assign monotonically increasing game IDs starting at 0 within a history epoch.
  Only an explicit Clear All History operation may delete that epoch and restart at
  game ID 0.
- Keep all generated databases, private manifests, state, results, and secrets out of
  source control.
- Use stable person IDs for answers; names are informational.
- Treat uniqueness, stage-gate leakage, SQL safety, and reproducibility tests as
  release-blocking.
- Treat query-plan diversity and cross-game strategy reuse tests as release-blocking.
- Add automated tests for every benchmark invariant.
- Do not expose hidden model reasoning. Log observable actions, SQL, results,
  concise status, timing, usage, and cost.
- Keep spectator rendering outside authoritative timing.
- Store complete run-level metrics even when a run fails; do not rank failures.
- Run relevant tests before declaring a task complete.

## Change discipline

When a requirement is ambiguous:

1. preserve the invariants above;
2. prefer the smallest local-first implementation;
3. record material assumptions in the relevant design document or an architecture
   decision record;
4. do not invent easier benchmark rules;
5. do not implement deferred sandboxed features without first revising the design
   and threat model.
