# backend/database.py
import os
from urllib.parse import urlparse
from contextlib import contextmanager

import psycopg2
from psycopg2.extras import RealDictCursor

EXPECTED_SUPABASE_HOST = os.getenv(
    "EXPECTED_SUPABASE_HOST",
    "db.irsxglvkqsahjrygwofo.supabase.co",
).strip().lower()


def _extract_db_host(db_url: str) -> str:
    try:
        return (urlparse(db_url).hostname or "").strip().lower()
    except Exception:
        return ""


def resolve_database_url() -> str:
    # Modo estrito: exige Supabase para evitar apontar sem querer para DB antigo do Render.
    db_url = os.getenv("SUPABASE_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError(
            "Banco nao definido. Configure SUPABASE_DATABASE_URL com a URL do Supabase."
        )
    host = _extract_db_host(db_url)
    if not host.endswith(".supabase.co"):
        raise RuntimeError(
            "Banco invalido para este projeto. Use apenas URL do Supabase (*.supabase.co)."
        )
    if EXPECTED_SUPABASE_HOST and host != EXPECTED_SUPABASE_HOST:
        raise RuntimeError(
            f"Host do banco divergente. Esperado: {EXPECTED_SUPABASE_HOST} | Atual: {host}"
        )
    return db_url


@contextmanager
def get_conn():
    db_url = resolve_database_url()
    conn = psycopg2.connect(db_url)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def dict_cursor(conn):
    return conn.cursor(cursor_factory=RealDictCursor)
