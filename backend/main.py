# backend/main.py
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional, Dict, Any, List

from psycopg2.extras import RealDictCursor

from database import get_conn
from db import init_db
from auth import hash_senha

app = FastAPI(title="Jardim Checklist API", version="1.0.0")
CONFIG_KEY_SUPERVISOR_HISTORICO = "supervisor_pode_ver_historico"

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    # isso garante que você veja o erro no client (curl/flet)
    return JSONResponse(
        status_code=500,
        content={"detail": f"Erro interno: {type(exc).__name__}: {exc}"},
    )
# =========================
# Helpers de auth
# =========================
def require_user(x_user_id: int | None, x_role: str | None) -> dict:
    if not x_user_id or not x_role:
        raise HTTPException(status_code=401, detail="Não autenticado (faltou header).")
    return {"id": int(x_user_id), "role": str(x_role).upper()}


def require_admin(user: dict):
    if user.get("role") != "ADMIN":
        raise HTTPException(status_code=403, detail="Acesso restrito ao ADMIN.")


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
    if not get_app_config_bool(CONFIG_KEY_SUPERVISOR_HISTORICO, default=False):
        raise HTTPException(
            status_code=403,
            detail="O administrador desativou o historico para supervisores.",
        )


# =========================
# Startup
# =========================
@app.on_event("startup")
def startup():
    init_db()


@app.get("/")
def root():
    return {"status": "API ONLINE"}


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


class UsuarioIn(BaseModel):
    username: str
    senha: str
    role: str = "SUPERVISOR"


class UsuarioAtivoIn(BaseModel):
    ativo: int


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


class RegularizarIn(BaseModel):
    qtd_entregue: int | None = None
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


def calcular_qtd_em_aberto(ferramenta_id: int, ignorar_movimento_id: int | None = None) -> int:
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        if ignorar_movimento_id is None:
            cur.execute("""
                SELECT COALESCE(SUM(mi.qtd_coletada - mi.qtd_entregue), 0) AS em_aberto
                FROM movimentos_itens mi
                JOIN movimentos m ON m.id = mi.movimento_id
                WHERE mi.ferramenta_id=%s
                  AND m.status='ABERTO'
            """, (ferramenta_id,))
        else:
            cur.execute("""
                SELECT COALESCE(SUM(mi.qtd_coletada - mi.qtd_entregue), 0) AS em_aberto
                FROM movimentos_itens mi
                JOIN movimentos m ON m.id = mi.movimento_id
                WHERE mi.ferramenta_id=%s
                  AND m.status='ABERTO'
                  AND m.id <> %s
            """, (ferramenta_id, ignorar_movimento_id))

        row = cur.fetchone() or {}
        return int(row.get("em_aberto") or 0)


def calcular_qtd_disponivel(ferramenta_id: int, ignorar_movimento_id: int | None = None) -> int:
    ferr = obter_ferramenta_por_id(ferramenta_id)
    if not ferr:
        raise HTTPException(status_code=404, detail="Ferramenta não encontrada.")

    total = int(ferr.get("quantidade_total") or 0)
    em_aberto = calcular_qtd_em_aberto(ferramenta_id, ignorar_movimento_id=ignorar_movimento_id)
    disponivel = total - em_aberto
    return max(0, disponivel)


