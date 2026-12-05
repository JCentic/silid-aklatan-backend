from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, StringConstraints

from app.schemas.book import MAX_TEXT_LENGTH, BookOut, clean_text

ChatMessage = Annotated[
    str, BeforeValidator(clean_text), StringConstraints(min_length=1, max_length=MAX_TEXT_LENGTH)
]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: ChatMessage


class RecommendationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    book: BookOut
    # Written by the AI. It is not checked against the book.
    reason: str


class ChatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    recommendations: list[RecommendationOut]
    # Something to show when there is no book to recommend.
    message: str | None
    remaining_today: int
