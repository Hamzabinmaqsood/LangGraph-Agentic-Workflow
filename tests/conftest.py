import os

import pytest
from pydantic import SecretStr

from app.config import Settings
from app.rag_service import KnowledgeBase
from eval.baseline import Baseline
from eval.isolation import isolated_database


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        gemini_api_key=SecretStr(""),
        api_token=SecretStr(""),
        langchain_tracing_v2=False,
        langchain_api_key=SecretStr(""),
        embedding_dimensions=768,
        min_similarity=0.12,
    )


@pytest.fixture
async def store(settings):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL for pgvector integration tests.")
    settings.database_url = SecretStr(url)
    async with isolated_database(settings) as db:
        yield KnowledgeBase(db, Baseline(settings.embedding_dimensions))
