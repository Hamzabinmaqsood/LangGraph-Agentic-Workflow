import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app.agent.workflow import Workflow
from app.schemas import ChatRequest, Claim, Draft, Grade, Hit, Verdict
from eval.baseline import Baseline

QUERY = ChatRequest(question="What is the backup region?", document_ids=[2], top_k=1)
HIT = Hit(
    chunk_id=91,
    document_id=2,
    chunk_index=3,
    filename="notes.md",
    content="The backup region is Dublin.",
    similarity=0.91,
)


def fake_store():
    store = Mock(provider=Baseline(768))
    store.search = AsyncMock(return_value=[HIT])
    return store


async def test_verified_and_isolated_state(settings):
    graph = Workflow(fake_store(), settings)
    good, bad = await asyncio.gather(
        graph.run(QUERY), graph.run(ChatRequest(question="Refund policy?"))
    )
    assert good.answer == HIT.content + " [Source 1]"
    assert good.route == [
        "query_rewriter",
        "retriever",
        "relevance_grader",
        "synthesizer",
        "citation_verifier",
    ]
    assert good.retry_count == 0 and good.sources[0].chunk_id == 91
    assert good.latency_ms > 0 and all(s.latency_ms >= 0 for s in good.trace)
    assert bad.groundedness == "abstained" and bad.retry_count == 1
    assert not bad.sources and bad.reason == "insufficient_evidence"


async def test_retry_preserves_filter_and_grades_original(settings):
    store = fake_store()
    store.search.side_effect = [[], [HIT]]
    store.provider.grade = AsyncMock(return_value=Grade(sufficient=True, chunk_ids=[91]))
    result = await Workflow(store, settings).run(QUERY)
    assert result.groundedness == "verified" and result.retry_count == 1
    first, second = (call.args[0] for call in store.search.await_args_list)
    assert first.question != second.question
    assert second.top_k == first.top_k and second.document_ids == [2]
    store.provider.grade.assert_awaited_once_with(QUERY.question, [HIT])


@pytest.mark.parametrize("hits", [[], [HIT.model_copy(update={"similarity": 0.001})]])
async def test_no_evidence_stops_after_two_searches(settings, hits):
    store = fake_store()
    store.search.return_value = hits
    store.provider.grade = AsyncMock()
    store.provider.synthesize = AsyncMock()
    result = await Workflow(store, settings).run(QUERY)
    assert result.route.count("retriever") == 2 and result.route[-1] == "retry_or_abstain"
    assert result.groundedness == "abstained" and not result.sources
    store.provider.grade.assert_not_called()
    store.provider.synthesize.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"chunk_id": 999},
        {"quote": "Leeds."},
        {"statement": "Dublin [Source 100]"},
        {"statement": ""},
        {"quote": " "},
    ],
)
async def test_invalid_citation_suppresses_whole_answer(settings, changes):
    store = fake_store()
    claim = Claim(statement="Dublin.", chunk_id=91, quote="Dublin")
    store.provider.synthesize = AsyncMock(
        return_value=Draft(claims=[claim, claim.model_copy(update=changes)])
    )
    store.provider.verify = AsyncMock()
    result = await Workflow(store, settings).run(QUERY)
    assert result.reason == "citation_check_failed" and not result.sources
    assert "Dublin" not in result.answer
    store.provider.verify.assert_not_called()


@pytest.mark.parametrize(("complete", "votes"), [(True, []), (True, [False]), (False, [True])])
async def test_verifier_must_support_every_claim_and_whole_answer(settings, complete, votes):
    store = fake_store()
    store.provider.verify = AsyncMock(
        return_value=Verdict(answers_question=complete, supported=votes)
    )
    result = await Workflow(store, settings).run(QUERY)
    assert result.groundedness == "abstained" and "Dublin" not in result.answer


async def test_tracing_flag_without_key_is_off(settings, monkeypatch):
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    settings.langchain_tracing_v2 = True
    graph = Workflow(fake_store(), settings)
    assert graph.client is None
    assert (await graph.run(QUERY)).groundedness == "verified"


async def test_opt_in_trace_exports_actual_node_runs(settings, monkeypatch):
    import secrets

    from langchain_core.tracers.langchain import wait_for_all_tracers
    from langsmith import Client
    from pydantic import SecretStr

    settings.langchain_tracing_v2 = True
    settings.langchain_api_key = SecretStr(secrets.token_hex(16))
    settings.langchain_project = "test-project"
    client = Mock(spec=Client)
    factory = Mock(return_value=client)
    monkeypatch.setattr("app.agent.workflow.Client", factory)
    workflow = Workflow(fake_store(), settings)
    result = await workflow.run(QUERY)
    wait_for_all_tracers()
    await workflow.close()
    assert factory.call_args.kwargs["hide_inputs"] and factory.call_args.kwargs["hide_outputs"]
    runs = [call.kwargs for call in client.create_run.call_args_list]
    assert set(result.route) <= {run["name"] for run in runs}
    assert all(run["session_name"] == settings.langchain_project for run in runs)
    assert client.update_run.call_count >= len(result.route)
