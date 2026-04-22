# backend/database.py
import os
from urllib.parse import urlparse
from contextlib import contextmanager
from threading import Lock

import psycopg2
from psycopg2.pool import ThreadedConnectionPool
from psycopg2.extras import RealDictCursor

SUPABASE_HOST_SUFFIXES = (".supabase.co", ".pooler.supabase.com")


def _env_int(name: str, default: int, min_value: int = 1) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except Exception:
        value = default
    return max(min_value, value)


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
DB_POOL_MIN = _env_int("DB_POOL_MIN", 1, min_value=1)
DB_POOL_MAX = max(DB_POOL_MIN, _env_int("DB_POOL_MAX", 5, min_value=1))
DB_CONNECT_TIMEOUT = _env_int("DB_CONNECT_TIMEOUT", 6, min_value=2)
DB_APP_NAME = (os.getenv("DB_APP_NAME") or "jardim-checklist-api").strip()

_DB_POOL: ThreadedConnectionPool | None = None
_DB_POOL_DSN: str = ""
_DB_POOL_LOCK = Lock()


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


def _get_pool() -> ThreadedConnectionPool:
    global _DB_POOL, _DB_POOL_DSN
    db_url = resolve_database_url()

    with _DB_POOL_LOCK:
        if _DB_POOL is not None and _DB_POOL_DSN == db_url:
            return _DB_POOL

        if _DB_POOL is not None:
            try:
                _DB_POOL.closeall()
            except Exception:
                pass

        _DB_POOL = ThreadedConnectionPool(
            DB_POOL_MIN,
            DB_POOL_MAX,
            db_url,
            connect_timeout=DB_CONNECT_TIMEOUT,
            application_name=DB_APP_NAME or "jardim-checklist-api",
        )
        _DB_POOL_DSN = db_url
        return _DB_POOL


def warmup_db_pool():
    pool = _get_pool()
    conn = None
    try:
        conn = pool.getconn()
        cur = conn.cursor()
        cur.execute("SELECT 1")
        cur.close()
        conn.commit()
    finally:
        if conn is not None:
            try:
                pool.putconn(conn, close=bool(conn.closed))
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass


@contextmanager
def get_conn():
    pool = _get_pool()
    conn = pool.getconn()
    close_conn = False
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            close_conn = True
        raise
    finally:
        try:
            pool.putconn(conn, close=close_conn or bool(conn.closed))
        except Exception:
            try:
                conn.close()
            except Exception:
                pass


def dict_cursor(conn):
    return conn.cursor(cursor_factory=RealDictCursor)
