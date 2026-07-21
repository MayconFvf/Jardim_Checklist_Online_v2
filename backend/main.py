# backend/main.py
from dotenv import load_dotenv
load_dotenv()

import os
import time
import traceback
from urllib.parse import urlparse
from threading import Lock

from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional, Dict, Any, List

from psycopg2.extras import RealDictCursor
from psycopg2 import errors as psycopg2_errors

try:
    from .database import (
        EXPECTED_SUPABASE_HOST,
        EXPECTED_SUPABASE_HOSTS,
        get_conn,
        get_pool_target,
        resolve_database_url,
        warmup_db_pool,
    )
    from .db import init_db
    from .auth import hash_senha
except ImportError:
    from database import (
        EXPECTED_SUPABASE_HOST,
        EXPECTED_SUPABASE_HOSTS,
        get_conn,
        get_pool_target,
        resolve_database_url,
        warmup_db_pool,
    )
    from db import init_db
    from auth import hash_senha

def _safe_env_int(name: str, default: int, min_value: int = 0) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except Exception:
        value = default
    return max(min_value, value)


def _safe_env_float(name: str, default: float, min_value: float = 0.0) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except Exception:
        value = float(default)
    return max(min_value, value)


app = FastAPI(title="Jardim Checklist API", version="1.0.0")
CONFIG_KEY_SUPERVISOR_HISTORICO = "supervisor_pode_ver_historico"
USER_SESSION_CACHE_TTL_SEC = _safe_env_int("USER_SESSION_CACHE_TTL_SEC", 20, min_value=0)
SOLICITACAO_EXPIRY_SWEEP_INTERVAL_SEC = _safe_env_int(
    "SOLICITACAO_EXPIRY_SWEEP_INTERVAL_SEC", 30, min_value=0
)
STARTUP_DB_RETRIES = _safe_env_int("STARTUP_DB_RETRIES", 2, min_value=1)
STARTUP_DB_BACKOFF_SEC = _safe_env_float("STARTUP_DB_BACKOFF_SEC", 1.0, min_value=0.0)

_USER_SESSION_CACHE: dict[int, tuple[float, dict]] = {}
_USER_SESSION_CACHE_LOCK = Lock()
_LAST_SOLICITACAO_SWEEP_TS = 0.0
_SOLICITACAO_SWEEP_LOCK = Lock()

# =========================
# Helpers de auth
# =========================
def require_admin(user: dict):
    if user.get("role") != "ADMIN":
        raise HTTPException(status_code=403, detail="Acesso restrito ao ADMIN.")

def require_admin_or_supervisor(user: dict):
    if user.get("role") not in ("ADMIN", "SUPERVISOR"):
        raise HTTPException(status_code=403, detail="Acesso restrito ao ADMIN ou SUPERVISOR.")

def require_jardineiro(user: dict):
    if user.get("role") != "JARDINEIRO":
        raise HTTPException(status_code=403, detail="Acesso restrito ao JARDINEIRO.")


def _cache_user_session(user: dict):
    if USER_SESSION_CACHE_TTL_SEC <= 0:
        return
    uid = int(user.get("id") or 0)
    if uid <= 0:
        return
    user_copy = {
        "id": uid,
        "username": user.get("username"),
        "role": str(user.get("role") or "").upper(),
    }
    expire_at = time.monotonic() + USER_SESSION_CACHE_TTL_SEC
    with _USER_SESSION_CACHE_LOCK:
        _USER_SESSION_CACHE[uid] = (expire_at, user_copy)


def _get_cached_user_session(user_id: int) -> dict | None:
    if USER_SESSION_CACHE_TTL_SEC <= 0:
        return None
    uid = int(user_id or 0)
    if uid <= 0:
        return None
    with _USER_SESSION_CACHE_LOCK:
        item = _USER_SESSION_CACHE.get(uid)
        if not item:
            return None
        expire_at, user = item
        if expire_at <= time.monotonic():
            _USER_SESSION_CACHE.pop(uid, None)
            return None
        return dict(user)


def _invalidate_user_session_cache(user_id: int | None = None):
    with _USER_SESSION_CACHE_LOCK:
        if user_id is None:
            _USER_SESSION_CACHE.clear()
            return
        _USER_SESSION_CACHE.pop(int(user_id), None)


def _load_user_session(user_id: int) -> dict:
    cached = _get_cached_user_session(user_id)
    if cached:
        return cached

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, username, role, ativo
            FROM usuarios
            WHERE id=%s
            LIMIT 1
            """,
            (int(user_id),),
        )
        row = cur.fetchone()

    if not row:
        raise HTTPException(status_code=401, detail="UsuÃ¡rio da sessÃ£o nÃ£o encontrado.")
    if int(row.get("ativo") or 0) != 1:
        raise HTTPException(status_code=403, detail="UsuÃ¡rio desativado.")
    user = {
        "id": int(row["id"]),
        "username": row["username"],
        "role": str(row["role"] or "").upper(),
    }
    _cache_user_session(user)
    return user


def require_user(x_user_id: int | None, x_role: str | None) -> dict:
    if not x_user_id or not x_role:
        raise HTTPException(status_code=401, detail="NÃ£o autenticado (faltou header).")

    user = _load_user_session(int(x_user_id))
    role_req = str(x_role).upper()
    if user["role"] != role_req:
        raise HTTPException(status_code=403, detail="SessÃ£o invÃ¡lida para este perfil.")
    return user


def _config_bool_from_db_value(value: Any, default: bool = False) -> bool:
    if value is None:
        return bool(default)
    return str(value).strip().lower() in {"1", "true", "t", "sim", "yes", "on"}


def get_app_config_bool(chave: str, default: bool = False) -> bool:
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT valor FROM configuracoes_app WHERE chave=%s LIMIT 1",
            (chave,),
        )
        row = cur.fetchone()

    if not row:
        return bool(default)
    return _config_bool_from_db_value(row.get("valor"), default=default)


def set_app_config_bool(chave: str, valor: bool) -> bool:
    valor_db = "1" if bool(valor) else "0"
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO configuracoes_app (chave, valor)
            VALUES (%s, %s)
            ON CONFLICT (chave)
            DO UPDATE SET valor = EXCLUDED.valor
            """,
            (chave, valor_db),
        )
        conn.commit()

    return bool(valor)


def require_historico_access(user: dict):
    if user.get("role") == "ADMIN":
        return
    if user.get("role") != "SUPERVISOR":
        raise HTTPException(
            status_code=403,
            detail="Acesso restrito ao ADMIN ou SUPERVISOR.",
        )
    if not get_app_config_bool(CONFIG_KEY_SUPERVISOR_HISTORICO, default=False):
        raise HTTPException(
            status_code=403,
            detail="O administrador desativou o historico para supervisores.",
        )


# Handler global para evitar expor detalhes internos em producao.
@app.exception_handler(Exception)
async def safe_global_exception_handler(request: Request, exc: Exception):
    traceback.print_exc()
    return JSONResponse(
        status_code=500,
        content={"detail": "Erro interno do servidor."},
    )


# =========================
# Startup
# =========================
@app.on_event("startup")
def startup():
    for attempt in range(1, STARTUP_DB_RETRIES + 1):
        print(f"[startup] inicializando banco tentativa {attempt}/{STARTUP_DB_RETRIES}")
        try:
            init_db()
            warmup_db_pool()
            break
        except Exception as ex:
            print(
                f"[startup] falha ao inicializar banco tentativa {attempt}/{STARTUP_DB_RETRIES}: "
                f"{type(ex).__name__}: {ex}"
            )
            if attempt < STARTUP_DB_RETRIES:
                delay = STARTUP_DB_BACKOFF_SEC * attempt
                if delay > 0:
                    print(f"[startup] aguardando {delay:.2f}s para nova tentativa")
                    time.sleep(delay)
            else:
                raise

    expirar_solicitacoes_vencidas(force=True)
    _invalidate_user_session_cache()
    db_url = resolve_database_url()
    if db_url:
        parsed = urlparse(db_url)
        source = "SUPABASE_DATABASE_URL" if os.getenv("SUPABASE_DATABASE_URL") else "DATABASE_URL"
        target = get_pool_target()
        print(
            f"[startup] banco={source} host={parsed.hostname} db={parsed.path.lstrip('/')} "
            f"user={parsed.username} pool_target={target or 'desconhecido'}"
        )


@app.get("/")
def root():
    return {"status": "API ONLINE"}


@app.get("/health/db-target")
def health_db_target(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    require_admin(require_user(x_user_id, x_role))
    db_url = resolve_database_url()
    parsed = urlparse(db_url)
    host = (parsed.hostname or "").strip().lower()
    source = "SUPABASE_DATABASE_URL" if os.getenv("SUPABASE_DATABASE_URL") else "DATABASE_URL"

    expected_hosts = [h for h in EXPECTED_SUPABASE_HOSTS if h]
    host_match = (host in expected_hosts) if expected_hosts else bool(host)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT COUNT(*)::int AS total FROM ferramentas")
        ferramentas_total = int((cur.fetchone() or {}).get("total") or 0)
        cur.execute("SELECT COUNT(*)::int AS total FROM usuarios")
        usuarios_total = int((cur.fetchone() or {}).get("total") or 0)

    return {
        "ok": True,
        "env_source": source,
        "host": host,
        "pool_target": get_pool_target() or "",
        "expected_host": EXPECTED_SUPABASE_HOST,
        "expected_hosts": expected_hosts,
        "host_match": host_match,
        "database": parsed.path.lstrip("/"),
        "counts": {
            "ferramentas": ferramentas_total,
            "usuarios": usuarios_total,
        },
    }


# =========================
# Models
# =========================
class LoginIn(BaseModel):
    username: str
    senha: str


class FerramentaIn(BaseModel):
    nome: str
    categoria: str | None = None
    quantidade_total: int = 1


class FerramentaQuantidadeIn(BaseModel):
    quantidade_total: int


class FerramentaAtualizacaoIn(BaseModel):
    nome: str
    categoria: str
    quantidade_total: int


class UsuarioIn(BaseModel):
    username: str
    senha: str
    role: str = "SUPERVISOR"


class UsuarioAtivoIn(BaseModel):
    ativo: int


class UsuarioRoleIn(BaseModel):
    role: str


class UsuarioUsernameIn(BaseModel):
    username: str


class UsuarioSenhaIn(BaseModel):
    senha: str


class ConfigHistoricoSupervisorIn(BaseModel):
    habilitado: bool


class MovimentoIn(BaseModel):
    jardineiro_nome: str
    supervisor_id: int | None = None
    supervisor_nome: str | None = None


class ItemColetadoIn(BaseModel):
    qtd: int


class EntregasIn(BaseModel):
    entregas: Dict[int, int]  # ferramenta_id -> qtd_entregue
    observacao: str | None = None


class FinalizarIn(BaseModel):
    observacao: str | None = None
    justificativa_falta: str | None = None


class MovimentoEventoIn(BaseModel):
    evento: str
    tipo_evento: str | None = None
    detalhes: str | None = None
    idempotency_key: str | None = None


class MovimentarFerramentaIn(BaseModel):
    tipo_movimentacao: str
    quantidade: int
    idempotency_key: str
    novo_responsavel_id: int | None = None
    novo_responsavel_nome: str | None = None
    destino_novo: str | None = None
    observacao: str | None = None


class RegularizarIn(BaseModel):
    qtd_entregue: int | None = None
    observacao: str | None = None

class SolicitacaoCriarIn(BaseModel):
    local_obra: str | None = None
    observacao: str | None = None
    itens: Dict[int, int]  # ferramenta_id -> qtd_solicitada


class SolicitacaoAcaoIn(BaseModel):
    observacao: str | None = None    

def obter_ferramenta_por_id(fid: int):
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT id, nome, categoria, ativo, quantidade_total
            FROM ferramentas
            WHERE id=%s
            LIMIT 1
        """, (fid,))
        return cur.fetchone()


def _saldo_vinculado_item(item: dict | None) -> int:
    item = item or {}
    return (
        int(item.get("qtd_coletada") or 0)
        + int(item.get("qtd_transferida_entrada") or 0)
        - int(item.get("qtd_entregue") or 0)
        - int(item.get("qtd_transferida_saida") or 0)
    )


def calcular_qtd_em_aberto(ferramenta_id: int, ignorar_movimento_id: int | None = None) -> int:
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        if ignorar_movimento_id is None:
            cur.execute("""
                SELECT COALESCE(SUM(GREATEST(
                    mi.qtd_coletada
                    + COALESCE(mi.qtd_transferida_entrada, 0)
                    - mi.qtd_entregue
                    - COALESCE(mi.qtd_transferida_saida, 0)
                , 0)), 0) AS em_aberto
                FROM movimentos_itens mi
                JOIN movimentos m ON m.id = mi.movimento_id
                WHERE mi.ferramenta_id=%s
                  AND m.status IN ('ABERTO', 'PENDENTE')
            """, (ferramenta_id,))
        else:
            cur.execute("""
                SELECT COALESCE(SUM(GREATEST(
                    mi.qtd_coletada
                    + COALESCE(mi.qtd_transferida_entrada, 0)
                    - mi.qtd_entregue
                    - COALESCE(mi.qtd_transferida_saida, 0)
                , 0)), 0) AS em_aberto
                FROM movimentos_itens mi
                JOIN movimentos m ON m.id = mi.movimento_id
                WHERE mi.ferramenta_id=%s
                  AND m.status IN ('ABERTO', 'PENDENTE')
                  AND m.id <> %s
            """, (ferramenta_id, ignorar_movimento_id))

        row = cur.fetchone() or {}
        return int(row.get("em_aberto") or 0)


def calcular_qtd_disponivel(ferramenta_id: int, ignorar_movimento_id: int | None = None, ignorar_solicitacao_id: int | None = None) -> int:
    return calcular_qtd_disponivel_total(
        ferramenta_id,
        ignorar_movimento_id=ignorar_movimento_id,
        ignorar_solicitacao_id=ignorar_solicitacao_id,
    )


def criar_alerta_admin(tipo: str, movimento_id: int, jardineiro_nome: str, mensagem: str):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO alertas_admin (tipo, movimento_id, jardineiro_nome, mensagem, lido, criado_em)
            VALUES (%s, %s, %s, %s, 0, NOW())
        """, (tipo, movimento_id, jardineiro_nome, mensagem))
        conn.commit()


