# Agent SQL Holmes - Reference Agent Integration

## 1. First-release scope

The first release includes one application-owned reference-agent implementation
powered by models reached through OpenRouter. Users select a model and watch it play
the same active game through the same visible interface as a human.

The first release does not accept external agents, uploaded code, container images,
local commands, model-generated Python, or direct database access. Those capabilities
require a later sandboxed architecture.

## 2. Reference-agent identity

An agent configuration records:

- stable reference-agent protocol version;
- exact OpenRouter model ID;
- fixed benchmark model parameters;
- supported structured-action schema version;
- default SQL, answer, request, token, cost, and timeout limits.

Leaderboard grouping uses the model ID and reference-agent protocol version. If
benchmark parameters become configurable later, the complete parameter set also
becomes part of the grouping identity.

## 3. Run input

At run start, the agent loop receives only agent-visible information:

- opaque run ID;
- benchmark protocol version;
- Stage 1 instructions;
- table and column schema package;
- current budgets;
- permitted action definitions.

It must not receive:

- game ID if it exposes generation order unnecessarily;
- seed;
- expected answers;
- hidden Stage 2 instructions;
- generator labels;
- validator output;
- evaluator filesystem paths;
- prior run traces;
- OpenRouter credentials.

The database file itself is not model-visible. All SQL goes through the controlled
query operation.

## 4. Sequential stage protocol

At startup, only Stage 1 instructions are included in model state. The exact
OpenRouter model is selected by the human operator immediately before this run and
is revalidated by the backend against OpenRouter's current tool-capable model list.

The agent submits a stable person ID using `submit_stage_1`.

- Incorrect: return a generic incorrect response and remaining-attempt information.
- Correct: record Stage 1 completion and return the Stage 2 package.

Only after that response may the model invoke `submit_stage_2`. Any premature Stage 2
action fails without revealing Stage 2 content.

## 5. Structured actions

The reference agent uses application-executed structured actions:

- `inspect_schema`
- `query_sql`
- `submit_stage_1`
- `submit_stage_2`
- `report_status`
- `finish`

Every action is validated against:

- the action JSON schema;
- current stage;
- remaining budgets;
- permitted operation set;
- query and answer contracts.

The application executes accepted actions and appends normalized observations to
agent state.

`report_status` accepts a short user-visible progress statement. Prompts must not ask
for hidden chain-of-thought. Status length and content are bounded before display and
storage.

## 6. Agent loop

1. Build model input from current instructions, action definitions, and prior
   observable actions and results.
2. Send the request through the backend OpenRouter boundary.
3. Receive one structured tool action.
4. Validate the action.
5. Execute it through the evaluator or controlled query service.
6. append the event and normalized observation;
7. broadcast observable events to the spectator UI;
8. continue until Stage 2 succeeds or a terminal condition occurs.

Parallel tool calls are disabled for the first release so actions remain sequential
and the two-stage protocol is easy to audit.

Malformed or unsupported tool output is recorded and may be returned to the model
for a bounded retry. It never bypasses action validation.

## 7. OpenRouter boundary

The OpenRouter integration is a backend module in the local application. It is a
logical security and accounting boundary even though it is not a separate process in
the first release.

It:

- resolves the key from `OPENROUTER_API_KEY` or the Git-ignored backend secret
  store populated by the local Settings page;
- exposes only models currently reported as tool-capable by OpenRouter;
- optionally restricts that compatibility set with the operator-owned
  `ASH_ALLOWED_OPENROUTER_MODELS` allowlist;
- applies fixed benchmark parameters;
- enforces per-run request, token, timeout, and cost limits;
- records provider-reported usage, latency, finish reason, and cost;
- normalizes provider errors;
- redacts credentials and sensitive headers;
- never accepts an arbitrary target URL;
- never enables OpenRouter web search, plugins, or server tools.

The Settings API accepts a write-only key submission over loopback but never returns
the stored key. The key must not appear in browser assets, browser storage, API
responses, model messages, event traces, or committed files.

The backend exposes a sanitized, compatibility-filtered OpenRouter model list for
human selectors. It calls only the fixed OpenRouter Models endpoint and returns no
credential or authorization metadata. The exact per-run model is revalidated and
recorded when a run starts; the Settings default applies only to optional puzzle
semantic checks.

## 8. Spectator UI contract

Watch an Agent Play uses the ordinary game page in spectator mode. The agent does not
drive the DOM.

The backend emits events that the browser maps to shared UI components:

- a SQL proposal fills the SQL editor;
- query completion fills the results table or error panel;
- an answer proposal fills the relevant answer field;
- answer evaluation updates attempts and stage state;
- Stage 2 unlock displays the newly returned instructions;
- usage events update live token and cost totals;
- completion opens the final evaluation summary.

Spectator controls may stop a run or navigate away. They may not modify the SQL or
answer fields while the run is active.

The browser keeps only the opaque active run ID in session storage. On reload it
recovers that run, or discovers the newest active local run when the session value is
missing. It requests events after the last seen sequence, replays missed events, and
resumes live metrics. UI rendering never blocks agent execution or changes measured
completion time.

## 9. Failure handling

Terminal conditions include:

- successful Stage 2 completion;
- wall-clock timeout;
- SQL-call, answer, request, token, or cost budget exhaustion;
- repeated malformed model actions;
- OpenRouter authentication, rate-limit, provider, or transport failure;
- explicit user stop;
- internal evaluator failure.

Every terminal condition produces a persisted run status and event. Failed runs are
visible in Run History but are not ranked.

## 10. Future external agents and direct database mode

A later release may add registered local containers and direct read-only SQLite
access. At that point the project must define:

- an external agent registration contract;
- immutable container image identity;
- isolated per-run networks and filesystems;
- direct-database tooling;
- scratch-space and process accounting;
- hardened secret and host protection.

Remote agents and arbitrary uploaded code remain outside the first-release scope.
