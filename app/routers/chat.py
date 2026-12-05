"""The recommendation chatbot, for students."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import (
    expire_pickups,
    get_db,
    get_recommender,
    limit_chat_messages,
    require_student,
)
from app.models.profile import Profile
from app.schemas.chat import ChatRequest, ChatResponse
from app.services import chat
from app.services.ai import AIUnavailableError, Recommender

UNAVAILABLE = "The chatbot is not available right now. Use catalog search."
FULL_TODAY = "The chatbot has reached today's limit for everyone. Use catalog search."

# The check is on the router, so no path can be added without one.
router = APIRouter(
    tags=["chatbot"],
    dependencies=[Depends(require_student), Depends(limit_chat_messages), Depends(expire_pickups)],
    responses={
        401: {"description": "Not authenticated or invalid token"},
        403: {"description": "Not an active student"},
        409: {"description": "No profile yet"},
    },
)


@router.post(
    "/chat/recommendations",
    responses={
        429: {"description": "Too many messages, or today's requests are used up"},
        503: {"description": "The AI service is not available, or full for today"},
    },
)
def recommend_books(
    body: ChatRequest,
    student: Profile = Depends(require_student),
    ask: Recommender | None = Depends(get_recommender),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> ChatResponse:
    """Recommend up to 3 catalog books. Tell students not to type personal details."""
    unavailable = HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE)
    if ask is None:
        raise unavailable
    try:
        result = chat.recommend(
            db,
            student.id,
            body.message,
            ask,
            settings.chat_daily_limit,
            settings.chat_system_daily_limit,
        )
    except chat.DailyLimitError:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"You have used today's {settings.chat_daily_limit} chatbot requests",
        ) from None
    except chat.SystemLimitError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, FULL_TODAY) from None
    except AIUnavailableError:
        raise unavailable from None
    return ChatResponse.model_validate(result)
