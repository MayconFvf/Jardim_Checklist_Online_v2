# repo.py (RAIZ DO APP FLET) - CORRIGIDO
import os
import ssl
import threading
import time
import requests
from requests.adapters import HTTPAdapter
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
from urllib3.exceptions import MaxRetryError, NameResolutionError, NewConnectionError


DEFAULT_API_BASE_URL_PRIMARY = "https://apilocal.tail7f0a7e.ts.net"
DEFAULT_API_BASE_URL_FALLBACK = "https://maycon.tail7f0a7e.ts.net"


def _read_base_url(env_name: str, default: str, *, allow_empty: bool = False) -> str:
    raw = os.getenv(env_name)
    if raw is None:
        raw = default
    raw = str(raw).strip().rstrip("/")
    if not raw and not allow_empty:
        return default.rstrip("/")
    return raw


API_BASE_URL_PRIMARY = _read_base_url("API_BASE_URL_PRIMARY", DEFAULT_API_BASE_URL_PRIMARY)
API_BASE_URL_FALLBACK = _read_base_url(
    "API_BASE_URL_FALLBACK",
    DEFAULT_API_BASE_URL_FALLBACK,
    allow_empty=True,
)
if API_BASE_URL_FALLBACK == API_BASE_URL_PRIMARY:
    API_BASE_URL_FALLBACK = ""

OFFICIAL_API_BASE_URL = API_BASE_URL_PRIMARY
OFFICIAL_API_HOST = urlsplit(OFFICIAL_API_BASE_URL).hostname or ""


def _normalize_api_url(url: str | None) -> str | None:
    if not url:
        return url

    raw = str(url).strip()
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").strip().lower()
    if not parsed.scheme or not host:
        return raw

    if parsed.scheme == "https" and host == OFFICIAL_API_HOST:
        return raw

    official = urlsplit(OFFICIAL_API_BASE_URL)
    return urlunsplit((official.scheme, official.netloc, parsed.path, parsed.query, parsed.fragment))


API_BASE_URL = OFFICIAL_API_BASE_URL

# Session reutilizÃ¡vel
SESSION = requests.Session()
SESSION.trust_env = True
SESSION.mount("https://", HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=0))
SESSION.mount("http://", HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=0))

DEFAULT_TIMEOUT = int(os.getenv("API_TIMEOUT", "8"))
DEFAULT_RETRIES = int(os.getenv("API_RETRIES", "1"))
DEFAULT_MAX_ATTEMPTS = int(os.getenv("API_MAX_ATTEMPTS", str(DEFAULT_RETRIES + 1)))
DEFAULT_RETRY_BACKOFFS = (1, 2, 4)
API_FAILOVER_TTL_SECONDS = max(1, int(os.getenv("API_FAILOVER_TTL_SECONDS", "300")))
FRIENDLY_RETRY_MESSAGE = "Falha temporária de conexão. Tentando novamente..."
FRIENDLY_CONNECTION_ERROR = "Não foi possível conectar ao servidor. Tente novamente em instantes."
MOVIMENTACAO_FERRAMENTA_CONNECTION_ERROR = (
    "A movimentação de ferramenta exige conexão com o servidor para evitar conflito de estoque."
)
TEMPORARY_NETWORK_EXCEPTIONS = (
    requests.exceptions.SSLError,
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    MaxRetryError,
    NameResolutionError,
    NewConnectionError,
    ssl.SSLError,
)
TEMPORARY_HTTP_STATUS_CODES = {500, 502, 503, 504}

OFFLINE_SENTINEL = "OFFLINE_QUEUED"
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
OFFLINE_QUEUE_CB = None  # callback que o app.py registra
AUTH_CONTEXT: dict = {}
PRIMARY_API_HOST = (urlsplit(API_BASE_URL_PRIMARY).hostname or "").strip().lower()
FALLBACK_API_HOST = (urlsplit(API_BASE_URL_FALLBACK).hostname or "").strip().lower()
FAILOVER_STATE_LOCK = threading.Lock()
FAILOVER_STATE = {
    "preferred_base_url": API_BASE_URL_PRIMARY,
    "fallback_until": 0.0,
}


class TemporaryConnectionError(Exception):
    pass


class _EndpointTemporaryConnectionError(Exception):
    def __init__(self, url: str, last_exception: Exception | None):
        super().__init__(str(last_exception) if last_exception else FRIENDLY_CONNECTION_ERROR)
        self.url = url
        self.last_exception = last_exception


def set_offline_queue_callback(cb):
    global OFFLINE_QUEUE_CB
    OFFLINE_QUEUE_CB = cb


def set_auth_context(user: dict | None):
    AUTH_CONTEXT.clear()
    if isinstance(user, dict):
        AUTH_CONTEXT.update(
            {
                "id": user.get("id"),
                "username": user.get("username"),
                "role": user.get("role"),
            }
        )


def is_offline_queued(value) -> bool:
    return value == OFFLINE_SENTINEL