def criar_alerta_admin(tipo: str, movimento_id: int, jardineiro_nome: str, mensagem: str):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO alertas_admin (tipo, movimento_id, jardineiro_nome, mensagem, lido, criado_em)
            VALUES (%s, %s, %s, %s, 0, NOW())
        """, (tipo, movimento_id, jardineiro_nome, mensagem))
        conn.commit()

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

    return {"id": int(row["id"]), "username": row["username"], "role": row["role"]}


# =========================
# FERRAMENTAS
# =========================
@app.get("/ferramentas")
def get_ferramentas(ativas_only: bool = True):
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if ativas_only:
            cur.execute(
                "SELECT id, nome, categoria, ativo, quantidade_total FROM ferramentas WHERE ativo=1 ORDER BY nome"
            )
        else:
            cur.execute("SELECT id, nome, categoria, ativo, quantidade_total FROM ferramentas ORDER BY nome")
        return cur.fetchall()


@app.post("/ferramentas")
def post_ferramenta(
    data: FerramentaIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    nome = (data.nome or "").strip()
    categoria = (data.categoria or "").strip() if data.categoria else None
    quantidade_total = int(data.quantidade_total or 0)

    if not nome:
        raise HTTPException(status_code=400, detail="Nome é obrigatório.")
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
    if role not in ("ADMIN", "SUPERVISOR"):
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

    return {"ok": True}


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
# MOVIMENTOS (Coleta/Entrega)
# =========================
@app.post("/movimentos")
def criar_movimento(data: MovimentoIn):
    jard = (data.jardineiro_nome or "").strip()
    if not jard:
        raise HTTPException(status_code=400, detail="Informe o nome do jardineiro.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            "SELECT 1 FROM movimentos WHERE status='ABERTO' AND jardineiro_nome=%s LIMIT 1",
            (jard,),
        )
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="Já existe uma coleta ABERTA para esse jardineiro.")

        cur2 = conn.cursor()
        cur2.execute(
            """
            INSERT INTO movimentos (jardineiro_nome, dt_coleta, status, supervisor_id, supervisor_nome)
            VALUES (%s, NOW(), 'ABERTO', %s, %s)
            RETURNING id
            """,
            (jard, data.supervisor_id, data.supervisor_nome),
        )

        row = cur2.fetchone()
        if not row:
            raise HTTPException(status_code=500, detail="Falha ao criar movimento (sem ID retornado).")
        conn.commit()
        return {"id": int(row[0])}

@app.get("/movimentos/abertos")
def listar_movimentos_abertos():
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT id, jardineiro_nome, dt_coleta, supervisor_nome
            FROM movimentos
            WHERE status='ABERTO'
            ORDER BY id DESC
            """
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
def carregar_movimento_aberto(movimento_id: int):
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT * FROM movimentos WHERE id=%s AND status='ABERTO' LIMIT 1",
            (movimento_id,),
        )
        mv = cur.fetchone()
        return mv  # pode ser None mesmo


@app.get("/movimentos/{movimento_id}/itens")
def listar_itens_movimento(movimento_id: int):
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                mi.movimento_id,
                mi.ferramenta_id,
                mi.qtd_coletada,
                mi.qtd_entregue,
                mi.status_item,
                mi.obs_item,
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


@app.post("/movimentos/{movimento_id}/itens/{ferramenta_id}/coletado")
def definir_item_coletado(movimento_id: int, ferramenta_id: int, data: ItemColetadoIn):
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
            SELECT qtd_coletada
            FROM movimentos_itens
            WHERE movimento_id=%s AND ferramenta_id=%s
            LIMIT 1
        """, (movimento_id, ferramenta_id))
        item_atual = cur.fetchone()
        qtd_atual_nesse_movimento = int((item_atual or {}).get("qtd_coletada") or 0)

    disponivel_global = calcular_qtd_disponivel(ferramenta_id, ignorar_movimento_id=movimento_id)
    limite_real = disponivel_global + qtd_atual_nesse_movimento

    if qtd > limite_real:
        ferr = obter_ferramenta_por_id(ferramenta_id)
        nome_ferr = ferr["nome"] if ferr else f"ID {ferramenta_id}"
        raise HTTPException(
            status_code=400,
            detail=f"Quantidade indisponível para '{nome_ferr}'. Disponível agora: {limite_real}."
        )

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO movimentos_itens (movimento_id, ferramenta_id, qtd_coletada, qtd_entregue, status_item)
            VALUES (%s, %s, %s, 0, 'PENDENTE')
            ON CONFLICT (movimento_id, ferramenta_id)
            DO UPDATE SET qtd_coletada=EXCLUDED.qtd_coletada
            """,
            (movimento_id, ferramenta_id, qtd),
        )
        conn.commit()

    return {"ok": True, "disponivel_restante": max(0, limite_real - qtd)}


@app.delete("/movimentos/{movimento_id}/itens/{ferramenta_id}")
def remover_item_movimento(movimento_id: int, ferramenta_id: int):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM movimentos_itens WHERE movimento_id=%s AND ferramenta_id=%s",
            (movimento_id, ferramenta_id),
        )
        conn.commit()
    return {"ok": True}


