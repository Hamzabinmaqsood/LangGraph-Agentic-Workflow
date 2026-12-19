"""Small, read-only portfolio example. No database, network model or tracing."""

from datetime import UTC, datetime

from fastapi import APIRouter

from app.agent.workflow import Workflow
from app.config import Settings
from app.extractive import Baseline
from app.schemas import ChatRequest, ChatResponse, DocumentInfo, Hit

# Each synthetic file contains exactly one passage. IDs are local to this demo.
SAMPLES = (
    ("Backups.txt", "Encrypted backups are retained for 21 days. The backup region is Dublin."),
    (
        "Recovery.md",
        "The recovery time objective is 45 minutes. The disaster drill runs every November.",
    ),
    (
        "Support.txt",
        "Priority one incidents have a response deadline of 15 minutes. The overnight escalation channel is the duty phone.",
    ),
)


class DemoIndex:
    def __init__(self) -> None:
        self.provider = Baseline(768)

    async def search(self, request: ChatRequest) -> list[Hit]:
        query, *vectors = await self.provider.embed(
            [request.question, *(content for _, content in SAMPLES)], query=True
        )
        hits = [
            Hit(
                chunk_id=i,
                document_id=i,
                chunk_index=0,
                filename=filename,
                content=content,
                similarity=sum(a * b for a, b in zip(query, vector, strict=True)),
            )
            for i, ((filename, content), vector) in enumerate(zip(SAMPLES, vectors, strict=True), 1)
            if request.document_ids is None or i in request.document_ids
        ]
        return sorted(hits, key=lambda hit: -hit.similarity)[: request.top_k]


def demo_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/demo", tags=["Fictional examples"])
    workflow = Workflow(
        DemoIndex(),
        settings.model_copy(
            update={
                "min_similarity": 0.12,
                "langchain_tracing_v2": False,
            }
        ),
    )

    @router.get("/documents")
    async def documents() -> list[DocumentInfo]:
        return [
            DocumentInfo(
                id=i,
                filename=name,
                content_type="text/markdown" if name.endswith(".md") else "text/plain",
                chunk_count=1,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
            for i, (name, _) in enumerate(SAMPLES, 1)
        ]

    @router.post("/chat")
    async def chat(body: ChatRequest) -> ChatResponse:
        return await workflow.run(body)

    return router