TIPOS_EVENTO_MOVIMENTO = {
    "SOLICITACAO_CRIADA",
    "SOLICITACAO_APROVADA",
    "PEDIDO_CRIADO",
    "ENTREGA_INICIADA",
    "ENTREGA_FINALIZADA",
    "COLETA_INICIADA",
    "COLETA_FINALIZADA",
    "PEDIDO_REABERTO",
    "PEDIDO_EDITADO",
    "ITEM_ADICIONADO",
    "ITEM_REMOVIDO",
    "QUANTIDADE_ITEM_ALTERADA",
    "STATUS_RECALCULADO",
    "REGULARIZACAO_ITEM",
    "FERRAMENTA_TRANSFERIDA",
    "FERRAMENTA_DEVOLVIDA_PARCIAL",
    "DESTINO_FERRAMENTA_ALTERADO",
    "RESPONSAVEL_FERRAMENTA_ALTERADO",
    "FERRAMENTA_RECEBIDA_TRANSFERENCIA",
}


def _normalizar_tipo_evento_movimento(tipo_evento: str | None) -> str:
    tipo = (tipo_evento or "").strip().upper()
    if tipo not in TIPOS_EVENTO_MOVIMENTO:
        raise HTTPException(status_code=400, detail="Tipo de evento de movimento invalido.")
    return tipo


def _inferir_tipo_evento_movimento(evento: str) -> str:
    texto = (evento or "").strip().upper()
    if "REABERT" in texto:
        return "PEDIDO_REABERTO"
    if "ALTERAD" in texto or "EDITAD" in texto:
        return "PEDIDO_EDITADO"
    if "COLETA" in texto and "FINALIZ" in texto:
        return "COLETA_FINALIZADA"
    if "ENTREGA" in texto and "FINALIZ" in texto:
        return "ENTREGA_FINALIZADA"
    if "REGULARIZ" in texto:
        return "REGULARIZACAO_ITEM"
    return "PEDIDO_EDITADO"


def _row_to_evento_movimento(row) -> dict:
    if not row:
        return {}
    if hasattr(row, "get"):
        return dict(row)
    return {
        "id": row[0],
        "movimento_id": row[1],
        "tipo_evento": row[2],
        "usuario_id": row[3],
        "usuario_nome": row[4],
        "criado_em": row[5],
        "detalhes": row[6],
        "ferramenta_evento_id": row[7] if len(row) > 7 else None,
        "usuario_role": row[8] if len(row) > 8 else None,
    }


def _buscar_evento_movimento_por_idempotencia_tx(cur, movimento_id: int, idempotency_key: str):
    cur.execute(
        """
        SELECT id, movimento_id, tipo_evento, usuario_id, usuario_nome, criado_em, detalhes,
               ferramenta_evento_id, usuario_role, idempotency_key
        FROM movimentos_eventos
        WHERE movimento_id=%s AND idempotency_key=%s
        LIMIT 1
        """,
        (movimento_id, idempotency_key),
    )
    return cur.fetchone()


def _registrar_evento_movimento_tx(
    cur,
    movimento_id: int,
    tipo_evento: str,
    user: dict,
    detalhes: str | None = None,
    *,
    somente_se_nao_existir: bool = False,
    ferramenta_evento_id: int | None = None,
    idempotency_key: str | None = None,
) -> dict:
    tipo = _normalizar_tipo_evento_movimento(tipo_evento)
    usuario_id = int(user.get("id") or 0) if user and user.get("id") else None
    usuario_nome = (user.get("username") or f"Usuario {usuario_id or '-'}").strip()
    usuario_role = (user.get("role") or "").strip().upper() or None
    detalhes_limpos = (detalhes or "").strip() or None

    if idempotency_key:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (idempotency_key,))
        existente = _buscar_evento_movimento_por_idempotencia_tx(cur, movimento_id, idempotency_key)
        if existente:
            return _row_to_evento_movimento(existente)

    if somente_se_nao_existir:
        cur.execute(
            """
            SELECT id, movimento_id, tipo_evento, usuario_id, usuario_nome, criado_em, detalhes,
                   ferramenta_evento_id, usuario_role
            FROM movimentos_eventos
            WHERE movimento_id=%s AND tipo_evento=%s
            ORDER BY id ASC
            LIMIT 1
            """,
            (movimento_id, tipo),
        )
        existente = cur.fetchone()
        if existente:
            return _row_to_evento_movimento(existente)

    cur.execute(
        """
        INSERT INTO movimentos_eventos (
            movimento_id, tipo_evento, usuario_id, usuario_nome, criado_em, detalhes,
            ferramenta_evento_id, usuario_role, idempotency_key
        )
        VALUES (%s, %s, %s, %s, NOW(), %s, %s, %s, %s)
        RETURNING id, movimento_id, tipo_evento, usuario_id, usuario_nome, criado_em, detalhes,
                  ferramenta_evento_id, usuario_role, idempotency_key
        """,
        (
            movimento_id,
            tipo,
            usuario_id,
            usuario_nome,
            detalhes_limpos,
            ferramenta_evento_id,
            usuario_role,
            idempotency_key,
        ),
    )
    return _row_to_evento_movimento(cur.fetchone())


def _append_evento_movimento_tx(
    cur,
    movimento_id: int,
    evento: str,
    user: dict,
    tipo_evento: str | None = None,
    detalhes: str | None = None,
    *,
    idempotency_key: str | None = None,
) -> str:
    evento_limpo = (evento or "").strip()
    if not evento_limpo:
        raise HTTPException(status_code=400, detail="Informe o evento do movimento.")

    if idempotency_key:
        existente = _buscar_evento_movimento_por_idempotencia_tx(cur, movimento_id, idempotency_key)
        if existente:
            return existente.get("detalhes") or evento_limpo

        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (idempotency_key,))
        existente = _buscar_evento_movimento_por_idempotencia_tx(cur, movimento_id, idempotency_key)
        if existente:
            return existente.get("detalhes") or evento_limpo

    usuario_nome = (user.get("username") or f"Usuario {user.get('id')}").strip()
    cur.execute("SELECT to_char(NOW() AT TIME ZONE 'America/Sao_Paulo', 'DD/MM/YYYY HH24:MI') AS quando")
    row = cur.fetchone() or {}
    quando = row.get("quando") if hasattr(row, "get") else row[0]
    texto_evento = f"{evento_limpo} por {usuario_nome} em {quando}"

    cur.execute(
        """
        UPDATE movimentos
        SET observacao = CASE
            WHEN observacao IS NULL OR observacao = '' THEN %s
            ELSE observacao || ' | ' || %s
        END
        WHERE id=%s
        """,
        (texto_evento, texto_evento, movimento_id),
    )
    _registrar_evento_movimento_tx(
        cur,
        movimento_id,
        tipo_evento or _inferir_tipo_evento_movimento(evento_limpo),
        user,
        detalhes or evento_limpo,
        idempotency_key=idempotency_key,
    )
    return texto_evento


def _normalizar_destino_movimentacao(destino: str | None) -> str:
    return " ".join((destino or "").strip().lower().split())


def _buscar_evento_ferramenta_por_idempotencia_tx(cur, idempotency_key: str):
    cur.execute(
        """
        SELECT *
        FROM movimentos_ferramentas_eventos
        WHERE idempotency_key=%s
        LIMIT 1
        """,
        (idempotency_key,),
    )
    return cur.fetchone()


def _resposta_evento_ferramenta(evento: dict, *, idempotente: bool) -> dict:
    return {
        "ok": True,
        "idempotente": bool(idempotente),
        "evento_id": int(evento["id"]),
        "idempotency_key": evento.get("idempotency_key"),
        "tipo_evento": evento.get("tipo_evento"),
        "tipo_movimentacao": evento.get("tipo_movimentacao"),
        "movimento_origem_id": int(evento["movimento_origem_id"]),
        "movimento_destino_id": (
            int(evento["movimento_destino_id"])
            if evento.get("movimento_destino_id") is not None
            else None
        ),
        "ferramenta_id": int(evento["ferramenta_id"]),
        "quantidade": int(evento["quantidade"]),
        "usuario_executor_id": int(evento["usuario_executor_id"]),
        "usuario_executor_nome": evento.get("usuario_executor_nome"),
        "usuario_executor_role": evento.get("usuario_executor_role"),
        "destino_anterior": evento.get("destino_anterior"),
        "destino_novo": evento.get("destino_novo"),
    }


def _buscar_movimento_compativel_tx(
    cur,
    *,
    responsavel_id: int | None,
    responsavel_nome: str,
    ferramenta_id: int,
    destino: str | None,
    excluir_movimento_id: int | None = None,
):
    cur.execute(
        """
        SELECT
            m.id,
            m.jardineiro_id,
            m.jardineiro_nome,
            mi.id AS item_id,
            mi.destino_atual AS item_destino
        FROM movimentos m
        LEFT JOIN movimentos_itens mi
               ON mi.movimento_id=m.id AND mi.ferramenta_id=%s
        WHERE m.status='ABERTO'
          AND (%s IS NULL OR m.id<>%s)
          AND (
                EXISTS (
                    SELECT 1
                    FROM movimentos_eventos me_ativo
                    WHERE me_ativo.movimento_id=m.id
                      AND me_ativo.tipo_evento='ENTREGA_FINALIZADA'
                )
                OR EXISTS (
                    SELECT 1
                    FROM movimentos_ferramentas_eventos mfe_ativo
                    WHERE mfe_ativo.movimento_destino_id=m.id
                )
          )
          AND (
                (%s IS NOT NULL AND m.jardineiro_id=%s)
                OR (
                    m.jardineiro_id IS NULL
                    AND LOWER(BTRIM(m.jardineiro_nome))=LOWER(BTRIM(%s))
                )
          )
        ORDER BY m.id DESC
        FOR UPDATE OF m
        """,
        (
            ferramenta_id,
            excluir_movimento_id,
            excluir_movimento_id,
            responsavel_id,
            responsavel_id,
            responsavel_nome,
        ),
    )
    destino_normalizado = _normalizar_destino_movimentacao(destino)
    for movimento in cur.fetchall() or []:
        if movimento.get("item_id") is None:
            return movimento
        if _normalizar_destino_movimentacao(movimento.get("item_destino")) == destino_normalizado:
            return movimento
    return None


def _criar_movimento_destino_tx(
    cur,
    *,
    responsavel_id: int | None,
    responsavel_nome: str,
    user: dict,
) -> int:
    cur.execute(
        """
        INSERT INTO movimentos (
            jardineiro_nome, jardineiro_id, dt_coleta, status,
            supervisor_id, supervisor_nome
        )
        VALUES (%s, %s, NOW(), 'ABERTO', %s, %s)
        RETURNING id
        """,
        (responsavel_nome, responsavel_id, user["id"], user["username"]),
    )
    row = cur.fetchone()
    return int(row["id"] if hasattr(row, "get") else row[0])


def _adicionar_entrada_transferida_tx(
    cur,
    *,
    movimento_id: int,
    ferramenta_id: int,
    quantidade: int,
    destino: str | None,
) -> dict:
    cur.execute(
        """
        INSERT INTO movimentos_itens (
            movimento_id, ferramenta_id, qtd_coletada,
            qtd_transferida_entrada, qtd_entregue, qtd_transferida_saida,
            status_item, destino_atual
        )
        VALUES (%s, %s, 0, %s, 0, 0, 'PENDENTE', %s)
        ON CONFLICT (movimento_id, ferramenta_id)
        DO UPDATE SET
            qtd_transferida_entrada =
                movimentos_itens.qtd_transferida_entrada + EXCLUDED.qtd_transferida_entrada
        RETURNING qtd_coletada, qtd_transferida_entrada, qtd_entregue,
                  qtd_transferida_saida, destino_atual
        """,
        (movimento_id, ferramenta_id, quantidade, destino),
    )
    return cur.fetchone()


