# backend/main.py
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel
from typing import Optional, Dict, Any, List

from psycopg2.extras import RealDictCursor

from database import get_conn
from db import init_db
from auth import hash_senha

app = FastAPI(title="Jardim Checklist API", version="1.0.0")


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


class UsuarioIn(BaseModel):
    username: str
    senha: str
    role: str = "SUPERVISOR"


class UsuarioAtivoIn(BaseModel):
    ativo: int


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


class RegularizarIn(BaseModel):
    qtd_entregue: int | None = None
    observacao: str | None = None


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
                "SELECT id, nome, categoria, ativo FROM ferramentas WHERE ativo=1 ORDER BY nome"
            )
        else:
            cur.execute("SELECT id, nome, categoria, ativo FROM ferramentas ORDER BY nome")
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
    if not nome:
        raise HTTPException(status_code=400, detail="Nome é obrigatório.")

    with get_conn() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO ferramentas (nome, categoria, ativo) VALUES (%s, %s, 1)",
                (nome, categoria),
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


# =========================
# MOVIMENTOS (Coleta/Entrega)
# =========================
@app.post("/movimentos")
def criar_movimento(data: MovimentoIn):
    jard = (data.jardineiro_nome or "").strip()
    if not jard:
        raise HTTPException(status_code=400, detail="Informe o nome do jardineiro.")

    try:
        with get_conn() as conn:
            # sempre usar RealDictCursor quando for ler dict
            cur = conn.cursor(cursor_factory=RealDictCursor)

            # não permitir dois abertos para o mesmo jardineiro
            cur.execute(
                "SELECT 1 FROM movimentos WHERE status='ABERTO' AND jardineiro_nome=%s LIMIT 1",
                (jard,),
            )
            if cur.fetchone():
                raise HTTPException(status_code=400, detail="Já existe uma coleta ABERTA para esse jardineiro.")

            # INSERT + RETURNING usando cursor normal (tuple)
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

            mid = int(row[0])
            conn.commit()
            return {"id": mid}

    except HTTPException:
        raise
    except Exception as ex:
        # Mostra o erro real no response (pra você ver no terminal/curl)
        raise HTTPException(status_code=500, detail=f"Erro ao criar movimento: {ex}")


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


@app.get("/movimentos/{movimento_id}")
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
        cur = conn.cursor()
        # UPSERT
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
    return {"ok": True}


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
        cur = conn.cursor()
        for fid, qtd in entregas.items():
            q = int(qtd or 0)
            if q < 0:
                q = 0
            cur.execute(
                """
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

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # pegar itens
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

    status = "OK" if len(faltando) == 0 else "PENDENTE"

    with get_conn() as conn:
        cur2 = conn.cursor()
        cur2.execute(
            """
            UPDATE movimentos
            SET dt_entrega=NOW(), status=%s, observacao=%s
            WHERE id=%s
            """,
            (status, observacao, movimento_id),
        )
        conn.commit()

    return {"status": status, "faltando": faltando}


# =========================
# HISTÓRICO
# =========================
@app.get("/movimentos/finalizados")
def listar_movimentos_finalizados(limit: int = 300):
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


@app.get("/movimentos/{movimento_id}/detalhado")
def listar_itens_movimento_detalhado(movimento_id: int):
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
def regularizar_item(movimento_id: int, ferramenta_id: int, data: RegularizarIn):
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
def recalcular_status_movimento(movimento_id: int):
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