from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class IngestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: UUID
    version_id: UUID


class ChunkRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str = Field(min_length=1, max_length=100_000)
    token_count: int = Field(gt=0, le=512)
    page_start: int = Field(gt=0)
    page_end: int = Field(gt=0)
    section_path: list[str] = Field(max_length=32)
    kind: str = Field(pattern="^(paragraph|table|list|unknown)$")


class ChildResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    page_count: int = Field(gt=0, le=1000)
    parser_name: str = Field(min_length=1, max_length=64)
    parser_version: str = Field(min_length=1, max_length=64)
    parser_profile: str = Field(pattern="^(standard|light)$")
    chunker_version: str = Field(min_length=1, max_length=128)
    tokenizer_name: str = Field(min_length=1, max_length=256)
    tokenizer_revision: str = Field(min_length=1, max_length=128)
    chunk_max_tokens: int = Field(gt=0, le=512)
    chunks: list[ChunkRecord] = Field(max_length=10_000)
    peak_memory_bytes: int | None = Field(default=None, gt=0)


class ChildError(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    error_code: str = Field(
        pattern=(
            "^(encrypted|corrupt_pdf|no_text_layer|too_many_pages|parse_timeout|"
            "parse_failed|resource_limit|empty_content)$"
        )
    )
