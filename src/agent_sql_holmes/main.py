from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import httpx2
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from agent_sql_holmes import __version__
from agent_sql_holmes.agent_runner import run_reference_agent
from agent_sql_holmes.config import settings
from agent_sql_holmes.game_repository import GameRepository, GameRepositoryError
from agent_sql_holmes.history_reset import (
    CONFIRMATION_PHRASE,
    HistoryResetError,
    clear_all_history,
    recover_interrupted_history_reset,
)
from agent_sql_holmes.local_settings import LocalSettingsStore
from agent_sql_holmes.openrouter import OpenRouterModel, fetch_openrouter_models
from agent_sql_holmes.puzzles.generator import build_puzzle
from agent_sql_holmes.puzzles.validator import PuzzleValidationError
from agent_sql_holmes.runs import (
    RunConflictError,
    RunNotFoundError,
    RunPurpose,
    RunService,
)
from agent_sql_holmes.storage import RuntimePaths


class PreferencesUpdate(BaseModel):
    default_agent_model: str | None = None
    default_validation_model: str
    semantic_validation_enabled: bool = False


class OpenRouterKeyUpdate(BaseModel):
    api_key: SecretStr


class ClearHistoryRequest(BaseModel):
    confirmation: str


class HumanRunCreate(BaseModel):
    display_name: str = Field(default="Local Player", max_length=80)


class AgentRunCreate(BaseModel):
    model_id: str = Field(min_length=1, max_length=160)


class SqlRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=50_000)
    request_id: str = Field(default_factory=lambda: uuid.uuid4().hex, min_length=1, max_length=120)


