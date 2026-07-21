# backend/database.py
import os
import socket
import time
from contextlib import contextmanager
from threading import Lock
from urllib.parse import urlparse

import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

SUPABASE_HOST_SUFFIXES = (".supabase.co", ".pooler.supabase.com")


def _env_int(name: str, default: int, min_value: int = 1) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except Exception:
        value = default
    return max(min_value, value)


def _env_float(name: str, default: float, min_value: float = 0.0) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except Exception:
        value = float(default)
    return max(min_value, value)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = str(raw).strip().lower()
    return value in {"1", "true", "t", "yes", "y", "on"}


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

# Resiliencia de conexao no startup
DB_PREFER_IPV4 = _env_bool("DB_PREFER_IPV4", True)
DB_FORCE_IPV4_ONLY = _env_bool("DB_FORCE_IPV4_ONLY", False)
DB_POOL_INIT_RETRIES = _env_int("DB_POOL_INIT_RETRIES", 3, min_value=1)
DB_POOL_INIT_BACKOFF_SEC = _env_float("DB_POOL_INIT_BACKOFF_SEC", 0.8, min_value=0.0)
DB_POOL_INIT_BACKOFF_MAX_SEC = _env_float("DB_POOL_INIT_BACKOFF_MAX_SEC", 4.0, min_value=0.1)

_DB_POOL: ThreadedConnectionPool | None = None
_DB_POOL_DSN: str = ""
_DB_POOL_TARGET: str = ""
_DB_POOL_LOCK = Lock()


def _log(msg: str):
    print(f"[db] {msg}")


def _extract_db_host(db_url: str) -> str:
    try:
        return (urlparse(db_url).hostname or "").strip().lower()
    except Exception:
        return ""


def _extract_db_port(db_url: str) -> int:
    try:
        parsed = urlparse(db_url)
        return int(parsed.port or 5432)
    except Exception:
        return 5432


def _family_label(family: int) -> str:
    if family == socket.AF_INET:
        return "IPv4"
    if family == socket.AF_INET6:
        return "IPv6"
    return "DESCONHECIDA"


def _resolve_host_variants(host: str, port: int) -> list[dict]:
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except Exception as ex:
        _log(f"falha ao resolver host={host}:{port} erro={type(ex).__name__}: {ex}")
        return []

    variants: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for family, _, _, _, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        if family == socket.AF_INET6 and DB_FORCE_IPV4_ONLY:
            continue

        hostaddr = (sockaddr[0] or "").strip()
        if not hostaddr:
            continue

        key = (family, hostaddr)
        if key in seen:
            continue
        seen.add(key)

        variants.append(
            {
                "hostaddr": hostaddr,
                "family": family,
                "family_label": _family_label(family),
            }
        )

    if DB_PREFER_IPV4:
        variants.sort(key=lambda item: 0 if item["family"] == socket.AF_INET else 1)

    if variants:
        ordered = ", ".join([f"{item['hostaddr']}({item['family_label']})" for item in variants])
        _log(
            f"host original={host}:{port} resolvido em ordem de tentativa: {ordered}"
        )
    else:
        _log(
            f"host original={host}:{port} sem endereco resolvido para tentativa direta."
        )

    return variants


def resolve_database_url() -> str:
    # Modo estrito: exige Supabase para evitar apontar sem querer para DB antigo.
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


def _build_connect_variants(db_url: str) -> list[dict]:
    host = _extract_db_host(db_url)
    port = _extract_db_port(db_url)

    base_kwargs = {
        "connect_timeout": DB_CONNECT_TIMEOUT,
        "application_name": DB_APP_NAME or "jardim-checklist-api",
    }

    variants: list[dict] = []
    if host:
        resolved = _resolve_host_variants(host, port)
        for item in resolved:
            kwargs = dict(base_kwargs)
            kwargs["hostaddr"] = item["hostaddr"]
            variants.append(
                {
                    "kwargs": kwargs,
                    "target": item["hostaddr"],
                    "network": item["family_label"],
                    "source": "dns-hostaddr",
                }
            )

    # fallback para o comportamento nativo de resolucao do libpq
    should_add_native_fallback = (not DB_FORCE_IPV4_ONLY) or (not variants)
    if should_add_native_fallback:
        variants.append(
            {
                "kwargs": dict(base_kwargs),
                "target": host or "desconhecido",
                "network": "AUTO",
                "source": "dsn-host",
            }
        )

    return variants or [{"kwargs": dict(base_kwargs), "target": "desconhecido", "network": "AUTO", "source": "dsn-host"}]


def _probe_pool(pool: ThreadedConnectionPool):
    conn = None
    try:
        conn = pool.getconn()
        cur = conn.cursor()
        cur.execute("SELECT 1")
        cur.fetchone()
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


