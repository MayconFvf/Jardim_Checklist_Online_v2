import hashlib
import unittest
from unittest.mock import Mock, patch

import main as app_main
import repo
from backend.auth import hash_senha
from backend.db import ensure_default_admin, ensure_usuarios_login_columns


class LoginResponseValidationTests(unittest.TestCase):
    def test_login_response_without_role_is_rejected(self):
        response = {"id": 7, "username": "ana"}
        with self.assertRaises(app_main.LoginResponseIncompatibleError):
            app_main.validar_resposta_login(response)

    def test_login_response_with_invalid_role_is_rejected(self):
        response = {"id": 7, "username": "ana", "role": "VISITANTE"}
        with self.assertRaises(app_main.LoginResponseIncompatibleError):
            app_main.validar_resposta_login(response)

    def test_complete_login_response_without_token_is_accepted(self):
        response = {"id": 7, "username": "ana", "role": "SUPERVISOR"}
        self.assertEqual(app_main.validar_resposta_login(response), response)


class UsuariosSchemaMigrationTests(unittest.TestCase):
    class Cursor:
        def __init__(self, columns, rows):
            self.columns = set(columns)
            self.rows = [dict(row) for row in rows]
            self._exists = None
            self.statements = []

        def execute(self, sql, params=None):
            normalized = " ".join(sql.split())
            self.statements.append((normalized, params))
            if "information_schema.columns" in normalized:
                self._exists = params[1] in self.columns
            elif normalized.startswith("ALTER TABLE usuarios ADD COLUMN"):
                self.columns.add(normalized.split()[5])

        def fetchone(self):
            return (1,) if self._exists else None

    def test_old_usuarios_table_receives_missing_login_columns(self):
        cursor = self.Cursor({"id", "username"}, [{"id": 1, "username": "legado"}])
        ensure_usuarios_login_columns(cursor)
        self.assertTrue(
            {"username", "senha_hash", "role", "ativo", "criado_em"}.issubset(cursor.columns)
        )

    def test_usuarios_migration_does_not_delete_existing_data(self):
        original = [{"id": 1, "username": "legado"}]
        cursor = self.Cursor({"id", "username"}, original)
        ensure_usuarios_login_columns(cursor)
        self.assertEqual(cursor.rows, original)
        self.assertFalse(any(statement.startswith("DELETE") for statement, _ in cursor.statements))


class PasswordHashTests(unittest.TestCase):
    def test_hash_senha_preserva_formato_sha256_antigo(self):
        esperado = hashlib.sha256(b"1234").hexdigest()
        self.assertEqual(hash_senha("1234"), esperado)

    def test_hash_senha_e_deterministico(self):
        self.assertEqual(hash_senha("senha-segura"), hash_senha("senha-segura"))


class DefaultAdminCreationTests(unittest.TestCase):
    class Cursor:
        def __init__(self, admin_exists):
            self.admin_exists = admin_exists
            self.statements = []

        def execute(self, sql, params=None):
            self.statements.append((" ".join(sql.split()), params))

        def fetchone(self):
            return (1,) if self.admin_exists else None

    def test_missing_admin_is_created_correctly(self):
        cursor = self.Cursor(admin_exists=False)
        self.assertTrue(ensure_default_admin(cursor))
        inserts = [(statement, params) for statement, params in cursor.statements if statement.startswith("INSERT INTO usuarios")]
        self.assertEqual(len(inserts), 1)
        self.assertEqual(inserts[0][1][0], "admin")
        self.assertEqual(inserts[0][1][1], hash_senha("1234"))

    def test_existing_admin_is_not_duplicated(self):
        cursor = self.Cursor(admin_exists=True)
        self.assertFalse(ensure_default_admin(cursor))
        self.assertFalse(any(statement.startswith("INSERT INTO usuarios") for statement, _ in cursor.statements))