def _headers(user: dict | None = None) -> dict:
    h = {
        "accept": "application/json",
        # NÃƒO forÃ§a Connection: close aqui (pode atrapalhar keep-alive/Cloudflare)
    }
    ctx = user if user and user.get("id") and user.get("role") else AUTH_CONTEXT
    if ctx and ctx.get("id") and ctx.get("role"):
        h["x-user-id"] = str(ctx["id"])
        h["x-role"] = str(ctx["role"])
        if ctx.get("username"):
            h["x-username"] = str(ctx["username"])
    return h


def _raise_for_api(r):
    # offline fake
    if getattr(r, "status_code", None) == 0 and getattr(r, "text", "") == OFFLINE_SENTINEL:
        return OFFLINE_SENTINEL

    try:
        data = r.json()
    except Exception:
        data = None

    if r.status_code >= 400:
        if isinstance(data, dict) and "detail" in data:
            raise Exception(str(data["detail"]))
        raise Exception(f"Erro API ({r.status_code}): {r.text}")

    return data


def _fake_offline():
    class _Fake:
        status_code = 0
        text = OFFLINE_SENTINEL

        def json(self):
            return {"detail": OFFLINE_SENTINEL}

    return _Fake()


def _safe_json(r):
    try:
        return r.json()
    except Exception:
        return None


def _detail_text(r) -> str:
    data = _safe_json(r)
    if isinstance(data, dict) and "detail" in data:
        return str(data["detail"])
    return str(getattr(r, "text", "") or "")


def _log_api(msg: str):
    print(f"[API] {msg}")


def _is_temporary_http_response(response) -> bool:
    try:
        return int(getattr(response, "status_code", 0) or 0) in TEMPORARY_HTTP_STATUS_CODES
    except Exception:
        return False


def _has_fallback() -> bool:
    return bool(API_BASE_URL_FALLBACK and API_BASE_URL_FALLBACK != API_BASE_URL_PRIMARY)


def _api_label_from_url(url: str) -> str:
    host = (urlsplit(str(url or "")).hostname or "").strip().lower()
    if host == PRIMARY_API_HOST:
        return "primário"
    if _has_fallback() and host == FALLBACK_API_HOST:
        return "fallback"
    return "api"


def _rebuild_url_with_base(url: str, base_url: str) -> str:
    target = urlsplit(str(url or "").strip())
    base = urlsplit(base_url)
    path = target.path or ""
    if path and not path.startswith("/"):
        path = f"/{path}"
    base_path = (base.path or "").rstrip("/")
    full_path = f"{base_path}{path}" if base_path else path
    return urlunsplit((base.scheme, base.netloc, full_path or "/", target.query, target.fragment))


def _clear_fallback_preference(*, reason: str | None = None):
    was_fallback = False
    with FAILOVER_STATE_LOCK:
        was_fallback = FAILOVER_STATE["preferred_base_url"] == API_BASE_URL_FALLBACK
        FAILOVER_STATE["preferred_base_url"] = API_BASE_URL_PRIMARY
        FAILOVER_STATE["fallback_until"] = 0.0
    if was_fallback and reason:
        _log_api(reason)


def _is_fallback_preferred() -> bool:
    if not _has_fallback():
        return False

    now = time.monotonic()
    with FAILOVER_STATE_LOCK:
        if FAILOVER_STATE["preferred_base_url"] != API_BASE_URL_FALLBACK:
            return False
        if FAILOVER_STATE["fallback_until"] <= now:
            FAILOVER_STATE["preferred_base_url"] = API_BASE_URL_PRIMARY
            FAILOVER_STATE["fallback_until"] = 0.0
            return False
        return True


def _activate_fallback_preference():
    if not _has_fallback():
        return

    with FAILOVER_STATE_LOCK:
        FAILOVER_STATE["preferred_base_url"] = API_BASE_URL_FALLBACK
        FAILOVER_STATE["fallback_until"] = time.monotonic() + API_FAILOVER_TTL_SECONDS
    _log_api(
        f"fallback funcionou | base={API_BASE_URL_FALLBACK} | preferindo reserva por {API_FAILOVER_TTL_SECONDS}s"
    )


def _build_candidate_urls(url: str) -> list[str]:
    bases = [API_BASE_URL_PRIMARY]
    if _is_fallback_preferred() and _has_fallback():
        bases = [API_BASE_URL_FALLBACK, API_BASE_URL_PRIMARY]
    elif _has_fallback():
        bases.append(API_BASE_URL_FALLBACK)

    candidates: list[str] = []
    for base_url in bases:
        candidate = _rebuild_url_with_base(url, base_url)
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def _request_with_retry(
    method: str,
    url: str,
    *,
    json=None,
    params=None,
    headers=None,
    timeout=DEFAULT_TIMEOUT,
    max_attempts=DEFAULT_MAX_ATTEMPTS,
    retry_backoffs=DEFAULT_RETRY_BACKOFFS,
    on_attempt=None,
    on_retry=None,
):
    last_ex = None

    for attempt in range(1, max_attempts + 1):
        if on_attempt:
            try:
                on_attempt(attempt, max_attempts)
            except Exception:
                pass
        try:
            return SESSION.request(
                method,
                url,
                json=json,
                params=params,
                headers=headers,
                timeout=timeout,
            )
        except TEMPORARY_NETWORK_EXCEPTIONS as ex:
            last_ex = ex
            if attempt >= max_attempts:
                break

            delay = retry_backoffs[min(attempt - 1, len(retry_backoffs) - 1)]
            if on_retry:
                try:
                    on_retry(attempt, max_attempts, ex, delay)
                except Exception:
                    pass
            time.sleep(delay)

    raise _EndpointTemporaryConnectionError(url, last_ex)


