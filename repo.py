# repo.py
from datetime import datetime
from db import get_conn
import hashlib


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# =========================
# FERRAMENTAS
# =========================
def listar_ferramentas(ativas_only=True):
    with get_conn() as conn:
        if ativas_only:
            rows = conn.execute(
                "SELECT * FROM ferramentas WHERE ativo=1 ORDER BY nome"
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM ferramentas ORDER BY nome").fetchall()
        return [dict(r) for r in rows]


def criar_ferramenta(nome: str, categoria: str | None = None):
    nome = (nome or "").strip()
    if not nome:
        raise ValueError("Nome da ferramenta é obrigatório.")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO ferramentas (nome, categoria, ativo) VALUES (?, ?, 1)",
            (nome, (categoria or "").strip() or None),
        )
        conn.commit()


def desativar_ferramenta(ferramenta_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE ferramentas SET ativo=0 WHERE id=?", (ferramenta_id,))
        conn.commit()


def ativar_ferramenta(ferramenta_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE ferramentas SET ativo=1 WHERE id=?", (ferramenta_id,))
        conn.commit()


# =========================
# MOVIMENTOS
# =========================
from db import get_conn, now_iso

def criar_movimento(
    jardineiro_nome: str,
    supervisor_id: int | None = None,
    supervisor_nome: str | None = None,
) -> int:
    jardineiro_nome = (jardineiro_nome or "").strip()
    if not jardineiro_nome:
        raise ValueError("Informe o nome do jardineiro.")

    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO movimentos (jardineiro_nome, dt_coleta, status, supervisor_id, supervisor_nome)
            VALUES (?, ?, 'ABERTO', ?, ?)
            """,
            (jardineiro_nome, now_iso(), supervisor_id, supervisor_nome),
        )
        conn.commit()
        return int(cur.lastrowid)


def carregar_movimento(movimento_id: int):
    with get_conn() as conn:
        mv = conn.execute("SELECT * FROM movimentos WHERE id=?", (movimento_id,)).fetchone()
        if not mv:
            return None
        return dict(mv)


def listar_movimentos_abertos():
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, jardineiro_nome, dt_coleta, supervisor_nome
            FROM movimentos
            WHERE status = 'ABERTO'
            ORDER BY id DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def existe_movimento_aberto_para(jardineiro_nome: str) -> bool:
    jardineiro_nome = (jardineiro_nome or "").strip()
    if not jardineiro_nome:
        return False
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM movimentos WHERE status='ABERTO' AND jardineiro_nome=? LIMIT 1",
            (jardineiro_nome,),
        ).fetchone()
        return row is not None


# =========================
# ITENS DO MOVIMENTO
# =========================
def definir_item_coletado(movimento_id: int, ferramenta_id: int, qtd: int):
    qtd = int(qtd)
    if qtd < 0:
        qtd = 0
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO movimentos_itens (movimento_id, ferramenta_id, qtd_coletada, qtd_entregue, status_item)
            VALUES (?, ?, ?, 0, 'PENDENTE')
            ON CONFLICT(movimento_id, ferramenta_id)
            DO UPDATE SET qtd_coletada=excluded.qtd_coletada
            """,
            (movimento_id, ferramenta_id, qtd),
        )
        conn.commit()


def definir_item_entregue(
    movimento_id: int,
    ferramenta_id: int,
    qtd_entregue: int,
    status_item: str = "PENDENTE",
    obs: str | None = None,
):
    qtd_entregue = int(qtd_entregue)
    if qtd_entregue < 0:
        qtd_entregue = 0
    status_item = (status_item or "PENDENTE").upper()

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO movimentos_itens (movimento_id, ferramenta_id, qtd_coletada, qtd_entregue, status_item, obs_item)
            VALUES (?, ?, 0, ?, ?, ?)
            ON CONFLICT(movimento_id, ferramenta_id)
            DO UPDATE SET
                qtd_entregue=excluded.qtd_entregue,
                status_item=excluded.status_item,
                obs_item=excluded.obs_item
            """,
            (movimento_id, ferramenta_id, qtd_entregue, status_item, (obs or "").strip() or None),
        )
        conn.commit()


def listar_itens_movimento(movimento_id: int):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT mi.*, f.nome AS ferramenta_nome, f.categoria AS ferramenta_categoria
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=?
            ORDER BY f.nome
            """,
            (movimento_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def remover_item_movimento(movimento_id: int, ferramenta_id: int):
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM movimentos_itens WHERE movimento_id=? AND ferramenta_id=?",
            (movimento_id, ferramenta_id),
        )
        conn.commit()


def listar_itens_coletados(movimento_id: int):
    # Só itens que tiveram qtd_coletada > 0 (o que realmente saiu)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT mi.*, f.nome AS ferramenta_nome, f.categoria AS ferramenta_categoria
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=? AND mi.qtd_coletada > 0
            ORDER BY f.nome
            """,
            (movimento_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def salvar_entregas_do_movimento(movimento_id: int, entregas: dict[int, int]):
    # entregas: ferramenta_id -> qtd_entregue
    with get_conn() as conn:
        for fid, qtd in entregas.items():
            qtd = int(qtd)
            if qtd < 0:
                qtd = 0
            conn.execute(
                """
                UPDATE movimentos_itens
                SET qtd_entregue=?
                WHERE movimento_id=? AND ferramenta_id=?
                """,
                (qtd, movimento_id, fid),
            )
        conn.commit()


def carregar_movimento_aberto(movimento_id: int):
    with get_conn() as conn:
        mv = conn.execute(
            """
            SELECT * FROM movimentos
            WHERE id=? AND status='ABERTO'
            """,
            (movimento_id,),
        ).fetchone()
        return dict(mv) if mv else None


def finalizar_movimento(movimento_id: int, observacao: str | None = None):
    # regra: compara coletado vs entregue e marca status OK ou PENDENTE
    itens = listar_itens_movimento(movimento_id)
    faltando = []
    for it in itens:
        if it["qtd_entregue"] < it["qtd_coletada"]:
            faltando.append(it)

    status = "OK" if len(faltando) == 0 else "PENDENTE"

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE movimentos
            SET dt_entrega=?, status=?, observacao=?
            WHERE id=?
            """,
            (now_iso(), status, (observacao or "").strip() or None, movimento_id),
        )
        conn.commit()

    return status, faltando


