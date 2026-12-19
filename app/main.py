import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette._utils import get_route_path
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.agent.workflow import Workflow
from app.config import Settings
from app.database import Database, DocumentChunk, make_engine
from app.demo import demo_router
from app.errors import ServiceError
from app.provider import Gemini
from app.rag_service import MAX_BYTES, KnowledgeBase
from app.schemas import ChatRequest, ChatResponse, Deleted, DocumentInfo, Health, Indexed

STATIC = Path(__file__).parent / "static"
logger = logging.getLogger(__name__)


class RequestGuard:
    """Authenticate before parsing multipart bodies and cap streamed requests."""

    def __init__(self, app: ASGIApp, token: str, upload_limit: int):
        self.upload_limit = upload_limit
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = get_route_path(scope)
        if self.token and (
            path.rstrip("/") in {"/chat", "/ingest"} or path.startswith("/documents")
        ):
            expected = f"Bearer {self.token}".encode()
            if not secrets.compare_digest(headers.get("authorization", "").encode(), expected):
                await JSONResponse(
                    {"detail": "A valid API token is required."},
                    401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)
                return
        limit = self.upload_limit + 65536 if path.rstrip("/") == "/ingest" else 65536
        size = 0

        async def limited_receive() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise HTTPException(413, "Request body too large.")
            return message

        try:
            if int(headers.get("content-length", "0")) > limit:
                await JSONResponse({"detail": "Request body too large."}, 413)(scope, receive, send)
                return
        except ValueError:
            await JSONResponse({"detail": "Invalid request length."}, 400)(scope, receive, send)
            return
        await self.app(scope, limited_receive, send)


def create_app(settings: Settings, kb: KnowledgeBase | None = None) -> FastAPI:
    token = settings.api_token.get_secret_value()
    model = bool(settings.gemini_api_key.get_secret_value().strip())
    # A fresh Vercel preview must never expose data routes with an empty token.
    private = not settings.vercel or (
        bool(token.strip())
        and model
        and "database_url" in settings.model_fields_set
        and bool(settings.database_url.get_secret_value().strip())
    )
    upload_limit = 4 * 1024 * 1024 if settings.vercel else MAX_BYTES
    if private:
        store = kb or KnowledgeBase(Database(make_engine(settings)), Gemini(settings))
        workflow = Workflow(store, settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if not private:
            yield
            return
        try:
            await store.db.initialize(settings)
            yield
        finally:
            await workflow.close()
            await store.provider.close()
            await store.db.engine.dispose()

    api = FastAPI(
        title="CiteTrail · LangGraph Agentic RAG",
        version="2.1.0",
        description="Document Q&A with verified citations. Built by [Hamza Bin Maqsood](https://github.com/Hamzabinmaqsood).",
        contact={"name": "Hamza Bin Maqsood", "url": "https://github.com/Hamzabinmaqsood"},
        lifespan=lifespan,
    )
    api.add_middleware(RequestGuard, token=token, upload_limit=upload_limit)
    if settings.vercel:
        api.include_router(demo_router(settings))
    api.mount("/static", StaticFiles(directory=STATIC), name="static")

    @api.exception_handler(ServiceError)
    async def service_error(_: Request, exc: ServiceError):
        return JSONResponse({"detail": exc.message}, exc.status)

    @api.exception_handler(RequestValidationError)
    async def bad_input(_: Request, exc: RequestValidationError):
        return JSONResponse(
            {"detail": "Invalid request. Check the fields and limits in /docs."}, 422
        )

    @api.exception_handler(TimeoutError)
    async def timed_out(_: Request, exc: TimeoutError):
        return JSONResponse({"detail": "Request timed out."}, 504)

    @api.exception_handler(OSError)
    @api.exception_handler(SQLAlchemyError)
    async def unavailable(_: Request, exc: Exception):
        logger.warning("Storage unavailable (%s)", type(exc).__name__)
        return JSONResponse({"detail": "Document store unavailable."}, 503)

    @api.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception):
        logger.error("Unhandled service error (%s)", type(exc).__name__)
        return JSONResponse({"detail": "Internal service error."}, 500)

    @api.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(
            STATIC / "index.html",
            headers={
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @api.get("/health")
    async def health() -> Health:
        if private:
            async with asyncio.timeout(5), store.db.sessions() as session:
                await session.execute(select(DocumentChunk.id).limit(1))
        return Health(
            model_configured=model,
            public_demo=settings.vercel,
            workspace_available=private,
            max_upload_mib=upload_limit // (1024 * 1024),
        )

    if not private:
        return api

    @api.get("/documents")
    async def documents(
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        before_id: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    ) -> list[DocumentInfo]:
        return await store.documents(limit, before_id)

    @api.delete("/documents/{doc_id}")
    async def delete_document(doc_id: Annotated[int, PathParam(ge=1, le=2147483647)]) -> Deleted:
        await store.delete(doc_id)
        return Deleted(deleted_id=doc_id)

    @api.post("/ingest", status_code=201)
    async def ingest(file: UploadFile) -> Indexed:
        async with asyncio.timeout(settings.ingest_timeout_seconds):
            payload = await file.read(upload_limit + 1)
            if len(payload) > upload_limit:
                raise HTTPException(
                    413, f"Maximum file size is {upload_limit // (1024 * 1024)} MiB."
                )
            return await store.ingest(file.filename or "", payload)

    @api.post("/chat")
    async def chat(body: ChatRequest) -> ChatResponse:
        async with asyncio.timeout(settings.chat_timeout_seconds):
            return await workflow.run(body)

    return api


app = create_app(Settings())