def expirar_solicitacoes_vencidas(force: bool = False):
    global _LAST_SOLICITACAO_SWEEP_TS

    if not force and SOLICITACAO_EXPIRY_SWEEP_INTERVAL_SEC > 0:
        now_ts = time.monotonic()
        with _SOLICITACAO_SWEEP_LOCK:
            if (now_ts - _LAST_SOLICITACAO_SWEEP_TS) < SOLICITACAO_EXPIRY_SWEEP_INTERVAL_SEC:
                return
            _LAST_SOLICITACAO_SWEEP_TS = now_ts

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE solicitacoes
            SET status='EXPIRADA'
            WHERE status='SOLICITADA'
              AND dt_expiracao <= NOW()::text
            """
        )
        conn.commit()


def calcular_qtd_reservada_solicitacoes(ferramenta_id: int, ignorar_solicitacao_id: int | None = None) -> int:
    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        if ignorar_solicitacao_id is None:
            cur.execute(
                """
                SELECT COALESCE(SUM(si.qtd_solicitada), 0) AS reservado
                FROM solicitacoes_itens si
                JOIN solicitacoes s ON s.id = si.solicitacao_id
                WHERE si.ferramenta_id=%s
                  AND s.status='SOLICITADA'
                """,
                (ferramenta_id,),
            )
        else:
            cur.execute(
                """
                SELECT COALESCE(SUM(si.qtd_solicitada), 0) AS reservado
                FROM solicitacoes_itens si
                JOIN solicitacoes s ON s.id = si.solicitacao_id
                WHERE si.ferramenta_id=%s
                  AND s.status='SOLICITADA'
                  AND s.id<>%s
                """,
                (ferramenta_id, ignorar_solicitacao_id),
            )

        row = cur.fetchone() or {}
        return int(row.get("reservado") or 0)


def _normalizar_ferramenta_ids(ferramenta_ids) -> list[int]:
    ids: set[int] = set()
    for fid in ferramenta_ids or []:
        try:
            fid_int = int(fid)
        except Exception:
            continue
        if fid_int > 0:
            ids.add(fid_int)
    return sorted(ids)


def _lock_ferramentas_por_id(cur, ferramenta_ids) -> dict[int, dict]:
    ferramentas: dict[int, dict] = {}
    for fid in _normalizar_ferramenta_ids(ferramenta_ids):
        cur.execute(
            """
            SELECT id, nome, categoria, ativo, quantidade_total
            FROM ferramentas
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (fid,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Ferramenta {fid} nao encontrada.")
        ferramentas[int(row["id"])] = row
    return ferramentas


def _calcular_qtd_em_aberto_tx(cur, ferramenta_id: int, ignorar_movimento_id: int | None = None) -> int:
    if ignorar_movimento_id is None:
        cur.execute(
            """
            SELECT COALESCE(SUM(GREATEST(
                mi.qtd_coletada
                + COALESCE(mi.qtd_transferida_entrada, 0)
                - mi.qtd_entregue
                - COALESCE(mi.qtd_transferida_saida, 0)
            , 0)), 0) AS em_aberto
            FROM movimentos_itens mi
            JOIN movimentos m ON m.id = mi.movimento_id
            WHERE mi.ferramenta_id=%s
              AND m.status IN ('ABERTO', 'PENDENTE')
            """,
            (ferramenta_id,),
        )
    else:
        cur.execute(
            """
            SELECT COALESCE(SUM(GREATEST(
                mi.qtd_coletada
                + COALESCE(mi.qtd_transferida_entrada, 0)
                - mi.qtd_entregue
                - COALESCE(mi.qtd_transferida_saida, 0)
            , 0)), 0) AS em_aberto
            FROM movimentos_itens mi
            JOIN movimentos m ON m.id = mi.movimento_id
            WHERE mi.ferramenta_id=%s
              AND m.status IN ('ABERTO', 'PENDENTE')
              AND m.id <> %s
            """,
            (ferramenta_id, ignorar_movimento_id),
        )
    row = cur.fetchone() or {}
    return int(row.get("em_aberto") or 0)


def _calcular_qtd_reservada_solicitacoes_tx(
    cur,
    ferramenta_id: int,
    ignorar_solicitacao_id: int | None = None,
) -> int:
    if ignorar_solicitacao_id is None:
        cur.execute(
            """
            SELECT COALESCE(SUM(si.qtd_solicitada), 0) AS reservado
            FROM solicitacoes_itens si
            JOIN solicitacoes s ON s.id = si.solicitacao_id
            WHERE si.ferramenta_id=%s
              AND s.status='SOLICITADA'
            """,
            (ferramenta_id,),
        )
    else:
        cur.execute(
            """
            SELECT COALESCE(SUM(si.qtd_solicitada), 0) AS reservado
            FROM solicitacoes_itens si
            JOIN solicitacoes s ON s.id = si.solicitacao_id
            WHERE si.ferramenta_id=%s
              AND s.status='SOLICITADA'
              AND s.id<>%s
            """,
            (ferramenta_id, ignorar_solicitacao_id),
        )
    row = cur.fetchone() or {}
    return int(row.get("reservado") or 0)


def _calcular_qtd_disponivel_total_tx(
    cur,
    ferramenta: dict,
    ignorar_movimento_id: int | None = None,
    ignorar_solicitacao_id: int | None = None,
) -> int:
    ferramenta_id = int(ferramenta["id"])
    total = int(ferramenta.get("quantidade_total") or 0)
    em_aberto = _calcular_qtd_em_aberto_tx(
        cur,
        ferramenta_id,
        ignorar_movimento_id=ignorar_movimento_id,
    )
    reservado = _calcular_qtd_reservada_solicitacoes_tx(
        cur,
        ferramenta_id,
        ignorar_solicitacao_id=ignorar_solicitacao_id,
    )
    return max(0, total - em_aberto - reservado)


def _jardineiro_tem_pendencia_aberta_tx(cur, jardineiro_nome: str) -> bool:
    cur.execute(
        """
        SELECT 1
        FROM movimentos
        WHERE status='ABERTO'
          AND jardineiro_nome=%s
        LIMIT 1
        """,
        (jardineiro_nome,),
    )
    if cur.fetchone():
        return True

    cur.execute(
        """
        SELECT 1
        FROM solicitacoes
        WHERE jardineiro_nome=%s
          AND status IN ('SOLICITADA', 'APROVADA')
        LIMIT 1
        """,
        (jardineiro_nome,),
    )
    return bool(cur.fetchone())


def calcular_qtd_disponivel_total(ferramenta_id: int, ignorar_movimento_id: int | None = None, ignorar_solicitacao_id: int | None = None) -> int:
    ferr = obter_ferramenta_por_id(ferramenta_id)
    if not ferr:
        raise HTTPException(status_code=404, detail="Ferramenta não encontrada.")

    total = int(ferr.get("quantidade_total") or 0)
    em_aberto = calcular_qtd_em_aberto(ferramenta_id, ignorar_movimento_id=ignorar_movimento_id)
    reservado = calcular_qtd_reservada_solicitacoes(ferramenta_id, ignorar_solicitacao_id=ignorar_solicitacao_id)

    disponivel = total - em_aberto - reservado
    return max(0, disponivel)


def jardineiro_tem_pendencia_aberta(jardineiro_nome: str) -> bool:
    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            """
            SELECT 1
            FROM movimentos
            WHERE status='ABERTO'
              AND jardineiro_nome=%s
            LIMIT 1
            """,
            (jardineiro_nome,),
        )
        if cur.fetchone():
            return True

        cur.execute(
            """
            SELECT 1
            FROM solicitacoes
            WHERE jardineiro_nome=%s
              AND status IN ('SOLICITADA', 'APROVADA')
            LIMIT 1
            """,
            (jardineiro_nome,),
        )
        if cur.fetchone():
            return True

    return False
# =========================
# AUTH
# =========================
@app.post("/login")
def login(data: LoginIn):
    username = (data.username or "").strip()
    senha = (data.senha or "").strip()

    if not username or not senha:
        raise HTTPException(status_code=400, detail="Usuário e senha são obrigatórios.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, username, role, ativo, senha_hash
            FROM usuarios
            WHERE username = %s
            LIMIT 1
            """,
            (username,),
        )
        row = cur.fetchone()

    if not row:
        raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")
    if int(row["ativo"]) != 1:
        raise HTTPException(status_code=403, detail="Usuário desativado.")
    if row["senha_hash"] != hash_senha(senha):
        raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")

    user = {"id": int(row["id"]), "username": row["username"], "role": row["role"]}
    _cache_user_session(user)
    return user


# =========================
# FERRAMENTAS
# =========================
@app.get("/ferramentas")
def get_ferramentas(
    ativas_only: bool = True,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    require_user(x_user_id, x_role)
    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if ativas_only:
            cur.execute(
                "SELECT id, nome, categoria, ativo, quantidade_total FROM ferramentas WHERE ativo=1 ORDER BY nome"
            )
        else:
            cur.execute("SELECT id, nome, categoria, ativo, quantidade_total FROM ferramentas ORDER BY nome")
        ferramentas = [dict(row) for row in (cur.fetchall() or [])]

        for ferramenta in ferramentas:
            ferramenta["quantidade_disponivel"] = _calcular_qtd_disponivel_total_tx(
                cur,
                ferramenta,
            )

        return ferramentas


@app.post("/ferramentas")
def post_ferramenta(
    data: FerramentaIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    nome = (data.nome or "").strip()
    categoria = (data.categoria or "").strip()
    quantidade_total = int(data.quantidade_total or 0)

    if not nome:
        raise HTTPException(status_code=400, detail="Nome é obrigatório.")
    if not categoria:
        raise HTTPException(status_code=400, detail="Categoria e obrigatoria.")
    if quantidade_total <= 0:
        raise HTTPException(status_code=400, detail="Quantidade total deve ser maior que zero.")

    with get_conn() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                """
                INSERT INTO ferramentas (nome, categoria, ativo, quantidade_total)
                VALUES (%s, %s, 1, %s)
                """,
                (nome, categoria, quantidade_total),
            )
            conn.commit()
        except Exception as ex:
            conn.rollback()
            raise HTTPException(status_code=400, detail=f"Erro ao criar ferramenta: {ex}")

    return {"ok": True}


@app.post("/ferramentas/{fid}/quantidade")
def atualizar_quantidade_ferr(
    fid: int,
    data: FerramentaQuantidadeIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    quantidade_total = int(data.quantidade_total or 0)
    if quantidade_total <= 0:
        raise HTTPException(status_code=400, detail="Quantidade total deve ser maior que zero.")

    ferramenta = obter_ferramenta_por_id(fid)
    if not ferramenta:
        raise HTTPException(status_code=404, detail="Ferramenta não encontrada.")

    em_aberto = calcular_qtd_em_aberto(fid)
    reservado = calcular_qtd_reservada_solicitacoes(fid)
    minimo_necessario = em_aberto + reservado
    if quantidade_total < minimo_necessario:
        raise HTTPException(
            status_code=400,
            detail=(
                "Quantidade total não pode ser menor que a quantidade em uso ou reservada "
                f"({minimo_necessario})."
            ),
        )

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        _lock_ferramentas_por_id(cur, [fid])

        em_aberto = _calcular_qtd_em_aberto_tx(cur, fid)
        reservado = _calcular_qtd_reservada_solicitacoes_tx(cur, fid)
        minimo_necessario = em_aberto + reservado
        if quantidade_total < minimo_necessario:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Quantidade total nao pode ser menor que a quantidade em uso ou reservada "
                    f"({minimo_necessario})."
                ),
            )

        cur.execute(
            "UPDATE ferramentas SET quantidade_total=%s WHERE id=%s",
            (quantidade_total, fid),
        )
        conn.commit()

    return {"ok": True, "quantidade_total": quantidade_total}


@app.post("/ferramentas/{fid}/atualizar")
def atualizar_ferramenta_completa(
    fid: int,
    data: FerramentaAtualizacaoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    nome = (data.nome or "").strip()
    categoria = (data.categoria or "").strip()
    quantidade_total = int(data.quantidade_total or 0)

    if not nome:
        raise HTTPException(status_code=400, detail="Nome e obrigatorio.")
    if not categoria:
        raise HTTPException(status_code=400, detail="Categoria e obrigatoria.")
    if quantidade_total <= 0:
        raise HTTPException(status_code=400, detail="Quantidade total deve ser maior que zero.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        _lock_ferramentas_por_id(cur, [fid])

        em_aberto = _calcular_qtd_em_aberto_tx(cur, fid)
        reservado = _calcular_qtd_reservada_solicitacoes_tx(cur, fid)
        minimo_necessario = em_aberto + reservado
        if quantidade_total < minimo_necessario:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Quantidade total nao pode ser menor que a quantidade em uso ou reservada "
                    f"({minimo_necessario})."
                ),
            )

        try:
            cur.execute(
                """
                UPDATE ferramentas
                SET nome=%s, categoria=%s, quantidade_total=%s
                WHERE id=%s
                """,
                (nome, categoria, quantidade_total, fid),
            )
            conn.commit()
        except Exception as ex:
            conn.rollback()
            raise HTTPException(status_code=400, detail=f"Erro ao atualizar ferramenta: {ex}")

    return {
        "ok": True,
        "id": int(fid),
        "nome": nome,
        "categoria": categoria,
        "quantidade_total": quantidade_total,
    }


@app.post("/ferramentas/{fid}/ativar")
def ativar_ferr(
    fid: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE ferramentas SET ativo=1 WHERE id=%s", (fid,))
        conn.commit()
    return {"ok": True}


@app.post("/ferramentas/{fid}/desativar")
def desativar_ferr(
    fid: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE ferramentas SET ativo=0 WHERE id=%s", (fid,))
        conn.commit()
    return {"ok": True}


# =========================
# USUÁRIOS (ADMIN)
# =========================
@app.get("/responsaveis/ativos")
def listar_responsaveis_ativos(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, username, role
            FROM usuarios
            WHERE role IN ('SUPERVISOR', 'JARDINEIRO', 'ADMIN') AND ativo=1
            ORDER BY LOWER(username), id
            """
        )
        return cur.fetchall()


