"""Run from the repository root with python eval/run_eval.py [--provider gemini]."""

import argparse
import asyncio
import json
import math
import platform
import re
import statistics
import sys
from pathlib import Path
from time import perf_counter

import httpx
from pydantic import BaseModel, SecretStr
from sqlalchemy import text

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.main import create_app
from app.provider import Gemini, Provider
from app.rag_service import KnowledgeBase, chunk_text
from app.schemas import ChatResponse
from eval.baseline import Baseline
from eval.isolation import isolated_database


class Case(BaseModel):
    question: str
    expected: dict[str, str]


class Dataset(BaseModel):
    documents: dict[str, str]
    cases: list[Case]


def score(case: Case, result: ChatResponse, corpus: dict[str, str]) -> dict:
    # Check gold chunks, exact quotes, inline labels and expected facts independently of the model.
    gold = set(case.expected)
    hits = {f"{h.filename}#{h.chunk_index}" for h in result.retrieved}
    cited = {f"{s.filename}#{s.chunk_index}" for s in result.sources}
    inline = re.findall(r"\[Source (\d+)\]", result.answer)
    ids = [str(s.source_id) for s in result.sources]
    supported = bool(gold) and (
        result.groundedness == "verified"
        and inline == ids
        and cited == gold
        and all(
            s.excerpt and s.excerpt in corpus.get(f"{s.filename}#{s.chunk_index}", "")
            for s in result.sources
        )
        and all(
            fact.casefold() in result.answer.casefold()
            and any(
                f"{s.filename}#{s.chunk_index}" == name and fact.casefold() in s.excerpt.casefold()
                for s in result.sources
            )
            for name, fact in case.expected.items()
        )
    )
    return {
        "question": case.question,
        "kind": "multi" if len(gold) > 1 else "single" if gold else "unanswerable",
        "hit": gold <= hits if gold else None,
        "grounded": supported if gold else None,
        "abstained": result.groundedness == "abstained" and not result.sources,
        "retry_count": result.retry_count,
        "reason": result.reason,
    }


def summarize(rows: list[dict]) -> dict:
    positives = [r for r in rows if r["kind"] != "unanswerable"]
    negatives = [r for r in rows if r["kind"] == "unanswerable"]
    multi = [r for r in positives if r["kind"] == "multi"]
    times = sorted(r["latency_ms"] for r in rows)

    def metric(group: list[dict], field: str) -> dict:
        successes = sum(row[field] for row in group)
        return {
            "passed": successes,
            "total": len(group),
            "rate": round(successes / len(group), 4) if group else None,
        }

    return {
        "requests": len(rows),
        "retrieval_hit": metric(positives, "hit"),
        "citation_groundedness": metric(positives, "grounded"),
        "multi_groundedness": metric(multi, "grounded"),
        "abstention_accuracy": metric(negatives, "abstained"),
        "false_abstentions": sum(r["abstained"] for r in positives),
        "retries": sum(r["retry_count"] for r in rows),
        "p50_ms": round(statistics.median(times), 3),
        "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
    }


async def evaluate(args: argparse.Namespace) -> dict:
    dataset = Dataset.model_validate_json(args.dataset.read_text(encoding="utf-8"))
    corpus = {
        f"{name}#{i}": chunk
        for name, content in dataset.documents.items()
        for i, chunk in enumerate(chunk_text(content))
    }
    if not dataset.cases or any(
        not fact or fact not in corpus.get(key, "")
        for c in dataset.cases
        for key, fact in c.expected.items()
    ):
        raise ValueError("Check dataset cases and gold chunk references.")
    settings = Settings(api_token=SecretStr(""), langchain_tracing_v2=False)
    provider: Provider
    if args.provider == "gemini":
        if not settings.gemini_api_key.get_secret_value().strip():
            raise ValueError("Set GEMINI_API_KEY for live evaluation.")
        provider = Gemini(settings)
    else:
        settings = settings.model_copy(update={"min_similarity": 0.12, "embedding_dimensions": 768})
        provider = Baseline(settings.embedding_dimensions)
    rows = []
    try:
        async with isolated_database(settings) as db:
            async with db.sessions() as session:
                versions = (
                    await session.execute(
                        text(
                            "SELECT current_setting('server_version'), extversion FROM pg_extension WHERE extname='vector'"
                        )
                    )
                ).one()
            # No ASGI lifespan here. Only the temporary schema may be initialized.
            api = create_app(settings, KnowledgeBase(db, provider))
            transport = httpx.ASGITransport(app=api)
            async with httpx.AsyncClient(transport=transport, base_url="http://eval") as client:
                for name, content in dataset.documents.items():
                    response = await client.post(
                        "/ingest", files={"file": (name, content.encode())}
                    )
                    response.raise_for_status()
                for _ in range(args.repeat):
                    for case in dataset.cases:
                        start = perf_counter()
                        response = await client.post(
                            "/chat", json={"question": case.question, "top_k": args.top_k}
                        )
                        response.raise_for_status()
                        result = ChatResponse.model_validate(response.json())
                        elapsed = round(1000 * (perf_counter() - start), 3)
                        rows.append({**score(case, result, corpus), "latency_ms": elapsed})
    finally:
        await provider.close()
    return {
        "provider": args.provider,
        "python": platform.python_version(),
        "postgres": versions[0],
        "pgvector": versions[1],
        "top_k": args.top_k,
        "min_similarity": settings.min_similarity,
        "dimensions": settings.embedding_dimensions,
        "cases": len(dataset.cases),
        "documents": len(dataset.documents),
        "chunks": len(corpus),
        "summary": summarize(rows),
        "results": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("baseline", "gemini"), default="baseline")
    parser.add_argument("--dataset", type=Path, default=Path(__file__).with_name("dataset.json"))
    parser.add_argument("--top-k", type=int, choices=range(1, 11), default=4)
    parser.add_argument("--repeat", type=int, choices=range(1, 101), default=1)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(evaluate(args)), indent=2))


if __name__ == "__main__":
    main()
