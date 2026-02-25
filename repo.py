# repo.py (RAIZ DO APP FLET)
import os
import requests
from typing import Any

API_BASE_URL = os.getenv("API_BASE_URL", "https://jardim-checklist-api.onrender.com").rstrip("/")

# Session reutilizável (melhor performance e respeita env/proxy se existir)
SESSION = requests.Session()
SESSION.trust_env = True

# Timeouts / retries (Render pode demorar no cold start)
DEFAULT_TIMEOUT = int(os.getenv("API_TIMEOUT", "45"))  # segundos
DEFAULT_RETRIES = int(os.getenv("API_RETRIES", "2"))   # tentativas extras (além da primeira)

# =========================
# Helpers
# =========================
# repo.py
OFFLINE_QUEUE_CB = None  # callback que o app.py registra

def set_offline_queue_callback(cb):
    global OFFLINE_QUEUE_CB
    OFFLINE_QUEUE_CB = cb

def _headers(user: dict | None = None) -> dict:
    h = {
        "accept": "application/json",
        "Connection": "close",  # ajuda no Windows + event loop
    }
    if user and user.get("id") and user.get("role"):
        h["x-user-id"] = str(user["id"])
        h["x-role"] = str(user["role"])
    return h


def _raise_for_api(r):
    # offline fake
    if getattr(r, "status_code", None) == 0 and getattr(r, "text", "") == "OFFLINE_QUEUED":
        return "OFFLINE_QUEUED"

    try:
        data = r.json()
    except Exception:
        data = None

    if r.status_code >= 400:
        if isinstance(data, dict) and "detail" in data:
            raise Exception(str(data["detail"]))
        raise Exception(f"Erro API ({r.status_code}): {r.text}")

    return data


import requests

def _request(method: str, url: str, *, json_body=None, params=None, headers=None, timeout=DEFAULT_TIMEOUT):
    try:
        r = SESSION.request(
            method,
            url,
            json=json_body,
            params=params,
            headers=headers,
            timeout=timeout,
        )
        return r

    except requests.RequestException as ex:
        if OFFLINE_QUEUE_CB:
            OFFLINE_QUEUE_CB({
                "method": method,
                "url": url,
                "json": json_body,
                "params": params,
                "headers": headers,
                "error": str(ex),
            })
            class _Fake:
                status_code = 0
                text = "OFFLINE_QUEUED"
                def json(self):
                    return {"detail": "OFFLINE_QUEUED"}
            return _Fake()
        raise


# =========================
# AUTH / USERS
# =========================
def autenticar(username: str, senha: str) -> dict:
    payload = {"username": username, "senha": senha}
    r = _request("POST", f"{API_BASE_URL}/login", json_body=payload, headers=_headers(None))
    return _raise_for_api(r)  # {id, username, role}


def criar_usuario(username: str, senha: str, role: str = "SUPERVISOR", user_admin: dict | None = None) -> bool:
    payload = {"username": username, "senha": senha, "role": role}
    r = _request("POST", f"{API_BASE_URL}/usuarios", json_body=payload, headers=_headers(user_admin))
    _raise_for_api(r)
    return True


def listar_usuarios(user_admin: dict | None = None) -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/usuarios", headers=_headers(user_admin))
    return _raise_for_api(r)


def set_usuario_ativo(user_id: int, ativo: int, user_admin: dict | None = None) -> bool:
    payload = {"ativo": 1 if int(ativo) == 1 else 0}
    r = _request(
        "POST",
        f"{API_BASE_URL}/usuarios/{int(user_id)}/ativo",
        json_body=payload,
        headers=_headers(user_admin),
    )
    _raise_for_api(r)
    return True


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


def criar_ferramenta(nome: str, categoria: str | None = None, user_admin: dict | None = None) -> bool:
    payload = {"nome": nome, "categoria": categoria}
    r = _request("POST", f"{API_BASE_URL}/ferramentas", json_body=payload, headers=_headers(user_admin))
    _raise_for_api(r)
    return True


