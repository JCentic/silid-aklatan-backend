from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.errors import UnexpectedErrorMiddleware
from app.routers import auth, health


def create_app(allowed_origins: list[str]) -> FastAPI:
    app = FastAPI(title="Silid Aklatan API")

    # Order matters: the middleware added last runs first. The error middleware
    # is added before CORS, so CORS headers are also put on 500 answers.
    app.add_middleware(UnexpectedErrorMiddleware)

    # CORS only controls browsers. It does not replace sign-in or role checks.
    # Cookies stay off: the login token is sent in the Authorization header.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    return app


app = create_app(get_settings().allowed_origins)