# =========================
# USUÁRIOS / AUTH
# =========================
def hash_senha(senha: str) -> str:
    senha = (senha or "").strip()
    return hashlib.sha256(senha.encode("utf-8")).hexdigest()


def autenticar(username: str, senha: str):
    username = (username or "").strip()
    if not username:
        return None
    sh = hash_senha(senha)
    with get_conn() as conn:
        u = conn.execute(
            "SELECT id, username, role, ativo FROM usuarios WHERE username=? AND senha_hash=? LIMIT 1",
            (username, sh),
        ).fetchone()
        if not u:
            return None
        u = dict(u)
        if u["ativo"] != 1:
            return None
        return u


def criar_usuario(username: str, senha: str, role: str = "SUPERVISOR"):
    username = (username or "").strip()
    if not username:
        raise ValueError("Username obrigatório.")
    if not senha or len(senha) < 4:
        raise ValueError("Senha deve ter pelo menos 4 caracteres.")
    role = (role or "SUPERVISOR").upper()
    if role not in ("ADMIN", "SUPERVISOR"):
        raise ValueError("Role inválida.")

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO usuarios (username, senha_hash, role, ativo, criado_em) VALUES (?, ?, ?, 1, ?)",
            (username, hash_senha(senha), role, now_iso()),
        )
        conn.commit()


def listar_usuarios():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, username, role, ativo, criado_em FROM usuarios ORDER BY role DESC, username"
        ).fetchall()
        return [dict(r) for r in rows]


def set_usuario_ativo(user_id: int, ativo: int):
    with get_conn() as conn:
        conn.execute("UPDATE usuarios SET ativo=? WHERE id=?", (1 if ativo else 0, user_id))
        conn.commit()

# -------- Histórico --------
def listar_movimentos_finalizados(limit: int = 300):
    with get_conn() as conn:
        rows = conn.execute(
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
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

def listar_itens_movimento_detalhado(movimento_id: int):
    """
    Itens do movimento com nome/categoria + status calculado:
    - OK: entregue == coletado
    - FALTANDO: entregue < coletado
    - SOBRA: entregue > coletado
    """
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT
                mi.*,
                f.nome AS ferramenta_nome,
                f.categoria AS ferramenta_categoria,
                CASE
                    WHEN mi.qtd_entregue = mi.qtd_coletada THEN 'OK'
                    WHEN mi.qtd_entregue < mi.qtd_coletada THEN 'FALTANDO'
                    ELSE 'SOBRA'
                END AS status_calc
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id=?
            ORDER BY f.nome
        """, (movimento_id,)).fetchall()
        return [dict(r) for r in rows]

def listar_movimentos_finalizados(limit: int = 300):
    limit = int(limit or 300)
    if limit <= 0:
        limit = 300

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, jardineiro_nome, dt_coleta, dt_entrega, status, observacao
            FROM movimentos
            WHERE status IN ('OK', 'PENDENTE')
            ORDER BY COALESCE(dt_entrega, dt_coleta) DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def listar_itens_movimento_detalhado(movimento_id: int):
    movimento_id = int(movimento_id)

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                mi.movimento_id,
                mi.ferramenta_id,
                mi.qtd_coletada,
                mi.qtd_entregue,
                mi.status_item,
                mi.obs_item,
                f.nome AS ferramenta_nome,
                f.categoria AS ferramenta_categoria
            FROM movimentos_itens mi
            JOIN ferramentas f ON f.id = mi.ferramenta_id
            WHERE mi.movimento_id = ?
            ORDER BY f.nome
            """,
            (movimento_id,),
        ).fetchall()

        itens = []
        for r in rows:
            d = dict(r)

            qc = int(d.get("qtd_coletada") or 0)
            qe = int(d.get("qtd_entregue") or 0)

            # status calculado pro detalhe
            if qe == qc:
                d["status_calc"] = "OK"
            elif qe < qc:
                d["status_calc"] = "FALTANDO"
            else:
                d["status_calc"] = "SOBRA"

            itens.append(d)

        return itens
    