class AnswerRequest(BaseModel):
    person_id: int
    stage: int | None = Field(default=None, ge=1, le=2)
    request_id: str = Field(default_factory=lambda: uuid.uuid4().hex, min_length=1, max_length=120)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    runtime_root = getattr(app.state, "runtime_root_override", settings.runtime_root)
    runtime_paths = RuntimePaths.from_root(runtime_root)
    runtime_paths.ensure_directories()
    recover_interrupted_history_reset(runtime_paths)
    app.state.runtime_paths = runtime_paths
    app.state.local_settings = LocalSettingsStore(
        runtime_paths,
        environment_api_key=settings.openrouter_api_key,
    )
    app.state.games = GameRepository(runtime_paths)
    app.state.runtime_recovery_required = False
    try:
        app.state.games.ensure_active_game()
    except GameRepositoryError:
        has_private_history = any(runtime_paths.state.glob("manifest_*.json"))
        has_puzzle_files = any(runtime_paths.puzzles.glob("puzzle_*.db"))
        if not has_private_history or has_puzzle_files:
            raise
        app.state.runtime_recovery_required = True
    app.state.runs = RunService(runtime_paths.results_database, app.state.games)
    app.state.history_reset_lock = asyncio.Lock()
    app.state.agent_tasks = {}
    try:
        yield
    finally:
        tasks: list[asyncio.Task[None]] = list(app.state.agent_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        app.state.runs.fail_all_active("server_shutdown")


app = FastAPI(
    title="Agent SQL Holmes",
    version=__version__,
    lifespan=lifespan,
)

WEB_ROOT = Path(__file__).resolve().parent / "web"


@app.get("/api/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


def _run_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, RunNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


async def _available_openrouter_models(api_key: str) -> tuple[OpenRouterModel, ...]:
    try:
        return await fetch_openrouter_models(api_key)
    except httpx2.HTTPStatusError as exc:
        status_code = (
            status.HTTP_401_UNAUTHORIZED
            if exc.response.status_code in {401, 403}
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(
            status_code=status_code,
            detail="OpenRouter rejected the model-list request",
        ) from exc
    except (httpx2.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The OpenRouter model list is temporarily unavailable",
        ) from exc


def _model_is_eligible(model: OpenRouterModel) -> bool:
    allowed_ids = settings.allowed_openrouter_model_ids
    return model.tool_capable and (not allowed_ids or model.id in allowed_ids)


def _launch_reference_agent(
    request: Request,
    *,
    model_id: str,
    purpose: RunPurpose = "benchmark",
) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    snapshot = runs.create_run(
        "agent",
        display_name=model_id,
        model_id=model_id,
        purpose=purpose,
    )
    run_id = str(snapshot["run_id"])
    task = asyncio.create_task(
        run_reference_agent(
            run_id,
            model=model_id,
            runs=runs,
            local_settings=request.app.state.local_settings,
        ),
        name=f"{purpose}-{run_id}",
    )
    request.app.state.agent_tasks[run_id] = task

    def discard(completed_task: asyncio.Task[None]) -> None:
        request.app.state.agent_tasks.pop(run_id, None)
        if not completed_task.cancelled():
            completed_task.exception()

    task.add_done_callback(discard)
    return snapshot


@app.get("/api/game", tags=["gameplay"])
async def get_active_game(request: Request) -> dict[str, object]:
    games: GameRepository = request.app.state.games
    runs: RunService = request.app.state.runs
    try:
        game = games.public_game()
    except GameRepositoryError as exc:
        detail = (
            "An interrupted history reset left no active puzzle. "
            "Open Settings and run Clear All History again."
            if request.app.state.runtime_recovery_required
            else "No validated active puzzle is available"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=detail,
        ) from exc
    game["active_runs"] = runs.active_count()
    return game


@app.get("/api/games", tags=["history"])
async def list_games(request: Request) -> dict[str, object]:
    games: GameRepository = request.app.state.games
    return {"games": games.public_games()}


@app.get("/api/games/{game_id}/leaderboard", tags=["history"])
async def get_leaderboard(
    game_id: int,
    request: Request,
    participant_type: str = "human",
    aggregation: str = "best",
    ranking: str = "time",
) -> dict[str, object]:
    if participant_type not in {"human", "agent"}:
        raise HTTPException(status_code=422, detail="participant_type must be human or agent")
    if aggregation not in {"best", "average"}:
        raise HTTPException(status_code=422, detail="aggregation must be best or average")
    if ranking not in {"time", "sql_calls"}:
        raise HTTPException(status_code=422, detail="ranking must be time or sql_calls")
    runs: RunService = request.app.state.runs
    return runs.leaderboard(
        game_id,
        participant_type,  # type: ignore[arg-type]
        aggregation=aggregation,  # type: ignore[arg-type]
        ranking=ranking,  # type: ignore[arg-type]
    )


@app.get("/api/history", tags=["history"])
async def get_history(
    request: Request,
    game_id: int | None = None,
    participant_type: str | None = None,
    run_status: str | None = None,
    identity: str | None = None,
    started_from: date | None = None,
    started_to: date | None = None,
) -> dict[str, object]:
    if participant_type not in {None, "human", "agent"}:
        raise HTTPException(status_code=422, detail="participant_type must be human or agent")
    if run_status not in {None, "active", "completed", "failed"}:
        raise HTTPException(status_code=422, detail="run_status is invalid")
    runs: RunService = request.app.state.runs
    return runs.list_history(
        game_id=game_id,
        participant_type=participant_type,  # type: ignore[arg-type]
        run_status=run_status,
        identity=identity,
        started_from=started_from.isoformat() if started_from else None,
        started_to=(f"{started_to.isoformat()}T23:59:59.999999" if started_to else None),
    )


@app.get("/api/history/{run_id}", tags=["history"])
async def get_history_run(run_id: str, request: Request) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    try:
        return runs.snapshot(run_id)
    except RunNotFoundError as exc:
        raise _run_http_error(exc) from exc


@app.post("/api/game/reshuffle", tags=["gameplay"])
async def reshuffle_game(request: Request) -> dict[str, object]:
    mutation_lock: asyncio.Lock = request.app.state.history_reset_lock
    if mutation_lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another game-library change is already in progress",
        )
    async with mutation_lock:
        runs: RunService = request.app.state.runs
        if runs.active_count() > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Finish or stop the active run before reshuffling",
            )
        games: GameRepository = request.app.state.games
        next_game_id = games.active_game_id() + 1
        local_settings: LocalSettingsStore = request.app.state.local_settings
        preferences = local_settings.load_preferences()
        semantic_model: str | None = None
        if preferences.semantic_validation_enabled:
            api_key = local_settings.resolve_openrouter_key()
            if api_key is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Configure an OpenRouter key or disable the semantic check",
                )
            available_models = await _available_openrouter_models(api_key)
            selected_model = next(
                (
                    model
                    for model in available_models
                    if model.id == preferences.default_validation_model
                ),
                None,
            )
            if selected_model is None or not _model_is_eligible(selected_model):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="The semantic-check model is unavailable or does not support tools",
                )
            semantic_model = selected_model.id
        try:
            manifest, _validation = await run_in_threadpool(
                build_puzzle,
                next_game_id,
                request.app.state.runtime_paths,
            )
        except (FileExistsError, OSError, PuzzleValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Could not generate the next puzzle: {exc}",
            ) from exc
        game = games.public_manifest(manifest)
        if semantic_model is not None:
            semantic_run = _launch_reference_agent(
                request,
                model_id=semantic_model,
                purpose="semantic_validation",
            )
            game["semantic_validation_run_id"] = semantic_run["run_id"]
        game["active_runs"] = runs.active_count()
        return game