def _queue_http_request(method: str, url: str, *, json=None, params=None, headers=None, timeout=DEFAULT_TIMEOUT):
    if not OFFLINE_QUEUE_CB:
        return

    queued_headers = dict(headers or {})
    for header_name in ("authorization", "x-user-id", "x-role", "x-username"):
        queued_headers.pop(header_name, None)
    OFFLINE_QUEUE_CB(
        {
            "kind": "http",
            "method": (method or "GET").upper(),
            "url": _normalize_api_url(url),
            "json": json,
            "params": params,
            "headers": queued_headers,
            "timeout": timeout,
            "queued_by_user_id": AUTH_CONTEXT.get("id"),
        }
    )


def _can_queue_request(method: str, url: str) -> bool:
    method = (method or "GET").upper()
    if method not in WRITE_METHODS:
        return False
    normalized_url = str(url or "").rstrip("/")
    if normalized_url.endswith("/login") or "/usuarios" in normalized_url:
        return False
    return True


def safe_request(
    method: str,
    url: str,
    *,
    json=None,
    params=None,
    headers=None,
    timeout=DEFAULT_TIMEOUT,
    max_attempts=DEFAULT_MAX_ATTEMPTS,
    retry_backoffs=DEFAULT_RETRY_BACKOFFS,
    allow_queue=True,
    on_attempt=None,
    on_retry=None,
    on_failover=None,
):
    last_ex = None
    method = (method or "GET").upper()
    max_attempts = max(1, int(max_attempts or 1))
    retry_backoffs = tuple(retry_backoffs or DEFAULT_RETRY_BACKOFFS)
    if method in WRITE_METHODS and not (json or {}).get("idempotency_key"):
        max_attempts = 1
    candidate_urls = _build_candidate_urls(url)

    for index, candidate_url in enumerate(candidate_urls):
        label = _api_label_from_url(candidate_url)
        _log_api(f"tentando {label} | {candidate_url}")
        try:
            response = _request_with_retry(
                method,
                candidate_url,
                json=json,
                params=params,
                headers=headers,
                timeout=timeout,
                max_attempts=max_attempts,
                retry_backoffs=retry_backoffs,
                on_attempt=on_attempt,
                on_retry=on_retry,
            )
            if _is_temporary_http_response(response):
                status_code = int(getattr(response, "status_code", 0) or 0)
                _log_api(f"{label} falhou | erro=HTTP {status_code}")
                has_next_candidate = index + 1 < len(candidate_urls)
                if has_next_candidate and on_failover:
                    next_label = _api_label_from_url(candidate_urls[index + 1])
                    try:
                        on_failover(label, next_label)
                    except Exception:
                        pass
                if has_next_candidate:
                    continue

            if 200 <= int(getattr(response, "status_code", 0) or 0) < 300:
                if label == "fallback":
                    _activate_fallback_preference()
                else:
                    _clear_fallback_preference(
                        reason="primário voltou a responder | preferência restaurada para o servidor principal"
                    )
            return response
        except _EndpointTemporaryConnectionError as ex:
            last_ex = ex.last_exception
            err_name = ex.last_exception.__class__.__name__ if ex.last_exception else "ErroDesconhecido"
            _log_api(f"{label} falhou | erro={err_name}")

            has_next_candidate = index + 1 < len(candidate_urls)
            if has_next_candidate and on_failover:
                next_label = _api_label_from_url(candidate_urls[index + 1])
                try:
                    on_failover(label, next_label)
                except Exception:
                    pass
            if has_next_candidate:
                continue
            break

    if allow_queue and _can_queue_request(method, url) and OFFLINE_QUEUE_CB:
        _queue_http_request(
            method,
            url,
            json=json,
            params=params,
            headers=headers,
            timeout=timeout,
        )
        return _fake_offline()

    raise TemporaryConnectionError(FRIENDLY_CONNECTION_ERROR) from last_ex


def _request(
    method: str,
    url: str,
    *,
    json=None,
    params=None,
    headers=None,
    timeout=DEFAULT_TIMEOUT,
    max_attempts=DEFAULT_MAX_ATTEMPTS,
    retry_backoffs=DEFAULT_RETRY_BACKOFFS,
    on_attempt=None,
    on_retry=None,
    on_failover=None,
):
    return safe_request(
        method,
        url,
        json=json,
        params=params,
        headers=headers,
        timeout=timeout,
        max_attempts=max_attempts,
        retry_backoffs=retry_backoffs,
        allow_queue=True,
        on_attempt=on_attempt,
        on_retry=on_retry,
        on_failover=on_failover,
    )


