import hashlib
import secrets
import os
from pathlib import Path
from dotenv import load_dotenv
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr
from pymongo.errors import DuplicateKeyError, PyMongoError
from backend.security import hash_password, verify_password


router = APIRouter(prefix="/auth", tags=["Authentification"])

COOKIE_NAME = "routewise_session"
SESSION_DURATION = timedelta(hours=2)

# Configuration locale. Secure devra être activé pour un déploiement HTTPS.
load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"

ALLOWED_ORIGINS = {
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:5173",
}
ALLOWED_ORIGINS.update(origin.strip() for origin in os.getenv("ROUTEWISE_ALLOWED_ORIGINS", "").split(",") if origin.strip() and origin.strip() != "*")

DUMMY_HASH = hash_password(secrets.token_urlsafe(32))

# Limitation locale pour un seul processus.
login_attempts = defaultdict(deque)
write_attempts = defaultdict(deque)
attempts_lock = Lock()


class LoginInput(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)

class RegisterInput(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: SecretStr = Field(min_length=15, max_length=128)

def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def check_write_request(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    key = (client_ip, request.url.path)
    now = monotonic()
    with attempts_lock:
        attempts = write_attempts[key]
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 60:
            raise HTTPException(status_code=429, detail="Trop de requetes sur cette operation.", headers={"Retry-After": "60"})
        attempts.append(now)
    if request.headers.get("X-RouteWise-Request") != "1":
        raise HTTPException(status_code=403, detail="Requête refusée")

    origin = request.headers.get("origin")
    if origin is not None and origin not in ALLOWED_ORIGINS:
        raise HTTPException(status_code=403, detail="Origine refusée")


def check_login_limit(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    now = monotonic()

    with attempts_lock:
        # Évacuer les entrées expirées, y compris pour les anciennes IP.
        for key in list(login_attempts):
            attempts = login_attempts[key]
            while attempts and attempts[0] <= now - 60:
                attempts.popleft()
            if not attempts:
                del login_attempts[key]

        attempts = login_attempts[client_ip]

        if len(attempts) >= 10:
            raise HTTPException(
                status_code=429,
                detail="Trop de tentatives. Réessaie plus tard.",
                headers={"Retry-After": "60"},
            )

        attempts.append(now)


def current_user(request: Request):
    raw_token = request.cookies.get(COOKIE_NAME)

    if not raw_token or len(raw_token) > 128:
        raise HTTPException(status_code=401, detail="Connexion requise")

    database = request.app.state.database
    session = database.sessions.find_one(
        {
            "token_hash": token_digest(raw_token),
            "expires_at": {"$gt": datetime.now(timezone.utc)},
        }
    )

    if session is None:
        raise HTTPException(status_code=401, detail="Session invalide")

    user = database.users.find_one(
        {
            "_id": session["user_id"],
            "is_active": True,
        }
    )

    if user is None:
        raise HTTPException(status_code=401, detail="Session invalide")

    return user


def require_responsable(user=Depends(current_user)):
    if user["role"] != "responsable":
        raise HTTPException(status_code=403, detail="Accès refusé")

    return user


def require_chauffeur(user=Depends(current_user)):
    if user["role"] != "chauffeur":
        raise HTTPException(status_code=403, detail="Accès chauffeur requis")

    return user


@router.post("/login", dependencies=[Depends(check_write_request)])
def login(payload: LoginInput, request: Request, response: Response):
    check_login_limit(request)

    database = request.app.state.database
    user = database.users.find_one(
        {"email_key": str(payload.email).casefold()}
    )

    stored_hash = user["password_hash"] if user else DUMMY_HASH
    valid_password = verify_password(
        payload.password.get_secret_value(),
        stored_hash,
    )

    if not valid_password or not user or not user["is_active"]:
        raise HTTPException(
            status_code=401,
            detail="Identifiants invalides",
        )

    raw_token = secrets.token_urlsafe(32)
    digest = token_digest(raw_token)
    now = datetime.now(timezone.utc)

    database.sessions.insert_one(
        {
            "token_hash": digest,
            "user_id": user["_id"],
            "created_at": now,
            "expires_at": now + SESSION_DURATION,
        }
    )

    # Révoquer l’ancienne session de ce navigateur après création.
    previous_token = request.cookies.get(COOKIE_NAME)
    if previous_token:
        database.sessions.delete_one(
            {"token_hash": token_digest(previous_token)}
        )

    response.set_cookie(
        key=COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="strict",
        max_age=int(SESSION_DURATION.total_seconds()),
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"

    return {"message": "Connexion réussie", "role": user["role"]}


@router.get("/me")
def me(response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"

    return {
        "id": str(user["_id"]),
        "email": user["email"],
        "role": user["role"],
    }


@router.get("/responsable-check")
def responsable_check(user=Depends(require_responsable)):
    return {"message": "Accès responsable autorisé"}


@router.post("/logout", dependencies=[Depends(check_write_request)])
def logout(request: Request, response: Response):
    raw_token = request.cookies.get(COOKIE_NAME)

    if raw_token:
        request.app.state.database.sessions.delete_one(
            {"token_hash": token_digest(raw_token)}
        )

    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        secure=COOKIE_SECURE,
        httponly=True,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"

    return {"message": "Déconnexion réussie"}
@router.post(
    "/register",
    status_code=201,
    dependencies=[Depends(check_write_request)],
)
def register(payload: RegisterInput, request: Request, response: Response):
    check_login_limit(request)

    database = request.app.state.database

    user = {
        "name": payload.name,
        "email": str(payload.email),
        "email_key": str(payload.email).casefold(),
        "password_hash": hash_password(
            payload.password.get_secret_value()
        ),
        "role": "client",
        "is_active": True,
        "created_at": datetime.now(timezone.utc),
    }

    try:
        database.users.insert_one(user)
    except DuplicateKeyError:
        raise HTTPException(
            status_code=409,
            detail="Inscription impossible avec ces informations.",
        ) from None

    response.headers["Cache-Control"] = "no-store"

    return {
        "message": "Compte client créé",
        "role": "client",
    }
