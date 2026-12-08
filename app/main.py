from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.errors import UnexpectedErrorMiddleware, hide_input_in_validation_error
from app.routers import accounts, auth, books, borrowing, chat, health, me, staff_borrowing


def create_app(allowed_origins: list[str]) -> FastAPI:
    app = FastAPI(title="Silid Aklatan API")
    app.add_exception_handler(RequestValidationError, hide_input_in_validation_error)

    # Order matters: the middleware added last runs first. The error middleware
    # is added before CORS, so CORS headers are also put on 500 answers.
    app.add_middleware(UnexpectedErrorMiddleware)

    # CORS only controls browsers. It does not replace sign-in or role checks.
    # Cookies stay off: the login token is sent in the Authorization header.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH"],
        allow_headers=["Authorization", "Content-Type"],
        # Lets the frontend read how long to wait after a 429.
        expose_headers=["Retry-After"],
        allow_credentials=False,
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(me.router)
    app.include_router(books.reading)
    app.include_router(books.managing)
    app.include_router(borrowing.router)
    app.include_router(staff_borrowing.viewing)
    app.include_router(staff_borrowing.desk)
    app.include_router(chat.router)
    app.include_router(accounts.staff)
    app.include_router(accounts.admin)
    return app


app = create_app(get_settings().allowed_origins)
