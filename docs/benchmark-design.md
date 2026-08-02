# Agent SQL Holmes - Benchmark and Product Design

## 1. Purpose

Agent SQL Holmes is a local, single-user application for comparing how humans and
LLM-powered reference agents investigate relational data with SQL. It combines:

- a human-playable browser mystery;
- a spectator mode called **Watch an Agent Play**;
- deterministic, randomized two-stage puzzle generation;
- a controlled read-only SQL service shared by humans and agents;
- separate human and agent leaderboards;
- detailed local run history;
- OpenRouter-backed model selection.

The source code and local run instructions are intended for publication in a GitHub
repository. The first release is not an Internet-hosted service.

The gameplay and difficulty should resemble the investigation structure of
NUKnightLab's SQL Murder Mystery: the player begins with a narrative incident clue,
locates records in a relational database, follows evidence across several tables,
and eventually identifies both a direct culprit and a second principal. Agent SQL
Holmes uses original generated data, text, answers, and visual design.

## 2. Core game model

Each game revision is one immutable, generated puzzle with exactly two sequential
stages.

### Stage 1

The human or agent receives the initial mystery instructions and investigates the
active database to identify one unique person.

### Stage transition

The Stage 1 answer must be submitted as a stable person ID.

- An incorrect answer does not reveal any Stage 2 content.
- The first correct answer records Stage 1 completion time.
- Only then does the server return the Stage 2 instruction package.
- Stage 1 and Stage 2 cannot be completed in parallel.

The database may contain evidence relevant to both stages, but it must not contain
the hidden Stage 2 framing, answer, or instructions.

### Stage 2

The revealed instructions direct a further investigation that identifies one unique
Stage 2 person. In every first-release family, the revealed package directs the
investigator to query the Stage 1 person's interview record; the
generated Stage 2 clue values remain in that transcript rather than being copied
into the instruction prompt. The correct Stage 2 submission completes the run.

Display names are informational. Stable person IDs are authoritative because names
may be duplicated.

## 3. Game revisions and reshuffling

At any point there is exactly one active game revision. All human and agent runs
started while that revision is active use the same database and instruction
packages.

The active database is stored as:

`runtime/puzzles/puzzle_[game_id].db`

The first successfully generated game has `game_id = 0`. Within one history epoch,
IDs increase monotonically, are assigned only after successful generation and
validation, and are never reused. The confirmed Clear All History operation deletes
the epoch and begins a new one at game 0.

The **Reshuffle Game** action:

1. generates a candidate from a new hidden seed;
2. builds a complete new SQLite database;
3. independently validates both stages and leakage requirements;
4. retries without changing the active game if the candidate is invalid;
5. saves the new immutable database;
6. atomically makes the new game revision active;
7. archives the previous game and its leaderboards.

Reshuffling is disabled while a run is active. It never changes a database in place
and never merely changes the initial prompt.

Primary leaderboards are scoped to one game revision. Historical games and their
results remain viewable separately.

## 4. Puzzle schema, case plans, and standard difficulty

The first release has one schema, at least four structurally distinct deterministic
case-plan families, and one internal difficulty profile named `standard-v1`. There
is no user-facing difficulty selector.

The schema should include the equivalent of:

- crime or incident reports;
- people and addresses;
- driver or vehicle records;
- interviews;
- memberships;
- membership check-ins;
- public event attendance;
- income or employment records;
- relationships when required by the template.

Each case-plan family should create an investigation path similar in complexity to
the SQL Murder Mystery:

- a narrative incident is the entry point;
- intermediate clues initially match multiple records;
- witnesses or evidence lead to interview text;
- several relational hops are required;
- exact matching, partial matching, ranges, sorting, and joins are useful;
- plausible near-match decoys exist;
- no individual clue trivially reveals the final answer;
- Stage 1 and Stage 2 require distinct combinations of evidence.

Case plans vary more than values and prose. Across the first-release families they
must vary:

- crime or incident family;
- clue-bearing record types;
- relevant table subsets;
- relational paths and join order;
- predicate and aggregation types;
- location and ordering of clues;
- Stage 1-to-Stage 2 narrative relationship;
- decoy construction strategy.

The initial release cycles game IDs through four versioned families:

- `witness-membership`: membership, check-in, and partial-plate evidence leads to
  an event/income/vehicle organizer search;
- `employment-event`: employment, dated attendance, and appearance lead through a
  relationship to vehicle and income evidence;
- `address-ledger`: address, income, and attendance lead to an
  employment/membership/appearance search;
- `relationship-checkin`: a named relationship, plate suffix, and income lead to
  membership check-in aggregation and employment evidence.

The family choice is deterministic from the monotonically increasing game ID, and
the family realization is deterministic from the hidden seed. This guarantees that
adjacent reshuffles use different families. The generator realizes each plan with
new records and renders it through typed prose templates. Each family also has a
distinct incident type, location class, and opening narrative so structural changes
are visible without exposing the private family identifier. A reshuffle must not be
solvable by applying the immediately previous game's normalized SQL skeleton with
only literal substitutions.

