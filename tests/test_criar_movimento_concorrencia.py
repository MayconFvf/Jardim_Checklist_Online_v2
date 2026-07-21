# tests/test_criar_movimento_concorrencia.py
import threading
import time
import unittest
from unittest.mock import patch

import psycopg2.errors
from fastapi import HTTPException

from backend import main as backend_main


class _FakeMovimentosDB:
    """Banco falso compartilhado entre 'conexoes', com lock real simulando
    o pg_advisory_xact_lock do Postgres (xact-scoped: preso ate commit/rollback)."""

    def __init__(self):
        self._locks_registry_lock = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self.usuarios = {
            "joão": {"id": 5, "username": "joão", "role": "JARDINEIRO"},
        }
        self.movimentos: list[dict] = []
        self._next_id = 1

    def get_lock(self, key: str) -> threading.Lock:
        with self._locks_registry_lock:
            if key not in self._locks:
                self._locks[key] = threading.Lock()
            return self._locks[key]

    def existe_aberto(self, jardineiro_id, jard: str) -> bool:
        jard_norm = jard.strip().lower()
        return any(
            m["status"] == "ABERTO"
            and (
                (jardineiro_id is not None and m["jardineiro_id"] == jardineiro_id)
                or m["jardineiro_nome"].strip().lower() == jard_norm
            )
            for m in self.movimentos
        )

    def inserir_movimento(self, jard, jardineiro_id):
        if jardineiro_id is not None and any(
            m["status"] == "ABERTO" and m["jardineiro_id"] == jardineiro_id
            for m in self.movimentos
        ):
            raise psycopg2.errors.UniqueViolation(
                "duplicate key value violates unique constraint "
                '"idx_movimentos_aberto_unico_por_jardineiro"'
            )
        novo_id = self._next_id
        self._next_id += 1
        self.movimentos.append(
            {"id": novo_id, "jardineiro_nome": jard, "jardineiro_id": jardineiro_id, "status": "ABERTO"}
        )
        return novo_id


class _FakeCursor:
    def __init__(self, conn: "_FakeConnection"):
        self.conn = conn
        self.db = conn.db
        self._last = None

    def execute(self, sql, params=None):
        normalizado = " ".join(sql.split())

        if "pg_advisory_xact_lock" in normalizado:
            (chave,) = params
            lock = self.db.get_lock(chave)
            lock.acquire()
            self.conn.held_locks.append(lock)
            time.sleep(0.05)
            self._last = None
            return

        if "FROM usuarios" in normalizado and "role='JARDINEIRO'" in normalizado:
            jard, _ = params
            row = self.db.usuarios.get(jard.strip().lower())
            self._last = dict(row) if row else None
            return

        if "SELECT 1" in normalizado and "FROM movimentos" in normalizado:
            jardineiro_id, _, jard = params
            self._last = {"existe": 1} if self.db.existe_aberto(jardineiro_id, jard) else None
            return

        if normalizado.startswith("INSERT INTO movimentos ("):
            jard, jardineiro_id, _supervisor_id, _supervisor_nome = params
            novo_id = self.db.inserir_movimento(jard, jardineiro_id)
            self._last = (novo_id,)
            return

        # INSERT INTO movimentos_eventos (chamado por _registrar_evento_movimento_tx)
        # e qualquer outra query que a rota nao precisa inspecionar no teste.
        self._last = None

    def fetchone(self):
        return self._last


class _FakeConnection:
    def __init__(self, db: _FakeMovimentosDB):
        self.db = db
        self.held_locks: list[threading.Lock] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        for lock in self.held_locks:
            lock.release()
        self.held_locks.clear()
        return False

    def cursor(self, cursor_factory=None):
        return _FakeCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass


def _chamar_criar_movimento(jardineiro_nome: str, user: dict):
    data = backend_main.MovimentoIn(jardineiro_nome=jardineiro_nome)
    return backend_main.criar_movimento(data=data, x_user_id=user["id"], x_role=user["role"])


