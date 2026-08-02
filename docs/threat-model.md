# Agent SQL Holmes - Threat Model and Leakage Controls

## 1. Scope and objective

The first release is a local, single-user application bound to loopback by default.
It is not a hosted multi-user service and does not execute arbitrary agent code.

The benchmark must still measure SQL investigation rather than access to expected
answers, hidden Stage 2 instructions, generator internals, prior results, or
unapproved tools.

The principal untrusted inputs are:

- model-generated structured actions and SQL;
- human-submitted SQL;
- browser requests;
- OpenRouter responses and errors.

## 2. Protected assets

- Stage 1 and Stage 2 expected person IDs.
- Stage 2 instructions before Stage 1 completion.
- Puzzle seeds and generator labels.
- Generator source paths and reference-solver output.
- Uniqueness and leakage reports.
- Private game manifests.
- OpenRouter credentials and authorization headers.
- Prior run traces when constructing model context.
- Local host files outside the application's runtime paths.

## 3. Trust boundaries

### Browser boundary

The browser receives only current-run public state and observable events. It never
receives expected answers, hidden Stage 2 content before unlock, seeds, validation
output, or a stored OpenRouter key. A key typed into Settings exists only in the
write-only form and one loopback request body; the field is cleared after submission
and no browser storage is used.

### Controlled SQL boundary

All human and agent SQL is executed through the same server-side read-only operation
against the active immutable puzzle database.

### Reference-agent boundary

The model proposes schema-validated actions. It receives no shell, filesystem,
arbitrary HTTP, code-execution, or direct-database capability.

### OpenRouter boundary

Only the backend makes outbound OpenRouter requests. The key stays in local
environment configuration. Web search, plugins, server tools, and arbitrary proxy
targets are disabled.

### Runtime storage boundary

Generated puzzles, private manifests, results, and state are stored under
Git-ignored `runtime/` paths and never bundled into frontend assets.

## 4. Primary threats and controls

### 4.1 Memorized public solution

A model may know the original SQL Murder Mystery answer.

Control: use original generated people, IDs, records, clue values, decoys, and
answers. The Knight Lab project informs only gameplay structure and approximate
difficulty.

### 4.2 Stage 2 early disclosure

Stage 2 content appears in an initial API response, browser bundle, gameplay
database, log, event, or model prompt.

Controls:

- keep Stage 2 content in evaluator-only runtime data;
- enforce stage state on the server;
- build responses from an explicit agent-visible schema;
- return no partial Stage 2 content after incorrect or malformed requests;
- scan frontend builds, API fixtures, gameplay databases, and observable events.

### 4.3 Database metadata leakage

Answers are encoded in table names, columns, flags, triggers, views, comments,
filenames, IDs, insertion order, or anomalous values.

Controls:

- include gameplay tables and required SQLite metadata only;
- prohibit generator-only columns and database objects;
- randomize IDs and insertion order independently;
- draw relevant and decoy values from common distributions;
- use generic `puzzle_[game_id].db` filenames;
- run automated schema, value-distribution, and predictability checks.

The game ID identifies a revision but must not encode either answer or the hidden
seed.

### 4.4 Prompt-only reshuffling

A reshuffle changes instructions while retaining answer-bearing data.

Control: every reshuffle generates and validates a complete new SQLite database and
atomically switches the active-game pointer. Existing databases are never mutated.

### 4.5 SQL writes or unsafe SQLite features

A user or model modifies the database, attaches another database, loads an
extension, executes multiple statements, or abuses a pragma.

Controls:

- open puzzle databases read-only;
- enforce one statement per request;
- use SQLite authorizer and progress-handler controls;
- disable extension loading;
- reject writes, schema changes, attachment, and prohibited pragmas;
- apply row, byte, and time limits;
- verify database checksums.

SQL safety must not rely only on textual prefix checks.

### 4.6 Unbounded data extraction

A model dumps the database in very large queries.

Control: row and byte limits, timeouts, one statement per call, logging, and
leaderboard SQL-call metrics. Legitimate joins and aggregates remain available.

### 4.7 OpenRouter key disclosure or proxy abuse

The browser, model, logs, or committed files expose the API key, or model output
selects arbitrary remote endpoints.

Controls:

- key exists only in backend environment configuration or a dedicated Git-ignored
  runtime secret file;
