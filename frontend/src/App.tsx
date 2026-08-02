import { useEffect, useMemo, useState } from "react";

type PublicSettings = {
  api_key_configured: boolean;
  api_key_source: "settings" | "environment" | "none";
  default_validation_model: string;
  semantic_validation_enabled: boolean;
};

type OpenRouterModel = {
  id: string;
  name: string;
  context_length: number | null;
  prompt_price: string | null;
  completion_price: string | null;
  tool_capable: boolean;
};

type GameSummary = {
  game_id: number;
  difficulty: string;
  schema_version: string;
  active_runs: number;
};

type HistoricalGame = Omit<GameSummary, "active_runs">;

type LeaderboardRow = {
  rank: number;
  identity: string;
  configuration_id: string;
  successful_runs: number;
  total_runs: number;
  duration_ms: number;
  sql_calls: number;
  incorrect_attempts: number;
  total_tokens: number;
  cost_usd: string;
};

type LeaderboardResponse = {
  rows: LeaderboardRow[];
};

type RunSummary = {
  run_id: string;
  game_id: number;
  participant_type: "human" | "agent";
  display_name: string;
  model_id: string | null;
  run_purpose: "benchmark" | "semantic_validation";
  rank_eligible: boolean;
  status: "active" | "completed" | "failed";
  termination_reason: string | null;
  started_at: string;
  completed_at: string | null;
  duration_ms: number | null;
  stage_1_duration_ms: number | null;
  stage_2_duration_ms: number | null;
  sql_calls: number;
  sql_execution_ms: number;
  incorrect_attempts: number;
  total_tokens: number;
  cost_usd: string;
};

type RunEvent = {
  sequence: number;
  type: string;
  payload: Record<string, unknown>;
  created_at: string;
};

type RunSnapshot = {
  run_id: string;
  game_id: number;
  participant_type: "human" | "agent";
  display_name: string;
  model_id: string | null;
  run_purpose: "benchmark" | "semantic_validation";
  rank_eligible: boolean;
  status: "active" | "completed" | "failed";
  termination_reason: string | null;
  current_stage: number;
  stage_2_unlocked: boolean;
  instructions: string;
  schema: Record<string, string[]>;
  metrics: {
    duration_ms: number;
    stage_1_duration_ms: number | null;
    stage_2_duration_ms: number | null;
    sql_calls: number;
    invalid_sql_calls: number;
    sql_execution_ms: number;
    incorrect_attempts: number;
    model_requests: number;
    model_latency_ms: number;
    total_tokens: number;
    cost_usd: string;
  };
  events: RunEvent[];
};

type RunEventResponse = {
  run: Omit<RunSnapshot, "events">;
  events: RunEvent[];
};

const CLEAR_HISTORY_PHRASE = "CLEAR ALL HISTORY";
const ACTIVE_RUN_STORAGE_KEY = "agent-sql-holmes.active-run-id";

async function apiJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });
  const payload: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail =
      typeof payload === "object" &&
      payload !== null &&
      "detail" in payload &&
      typeof payload.detail === "string"
        ? payload.detail
        : `Request failed (${response.status})`;
    throw new Error(detail);
  }
  return payload as T;
}

