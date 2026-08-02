# Agent SQL Holmes - Evaluation Protocol

## 1. Evaluation units

A **game revision** is one hidden, seeded, immutable two-stage puzzle. At any time
there is one active game revision. Humans and reference agents playing that revision
use the same SQLite database and instructions.

A **run** is one human or agent attempt against a game revision. Runs have independent
timers, stage state, queries, answers, and metrics.

Stage 2 instructions are unavailable until Stage 1 is answered correctly.

## 2. Game lifecycle

On first launch, if no valid active game exists:

1. generate a candidate using the `standard-v1` profile;
2. independently validate uniqueness and leakage requirements;
3. repeat if validation rejects the candidate;
4. assign game ID 0;
5. persist `runtime/puzzles/puzzle_0.db`;
6. save evaluator-only metadata outside the gameplay database;
7. mark game 0 active.

The Reshuffle Game operation follows the same process with a new seed and the next
monotonic game ID. Random candidates rejected by mandatory validation are retried up
to the versioned attempt limit. Activation atomically replaces a private active-game
pointer only after all immutable artifacts are installed. A failed generation leaves
the previous game active. Reshuffling is unavailable during an active run.

The seed, expected answers, hidden Stage 2 instructions, generator labels, and
validation output are never included in agent-visible or human gameplay packages.

### Full-history reset

The human-only Settings action **Clear All History** is not an ordinary reshuffle.
After exact typed confirmation, and only when no run is active, it removes all human
and agent runs, events, leaderboard data, puzzles, manifests, and validation
reports. A replacement puzzle must be generated and validated in staging before
existing data is removed. The replacement becomes game 0, and subsequent reshuffles
resume monotonic numbering from 1. OpenRouter credentials and user preferences are
settings rather than evaluation history and remain intact.

A failed staged generation leaves all existing history and the active game
unchanged. Once committed, a full-history reset is not undoable through the
application.

The commit keeps a local rollback copy until the replacement is fully installed.
All results-database connections are explicitly closed before destructive file
operations. If the process stops or Windows denies a file operation during commit,
the next backend startup restores the newest complete rollback copy before opening
the game repository or results database.

If no rollback copy survives but private manifests remain and every puzzle database
is missing, the backend starts in a restricted recovery mode rather than failing
startup. Gameplay remains unavailable, while Settings and a newly confirmed Clear
All History operation remain available to create a validated replacement Game 0.

## 3. Run lifecycle

1. Select human play or Watch an Agent Play.
2. For a human, record a local display identity.
3. For an agent, select an approved OpenRouter model.
4. Pin the run to the current active game revision.
5. Create fresh run and stage state.
6. Make Stage 1 instructions, schema information, and the controlled SQL interface
   available.
7. Start the server-side wall-clock timer.
8. Record all observable actions and resource usage.
9. Accept Stage 1 answer attempts.
10. On the first correct Stage 1 answer:
    - record Stage 1 completion time;
    - reveal the Stage 2 package;
    - continue the same run and timer.
11. Accept Stage 2 answer attempts.
12. On a correct Stage 2 answer, stop the timer and mark the run successful.
13. On timeout, fatal error, user stop, policy violation, exhausted budget, or
    exhausted answer attempts, terminate with a specific status.
14. Persist the result and complete event trace.

All run outcomes are retained. Only completed successful runs are ranked.

## 4. Timing

Record:

- `run_started_at`;
- `stage_1_completed_at`;
- `stage_2_completed_at`;
- total wall-clock duration;
- Stage 1 wall-clock duration;
- Stage 2 incremental wall-clock duration;
- cumulative OpenRouter request latency for agent runs;
- cumulative SQL execution time.

The timer begins only when Stage 1 instructions and permitted interfaces are ready.
It ends when the correct Stage 2 answer is accepted.

The backend timer is authoritative. Spectator rendering, replay delays, and browser
animation do not affect measured completion time.

## 5. Correctness and answer attempts

A run succeeds only when both stages are answered correctly and in order.

- Stage 2 cannot be requested or submitted before Stage 1 is correct.
- Incorrect Stage 1 attempts reveal no Stage 2 content.
- A correct Stage 1 with missing or incorrect Stage 2 is a partial, unsuccessful
  result.
- Answers use stable person IDs.

The maximum number of attempts per stage is configurable. The first-release default
is three.

Every attempt records:

- stage;
- submitted person ID;
- timestamp;
- correctness;
- agent-visible or human-visible response.

## 6. SQL query accounting

A SQL call is any request to execute SQL through the controlled query operation.

Count:

- successful statements;
- syntax errors;
- read-only or authorization violations;
- timed-out statements;
- statements that exceed result limits.

