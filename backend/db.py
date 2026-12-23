import os
import asyncpg
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
pool: asyncpg.Pool | None = None


def get_pool() -> asyncpg.Pool:
    if pool is None:
        raise RuntimeError("Database pool is not initialized")
    return pool


async def init_db() -> None:
    global pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing in .env")

    pool = await asyncpg.create_pool(dsn=DATABASE_URL, min_size=2, max_size=10)

    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'fan' CHECK (role IN ('fan', 'admin')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS matches (
                id TEXT PRIMARY KEY,
                team_a TEXT NOT NULL,
                team_b TEXT NOT NULL,
                overs_per_innings INT NOT NULL DEFAULT 5,
                status TEXT NOT NULL DEFAULT 'live',
                current_cycle INT NOT NULL DEFAULT 1,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS balls (
                seq BIGSERIAL PRIMARY KEY,
                match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
                cycle INT NOT NULL DEFAULT 1,
                innings INT NOT NULL,
                over_number INT NOT NULL,
                ball_in_over INT NOT NULL,
                is_legal BOOLEAN NOT NULL,
                runs_batter INT NOT NULL DEFAULT 0,
                runs_extras INT NOT NULL DEFAULT 0,
                extra_type TEXT NOT NULL DEFAULT 'none',
                is_wicket BOOLEAN NOT NULL DEFAULT FALSE,
                wicket_type TEXT,
                batter TEXT NOT NULL,
                bowler TEXT NOT NULL,
                commentary TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE INDEX IF NOT EXISTS idx_balls_match_seq
                ON balls (match_id, seq);

            CREATE INDEX IF NOT EXISTS idx_balls_match_cycle
                ON balls (match_id, cycle, seq);

            CREATE TABLE IF NOT EXISTS predictions (
                id SERIAL PRIMARY KEY,
                match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
                cycle INT NOT NULL,
                user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                innings INT NOT NULL,
                over_number INT NOT NULL,
                bucket TEXT NOT NULL CHECK (bucket IN ('0-5', '6-10', '11+')),
                points INT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (match_id, cycle, user_id, innings, over_number)
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                id SERIAL PRIMARY KEY,
                match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
                user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                user_name TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
        """)

        # Seed the always-live demo match
        await conn.execute("""
            INSERT INTO matches (id, team_a, team_b, overs_per_innings, status, current_cycle)
            VALUES ('demo', 'India', 'Australia', 5, 'live', 1)
            ON CONFLICT (id) DO NOTHING;
        """)


async def close_db() -> None:
    global pool
    if pool is not None:
        await pool.close()
        pool = None