@app.get("/movimentos/{movimento_id}/itens_coletados")
def listar_itens_coletados(movimento_id: int):
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT
                mi.movimento_id,
                mi.ferramenta_id,
                mi.qtd_coletada,
                mi.qtd_entregue,
                mi.status_item,
                mi.obs_item,
                mi.regularizado_em,
                f.nome AS ferramenta_nome,
                f.categoria AS ferramenta_categoria
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=%s AND mi.qtd_coletada > 0
            ORDER BY f.nome
            """,
            (movimento_id,),
        )
        return cur.fetchall()


@app.post("/movimentos/{movimento_id}/entregas")
def salvar_entregas_do_movimento(movimento_id: int, data: EntregasIn):
    entregas = data.entregas or {}

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("SELECT id, status FROM movimentos WHERE id=%s LIMIT 1", (movimento_id,))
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
                SELECT qtd_coletada
                FROM movimentos_itens
                WHERE movimento_id=%s AND ferramenta_id=%s
                LIMIT 1
            """, (movimento_id, int(fid)))
            row = cur.fetchone()

            if not row:
                raise HTTPException(status_code=404, detail=f"Item da ferramenta {fid} não encontrado no movimento.")

            qtd_coletada = int(row["qtd_coletada"] or 0)
            if q > qtd_coletada:
                raise HTTPException(
                    status_code=400,
                    detail=f"A coleta/devolução da ferramenta {fid} não pode exceder o que foi entregue/retirado ({qtd_coletada})."
                )

            cur.execute("""
                UPDATE movimentos_itens
                SET qtd_entregue=%s
                WHERE movimento_id=%s AND ferramenta_id=%s
                """,
                (q, movimento_id, int(fid)),
            )

        conn.commit()

    return {"ok": True}


@app.post("/movimentos/{movimento_id}/finalizar")
def finalizar_movimento(movimento_id: int, data: FinalizarIn):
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
            SELECT mi.ferramenta_id, mi.qtd_coletada, mi.qtd_entregue, f.nome AS ferramenta_nome
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=%s
            """,
            (movimento_id,),
        )
        itens = cur.fetchall() or []

    faltando = []
    for it in itens:
        qc = int(it["qtd_coletada"] or 0)
        qe = int(it["qtd_entregue"] or 0)
        if qe < qc:
            faltando.append(it)

    if faltando and not justificativa_falta:
        raise HTTPException(
            status_code=400,
            detail="Quando houver ferramenta faltando, a justificativa é obrigatória."
        )

    status = "OK" if len(faltando) == 0 else "PENDENTE"

    with get_conn() as conn:
        cur2 = conn.cursor()
        cur2.execute(
            """
            UPDATE movimentos
            SET dt_entrega=NOW(),
                status=%s,
                observacao=%s,
                justificativa_falta=%s
            WHERE id=%s
            """,
            (status, observacao, justificativa_falta, movimento_id),
        )
        conn.commit()

    if faltando:
        nomes = ", ".join(
            [f"{it['ferramenta_nome']} ({int(it['qtd_coletada']) - int(it['qtd_entregue'])})" for it in faltando]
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
                mi.qtd_entregue,
                mi.status_item,
                mi.obs_item,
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
        qc = int(it.get("qtd_coletada") or 0)
        qe = int(it.get("qtd_entregue") or 0)
        reg = it.get("regularizado_em")

        if qe < qc:
            it["status_calc"] = "FALTANDO"
        elif qe > qc:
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
            SELECT qtd_coletada
            FROM movimentos_itens
            WHERE movimento_id=%s AND ferramenta_id=%s
            LIMIT 1
            """,
            (movimento_id, ferramenta_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Item não encontrado para regularizar.")

        qc = int(row["qtd_coletada"] or 0)

        if qtd_entregue is None:
            qtd_entregue = qc

        qtd_entregue = int(qtd_entregue)
        if qtd_entregue < 0:
            qtd_entregue = 0
        if qtd_entregue > qc:
            qtd_entregue = qc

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
        conn.commit()

    return {"ok": True}


@app.post("/movimentos/{movimento_id}/recalcular")
def recalcular_status_movimento(
    movimento_id: int,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None),
):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            """
            SELECT qtd_coletada, qtd_entregue, regularizado_em
            FROM movimentos_itens
            WHERE movimento_id=%s
            """,
            (movimento_id,),
        )
        itens = cur.fetchall() or []

    # só itens que saíram
    itens = [it for it in itens if int(it.get("qtd_coletada") or 0) > 0]

    if not itens:
        novo_status = "OK"
    else:
        tem_faltando = any(int(it["qtd_entregue"] or 0) < int(it["qtd_coletada"] or 0) for it in itens)
        tem_regularizado = any(it.get("regularizado_em") is not None for it in itens)

        if tem_faltando:
            novo_status = "PENDENTE"
        else:
            novo_status = "REGULARIZADO" if tem_regularizado else "OK"

    with get_conn() as conn:
        cur2 = conn.cursor()
        cur2.execute("UPDATE movimentos SET status=%s WHERE id=%s", (novo_status, movimento_id))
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