Do not count:

- task retrieval;
- answer submissions;
- Stage 2 delivery caused by a correct Stage 1 submission;
- event-stream or status transport.

Each request may contain exactly one read-only SQLite statement. SQLite metadata
queries are allowed and count as calls.

Each SQL or answer operation includes a run-scoped request ID. An exact replay
returns the already committed state without adding calls, attempts, or events. A
request ID cannot be reused with different content. Answer operations also include
the intended stage, and stale-stage requests are rejected without consuming an
attempt.

Record:

- total, valid, and invalid calls;
- statement text;
- columns and returned row count;
- returned byte count;
- truncation state;
- execution time;
- structured error category.

Row, byte, and execution-time limits are configurable and fixed for a benchmark
release. Humans and agents receive identical enforcement.

## 7. Reference-agent activity and OpenRouter accounting

The first release runs only the built-in controlled-query reference agent.

Record each model request and response boundary:

- exact model ID;
- benchmark model parameters;
- request start and completion times;
- finish reason;
- proposed structured actions;
- validation errors;
- provider-reported prompt, completion, reasoning, cached, and total tokens when
  available;
- provider-reported cost in OpenRouter credits, whose base currency is US dollars;
- normalized `cost_usd`;
- request error category.

Run totals are sums of the provider-reported per-request values. Store money using a
fixed-precision decimal representation.

The reference agent has no arbitrary Internet, shell, filesystem, or code-execution
tool. OpenRouter web-search and server tools are not enabled.

## 8. Limits

Agent runs have configurable hard limits for:

- wall-clock time;
- SQL calls;
- answer attempts;
- model requests;
- input and output tokens;
- total tokens;
- estimated or reported OpenRouter cost.

Human runs have configurable limits for wall-clock time, SQL calls, and answer
attempts.

Exceeding a hard limit terminates the run with a specific reason.

## 9. Reproducibility

Persist enough evaluator-visible information to reproduce a run:

- benchmark release version;
- case-plan family, renderer, and difficulty-profile versions;
- normalized plan fingerprint;
- hidden seed;
- game ID and database checksum;
- exact model ID;
- reference-agent protocol version;
- model parameters;
- limits;
- source revision when available;
- structured event trace.

Runs compared within a game revision use the same database and clues.

## 10. Leaderboards

Human and agent leaderboards are separate and scoped to a game revision.

Both provide:

- aggregation: Best or Average;
- primary ranking: Completion Time or SQL Calls.

Defaults:

- human: Best by Completion Time;
- agent: Average by Completion Time.

### Best

Group successful runs by human profile or exact agent model configuration and select
one real representative run:

- lowest total time for Completion Time;
- lowest SQL-call count for SQL Calls.

The representative run supplies all displayed metrics. Independent minima from
different runs must not be combined.

### Average

Compute arithmetic means across successful runs only. Always show:

- successful run count;
- total run count;
- failure and termination distribution in the detailed view.

Do not assign capped completion times to failures or silently treat failures as slow
successes.

### Tie-breaking

- Completion Time: fewer SQL calls, then fewer incorrect attempts.
- SQL Calls: lower total time, then fewer incorrect attempts.

Human headline metrics:

- total time;
- SQL calls;
- incorrect answer attempts.

Agent headline metrics additionally include:

- total tokens;
- total cost in US dollars.

## 11. Run history

The Run History page exposes locally stored, non-secret detail for every run and can
filter by:

- game revision;
- human identity or model;
- participant type;
- status;
- date.

A run detail view includes stage timing, SQL calls and results metadata, answer
attempts, model usage, cost, errors, and the observable event timeline.

It must not expose the seed, expected answers before completion, validation reports,
secrets, or hidden chain-of-thought.

## 12. Event trace

The application persists an append-only structured stream including:

- run started;
- instructions delivered;
- concise agent status;
- model request started and completed;
- structured action emitted;
- SQL submitted and completed;
- answer submitted and evaluated;
- Stage 2 unlocked;
- budget warning;
- run completed, stopped, failed, or timed out.

Each event has a monotonic per-run sequence number so a spectator can reconnect,
replay prior events, and resume live updates without changing evaluation timing.
The active-run endpoint supports recovery when browser session state is missing;
incremental event requests use an exclusive `after_sequence` cursor.

## 13. Fairness controls

- One immutable database per game revision.
- Independent stage state for every run.
- No access to prior run traces in model context.
- No answer-bearing filenames, configuration, metadata, or logs.
- Exact model and agent-protocol versions are recorded.
- Only successful runs receive leaderboard ranks.
- Repeated runs are retained and visible rather than silently discarded.
- Infrastructure and OpenRouter failures have explicit statuses.
