# tests/test_evento_movimento_idempotencia.py
import unittest
from unittest.mock import patch

from backend import main as backend_main
import repo


class FakeCursorEventos:
    """Simula a tabela movimentos_eventos em memoria, reconhecendo os mesmos
    padroes de SQL usados por _registrar_evento_movimento_tx."""

    def __init__(self):
        self.rows: list[dict] = []
        self.next_id = 1
        self.insert_count = 0
        self._last = None

    def execute(self, sql, params=None):
        normalizado = " ".join(sql.split())

        if "pg_advisory_xact_lock" in normalizado:
            self._last = None
            return

        if "WHERE movimento_id=%s AND idempotency_key=%s" in normalizado:
            movimento_id, idempotency_key = params
            self._last = next(
                (
                    r for r in self.rows
                    if r["movimento_id"] == movimento_id and r.get("idempotency_key") == idempotency_key
                ),
                None,
            )
            return

        if "WHERE movimento_id=%s AND tipo_evento=%s" in normalizado:
            movimento_id, tipo = params
            self._last = next(
                (r for r in self.rows if r["movimento_id"] == movimento_id and r["tipo_evento"] == tipo),
                None,
            )
            return

        if normalizado.startswith("INSERT INTO movimentos_eventos"):
            (
                movimento_id,
                tipo,
                usuario_id,
                usuario_nome,
                detalhes,
                ferramenta_evento_id,
                usuario_role,
                idempotency_key,
            ) = params
            row = {
                "id": self.next_id,
                "movimento_id": movimento_id,
                "tipo_evento": tipo,
                "usuario_id": usuario_id,
                "usuario_nome": usuario_nome,
                "criado_em": f"2026-07-17 10:{self.next_id:02d}:00",
                "detalhes": detalhes,
                "ferramenta_evento_id": ferramenta_evento_id,
                "usuario_role": usuario_role,
                "idempotency_key": idempotency_key,
            }
            self.next_id += 1
            self.insert_count += 1
            self.rows.append(row)
            self._last = row
            return

        self._last = None

    def fetchone(self):
        return self._last


class RegistrarEventoMovimentoTxIdempotenciaTests(unittest.TestCase):
    def test_mesma_chave_no_mesmo_movimento_gera_apenas_um_evento(self):
        cursor = FakeCursorEventos()
        user = {"id": 1, "username": "ana", "role": "SUPERVISOR"}

        primeiro = backend_main._registrar_evento_movimento_tx(
            cursor, 10, "PEDIDO_EDITADO", user, "Pedido alterado.",
            idempotency_key="chave-fixa-1",
        )
        segundo = backend_main._registrar_evento_movimento_tx(
            cursor, 10, "PEDIDO_EDITADO", user, "Pedido alterado.",
            idempotency_key="chave-fixa-1",
        )

        self.assertEqual(cursor.insert_count, 1)
        self.assertEqual(primeiro["id"], segundo["id"])
        self.assertEqual(len(cursor.rows), 1)

    def test_chaves_diferentes_no_mesmo_movimento_geram_dois_eventos(self):
        cursor = FakeCursorEventos()
        user = {"id": 1, "username": "ana", "role": "SUPERVISOR"}

        backend_main._registrar_evento_movimento_tx(
            cursor, 10, "PEDIDO_EDITADO", user, "Primeira.", idempotency_key="chave-a",
        )
        backend_main._registrar_evento_movimento_tx(
            cursor, 10, "PEDIDO_EDITADO", user, "Segunda.", idempotency_key="chave-b",
        )

        self.assertEqual(cursor.insert_count, 2)

    def test_mesma_chave_em_movimentos_diferentes_nao_colide(self):
        cursor = FakeCursorEventos()
        user = {"id": 1, "username": "ana", "role": "SUPERVISOR"}

        backend_main._registrar_evento_movimento_tx(
            cursor, 10, "PEDIDO_EDITADO", user, "No movimento 10.", idempotency_key="chave-x",
        )
        backend_main._registrar_evento_movimento_tx(
            cursor, 20, "PEDIDO_EDITADO", user, "No movimento 20.", idempotency_key="chave-x",
        )

        self.assertEqual(cursor.insert_count, 2)

    def test_sem_idempotency_key_preserva_comportamento_antigo(self):
        cursor = FakeCursorEventos()
        user = {"id": 1, "username": "ana", "role": "SUPERVISOR"}

        backend_main._registrar_evento_movimento_tx(cursor, 10, "PEDIDO_EDITADO", user, "Um.")
        backend_main._registrar_evento_movimento_tx(cursor, 10, "PEDIDO_EDITADO", user, "Dois.")

        self.assertEqual(cursor.insert_count, 2)
        self.assertEqual(len(cursor.rows), 2)


