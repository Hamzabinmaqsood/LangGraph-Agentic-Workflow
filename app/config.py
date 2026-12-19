from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://raguser:ragpassword@localhost:5432/ragdb"
    )
    vercel: bool = False
    auto_init_db: bool = True
    gemini_api_key: SecretStr = SecretStr("")
    api_token: SecretStr = SecretStr("")
    embedding_model: Literal["gemini-embedding-001"] = "gemini-embedding-001"
    embedding_dimensions: int = Field(default=768, ge=128, le=2000)
    chat_model: str = Field(default="gemini-3.5-flash-lite", min_length=1)
    min_similarity: float = Field(default=0.35, ge=0, le=1)
    model_timeout_seconds: float = Field(default=20, gt=0, le=120)
    chat_timeout_seconds: float = Field(default=90, gt=0, le=600)
    ingest_timeout_seconds: float = Field(default=180, gt=0, le=1800)
    langchain_tracing_v2: bool = False
    langchain_api_key: SecretStr = SecretStr("")
    langchain_project: str = "citetrail-rag"