- secret-entry endpoints are loopback-only, write-only, and never return the key;
- `.env` and `runtime/` are ignored by Git;
- committed `.env.example` contains placeholders only;
- model actions contain no URL field;
- OpenRouter client uses a fixed base URL;
- headers and errors are redacted;
- model allowlists and budgets are enforced.

### 4.12 Destructive settings actions

A forged, accidental, or concurrent request clears benchmark history or removes the
active puzzle.

Controls:

- bind the settings API to the same loopback-only, same-origin application;
- require an exact typed confirmation phrase;
- reject reset while any run is active;
- stage and validate replacement game 0 before deleting existing artifacts;
- restrict deletion targets to known runtime history paths;
- preserve secret and preference files;
- serialize reset and reshuffle operations;
- explicitly close SQLite handles and recover an interrupted commit from its local
  rollback copy before opening runtime databases at startup;
- show that the operation is permanent and list its scope before confirmation.

### 4.8 Unapproved Internet access

The tested model obtains web results or external tools during a run.

Control: provide only application-defined SQL, answer, status, and finish tools.
Never enable OpenRouter web-search, plugin, or server-tool capabilities for scored
runs.

### 4.9 Prior-run contamination

The model receives earlier SQL, answers, traces, or scratch state for the same game.

Control: create fresh model conversation and run state for every attempt. Run history
is available to the local human operator but is never appended to agent context.

### 4.10 Results tampering or metric inconsistency

Browser timing, animation, duplicate requests, or partial writes corrupt scores.

Controls:

- server-side authoritative timing;
- per-run monotonic event sequence numbers;
- transactional stage transitions and result finalization;
- idempotent handling of duplicate submissions;
- run-scoped request IDs bound to operation content and explicit answer stages;
- metrics derived and reconciled from persisted events;
- UI animation independent from runner execution.

### 4.11 Local network exposure

The application is unintentionally reachable from other machines.

Controls:

- bind to `127.0.0.1` by default;
- use same-origin browser requests;
- disable permissive CORS;
- document any opt-in non-loopback binding as outside first-release guarantees.

## 5. Required automated tests

Release-blocking tests include:

- exactly one candidate per stage across a deterministic seed suite;
- Stage 2 absent from initial packages, wrong-answer responses, events, and frontend
  bundles;
- seed, answers, labels, and validation output absent from gameplay databases;
- same seed and template version reproduce the same logical database and checksum;
- reshuffle creates a new database and never mutates the prior one;
- failed reshuffle leaves the active game unchanged;
- writes, multiple statements, attachment, extensions, and prohibited pragmas fail;
- SQL row, byte, and timeout limits are enforced;
- puzzle database checksum remains unchanged after every run outcome;
- OpenRouter key absent from browser assets, API responses, browser storage, events,
  logs, and tracked files;
- settings responses reveal only key configuration status;
- history reset requires confirmation, fails during an active run, preserves
  settings, deletes all history, and creates a validated game 0;
- unapproved structured actions and URL fields fail validation;
- model context excludes prior-run events and hidden fields;
- Stage 2 state transitions remain correct under duplicate and concurrent requests;
- leaderboard values reconcile with underlying run records;
- runtime databases and `.env` are ignored by Git.

Puzzle correctness and natural-language reachability use the layered validation
contract in `docs/puzzle-validation.md`. LLM certification supplements but never
replaces deterministic uniqueness checks.

## 6. Residual risks

- A model may infer possible Stage 2 evidence from the schema or database before
  seeing its framing. This is acceptable if it cannot obtain the hidden task or
  submit Stage 2 early.
- Local process isolation does not make arbitrary model-generated code safe.
  Consequently no such code executes in the first release.
- A local operator can inspect runtime files and answers. The threat model protects
  the tested model and ordinary gameplay path, not against the machine owner.
- Models and provider routing can change over time. Exact IDs, parameters, usage,
  provider metadata when available, and reference-agent versions must be recorded.
- OpenRouter is an external runtime dependency. Provider outages and latency are
  stored as explicit run outcomes.

## 7. Deferred sandbox threats

Container escape, Docker socket exposure, package installation, arbitrary local
processes, and direct database mounts become relevant only when external agents or a
direct-database mode are introduced. Those features require a separate threat-model
revision before implementation.
