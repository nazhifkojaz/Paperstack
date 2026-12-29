import json
from datetime import datetime
from typing import Annotated, Any, Optional
from uuid import UUID
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

# Annotation Sets


class AnnotationSetBase(BaseModel):
    name: str = Field(..., max_length=255)
    color: Optional[str] = Field(default="#FFFF00", max_length=7)


class AnnotationSetCreate(AnnotationSetBase):
    pdf_id: UUID
    source: Optional[str] = Field(default="manual", max_length=20)


class AnnotationSetUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    color: Optional[str] = Field(None, max_length=7)


class AnnotationSetResponse(AnnotationSetBase):
    id: UUID
    pdf_id: UUID
    user_id: UUID
    source: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Annotations


class AnnotationBase(BaseModel):
    page_number: int
    type: str = Field(..., max_length=20)  # 'highlight', 'rect', 'note'
    rects: list[dict[str, float]]  # JSON array of {x, y, w, h} normalized rects
    selected_text: Optional[str] = None
    note_content: Optional[str] = None
    color: Optional[str] = Field(None, max_length=7)


# Limits for what comes in, far above what the site sends. They are not in
# AnnotationBase, because what is stored already has to stay readable.
Rects = Annotated[list[dict[str, float]], Field(max_length=5000)]
LongText = Annotated[str, Field(max_length=50_000)]


def _not_too_large(metadata: dict[str, Any]) -> dict[str, Any]:
    if len(json.dumps(metadata)) > 200_000:
        raise ValueError("The metadata is too large.")
    return metadata


Metadata = Annotated[dict[str, Any], AfterValidator(_not_too_large)]


class AnnotationCreate(AnnotationBase):
    set_id: UUID
    rects: Rects
    selected_text: Optional[LongText] = None
    note_content: Optional[LongText] = None
    ann_metadata: Optional[Metadata] = Field(None, alias="metadata")


class AnnotationUpdate(BaseModel):
    page_number: Optional[int] = None
    rects: Optional[Rects] = None
    selected_text: Optional[LongText] = None
    note_content: Optional[LongText] = None
    color: Optional[str] = Field(None, max_length=7)
    ann_metadata: Optional[Metadata] = Field(None, alias="metadata")


class AnnotationResponse(AnnotationBase):
    id: UUID
    set_id: UUID
    # ann_metadata maps to the ORM attribute name; serialized as 'metadata' in JSON output
    ann_metadata: Optional[Any] = Field(None, serialization_alias="metadata")
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)
