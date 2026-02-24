# repo.py (RAIZ DO APP FLET)
import os
import requests

API_BASE_URL = os.getenv("API_BASE_URL", "https://jardim-checklist-api.onrender.com").rstrip("/")


# =========================
# Helpers
# =========================
def _headers(user: dict | None = None) -> dict:
    h = {
        "accept": "application/json",
        "Connection": "close",  # <<< MUITO IMPORTANTE no Windows + Flet
    }
    if user and user.get("id") and user.get("role"):
        h["x-user-id"] = str(user["id"])
        h["x-role"] = str(user["role"])
    return h


def _raise_for_api(r: requests.Response):
    try:
        data = r.json()
    except Exception:
        data = None

    if r.status_code >= 400:
        if isinstance(data, dict) and "detail" in data:
            raise Exception(str(data["detail"]))
        raise Exception(f"Erro API ({r.status_code}): {r.text}")

    return data


# =========================
# AUTH / USERS
# =========================
def autenticar(username: str, senha: str):
    payload = {"username": username, "senha": senha}
    r = requests.post(f"{API_BASE_URL}/login", json=payload, timeout=10)
    data = _raise_for_api(r)
    return data  # {id, username, role}


def criar_usuario(username: str, senha: str, role: str = "SUPERVISOR", user_admin: dict | None = None):
    payload = {"username": username, "senha": senha, "role": role}
    r = requests.post(f"{API_BASE_URL}/usuarios", json=payload, headers=_headers(user_admin), timeout=10)
    _raise_for_api(r)
    return True


def listar_usuarios(user_admin: dict | None = None):
    r = requests.get(f"{API_BASE_URL}/usuarios", headers=_headers(user_admin), timeout=10)
    return _raise_for_api(r)


def set_usuario_ativo(user_id: int, ativo: int, user_admin: dict | None = None):
    payload = {"ativo": 1 if int(ativo) == 1 else 0}
    r = requests.post(
        f"{API_BASE_URL}/usuarios/{int(user_id)}/ativo",
        json=payload,
        headers=_headers(user_admin),
        timeout=10,
    )
    _raise_for_api(r)
    return True


# =========================
# FERRAMENTAS
# =========================
def listar_ferramentas(ativas_only=True):
    r = requests.get(f"{API_BASE_URL}/ferramentas", params={"ativas_only": bool(ativas_only)}, timeout=10)
    return _raise_for_api(r)


def criar_ferramenta(nome: str, categoria: str | None = None, user_admin: dict | None = None):
    payload = {"nome": nome, "categoria": categoria}
    r = requests.post(f"{API_BASE_URL}/ferramentas", json=payload, headers=_headers(user_admin), timeout=10)
    _raise_for_api(r)
    return True


def desativar_ferramenta(ferramenta_id: int, user_admin: dict | None = None):
    r = requests.post(
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/desativar",
        headers=_headers(user_admin),
        timeout=10,
    )
    _raise_for_api(r)
    return True


def ativar_ferramenta(ferramenta_id: int, user_admin: dict | None = None):
    r = requests.post(
        f"{API_BASE_URL}/ferramentas/{int(ferramenta_id)}/ativar",
        headers=_headers(user_admin),
        timeout=10,
    )
    _raise_for_api(r)
    return True


# =========================
# MOVIMENTOS (Coleta/Entrega)
# =========================
def criar_movimento(jardineiro_nome: str, supervisor_id: int | None = None, supervisor_nome: str | None = None) -> int:
    payload = {
        "jardineiro_nome": jardineiro_nome,
        "supervisor_id": supervisor_id,
        "supervisor_nome": supervisor_nome,
    }
    r = requests.post(f"{API_BASE_URL}/movimentos", json=payload, timeout=10)
    data = _raise_for_api(r)
    return int(data["id"])


def listar_movimentos_abertos():
    r = requests.get(f"{API_BASE_URL}/movimentos/abertos", timeout=10)
    return _raise_for_api(r)


def existe_movimento_aberto_para(jardineiro_nome: str) -> bool:
    # simples: busca em abertos
    nome = (jardineiro_nome or "").strip().lower()
    if not nome:
        return False
    abertos = listar_movimentos_abertos()
    return any((m.get("jardineiro_nome") or "").strip().lower() == nome for m in abertos)


def carregar_movimento_aberto(movimento_id: int):
    r = requests.get(f"{API_BASE_URL}/movimentos/{int(movimento_id)}", timeout=10)
    return _raise_for_api(r)


def listar_itens_movimento(movimento_id: int):
    r = requests.get(f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens", timeout=10)
    return _raise_for_api(r)


def definir_item_coletado(movimento_id: int, ferramenta_id: int, qtd: int):
    payload = {"qtd": int(qtd)}
    r = requests.post(
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}/coletado",
        json=payload,
        timeout=10,
    )
    _raise_for_api(r)
    return True


def remover_item_movimento(movimento_id: int, ferramenta_id: int):
    r = requests.delete(
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}",
        timeout=10,
    )
    _raise_for_api(r)
    return True


def listar_itens_coletados(movimento_id: int):
    r = requests.get(f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens_coletados", timeout=10)
    return _raise_for_api(r)


def salvar_entregas_do_movimento(movimento_id: int, entregas: dict[int, int]):
    payload = {"entregas": {int(k): int(v) for k, v in entregas.items()}}
    r = requests.post(f"{API_BASE_URL}/movimentos/{int(movimento_id)}/entregas", json=payload, timeout=10)
    _raise_for_api(r)
    return True


def finalizar_movimento(movimento_id: int, observacao: str | None = None):
    payload = {"observacao": observacao}
    r = requests.post(f"{API_BASE_URL}/movimentos/{int(movimento_id)}/finalizar", json=payload, timeout=10)
    data = _raise_for_api(r)
    # retorna (status, faltando) pra bater com seu app.py
    return data["status"], data.get("faltando") or []


# =========================
# HISTÓRICO / REGULARIZAÇÃO
# =========================
def listar_movimentos_finalizados(limit: int = 300):
    r = requests.get(f"{API_BASE_URL}/movimentos/finalizados", params={"limit": int(limit)}, timeout=10)
    return _raise_for_api(r)


def listar_itens_movimento_detalhado(movimento_id: int):
    r = requests.get(f"{API_BASE_URL}/movimentos/{int(movimento_id)}/detalhado", timeout=10)
    return _raise_for_api(r)


def regularizar_item(movimento_id: int, ferramenta_id: int, qtd_entregue: int | None = None, observacao: str | None = None):
    payload = {"qtd_entregue": qtd_entregue, "observacao": observacao}
    r = requests.post(
        f"{API_BASE_URL}/movimentos/{int(movimento_id)}/itens/{int(ferramenta_id)}/regularizar",
        json=payload,
        timeout=10,
    )
    _raise_for_api(r)
    return True


def recalcular_status_movimento(movimento_id: int):
    r = requests.post(f"{API_BASE_URL}/movimentos/{int(movimento_id)}/recalcular", timeout=10)
    data = _raise_for_api(r)
    return data.get("status")