from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Connection, DateTime, ForeignKey, Index, MetaData, String, Text, func, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from app.config import Settings


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    chunk_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    # The fixed dimension is set when creating the table; never alter an existing index.
    embedding: Mapped[list[float]] = mapped_column(Vector())


hnsw = Index(
    "ix_chunks_embedding_hnsw",
    DocumentChunk.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
)


def make_engine(settings: Settings) -> AsyncEngine:
    raw = settings.database_url.get_secret_value().strip()
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw.removeprefix("postgres://")
    url = make_url(raw)
    if url.drivername in {"postgresql", "postgresql+psycopg"}:
        # Use libpq for Neon URLs. Preserve sslmode, channel_binding and escaped credentials.
        return create_async_engine(
            url.set(drivername="postgresql+psycopg"),
            poolclass=NullPool,
            hide_parameters=True,
            connect_args={"connect_timeout": 10, "prepare_threshold": None},
        )
    return create_async_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        pool_timeout=10,
        connect_args={"timeout": 10, "command_timeout": 30},
    )


class Database:
    def __init__(self, engine: AsyncEngine):
        self.engine = engine
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def initialize(self, settings: Settings) -> None:
        async with self.engine.begin() as conn:
            if settings.auto_init_db:
                # Serialize startup DDL across ASGI workers.
                await conn.execute(text("SELECT pg_advisory_xact_lock(54783021)"))
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                await conn.run_sync(create_tables, settings.embedding_dimensions)
            dimension = await conn.scalar(
                text(
                    "SELECT atttypmod FROM pg_attribute WHERE attrelid='document_chunks'::regclass "
                    "AND attname='embedding' AND NOT attisdropped"
                )
            )
            if dimension != settings.embedding_dimensions:
                raise RuntimeError(
                    "Embedding dimension mismatch. Restore the original setting or re-index in a fresh database."
                )


def create_tables(conn: Connection, dimensions: int) -> None:
    # Copy metadata so tests, workers and evaluation schemas never mutate the shared ORM.
    metadata = MetaData()
    Base.metadata.tables[Document.__tablename__].to_metadata(metadata)
    chunks = Base.metadata.tables[DocumentChunk.__tablename__].to_metadata(metadata)
    chunks.c.embedding.type = Vector(dimensions)
    metadata.create_all(conn)
    for index in chunks.indexes:
        if index.name == hnsw.name:
            index.create(conn, checkfirst=True)