@app.get("/jardineiros/ativos")
def listar_jardineiros_ativos(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, username, role, ativo
            FROM usuarios
            WHERE role='JARDINEIRO' AND ativo=1
            ORDER BY username
            """
        )
        return cur.fetchall()


@app.get("/usuarios")
def get_usuarios(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, username, role, ativo, criado_em FROM usuarios ORDER BY role DESC, username"
        )
        return cur.fetchall()


@app.post("/usuarios")
def post_usuario(
    data: UsuarioIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    username = (data.username or "").strip()
    senha = (data.senha or "").strip()
    role = (data.role or "SUPERVISOR").strip().upper()

    if not username:
        raise HTTPException(status_code=400, detail="Username obrigatório.")
    if not senha or len(senha) < 4:
        raise HTTPException(status_code=400, detail="Senha deve ter pelo menos 4 caracteres.")
    if role not in ("ADMIN", "SUPERVISOR", "JARDINEIRO"):
        raise HTTPException(status_code=400, detail="Role inválida.")

    with get_conn() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                """
                INSERT INTO usuarios (username, senha_hash, role, ativo, criado_em)
                VALUES (%s, %s, %s, 1, NOW())
                """,
                (username, hash_senha(senha), role),
            )
            conn.commit()
        except Exception as ex:
            conn.rollback()
            raise HTTPException(status_code=400, detail=f"Erro ao criar usuário: {ex}")

    return {"ok": True}


@app.post("/usuarios/{uid}/ativo")
def set_usuario_ativo(
    uid: int,
    data: UsuarioAtivoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    ativo = 1 if int(data.ativo) == 1 else 0

    # travar admin padrão
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT username FROM usuarios WHERE id=%s LIMIT 1", (uid,))
        row = cur.fetchone()
        if row and row["username"] == "admin":
            raise HTTPException(status_code=400, detail="Não é permitido desativar o admin.")

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE usuarios SET ativo=%s WHERE id=%s", (ativo, uid))
        conn.commit()
    _invalidate_user_session_cache(uid)

    return {"ok": True}


@app.post("/usuarios/{uid}/role")
def set_usuario_role(
    uid: int,
    data: UsuarioRoleIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    novo_role = (data.role or "").strip().upper()
    if novo_role not in ("ADMIN", "SUPERVISOR", "JARDINEIRO"):
        raise HTTPException(status_code=400, detail="Role invalida.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id, username, role FROM usuarios WHERE id=%s LIMIT 1 FOR UPDATE", (uid,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Usuario nao encontrado.")
        if row["username"] == "admin":
            raise HTTPException(status_code=400, detail="Nao e permitido alterar a hierarquia do admin padrao.")

        role_anterior = (row["role"] or "").strip().upper()
        if role_anterior != novo_role:
            cur.execute("UPDATE usuarios SET role=%s WHERE id=%s", (novo_role, uid))
            # Auditoria administrativa preparada:
            # quando existir tabela/log admin, registrar:
            # f"Perfil do usuario {row['username']} alterado de {role_anterior} para {novo_role} por {user['username']} em data/hora"
        conn.commit()

    _invalidate_user_session_cache(uid)
    return {
        "ok": True,
        "id": uid,
        "username": row["username"],
        "role_anterior": role_anterior,
        "role": novo_role,
    }


@app.post("/usuarios/{uid}/username")
def set_usuario_username(
    uid: int,
    data: UsuarioUsernameIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    novo_username = (data.username or "").strip()
    if not novo_username:
        raise HTTPException(status_code=400, detail="Username obrigatorio.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id, username FROM usuarios WHERE id=%s LIMIT 1 FOR UPDATE", (uid,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Usuario nao encontrado.")
        if row["username"] == "admin":
            raise HTTPException(status_code=400, detail="Nao e permitido renomear o admin padrao.")

        username_anterior = row["username"]
        if username_anterior != novo_username:
            try:
                cur.execute("UPDATE usuarios SET username=%s WHERE id=%s", (novo_username, uid))
            except Exception as ex:
                conn.rollback()
                raise HTTPException(status_code=400, detail=f"Erro ao alterar usuario: {ex}")
        conn.commit()

    _invalidate_user_session_cache(uid)
    return {
        "ok": True,
        "id": uid,
        "username_anterior": username_anterior,
        "username": novo_username,
    }


@app.post("/usuarios/{uid}/senha")
def set_usuario_senha(
    uid: int,
    data: UsuarioSenhaIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    senha = (data.senha or "").strip()
    if not senha or len(senha) < 4:
        raise HTTPException(status_code=400, detail="Senha deve ter pelo menos 4 caracteres.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id, username FROM usuarios WHERE id=%s LIMIT 1", (uid,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Usuário não encontrado.")
        if row["username"] == "admin":
            raise HTTPException(status_code=400, detail="Não é permitido alterar a senha do admin padrão.")

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE usuarios SET senha_hash=%s WHERE id=%s",
            (hash_senha(senha), uid),
        )
        conn.commit()
    _invalidate_user_session_cache(uid)

    return {"ok": True}


@app.get("/configuracoes/historico-supervisor")
def get_config_historico_supervisor(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    require_user(x_user_id, x_role)
    return {
        "habilitado": get_app_config_bool(
            CONFIG_KEY_SUPERVISOR_HISTORICO,
            default=False,
        )
    }


@app.post("/configuracoes/historico-supervisor")
def set_config_historico_supervisor(
    data: ConfigHistoricoSupervisorIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)
    habilitado = set_app_config_bool(
        CONFIG_KEY_SUPERVISOR_HISTORICO,
        data.habilitado,
    )
    return {"ok": True, "habilitado": habilitado}

# =========================
# SOLICITAÇÕES DE RESERVA
# =========================
@app.post("/solicitacoes")
def criar_solicitacao(
    data: SolicitacaoCriarIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_jardineiro(user)

    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, username, ativo FROM usuarios WHERE id=%s LIMIT 1",
            (user["id"],),
        )
        jard = cur.fetchone()

    if not jard:
        raise HTTPException(status_code=404, detail="Jardineiro não encontrado.")
    if int(jard.get("ativo") or 0) != 1:
        raise HTTPException(status_code=403, detail="Usuário desativado.")

    jardineiro_nome = jard["username"]

    if jardineiro_tem_pendencia_aberta(jardineiro_nome):
        raise HTTPException(
            status_code=400,
            detail="Você já possui solicitação ou movimento em aberto."
        )

    itens = data.itens or {}
    if not itens:
        raise HTTPException(status_code=400, detail="Informe pelo menos 1 ferramenta.")

    itens_normalizados = []
    for fid, qtd in itens.items():
        ferramenta_id = int(fid)
        q = int(qtd or 0)
        if q <= 0:
            continue

        disponivel = calcular_qtd_disponivel_total(ferramenta_id)
        if q > disponivel:
            ferr = obter_ferramenta_por_id(ferramenta_id)
            nome = ferr["nome"] if ferr else f"ID {ferramenta_id}"
            raise HTTPException(
                status_code=400,
                detail=f"Quantidade indisponível para '{nome}'. Disponível agora: {disponivel}."
            )

        itens_normalizados.append((ferramenta_id, q))

    if not itens_normalizados:
        raise HTTPException(status_code=400, detail="Nenhuma quantidade válida informada.")

    local_obra = ((data.local_obra or data.observacao or "").strip() or None)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, username, ativo
            FROM usuarios
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (user["id"],),
        )
        jard = cur.fetchone()
        if not jard:
            raise HTTPException(status_code=404, detail="Jardineiro nao encontrado.")
        if int(jard.get("ativo") or 0) != 1:
            raise HTTPException(status_code=403, detail="Usuario desativado.")

        jardineiro_nome = jard["username"]
        if _jardineiro_tem_pendencia_aberta_tx(cur, jardineiro_nome):
            raise HTTPException(
                status_code=400,
                detail="Voce ja possui solicitacao ou movimento em aberto."
            )

        ferramentas_tx = _lock_ferramentas_por_id(
            cur,
            [ferramenta_id for ferramenta_id, _q in itens_normalizados],
        )
        for ferramenta_id, q in itens_normalizados:
            ferr = ferramentas_tx[int(ferramenta_id)]
            disponivel = _calcular_qtd_disponivel_total_tx(cur, ferr)
            if int(q) > disponivel:
                nome = ferr["nome"] if ferr else f"ID {ferramenta_id}"
                raise HTTPException(
                    status_code=400,
                    detail=f"Quantidade indisponivel para '{nome}'. Disponivel agora: {disponivel}."
                )

        cur.execute(
            """
            INSERT INTO solicitacoes (
                jardineiro_id, jardineiro_nome, status,
                dt_solicitacao, dt_expiracao, local_obra, observacao
            )
            VALUES (%s, %s, 'SOLICITADA', NOW(), (NOW() + INTERVAL '24 hours')::text, %s, NULL)
            RETURNING id
            """,
            (user["id"], jardineiro_nome, local_obra),
        )
        row = cur.fetchone()
        solicitacao_id = int(row["id"])

        for ferramenta_id, q in itens_normalizados:
            cur.execute(
                """
                INSERT INTO solicitacoes_itens (solicitacao_id, ferramenta_id, qtd_solicitada)
                VALUES (%s, %s, %s)
                """,
                (solicitacao_id, ferramenta_id, q),
            )

        conn.commit()

    return {"ok": True, "id": solicitacao_id}


@app.get("/solicitacoes/minhas")
def listar_minhas_solicitacoes(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_jardineiro(user)

    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT *
            FROM solicitacoes
            WHERE jardineiro_id=%s
            ORDER BY id DESC
            """,
            (user["id"],),
        )
        return cur.fetchall()