@app.post("/api/runs/human", tags=["gameplay"])
async def start_human_run(
    create: HumanRunCreate,
    request: Request,
) -> dict[str, object]:
    if request.app.state.history_reset_lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A game-library change is in progress",
        )
    runs: RunService = request.app.state.runs
    return runs.create_run("human", display_name=create.display_name)


@app.post("/api/runs/agent", tags=["gameplay"])
async def start_agent_run(
    create: AgentRunCreate,
    request: Request,
) -> dict[str, object]:
    if request.app.state.history_reset_lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A game-library change is in progress",
        )
    local_settings: LocalSettingsStore = request.app.state.local_settings
    if local_settings.resolve_openrouter_key() is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Configure an OpenRouter API key before starting an agent",
        )
    model_id = create.model_id.strip()
    available_models = await _available_openrouter_models(
        local_settings.resolve_openrouter_key() or ""
    )
    selected_model = next(
        (model for model in available_models if model.id == model_id),
        None,
    )
    if selected_model is None or not _model_is_eligible(selected_model):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Select an available OpenRouter model that supports tools",
        )
    return _launch_reference_agent(request, model_id=model_id)


@app.get("/api/runs/active", tags=["gameplay"])
async def get_active_runs(request: Request) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    return {"runs": runs.list_active_runs()}


@app.get("/api/runs/{run_id}/events", tags=["gameplay"])
async def get_run_events(
    run_id: str,
    request: Request,
    after_sequence: int = 0,
) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    try:
        return runs.events_after(run_id, after_sequence)
    except (RunNotFoundError, RunConflictError, ValueError) as exc:
        raise _run_http_error(exc) from exc


@app.get("/api/runs/{run_id}", tags=["gameplay"])
async def get_run(run_id: str, request: Request) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    try:
        return runs.snapshot(run_id)
    except (RunNotFoundError, RunConflictError) as exc:
        raise _run_http_error(exc) from exc


@app.post("/api/runs/{run_id}/query", tags=["gameplay"])
async def query_run(
    run_id: str,
    query: SqlRequest,
    request: Request,
) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    try:
        return await run_in_threadpool(
            runs.execute_sql,
            run_id,
            query.sql,
            request_id=query.request_id,
        )
    except (RunNotFoundError, RunConflictError) as exc:
        raise _run_http_error(exc) from exc


@app.post("/api/runs/{run_id}/answer", tags=["gameplay"])
async def answer_run(
    run_id: str,
    answer: AnswerRequest,
    request: Request,
) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    try:
        result = runs.submit_answer(
            run_id,
            answer.person_id,
            stage=answer.stage,
            request_id=answer.request_id,
        )
    except (RunNotFoundError, RunConflictError) as exc:
        raise _run_http_error(exc) from exc
    return {
        "correct": result.correct,
        "completed": result.completed,
        "run": result.snapshot,
    }


