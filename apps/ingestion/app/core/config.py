from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    app_name: str = "Vylix Ingestion Service"
    environment: str = "development"
    port: int = Field(default=4001)
    api_prefix: str = "/api/v1"
    docs_enabled: bool = Field(default=True)

    # Database
    database_url: str = Field(
        default="postgresql://postgres:postgres@localhost:5432/vylix"
    )
    direct_url: str = Field(
        default="postgresql://postgres:postgres@localhost:5432/vylix"
    )

    # Redis — rate-limiting & caching
    redis_url: str = Field(default="redis://localhost:6379/0")

    # Uploads
    max_upload_mb: int = Field(default=50, ge=1)
    upload_dir: Path = Field(default=Path("./storage/uploads"))
    temp_dir: Path = Field(default=Path("./tmp"))

    # Supabase Auth
    supabase_url: str = Field(default="")
    supabase_jwt_secret: str = Field(default="")

    # Cloudflare R2 (S3-compatible; zero egress)
    r2_account_id: str = Field(default="")
    r2_access_key_id: str = Field(default="")
    r2_secret_access_key: str = Field(default="")
    r2_storage_bucket: str = Field(default="vylix-materials")
    r2_avatars_bucket: str = Field(default="vylix-avatars")
    r2_storage_public_base_url: str = Field(default="")
    r2_avatars_public_base_url: str = Field(default="")
    r2_public_base_url: str = Field(default="")

    # Vector search
    vector_store_backend: str = Field(default="auto")
    embedding_provider: str = Field(default="bge-m3")
    embedding_model: str = Field(default="gemini-embedding-001")
    embedding_dimensions: int = Field(default=1024)
    embedding_batch_size: int = Field(default=64)
    embedding_cache_ttl_seconds: int = Field(default=604800)

    # BGE-M3 (self-hosted)
    bge_m3_model: str = Field(default="BAAI/bge-m3")
    bge_m3_device: str = Field(default="cpu")
    embedding_candidate_count: int = Field(default=50)
    embedding_dense_weight: float = Field(default=0.5)
    embedding_colbert_weight: float = Field(default=0.6)
    embedding_rerank_candidates: int = Field(default=20)

    # Qdrant sidecar
    qdrant_enabled: bool = Field(default=False)
    qdrant_reads_enabled: bool = Field(default=False)
    qdrant_shadow_queries_enabled: bool = Field(default=False)
    qdrant_url: str = Field(default="")
    qdrant_api_key: str = Field(default="")
    qdrant_collection: str = Field(default="vylix_materials")
    qdrant_upsert_batch_size: int = Field(default=64, ge=1, le=256)

    # Error tracking
    sentry_dsn: str | None = Field(default=None)
    sentry_traces_sample_rate: float = Field(default=0.1)

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