class AppendEventoMovimentoTxIdempotenciaTests(unittest.TestCase):
    def test_retry_com_mesma_chave_nao_duplica_evento_nem_observacao(self):
        cursor = FakeCursorEventos()
        cursor.execute("SELECT to_char(NOW() AT TIME ZONE 'America/Sao_Paulo', 'DD/MM/YYYY HH24:MI') AS quando")
        cursor._last = {"quando": "17/07/2026 10:00"}

        original_execute = cursor.execute
        updates_observacao = []

        def execute_espiao(sql, params=None):
            normalizado = " ".join(sql.split())
            if normalizado.startswith("SELECT to_char"):
                cursor._last = {"quando": "17/07/2026 10:00"}
                return
            if normalizado.startswith("UPDATE movimentos"):
                updates_observacao.append(params)
                return
            return original_execute(sql, params)

        cursor.execute = execute_espiao

        user = {"id": 2, "username": "carlos", "role": "ADMIN"}

        primeiro = backend_main._append_evento_movimento_tx(
            cursor, 5, "Pedido editado", user, idempotency_key="chave-append-1",
        )
        segundo = backend_main._append_evento_movimento_tx(
            cursor, 5, "Pedido editado", user, idempotency_key="chave-append-1",
        )

        self.assertEqual(cursor.insert_count, 1)
        self.assertEqual(len(updates_observacao), 1)
        self.assertIsInstance(primeiro, str)
        self.assertIsInstance(segundo, str)


class RegistrarEventoMovimentoRotaTests(unittest.TestCase):
    class Connection:
        def __init__(self, cursor):
            self.cursor_instance = cursor

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def cursor(self, cursor_factory=None):
            return self.cursor_instance

        def commit(self):
            pass

    def test_rota_eventos_com_mesma_idempotency_key_nao_duplica(self):
        cursor = FakeCursorEventos()

        class CursorRota(FakeCursorEventos):
            def execute(self, sql, params=None):
                normalizado = " ".join(sql.split())
                if normalizado.startswith("SELECT id FROM movimentos"):
                    self._last = {"id": params[0]}
                    return
                if normalizado.startswith("SELECT to_char"):
                    self._last = {"quando": "17/07/2026 10:00"}
                    return
                if normalizado.startswith("UPDATE movimentos"):
                    return
                super().execute(sql, params)

        cursor = CursorRota()
        conn = self.Connection(cursor)
        user = {"id": 3, "username": "bea", "role": "SUPERVISOR"}
        data = backend_main.MovimentoEventoIn(
            evento="Pedido editado",
            tipo_evento="PEDIDO_EDITADO",
            detalhes="Alterado na tela.",
            idempotency_key="chave-rota-1",
        )

        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "require_admin_or_supervisor"),
            patch.object(backend_main, "get_conn", return_value=conn),
        ):
            resposta1 = backend_main.registrar_evento_movimento(
                movimento_id=42, data=data, x_user_id=3, x_role="SUPERVISOR",
            )
            resposta2 = backend_main.registrar_evento_movimento(
                movimento_id=42, data=data, x_user_id=3, x_role="SUPERVISOR",
            )

        self.assertEqual(cursor.insert_count, 1)
        self.assertTrue(resposta1["ok"])
        self.assertTrue(resposta2["ok"])


class SyncMovimentoEventoRepoTests(unittest.TestCase):
    def test_sync_movimento_evento_envia_idempotency_key_do_item_da_fila(self):
        evento = {
            "tipo_evento": "ENTREGA_FINALIZADA",
            "evento": "Entrega finalizada",
            "detalhes": "Entrega inicial finalizada offline.",
            "idempotency_key": "chave-offline-fixa",
        }

        resposta = type("R", (), {"status_code": 200})()

        with patch.object(repo, "_request_no_queue", return_value=resposta) as request:
            ok = repo._sync_movimento_evento(42, evento)

        self.assertTrue(ok)
        payload_enviado = request.call_args.kwargs["json"]
        self.assertEqual(payload_enviado["idempotency_key"], "chave-offline-fixa")

    def test_registrar_evento_movimento_gera_chave_quando_nao_informada(self):
        resposta = type("R", (), {"status_code": 200, "json": lambda self: {"ok": True}})()

        with patch.object(repo, "_request", return_value=resposta) as request:
            repo.registrar_evento_movimento(42, "Pedido editado", user={"id": 1, "role": "ADMIN"})

        payload_enviado = request.call_args.kwargs["json"]
        self.assertTrue(payload_enviado["idempotency_key"])

    def test_registrar_evento_movimento_reaproveita_chave_informada(self):
        resposta = type("R", (), {"status_code": 200, "json": lambda self: {"ok": True}})()

        with patch.object(repo, "_request", return_value=resposta) as request:
            repo.registrar_evento_movimento(
                42, "Pedido editado", user={"id": 1, "role": "ADMIN"},
                idempotency_key="chave-explicita",
            )

        payload_enviado = request.call_args.kwargs["json"]
        self.assertEqual(payload_enviado["idempotency_key"], "chave-explicita")


if __name__ == "__main__":
    unittest.main()
