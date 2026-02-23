# backend/main.py
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from fastapi import Header
from database import get_conn
from db import init_db
from auth import hash_senha


app = FastAPI()

class LoginIn(BaseModel):
    username: str
    senha: str

@app.on_event("startup")
def startup():
    init_db()

@app.get("/")
def root():
    return {"status": "API ONLINE"}

from psycopg2.extras import RealDictCursor

@app.post("/login")
def login(data: LoginIn):
    username = (data.username or "").strip()
    senha = (data.senha or "").strip()

    if not username or not senha:
        raise HTTPException(status_code=400, detail="Usuário e senha são obrigatórios.")

    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT id, username, role, ativo, senha_hash
            FROM usuarios
            WHERE username = %s
            LIMIT 1
        """, (username,))
        row = cur.fetchone()

    if not row:
        raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")
    if int(row["ativo"]) != 1:
        raise HTTPException(status_code=403, detail="Usuário desativado.")
    if row["senha_hash"] != hash_senha(senha):
        raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")

    return {"id": int(row["id"]), "username": row["username"], "role": row["role"]}

class FerramentaIn(BaseModel):
    nome: str
    categoria: str | None = None

@app.get("/ferramentas")
def get_ferramentas(ativas_only: bool = True):
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if ativas_only:
            cur.execute("SELECT id, nome, categoria, ativo FROM ferramentas WHERE ativo=1 ORDER BY nome")
        else:
            cur.execute("SELECT id, nome, categoria, ativo FROM ferramentas ORDER BY nome")
        rows = cur.fetchall()
    return rows

@app.post("/ferramentas")
def post_ferramenta(
    data: FerramentaIn,
    x_user_id: int | None = Header(default=None),
    x_role: str | None = Header(default=None)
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
def ativar_ferr(fid: int, x_user_id: int | None = Header(default=None), x_role: str | None = Header(default=None)):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        conn.execute("UPDATE ferramentas SET ativo=1 WHERE id=?", (fid,))
        conn.commit()
    return {"ok": True}

@app.post("/ferramentas/{fid}/desativar")
def desativar_ferr(fid: int, x_user_id: int | None = Header(default=None), x_role: str | None = Header(default=None)):
    user = require_user(x_user_id, x_role)
    require_admin(user)

    with get_conn() as conn:
        conn.execute("UPDATE ferramentas SET ativo=0 WHERE id=?", (fid,))
        conn.commit()
    return {"ok": True}

def require_user(x_user_id: int | None = Header(default=None), x_role: str | None = Header(default=None)):
    if not x_user_id or not x_role:
        raise HTTPException(status_code=401, detail="Não autenticado (faltou header).")
    return {"id": int(x_user_id), "role": x_role}

def require_admin(user: dict):
    if user.get("role") != "ADMIN":
        raise HTTPException(status_code=403, detail="Acesso restrito ao ADMIN.")