@app.get("/solicitacoes/pendentes")
def listar_solicitacoes_pendentes(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT *
            FROM solicitacoes
            WHERE status='SOLICITADA'
            ORDER BY id DESC
            """
        )
        return cur.fetchall()


@app.get("/solicitacoes/historico")
def listar_historico_solicitacoes(
    status: str | None = None,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    expirar_solicitacoes_vencidas()

    filtros = ["status <> 'SOLICITADA'"]
    params: list = []

    status_limpo = (status or "").strip().upper()
    if status_limpo:
        filtros = ["status=%s"]
        params.append(status_limpo)

    where_clause = " AND ".join(filtros) if filtros else "1=1"

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            f"""
            SELECT *
            FROM solicitacoes
            WHERE {where_clause}
            ORDER BY id DESC
            """,
            tuple(params),
        )
        return cur.fetchall()


@app.get("/solicitacoes/{solicitacao_id}/itens")
def listar_itens_solicitacao(
    solicitacao_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)

    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            "SELECT * FROM solicitacoes WHERE id=%s LIMIT 1",
            (solicitacao_id,),
        )
        sol = cur.fetchone()
        if not sol:
            raise HTTPException(status_code=404, detail="Solicitação não encontrada.")

        if user["role"] == "JARDINEIRO" and int(sol["jardineiro_id"]) != int(user["id"]):
            raise HTTPException(status_code=403, detail="Você não pode ver esta solicitação.")

        cur.execute(
            """
            SELECT
                si.solicitacao_id,
                si.ferramenta_id,
                si.qtd_solicitada,
                f.nome AS ferramenta_nome,
                f.categoria AS ferramenta_categoria,
                f.quantidade_total,
                f.ativo
            FROM solicitacoes_itens si
            JOIN ferramentas f ON f.id = si.ferramenta_id
            WHERE si.solicitacao_id=%s
            ORDER BY f.nome
            """,
            (solicitacao_id,),
        )
        return cur.fetchall()


@app.post("/solicitacoes/{solicitacao_id}/cancelar")
def cancelar_solicitacao(
    solicitacao_id: int,
    data: SolicitacaoAcaoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    motivo_cancelamento = (data.observacao or "").strip() or None

    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM solicitacoes WHERE id=%s LIMIT 1", (solicitacao_id,))
        sol = cur.fetchone()

        if not sol:
            raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
        if sol["status"] != "SOLICITADA":
            raise HTTPException(status_code=400, detail="Essa solicitação não pode mais ser cancelada.")

        if user["role"] == "JARDINEIRO":
            if int(sol["jardineiro_id"]) != int(user["id"]):
                raise HTTPException(status_code=403, detail="Você só pode cancelar sua própria solicitação.")
            cancelado_por_nome = sol["jardineiro_nome"]
        elif user["role"] in ("ADMIN", "SUPERVISOR"):
            if not motivo_cancelamento:
                raise HTTPException(status_code=400, detail="Informe o motivo do cancelamento.")
            cancelado_por_nome = user["username"]
        else:
            raise HTTPException(status_code=403, detail="Sem permissão para cancelar esta solicitação.")

    with get_conn() as conn:
        cur2 = conn.cursor()
        cur2.execute(
            """
            UPDATE solicitacoes
            SET status='CANCELADA',
                cancelado_por_id=%s,
                cancelado_por_nome=%s,
                dt_cancelamento=NOW(),
                motivo_cancelamento=%s
            WHERE id=%s
              AND status='SOLICITADA'
            """,
            (
                user["id"],
                cancelado_por_nome,
                motivo_cancelamento,
                solicitacao_id,
            ),
        )
        if cur2.rowcount == 0:
            raise HTTPException(status_code=400, detail="Essa solicitacao nao esta mais pendente.")
        conn.commit()

    return {"ok": True}

@app.post("/solicitacoes/{solicitacao_id}/itens/{ferramenta_id}/remover")
def remover_item_solicitacao(
    solicitacao_id: int,
    ferramenta_id: int,
    data: SolicitacaoAcaoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    expirar_solicitacoes_vencidas()

    observacao = (data.observacao or "").strip()
    if not observacao:
        raise HTTPException(status_code=400, detail="Informe a observação para remover o item.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            "SELECT * FROM solicitacoes WHERE id=%s LIMIT 1",
            (solicitacao_id,),
        )
        sol = cur.fetchone()

        if not sol:
            raise HTTPException(status_code=404, detail="Solicitação não encontrada.")

        if sol["status"] != "SOLICITADA":
            raise HTTPException(status_code=400, detail="Só é possível remover item de solicitação pendente.")

        cur.execute(
            """
            SELECT si.*, f.nome AS ferramenta_nome
            FROM solicitacoes_itens si
            JOIN ferramentas f ON f.id = si.ferramenta_id
            WHERE si.solicitacao_id=%s AND si.ferramenta_id=%s
            LIMIT 1
            """,
            (solicitacao_id, ferramenta_id),
        )
        item = cur.fetchone()

        if not item:
            raise HTTPException(status_code=404, detail="Item não encontrado na solicitação.")

    with get_conn() as conn:
        cur = conn.cursor()

        cur.execute(
            """
            DELETE FROM solicitacoes_itens
            WHERE solicitacao_id=%s AND ferramenta_id=%s
            """,
            (solicitacao_id, ferramenta_id),
        )

        texto_item = f"Item removido: {item['ferramenta_nome']} (qtd {int(item['qtd_solicitada'] or 0)}). {observacao}"
        cur.execute(
            """
            UPDATE solicitacoes
            SET observacao = CASE
                WHEN observacao IS NULL OR observacao = '' THEN %s
                ELSE observacao || ' | ' || %s
            END
            WHERE id=%s
            """,
            (texto_item, texto_item, solicitacao_id),
        )

        cur.execute(
            """
            SELECT COUNT(*) AS total
            FROM solicitacoes_itens
            WHERE solicitacao_id=%s
            """,
            (solicitacao_id,),
        )
        restante = cur.fetchone()[0]

        if int(restante or 0) == 0:
            cur.execute(
                """
                UPDATE solicitacoes
                SET status='CANCELADA',
                    cancelado_por_id=%s,
                    cancelado_por_nome=%s,
                    dt_cancelamento=NOW(),
                    motivo_cancelamento=%s
                WHERE id=%s
                """,
                (
                    user["id"],
                    user["username"],
                    "Todos os itens foram removidos na análise da solicitação.",
                    solicitacao_id,
                ),
            )

        conn.commit()

    return {"ok": True}

@app.post("/solicitacoes/{solicitacao_id}/aprovar")
def aprovar_solicitacao(
    solicitacao_id: int,
    data: SolicitacaoAcaoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    observacao_analise = (data.observacao or "").strip() or None

    expirar_solicitacoes_vencidas()

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM solicitacoes WHERE id=%s LIMIT 1", (solicitacao_id,))
        sol = cur.fetchone()

        if not sol:
            raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
        if sol["status"] != "SOLICITADA":
            raise HTTPException(status_code=400, detail="Essa solicitação não está mais pendente.")

        cur.execute(
            """
            SELECT 1
            FROM movimentos
            WHERE status='ABERTO'
              AND (
                    jardineiro_id=%s
                    OR LOWER(BTRIM(jardineiro_nome))=LOWER(BTRIM(%s))
              )
            LIMIT 1
            """,
            (int(sol["jardineiro_id"]), sol["jardineiro_nome"]),
        )
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="Esse jardineiro já possui movimento aberto.")

        cur.execute(
            """
            SELECT ferramenta_id, qtd_solicitada
            FROM solicitacoes_itens
            WHERE solicitacao_id=%s
            """,
            (solicitacao_id,),
        )
        itens = cur.fetchall() or []

    if not itens:
        raise HTTPException(status_code=400, detail="Solicitação sem itens.")

    for it in itens:
        fid = int(it["ferramenta_id"])
        qtd = int(it["qtd_solicitada"] or 0)
        disponivel = calcular_qtd_disponivel_total(fid, ignorar_solicitacao_id=solicitacao_id)
        if qtd > disponivel:
            ferr = obter_ferramenta_por_id(fid)
            nome = ferr["nome"] if ferr else f"ID {fid}"
            raise HTTPException(
                status_code=400,
                detail=f"Não há estoque suficiente para aprovar '{nome}'. Disponível agora: {disponivel}."
            )

    with get_conn() as conn:
        cur2 = conn.cursor(cursor_factory=RealDictCursor)

        cur2.execute(
            "SELECT * FROM solicitacoes WHERE id=%s LIMIT 1 FOR UPDATE",
            (solicitacao_id,),
        )
        sol = cur2.fetchone()
        if not sol:
            raise HTTPException(status_code=404, detail="Solicitacao nao encontrada.")
        if sol["status"] != "SOLICITADA":
            raise HTTPException(status_code=400, detail="Essa solicitacao nao esta mais pendente.")

        cur2.execute(
            """
            SELECT id
            FROM usuarios
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (int(sol["jardineiro_id"]),),
        )

        cur2.execute(
            """
            SELECT 1
            FROM movimentos
            WHERE status='ABERTO'
              AND (
                    jardineiro_id=%s
                    OR LOWER(BTRIM(jardineiro_nome))=LOWER(BTRIM(%s))
              )
            LIMIT 1
            """,
            (int(sol["jardineiro_id"]), sol["jardineiro_nome"]),
        )
        if cur2.fetchone():
            raise HTTPException(status_code=400, detail="Esse jardineiro ja possui movimento aberto.")

        cur2.execute(
            """
            SELECT ferramenta_id, qtd_solicitada
            FROM solicitacoes_itens
            WHERE solicitacao_id=%s
            ORDER BY ferramenta_id
            """,
            (solicitacao_id,),
        )
        itens = cur2.fetchall() or []
        if not itens:
            raise HTTPException(status_code=400, detail="Solicitacao sem itens.")

        ferramentas_tx = _lock_ferramentas_por_id(
            cur2,
            [int(it["ferramenta_id"]) for it in itens],
        )
        for it in itens:
            fid = int(it["ferramenta_id"])
            qtd = int(it["qtd_solicitada"] or 0)
            ferr = ferramentas_tx[fid]
            disponivel = _calcular_qtd_disponivel_total_tx(
                cur2,
                ferr,
                ignorar_solicitacao_id=solicitacao_id,
            )
            if qtd > disponivel:
                nome = ferr["nome"] if ferr else f"ID {fid}"
                raise HTTPException(
                    status_code=400,
                    detail=f"Nao ha estoque suficiente para aprovar '{nome}'. Disponivel agora: {disponivel}."
                )

        cur2.execute(
            """
            INSERT INTO movimentos (
                jardineiro_nome, jardineiro_id, dt_coleta, status,
                supervisor_id, supervisor_nome, observacao, solicitacao_id
            )
            VALUES (%s, %s, NOW(), 'ABERTO', %s, %s, %s, %s)
            RETURNING id
            """,
            (
                sol["jardineiro_nome"],
                int(sol["jardineiro_id"]),
                user["id"],
                user["username"],
                None,
                solicitacao_id,
            ),
        )
        row = cur2.fetchone()
        movimento_id = int(row["id"])

        _registrar_evento_movimento_tx(
            cur2,
            movimento_id,
            "SOLICITACAO_APROVADA",
            user,
            f"Solicitacao #{solicitacao_id} aprovada para {sol['jardineiro_nome']}.",
        )
        _registrar_evento_movimento_tx(
            cur2,
            movimento_id,
            "ENTREGA_INICIADA",
            user,
            f"Movimento criado a partir da solicitacao #{solicitacao_id}.",
        )

        for it in itens:
            cur2.execute(
                """
                INSERT INTO movimentos_itens (
                    movimento_id, ferramenta_id, qtd_coletada,
                    qtd_transferida_entrada, qtd_entregue, qtd_transferida_saida,
                    status_item, destino_atual
                )
                VALUES (%s, %s, %s, 0, 0, 0, 'PENDENTE', %s)
                """,
                (
                    movimento_id,
                    int(it["ferramenta_id"]),
                    int(it["qtd_solicitada"] or 0),
                    (sol.get("local_obra") or "").strip() or None,
                ),
            )

        cur2.execute(
            """
            UPDATE solicitacoes
            SET status='CONVERTIDA',
                aprovado_por_id=%s,
                aprovado_por_nome=%s,
                dt_aprovacao=NOW(),
                movimento_id=%s,
                observacao = CASE
                    WHEN %s IS NULL THEN observacao
                    WHEN observacao IS NULL OR observacao = '' THEN %s
                    ELSE observacao || ' | ' || %s
                END
            WHERE id=%s
            """,
            (
                user["id"],
                user["username"],
                movimento_id,
                observacao_analise,
                observacao_analise,
                observacao_analise,
                solicitacao_id,
            ),
        )

        conn.commit()

    return {"ok": True, "movimento_id": movimento_id}

# =========================
# MOVIMENTOS (Coleta/Entrega)
# =========================
@app.post("/movimentos")
def criar_movimento(
    data: MovimentoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    jard = (data.jardineiro_nome or "").strip()
    if not jard:
        raise HTTPException(status_code=400, detail="Informe o nome do jardineiro.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # Serializa concorrentes pelo nome, cobrindo tambem o caso em que o
        # jardineiro nao tem usuario cadastrado (jardineiro_id fica NULL).
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            (f"movimento_aberto:{jard.lower()}",),
        )

        cur.execute(
            """
            SELECT id
            FROM usuarios
            WHERE LOWER(BTRIM(username))=LOWER(BTRIM(%s))
              AND role='JARDINEIRO'
            ORDER BY CASE WHEN username=%s THEN 0 ELSE 1 END, id
            LIMIT 1
            FOR UPDATE
            """,
            (jard, jard),
        )
        jardineiro_usuario = cur.fetchone()
        jardineiro_id = int(jardineiro_usuario["id"]) if jardineiro_usuario else None

        cur.execute(
            """
            SELECT 1
            FROM movimentos
            WHERE status='ABERTO'
              AND (
                    (%s IS NOT NULL AND jardineiro_id=%s)
                    OR LOWER(BTRIM(jardineiro_nome))=LOWER(BTRIM(%s))
              )
            LIMIT 1
            """,
            (jardineiro_id, jardineiro_id, jard),
        )
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="Já existe um movimento ABERTO para esse jardineiro.")

        cur2 = conn.cursor()
        try:
            cur2.execute(
                """
                INSERT INTO movimentos (
                    jardineiro_nome, jardineiro_id, dt_coleta, status,
                    supervisor_id, supervisor_nome
                )
                VALUES (%s, %s, NOW(), 'ABERTO', %s, %s)
                RETURNING id
                """,
                (jard, jardineiro_id, user["id"], user["username"]),
            )
        except psycopg2_errors.UniqueViolation:
            conn.rollback()
            raise HTTPException(status_code=400, detail="Já existe um movimento ABERTO para esse jardineiro.")

        row = cur2.fetchone()
        if not row:
            raise HTTPException(status_code=500, detail="Falha ao criar movimento (sem ID retornado).")
        movimento_id = int(row[0])
        _registrar_evento_movimento_tx(
            cur2,
            movimento_id,
            "PEDIDO_CRIADO",
            user,
            f"Pedido criado para {jard}.",
        )
        conn.commit()
        return {"id": movimento_id}

@app.get("/movimentos/abertos")
def listar_movimentos_abertos(
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, jardineiro_id, jardineiro_nome, dt_coleta, supervisor_nome
            FROM movimentos
            WHERE status='ABERTO'
            ORDER BY id DESC
            """
        )
        return cur.fetchall()

@app.post("/movimentos/{movimento_id}/reabrir-entrega")
def reabrir_entrega_movimento(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, status, jardineiro_nome, dt_coleta, supervisor_nome, solicitacao_id
            FROM movimentos
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id,),
        )
        mov = cur.fetchone()
        if not mov:
            raise HTTPException(status_code=404, detail="Movimento não encontrado.")

        status_atual = (mov.get("status") or "").upper()
        if status_atual not in ("ABERTO", "OK", "PENDENTE", "REGULARIZADO"):
            raise HTTPException(status_code=400, detail="Esse movimento não pode ser reaberto.")

        if status_atual != "ABERTO":
            cur.execute(
                """
                UPDATE movimentos
                SET status='ABERTO'
                WHERE id=%s
                """,
                (movimento_id,),
            )

        evento = _append_evento_movimento_tx(
            cur,
            movimento_id,
            "Entrega reaberta",
            user,
            tipo_evento="PEDIDO_REABERTO",
            detalhes=f"Pedido reaberto a partir do status {status_atual}.",
        )
        conn.commit()

    return {
        "ok": True,
        "id": int(movimento_id),
        "status": "ABERTO",
        "jardineiro_nome": mov.get("jardineiro_nome"),
        "dt_coleta": mov.get("dt_coleta"),
        "supervisor_nome": mov.get("supervisor_nome"),
        "solicitacao_id": mov.get("solicitacao_id"),
        "evento": evento,
    }


@app.post("/movimentos/{movimento_id}/eventos")
def registrar_evento_movimento(
    movimento_id: int,
    data: MovimentoEventoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id FROM movimentos WHERE id=%s LIMIT 1 FOR UPDATE",
            (movimento_id,),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Movimento não encontrado.")

        evento = _append_evento_movimento_tx(
            cur,
            movimento_id,
            data.evento,
            user,
            tipo_evento=data.tipo_evento,
            detalhes=data.detalhes,
            idempotency_key=(data.idempotency_key or "").strip() or None,
        )
        conn.commit()

    return {"ok": True, "evento": evento}


@app.get("/movimentos/{movimento_id}/eventos")
def listar_eventos_movimento(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_historico_access(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                me.id,
                me.movimento_id,
                me.tipo_evento,
                me.usuario_id,
                me.usuario_nome,
                me.usuario_role,
                me.criado_em,
                me.detalhes,
                me.ferramenta_evento_id,
                CASE
                    WHEN mfe.id IS NULL THEN NULL
                    ELSE json_build_object(
                        'id', mfe.id,
                        'idempotency_key', mfe.idempotency_key,
                        'movimento_origem_id', mfe.movimento_origem_id,
                        'movimento_destino_id', mfe.movimento_destino_id,
                        'ferramenta_id', mfe.ferramenta_id,
                        'ferramenta_nome', mfe.ferramenta_nome,
                        'tipo_evento', mfe.tipo_evento,
                        'tipo_movimentacao', mfe.tipo_movimentacao,
                        'quantidade', mfe.quantidade,
                        'responsavel_anterior_id', mfe.responsavel_anterior_id,
                        'responsavel_anterior_nome', mfe.responsavel_anterior_nome,
                        'responsavel_novo_id', mfe.responsavel_novo_id,
                        'responsavel_novo_nome', mfe.responsavel_novo_nome,
                        'destino_anterior', mfe.destino_anterior,
                        'destino_novo', mfe.destino_novo,
                        'usuario_executor_id', mfe.usuario_executor_id,
                        'usuario_executor_nome', mfe.usuario_executor_nome,
                        'usuario_executor_role', mfe.usuario_executor_role,
                        'observacao', mfe.observacao,
                        'criado_em', mfe.criado_em
                    )
                END AS ferramenta_evento
            FROM movimentos_eventos me
            LEFT JOIN movimentos_ferramentas_eventos mfe
                   ON mfe.id=me.ferramenta_evento_id
            WHERE me.movimento_id=%s
            ORDER BY me.criado_em ASC, me.id ASC
            """,
            (movimento_id,),
        )
        return cur.fetchall()