def _request_no_queue(
    method: str,
    url: str,
    *,
    json=None,
    params=None,
    headers=None,
    timeout=DEFAULT_TIMEOUT,
    max_attempts=DEFAULT_MAX_ATTEMPTS,
    retry_backoffs=DEFAULT_RETRY_BACKOFFS,
    on_attempt=None,
    on_retry=None,
    on_failover=None,
):
    return safe_request(
        method,
        url,
        json=json,
        params=params,
        headers=headers,
        timeout=timeout,
        max_attempts=max_attempts,
        retry_backoffs=retry_backoffs,
        allow_queue=False,
        on_attempt=on_attempt,
        on_retry=on_retry,
        on_failover=on_failover,
    )


def _sync_http_item(item: dict):
    current = dict(item)
    method = (item.get("method") or "GET").upper()
    url = _normalize_api_url(item.get("url"))
    current["url"] = url

    if not url:
        return True, None

    if method == "GET" or str(url).rstrip("/").endswith("/login"):
        return True, None
    queued_by_user_id = current.get("queued_by_user_id")
    if not queued_by_user_id:
        current["last_error"] = "Pendência antiga sem identificação do usuário responsável."
        return False, current
    if int(queued_by_user_id) != int(AUTH_CONTEXT.get("id") or 0):
        current["last_error"] = "A pendência pertence a outra sessão autenticada."
        return False, current

    try:
        r = _request_no_queue(
            method,
            url,
            json=current.get("json"),
            params=current.get("params"),
            headers={**(current.get("headers") or {}), **_headers(None)},
            timeout=int(current.get("timeout") or DEFAULT_TIMEOUT),
        )
    except (requests.RequestException, TemporaryConnectionError):
        return False, current

    if 200 <= r.status_code < 300:
        return True, None
    if r.status_code == 401:
        _raise_for_api(r)

    detail = _detail_text(r).lower()
    if r.status_code == 400 and method == "POST":
        if "/ferramentas" in url and ("duplicate" in detail or "unique" in detail or "jÃƒÂ¡ existe" in detail):
            return True, None
        if "/usuarios" in url and ("duplicate" in detail or "unique" in detail or "jÃƒÂ¡ existe" in detail):
            return True, None

    return False, current


def _find_open_movimento_id(jardineiro_nome: str):
    try:
        r = _request_no_queue("GET", f"{API_BASE_URL}/movimentos/abertos", headers=_headers(None))
    except (requests.RequestException, TemporaryConnectionError):
        return None

    if not (200 <= r.status_code < 300):
        return None

    movimentos = _raise_for_api(r) or []
    nome = (jardineiro_nome or "").strip().lower()
    for mv in movimentos:
        if (mv.get("jardineiro_nome") or "").strip().lower() == nome:
            return int(mv["id"])
    return None


def _sync_movimento_itens(movimento_id: int, itens: dict):
    for fid, qtd in sorted((itens or {}).items(), key=lambda item: int(item[0])):
        qtd_int = int(qtd or 0)
        if qtd_int > 0:
            r = _request_no_queue(
                "POST",
                f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(fid)}/coletado",
                json={"qtd": qtd_int},
                headers=_headers(None),
            )
        else:
            r = _request_no_queue(
                "DELETE",
                f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(fid)}",
                headers=_headers(None),
            )

        if not (200 <= r.status_code < 300):
            return False

    return True


def _sync_movimento_evento(movimento_id: int, evento: dict | None):
    if not evento:
        return True

    payload = {
        "evento": (evento.get("evento") or evento.get("detalhes") or evento.get("tipo_evento") or "").strip(),
        "tipo_evento": evento.get("tipo_evento"),
        "detalhes": evento.get("detalhes"),
        "idempotency_key": evento.get("idempotency_key"),
    }
    if not payload["evento"]:
        return True

    r = _request_no_queue(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/eventos",
        json=payload,
        headers=_headers(None),
    )
    return 200 <= r.status_code < 300


def _sync_movimento_create_with_items(item: dict):
    current = dict(item)
    jardineiro_nome = current.get("jardineiro_nome")
    mid = current.get("server_movimento_id")

    try:
        if not mid:
            payload = {
                "jardineiro_nome": jardineiro_nome,
                "supervisor_id": current.get("supervisor_id"),
                "supervisor_nome": current.get("supervisor_nome"),
            }
            r = _request_no_queue(
                "POST",
                f"{API_BASE_URL}/movimentos",
                json=payload,
                headers=_headers(None),
            )
            if 200 <= r.status_code < 300:
                data = _raise_for_api(r)
                mid = int(data["id"])
                current["server_movimento_id"] = mid
            elif r.status_code == 400 and "aberta" in _detail_text(r).lower():
                mid = _find_open_movimento_id(jardineiro_nome)
                if not mid:
                    return False, current
                current["server_movimento_id"] = mid
            else:
                return False, current

        if not _sync_movimento_itens(int(mid), current.get("itens") or {}):
            return False, current

        if not _sync_movimento_evento(int(mid), current.get("evento_after_itens")):
            current["server_movimento_id"] = int(mid)
            return False, current
        current.pop("evento_after_itens", None)

        entregas = current.get("entregas") or {}
        if entregas:
            ok, pending = _sync_movimento_save_entregas(
                {
                    "movimento_id": int(mid),
                    "entregas": entregas,
                }
            )
            if not ok:
                current["server_movimento_id"] = int(mid)
                if isinstance(pending, dict) and pending.get("entregas") is not None:
                    current["entregas"] = pending.get("entregas")
                return False, current

        if current.get("finalize_after_sync"):
            try:
                r = _request_no_queue(
                    "POST",
                    f"{API_BASE_URL}/movimentos/{int(mid)}/finalizar",
                    json={
                        "observacao": current.get("observacao"),
                        "justificativa_falta": current.get("justificativa_falta"),
                    },
                    headers=_headers(None),
                )
            except (requests.RequestException, TemporaryConnectionError):
                current["server_movimento_id"] = int(mid)
                return False, current

            if not (200 <= r.status_code < 300):
                current["server_movimento_id"] = int(mid)
                return False, current
    except (requests.RequestException, TemporaryConnectionError):
        return False, current

    return True, None


