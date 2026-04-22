# backend/database.py
import os
from urllib.parse import urlparse
from contextlib import contextmanager

import psycopg2
from psycopg2.extras import RealDictCursor

SUPABASE_HOST_SUFFIXES = (".supabase.co", ".pooler.supabase.com")


def _load_expected_hosts() -> list[str]:
    raw_hosts = os.getenv("EXPECTED_SUPABASE_HOSTS") or os.getenv("EXPECTED_SUPABASE_HOST", "")
    hosts: list[str] = []
    for h in (raw_hosts or "").split(","):
        h = (h or "").strip().lower()
        if h:
            hosts.append(h)
    return hosts


EXPECTED_SUPABASE_HOSTS = _load_expected_hosts()
EXPECTED_SUPABASE_HOST = EXPECTED_SUPABASE_HOSTS[0] if EXPECTED_SUPABASE_HOSTS else ""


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
    if not any(host.endswith(suffix) for suffix in SUPABASE_HOST_SUFFIXES):
        raise RuntimeError(
            "Banco invalido para este projeto. Use URL do Supabase direto (*.supabase.co) "
            "ou pooler (*.pooler.supabase.com)."
        )
    if EXPECTED_SUPABASE_HOSTS and host not in EXPECTED_SUPABASE_HOSTS:
        expected_hosts_str = ", ".join(EXPECTED_SUPABASE_HOSTS)
        raise RuntimeError(
            f"Host do banco divergente. Esperado um de: {expected_hosts_str} | Atual: {host}"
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
