import os
from datetime import datetime, timedelta, timezone

import asyncpg
import bcrypt
import jwt
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field

import db

load_dotenv()

JWT_SECRET = os.getenv("JWT_SECRET")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_HOURS = 24

router = APIRouter(prefix="/api/auth", tags=["auth"])
bearer_scheme = HTTPBearer(auto_error=False)


# --- Request models ---

class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(min_length=4, max_length=72)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


# --- Small helper functions ---

def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(
        plain_password.encode("utf-8"),
        password_hash.encode("utf-8"),
    )


def create_token(user_id: int, role: str) -> str:
    if not JWT_SECRET:
        raise RuntimeError("JWT_SECRET is missing in .env")

    payload = {
        "sub": str(user_id),  # JWT standard requires "sub" to be a string
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    if not JWT_SECRET:
        raise RuntimeError("JWT_SECRET is missing in .env")
    return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])


def format_user(row: asyncpg.Record) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "role": row["role"],
    }


# --- Startup helper: create 1 admin from .env ---

async def seed_admin() -> None:
    admin_email = os.getenv("ADMIN_EMAIL", "admin@krikbuzz.com").strip().lower()
    admin_password = os.getenv("ADMIN_PASSWORD", "admin123")
    admin_name = os.getenv("ADMIN_NAME", "Match Admin").strip()

    password_hash = hash_password(admin_password)  # keep your existing bcrypt helper name
    pool = db.get_pool()
    await pool.execute(
        """
        INSERT INTO users (name, email, password_hash, role)
        VALUES ($1, $2, $3, 'admin')
        ON CONFLICT (email)
        DO UPDATE SET
            name = EXCLUDED.name,
            password_hash = EXCLUDED.password_hash,
            role = 'admin'
        """,
        admin_name,
        admin_email,
        password_hash,
    )

# --- Reusable guards (FastAPI dependencies) ---

async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )

    try:
        payload = decode_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    pool = db.get_pool()
    row = await pool.fetchrow(
        "SELECT id, name, email, role FROM users WHERE id = $1",
        user_id,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )

    return format_user(row)


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required",
        )
    return user


# --- Routes ---

@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(body: SignupRequest):
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name cannot be empty")

    email = body.email.strip().lower()
    password_hash = hash_password(body.password)

    pool = db.get_pool()
    try:
        row = await pool.fetchrow(
            """
            INSERT INTO users (name, email, password_hash, role)
            VALUES ($1, $2, $3, 'fan')
            RETURNING id, name, email, role
            """,
            name,
            email,
            password_hash,
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    token = create_token(row["id"], row["role"])
    return {"token": token, "user": format_user(row)}


@router.post("/login")
async def login(body: LoginRequest):
    email = body.email.strip().lower()

    pool = db.get_pool()
    row = await pool.fetchrow(
        "SELECT id, name, email, password_hash, role FROM users WHERE email = $1",
        email,
    )
    if row is None or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_token(row["id"], row["role"])
    return {"token": token, "user": format_user(row)}


@router.get("/me")
async def me(user: dict = Depends(get_current_user)):
    return {"user": user}