class OfflineQueueSafetyTests(unittest.TestCase):
    def setUp(self):
        repo.set_auth_context(
            {
                "id": 7,
                "username": "ana",
                "role": "SUPERVISOR",
            }
        )

    def tearDown(self):
        repo.set_auth_context(None)

    def test_queued_request_does_not_persist_authentication_headers(self):
        callback = Mock()
        with patch.object(repo, "OFFLINE_QUEUE_CB", callback):
            repo._queue_http_request(
                "POST",
                "https://example.test/movimentos",
                headers=repo._headers(None),
            )

        payload = callback.call_args.args[0]
        self.assertNotIn("authorization", payload["headers"])
        self.assertNotIn("x-user-id", payload["headers"])
        self.assertEqual(payload["queued_by_user_id"], 7)

    def test_user_management_operations_are_never_queued(self):
        self.assertFalse(repo._can_queue_request("POST", "https://example.test/usuarios"))
        self.assertFalse(repo._can_queue_request("POST", "https://example.test/usuarios/7/senha"))

    def test_legacy_pending_item_is_never_sent(self):
        with patch.object(repo, "_request_no_queue") as request:
            ok, pending = repo.sync_offline_item(
                {"kind": "http", "method": "POST", "url": "https://example.test/ferramentas"}
            )

        self.assertFalse(ok)
        self.assertEqual(
            pending["last_error"],
            "Pendência antiga sem identificação do usuário responsável.",
        )
        request.assert_not_called()

    def test_nova_pendencia_movimento_recebe_metadados_da_sessao(self):
        item = app_main.preparar_pendencia_offline(
            {
                "kind": "movimento_set_itens",
                "movimento_id": 25,
                "itens": {"6": 1},
            },
            {"id": 7, "username": "ana", "role": "SUPERVISOR"},
            queued_at="2026-07-13T20:00:00-03:00",
        )

        self.assertEqual(item["queued_by_user_id"], 7)
        self.assertEqual(item["queued_at"], "2026-07-13T20:00:00-03:00")
        self.assertEqual(item["queue_schema_version"], app_main.OFFLINE_QUEUE_SCHEMA_VERSION)

    def test_nova_pendencia_nao_persiste_dados_sensiveis(self):
        item = app_main.preparar_pendencia_offline(
            {
                "kind": "movimento_set_itens",
                "movimento_id": 25,
                "token": "token-confidencial",
                "headers": {"authorization": "Bearer token-confidencial"},
                "senha": "senha-confidencial",
            },
            {"id": 7},
            queued_at="2026-07-13T20:00:00-03:00",
        )

        self.assertNotIn("token", item)
        self.assertNotIn("headers", item)
        self.assertNotIn("senha", item)

    def test_sem_usuario_autenticado_nao_cria_pendencia(self):
        item = app_main.preparar_pendencia_offline(
            {"kind": "movimento_set_itens", "movimento_id": 25},
            {"id": None},
        )

        self.assertIsNone(item)

    def test_admin_nao_herda_pendencia_legada(self):
        repo.set_auth_context(
            {
                "id": 1,
                "username": "admin",
                "role": "ADMIN",
            }
        )

        with patch.object(repo, "_request_no_queue") as request:
            ok, pending = repo.sync_offline_item(
                {"kind": "movimento_set_itens", "movimento_id": 25, "itens": {"6": 1}}
            )

        self.assertFalse(ok)
        self.assertNotIn("queued_by_user_id", pending)
        self.assertEqual(
            pending["last_error"],
            "Pendência antiga sem identificação do usuário responsável.",
        )
        request.assert_not_called()

    def test_mensagem_parcial_do_sync_exibe_primeiro_last_error(self):
        mensagem = app_main.formatar_mensagem_resultado_sync(
            0,
            1,
            1,
            [
                {
                    "last_error": (
                        "Pendência antiga sem identificação do usuário responsável."
                    )
                }
            ],
        )

        self.assertIn("0 enviado, 1 falhou", mensagem)
        self.assertIn("Motivo:", mensagem)
        self.assertIn("Pendência antiga sem identificação", mensagem)

    def test_revisao_legada_omite_diagnostico_sensivel(self):
        resumo = app_main.resumo_pendencia_legada(
            {
                "kind": "movimento_set_itens",
                "last_error": "authorization: Bearer token-confidencial",
            }
        )

        self.assertEqual(resumo["last_error"], "Detalhes sensíveis omitidos.")

    def test_pendencia_antiga_requer_revisao_para_admin(self):
        pendencia_legada = {"kind": "movimento_set_itens", "movimento_id": 25}
        admin = {"id": 1, "role": "ADMIN"}

        self.assertTrue(app_main.pendencia_legada_requer_revisao(pendencia_legada, admin))

    def test_usuario_comum_nao_pode_migrar_pendencia_legada(self):
        with self.assertRaisesRegex(
            app_main.LegacyPendingMigrationError,
            "Somente ADMIN",
        ):
            app_main.associar_autor_evidenciado_pendencia_legada(
                {"kind": "movimento_set_itens", "movimento_id": 25},
                7,
                {"id": 2, "role": "SUPERVISOR"},
                [{"id": 7, "username": "ana", "role": "SUPERVISOR", "origem": "responsável atual"}],
            )

    def test_usuario_sem_vinculo_com_movimento_nao_aparece_como_candidato(self):
        usuarios_por_id = app_main.montar_usuarios_por_id(
            [
                {"id": 7, "username": "ana", "role": "SUPERVISOR"},
                {"id": 9, "username": "sem_vinculo", "role": "JARDINEIRO"},
            ]
        )
        movimento = {"jardineiro_id": 7, "supervisor_id": None}

        candidatos = app_main.coletar_candidatos_autoria_legada(movimento, [], usuarios_por_id)

        self.assertEqual([candidato["id"] for candidato in candidatos], [7])

    def test_responsavel_atual_aparece_como_candidato(self):
        usuarios_por_id = app_main.montar_usuarios_por_id(
            [{"id": 7, "username": "jones", "role": "SUPERVISOR"}]
        )
        movimento = {"jardineiro_id": 7}

        candidatos = app_main.coletar_candidatos_autoria_legada(movimento, [], usuarios_por_id)

        self.assertEqual(len(candidatos), 1)
        self.assertEqual(candidatos[0]["origem"], "responsável atual")
        self.assertEqual(
            app_main.formatar_label_candidato_autoria(candidatos[0]),
            "jones — Supervisor — responsável atual",
        )

    def test_usuario_registrado_em_evento_aparece_como_candidato(self):
        usuarios_por_id = app_main.montar_usuarios_por_id(
            [{"id": 9, "username": "carlos", "role": "JARDINEIRO"}]
        )
        eventos = [{"tipo_evento": "ENTREGA_FINALIZADA", "usuario_id": 9}]

        candidatos = app_main.coletar_candidatos_autoria_legada(None, eventos, usuarios_por_id)

        self.assertEqual(len(candidatos), 1)
        self.assertEqual(candidatos[0]["id"], 9)
        self.assertEqual(candidatos[0]["origem"], "entregou o movimento")

    def test_sem_evidencia_nao_permite_associacao_a_terceiros(self):
        with self.assertRaisesRegex(
            app_main.LegacyPendingMigrationError,
            "candidato com evidência",
        ):
            app_main.associar_autor_evidenciado_pendencia_legada(
                {"kind": "movimento_set_itens", "movimento_id": 25},
                99,
                {"id": 1, "role": "ADMIN"},
                [],
            )

    def test_associacao_evidenciada_grava_metadados_e_origem(self):
        pendencia = {"kind": "movimento_set_itens", "movimento_id": 25, "itens": {"6": 1}}
        candidatos = [
            {"id": 7, "username": "ana", "role": "SUPERVISOR", "origem": "responsável atual"}
        ]

        migrada = app_main.associar_autor_evidenciado_pendencia_legada(
            pendencia,
            7,
            {"id": 1, "role": "ADMIN"},
            candidatos,
            assigned_at="2026-07-13T21:00:00-03:00",
        )

        self.assertEqual(migrada["queued_by_user_id"], 7)
        self.assertEqual(migrada["legacy_author_assigned_by"], 1)
        self.assertEqual(migrada["legacy_author_assigned_at"], "2026-07-13T21:00:00-03:00")
        self.assertEqual(
            migrada["legacy_assignment_source"],
            app_main.LEGACY_ASSIGNMENT_SOURCE_EVIDENCE,
        )
        self.assertEqual(migrada["legacy_assignment_evidence"], "responsável atual")
        self.assertEqual(migrada["queue_schema_version"], app_main.OFFLINE_QUEUE_SCHEMA_VERSION)
        self.assertNotIn("queued_by_user_id", pendencia)

    def test_associacao_evidenciada_nao_envia_antes_da_confirmacao_de_sync(self):
        candidatos = [
            {"id": 7, "username": "ana", "role": "SUPERVISOR", "origem": "responsável atual"}
        ]
        with patch.object(repo, "_request_no_queue") as request:
            app_main.associar_autor_evidenciado_pendencia_legada(
                {"kind": "movimento_set_itens", "movimento_id": 25},
                7,
                {"id": 1, "role": "ADMIN"},
                candidatos,
            )

        request.assert_not_called()

    def test_admin_so_assume_apos_justificativa(self):
        with self.assertRaisesRegex(
            app_main.LegacyPendingMigrationError,
            "Informe uma justificativa",
        ):
            app_main.assumir_responsabilidade_administrativa_pendencia_legada(
                {"kind": "movimento_set_itens", "movimento_id": 25},
                {"id": 1, "role": "ADMIN"},
                "",
            )

    def test_justificativa_vazia_e_rejeitada_mesmo_com_espacos(self):
        with self.assertRaisesRegex(
            app_main.LegacyPendingMigrationError,
            "Informe uma justificativa",
        ):
            app_main.assumir_responsabilidade_administrativa_pendencia_legada(
                {"kind": "movimento_set_itens", "movimento_id": 25},
                {"id": 1, "role": "ADMIN"},
                "   ",
            )

    def test_usuario_comum_nao_pode_assumir_responsabilidade(self):
        with self.assertRaisesRegex(
            app_main.LegacyPendingMigrationError,
            "Somente ADMIN",
        ):
            app_main.assumir_responsabilidade_administrativa_pendencia_legada(
                {"kind": "movimento_set_itens", "movimento_id": 25},
                {"id": 2, "role": "SUPERVISOR"},
                "Verifiquei manualmente o histórico da obra.",
            )

    def test_metadados_de_responsabilidade_administrativa_sao_salvos(self):
        pendencia = {"kind": "movimento_set_itens", "movimento_id": 25, "itens": {"6": 1}}

        assumida = app_main.assumir_responsabilidade_administrativa_pendencia_legada(
            pendencia,
            {"id": 1, "role": "ADMIN"},
            "Confirmado com a equipe que o movimento foi feito por mim.",
            assigned_at="2026-07-13T22:00:00-03:00",
        )

        self.assertEqual(assumida["queued_by_user_id"], 1)
        self.assertEqual(assumida["legacy_author_assigned_by"], 1)
        self.assertEqual(assumida["legacy_author_assigned_at"], "2026-07-13T22:00:00-03:00")
        self.assertEqual(
            assumida["legacy_assignment_reason"],
            "Confirmado com a equipe que o movimento foi feito por mim.",
        )
        self.assertEqual(
            assumida["legacy_assignment_source"],
            app_main.LEGACY_ASSIGNMENT_SOURCE_ADMIN_RESPONSIBILITY,
        )
        self.assertEqual(assumida["queue_schema_version"], app_main.OFFLINE_QUEUE_SCHEMA_VERSION)
        self.assertNotIn("queued_by_user_id", pendencia)

    def test_cancelar_descarte_nao_altera_fila(self):
        fila = [
            {"kind": "movimento_set_itens", "movimento_id": 25},
            {"kind": "http", "queued_by_user_id": 7},
        ]
        resultado = app_main.descartar_pendencia_legada(
            fila,
            0,
            {"id": 1, "role": "ADMIN"},
            confirmado=False,
        )

        self.assertEqual(resultado, fila)
        self.assertIsNot(resultado, fila)

    def test_descarte_legado_exige_confirmacao(self):
        fila = [{"kind": "movimento_set_itens", "movimento_id": 25}]
        cancelado = app_main.descartar_pendencia_legada(
            fila,
            0,
            {"id": 1, "role": "ADMIN"},
            confirmado=False,
        )
        confirmado = app_main.descartar_pendencia_legada(
            fila,
            0,
            {"id": 1, "role": "ADMIN"},
            confirmado=True,
        )

        self.assertEqual(cancelado, fila)
        self.assertEqual(confirmado, [])

    def test_pendencia_nova_nao_entra_no_fluxo_legado(self):
        pendencia_nova = {
            "kind": "movimento_set_itens",
            "movimento_id": 25,
            "queued_by_user_id": 7,
        }

        self.assertFalse(
            app_main.pendencia_legada_requer_revisao(
                pendencia_nova,
                {"id": 1, "role": "ADMIN"},
            )
        )
        with self.assertRaisesRegex(
            app_main.LegacyPendingMigrationError,
            "já possui identificação",
        ):
            app_main.associar_autor_evidenciado_pendencia_legada(
                pendencia_nova,
                1,
                {"id": 1, "role": "ADMIN"},
                [{"id": 1, "username": "admin", "role": "ADMIN", "origem": "responsável atual"}],
            )


class PackagingEntryPointTests(unittest.TestCase):
    def test_packaging_uses_main_not_bk(self):
        with open("Checklist_Jardinagem.spec", encoding="utf-8") as spec:
            contents = spec.read()

        self.assertIn("['main.py']", contents)
        self.assertNotIn("['BK.py']", contents)


if __name__ == "__main__":
    unittest.main()