Difficulty parameters may become configurable later. The generator and validator
should nevertheless record evaluator-only statistics such as required tables,
relational hops, predicate types, candidate counts, decoy counts, and a normalized
plan fingerprint so `standard-v1` can be kept consistent across releases.

## 5. Generation and validation

Every generated puzzle must:

- be deterministic from a seed and template version;
- contain exactly one valid solution per stage;
- require a meaningful SQL investigation;
- include plausible decoys and irrelevant records;
- avoid answer markers and construction artifacts;
- work unchanged for human and reference-agent play.
- be structurally distinct enough from the immediately previous active game;
- contribute to the required plan diversity across the release seed suite.

Randomized elements include the compatible case plan, crime family, relevant table
paths, predicate types, clue carriers, people, stable IDs, names, dates, locations,
reports, interviews, memberships, attendance, vehicles, licenses, income,
employment, relationships, clue values, clue order, decoys, row insertion order,
and answers.

Generation produces two physically separate artifact classes:

- **gameplay artifact:** the immutable SQLite database and public Stage 1 package;
- **evaluator-only data:** seed, expected IDs, hidden Stage 2 package, generator
  metadata, checksums, and validation output.

An independent reference solver must enumerate candidates using only the evidence
and clue values available at the relevant stage. It must not use expected answers,
generator labels, insertion positions, or answer-bearing metadata.

The complete layered proof, controlled-API reachability checks, natural-language
template certification, and rejection policy are defined in
`docs/puzzle-validation.md`.

For each candidate game:

1. solve Stage 1 from the Stage 1 package and gameplay database;
2. require exactly one Stage 1 candidate;
3. make the Stage 2 package available to the validator;
4. solve Stage 2 from information legitimately available after the gate;
5. require exactly one Stage 2 candidate;
6. run contradiction, accessibility, triviality, and leakage checks;
7. reject the candidate if any release-blocking check fails.

## 6. Shared human and agent interface

The human game and reference agent use the same controlled query and answer
services. Required UI elements are:

- current game and stage;
- mystery instructions;
- schema diagram or browser;
- SQL editor;
- Run Query action;
- tabular results;
- structured SQL errors;
- Stage 1 answer submission;
- a locked Stage 2 area before Stage 1 completion;
- Stage 2 instructions and answer submission after unlock;
- live run metrics;
- completion feedback.

The home page provides:

- **Play the Mystery**;
- **Watch an Agent Play**;
- current-game human leaderboard;
- current-game agent leaderboard;
- **Reshuffle Game**;
- game and run history;
- a human-operated **Settings** page.

### Human controller

The browser sends the human's SQL and answer actions to the server.

### Agent controller

The backend runs the reference-agent loop. The browser is a spectator and renders
the resulting event stream through the same editor, results, answer, stage, and
metric components used for human play. The model does not automate the browser.

Agent-mode inputs are normally read-only to the viewer. Concise model status may be
shown, but hidden chain-of-thought must not be requested, displayed, or stored.

Presentation animation must not delay the evaluated agent. Timing is measured by
the backend. Stored events may later be replayed at an arbitrary display speed.
The browser stores only the opaque active run ID in session storage and resumes an
interrupted view by requesting events after its last observed sequence.

## 7. Controlled SQL contract

The first release supports only the controlled-query benchmark:

- one read-only SQLite statement per call;
- every call counts, including syntax errors, rejected statements, and timeouts;
- answer submissions do not count as SQL calls;
- schema metadata access is allowed and counts when performed through SQL;
- result row and byte limits apply;
- query execution time is bounded;
- multiple answer attempts are allowed up to a configured limit;
- Stage 2 operations reject requests before Stage 1 succeeds.
- SQL and answer requests carry stable request IDs. Replaying an identical request
  is idempotent, while reusing its ID for different content is rejected.
- Answer requests identify their intended stage so a delayed Stage 1 request cannot
  be interpreted as a Stage 2 attempt.

Humans and agents use identical SQL enforcement and accounting. The SQLite database
remains immutable.

Direct database access, model-generated Python or shell execution, Docker isolation,
and the prior Version 2 concept are deferred until a later release with a real
sandbox.

## 8. Reference agent and OpenRouter

The built-in reference agent is the only agent implementation in the first release.
After clicking **Watch an Agent Play**, the user selects an approved, tool-capable
OpenRouter model for that run. The backend rechecks current model availability and
tool support before starting it.
Benchmark model parameters are fixed initially.

The agent follows a model-action-observation loop with actions such as:

- `inspect_schema`;
- `query_sql`;
- `submit_stage_1`;
- `submit_stage_2`;
- `report_status`;
- `finish`.

Every action is schema-validated and stage-validated before execution.

The local backend is the controlled OpenRouter gateway boundary. It:

- reads the OpenRouter key from local environment configuration or the
  Git-ignored local secret store populated through Settings;