def _sync_movimento_set_itens(item: dict):
    current = dict(item)
    try:
        if not _sync_movimento_itens(int(current["movimento_id"]), current.get("itens") or {}):
            return False, current
        if not _sync_movimento_evento(int(current["movimento_id"]), current.get("evento_after_itens")):
            return False, current
    except (requests.RequestException, TemporaryConnectionError):
        return False, current
    return True, None


def _movimento_ainda_aberto(movimento_id: int) -> bool | None:
    """True=ABERTO, False=confirmadamente fechado, None=indeterminado (a propria
    checagem falhou por rede - nesse caso o chamador deve manter o retry, nunca
    assumir sucesso sem confirmacao do servidor)."""
    try:
        r = _request_no_queue(
            "GET",
            f"{API_BASE_URL}/movimentos/aberto/{int(movimento_id)}",
            headers=_headers(None),
        )
    except (requests.RequestException, TemporaryConnectionError):
        return None

    if not (200 <= r.status_code < 300):
        return None

    return _raise_for_api(r) is not None


def _sync_movimento_save_entregas(item: dict):
    current = dict(item)
    try:
        r = _request_no_queue(
            "POST",
            f"{API_BASE_URL}/movimentos/{int(current['movimento_id'])}/entregas",
            json={"entregas": {int(k): int(v) for k, v in (current.get('entregas') or {}).items()}},
            headers=_headers(None),
        )
    except (requests.RequestException, TemporaryConnectionError):
        return False, current

    if 200 <= r.status_code < 300:
        return True, None

    current["last_error"] = _detail_text(r) or f"Falha ao salvar entregas (HTTP {r.status_code})."
    return False, current


def _sync_movimento_save_and_finalize(item: dict):
    current = dict(item)
    movimento_id = int(current["movimento_id"])

    ok, pending = _sync_movimento_save_entregas(current)
    if not ok:
        if _movimento_ainda_aberto(movimento_id) is False:
            return True, None
        return False, pending

    try:
        r = _request_no_queue(
            "POST",
            f"{API_BASE_URL}/movimentos/{movimento_id}/finalizar",
            json={
                "observacao": current.get("observacao"),
                "justificativa_falta": current.get("justificativa_falta"),
            },
            headers=_headers(None),
        )
    except (requests.RequestException, TemporaryConnectionError):
        return False, current

    if 200 <= r.status_code < 300:
        return True, None

    if r.status_code == 400 and _movimento_ainda_aberto(movimento_id) is False:
        return True, None

    current["last_error"] = _detail_text(r) or f"Falha ao finalizar (HTTP {r.status_code})."
    return False, current


def sync_offline_item(item: dict):
    current = dict(item or {})
    queued_by_user_id = current.get("queued_by_user_id")
    if not queued_by_user_id:
        current["last_error"] = "Pendência antiga sem identificação do usuário responsável."
        return False, current
    if int(queued_by_user_id) != int(AUTH_CONTEXT.get("id") or 0):
        current["last_error"] = "A pendência pertence a outra sessão autenticada."
        return False, current

    kind = item.get("kind") or "http"

    if kind == "http":
        return _sync_http_item(item)
    if kind == "movimento_create_with_items":
        return _sync_movimento_create_with_items(item)
    if kind == "movimento_set_itens":
        return _sync_movimento_set_itens(item)
    if kind == "movimento_save_entregas":
        return _sync_movimento_save_entregas(item)
    if kind == "movimento_save_and_finalize":
        return _sync_movimento_save_and_finalize(item)

    return False, current


# =========================
# AUTH / USERS
# =========================
def autenticar(
    username: str,
    senha: str,
    *,
    timeout=DEFAULT_TIMEOUT,
    max_attempts=DEFAULT_MAX_ATTEMPTS,
    retry_backoffs=DEFAULT_RETRY_BACKOFFS,
    on_attempt=None,
    on_retry=None,
    on_failover=None,
) -> dict:
    payload = {"username": username, "senha": senha}
    r = _request_no_queue(
        "POST",
        f"{API_BASE_URL}/login",
        json=payload,
        headers=_headers(None),
        timeout=timeout,
        max_attempts=max_attempts,
        retry_backoffs=retry_backoffs,
        on_attempt=on_attempt,
        on_retry=on_retry,
        on_failover=on_failover,
    )
    return _raise_for_api(r)  # {id, username, role}


