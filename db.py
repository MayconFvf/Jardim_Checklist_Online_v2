# db.py
import sqlite3
from pathlib import Path
from datetime import datetime
import hashlib

DB_PATH = Path("app.db")


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hash_senha(senha: str) -> str:
    # hash simples (ok pro MVP). Depois podemos trocar por bcrypt.
    senha = (senha or "").strip()
    return hashlib.sha256(senha.encode("utf-8")).hexdigest()


def get_conn():
    # garante pasta do db (se DB_PATH tiver pasta)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    # timeout evita lock rápido em algumas máquinas
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row

    # importante p/ foreign keys funcionarem no SQLite
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def ensure_column(conn: sqlite3.Connection, table: str, col: str, coldef: str):
    """
    Migração safe: adiciona uma coluna se ainda não existir.
    """
    cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table});").fetchall()]
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coldef};")


def init_db():
    with get_conn() as conn:
        # =========================
        # Tabelas
        # =========================

        # Ferramentas
        conn.execute("""
        CREATE TABLE IF NOT EXISTS ferramentas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL UNIQUE,
            categoria TEXT,
            ativo INTEGER NOT NULL DEFAULT 1
        );
        """)

        # Movimentos (check-out / check-in)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS movimentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            jardineiro_nome TEXT NOT NULL,
            dt_coleta TEXT NOT NULL,
            dt_entrega TEXT,
            status TEXT NOT NULL DEFAULT 'ABERTO',
            observacao TEXT
        );
        """)

        # ✅ MIGRAÇÃO SAFE: supervisor que fez o checklist
        # (pra não quebrar banco antigo)
        ensure_column(conn, "movimentos", "supervisor_id", "INTEGER")
        ensure_column(conn, "movimentos", "supervisor_nome", "TEXT")

        # Usuários
        conn.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            senha_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('ADMIN','SUPERVISOR','JARDINEIRO')),
            ativo INTEGER NOT NULL DEFAULT 1,
            criado_em TEXT
        );
        """)

        # Itens do movimento
        conn.execute("""
        CREATE TABLE IF NOT EXISTS movimentos_itens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            movimento_id INTEGER NOT NULL,
            ferramenta_id INTEGER NOT NULL,
            qtd_coletada INTEGER NOT NULL DEFAULT 0,
            qtd_entregue INTEGER NOT NULL DEFAULT 0,
            status_item TEXT NOT NULL DEFAULT 'PENDENTE',
            obs_item TEXT,
            UNIQUE(movimento_id, ferramenta_id),
            FOREIGN KEY (movimento_id) REFERENCES movimentos(id) ON DELETE CASCADE,
            FOREIGN KEY (ferramenta_id) REFERENCES ferramentas(id)
        );
        """)
                # ---- MIGRAÇÃO SAFE: supervisor no movimento ----
        try:
            conn.execute("ALTER TABLE movimentos ADD COLUMN supervisor_id INTEGER;")
        except sqlite3.OperationalError:
            pass

        try:
            conn.execute("ALTER TABLE movimentos ADD COLUMN supervisor_nome TEXT;")
        except sqlite3.OperationalError:
            pass
        # =========================
        # Migrações SAFE em itens
        # =========================
        ensure_column(conn, "movimentos_itens", "regularizado_em", "TEXT")
        ensure_column(conn, "movimentos_itens", "regularizado_obs", "TEXT")

        # =========================
        # Admin padrão
        # =========================
        row = conn.execute(
            "SELECT 1 FROM usuarios WHERE username='admin' LIMIT 1"
        ).fetchone()

        if not row:
            conn.execute(
                """
                INSERT INTO usuarios (username, senha_hash, role, ativo, criado_em)
                VALUES (?, ?, 'ADMIN', 1, ?)
                """,
                ("admin", hash_senha("1234"), now_iso()),
            )

        conn.commit()