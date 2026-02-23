# backend/db.py
import os
from contextlib import contextmanager
from datetime import datetime

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

@contextmanager
def get_conn():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL não definido. Crie backend/.env ou $env:DATABASE_URL no PowerShell.")
    conn = psycopg2.connect(DATABASE_URL)
    try:
        yield conn
    finally:
        conn.close()

def init_db():
    with get_conn() as conn:
        cur = conn.cursor()

        # ferramentas
        cur.execute("""
        CREATE TABLE IF NOT EXISTS ferramentas (
            id SERIAL PRIMARY KEY,
            nome TEXT NOT NULL UNIQUE,
            categoria TEXT,
            ativo INTEGER NOT NULL DEFAULT 1
        );
        """)

        # movimentos
        cur.execute("""
        CREATE TABLE IF NOT EXISTS movimentos (
            id SERIAL PRIMARY KEY,
            jardineiro_nome TEXT NOT NULL,
            dt_coleta TEXT NOT NULL,
            dt_entrega TEXT,
            status TEXT NOT NULL DEFAULT 'ABERTO',
            observacao TEXT,
            supervisor_id INTEGER,
            supervisor_nome TEXT
        );
        """)

        # usuarios
        cur.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id SERIAL PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            senha_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('ADMIN','SUPERVISOR')),
            ativo INTEGER NOT NULL DEFAULT 1,
            criado_em TEXT
        );
        """)

        # itens
        cur.execute("""
        CREATE TABLE IF NOT EXISTS movimentos_itens (
            id SERIAL PRIMARY KEY,
            movimento_id INTEGER NOT NULL,
            ferramenta_id INTEGER NOT NULL,
            qtd_coletada INTEGER NOT NULL DEFAULT 0,
            qtd_entregue INTEGER NOT NULL DEFAULT 0,
            status_item TEXT NOT NULL DEFAULT 'PENDENTE',
            obs_item TEXT,
            regularizado_em TEXT,
            regularizado_obs TEXT,
            UNIQUE(movimento_id, ferramenta_id),
            FOREIGN KEY (movimento_id) REFERENCES movimentos(id) ON DELETE CASCADE,
            FOREIGN KEY (ferramenta_id) REFERENCES ferramentas(id)
        );
        """)

        # admin padrão (se não existir)
        cur.execute("SELECT 1 FROM usuarios WHERE username=%s LIMIT 1", ("admin",))
        exists = cur.fetchone()

        if not exists:
            # senha_hash você já faz no main com hash_senha; aqui vamos criar admin "1234"
            # IMPORTANTE: você tem que usar o MESMO hash_senha do auth.py
            from auth import hash_senha
            cur.execute(
                "INSERT INTO usuarios (username, senha_hash, role, ativo, criado_em) VALUES (%s, %s, 'ADMIN', 1, %s)",
                ("admin", hash_senha("1234"), now_iso()),
            )

        conn.commit()