class CriarMovimentoConcorrenciaTests(unittest.TestCase):
    def test_duas_chamadas_simultaneas_criam_apenas_um_movimento_aberto(self):
        db = _FakeMovimentosDB()
        user = {"id": 1, "username": "supervisor1", "role": "ADMIN"}
        resultados = {}
        barreira = threading.Barrier(2)

        def worker(nome_thread):
            barreira.wait()
            try:
                resultados[nome_thread] = _chamar_criar_movimento("João", user)
            except HTTPException as exc:
                resultados[nome_thread] = exc

        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "require_admin_or_supervisor"),
            patch.object(backend_main, "get_conn", side_effect=lambda: _FakeConnection(db)),
            patch.object(backend_main, "_registrar_evento_movimento_tx", return_value={}),
        ):
            t1 = threading.Thread(target=worker, args=("t1",))
            t2 = threading.Thread(target=worker, args=("t2",))
            t1.start()
            t2.start()
            t1.join(timeout=5)
            t2.join(timeout=5)

        sucessos = [r for r in resultados.values() if isinstance(r, dict)]
        falhas = [r for r in resultados.values() if isinstance(r, HTTPException)]

        self.assertEqual(len(sucessos), 1, f"esperado 1 sucesso, resultados={resultados}")
        self.assertEqual(len(falhas), 1, f"esperado 1 falha 400, resultados={resultados}")
        self.assertEqual(falhas[0].status_code, 400)
        self.assertIn("Já existe um movimento ABERTO", falhas[0].detail)
        self.assertEqual(len(db.movimentos), 1)
        self.assertEqual(db.movimentos[0]["jardineiro_nome"], "João")


class CriarMovimentoUniqueViolationTests(unittest.TestCase):
    """Simula o caso em que, mesmo com o lock, o INSERT esbarra no indice
    unico do banco (ultima linha de defesa) - a rota deve responder 400
    claro, nunca deixar vazar um 500 generico."""

    class Cursor:
        def execute(self, sql, params=None):
            normalizado = " ".join(sql.split())
            if "pg_advisory_xact_lock" in normalizado:
                return
            if "FROM usuarios" in normalizado:
                self._last = None
                return
            if "SELECT 1" in normalizado and "FROM movimentos" in normalizado:
                self._last = None
                return
            if normalizado.startswith("INSERT INTO movimentos ("):
                raise psycopg2.errors.UniqueViolation(
                    "duplicate key value violates unique constraint "
                    '"idx_movimentos_aberto_unico_por_jardineiro"'
                )
            self._last = None

        def fetchone(self):
            return getattr(self, "_last", None)

    class Connection:
        def __init__(self):
            self.cursor_instance = None
            self.rollback_called = False

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def cursor(self, cursor_factory=None):
            self.cursor_instance = CriarMovimentoUniqueViolationTests.Cursor()
            return self.cursor_instance

        def rollback(self):
            self.rollback_called = True

    def test_unique_violation_no_insert_vira_400_claro(self):
        user = {"id": 1, "username": "supervisor1", "role": "ADMIN"}
        conn = self.Connection()

        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "require_admin_or_supervisor"),
            patch.object(backend_main, "get_conn", return_value=conn),
        ):
            with self.assertRaises(HTTPException) as raised:
                _chamar_criar_movimento("Maria", user)

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("Já existe um movimento ABERTO", raised.exception.detail)
        self.assertTrue(conn.rollback_called)


class CriarMovimentoFluxoNormalTests(unittest.TestCase):
    def test_jardineiro_sem_movimento_aberto_cria_normalmente(self):
        db = _FakeMovimentosDB()
        user = {"id": 1, "username": "supervisor1", "role": "SUPERVISOR"}

        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "require_admin_or_supervisor"),
            patch.object(backend_main, "get_conn", side_effect=lambda: _FakeConnection(db)),
            patch.object(backend_main, "_registrar_evento_movimento_tx", return_value={}),
        ):
            resultado = _chamar_criar_movimento("Pedro", user)

        self.assertEqual(resultado, {"id": 1})
        self.assertEqual(len(db.movimentos), 1)
        self.assertEqual(db.movimentos[0]["jardineiro_nome"], "Pedro")


if __name__ == "__main__":
    unittest.main()