def criar_usuario(username: str, senha: str, role: str = "SUPERVISOR", user_admin: dict | None = None) -> bool:
    payload = {"username": username, "senha": senha, "role": role}
    r = _request("POST", f"{API_BASE_URL}/usuarios", json=payload, headers=_headers(user_admin))
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def listar_usuarios(user_admin: dict | None = None) -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/usuarios", headers=_headers(user_admin))
    return _raise_for_api(r)


def listar_responsaveis_ativos(user: dict | None = None) -> list[dict]:
    """Lista responsáveis elegíveis para movimentação online sem usar fila offline."""
    try:
        r = _request_no_queue(
            "GET",
            f"{API_BASE_URL}/responsaveis/ativos",
            headers=_headers(user),
        )
        if getattr(r, "status_code", None) == 404:
            r = _request_no_queue(
                "GET",
                f"{API_BASE_URL}/jardineiros/ativos",
                headers=_headers(user),
            )
    except TemporaryConnectionError:
        raise Exception(MOVIMENTACAO_FERRAMENTA_CONNECTION_ERROR) from None
    return _raise_for_api(r) or []


def listar_jardineiros_ativos(user: dict | None = None) -> list[dict]:
    """Lista somente responsáveis elegíveis para uma transferência online."""
    try:
        r = _request_no_queue(
            "GET",
            f"{API_BASE_URL}/jardineiros/ativos",
            headers=_headers(user),
        )
    except TemporaryConnectionError:
        raise Exception(MOVIMENTACAO_FERRAMENTA_CONNECTION_ERROR) from None
    return _raise_for_api(r) or []