@app.post("/api/runs/{run_id}/stop", tags=["gameplay"])
async def stop_run(run_id: str, request: Request) -> dict[str, object]:
    runs: RunService = request.app.state.runs
    try:
        task: asyncio.Task[None] | None = request.app.state.agent_tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
        return runs.stop_run(run_id)
    except (RunNotFoundError, RunConflictError) as exc:
        raise _run_http_error(exc) from exc


@app.get("/api/settings", tags=["settings"])
async def get_local_settings(request: Request) -> dict[str, object]:
    store: LocalSettingsStore = request.app.state.local_settings
    return store.public_settings().to_dict()


@app.put("/api/settings/preferences", tags=["settings"])
async def update_preferences(
    update: PreferencesUpdate,
    request: Request,
) -> dict[str, object]:
    store: LocalSettingsStore = request.app.state.local_settings
    current = store.load_preferences()
    try:
        store.save_preferences(
            default_agent_model=update.default_agent_model or current.default_agent_model,
            default_validation_model=update.default_validation_model,
            semantic_validation_enabled=update.semantic_validation_enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    return store.public_settings().to_dict()


@app.put("/api/settings/openrouter-key", tags=["settings"])
async def update_openrouter_key(
    update: OpenRouterKeyUpdate,
    request: Request,
) -> dict[str, object]:
    store: LocalSettingsStore = request.app.state.local_settings
    try:
        store.store_openrouter_key(update.api_key.get_secret_value())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    return store.public_settings().to_dict()


@app.delete("/api/settings/openrouter-key", tags=["settings"])
async def remove_openrouter_key(request: Request) -> dict[str, object]:
    store: LocalSettingsStore = request.app.state.local_settings
    store.remove_stored_openrouter_key()
    return store.public_settings().to_dict()


@app.get("/api/openrouter/models", tags=["settings"])
async def list_openrouter_models(request: Request) -> dict[str, object]:
    store: LocalSettingsStore = request.app.state.local_settings
    api_key = store.resolve_openrouter_key()
    if api_key is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Configure an OpenRouter API key first",
        )
    models = await _available_openrouter_models(api_key)
    return {"models": [model.to_dict() for model in models if _model_is_eligible(model)]}


@app.post("/api/settings/clear-history", tags=["settings"])
async def reset_local_history(
    reset_request: ClearHistoryRequest,
    request: Request,
) -> dict[str, object]:
    reset_lock: asyncio.Lock = request.app.state.history_reset_lock
    if reset_lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another game-library change is already in progress",
        )

    async with reset_lock:
        runs: RunService = request.app.state.runs
        try:
            result = await run_in_threadpool(
                clear_all_history,
                request.app.state.runtime_paths,
                confirmation=reset_request.confirmation,
                active_run=runs.active_count() > 0,
            )
        except HistoryResetError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        runs.initialize_empty_history()
    return {
        "status": "cleared",
        "game_id": result.game_id,
        "database_checksum": result.database_checksum,
        "confirmation_phrase": CONFIRMATION_PHRASE,
    }


def install_frontend(application: FastAPI, web_root: Path = WEB_ROOT) -> None:
    """Serve the packaged React application without intercepting API routes."""
    assets_root = web_root / "assets"
    if assets_root.is_dir():
        application.mount(
            "/assets",
            StaticFiles(directory=assets_root),
            name="frontend-assets",
        )

    @application.get("/{frontend_path:path}", include_in_schema=False)
    async def frontend(frontend_path: str) -> FileResponse:
        if frontend_path == "api" or frontend_path.startswith("api/"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

        index_path = web_root / "index.html"
        if not index_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Frontend assets are missing. Run `npm.cmd ci --prefix frontend` "
                    "and `npm.cmd run build --prefix frontend`."
                ),
            )

        requested_path = (web_root / frontend_path).resolve()
        try:
            requested_path.relative_to(web_root.resolve())
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND) from None
        if frontend_path and requested_path.is_file():
            return FileResponse(requested_path)
        return FileResponse(index_path)


install_frontend(app)
