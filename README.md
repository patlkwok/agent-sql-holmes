# Agent SQL Holmes

Agent SQL Holmes is a local application for comparing how humans and
OpenRouter-powered LLM agents investigate randomized two-stage SQL mysteries.

Its SQL investigation gameplay is based on Knight Lab's SQL Murder Mystery in
[NUKnightLab/sql-mysteries](https://github.com/NUKnightLab/sql-mysteries). Agent
SQL Holmes uses original generated cases, records, answers, text, and visual
design, while adapting that project's clue-driven relational mystery structure for
human and LLM evaluation.

The initial release provides:

- a human-playable SQL mystery;
- **Watch an Agent Play**, using the same visible game interface;
- one active immutable puzzle shared by humans and agents;
- full-database reshuffling at a fixed standard difficulty;
- a controlled read-only SQLite query service;
- at least four structurally distinct deterministic case-plan families;
- separate human and agent leaderboards;
- detailed local run history, model usage, and cost.

Active games survive a browser refresh: the UI resumes the local run from its opaque
run ID and replays events that occurred while the page was unavailable. Historical
runs can be filtered by game, participant, player or model, outcome, and date.

Docker, external agents, direct database access, arbitrary model-generated code, and
hosted multi-user deployment are deferred.

## Repository layout

```text
docs/       benchmark, evaluation, integration, and threat-model contracts
src/        Python backend package
tests/      backend and benchmark tests
frontend/   React and TypeScript application
runtime/    generated puzzles, results, and local state (ignored by Git)
```

The authoritative design is in:

- `docs/benchmark-design.md`
- `docs/evaluation-protocol.md`
- `docs/agent-integration.md`
- `docs/threat-model.md`
- `docs/puzzle-validation.md`

## Install and run locally

Prerequisites:

- Python 3.12 or newer

### Windows (PowerShell)

From the repository root:

```powershell
py -3.12 -m venv .venv
& ".\.venv\Scripts\python.exe" -m pip install .
& ".\.venv\Scripts\agent-sql-holmes.exe"
```

If the `py` launcher is unavailable but `python` is installed and on `PATH`, use
`python -m venv .venv` for the first command.

### macOS and Linux

From the repository root:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
agent-sql-holmes
```

Open `http://127.0.0.1:8000`. The one local process serves both the browser UI and
API and binds to loopback by default. Runtime puzzles, history, and settings are
created beneath the Git-ignored `runtime/` directory in the source checkout. The
launcher discovers that checkout from the current directory, so run it from the
repository root or one of its subdirectories. Stop the application with `Ctrl+C`.

An OpenRouter key is needed only for Watch an Agent Play and optional semantic
checks. Human play, reshuffling, history, and deterministic puzzle validation work
without one.

## Development setup

Frontend development additionally requires Node.js 24 or newer.

On Windows PowerShell, install all development dependencies and rebuild the
packaged UI with:

```powershell
& ".\.venv\Scripts\python.exe" -m pip install -e ".[dev]"
npm.cmd ci --prefix frontend
npm.cmd run build --prefix frontend
```

On macOS or Linux:

```bash
. .venv/bin/activate
python -m pip install -e ".[dev]"
npm ci --prefix frontend
npm run build --prefix frontend
```

`agent-sql-holmes` still runs the complete application in one terminal. For React
hot reload only, run the Vite development server in a second terminal:

```powershell
npm.cmd run dev --prefix frontend
```

On macOS or Linux, use `npm run dev --prefix frontend` instead.

Run backend checks with:

```powershell
& ".\.venv\Scripts\python.exe" -m pytest
& ".\.venv\Scripts\python.exe" -m ruff check src tests
```

On macOS or Linux, use `python -m pytest` and
`python -m ruff check src tests` from the activated virtual environment.

Generate and independently validate a local puzzle with:

```powershell
& ".\.venv\Scripts\python.exe" -m agent_sql_holmes.puzzles.bootstrap --game-id 0
```

On macOS or Linux, replace the interpreter path with `python` from the activated
virtual environment.

The generated database is `runtime/puzzles/puzzle_0.db`; its private manifest and
validation report are kept under `runtime/state/`. The command refuses to overwrite
an existing game revision.

The generator cycles through four structurally distinct case-plan families so
adjacent reshuffles do not reuse the same normalized investigation path. Every
puzzle receives deterministic schema, uniqueness, clue-contribution, leakage, and
controlled-query validation before activation.

The optional semantic check uses the selected OpenRouter model to attempt the new
puzzle through the reference-agent interface. Its trace, usage, and cost are stored
in history but excluded from leaderboards. This diagnostic supplements rather than
replaces the deterministic proof.

## Local secrets

The OpenRouter key can be entered on the local Settings page or provided through
`OPENROUTER_API_KEY` in `.env`. The Settings page stores its write-only copy under
`runtime/state/`; the backend never returns it to the browser. Never commit `.env`
or anything under `runtime/`.

By default, the model selectors show every currently available tool-capable model
returned by OpenRouter. Set `ASH_ALLOWED_OPENROUTER_MODELS` to a comma-separated
list of exact model IDs when a release or experiment needs a narrower allowlist.

## License

Agent SQL Holmes is released under the [MIT License](LICENSE).
