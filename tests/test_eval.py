import argparse
from pathlib import Path

from eval.run_eval import evaluate


async def test_benchmark_uses_separate_schema_and_reports_misses(store, monkeypatch):
    # An existing nonempty schema must never be part of the benchmark.
    await store.ingest("private.md", b"An unrelated backup region is Madrid.")
    monkeypatch.setenv("DATABASE_URL", store.db.engine.url.render_as_string(hide_password=False))
    result = await evaluate(
        argparse.Namespace(
            dataset=Path("eval/dataset.json"),
            provider="baseline",
            top_k=4,
            repeat=1,
        )
    )
    stats = result["summary"]
    assert stats["requests"] == 18
    assert stats["retrieval_hit"]["passed"] == 12
    assert stats["citation_groundedness"]["passed"] >= 10
    assert stats["abstention_accuracy"]["passed"] == 6
    assert stats["p95_ms"] >= stats["p50_ms"] > 0
    assert [d.filename for d in await store.documents()] == ["private.md"]
    assert any(case["grounded"] and case["retry_count"] for case in result["results"])
