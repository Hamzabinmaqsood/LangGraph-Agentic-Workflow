from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Id = Annotated[int, Field(ge=1, le=2147483647, strict=True)]
Question = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00]+$"),
]
TopK = Annotated[int, Field(ge=1, le=10, strict=True)]
DocumentIds = Annotated[list[Id], Field(min_length=1, max_length=25)]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Question
    top_k: TopK = 4
    document_ids: DocumentIds | None = None


class DocumentInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    filename: str
    content_type: str
    chunk_count: int
    created_at: datetime


class Indexed(BaseModel):
    id: int
    filename: str
    chunk_count: int
    status: Literal["indexed"] = "indexed"


class Deleted(BaseModel):
    deleted_id: int
    status: Literal["deleted"] = "deleted"


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    model_configured: bool
    public_demo: bool = False
    workspace_available: bool = True
    max_upload_mib: int = 8


class Chunk(BaseModel):
    chunk_id: int
    document_id: int
    filename: str
    chunk_index: int
    content: str


class Hit(Chunk):
    similarity: float


class Reference(BaseModel):
    chunk_id: int
    document_id: int
    filename: str
    chunk_index: int
    similarity: float


class Source(Reference):
    source_id: int
    excerpt: str


class Step(BaseModel):
    node: str
    latency_ms: float
    attempt: int
    count: int | None = None


class ChatResponse(BaseModel):
    answer: str
    sources: list[Source]
    retrieved: list[Reference]
    route: list[str]
    retry_count: Literal[0, 1]
    groundedness: Literal["verified", "abstained"]
    reason: Literal["insufficient_evidence", "citation_check_failed"] | None
    trace: list[Step]
    latency_ms: float


# Model I/O is untrusted. No free-form text outside the checked claims is returned.
class Grade(BaseModel):
    sufficient: bool
    chunk_ids: list[int]


class Claim(BaseModel):
    statement: str
    chunk_id: int
    quote: str


class Draft(BaseModel):
    claims: list[Claim]


class Verdict(BaseModel):
    answers_question: bool
    supported: list[bool]
