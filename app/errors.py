"""One safe answer, and one safe log entry, for unexpected errors."""

import logging
import traceback

from fastapi.exceptions import RequestValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("app.errors")


def describe_safely(error: BaseException) -> str:
    """The error's type and where it happened, without its text.

    Error text can hold emails, student IDs, tokens, or database details.
    """
    places = " <- ".join(
        f"{frame.filename}:{frame.lineno} in {frame.name}"
        for frame in reversed(traceback.extract_tb(error.__traceback__))
    )
    return f"{type(error).__name__} at {places}"


async def hide_input_in_validation_error(
    request: Request, error: RequestValidationError
) -> JSONResponse:
    """The usual 422 answer, without repeating what was sent, such as a student ID."""
    problems = [
        {"type": item["type"], "loc": list(item["loc"]), "msg": item["msg"]}
        for item in error.errors()
    ]
    return JSONResponse({"detail": problems}, status_code=422)


class UnexpectedErrorMiddleware:
    """Turns an unexpected error into a 500 answer.

    It must sit inside CORSMiddleware, so browsers can read the answer.
    FastAPI's own errors, such as 404 and 422, are handled before this.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def track_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, track_send)
        except Exception as error:
            # The route pattern, such as /students/{id}, not the real address.
            route = getattr(scope.get("route"), "path", "unknown route")
            logger.error(
                "Unexpected error on %s %s: %s",
                scope["method"],
                route,
                describe_safely(error),
            )
            if response_started:
                # Too late to send a 500. End without the original error text.
                raise RuntimeError("The response failed after it started.") from None
            response = JSONResponse({"detail": "Internal server error"}, status_code=500)
            await response(scope, receive, send)