function LeaderboardPreview({
  gameId,
  participantType,
}: {
  gameId: number;
  participantType: "human" | "agent";
}) {
  const [aggregation, setAggregation] = useState<"best" | "average">(
    participantType === "human" ? "best" : "average",
  );
  const [ranking, setRanking] = useState<"time" | "sql_calls">("time");
  const [rows, setRows] = useState<LeaderboardRow[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    const query = new URLSearchParams({
      participant_type: participantType,
      aggregation,
      ranking,
    });
    void apiJson<LeaderboardResponse>(
      `/api/games/${gameId}/leaderboard?${query}`,
    )
      .then((response) => {
        setRows(response.rows);
        setError("");
      })
      .catch((loadError: unknown) => {
        setError(
          loadError instanceof Error
            ? loadError.message
            : "Could not load the leaderboard.",
        );
      });
  }, [aggregation, gameId, participantType, ranking]);

  const title =
    participantType === "human" ? "Human leaderboard" : "Agent leaderboard";
  return (
    <section className="leaderboard-card" aria-labelledby={`${title}-heading`}>
      <div className="leaderboard-heading">
        <div>
        <p className="eyebrow">Game #{gameId}</p>
        <h2 id={`${title}-heading`}>{title}</h2>
        </div>
        <div className="leaderboard-controls">
          <label>
            Summary
            <select
              value={aggregation}
              onChange={(event) =>
                setAggregation(event.target.value as "best" | "average")
              }
            >
              <option value="best">Best</option>
              <option value="average">Average</option>
            </select>
          </label>
          <label>
            Rank by
            <select
              value={ranking}
              onChange={(event) =>
                setRanking(event.target.value as "time" | "sql_calls")
              }
            >
              <option value="time">Time</option>
              <option value="sql_calls">SQL calls</option>
            </select>
          </label>
        </div>
      </div>
      {error ? (
        <p className="query-error">{error}</p>
      ) : rows.length === 0 ? (
        <p className="empty-state">No completed runs yet.</p>
      ) : (
        <div className="table-scroll leaderboard-table">
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>{participantType === "human" ? "Player" : "Model"}</th>
                <th>Time</th>
                <th>SQL</th>
                <th>Wrong</th>
                {participantType === "agent" && <th>Tokens / cost</th>}
                <th>Runs</th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, 8).map((row) => (
                <tr key={row.configuration_id}>
                  <td>{row.rank}</td>
                  <td>{row.identity}</td>
                  <td>{formatDuration(row.duration_ms)}</td>
                  <td>{formatMetric(row.sql_calls)}</td>
                  <td>{formatMetric(row.incorrect_attempts)}</td>
                  {participantType === "agent" && (
                    <td>
                      {formatMetric(row.total_tokens)} / $
                      {Number(row.cost_usd).toFixed(4)}
                    </td>
                  )}
                  <td>
                    {row.successful_runs}/{row.total_runs}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

type HomePageProps = {
  openSettings: () => void;
  game: GameSummary | null;
  starting: boolean;
  error: string;
  startHuman: (displayName: string) => void;
  startAgent: (modelId: string) => Promise<boolean>;
  openHistory: () => void;
  reshuffle: () => void;
};

function HomePage({
  openSettings,
  game,
  starting,
  error,
  startHuman,
  startAgent,
  openHistory,
  reshuffle,
}: HomePageProps) {
  const [displayName, setDisplayName] = useState("Local Player");
  const [agentPickerOpen, setAgentPickerOpen] = useState(false);

  return (
    <main>
      <nav className="top-nav" aria-label="Application">
        <span>Local benchmark</span>
        <button type="button" className="text-button" onClick={openSettings}>
          Settings
        </button>
      </nav>

      <header className="hero">
        <p className="eyebrow">A relational mystery</p>
        <h1>Agent SQL Holmes</h1>
        <p className="hero-copy">
          Investigate the current mystery yourself, or watch an LLM follow the
          evidence one query at a time.
        </p>
      </header>

      <section className="current-game" aria-labelledby="current-game-heading">
        <div>
          <p className="eyebrow">Active mystery</p>
          <h2 id="current-game-heading">
            {game ? `Game #${game.game_id}` : "Loading game..."}
          </h2>
          <p>Standard difficulty · two sequential stages</p>
        </div>
        <div className="play-controls">
          <label>
            Human display name
            <input
              value={displayName}
              maxLength={80}
              onChange={(event) => setDisplayName(event.target.value)}
            />
          </label>
          <div className="actions">
            <button
              type="button"
              className="primary"
              disabled={starting || !game}
              onClick={() => startHuman(displayName)}
            >
              Play the Mystery
            </button>
            <button
              type="button"
              className="secondary"
              disabled={starting || !game}
              onClick={() => setAgentPickerOpen(true)}
            >
              Watch an Agent Play
            </button>
          </div>
        </div>
      </section>

      {error && (
        <div className="notice notice-error home-error" role="alert">
          {error}
        </div>
      )}

      <section className="leaderboards" aria-label="Leaderboards">
        {game && (
          <>
            <LeaderboardPreview gameId={game.game_id} participantType="human" />
            <LeaderboardPreview gameId={game.game_id} participantType="agent" />
          </>
        )}
      </section>

      <footer>
        <button type="button" className="text-button" onClick={openHistory}>
          View Game History
        </button>
        <button
          type="button"
          className="text-button"
          disabled={starting || !game || game.active_runs > 0}
          onClick={reshuffle}
        >
          {starting ? "Generating..." : "Reshuffle Game"}
        </button>
      </footer>
      {agentPickerOpen && (
        <AgentModelPicker
          busy={starting}
          startError={error}
          startAgent={startAgent}
          close={() => setAgentPickerOpen(false)}
        />
      )}
    </main>
  );
}

function AgentModelPicker({
  busy,
  startError,
  startAgent,
  close,
}: {
  busy: boolean;
  startError: string;
  startAgent: (modelId: string) => Promise<boolean>;
  close: () => void;
}) {
  const [models, setModels] = useState<OpenRouterModel[]>([]);
  const [selectedModel, setSelectedModel] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void apiJson<{ models: OpenRouterModel[] }>("/api/openrouter/models")
      .then((response) => {
        if (active) {
          setModels(response.models.filter((model) => model.tool_capable));
          setError("");
        }
      })
      .catch((loadError: unknown) => {
        if (active) {
          setError(
            loadError instanceof Error
              ? loadError.message
              : "Could not load OpenRouter models.",
          );
        }
      })
      .finally(() => {
        if (active) {
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, []);

  async function begin() {
    setError("");
    if (await startAgent(selectedModel)) {
      close();
    }
  }

  return (
    <div className="modal-backdrop" role="presentation">
      <section
        className="agent-picker"
        role="dialog"
        aria-modal="true"
        aria-labelledby="agent-picker-heading"
      >
        <p className="eyebrow">Reference agent</p>
        <h2 id="agent-picker-heading">Choose an OpenRouter model</h2>
        <p className="field-help">
          The exact model ID will be recorded with this evaluated run. Only models
          advertising tool support are available.
        </p>
        <label>
          Model
          <select
            value={selectedModel}
            disabled={loading || busy}
            onChange={(event) => setSelectedModel(event.target.value)}
          >
            <option value="">
              {loading ? "Loading models..." : "Select a model"}
            </option>
            {models.map((model) => (
              <option value={model.id} key={model.id}>
                {model.name} — {model.id}
              </option>
            ))}
          </select>
        </label>
        {(error || startError) && (
          <div className="notice notice-error picker-error" role="alert">
            {error || startError}
          </div>
        )}
        <div className="actions modal-actions">
          <button type="button" className="secondary" disabled={busy} onClick={close}>
            Cancel
          </button>
          <button
            type="button"
            className="primary"
            disabled={busy || loading || !selectedModel}
            onClick={() => void begin()}
          >
            {busy ? "Starting..." : "Watch this model"}
          </button>
        </div>
      </section>
    </div>
  );
}

function formatDuration(durationMs: number) {
  const seconds = Math.floor(durationMs / 1000);
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

function formatMetric(value: number) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function renderCell(value: unknown) {
  if (value === null) {
    return "NULL";
  }
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function GamePage({
  initialRun,
  leaveGame,
}: {
  initialRun: RunSnapshot;
  leaveGame: () => void;
}) {
  const [run, setRun] = useState(initialRun);
  const [sql, setSql] = useState(
    "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name;",
  );
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");
  const lastEventSequence = run.events.at(-1)?.sequence ?? 0;

  useEffect(() => {
    if (run.status !== "active") {
      window.sessionStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
      return;
    }
    const timer = window.setInterval(() => {
      void apiJson<RunEventResponse>(
        `/api/runs/${run.run_id}/events?after_sequence=${lastEventSequence}`,
      )
        .then((response) => {
          setRun((current) => {
            const knownSequence = current.events.at(-1)?.sequence ?? 0;
            const newEvents = response.events.filter(
              (event) => event.sequence > knownSequence,
            );
            return {
              ...response.run,
              events: [...current.events, ...newEvents],
            };
          });
        })
        .catch((pollError: unknown) => {
          setError(
            pollError instanceof Error ? pollError.message : "Could not refresh run.",
          );
        });
    }, 900);
    return () => window.clearInterval(timer);
  }, [lastEventSequence, run.run_id, run.status]);

  const latestQuery = useMemo(
    () =>
      [...run.events].reverse().find((event) => event.type === "sql_completed"),
    [run.events],
  );
  const latestAnswer = useMemo(
    () =>
      [...run.events].reverse().find((event) => event.type === "answer_evaluated"),
    [run.events],
  );
  const latestStatus = useMemo(
    () => [...run.events].reverse().find((event) => event.type === "agent_status"),
    [run.events],
  );
  const visibleSql =
    run.participant_type === "agent" && typeof latestQuery?.payload.sql === "string"
      ? latestQuery.payload.sql
      : sql;
  const visibleAnswer =
    run.participant_type === "agent" &&
    typeof latestAnswer?.payload.person_id === "number"
      ? String(latestAnswer.payload.person_id)
      : answer;
  const queryColumns = Array.isArray(latestQuery?.payload.columns)
    ? latestQuery.payload.columns.map(String)
    : [];
  const queryRows = Array.isArray(latestQuery?.payload.rows)
    ? (latestQuery.payload.rows as unknown[][])
    : [];

  async function executeQuery() {
    setBusy(true);
    setError("");
    setFeedback("");
    try {
      setRun(
        await apiJson<RunSnapshot>(`/api/runs/${run.run_id}/query`, {
          method: "POST",
          body: JSON.stringify({ sql, request_id: crypto.randomUUID() }),
        }),
      );
    } catch (queryError) {
      setError(
        queryError instanceof Error ? queryError.message : "The query could not run.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function submitAnswer() {
    const personId = Number(answer);
    if (!Number.isInteger(personId)) {
      setError("Enter a numeric stable person ID.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const response = await apiJson<{
        correct: boolean;
        completed: boolean;
        run: RunSnapshot;
      }>(`/api/runs/${run.run_id}/answer`, {
          method: "POST",
          body: JSON.stringify({
            person_id: personId,
            stage: run.current_stage,
            request_id: crypto.randomUUID(),
          }),
      });
      setRun(response.run);
      setAnswer("");
      setFeedback(
        response.completed
          ? "Mystery solved."
          : response.correct
            ? "Correct. Stage 2 is now unlocked."
            : "Incorrect person ID.",
      );
    } catch (answerError) {
      setError(
        answerError instanceof Error
          ? answerError.message
          : "The answer could not be submitted.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function stopAndLeave() {
    if (run.status === "active") {
      await apiJson<RunSnapshot>(`/api/runs/${run.run_id}/stop`, {
        method: "POST",
      }).catch(() => undefined);
    }
    leaveGame();
  }

  return (
    <main className="game-page">
      <nav className="top-nav" aria-label="Gameplay">
        <button
          type="button"
          className="text-button"
          onClick={() => void stopAndLeave()}
        >
          ← Stop and return home
        </button>
        <span>
          Game #{run.game_id} ·{" "}
          {run.participant_type === "agent" ? "Agent spectator" : "Human play"}
        </span>
      </nav>

      <header className="game-header">
        <div>
          <p className="eyebrow">
            {run.status === "active"
              ? `Stage ${run.current_stage} of 2`
              : run.status}
          </p>
          <h1>The Investigation</h1>
          <p className="hero-copy">{run.instructions}</p>
        </div>
        <div className="metric-strip" aria-label="Live run metrics">
          <span>
            <strong>{formatDuration(run.metrics.duration_ms)}</strong> time
          </span>
          <span>
            <strong>{run.metrics.sql_calls}</strong> SQL calls
          </span>
          <span>
            <strong>{run.metrics.incorrect_attempts}</strong> incorrect
          </span>
          {run.participant_type === "agent" && (
            <>
              <span>
                <strong>{run.metrics.total_tokens}</strong> tokens
              </span>
              <span>
                <strong>${Number(run.metrics.cost_usd).toFixed(4)}</strong> cost
              </span>
            </>
          )}
        </div>
      </header>

      {latestStatus && typeof latestStatus.payload.message === "string" && (
        <div className="agent-status" role="status">
          Agent status: {latestStatus.payload.message}
        </div>
      )}
      {(feedback || error) && (
        <div
          className={`notice ${error ? "notice-error" : ""}`}
          role={error ? "alert" : "status"}
        >
          {error || feedback}
        </div>
      )}

      <div className="game-grid">
        <aside className="schema-panel">
          <p className="eyebrow">Database</p>
          <h2>Schema</h2>
          {Object.entries(run.schema).map(([table, columns]) => (
            <details key={table}>
              <summary>{table}</summary>
              <code>{columns.join(", ")}</code>
            </details>
          ))}
        </aside>

        <section className="workbench" aria-labelledby="sql-heading">
          <div className="workbench-heading">
            <div>
              <p className="eyebrow">Evidence query</p>
              <h2 id="sql-heading">SQL editor</h2>
            </div>
            {run.participant_type === "agent" && (
              <span className="status-pill configured">Read-only spectator</span>
            )}
          </div>
          <textarea
            className="sql-editor"
            value={visibleSql}
            readOnly={run.participant_type === "agent"}
            disabled={run.status !== "active"}
            spellCheck={false}
            onChange={(event) => setSql(event.target.value)}
          />
          {run.participant_type === "human" && (
            <button
              type="button"
              className="primary run-query"
              disabled={busy || run.status !== "active" || !sql.trim()}
              onClick={() => void executeQuery()}
            >
              Run Query
            </button>
          )}

          <div className="results-panel">
            <p className="eyebrow">Latest result</p>
            {latestQuery?.payload.ok === false ? (
              <p className="query-error">{String(latestQuery.payload.error)}</p>
            ) : queryColumns.length ? (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      {queryColumns.map((column) => (
                        <th key={column}>{column}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {queryRows.map((row, rowIndex) => (
                      <tr key={rowIndex}>
                        {row.map((cell, cellIndex) => (
                          <td key={cellIndex}>{renderCell(cell)}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="empty-result">Run a query to inspect the evidence.</p>
            )}
          </div>

          <div className="answer-panel">
            <div>
              <p className="eyebrow">Stage {run.current_stage} answer</p>
              <h2>Submit a stable person ID</h2>
            </div>
            <div className="answer-controls">
              <input
                type="number"
                value={visibleAnswer}
                readOnly={run.participant_type === "agent"}
                disabled={run.status !== "active"}
                onChange={(event) => setAnswer(event.target.value)}
                placeholder="Person ID"
              />
              {run.participant_type === "human" && (
                <button
                  type="button"
                  className="secondary compact-button"
                  disabled={busy || run.status !== "active" || !answer}
                  onClick={() => void submitAnswer()}
                >
                  Submit Answer
                </button>
              )}
            </div>
          </div>
          {!run.stage_2_unlocked && run.status === "active" && (
            <div className="locked-stage">
              <strong>Stage 2 locked</strong>
              <span>It appears only after a correct Stage 1 answer.</span>
            </div>
          )}
          {run.status !== "active" && (
            <div
              className={`completion-card ${
                run.status === "completed" ? "success" : ""
              }`}
            >
              <h2>{run.status === "completed" ? "Case closed" : "Run ended"}</h2>
              <p>
                {run.status === "completed"
                  ? `Solved in ${formatDuration(run.metrics.duration_ms)} with ${
                      run.metrics.sql_calls
                    } SQL calls.`
                  : `Reason: ${run.termination_reason ?? "unknown"}`}
              </p>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}

function HistoryPage({ closeHistory }: { closeHistory: () => void }) {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [games, setGames] = useState<HistoricalGame[]>([]);
  const [gameId, setGameId] = useState("");
  const [participant, setParticipant] = useState("");
  const [status, setStatus] = useState("");
  const [identity, setIdentity] = useState("");
  const [startedFrom, setStartedFrom] = useState("");
  const [startedTo, setStartedTo] = useState("");
  const [terminationDistribution, setTerminationDistribution] = useState<
    { status: string; reason: string | null; count: number }[]
  >([]);
  const [selected, setSelected] = useState<RunSnapshot | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    void apiJson<{ games: HistoricalGame[] }>("/api/games")
      .then((response) => setGames(response.games))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    const query = new URLSearchParams();
    if (gameId) {
      query.set("game_id", gameId);
    }
    if (participant) {
      query.set("participant_type", participant);
    }
    if (status) {
      query.set("run_status", status);
    }
    if (identity.trim()) {
      query.set("identity", identity.trim());
    }
    if (startedFrom) {
      query.set("started_from", startedFrom);
    }
    if (startedTo) {
      query.set("started_to", startedTo);
    }
    void apiJson<{
      runs: RunSummary[];
      termination_distribution: {
        status: string;
        reason: string | null;
        count: number;
      }[];
    }>(`/api/history?${query}`)
      .then((response) => {
        setRuns(response.runs);
        setTerminationDistribution(response.termination_distribution);
        setError("");
      })
      .catch((loadError: unknown) => {
        setError(
          loadError instanceof Error ? loadError.message : "Could not load history.",
        );
      });
  }, [gameId, identity, participant, startedFrom, startedTo, status]);

  async function showRun(runId: string) {
    try {
      setSelected(await apiJson<RunSnapshot>(`/api/history/${runId}`));
      setError("");
    } catch (loadError) {
      setError(
        loadError instanceof Error ? loadError.message : "Could not load the run.",
      );
    }
  }

  return (
    <main className="history-page">
      <nav className="top-nav" aria-label="History">
        <button type="button" className="text-button" onClick={closeHistory}>
          ← Back to home
        </button>
        <span>Local evaluation records</span>
      </nav>
      <header className="settings-header">
        <p className="eyebrow">All outcomes</p>
        <h1>Game History</h1>
        <p className="hero-copy">
          Every run is retained locally. Only successful benchmark runs enter a
          leaderboard.
        </p>
      </header>
      <section className="history-filters" aria-label="History filters">
        <label>
          Game
          <select value={gameId} onChange={(event) => setGameId(event.target.value)}>
            <option value="">All games</option>
            {games.map((game) => (
              <option key={game.game_id} value={game.game_id}>
                Game #{game.game_id}
              </option>
            ))}
          </select>
        </label>
        <label>
          Participant
          <select value={participant} onChange={(event) => setParticipant(event.target.value)}>
            <option value="">All</option>
            <option value="human">Human</option>
            <option value="agent">Agent</option>
          </select>
        </label>
        <label>
          Outcome
          <select value={status} onChange={(event) => setStatus(event.target.value)}>
            <option value="">All</option>
            <option value="completed">Completed</option>
            <option value="failed">Failed</option>
            <option value="active">Active</option>
          </select>
        </label>
        <label>
          Player or model
          <input
            value={identity}
            onChange={(event) => setIdentity(event.target.value)}
            placeholder="Contains…"
          />
        </label>
        <label>
          From
          <input
            type="date"
            value={startedFrom}
            onChange={(event) => setStartedFrom(event.target.value)}
          />
        </label>
        <label>
          Through
          <input
            type="date"
            value={startedTo}
            onChange={(event) => setStartedTo(event.target.value)}
          />
        </label>
      </section>
      {error && (
        <div className="notice notice-error" role="alert">
          {error}
        </div>
      )}
      {terminationDistribution.length > 0 && (
        <section className="history-card" aria-label="Outcome summary">
          <p className="eyebrow">Matching outcomes</p>
          <div className="metric-strip">
            {terminationDistribution.map((item) => (
              <span key={`${item.status}:${item.reason ?? "success"}`}>
                <strong>{item.count}</strong>{" "}
                {item.reason ? item.reason.replaceAll("_", " ") : item.status}
              </span>
            ))}
          </div>
        </section>
      )}
      <section className="history-card">
        {runs.length === 0 ? (
          <p className="empty-state">No matching run records.</p>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Started</th>
                  <th>Game</th>
                  <th>Participant</th>
                  <th>Outcome</th>
                  <th>Time</th>
                  <th>SQL</th>
                  <th>Wrong</th>
                  <th>Tokens / cost</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr key={run.run_id}>
                    <td>{new Date(run.started_at).toLocaleString()}</td>
                    <td>#{run.game_id}</td>
                    <td>
                      {run.model_id ?? run.display_name}
                      {run.run_purpose === "semantic_validation" ? " (semantic check)" : ""}
                    </td>
                    <td>{run.status}</td>
                    <td>
                      {run.duration_ms === null ? "—" : formatDuration(run.duration_ms)}
                    </td>
                    <td>{run.sql_calls}</td>
                    <td>{run.incorrect_attempts}</td>
                    <td>
                      {run.participant_type === "agent"
                        ? `${run.total_tokens} / $${Number(run.cost_usd).toFixed(4)}`
                        : "—"}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => void showRun(run.run_id)}
                      >
                        Details
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {selected && (
        <section className="history-card run-detail">
          <div className="section-heading">
            <div>
              <p className="eyebrow">
                {selected.run_purpose === "semantic_validation"
                  ? "Semantic validation trace"
                  : "Observable trace"}
              </p>
              <h2>{selected.model_id ?? selected.display_name}</h2>
            </div>
            <button type="button" className="text-button" onClick={() => setSelected(null)}>
              Close details
            </button>
          </div>
          <div className="metric-strip">
            <span><strong>{formatDuration(selected.metrics.duration_ms)}</strong> time</span>
            {selected.metrics.stage_1_duration_ms !== null && (
              <span>
                <strong>{formatDuration(selected.metrics.stage_1_duration_ms)}</strong> Stage 1
              </span>
            )}
            {selected.metrics.stage_2_duration_ms !== null && (
              <span>
                <strong>{formatDuration(selected.metrics.stage_2_duration_ms)}</strong> Stage 2
              </span>
            )}
            <span><strong>{selected.metrics.sql_calls}</strong> SQL calls</span>
            <span>
              <strong>{selected.metrics.sql_execution_ms.toFixed(1)} ms</strong> SQL time
            </span>
            <span><strong>{selected.metrics.incorrect_attempts}</strong> incorrect</span>
            {selected.participant_type === "agent" && (
              <>
                <span><strong>{selected.metrics.total_tokens}</strong> tokens</span>
                <span>
                  <strong>${Number(selected.metrics.cost_usd).toFixed(4)}</strong> cost
                </span>
              </>
            )}
          </div>
          <div className="event-list">
            {selected.events.map((event) => (
              <details key={event.sequence}>
                <summary>
                  {event.sequence}. {event.type} ·{" "}
                  {new Date(event.created_at).toLocaleTimeString()}
                </summary>
                <pre>{JSON.stringify(event.payload, null, 2)}</pre>
              </details>
            ))}
          </div>
        </section>
      )}
    </main>
  );
}

function SettingsPage({ closeSettings }: { closeSettings: () => void }) {
  const [settings, setSettings] = useState<PublicSettings | null>(null);
  const [models, setModels] = useState<OpenRouterModel[]>([]);
  const [keyInput, setKeyInput] = useState("");
  const [validationModel, setValidationModel] = useState("");
  const [semanticValidationEnabled, setSemanticValidationEnabled] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [modelsLoading, setModelsLoading] = useState(false);

  async function loadModels() {
    setModelsLoading(true);
    setError("");
    try {
      const response = await apiJson<{ models: OpenRouterModel[] }>(
        "/api/openrouter/models",
      );
      setModels(response.models);
    } catch (modelError) {
      setError(
        modelError instanceof Error
          ? modelError.message
          : "Could not load OpenRouter models.",
      );
    } finally {
      setModelsLoading(false);
    }
  }

  useEffect(() => {
    let active = true;
    apiJson<PublicSettings>("/api/settings")
      .then((loaded) => {
        if (!active) {
          return;
        }
        setSettings(loaded);
        setValidationModel(loaded.default_validation_model);
        setSemanticValidationEnabled(loaded.semantic_validation_enabled);
        if (loaded.api_key_configured) {
          void loadModels();
        }
      })
      .catch((settingsError: unknown) => {
        if (active) {
          setError(
            settingsError instanceof Error
              ? settingsError.message
              : "Could not load settings.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, []);

  async function saveKey() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await apiJson<PublicSettings>(
        "/api/settings/openrouter-key",
        {
          method: "PUT",
          body: JSON.stringify({ api_key: keyInput }),
        },
      );
      setSettings(updated);
      setKeyInput("");
      setNotice("API key saved locally. Its value will not be shown again.");
      await loadModels();
    } catch (keyError) {
      setError(
        keyError instanceof Error ? keyError.message : "Could not save the API key.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function removeKey() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await apiJson<PublicSettings>(
        "/api/settings/openrouter-key",
        { method: "DELETE" },
      );
      setSettings(updated);
      setModels([]);
      setNotice(
        updated.api_key_configured
          ? "The saved key was removed. The environment key remains active."
          : "The saved API key was removed.",
      );
    } catch (keyError) {
      setError(
        keyError instanceof Error
          ? keyError.message
          : "Could not remove the saved key.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function savePreferences() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await apiJson<PublicSettings>(
        "/api/settings/preferences",
        {
          method: "PUT",
          body: JSON.stringify({
            default_validation_model: validationModel,
            semantic_validation_enabled: semanticValidationEnabled,
          }),
        },
      );
      setSettings(updated);
      setNotice(
        updated.semantic_validation_enabled
          ? "Optional semantic checks enabled for new reshuffles."
          : "Semantic-check preference saved.",
      );
    } catch (preferencesError) {
      setError(
        preferencesError instanceof Error
          ? preferencesError.message
          : "Could not save model defaults.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function clearHistory() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson<{ status: string; game_id: number }>(
        "/api/settings/clear-history",
        {
          method: "POST",
          body: JSON.stringify({ confirmation }),
        },
      );
      setConfirmation("");
      setNotice("All run and game history was cleared. A fresh Game #0 is active.");
    } catch (resetError) {
      setError(
        resetError instanceof Error
          ? resetError.message
          : "Could not clear local history.",
      );
    } finally {
      setBusy(false);
    }
  }

  const keySource =
    settings?.api_key_source === "environment"
      ? "Configured by environment"
      : settings?.api_key_source === "settings"
        ? "Saved in local settings"
        : "Not configured";

  return (
    <main className="settings-page">
      <nav className="top-nav" aria-label="Settings">
        <button type="button" className="text-button" onClick={closeSettings}>
          ← Back to home
        </button>
        <span>Human operator settings</span>
      </nav>

      <header className="settings-header">
        <p className="eyebrow">Local configuration</p>
        <h1>Settings</h1>
        <p className="hero-copy">
          Configure model access and defaults. These controls are never available
          to a tested agent.
        </p>
      </header>

      {(notice || error) && (
        <div
          className={`notice ${error ? "notice-error" : ""}`}
          role={error ? "alert" : "status"}
        >
          {error || notice}
        </div>
      )}

      <section className="settings-card" aria-labelledby="api-key-heading">
        <div className="section-heading">
          <div>
            <p className="eyebrow">Connection</p>
            <h2 id="api-key-heading">OpenRouter API key</h2>
          </div>
          <span
            className={`status-pill ${settings?.api_key_configured ? "configured" : ""}`}
          >
            {keySource}
          </span>
        </div>
        <p className="field-help">
          The key is write-only and stored by the local backend under the
          Git-ignored runtime directory. It is never returned to this page or placed
          in browser storage.
        </p>
        <div className="inline-field">
          <label>
            New API key
            <input
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={keyInput}
              onChange={(event) => setKeyInput(event.target.value)}
              placeholder="sk-or-v1-…"
            />
          </label>
          <button
            type="button"
            className="primary"
            disabled={busy || keyInput.trim().length === 0}
            onClick={() => void saveKey()}
          >
            Save key
          </button>
        </div>
        <div className="minor-actions">
          <button
            type="button"
            className="text-button"
            disabled={busy || !settings?.api_key_configured}
            onClick={() => void loadModels()}
          >
            {modelsLoading ? "Refreshing models…" : "Refresh model list"}
          </button>
          <button
            type="button"
            className="text-button"
            disabled={busy || settings?.api_key_source !== "settings"}
            onClick={() => void removeKey()}
          >
            Remove saved key
          </button>
        </div>
      </section>

      <section className="settings-card" aria-labelledby="models-heading">
        <p className="eyebrow">Defaults</p>
        <h2 id="models-heading">Puzzle semantic-check model</h2>
        <p className="field-help">
          Agent-play models are selected when Watch an Agent Play is clicked. This
          model can run an optional reference-agent playthrough after a new puzzle is
          deterministically validated.
        </p>
        <div className="field-grid single-field">
          <label>
            Optional puzzle semantic check
            <select
              value={validationModel}
              disabled={!settings?.api_key_configured || modelsLoading}
              onChange={(event) => setValidationModel(event.target.value)}
            >
              {!models.some((model) => model.id === validationModel) &&
                validationModel && (
                  <option value={validationModel}>
                    {validationModel} — saved default
                  </option>
                )}
              {models.map((model) => (
                <option value={model.id} key={model.id}>
                  {model.name} — {model.id}
                </option>
              ))}
            </select>
            <span>
              The LLM playthrough supplements, never replaces, deterministic uniqueness
              validation. It consumes OpenRouter tokens and is excluded from leaderboards.
            </span>
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={semanticValidationEnabled}
              onChange={(event) => setSemanticValidationEnabled(event.target.checked)}
            />
            <span>Run this optional check after each reshuffle</span>
          </label>
        </div>
        <button
          type="button"
          className="secondary compact-button"
          disabled={
            busy ||
            (!settings?.api_key_configured && semanticValidationEnabled) ||
            !validationModel
          }
          onClick={() => void savePreferences()}
        >
          Save validation model
        </button>
      </section>

      <section
        className="settings-card danger-card"
        aria-labelledby="clear-history-heading"
      >
        <p className="eyebrow">Danger zone</p>
        <h2 id="clear-history-heading">Clear all history</h2>
        <p>
          Permanently delete all human and agent runs, leaderboards, event traces,
          puzzle databases, manifests, and validation reports. A new validated Game
          #0 will replace them. Your API key and model defaults are preserved.
        </p>
        <p className="field-help">
          This is unavailable during an active run and cannot be undone.
        </p>
        <div className="inline-field danger-confirmation">
          <label>
            Type <strong>{CLEAR_HISTORY_PHRASE}</strong> to confirm
            <input
              value={confirmation}
              onChange={(event) => setConfirmation(event.target.value)}
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <button
            type="button"
            className="danger-button"
            disabled={busy || confirmation !== CLEAR_HISTORY_PHRASE}
            onClick={() => void clearHistory()}
          >
            Clear all history
          </button>
        </div>
      </section>
    </main>
  );
}

export function App() {
  const [page, setPage] = useState<"home" | "settings" | "game" | "history">(
    "home",
  );
  const [game, setGame] = useState<GameSummary | null>(null);
  const [run, setRun] = useState<RunSnapshot | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;

    async function restoreRun() {
      let runId = window.sessionStorage.getItem(ACTIVE_RUN_STORAGE_KEY);
      if (!runId) {
        try {
          const response = await apiJson<{ runs: RunSummary[] }>("/api/runs/active");
          runId = response.runs[0]?.run_id ?? null;
        } catch {
          return;
        }
      }
      if (!runId) {
        return;
      }
      try {
        const restored = await apiJson<RunSnapshot>(`/api/runs/${runId}`);
        if (!active) {
          return;
        }
        setRun(restored);
        setPage("game");
        if (restored.status === "active") {
          window.sessionStorage.setItem(ACTIVE_RUN_STORAGE_KEY, restored.run_id);
        } else {
          window.sessionStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
        }
      } catch {
        window.sessionStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
      }
    }

    void restoreRun();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    void apiJson<GameSummary>("/api/game")
      .then((loadedGame) => {
        setGame(loadedGame);
        setError("");
      })
      .catch((gameError: unknown) => {
        setError(
          gameError instanceof Error
            ? gameError.message
            : "Could not load the active game.",
        );
      });
  }, [page]);

  useEffect(() => {
    if (page !== "home" || !game || game.active_runs === 0) {
      return;
    }
    const timer = window.setInterval(() => {
      void apiJson<GameSummary>("/api/game").then(setGame).catch(() => undefined);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [page, game]);

  async function startHuman(displayName: string) {
    setStarting(true);
    setError("");
    try {
      const created = await apiJson<RunSnapshot>("/api/runs/human", {
        method: "POST",
        body: JSON.stringify({ display_name: displayName }),
      });
      window.sessionStorage.setItem(ACTIVE_RUN_STORAGE_KEY, created.run_id);
      setRun(created);
      setPage("game");
    } catch (startError) {
      setError(
        startError instanceof Error ? startError.message : "Could not start the run.",
      );
    } finally {
      setStarting(false);
    }
  }

  async function startAgent(modelId: string): Promise<boolean> {
    setStarting(true);
    setError("");
    try {
      const created = await apiJson<RunSnapshot>("/api/runs/agent", {
        method: "POST",
        body: JSON.stringify({ model_id: modelId }),
      });
      window.sessionStorage.setItem(ACTIVE_RUN_STORAGE_KEY, created.run_id);
      setRun(created);
      setPage("game");
      return true;
    } catch (startError) {
      setError(
        startError instanceof Error
          ? startError.message
          : "Could not start the agent.",
      );
      return false;
    } finally {
      setStarting(false);
    }
  }

  async function reshuffle() {
    if (
      !window.confirm(
        "Generate and activate a completely new puzzle database? Existing games and runs will remain in history.",
      )
    ) {
      return;
    }
    setStarting(true);
    setError("");
    try {
      setGame(
        await apiJson<GameSummary>("/api/game/reshuffle", {
          method: "POST",
        }),
      );
    } catch (reshuffleError) {
      setError(
        reshuffleError instanceof Error
          ? reshuffleError.message
          : "Could not reshuffle the game.",
      );
    } finally {
      setStarting(false);
    }
  }

  if (page === "settings") {
    return <SettingsPage closeSettings={() => setPage("home")} />;
  }
  if (page === "game" && run) {
    return (
      <GamePage
        initialRun={run}
        leaveGame={() => {
          window.sessionStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
          setPage("home");
        }}
      />
    );
  }
  if (page === "history") {
    return <HistoryPage closeHistory={() => setPage("home")} />;
  }
  return (
    <HomePage
      openSettings={() => setPage("settings")}
      game={game}
      starting={starting}
      error={error}
      startHuman={(name) => void startHuman(name)}
      startAgent={startAgent}
      openHistory={() => setPage("history")}
      reshuffle={() => void reshuffle()}
    />
  );
}