def regularizar_item(
    movimento_id: int,
    ferramenta_id: int,
    qtd_entregue: int | None = None,
    observacao: str | None = None,
):
    """
    Marca um item como regularizado (depois do checklist já ter sido finalizado).
    - Se qtd_entregue vier None, assume qtd_coletada (regulariza total).
    - observacao é opcional (pode ser None).
    """
    with get_conn() as conn:
        row = conn.execute("""
            SELECT qtd_coletada
            FROM movimentos_itens
            WHERE movimento_id=? AND ferramenta_id=?
            LIMIT 1
        """, (movimento_id, ferramenta_id)).fetchone()

        if not row:
            raise ValueError("Item não encontrado para regularizar.")

        qc = int(row["qtd_coletada"] or 0)

        if qtd_entregue is None:
            qtd_entregue = qc

        qtd_entregue = int(qtd_entregue)
        if qtd_entregue < 0:
            qtd_entregue = 0
        if qtd_entregue > qc:
            qtd_entregue = qc

        conn.execute("""
            UPDATE movimentos_itens
            SET qtd_entregue=?,
                status_item='REGULARIZADO',
                regularizado_em=?,
                regularizado_obs=?
            WHERE movimento_id=? AND ferramenta_id=?
        """, (
            qtd_entregue,
            now_iso(),
            (observacao or "").strip() or None,
            movimento_id,
            ferramenta_id,
        ))



def recalcular_status_movimento(movimento_id: int):
    """
    Recalcula status do movimento:
    - PENDENTE: ainda tem item faltando
    - REGULARIZADO: não falta mais, mas houve regularização
    - OK: não falta mais e não houve regularização
    """
    itens = listar_itens_movimento(movimento_id)

    # considera apenas itens que realmente saíram (qtd_coletada > 0)
    itens = [it for it in itens if int(it.get("qtd_coletada") or 0) > 0]

    if not itens:
        # se não tem itens, mantém OK por padrão
        with get_conn() as conn:
            conn.execute("UPDATE movimentos SET status='OK' WHERE id=?", (movimento_id,))
        return "OK"

    tem_faltando = any(int(it["qtd_entregue"] or 0) < int(it["qtd_coletada"] or 0) for it in itens)

    with get_conn() as conn:
        tem_regularizado = conn.execute("""
            SELECT 1
            FROM movimentos_itens
            WHERE movimento_id=? AND regularizado_em IS NOT NULL
            LIMIT 1
        """, (movimento_id,)).fetchone() is not None

    if tem_faltando:
        novo_status = "PENDENTE"
    else:
        novo_status = "REGULARIZADO" if tem_regularizado else "OK"

    with get_conn() as conn:
        conn.execute("UPDATE movimentos SET status=? WHERE id=?", (novo_status, movimento_id))

    return novo_status


def listar_movimentos_finalizados(limit: int = 300):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT *
            FROM movimentos
            WHERE status IN ('OK','PENDENTE','REGULARIZADO')
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]


def listar_itens_movimento_detalhado(movimento_id: int):
    """
    Retorna itens do movimento com nome/categoria e status_calc:
    - OK: entregue == coletado e sem regularização
    - REGULARIZADO: entregue == coletado e teve regularização
    - FALTANDO: entregue < coletado
    - SOBRA: entregue > coletado (não deve acontecer pois você limita, mas fica por segurança)
    """
    with get_conn() as conn:
        rows = conn.execute("""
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
            WHERE mi.movimento_id=?
            ORDER BY f.nome
        """, (movimento_id,)).fetchall()

        itens = [dict(r) for r in rows]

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