def desativar_ferramenta(ferramenta_id: int, user_admin: dict | None = None) -> bool:
    r = _request(
        "POST",
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/desativar",
        headers=_headers(user_admin),
    )
    _raise_for_api(r)
    return True


def ativar_ferramenta(ferramenta_id: int, user_admin: dict | None = None) -> bool:
    r = _request(
        "POST",
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/ativar",
        headers=_headers(user_admin),
    )
    _raise_for_api(r)
    return True


# =========================
# MOVIMENTOS (Coleta/Entrega)
# =========================
def criar_movimento(
    jardineiro_nome: str,
    supervisor_id: int | None = None,
    supervisor_nome: str | None = None
) -> int:
    payload = {
        "jardineiro_nome": jardineiro_nome,
        "supervisor_id": supervisor_id,
        "supervisor_nome": supervisor_nome,
    }
    r = _request("POST", f"{API_BASE_URL}/movimentos", json_body=payload, headers=_headers(None))
    data = _raise_for_api(r)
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
    r = _request(
        "GET",
        f"{API_BASE_URL}/movimentos/aberto/{int(movimento_id)}",
        headers=_headers(None),
    )
    return _raise_for_api(r)


def listar_itens_movimento(movimento_id: int) -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens", headers=_headers(None))
    return _raise_for_api(r)


def definir_item_coletado(movimento_id: int, ferramenta_id: int, qtd: int) -> bool:
    payload = {"qtd": int(qtd)}
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}/coletado",
        json_body=payload,
        headers=_headers(None),
    )
    _raise_for_api(r)
    return True


def remover_item_movimento(movimento_id: int, ferramenta_id: int) -> bool:
    r = _request(
        "DELETE",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}",
        headers=_headers(None),
    )
    _raise_for_api(r)
    return True


def listar_itens_coletados(movimento_id: int) -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens_coletados", headers=_headers(None))
    return _raise_for_api(r)


def salvar_entregas_do_movimento(movimento_id: int, entregas: dict[int, int]):
    payload = {"entregas": {int(k): int(v) for k, v in entregas.items()}}
    r = _request("POST", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/entregas", json_body=payload, headers=_headers(None))
    data = _raise_for_api(r)
    return data  # True (online) ou "OFFLINE_QUEUED"


def finalizar_movimento(movimento_id: int, observacao: str | None = None):
    payload = {"observacao": observacao}
    r = _request("POST", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/finalizar", json_body=payload, headers=_headers(None))
    data = _raise_for_api(r)
    if data == "OFFLINE_QUEUED":
        return "OFFLINE_QUEUED"
    return data["status"], data.get("faltando") or []


# =========================
# HISTÓRICO / REGULARIZAÇÃO
# =========================
def listar_movimentos_finalizados(limit: int = 300) -> list[dict]:
    r = _request(
        "GET",
        f"{API_BASE_URL}/movimentos/finalizados",
        params={"limit": int(limit)},
        headers=_headers(None),
    )
    return _raise_for_api(r)


def listar_itens_movimento_detalhado(movimento_id: int) -> list[dict]:
    r = _request("GET", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/detalhado", headers=_headers(None))
    return _raise_for_api(r)


def regularizar_item(
    movimento_id: int,
    ferramenta_id: int,
    qtd_entregue: int | None = None,
    observacao: str | None = None
) -> bool:
    payload = {"qtd_entregue": qtd_entregue, "observacao": observacao}
    r = _request(
        "POST",
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}/regularizar",
        json_body=payload,
        headers=_headers(None),
    )
    _raise_for_api(r)
    return True


def recalcular_status_movimento(movimento_id: int) -> str | None:
    r = _request("POST", f"{API_BASE_URL}/movimentos/{int(movimento_id)}/recalcular", headers=_headers(None))
    data = _raise_for_api(r)
    return data.get("status")