# =========================
# HISTÓRICO
# =========================
@app.get("/movimentos/finalizados")
def listar_movimentos_finalizados(
    limit: int = 300,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_historico_access(user)

    limit = int(limit or 300)
    if limit <= 0:
        limit = 300

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                id,
                jardineiro_id,
                jardineiro_nome,
                dt_coleta,
                dt_entrega,
                status,
                observacao,
                supervisor_id,
                supervisor_nome
            FROM movimentos
            WHERE status IN ('OK','PENDENTE','REGULARIZADO')
            ORDER BY id DESC
            LIMIT %s
            """,
            (limit,),
        )
        return cur.fetchall()

@app.get("/movimentos/aberto/{movimento_id}")
def carregar_movimento_aberto(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT * FROM movimentos WHERE id=%s AND status='ABERTO' LIMIT 1",
            (movimento_id,),
        )
        mv = cur.fetchone()
        return mv  # pode ser None mesmo


@app.get("/movimentos/{movimento_id}/itens")
def listar_itens_movimento(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                mi.movimento_id,
                mi.ferramenta_id,
                mi.qtd_coletada,
                mi.qtd_transferida_entrada,
                mi.qtd_entregue,
                mi.qtd_transferida_saida,
                (
                    mi.qtd_coletada + COALESCE(mi.qtd_transferida_entrada, 0)
                    - mi.qtd_entregue - COALESCE(mi.qtd_transferida_saida, 0)
                ) AS qtd_vinculada,
                mi.status_item,
                mi.obs_item,
                mi.destino_atual,
                mi.regularizado_em,
                mi.regularizado_obs,
                f.nome AS ferramenta_nome,
                f.categoria AS ferramenta_categoria
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=%s
            ORDER BY f.nome
            """,
            (movimento_id,),
        )
        return cur.fetchall()


