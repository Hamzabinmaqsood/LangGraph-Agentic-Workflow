import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Literal, Protocol, TypedDict

from langchain_core.tracers import LangChainTracer
from langgraph.graph import END, START, StateGraph
from langsmith import Client, tracing_context

from app.agent.planner import plan
from app.config import Settings
from app.provider import Provider
from app.schemas import ChatRequest, ChatResponse, Draft, Hit, Reference, Source, Step

logger = logging.getLogger(__name__)


class RetrievalBackend(Protocol):
    @property
    def provider(self) -> Provider: ...

    async def search(self, request: ChatRequest) -> list[Hit]: ...


class State(TypedDict, total=False):
    request: ChatRequest
    query: str
    hits: list[Hit]
    evidence: list[Hit]
    draft: Draft
    retry_count: Literal[0, 1]
    answer: str
    sources: list[Source]
    reason: Literal["insufficient_evidence", "citation_check_failed"] | None
    trace: list[Step]


Node = Callable[[State], Awaitable[State]]


class GraphNode(Protocol):
    def __call__(self, state: State) -> Awaitable[State]: ...


def timed(node: Node) -> GraphNode:
    async def run(state: State) -> State:
        start = perf_counter()
        updates = await node(state)
        step = Step(
            node=node.__name__,
            latency_ms=round((perf_counter() - start) * 1000, 3),
            attempt=1 + state["retry_count"],
        )
        for field in ("hits", "evidence", "sources"):
            if field in updates:
                step.count = len(updates[field])
        updates["trace"] = [*state["trace"], step]
        return updates

    return run


def abstain(invalid: bool = False) -> State:
    return {
        "answer": (
            "I couldn't verify every claim against the cited passages, so I can't give a grounded answer."
            if invalid
            else "I couldn't find enough evidence in the selected documents after two searches. "
            "Try a more specific question or index a relevant document."
        ),
        "reason": "citation_check_failed" if invalid else "insufficient_evidence",
        "sources": [],
    }


def verified_sources(draft: Draft, evidence: list[Hit]) -> list[Source]:
    """Fail closed on any orphaned claim, fabricated passage, or model-generated label."""
    chunks = {hit.chunk_id: hit for hit in evidence}
    if not 1 <= len(draft.claims) <= 8:
        return []
    sources = []
    for i, claim in enumerate(draft.claims, start=1):
        hit = chunks.get(claim.chunk_id)
        if (
            hit is None
            or not claim.statement.strip()
            or len(claim.statement) > 800
            or re.search(r"[\[\]\r\n\x00]", claim.statement)
            or not claim.quote.strip()
            or len(claim.quote) > 600
            or claim.quote not in hit.content
        ):
            return []
        sources.append(
            Source(**hit.model_dump(exclude={"content"}), source_id=i, excerpt=claim.quote)
        )
    return sources


def build_graph(kb: RetrievalBackend, threshold: float):
    async def query_rewriter(state: State) -> State:
        return {"query": plan(state["request"].question, bool(state["retry_count"]))}

    async def retriever(state: State) -> State:
        request = state["request"].model_copy(update={"question": state["query"]})
        return {"hits": await kb.search(request)}

    async def relevance_grader(state: State) -> State:
        eligible = [h for h in state["hits"] if h.similarity >= threshold]
        if not eligible:
            return {"evidence": []}
        grade = await kb.provider.grade(state["request"].question, eligible)
        ids = set(grade.chunk_ids)
        if not grade.sufficient or not ids.issubset({h.chunk_id for h in eligible}):
            return {"evidence": []}
        return {"evidence": [h for h in eligible if h.chunk_id in ids]}

    async def retry_or_abstain(state: State) -> State:
        if state["retry_count"] == 0:
            return {"retry_count": 1}
        return abstain()

    async def synthesizer(state: State) -> State:
        draft = await kb.provider.synthesize(state["request"].question, state["evidence"])
        return {"draft": draft}

    async def citation_verifier(state: State) -> State:
        draft = state["draft"]
        sources = verified_sources(draft, state["evidence"])
        if not sources:
            return abstain(invalid=True)
        cited = {s.chunk_id for s in sources}
        verdict = await kb.provider.verify(
            state["request"].question,
            [h for h in state["evidence"] if h.chunk_id in cited],
            draft,
        )
        if not verdict.answers_question or verdict.supported != [True] * len(sources):
            return abstain(invalid=True)
        answer = "\n".join(
            f"{claim.statement.strip()} [Source {source.source_id}]"
            for claim, source in zip(draft.claims, sources, strict=True)
        )
        return {"answer": answer, "sources": sources, "reason": None}

    graph = StateGraph(State)
    for node in (
        query_rewriter,
        retriever,
        relevance_grader,
        retry_or_abstain,
        synthesizer,
        citation_verifier,
    ):
        graph.add_node(node.__name__, timed(node))
    graph.add_edge(START, "query_rewriter")
    graph.add_edge("query_rewriter", "retriever")
    graph.add_edge("retriever", "relevance_grader")
    graph.add_conditional_edges(
        "relevance_grader",
        lambda s: bool(s["evidence"]),
        {True: "synthesizer", False: "retry_or_abstain"},
    )
    graph.add_conditional_edges(
        "retry_or_abstain", lambda s: bool(s.get("reason")), {True: END, False: "query_rewriter"}
    )
    graph.add_edge("synthesizer", "citation_verifier")
    graph.add_edge("citation_verifier", END)
    return graph.compile(name="CiteTrail")


class Workflow:
    def __init__(self, kb: RetrievalBackend, settings: Settings):
        self.settings = settings
        self.graph = build_graph(kb, settings.min_similarity)
        self.client: Client | None = None
        key = settings.langchain_api_key.get_secret_value().strip()
        if settings.langchain_tracing_v2 and key:
            try:
                self.client = Client(
                    api_key=key, hide_inputs=True, hide_outputs=True, timeout_ms=2000
                )
            except Exception:
                logger.warning("Tracing unavailable. Continuing with local timings.")

    async def close(self) -> None:
        if self.client:
            await asyncio.to_thread(self.client.close, timeout=2)

    async def run(self, request: ChatRequest) -> ChatResponse:
        start = perf_counter()
        callbacks = []
        if self.client:
            callbacks.append(
                LangChainTracer(client=self.client, project_name=self.settings.langchain_project)
            )
        # Override ambient settings, including a tracing flag without a key.
        with tracing_context(
            enabled=self.client is not None,
            client=self.client,
            project_name=self.settings.langchain_project,
        ):
            state = await self.graph.ainvoke(
                State(request=request, retry_count=0, trace=[]),
                config={"callbacks": callbacks, "recursion_limit": 14},
            )
        return ChatResponse(
            answer=state["answer"],
            sources=state["sources"],
            reason=state["reason"],
            retrieved=[Reference.model_validate(h.model_dump()) for h in state["hits"]],
            route=[step.node for step in state["trace"]],
            retry_count=state["retry_count"],
            groundedness="abstained" if state["reason"] else "verified",
            trace=state["trace"],
            latency_ms=round((perf_counter() - start) * 1000, 3),
        )
