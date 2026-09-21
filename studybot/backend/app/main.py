"""FastAPI application factory. Run with: uvicorn app.main:create_app --factory"""
import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import auth, chat, health, jobs, library
from app.config import Settings
from app.core import security
from app.core.accounts import Accounts, LoginLimiter
from app.core.jobs import JobQueue
from app.core.ollama import chat_stream
from app.core.worker import JobRunner
from app.rag.pipeline import StudyBot

logger = logging.getLogger("studybot")
STATIC_DIR = Path(__file__).parent / "static"


class NoCacheStatic(StaticFiles):
    """The dashboard files change with releases; always revalidate so users never run stale JS."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


async def _warm_up(app: FastAPI, bot: StudyBot, settings: Settings) -> None:
    """Load the embedding model and the LLM in the background so the first question is not slow.
    A failure is remembered so /api/ready can say why indexing will not work."""
    try:
        warm = getattr(bot.embedder, "warm", None)
        if warm:
            await asyncio.to_thread(warm)
        app.state.embedder_error = None
    except Exception as exc:
        logger.warning("embedding model warm-up failed", exc_info=True)
        app.state.embedder_error = str(exc)[:200]
    try:
        async for _ in chat_stream(settings.ollama_url, settings.llm_model,
                                   [{"role": "user", "content": "Reply with OK."}],
                                   num_ctx=settings.num_ctx, num_predict=4):
            pass
    except Exception as exc:
        logger.warning("LLM warm-up skipped: %s", exc)


def create_app(settings: Settings | None = None, bot: StudyBot | None = None) -> FastAPI:
    settings = settings or Settings()
    bot = bot or StudyBot(settings)
    accounts = Accounts(bot.store, settings.session_days)
    queue = JobQueue(bot.store)
    runner = JobRunner(queue, bot)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_dirs()
        logger.info("StudyBot %s starting; data home: %s", __version__, settings.home)
        tasks = [asyncio.create_task(runner.run(), name="job-runner")]
        if settings.warm_on_start:
            tasks.append(asyncio.create_task(_warm_up(app, bot, settings), name="warm-up"))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="StudyBot", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.bot = bot
    app.state.store = bot.store
    app.state.accounts = accounts
    app.state.jobs = queue
    app.state.runner = runner
    app.state.limiter = LoginLimiter(settings.login_max_failures)
    app.state.embedder_error = None
    app.state.started_at = time.monotonic()

    security.install(app, settings)
    for router in (health.router, auth.router, library.router, jobs.router, chat.router):
        app.include_router(router)

    @app.get("/", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", NoCacheStatic(directory=STATIC_DIR), name="static")
    return app