@app.post("/movimentos/{movimento_id}/itens/{ferramenta_id}/movimentar")
def movimentar_ferramenta_individual(
    movimento_id: int,
    ferramenta_id: int,
    data: MovimentarFerramentaIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)

    tipo = (data.tipo_movimentacao or "").strip().upper()
    tipos_validos = {
        "TRANSFERIR",
        "DEVOLVER_ESTOQUE",
        "ALTERAR_DESTINO",
        "ALTERAR_RESPONSAVEL_DESTINO",
    }
    if tipo not in tipos_validos:
        raise HTTPException(status_code=400, detail="Tipo de movimentacao invalido.")

    quantidade = int(data.quantidade or 0)
    if quantidade <= 0:
        raise HTTPException(status_code=400, detail="A quantidade deve ser maior que zero.")

    idempotency_key = (data.idempotency_key or "").strip()
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Informe a chave de idempotencia da movimentacao.")
    if len(idempotency_key) > 200:
        raise HTTPException(status_code=400, detail="Chave de idempotencia invalida.")

    observacao = (data.observacao or "").strip() or None
    destino_informado = (data.destino_novo or "").strip() or None
    novo_responsavel_nome_informado = (data.novo_responsavel_nome or "").strip() or None
    if tipo == "DEVOLVER_ESTOQUE" and not observacao:
        raise HTTPException(status_code=400, detail="A observacao e obrigatoria para devolver ao estoque.")
    if tipo in ("ALTERAR_DESTINO", "ALTERAR_RESPONSAVEL_DESTINO") and not destino_informado:
        raise HTTPException(status_code=400, detail="Informe o novo destino/local.")
    # ALTERAR_RESPONSAVEL_DESTINO so aceita responsavel cadastrado (nao ganhou campo de
    # nome livre no app - o tipo segue existindo aqui so por compatibilidade com quem
    # ja registrou movimentos assim). TRANSFERIR aceita id OU nome livre, mesmo
    # mecanismo ja usado na criacao manual de checklist (POST /movimentos).
    if tipo == "ALTERAR_RESPONSAVEL_DESTINO" and not data.novo_responsavel_id:
        raise HTTPException(status_code=400, detail="Informe o novo responsavel.")
    if tipo == "TRANSFERIR" and not data.novo_responsavel_id and not novo_responsavel_nome_informado:
        raise HTTPException(status_code=400, detail="Informe o novo responsavel.")
    if tipo not in ("TRANSFERIR", "ALTERAR_RESPONSAVEL_DESTINO") and (
        data.novo_responsavel_id is not None or novo_responsavel_nome_informado is not None
    ):
        raise HTTPException(status_code=400, detail="Novo responsavel nao se aplica a esse tipo de movimentacao.")
    if tipo == "DEVOLVER_ESTOQUE" and destino_informado is not None:
        raise HTTPException(status_code=400, detail="Destino/local nao se aplica a devolucao ao estoque.")

    def _validar_repeticao(evento_existente: dict):
        conflito = (
            int(evento_existente.get("movimento_origem_id") or 0) != int(movimento_id)
            or int(evento_existente.get("ferramenta_id") or 0) != int(ferramenta_id)
            or (evento_existente.get("tipo_movimentacao") or "").upper() != tipo
            or int(evento_existente.get("quantidade") or 0) != quantidade
            or int(evento_existente.get("usuario_executor_id") or 0) != int(user["id"])
            or ((evento_existente.get("observacao") or "").strip() or None) != observacao
        )
        if tipo in ("TRANSFERIR", "ALTERAR_RESPONSAVEL_DESTINO"):
            if data.novo_responsavel_id:
                conflito = conflito or (
                    int(evento_existente.get("responsavel_novo_id") or 0)
                    != int(data.novo_responsavel_id)
                )
            else:
                # Nome livre pode ter sido auto-vinculado a um id na 1a chamada; o que
                # importa pra repeticao e o nome que o cliente mandou continuar batendo.
                conflito = conflito or (
                    (evento_existente.get("responsavel_novo_nome") or "").strip().casefold()
                    != (novo_responsavel_nome_informado or "").casefold()
                )
        if destino_informado is not None:
            conflito = conflito or (
                _normalizar_destino_movimentacao(evento_existente.get("destino_novo"))
                != _normalizar_destino_movimentacao(destino_informado)
            )
        if conflito:
            raise HTTPException(
                status_code=409,
                detail="A chave de idempotencia ja foi usada com outro payload ou executor.",
            )
        return _resposta_evento_ferramenta(evento_existente, idempotente=True)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        evento_existente = _buscar_evento_ferramenta_por_idempotencia_tx(cur, idempotency_key)
        if evento_existente:
            return _validar_repeticao(evento_existente)

        # Serializa repeticoes mesmo quando chegam simultaneamente em duas requisicoes.
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (idempotency_key,))
        evento_existente = _buscar_evento_ferramenta_por_idempotencia_tx(cur, idempotency_key)
        if evento_existente:
            return _validar_repeticao(evento_existente)

        # Uma movimentacao por ferramenta de cada vez evita duplicacao de saldo.
        cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (73421, int(ferramenta_id)))

        cur.execute(
            """
            SELECT id, jardineiro_id, jardineiro_nome, status
            FROM movimentos
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id,),
        )
        movimento_origem = cur.fetchone()
        if not movimento_origem:
            raise HTTPException(status_code=404, detail="Movimento de origem nao encontrado.")
        if (movimento_origem.get("status") or "").upper() not in ("ABERTO", "PENDENTE"):
            raise HTTPException(
                status_code=400,
                detail="Somente movimentos abertos ou pendentes podem movimentar ferramenta.",
            )

        cur.execute(
            """
            SELECT id, nome, ativo
            FROM ferramentas
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (ferramenta_id,),
        )
        ferramenta = cur.fetchone()
        if not ferramenta:
            raise HTTPException(status_code=404, detail="Ferramenta nao encontrada.")

        cur.execute(
            """
            SELECT id, qtd_coletada, qtd_transferida_entrada, qtd_entregue,
                   qtd_transferida_saida, destino_atual
            FROM movimentos_itens
            WHERE movimento_id=%s AND ferramenta_id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id, ferramenta_id),
        )
        item_origem = cur.fetchone()
        if not item_origem:
            raise HTTPException(status_code=404, detail="Ferramenta nao vinculada ao movimento de origem.")

        saldo_origem = _saldo_vinculado_item(item_origem)
        if saldo_origem <= 0:
            raise HTTPException(status_code=400, detail="Essa ferramenta nao possui saldo vinculado na origem.")
        if quantidade > saldo_origem:
            raise HTTPException(
                status_code=400,
                detail=f"A quantidade nao pode superar o saldo atual ({saldo_origem}).",
            )

        responsavel_anterior_id = movimento_origem.get("jardineiro_id")
        responsavel_anterior_nome = (movimento_origem.get("jardineiro_nome") or "").strip()
        if responsavel_anterior_id is None and responsavel_anterior_nome:
            cur.execute(
                """
                SELECT id
                FROM usuarios
                WHERE LOWER(BTRIM(username))=LOWER(BTRIM(%s))
                  AND role IN ('SUPERVISOR', 'JARDINEIRO')
                  AND ativo=1
                ORDER BY CASE WHEN role='SUPERVISOR' THEN 0 ELSE 1 END, id
                LIMIT 2
                FOR UPDATE
                """,
                (responsavel_anterior_nome,),
            )
            usuarios_origem = cur.fetchall()
            if len(usuarios_origem) == 1:
                usuario_origem = usuarios_origem[0]
                responsavel_anterior_id = int(usuario_origem["id"])
                cur.execute(
                    "UPDATE movimentos SET jardineiro_id=%s WHERE id=%s AND jardineiro_id IS NULL",
                    (responsavel_anterior_id, movimento_id),
                )
        if responsavel_anterior_id is not None:
            responsavel_anterior_id = int(responsavel_anterior_id)

        novo_responsavel = None
        novo_responsavel_nome_livre = None
        if tipo in ("TRANSFERIR", "ALTERAR_RESPONSAVEL_DESTINO"):
            if data.novo_responsavel_id:
                cur.execute(
                    """
                    SELECT id, username, role, ativo
                    FROM usuarios
                    WHERE id=%s
                    LIMIT 1
                    FOR UPDATE
                    """,
                    (int(data.novo_responsavel_id),),
                )
                novo_responsavel = cur.fetchone()
                if not novo_responsavel:
                    raise HTTPException(status_code=404, detail="Novo responsavel nao encontrado.")
                if int(novo_responsavel.get("ativo") or 0) != 1:
                    raise HTTPException(status_code=400, detail="O novo responsavel esta inativo.")
                if (novo_responsavel.get("role") or "").upper() not in ("JARDINEIRO", "SUPERVISOR", "ADMIN"):
                    raise HTTPException(
                        status_code=400,
                        detail="O novo responsavel deve ser JARDINEIRO, SUPERVISOR ou ADMIN.",
                    )
                if responsavel_anterior_id is not None and int(novo_responsavel["id"]) == responsavel_anterior_id:
                    raise HTTPException(status_code=400, detail="O novo responsavel deve ser diferente do atual.")
            else:
                # Nome livre (sem cadastro) - mesmo mecanismo ja usado na criacao manual
                # de checklist (POST /movimentos, MovimentoIn.jardineiro_nome): tenta
                # casar por username; se achar exatamente um usuario ativo, vincula o id
                # automaticamente. Se nao achar, grava o nome digitado com id nulo.
                cur.execute(
                    """
                    SELECT id, username, role, ativo
                    FROM usuarios
                    WHERE LOWER(BTRIM(username))=LOWER(BTRIM(%s))
                      AND role IN ('JARDINEIRO', 'SUPERVISOR', 'ADMIN')
                      AND ativo=1
                    ORDER BY id
                    LIMIT 2
                    FOR UPDATE
                    """,
                    (novo_responsavel_nome_informado,),
                )
                candidatos_novo_responsavel = cur.fetchall()
                if len(candidatos_novo_responsavel) == 1:
                    novo_responsavel = candidatos_novo_responsavel[0]
                    if responsavel_anterior_id is not None and int(novo_responsavel["id"]) == responsavel_anterior_id:
                        raise HTTPException(status_code=400, detail="O novo responsavel deve ser diferente do atual.")
                else:
                    novo_responsavel_nome_livre = novo_responsavel_nome_informado

        destino_anterior = (item_origem.get("destino_atual") or "").strip() or None
        if tipo == "TRANSFERIR":
            destino_resultante = destino_informado or destino_anterior
        elif tipo in ("ALTERAR_DESTINO", "ALTERAR_RESPONSAVEL_DESTINO"):
            destino_resultante = destino_informado
            if _normalizar_destino_movimentacao(destino_resultante) == _normalizar_destino_movimentacao(destino_anterior):
                raise HTTPException(status_code=400, detail="O novo destino deve ser diferente do destino atual.")
        else:
            destino_resultante = None

        movimento_destino_id = None
        item_destino = None
        responsavel_novo_id = None
        responsavel_novo_nome = None

        if tipo == "DEVOLVER_ESTOQUE":
            cur.execute(
                """
                UPDATE movimentos_itens
                SET qtd_entregue=qtd_entregue+%s
                WHERE id=%s
                RETURNING qtd_coletada, qtd_transferida_entrada, qtd_entregue,
                          qtd_transferida_saida, destino_atual
                """,
                (quantidade, int(item_origem["id"])),
            )
            item_origem_atualizado = cur.fetchone()
            tipo_evento = "FERRAMENTA_DEVOLVIDA_PARCIAL"

        elif tipo == "ALTERAR_DESTINO" and quantidade == saldo_origem:
            cur.execute(
                """
                UPDATE movimentos_itens
                SET destino_atual=%s
                WHERE id=%s
                RETURNING qtd_coletada, qtd_transferida_entrada, qtd_entregue,
                          qtd_transferida_saida, destino_atual
                """,
                (destino_resultante, int(item_origem["id"])),
            )
            item_origem_atualizado = cur.fetchone()
            responsavel_novo_id = responsavel_anterior_id
            responsavel_novo_nome = responsavel_anterior_nome
            tipo_evento = "DESTINO_FERRAMENTA_ALTERADO"

        else:
            if tipo == "ALTERAR_DESTINO":
                responsavel_novo_id = responsavel_anterior_id
                responsavel_novo_nome = responsavel_anterior_nome
            elif novo_responsavel is not None:
                responsavel_novo_id = int(novo_responsavel["id"])
                responsavel_novo_nome = (novo_responsavel.get("username") or "").strip()
            else:
                responsavel_novo_id = None
                responsavel_novo_nome = novo_responsavel_nome_livre

            movimento_compativel = _buscar_movimento_compativel_tx(
                cur,
                responsavel_id=responsavel_novo_id,
                responsavel_nome=responsavel_novo_nome,
                ferramenta_id=ferramenta_id,
                destino=destino_resultante,
                excluir_movimento_id=movimento_id,
            )
            if movimento_compativel:
                movimento_destino_id = int(movimento_compativel["id"])
            else:
                movimento_destino_id = _criar_movimento_destino_tx(
                    cur,
                    responsavel_id=responsavel_novo_id,
                    responsavel_nome=responsavel_novo_nome,
                    user=user,
                )

            cur.execute(
                """
                UPDATE movimentos_itens
                SET qtd_transferida_saida=qtd_transferida_saida+%s
                WHERE id=%s
                RETURNING qtd_coletada, qtd_transferida_entrada, qtd_entregue,
                          qtd_transferida_saida, destino_atual
                """,
                (quantidade, int(item_origem["id"])),
            )
            item_origem_atualizado = cur.fetchone()
            item_destino = _adicionar_entrada_transferida_tx(
                cur,
                movimento_id=movimento_destino_id,
                ferramenta_id=ferramenta_id,
                quantidade=quantidade,
                destino=destino_resultante,
            )

            if tipo == "TRANSFERIR":
                tipo_evento = "FERRAMENTA_TRANSFERIDA"
            elif tipo == "ALTERAR_RESPONSAVEL_DESTINO":
                tipo_evento = "RESPONSAVEL_FERRAMENTA_ALTERADO"
            else:
                tipo_evento = "DESTINO_FERRAMENTA_ALTERADO"

        cur.execute(
            """
            INSERT INTO movimentos_ferramentas_eventos (
                idempotency_key, movimento_origem_id, movimento_destino_id,
                ferramenta_id, ferramenta_nome, tipo_evento, tipo_movimentacao,
                quantidade, responsavel_anterior_id, responsavel_anterior_nome,
                responsavel_novo_id, responsavel_novo_nome,
                destino_anterior, destino_novo,
                usuario_executor_id, usuario_executor_nome, usuario_executor_role, observacao
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s
            )
            RETURNING *
            """,
            (
                idempotency_key,
                movimento_id,
                movimento_destino_id,
                ferramenta_id,
                ferramenta["nome"],
                tipo_evento,
                tipo,
                quantidade,
                responsavel_anterior_id,
                responsavel_anterior_nome,
                responsavel_novo_id,
                responsavel_novo_nome,
                destino_anterior,
                destino_resultante,
                int(user["id"]),
                user["username"],
                user["role"],
                observacao,
            ),
        )
        evento_ferramenta = cur.fetchone()
        ferramenta_evento_id = int(evento_ferramenta["id"])

        if tipo == "DEVOLVER_ESTOQUE":
            detalhe_origem = (
                f"{quantidade} unidade(s) de {ferramenta['nome']} devolvida(s) ao estoque "
                f"por {responsavel_anterior_nome}. Observacao: {observacao}."
            )
        elif tipo == "ALTERAR_DESTINO":
            detalhe_origem = (
                f"Destino de {quantidade} unidade(s) de {ferramenta['nome']} alterado "
                f"de {destino_anterior or '-'} para {destino_resultante}."
            )
        else:
            detalhe_origem = (
                f"{quantidade} unidade(s) de {ferramenta['nome']} transferida(s) de "
                f"{responsavel_anterior_nome} para {responsavel_novo_nome}; "
                f"movimento de destino #{movimento_destino_id}; destino {destino_resultante or '-'} ."
            )
        if observacao and tipo != "DEVOLVER_ESTOQUE":
            detalhe_origem = f"{detalhe_origem} Observacao: {observacao}."

        _registrar_evento_movimento_tx(
            cur,
            movimento_id,
            tipo_evento,
            user,
            detalhe_origem,
            ferramenta_evento_id=ferramenta_evento_id,
        )

        if movimento_destino_id is not None and movimento_destino_id != movimento_id:
            if tipo in ("TRANSFERIR", "ALTERAR_RESPONSAVEL_DESTINO"):
                tipo_evento_destino = "FERRAMENTA_RECEBIDA_TRANSFERENCIA"
                detalhe_destino = (
                    f"{quantidade} unidade(s) de {ferramenta['nome']} recebida(s) por transferencia "
                    f"do movimento #{movimento_id}, anteriormente sob responsabilidade de "
                    f"{responsavel_anterior_nome}."
                )
            else:
                tipo_evento_destino = "DESTINO_FERRAMENTA_ALTERADO"
                detalhe_destino = (
                    f"{quantidade} unidade(s) de {ferramenta['nome']} recebida(s) do movimento "
                    f"#{movimento_id} no destino {destino_resultante}."
                )
            _registrar_evento_movimento_tx(
                cur,
                movimento_destino_id,
                tipo_evento_destino,
                user,
                detalhe_destino,
                ferramenta_evento_id=ferramenta_evento_id,
            )

        cur.execute(
            """
            SELECT COALESCE(SUM(GREATEST(
                qtd_coletada + COALESCE(qtd_transferida_entrada, 0)
                - qtd_entregue - COALESCE(qtd_transferida_saida, 0),
                0
            )), 0) AS saldo_total
            FROM movimentos_itens
            WHERE movimento_id=%s
            """,
            (movimento_id,),
        )
        saldo_total_origem = int((cur.fetchone() or {}).get("saldo_total") or 0)

        resposta = _resposta_evento_ferramenta(evento_ferramenta, idempotente=False)
        resposta.update(
            {
                "saldo_origem": _saldo_vinculado_item(item_origem_atualizado),
                "saldo_destino": _saldo_vinculado_item(item_destino) if item_destino else None,
                "origem_pode_finalizar": saldo_total_origem == 0,
            }
        )
        conn.commit()
        return resposta


@app.post("/movimentos/{movimento_id}/itens/{ferramenta_id}/coletado")
def definir_item_coletado(
    movimento_id: int,
    ferramenta_id: int,
    data: ItemColetadoIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    qtd = int(data.qtd or 0)
    if qtd < 0:
        qtd = 0

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("""
            SELECT id, status, jardineiro_nome
            FROM movimentos
            WHERE id=%s
            LIMIT 1
        """, (movimento_id,))
        mov = cur.fetchone()

        if not mov:
            raise HTTPException(status_code=404, detail="Movimento não encontrado.")
        if mov["status"] != "ABERTO":
            raise HTTPException(status_code=400, detail="Esse movimento não está mais aberto.")

        cur.execute("""
            SELECT qtd_coletada, qtd_transferida_entrada, qtd_entregue, qtd_transferida_saida
            FROM movimentos_itens
            WHERE movimento_id=%s AND ferramenta_id=%s
            LIMIT 1
        """, (movimento_id, ferramenta_id))
        item_atual = cur.fetchone()
        item_atual = item_atual or {}

    disponivel_global = calcular_qtd_disponivel(ferramenta_id, ignorar_movimento_id=movimento_id)
    entradas_transferidas = int(item_atual.get("qtd_transferida_entrada") or 0)
    baixas_registradas = (
        int(item_atual.get("qtd_entregue") or 0)
        + int(item_atual.get("qtd_transferida_saida") or 0)
    )
    minimo_real = max(0, baixas_registradas - entradas_transferidas)
    limite_real = max(minimo_real, disponivel_global + baixas_registradas - entradas_transferidas)

    if qtd < minimo_real:
        raise HTTPException(
            status_code=400,
            detail=(
                "A quantidade originalmente entregue nao pode ficar abaixo das devolucoes "
                f"e transferencias ja registradas ({minimo_real})."
            ),
        )

    if qtd > limite_real:
        ferr = obter_ferramenta_por_id(ferramenta_id)
        nome_ferr = ferr["nome"] if ferr else f"ID {ferramenta_id}"
        raise HTTPException(
            status_code=400,
            detail=f"Quantidade indisponível para '{nome_ferr}'. Disponível agora: {limite_real}."
        )

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            """
            SELECT id, status, jardineiro_nome
            FROM movimentos
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id,),
        )
        mov = cur.fetchone()
        if not mov:
            raise HTTPException(status_code=404, detail="Movimento nao encontrado.")
        if mov["status"] != "ABERTO":
            raise HTTPException(status_code=400, detail="Esse movimento nao esta mais aberto.")

        ferramentas_tx = _lock_ferramentas_por_id(cur, [ferramenta_id])

        cur.execute(
            """
            SELECT qtd_coletada, qtd_transferida_entrada, qtd_entregue, qtd_transferida_saida
            FROM movimentos_itens
            WHERE movimento_id=%s AND ferramenta_id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id, ferramenta_id),
        )
        item_atual = cur.fetchone()
        item_atual = item_atual or {}

        ferr = ferramentas_tx[int(ferramenta_id)]
        disponivel_global = _calcular_qtd_disponivel_total_tx(
            cur,
            ferr,
            ignorar_movimento_id=movimento_id,
        )
        entradas_transferidas = int(item_atual.get("qtd_transferida_entrada") or 0)
        baixas_registradas = (
            int(item_atual.get("qtd_entregue") or 0)
            + int(item_atual.get("qtd_transferida_saida") or 0)
        )
        minimo_real = max(0, baixas_registradas - entradas_transferidas)
        limite_real = max(minimo_real, disponivel_global + baixas_registradas - entradas_transferidas)

        if qtd < minimo_real:
            raise HTTPException(
                status_code=400,
                detail=(
                    "A quantidade originalmente entregue nao pode ficar abaixo das devolucoes "
                    f"e transferencias ja registradas ({minimo_real})."
                ),
            )

        if qtd > limite_real:
            nome_ferr = ferr["nome"] if ferr else f"ID {ferramenta_id}"
            raise HTTPException(
                status_code=400,
                detail=f"Quantidade indisponivel para '{nome_ferr}'. Disponivel agora: {limite_real}."
            )

        cur.execute(
            """
            INSERT INTO movimentos_itens (movimento_id, ferramenta_id, qtd_coletada, qtd_entregue, status_item)
            VALUES (%s, %s, %s, 0, 'PENDENTE')
            ON CONFLICT (movimento_id, ferramenta_id)
            DO UPDATE SET qtd_coletada=EXCLUDED.qtd_coletada
            """,
            (movimento_id, ferramenta_id, qtd),
        )
        quantidade_anterior = int(item_atual.get("qtd_coletada") or 0)
        if not item_atual or quantidade_anterior != qtd:
            tipo_evento = "ITEM_ADICIONADO" if not item_atual else "QUANTIDADE_ITEM_ALTERADA"
            _registrar_evento_movimento_tx(
                cur,
                movimento_id,
                tipo_evento,
                user,
                (
                    f"Ferramenta {ferr['nome']} (#{ferramenta_id}): quantidade alterada "
                    f"de {quantidade_anterior} para {qtd}."
                ),
            )
        conn.commit()

    return {"ok": True, "disponivel_restante": max(0, limite_real - qtd)}


@app.delete("/movimentos/{movimento_id}/itens/{ferramenta_id}")
def remover_item_movimento(
    movimento_id: int,
    ferramenta_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT mi.qtd_coletada, mi.qtd_entregue, mi.qtd_transferida_entrada,
                   mi.qtd_transferida_saida, f.nome AS ferramenta_nome
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id=mi.ferramenta_id
            WHERE mi.movimento_id=%s AND mi.ferramenta_id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id, ferramenta_id),
        )
        item = cur.fetchone()
        if not item:
            return {"ok": True}

        cur.execute(
            """
            SELECT 1
            FROM movimentos_ferramentas_eventos
            WHERE ferramenta_id=%s
              AND (movimento_origem_id=%s OR movimento_destino_id=%s)
            LIMIT 1
            """,
            (ferramenta_id, movimento_id, movimento_id),
        )
        tem_evento_estruturado = bool(cur.fetchone())
        tem_baixa_auditada = any(
            int(item.get(campo) or 0) > 0
            for campo in ("qtd_entregue", "qtd_transferida_entrada", "qtd_transferida_saida")
        )
        if tem_baixa_auditada or tem_evento_estruturado:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Este item possui devolucao, transferencia ou historico estruturado e nao pode ser apagado. "
                    "Ajuste apenas o saldo ainda vinculado."
                ),
            )

        cur.execute(
            "DELETE FROM movimentos_itens WHERE movimento_id=%s AND ferramenta_id=%s",
            (movimento_id, ferramenta_id),
        )
        _registrar_evento_movimento_tx(
            cur,
            movimento_id,
            "ITEM_REMOVIDO",
            user,
            (
                f"Ferramenta {item.get('ferramenta_nome') or ferramenta_id} (#{ferramenta_id}) "
                f"removida; quantidade anterior {int(item.get('qtd_coletada') or 0)}."
            ),
        )
        conn.commit()
    return {"ok": True}


@app.get("/movimentos/{movimento_id}/itens_coletados")
def listar_itens_coletados(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                mi.movimento_id,
                mi.ferramenta_id,
                mi.qtd_coletada,
                mi.qtd_transferida_entrada,
                mi.qtd_entregue,
                mi.qtd_transferida_saida,
                (
                    mi.qtd_coletada + COALESCE(mi.qtd_transferida_entrada, 0)
                    - mi.qtd_entregue - COALESCE(mi.qtd_transferida_saida, 0)
                ) AS qtd_vinculada,
                mi.status_item,
                mi.obs_item,
                mi.destino_atual,
                mi.regularizado_em,
                f.nome AS ferramenta_nome,
                f.categoria AS ferramenta_categoria
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=%s
              AND (mi.qtd_coletada + COALESCE(mi.qtd_transferida_entrada, 0)) > 0
            ORDER BY f.nome
            """,
            (movimento_id,),
        )
        return cur.fetchall()


