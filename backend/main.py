from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import auth
import db


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_db()
    await auth.seed_admin()
    yield
    await db.close_db()


app = FastAPI(title="Krikbuzz Live API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)


@app.get("/api/health")
async def health():
    return {"status": "ok"}