def _pool_backoff_delay(round_idx: int) -> float:
    if DB_POOL_INIT_BACKOFF_SEC <= 0:
        return 0.0
    delay = DB_POOL_INIT_BACKOFF_SEC * (2 ** max(0, round_idx))
    return min(DB_POOL_INIT_BACKOFF_MAX_SEC, delay)


def _close_pool_safely(pool: ThreadedConnectionPool | None):
    if not pool:
        return
    try:
        pool.closeall()
    except Exception:
        pass


def _invalidate_pool_locked():
    global _DB_POOL, _DB_POOL_DSN, _DB_POOL_TARGET
    _close_pool_safely(_DB_POOL)
    _DB_POOL = None
    _DB_POOL_DSN = ""
    _DB_POOL_TARGET = ""


def _create_pool_with_retries(db_url: str) -> tuple[ThreadedConnectionPool, str]:
    host = _extract_db_host(db_url)
    port = _extract_db_port(db_url)
    variants = _build_connect_variants(db_url)

    attempts_per_round = max(1, len(variants))
    total_attempts = DB_POOL_INIT_RETRIES * attempts_per_round
    attempt_no = 0
    last_ex: Exception | None = None

    _log(
        "iniciando criacao do pool "
        f"host_original={host}:{port} retries={DB_POOL_INIT_RETRIES} timeout={DB_CONNECT_TIMEOUT}s "
        f"prefer_ipv4={DB_PREFER_IPV4} force_ipv4_only={DB_FORCE_IPV4_ONLY}"
    )

    for round_idx in range(DB_POOL_INIT_RETRIES):
        round_no = round_idx + 1

        for variant in variants:
            attempt_no += 1
            pool = None
            target = variant["target"]
            network = variant["network"]
            source = variant["source"]

            _log(
                f"tentativa {attempt_no}/{total_attempts} (rodada {round_no}/{DB_POOL_INIT_RETRIES}) "
                f"host_original={host}:{port} alvo={target} rede={network} via={source}"
            )

            try:
                pool = ThreadedConnectionPool(
                    DB_POOL_MIN,
                    DB_POOL_MAX,
                    db_url,
                    **variant["kwargs"],
                )
                _probe_pool(pool)
                _log(
                    f"sucesso na conexao tentativa {attempt_no}/{total_attempts} "
                    f"host_original={host}:{port} alvo={target} rede={network}"
                )
                return pool, f"{target} ({network})"
            except Exception as ex:
                last_ex = ex
                _close_pool_safely(pool)
                _log(
                    f"falha na conexao tentativa {attempt_no}/{total_attempts} "
                    f"host_original={host}:{port} alvo={target} rede={network} "
                    f"erro={type(ex).__name__}: {ex}"
                )

        if round_no < DB_POOL_INIT_RETRIES:
            delay = _pool_backoff_delay(round_idx)
            if delay > 0:
                _log(f"aguardando {delay:.2f}s para nova rodada de tentativas")
                time.sleep(delay)

    if last_ex is not None:
        raise last_ex
    raise RuntimeError("Nao foi possivel criar pool de conexao com o banco.")


def _get_pool() -> ThreadedConnectionPool:
    global _DB_POOL, _DB_POOL_DSN, _DB_POOL_TARGET
    db_url = resolve_database_url()

    with _DB_POOL_LOCK:
        if _DB_POOL is not None and _DB_POOL_DSN == db_url:
            return _DB_POOL

        _invalidate_pool_locked()
        pool, target = _create_pool_with_retries(db_url)
        _DB_POOL = pool
        _DB_POOL_DSN = db_url
        _DB_POOL_TARGET = target
        return _DB_POOL


def warmup_db_pool():
    pool = _get_pool()
    _probe_pool(pool)
    _log(f"warmup finalizado com sucesso alvo={_DB_POOL_TARGET or 'desconhecido'}")


@contextmanager
def get_conn():
    pool: ThreadedConnectionPool | None = None
    conn = None
    close_conn = False
    reacquired = False

    for attempt in (1, 2):
        try:
            pool = _get_pool()
            conn = pool.getconn()
            break
        except psycopg2.OperationalError as ex:
            _log(
                f"falha ao obter conexao do pool tentativa={attempt}/2 "
                f"erro={type(ex).__name__}: {ex}"
            )
            if attempt == 1:
                with _DB_POOL_LOCK:
                    _invalidate_pool_locked()
                reacquired = True
                continue
            raise

    if conn is None or pool is None:
        raise RuntimeError("Falha ao obter conexao do pool.")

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
        if reacquired:
            _log("pool recriado com sucesso apos falha operacional temporaria.")


def dict_cursor(conn):
    return conn.cursor(cursor_factory=RealDictCursor)


def get_pool_target() -> str:
    return _DB_POOL_TARGET