def set_usuario_ativo(user_id: int, ativo: int, user_admin: dict | None = None) -> bool:
    payload = {"ativo": 1 if int(ativo) == 1 else 0}
    r = _request(
        "POST",
        f"{API_BASE_URL}/usuarios/{int(user_id)}/ativo",
        json=payload,
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def alterar_tipo_usuario(user_id: int, novo_role: str, user_admin: dict | None = None) -> bool:
    payload = {"role": (novo_role or "").strip().upper()}
    r = _request(
        "POST",
        f"{API_BASE_URL}/usuarios/{int(user_id)}/role",
        json=payload,
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def alterar_nome_usuario(user_id: int, novo_username: str, user_admin: dict | None = None) -> bool:
    payload = {"username": (novo_username or "").strip()}
    r = _request(
        "POST",
        f"{API_BASE_URL}/usuarios/{int(user_id)}/username",
        json=payload,
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def redefinir_senha_usuario(user_id: int, senha: str, user_admin: dict | None = None) -> bool:
    payload = {"senha": senha}
    try:
        r = _request_no_queue(
            "POST",
            f"{API_BASE_URL}/usuarios/{int(user_id)}/senha",
            json=payload,
            headers=_headers(user_admin),
        )
    except (requests.RequestException, TemporaryConnectionError):
        raise Exception("Sem conexÃ£o para redefinir a senha agora. Tente novamente com internet.") from None
    _raise_for_api(r)
    return True


def obter_config_historico_supervisor(user: dict | None = None) -> bool:
    r = _request(
        "GET",
        f"{API_BASE_URL}/configuracoes/historico-supervisor",
        headers=_headers(user),
    )
    data = _raise_for_api(r) or {}
    return bool(data.get("habilitado"))


def definir_config_historico_supervisor(habilitado: bool, user_admin: dict | None = None):
    payload = {"habilitado": bool(habilitado)}
    r = _request(
        "POST",
        f"{API_BASE_URL}/configuracoes/historico-supervisor",
        json=payload,
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return bool((data or {}).get("habilitado"))


# =========================
# FERRAMENTAS
# =========================
def listar_ferramentas(ativas_only: bool = True) -> list[dict]:
    r = _request(
        "GET",
        f"{API_BASE_URL}/ferramentas",
        params={"ativas_only": bool(ativas_only)},
        headers=_headers(None),
    )
    return _raise_for_api(r)


def criar_ferramenta(
    nome: str,
    categoria: str | None = None,
    quantidade_total: int = 1,
    user_admin: dict | None = None
) -> bool:
    payload = {
        "nome": nome,
        "categoria": categoria,
        "quantidade_total": int(quantidade_total),
    }
    r = _request("POST", f"{API_BASE_URL}/ferramentas", json=payload, headers=_headers(user_admin))
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def atualizar_quantidade_ferramenta(
    ferramenta_id: int,
    quantidade_total: int,
    user_admin: dict | None = None,
) -> bool:
    payload = {"quantidade_total": int(quantidade_total)}
    r = _request(
        "POST",
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/quantidade",
        json=payload,
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def atualizar_ferramenta(
    ferramenta_id: int,
    nome: str,
    categoria: str,
    quantidade_total: int,
    user_admin: dict | None = None,
) -> bool:
    payload = {
        "nome": nome,
        "categoria": categoria,
        "quantidade_total": int(quantidade_total),
    }
    r = _request(
        "POST",
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/atualizar",
        json=payload,
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def desativar_ferramenta(ferramenta_id: int, user_admin: dict | None = None) -> bool:
    r = _request(
        "POST",
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/desativar",
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def ativar_ferramenta(ferramenta_id: int, user_admin: dict | None = None) -> bool:
    r = _request(
        "POST",
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/ativar",
        headers=_headers(user_admin),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True

# =========================
# SOLICITAÃ‡Ã•ES (JARDINEIRO)
# =========================

def criar_solicitacao(local_obra: str, itens: dict[int, int], user: dict | None = None) -> int:
    local_obra = (local_obra or "").strip()
    payload = {
        "local_obra": local_obra,
        # Mantem compatibilidade com servidores antigos durante deploy.
        "observacao": local_obra,
        "itens": {int(k): int(v) for k, v in itens.items()},
    }
    r = _request(
        "POST",
        f"{API_BASE_URL}/solicitacoes",
        json=payload,
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return int(data["id"])


def listar_solicitacoes(status: str | None = None, user: dict | None = None) -> list[dict]:
    role = (user or {}).get("role")

    if role == "JARDINEIRO":
        url = f"{API_BASE_URL}/solicitacoes/minhas"
    else:
        url = f"{API_BASE_URL}/solicitacoes/pendentes"

    params = {}
    if status:
        params["status"] = status

    r = _request(
        "GET",
        url,
        params=params,
        headers=_headers(user),
    )
    return _raise_for_api(r)


def listar_historico_solicitacoes(status: str | None = None, user: dict | None = None) -> list[dict]:
    params = {}
    if status:
        params["status"] = status

    r = _request(
        "GET",
        f"{API_BASE_URL}/solicitacoes/historico",
        params=params,
        headers=_headers(user),
    )
    return _raise_for_api(r)


def aprovar_solicitacao(
    solicitacao_id: int,
    user: dict | None = None,
    observacao: str = "",
) -> int:
    payload = {"observacao": (observacao or "").strip()}

    r = _request(
        "POST",
        f"{API_BASE_URL}/solicitacoes/{int(solicitacao_id)}/aprovar",
        json=payload,
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return int(data["movimento_id"])


def cancelar_solicitacao(
    solicitacao_id: int,
    user: dict | None = None,
    observacao: str = "",
) -> bool:
    payload = {"observacao": (observacao or "").strip()}

    r = _request(
        "POST",
        f"{API_BASE_URL}/solicitacoes/{int(solicitacao_id)}/cancelar",
        json=payload,
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True

def listar_itens_solicitacao(solicitacao_id: int, user: dict | None = None) -> list[dict]:
    r = _request(
        "GET",
        f"{API_BASE_URL}/solicitacoes/{int(solicitacao_id)}/itens",
        headers=_headers(user),
    )
    return _raise_for_api(r)


def remover_item_solicitacao(
    solicitacao_id: int,
    ferramenta_id: int,
    observacao: str,
    user: dict | None = None,
):
    payload = {"observacao": (observacao or "").strip()}
    r = _request(
        "POST",
        f"{API_BASE_URL}/solicitacoes/{int(solicitacao_id)}/itens/{int(ferramenta_id)}/remover",
        json=payload,
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return data

# =========================
# MOVIMENTOS (Coleta/Entrega)
# =========================
def criar_movimento(jardineiro_nome: str, supervisor_id: int | None = None, supervisor_nome: str | None = None) -> int:
    payload = {
        "jardineiro_nome": jardineiro_nome,
        "supervisor_id": supervisor_id,
        "supervisor_nome": supervisor_nome,
    }
    r = _request("POST", f"{API_BASE_URL}/movimentos", json=payload, headers=_headers(None))
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return int(data["id"])


def listar_movimentos_abertos() -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/movimentos/abertos", headers=_headers(None))
    return _raise_for_api(r)


def existe_movimento_aberto_para(jardineiro_nome: str) -> bool:
    nome = (jardineiro_nome or "").strip().lower()
    if not nome:
        return False
    abertos = listar_movimentos_abertos()
    return any((m.get("jardineiro_nome") or "").strip().lower() == nome for m in abertos)


def carregar_movimento_aberto(movimento_id: int):
    r = _request("GET", f"{API_BASE_URL}/movimentos/aberto/{int(movimento_id)}", headers=_headers(None))
    return _raise_for_api(r)


def listar_itens_movimento(movimento_id: int) -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens", headers=_headers(None))
    return _raise_for_api(r)


def definir_item_coletado(movimento_id: int, ferramenta_id: int, qtd: int) -> bool:
    payload = {"qtd": int(qtd)}
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}/coletado",
        json=payload,
        headers=_headers(None),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def remover_item_movimento(movimento_id: int, ferramenta_id: int) -> bool:
    r = _request(
        "DELETE",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}",
        headers=_headers(None),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def listar_itens_coletados(movimento_id: int) -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens_coletados", headers=_headers(None))
    return _raise_for_api(r)


def salvar_entregas_do_movimento(movimento_id: int, entregas: dict[int, int]):
    payload = {"entregas": {int(k): int(v) for k, v in entregas.items()}}
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/entregas",
        json=payload,
        headers=_headers(None),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def finalizar_movimento(
    movimento_id: int,
    observacao: str | None = None,
    justificativa_falta: str | None = None,
):
    payload = {
        "observacao": observacao,
        "justificativa_falta": justificativa_falta,
    }
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/finalizar",
        json=payload,
        headers=_headers(None),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return data["status"], data.get("faltando") or []


def reabrir_entrega(movimento_id: int, user: dict | None = None) -> dict:
    try:
        r = _request_no_queue(
            "POST",
            f"{API_BASE_URL}/movimentos/{int(movimento_id)}/reabrir-entrega",
            headers=_headers(user),
        )
    except TemporaryConnectionError:
        raise Exception("Sem conexão para reabrir a entrega agora. Tente novamente com internet.") from None
    return _raise_for_api(r)


def movimentar_ferramenta(
    movimento_id: int,
    ferramenta_id: int,
    tipo_movimentacao: str,
    quantidade: int,
    *,
    novo_responsavel_id: int | None = None,
    novo_responsavel_nome: str | None = None,
    destino_novo: str | None = None,
    observacao: str | None = None,
    idempotency_key: str | None = None,
    user: dict | None = None,
) -> dict:
    """Executa uma movimentação individual sem permitir fila offline."""
    chave = (idempotency_key or "").strip()
    if not chave:
        raise ValueError("A chave de idempotência da movimentação é obrigatória.")

    payload = {
        "tipo_movimentacao": (tipo_movimentacao or "").strip().upper(),
        "quantidade": int(quantidade),
        "novo_responsavel_id": (
            int(novo_responsavel_id) if novo_responsavel_id is not None else None
        ),
        "novo_responsavel_nome": (novo_responsavel_nome or "").strip() or None,
        "destino_novo": (destino_novo or "").strip() or None,
        "observacao": (observacao or "").strip() or None,
        "idempotency_key": chave,
    }
    try:
        r = _request_no_queue(
            "POST",
            (
                f"{API_BASE_URL}/movimentos/{int(movimento_id)}"
                f"/itens/{int(ferramenta_id)}/movimentar"
            ),
            json=payload,
            headers=_headers(user),
        )
    except TemporaryConnectionError:
        raise Exception(MOVIMENTACAO_FERRAMENTA_CONNECTION_ERROR) from None

    data = _raise_for_api(r)
    if is_offline_queued(data):
        # Defesa adicional: _request_no_queue nunca deve produzir esse sentinela.
        raise Exception(MOVIMENTACAO_FERRAMENTA_CONNECTION_ERROR)
    return data or {}


def registrar_evento_movimento(
    movimento_id: int,
    evento: str,
    user: dict | None = None,
    tipo_evento: str | None = None,
    detalhes: str | None = None,
    idempotency_key: str | None = None,
):
    payload = {
        "evento": (evento or "").strip(),
        "tipo_evento": (tipo_evento or "").strip().upper() if tipo_evento else None,
        "detalhes": (detalhes or "").strip() if detalhes else None,
        "idempotency_key": (idempotency_key or "").strip() or str(uuid4()),
    }
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/eventos",
        json=payload,
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return data


def listar_eventos_movimento(movimento_id: int, user: dict | None = None) -> list[dict]:
    r = _request(
        "GET",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/eventos",
        headers=_headers(user),
    )
    return _raise_for_api(r)


# =========================
# HISTÃ“RICO / REGULARIZAÃ‡ÃƒO
# =========================
def listar_movimentos_finalizados(limit: int = 300, user: dict | None = None) -> list[dict]:
    r = _request(
        "GET",
        f"{API_BASE_URL}/movimentos/finalizados",
        params={"limit": int(limit)},
        headers=_headers(user),
    )
    return _raise_for_api(r)


def listar_itens_movimento_detalhado(movimento_id: int, user: dict | None = None) -> list[dict]:
    r = _request(
        "GET",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/detalhado",
        headers=_headers(user),
    )
    return _raise_for_api(r)


def regularizar_item(
    movimento_id: int,
    ferramenta_id: int,
    qtd_entregue: int | None = None,
    observacao: str | None = None,
    user: dict | None = None,
) -> bool:
    payload = {"qtd_entregue": qtd_entregue, "observacao": observacao}
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}/regularizar",
        json=payload,
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True


def recalcular_status_movimento(movimento_id: int, user: dict | None = None) -> str | None:
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/recalcular",
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return data.get("status")

def listar_alertas(somente_nao_lidos: bool = True, user: dict | None = None) -> list[dict]:
    r = _request(
        "GET",
        f"{API_BASE_URL}/alertas",
        params={"somente_nao_lidos": bool(somente_nao_lidos)},
        headers=_headers(user),
    )
    return _raise_for_api(r)


def marcar_alerta_como_lido(alerta_id: int, user: dict | None = None) -> bool:
    r = _request(
        "POST",
        f"{API_BASE_URL}/alertas/{int(alerta_id)}/ler",
        headers=_headers(user),
    )
    data = _raise_for_api(r)
    if is_offline_queued(data):
        return OFFLINE_SENTINEL
    return True
