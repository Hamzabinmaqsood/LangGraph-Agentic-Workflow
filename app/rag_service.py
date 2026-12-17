"""Shared application services for HTTP, the graph and read-only MCP tools."""

import asyncio
import io
import re
from pathlib import PurePosixPath

from pypdf import PdfReader
from sqlalchemy import delete, select

from app.database import Database, Document, DocumentChunk
from app.errors import ServiceError
from app.provider import Provider
from app.schemas import ChatRequest, Chunk, DocumentInfo, Hit, Indexed

MAX_BYTES = 8 * 1024 * 1024
MAX_CHUNKS = 256
MAX_PAGES = 150


def chunk_text(text: str, chunk_size: int = 900, overlap: int = 150) -> list[str]:
    if not 0 <= overlap < chunk_size:
        raise ValueError("Invalid chunk boundaries.")
    cleaned = " ".join(text.split())
    chunks = []
    for start in range(0, len(cleaned), chunk_size - overlap):
        chunks.append(cleaned[start : start + chunk_size].strip())
        if start + chunk_size >= len(cleaned):
            break
    return chunks


def parse_upload(name: str, data: bytes) -> tuple[str, str, list[str]]:
    filename = PurePosixPath(name.replace("\\", "/")).name.strip()
    if not filename or len(filename) > 255 or re.search(r"[\x00-\x1f\x7f]", filename):
        raise ServiceError(400, "Invalid filename.")
    if not data:
        raise ServiceError(400, "The file is empty.")
    if len(data) > MAX_BYTES:
        raise ServiceError(413, "Maximum file size is 8 MiB.")
    ext = PurePosixPath(filename).suffix.lower()
    types = {".pdf": "application/pdf", ".md": "text/markdown", ".txt": "text/plain"}
    if ext not in types:
        raise ServiceError(415, "Choose a PDF, Markdown or text file.")
    try:
        if ext == ".pdf":
            pdf = PdfReader(io.BytesIO(data))
            if pdf.is_encrypted:
                raise ServiceError(422, "Encrypted PDFs are not supported.")
            if len(pdf.pages) > MAX_PAGES:
                raise ServiceError(413, "PDF exceeds 150 pages.")
            pages, size = [], 0
            for page in pdf.pages:
                page_text = page.extract_text() or ""
                size += len(page_text)
                if size > MAX_BYTES:
                    raise ServiceError(413, "PDF text is too large.")
                pages.append(page_text)
            raw = "\n\n".join(pages)
        else:
            raw = data.decode("utf-8-sig")
    except ServiceError:
        raise
    except Exception:
        raise ServiceError(
            422, "Cannot read the document. Use a valid PDF or UTF-8 text."
        ) from None
    if "\x00" in raw:
        raise ServiceError(422, "Document contains binary data.")
    chunks = chunk_text(raw)
    if not chunks:
        raise ServiceError(422, "No extractable text found.")
    if len(chunks) > MAX_CHUNKS:
        raise ServiceError(413, "Document exceeds 256 chunks. Split it into smaller files.")
    return filename, types[ext], chunks


class KnowledgeBase:
    def __init__(self, db: Database, provider: Provider):
        self.db = db
        self.provider = provider

    async def ingest(self, name: str, payload: bytes) -> Indexed:
        filename, mime, chunks = await asyncio.to_thread(parse_upload, name, payload)
        embeddings = await self.provider.embed(chunks, query=False)
        if len(chunks) != len(embeddings):
            raise ServiceError(502, "Incomplete embedding batch.")
        async with self.db.sessions.begin() as session:
            doc = Document(filename=filename, content_type=mime, chunk_count=len(chunks))
            session.add(doc)
            await session.flush()
            session.add_all(
                [
                    DocumentChunk(
                        document_id=doc.id,
                        chunk_index=i,
                        content=part,
                        embedding=vector,
                    )
                    for i, (part, vector) in enumerate(zip(chunks, embeddings, strict=True))
                ]
            )
            return Indexed(id=doc.id, filename=filename, chunk_count=len(chunks))

    async def documents(self, limit: int = 100, before_id: int | None = None) -> list[DocumentInfo]:
        stmt = select(Document).order_by(Document.id.desc()).limit(limit)
        if before_id is not None:
            stmt = stmt.where(Document.id < before_id)
        async with self.db.sessions() as session:
            return [DocumentInfo.model_validate(d) for d in await session.scalars(stmt)]

    async def delete(self, document_id: int) -> None:
        async with self.db.sessions.begin() as session:
            stmt = delete(Document).where(Document.id == document_id).returning(Document.id)
            if await session.scalar(stmt) is None:
                raise ServiceError(404, "Document not found.")

    async def chunks(self, document_id: int, offset: int, limit: int) -> list[Chunk]:
        stmt = (
            _chunk_columns()
            .where(Document.id == document_id)
            .order_by(DocumentChunk.chunk_index)
            .offset(offset)
            .limit(limit)
        )
        async with self.db.sessions() as session:
            rows = (await session.execute(stmt)).mappings().all()
            if not rows and await session.get(Document, document_id) is None:
                raise ServiceError(404, "Document not found.")
            return [Chunk.model_validate(row) for row in rows]

    async def search(self, request: ChatRequest) -> list[Hit]:
        (vector,) = await self.provider.embed([request.question], query=True)
        distance = DocumentChunk.embedding.cosine_distance(vector)
        stmt = _chunk_columns().add_columns(distance.label("distance"))
        if request.document_ids is not None:
            # Materialize the subset first. Global ANN then post-filtering can miss rare IDs.
            subset = (
                stmt.where(DocumentChunk.document_id.in_(request.document_ids))
                .cte("subset")
                .prefix_with("MATERIALIZED")
            )
            stmt = select(subset).order_by(subset.c.distance, subset.c.chunk_id)
        else:
            # ORDER BY the distance operator directly to retain HNSW eligibility.
            stmt = stmt.order_by(distance)
        async with self.db.sessions() as session:
            rows = (await session.execute(stmt.limit(request.top_k))).mappings()
            return [Hit(**row, similarity=round(1.0 - float(row["distance"]), 6)) for row in rows]


def _chunk_columns():
    return select(
        DocumentChunk.id.label("chunk_id"),
        DocumentChunk.document_id,
        Document.filename,
        DocumentChunk.chunk_index,
        DocumentChunk.content,
    ).join(Document, Document.id == DocumentChunk.document_id)
