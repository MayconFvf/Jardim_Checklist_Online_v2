# backend/db.py
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

try:
    from .database import get_conn
except ImportError:
    from database import get_conn

def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def ensure_column(cur, table: str, col: str, coldef: str):
    cur.execute("""
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = %s AND column_name = %s
        LIMIT 1
    """, (table, col))
    exists = cur.fetchone()
    if not exists:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coldef}")

def init_db():
    with get_conn() as conn:
        cur = conn.cursor()

                # ferramentas
        cur.execute("""
        CREATE TABLE IF NOT EXISTS ferramentas (
            id SERIAL PRIMARY KEY,
            nome TEXT NOT NULL UNIQUE,
            categoria TEXT,
            quantidade_total INTEGER NOT NULL DEFAULT 1,
            ativo INTEGER NOT NULL DEFAULT 1
        );
        """)
                # migracao safe: adiciona quantidade_total se ainda nao existir
        cur.execute("""
        ALTER TABLE ferramentas
        ADD COLUMN IF NOT EXISTS quantidade_total INTEGER NOT NULL DEFAULT 1;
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
            justificativa_falta TEXT,
            supervisor_id INTEGER,
            supervisor_nome TEXT
        );
        """)

        # auditoria estruturada dos movimentos/checklists
        cur.execute("""
        CREATE TABLE IF NOT EXISTS movimentos_eventos (
            id SERIAL PRIMARY KEY,
            movimento_id INTEGER NOT NULL,
            tipo_evento TEXT NOT NULL,
            usuario_id INTEGER,
            usuario_nome TEXT,
            criado_em TEXT NOT NULL,
            detalhes TEXT,
            FOREIGN KEY (movimento_id) REFERENCES movimentos(id) ON DELETE CASCADE
        );
        """)
        
        # alertas para admins
        cur.execute("""
        CREATE TABLE IF NOT EXISTS alertas_admin (
            id SERIAL PRIMARY KEY,
            tipo TEXT NOT NULL,
            movimento_id INTEGER,
            jardineiro_nome TEXT,
            mensagem TEXT NOT NULL,
            lido INTEGER NOT NULL DEFAULT 0,
            criado_em TEXT NOT NULL,
            FOREIGN KEY (movimento_id) REFERENCES movimentos(id) ON DELETE CASCADE
        );
        """)

        # usuarios
        cur.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id SERIAL PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            senha_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('ADMIN','SUPERVISOR','JARDINEIRO')),
            ativo INTEGER NOT NULL DEFAULT 1,
            criado_em TEXT
        );
        """)
                # garante que a constraint de role aceite JARDINEIRO
        try:
            cur.execute("ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_role_check;")
            cur.execute("""
                ALTER TABLE usuarios
                ADD CONSTRAINT usuarios_role_check
                CHECK (role IN ('ADMIN','SUPERVISOR','JARDINEIRO'));
            """)
        except Exception:
            conn.rollback()
            raise

        # configuracoes globais do app
        cur.execute("""
        CREATE TABLE IF NOT EXISTS configuracoes_app (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL
        );
        """)
                # solicitacoes de reserva
        cur.execute("""
        CREATE TABLE IF NOT EXISTS solicitacoes (
            id SERIAL PRIMARY KEY,
            jardineiro_id INTEGER NOT NULL,
            jardineiro_nome TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'SOLICITADA' CHECK (status IN ('SOLICITADA','APROVADA','CANCELADA','EXPIRADA','CONVERTIDA')),
            dt_solicitacao TEXT NOT NULL,
            dt_expiracao TEXT NOT NULL,
            local_obra TEXT,
            aprovado_por_id INTEGER,
            aprovado_por_nome TEXT,
            dt_aprovacao TEXT,
            cancelado_por_id INTEGER,
            cancelado_por_nome TEXT,
            dt_cancelamento TEXT,
            motivo_cancelamento TEXT,
            observacao TEXT,
            movimento_id INTEGER,
            FOREIGN KEY (jardineiro_id) REFERENCES usuarios(id),
            FOREIGN KEY (movimento_id) REFERENCES movimentos(id) ON DELETE SET NULL
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS solicitacoes_itens (
            id SERIAL PRIMARY KEY,
            solicitacao_id INTEGER NOT NULL,
            ferramenta_id INTEGER NOT NULL,
            qtd_solicitada INTEGER NOT NULL DEFAULT 0,
            UNIQUE(solicitacao_id, ferramenta_id),
            FOREIGN KEY (solicitacao_id) REFERENCES solicitacoes(id) ON DELETE CASCADE,
            FOREIGN KEY (ferramenta_id) REFERENCES ferramentas(id)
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

        # admin padrao (se nao existir)
        cur.execute("SELECT 1 FROM usuarios WHERE username=%s LIMIT 1", ("admin",))
        exists = cur.fetchone()

        if not exists:
            # senha_hash voce ja faz no main com hash_senha; aqui vamos criar admin "1234"
            # IMPORTANTE: voce tem que usar o MESMO hash_senha do auth.py
            try:
                from .auth import hash_senha
            except ImportError:
                from auth import hash_senha
            cur.execute(
                "INSERT INTO usuarios (username, senha_hash, role, ativo, criado_em) VALUES (%s, %s, 'ADMIN', 1, %s)",
                ("admin", hash_senha("1234"), now_iso()),
            )

        cur.execute(
            """
            INSERT INTO configuracoes_app (chave, valor)
            VALUES (%s, %s)
            ON CONFLICT (chave) DO NOTHING
            """,
            ("supervisor_pode_ver_historico", "0"),
        )

                # migracoes seguras
        ensure_column(cur, "ferramentas", "quantidade_total", "INTEGER NOT NULL DEFAULT 1")
        ensure_column(cur, "movimentos", "justificativa_falta", "TEXT")
        ensure_column(cur, "movimentos", "solicitacao_id", "INTEGER")
        ensure_column(cur, "solicitacoes", "local_obra", "TEXT")
        ensure_column(cur, "solicitacoes", "observacao", "TEXT")
        ensure_column(cur, "solicitacoes", "movimento_id", "INTEGER")

        # indices para reduzir latencia nas rotas mais acessadas
        cur.execute("CREATE INDEX IF NOT EXISTS idx_movimentos_status_id ON movimentos (status, id DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_movimentos_status_jard ON movimentos (status, jardineiro_nome)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_movimentos_itens_ferramenta ON movimentos_itens (ferramenta_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_solicitacoes_status_id ON solicitacoes (status, id DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_solicitacoes_jard_status ON solicitacoes (jardineiro_nome, status)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_solicitacoes_itens_ferramenta ON solicitacoes_itens (ferramenta_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_alertas_admin_lido_id ON alertas_admin (lido, id DESC)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_movimentos_eventos_movimento_id ON movimentos_eventos (movimento_id, id)")
        
        conn.commit()