- never returns a stored key to the browser or sends it to model context;
- allows only configured models;
- does not enable web search or arbitrary remote tools;
- enforces request, token, timeout, and cost budgets;
- records provider-reported usage and cost;
- redacts secrets from logs and errors.

The model receives only instructions, prior observable actions, and tool
observations. It receives no shell, filesystem, database file, arbitrary HTTP tool,
seed, answer, or evaluator data.

## 9. Runs, metrics, and event history

Every human or agent attempt is a separate run pinned to one immutable game
revision. All successful, failed, stopped, and timed-out runs are saved in the
Git-ignored results database.

Per-run records include:

- participant type and display identity;
- game ID, database checksum, and benchmark versions;
- model ID, reference-agent version, and fixed model parameters when applicable;
- Stage 1 and Stage 2 correctness and timestamps;
- total and per-stage wall-clock duration;
- SQL call count and query events;
- incorrect answer attempts;
- termination status and reason;
- observable event trace.

Agent runs additionally include model requests, prompt tokens, completion tokens,
reasoning and cached tokens when reported, total tokens, latency, and total cost in
US dollars.

The event trace records observable actions and results but excludes secrets,
expected answers, evaluator internals, and hidden model reasoning.

## 10. Leaderboards

Human and agent leaderboards are separate and scoped to a game revision. Only
successfully completed runs receive ranked positions. All runs remain available on
the Run History page.

Both leaderboards support:

- aggregation switch: **Best** or **Average**;
- ranking switch: **Completion Time** or **SQL Calls**.

Default aggregation is Best for humans and Average for agents.

For Best mode, one actual run supplies the displayed row:

- time ranking selects the fastest successful run;
- SQL ranking selects the successful run with the fewest SQL calls.

Metrics from different runs must never be combined into a synthetic best run.

Average mode uses successful runs only and shows successful-run count and total-run
count for context. Failures are reported separately and are never converted into
artificial completion times.

Tie-breaking:

- time ranking: fewer SQL calls, then fewer incorrect attempts;
- SQL ranking: lower completion time, then fewer incorrect attempts.

Human headline metrics are total time, SQL calls, and incorrect attempts. Agent
headline metrics add total tokens and total cost in US dollars.

## 11. Local storage

Generated and user-specific data lives under `runtime/`, which is excluded from Git:

```text
runtime/
  puzzles/
    puzzle_0.db
    puzzle_1.db
  results/
    results.db
  state/
    active_game.json
    app.db
```

Puzzle databases are shared by all runs for their game revision. They are not
copied per run. Evaluator-only manifests may be stored in the state database or a
separate ignored private runtime path, but never in gameplay databases or frontend
assets. `active_game.json` is an atomically replaced commit pointer; a revision is
not active until its database, manifest, and validation report are all installed.

### Local settings

The human operator can configure:

- an OpenRouter API key;
- a default OpenRouter model for optional semantic puzzle validation;
- whether the corresponding optional integration is available.

The model selectors are populated from OpenRouter's model list through the backend's
fixed OpenRouter boundary. The browser never calls an arbitrary remote URL. Model
availability is checked again when a model is used, and every scored or certification
run records the exact model ID rather than a moving display name.

The API key field is write-only. The browser submits a new value over the loopback
application API, clears the field immediately, and never stores it in browser
storage. The backend stores it in a dedicated Git-ignored runtime secret file with
owner-only permissions where the platform supports them. Settings responses expose
only whether a key is configured. `OPENROUTER_API_KEY` remains a supported
environment-only alternative and is never overwritten by the UI.

The Settings page also provides **Clear All History**. This operation:

1. is unavailable while any run is active;
2. requires the exact typed confirmation `CLEAR ALL HISTORY`;
3. stages and validates a fresh puzzle before changing current data;
4. deletes every human and agent run, leaderboard record, event trace, puzzle
   revision, private manifest, and validation report;
5. creates a new active puzzle with `game_id = 0`;
6. preserves the OpenRouter key and non-history preferences.

The reset is intentionally destructive and cannot be undone by the application.

## 12. First-release scope

Included:

- local single-user application bound to loopback by default;
- one standard schema and at least four structurally distinct deterministic
  two-stage case-plan families;
- deterministic generation and independent validation;
- one fixed active game shared by humans and agents;
- full-database reshuffling and archived game history;
- human play and Watch an Agent Play;
- controlled read-only SQL only;
- OpenRouter-powered built-in reference agent;
- separate leaderboards and detailed run history;
- timing, SQL, answer, token, latency, and cost metrics;
- leakage, uniqueness, reproducibility, and immutability tests.

Deferred:

- Internet-hosted or multi-user deployment;
- Docker and hardened untrusted-code isolation;
- external or uploaded agents;
- direct database access and arbitrary code execution;
- difficulty selection;
- additional schemas, difficulty levels, or unbounded free-form case generation;
- public leaderboards;
- distributed scheduling.

## 13. Non-goals

The first release is not intended to teach introductory SQL, execute arbitrary
model-generated code, support unrestricted tools or Internet access, provide
production multi-tenant security, or expose hidden answers and evaluator internals.
