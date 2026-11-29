from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import load_settings

settings = load_settings()

app = FastAPI(title="Silid Aklatan API")

# CORS only controls browsers. It does not replace sign-in or role checks.
# Cookies stay off: the login token is sent in the Authorization header.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
    allow_credentials=False,
)
