from typing import Literal

from pydantic import BaseModel, Field


class NoteCreate(BaseModel):
    content: str = Field(min_length=1)
    mode: Literal["defer", "normal"] = "normal"


class NoteUpdate(BaseModel):
    content: str = Field(min_length=1)


class SummaryUpdate(BaseModel):
    summary: str = Field(max_length=500)


class TagCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)


class TagUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=50)


class ApplyTags(BaseModel):
    tag_names: list[str]


class TagOut(BaseModel):
    id: int
    name: str


class NoteOut(BaseModel):
    id: int
    content: str
    summary: str
    domain: Literal["work", "life", "other"] = "work"
    classify_status: str
    created_at: str
    updated_at: str
    tags: list[TagOut]
    suggested_tags: list[str] = []
    search_match: str | None = None


class DomainUpdate(BaseModel):
    domain: Literal["work", "life", "other"]


class AnalyzeResult(BaseModel):
    summary: str
    domain: Literal["work", "life", "other"] = "work"
    suggested_tags: list[str]
    suggest_new: list[str]
