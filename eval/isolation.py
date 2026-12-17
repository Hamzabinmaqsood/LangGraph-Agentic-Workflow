"""Only create and clean up a randomly named schema owned by this run."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.schema import CreateSchema, DropSchema

from app.config import Settings
from app.database import Database, create_tables, make_engine


@asynccontextmanager
async def isolated_database(settings: Settings) -> AsyncIterator[Database]:
    schema = "rag_eval_" + uuid4().hex
    engine = make_engine(settings).execution_options(schema_translate_map={None: schema})
    try:
        async with engine.begin() as conn:
            if not await conn.scalar(
                text("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector')")
            ):
                raise RuntimeError("Install the vector extension in the test database first.")
            await conn.execute(CreateSchema(schema))
            await conn.run_sync(create_tables, settings.embedding_dimensions)
        try:
            yield Database(engine)
        finally:
            async with engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
    finally:
        await engine.dispose()