@app.post("/movimentos/{movimento_id}/entregas")
def salvar_entregas_do_movimento(
    movimento_id: int,
    data: EntregasIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    entregas = data.entregas or {}

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("SELECT id, status FROM movimentos WHERE id=%s LIMIT 1 FOR UPDATE", (movimento_id,))
        mov = cur.fetchone()
        if not mov:
            raise HTTPException(status_code=404, detail="Movimento não encontrado.")
        if mov["status"] != "ABERTO":
            raise HTTPException(status_code=400, detail="Esse movimento não está aberto.")

        for fid, qtd in entregas.items():
            q = int(qtd or 0)
            if q < 0:
                q = 0

            cur.execute("""
                SELECT mi.qtd_coletada, mi.qtd_transferida_entrada, mi.qtd_entregue,
                       mi.qtd_transferida_saida, f.nome AS ferramenta_nome
                FROM movimentos_itens mi
                JOIN ferramentas f ON f.id=mi.ferramenta_id
                WHERE mi.movimento_id=%s AND mi.ferramenta_id=%s
                LIMIT 1
                FOR UPDATE
            """, (movimento_id, int(fid)))
            row = cur.fetchone()

            if not row:
                raise HTTPException(status_code=404, detail=f"Item da ferramenta {fid} não encontrado no movimento.")

            total_recebido = (
                int(row.get("qtd_coletada") or 0)
                + int(row.get("qtd_transferida_entrada") or 0)
            )
            qtd_transferida_saida = int(row.get("qtd_transferida_saida") or 0)
            maximo_devolvivel = total_recebido - qtd_transferida_saida
            if q > maximo_devolvivel:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"A coleta/devolucao da ferramenta {fid} nao pode exceder o saldo "
                        f"nao transferido ({maximo_devolvivel})."
                    ),
                )

            cur.execute(
                """
                SELECT COALESCE(SUM(quantidade), 0) AS devolucao_auditada
                FROM movimentos_ferramentas_eventos
                WHERE movimento_origem_id=%s
                  AND ferramenta_id=%s
                  AND tipo_movimentacao='DEVOLVER_ESTOQUE'
                  AND tipo_evento='FERRAMENTA_DEVOLVIDA_PARCIAL'
                """,
                (movimento_id, int(fid)),
            )
            piso_auditado = int((cur.fetchone() or {}).get("devolucao_auditada") or 0)
            if q < piso_auditado:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "A quantidade devolvida nao pode ficar abaixo das devolucoes individuais "
                        f"ja auditadas ({piso_auditado})."
                    ),
                )

            cur.execute("""
                UPDATE movimentos_itens
                SET qtd_entregue=%s
                WHERE movimento_id=%s AND ferramenta_id=%s
                """,
                (q, movimento_id, int(fid)),
            )
            quantidade_anterior = int(row.get("qtd_entregue") or 0)
            if quantidade_anterior != q:
                _registrar_evento_movimento_tx(
                    cur,
                    movimento_id,
                    "QUANTIDADE_ITEM_ALTERADA",
                    user,
                    (
                        f"Devolucao de {row.get('ferramenta_nome') or fid} (#{fid}) alterada "
                        f"de {quantidade_anterior} para {q}."
                    ),
                )

        _registrar_evento_movimento_tx(
            cur,
            movimento_id,
            "COLETA_INICIADA",
            user,
            "Coleta/devolucao iniciada ou salva.",
            somente_se_nao_existir=True,
        )
        conn.commit()

    return {"ok": True}


@app.post("/movimentos/{movimento_id}/finalizar")
def finalizar_movimento(
    movimento_id: int,
    data: FinalizarIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin_or_supervisor(user)
    observacao = (data.observacao or "").strip() or None
    justificativa_falta = (data.justificativa_falta or "").strip() or None

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("""
            SELECT id, jardineiro_nome, status
            FROM movimentos
            WHERE id=%s
            LIMIT 1
        """, (movimento_id,))
        mov = cur.fetchone()

        if not mov:
            raise HTTPException(status_code=404, detail="Movimento não encontrado.")
        if mov["status"] != "ABERTO":
            raise HTTPException(status_code=400, detail="Esse movimento não está aberto.")

        cur.execute(
            """
            SELECT mi.ferramenta_id, mi.qtd_coletada, mi.qtd_transferida_entrada,
                   mi.qtd_entregue, mi.qtd_transferida_saida, mi.destino_atual,
                   f.nome AS ferramenta_nome
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=%s
            """,
            (movimento_id,),
        )
        itens = cur.fetchall() or []

    faltando = []
    for it in itens:
        if _saldo_vinculado_item(it) > 0:
            faltando.append(it)

    if faltando and not justificativa_falta:
        raise HTTPException(
            status_code=400,
            detail="Quando houver ferramenta faltando, a justificativa é obrigatória."
        )

    status = "OK" if len(faltando) == 0 else "PENDENTE"

    with get_conn() as conn:
        cur2 = conn.cursor(cursor_factory=RealDictCursor)
        cur2.execute(
            """
            SELECT id, jardineiro_nome, status
            FROM movimentos
            WHERE id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id,),
        )
        mov = cur2.fetchone()

        if not mov:
            raise HTTPException(status_code=404, detail="Movimento nao encontrado.")
        if mov["status"] != "ABERTO":
            raise HTTPException(status_code=400, detail="Esse movimento nao esta aberto.")

        cur2.execute(
            """
            SELECT mi.ferramenta_id, mi.qtd_coletada, mi.qtd_transferida_entrada,
                   mi.qtd_entregue, mi.qtd_transferida_saida, mi.destino_atual,
                   f.nome AS ferramenta_nome
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=%s
            """,
            (movimento_id,),
        )
        itens = cur2.fetchall() or []

        faltando = []
        for it in itens:
            if _saldo_vinculado_item(it) > 0:
                faltando.append(it)

        if faltando and not justificativa_falta:
            raise HTTPException(
                status_code=400,
                detail="Quando houver ferramenta faltando, a justificativa e obrigatoria."
            )

        status = "OK" if len(faltando) == 0 else "PENDENTE"

        cur2.execute(
            """
            UPDATE movimentos
            SET dt_entrega=NOW(),
                status=%s,
                observacao = CASE
                    WHEN %s IS NULL THEN observacao
                    WHEN observacao IS NULL OR observacao = '' THEN %s
                    ELSE observacao || ' | ' || %s
                END,
                justificativa_falta=%s
            WHERE id=%s
            """,
            (status, observacao, observacao, observacao, justificativa_falta, movimento_id),
        )
        _registrar_evento_movimento_tx(
            cur2,
            movimento_id,
            "COLETA_FINALIZADA",
            user,
            f"Coleta/devolucao finalizada com status {status}.",
        )
        conn.commit()

    if faltando:
        nomes = ", ".join(
            [f"{it['ferramenta_nome']} ({_saldo_vinculado_item(it)})" for it in faltando]
        )
        criar_alerta_admin(
            tipo="FALTA_DEVOLUCAO",
            movimento_id=movimento_id,
            jardineiro_nome=mov["jardineiro_nome"],
            mensagem=f"Jardineiro {mov['jardineiro_nome']} finalizou com pendência: {nomes}. Justificativa: {justificativa_falta}"
        )

    return {
        "status": status,
        "faltando": faltando,
        "justificativa_falta": justificativa_falta
    }


@app.get("/movimentos/{movimento_id}/detalhado")
def listar_itens_movimento_detalhado(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_historico_access(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                mi.movimento_id,
                mi.ferramenta_id,
                mi.qtd_coletada,
                mi.qtd_transferida_entrada,
                mi.qtd_entregue,
                mi.qtd_transferida_saida,
                (
                    mi.qtd_coletada + COALESCE(mi.qtd_transferida_entrada, 0)
                    - mi.qtd_entregue - COALESCE(mi.qtd_transferida_saida, 0)
                ) AS qtd_vinculada,
                mi.status_item,
                mi.obs_item,
                mi.destino_atual,
                mi.regularizado_em,
                mi.regularizado_obs,
                f.nome AS ferramenta_nome,
                f.categoria AS ferramenta_categoria
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=%s
            ORDER BY f.nome
            """,
            (movimento_id,),
        )
        itens = cur.fetchall() or []

    # status_calc (igual seu app.py usa)
    for it in itens:
        saldo = _saldo_vinculado_item(it)
        reg = it.get("regularizado_em")

        if saldo > 0:
            it["status_calc"] = "FALTANDO"
        elif saldo < 0:
            it["status_calc"] = "SOBRA"
        else:
            it["status_calc"] = "REGULARIZADO" if reg else "OK"

    return itens


@app.post("/movimentos/{movimento_id}/itens/{ferramenta_id}/regularizar")
def regularizar_item(
    movimento_id: int,
    ferramenta_id: int,
    data: RegularizarIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    qtd_entregue = data.qtd_entregue
    observacao = (data.observacao or "").strip() or None

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT qtd_coletada, qtd_transferida_entrada, qtd_entregue, qtd_transferida_saida
            FROM movimentos_itens
            WHERE movimento_id=%s AND ferramenta_id=%s
            LIMIT 1
            FOR UPDATE
            """,
            (movimento_id, ferramenta_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Item não encontrado para regularizar.")

        maximo_devolvivel = (
            int(row.get("qtd_coletada") or 0)
            + int(row.get("qtd_transferida_entrada") or 0)
            - int(row.get("qtd_transferida_saida") or 0)
        )

        if qtd_entregue is None:
            qtd_entregue = maximo_devolvivel

        qtd_entregue = int(qtd_entregue)
        if qtd_entregue < 0:
            qtd_entregue = 0
        if qtd_entregue > maximo_devolvivel:
            qtd_entregue = maximo_devolvivel

        cur.execute(
            """
            SELECT COALESCE(SUM(quantidade), 0) AS devolucao_auditada
            FROM movimentos_ferramentas_eventos
            WHERE movimento_origem_id=%s
              AND ferramenta_id=%s
              AND tipo_movimentacao='DEVOLVER_ESTOQUE'
              AND tipo_evento='FERRAMENTA_DEVOLVIDA_PARCIAL'
            """,
            (movimento_id, ferramenta_id),
        )
        piso_auditado = int((cur.fetchone() or {}).get("devolucao_auditada") or 0)
        if qtd_entregue < piso_auditado:
            raise HTTPException(
                status_code=409,
                detail=f"A regularizacao nao pode desfazer devolucoes auditadas ({piso_auditado}).",
            )

        cur2 = conn.cursor()
        cur2.execute(
            """
            UPDATE movimentos_itens
            SET qtd_entregue=%s,
                status_item='REGULARIZADO',
                regularizado_em=NOW(),
                regularizado_obs=%s
            WHERE movimento_id=%s AND ferramenta_id=%s
            """,
            (qtd_entregue, observacao, movimento_id, ferramenta_id),
        )
        detalhe_regularizacao = (
            f"Ferramenta {ferramenta_id} regularizada. Quantidade devolvida: {qtd_entregue}."
        )
        if observacao:
            detalhe_regularizacao = f"{detalhe_regularizacao} Motivo: {observacao}."
        _registrar_evento_movimento_tx(
            cur2,
            movimento_id,
            "REGULARIZACAO_ITEM",
            user,
            detalhe_regularizacao,
        )
        conn.commit()

    return {"ok": True}


@app.post("/movimentos/{movimento_id}/recalcular")
def recalcular_status_movimento(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    # Mesmo padrão de permissão da transferência (movimentar_ferramenta_individual):
    # quem pode transferir também pode disparar o recálculo consequente dessa ação.
    require_admin_or_supervisor(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT qtd_coletada, qtd_transferida_entrada, qtd_entregue,
                   qtd_transferida_saida, regularizado_em
            FROM movimentos_itens
            WHERE movimento_id=%s
            """,
            (movimento_id,),
        )
        itens = cur.fetchall() or []

    # só itens que saíram
    itens = [
        it for it in itens
        if (
            int(it.get("qtd_coletada") or 0)
            + int(it.get("qtd_transferida_entrada") or 0)
        ) > 0
    ]

    if not itens:
        novo_status = "OK"
    else:
        tem_faltando = any(_saldo_vinculado_item(it) > 0 for it in itens)
        tem_regularizado = any(it.get("regularizado_em") is not None for it in itens)

        if tem_faltando:
            novo_status = "PENDENTE"
        else:
            novo_status = "REGULARIZADO" if tem_regularizado else "OK"

    with get_conn() as conn:
        cur2 = conn.cursor(cursor_factory=RealDictCursor)
        cur2.execute(
            "SELECT id, status FROM movimentos WHERE id=%s LIMIT 1 FOR UPDATE",
            (movimento_id,),
        )
        movimento = cur2.fetchone()
        if not movimento:
            raise HTTPException(status_code=404, detail="Movimento nao encontrado.")
        status_anterior = (movimento.get("status") or "").upper()
        cur2.execute("UPDATE movimentos SET status=%s WHERE id=%s", (novo_status, movimento_id))
        if status_anterior != novo_status:
            _registrar_evento_movimento_tx(
                cur2,
                movimento_id,
                "STATUS_RECALCULADO",
                user,
                f"Status recalculado de {status_anterior or '-'} para {novo_status}.",
            )
        conn.commit()

    return {"status": novo_status}

@app.get("/alertas")
def listar_alertas_admin(
    somente_nao_lidos: bool = True,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if somente_nao_lidos:
            cur.execute("""
                SELECT *
                FROM alertas_admin
                WHERE lido=0
                ORDER BY id DESC
            """)
        else:
            cur.execute("""
                SELECT *
                FROM alertas_admin
                ORDER BY id DESC
            """)
        return cur.fetchall()


@app.post("/alertas/{alerta_id}/ler")
def marcar_alerta_como_lido(
    alerta_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE alertas_admin SET lido=1 WHERE id=%s", (alerta_id,))
        conn.commit()

    return {"ok": True}
