import unittest
import inspect
from unittest.mock import patch

from fastapi import HTTPException

from backend import main as backend_main


class SaldoVinculadoItemTests(unittest.TestCase):
    def test_saldo_inclui_transferencias_de_entrada_e_saida(self):
        item = {
            "qtd_coletada": 10,
            "qtd_transferida_entrada": 4,
            "qtd_entregue": 3,
            "qtd_transferida_saida": 2,
        }

        self.assertEqual(backend_main._saldo_vinculado_item(item), 9)

    def test_saldo_trata_campos_ausentes_e_nulos_como_zero(self):
        self.assertEqual(backend_main._saldo_vinculado_item(None), 0)
        self.assertEqual(
            backend_main._saldo_vinculado_item(
                {
                    "qtd_coletada": "5",
                    "qtd_transferida_entrada": None,
                    "qtd_entregue": "2",
                }
            ),
            3,
        )


class PermissaoAuditoriaAdminTests(unittest.TestCase):
    class CursorEvento:
        def __init__(self):
            self.inserts = []
            self.proximo_id = 1
            self.ultimo_evento = None

        def execute(self, sql, params=None):
            sql_normalizado = " ".join(sql.split())
            if "INSERT INTO movimentos_eventos" in sql_normalizado:
                self.inserts.append((sql_normalizado, params))
                self.ultimo_evento = {
                    "id": self.proximo_id,
                    "movimento_id": params[0],
                    "tipo_evento": params[1],
                    "usuario_id": params[2],
                    "usuario_nome": params[3],
                    "criado_em": f"2026-07-14 0{self.proximo_id}:00:00",
                    "detalhes": params[4],
                    "ferramenta_evento_id": params[5],
                    "usuario_role": params[6],
                }
                self.proximo_id += 1

        def fetchone(self):
            return self.ultimo_evento

    def test_adm2_pode_alterar_pedido_criado_por_adm1(self):
        backend_main.require_admin_or_supervisor(
            {"id": 2, "username": "ADM2", "role": "ADMIN"}
        )
        fonte = inspect.getsource(backend_main.movimentar_ferramenta_individual)
        self.assertNotIn("supervisor_id", fonte)
        self.assertNotIn("criado_por_id", fonte)

    def test_criador_original_nao_e_sobrescrito_e_evento_registra_adm2(self):
        cursor = self.CursorEvento()
        evento = backend_main._registrar_evento_movimento_tx(
            cursor,
            25,
            "PEDIDO_EDITADO",
            {"id": 2, "username": "ADM2", "role": "ADMIN"},
            "Quantidade alterada.",
        )

        sql = cursor.inserts[0][0]
        self.assertNotIn("UPDATE movimentos", sql)
        self.assertEqual(evento["usuario_id"], 2)
        self.assertEqual(evento["usuario_nome"], "ADM2")
        self.assertEqual(evento["usuario_role"], "ADMIN")

    def test_adm1_pode_finalizar_e_historico_preserva_tres_autores(self):
        cursor = self.CursorEvento()
        backend_main._registrar_evento_movimento_tx(
            cursor,
            25,
            "PEDIDO_CRIADO",
            {"id": 1, "username": "ADM1", "role": "ADMIN"},
            "Pedido criado.",
        )
        backend_main._registrar_evento_movimento_tx(
            cursor,
            25,
            "PEDIDO_EDITADO",
            {"id": 2, "username": "ADM2", "role": "ADMIN"},
            "Pedido alterado.",
        )
        backend_main._registrar_evento_movimento_tx(
            cursor,
            25,
            "COLETA_FINALIZADA",
            {"id": 1, "username": "ADM1", "role": "ADMIN"},
            "Pedido finalizado.",
        )

        self.assertEqual(
            [(item[1][1], item[1][2], item[1][3]) for item in cursor.inserts],
            [
                ("PEDIDO_CRIADO", 1, "ADM1"),
                ("PEDIDO_EDITADO", 2, "ADM2"),
                ("COLETA_FINALIZADA", 1, "ADM1"),
            ],
        )

    def test_usuario_nao_admin_mantem_restricao(self):
        with self.assertRaises(HTTPException) as raised:
            backend_main.require_admin_or_supervisor(
                {"id": 9, "username": "jardineiro", "role": "JARDINEIRO"}
            )
        self.assertEqual(raised.exception.status_code, 403)

    def test_admin_inativo_nao_pode_alterar(self):
        with patch.object(
            backend_main,
            "_load_user_session",
            side_effect=HTTPException(status_code=403, detail="Usuário desativado."),
        ):
            with self.assertRaises(HTTPException) as raised:
                backend_main.require_user(2, "ADMIN")
        self.assertEqual(raised.exception.status_code, 403)


class IntegridadeTransferenciaAuditoriaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fonte = inspect.getsource(backend_main.movimentar_ferramenta_individual)
        cls.fonte_entrada = inspect.getsource(backend_main._adicionar_entrada_transferida_tx)

    def test_transferencia_reduz_saldo_origem_e_destino_recebe_ferramenta(self):
        self.assertIn("qtd_transferida_saida=qtd_transferida_saida+%s", self.fonte)
        self.assertIn("qtd_transferida_entrada", self.fonte_entrada)
        self.assertIn("quantidade=quantidade", self.fonte)

    def test_ferramenta_nao_some_do_historico_original(self):
        self.assertNotIn("DELETE FROM movimentos_itens", self.fonte)
        self.assertIn("ferramenta_evento_id=ferramenta_evento_id", self.fonte)
        self.assertGreaterEqual(self.fonte.count("_registrar_evento_movimento_tx("), 2)

    def test_transferencia_nao_duplica_nem_devolve_estoque(self):
        ramo_transferencia = self.fonte[
            self.fonte.index("else:\n            if tipo == \"ALTERAR_DESTINO\""):
            self.fonte.index("cur.execute(\n            \"\"\"\n            INSERT INTO movimentos_ferramentas_eventos")
        ]
        self.assertIn("qtd_transferida_saida=qtd_transferida_saida+%s", ramo_transferencia)
        self.assertIn("_adicionar_entrada_transferida_tx(", ramo_transferencia)
        self.assertNotIn("UPDATE ferramentas", ramo_transferencia)
        self.assertNotIn("qtd_entregue=qtd_entregue+%s", ramo_transferencia)

    def test_vinculo_origem_destino_e_executor_ficam_auditados(self):
        self.assertIn("movimento_origem_id, movimento_destino_id", self.fonte)
        self.assertIn("usuario_executor_id, usuario_executor_nome, usuario_executor_role", self.fonte)
        self.assertIn('user["role"]', self.fonte)


class ValidacaoMovimentarFerramentaTests(unittest.TestCase):
    @staticmethod
    def _data(**overrides):
        values = {
            "tipo_movimentacao": "TRANSFERIR",
            "quantidade": 1,
            "idempotency_key": "op-valida-1",
            "novo_responsavel_id": 22,
            "destino_novo": "Canteiro norte",
            "observacao": "Movimentação autorizada",
        }
        values.update(overrides)
        return backend_main.MovimentarFerramentaIn(**values)

    def _assert_rejeitado_antes_do_banco(self, data, detail, *, role):
        user = {"id": 7, "username": "teste", "role": role}

        with (
            patch.object(backend_main, "require_user", return_value=user) as require_user,
            patch.object(
                backend_main,
                "get_conn",
                side_effect=AssertionError("get_conn não deveria ser chamado"),
            ) as get_conn,
        ):
            with self.assertRaises(HTTPException) as raised:
                backend_main.movimentar_ferramenta_individual(
                    movimento_id=11,
                    ferramenta_id=13,
                    data=data,
                    x_user_id=7,
                    x_role=role,
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail, detail)
        require_user.assert_called_once_with(7, role)
        get_conn.assert_not_called()

    def test_rejeita_tipo_invalido_antes_do_banco(self):
        self._assert_rejeitado_antes_do_banco(
            self._data(tipo_movimentacao="RETIRAR"),
            "Tipo de movimentacao invalido.",
            role="ADMIN",
        )

    def test_rejeita_quantidade_nao_positiva_antes_do_banco(self):
        for quantidade, role in ((0, "SUPERVISOR"), (-3, "ADMIN")):
            with self.subTest(quantidade=quantidade, role=role):
                self._assert_rejeitado_antes_do_banco(
                    self._data(quantidade=quantidade),
                    "A quantidade deve ser maior que zero.",
                    role=role,
                )

    def test_rejeita_idempotencia_ausente_antes_do_banco(self):
        for idempotency_key in ("", "   "):
            with self.subTest(idempotency_key=repr(idempotency_key)):
                self._assert_rejeitado_antes_do_banco(
                    self._data(idempotency_key=idempotency_key),
                    "Informe a chave de idempotencia da movimentacao.",
                    role="SUPERVISOR",
                )

    def test_rejeita_idempotencia_longa_antes_do_banco(self):
        self._assert_rejeitado_antes_do_banco(
            self._data(idempotency_key="x" * 201),
            "Chave de idempotencia invalida.",
            role="ADMIN",
        )

    def test_exige_observacao_para_devolucao_antes_do_banco(self):
        self._assert_rejeitado_antes_do_banco(
            self._data(
                tipo_movimentacao="DEVOLVER_ESTOQUE",
                novo_responsavel_id=None,
                destino_novo=None,
                observacao="   ",
            ),
            "A observacao e obrigatoria para devolver ao estoque.",
            role="SUPERVISOR",
        )

    def test_exige_destino_nos_tipos_aplicaveis_antes_do_banco(self):
        cases = (
            ("ALTERAR_DESTINO", None, "ADMIN"),
            ("ALTERAR_RESPONSAVEL_DESTINO", 22, "SUPERVISOR"),
        )
        for tipo, novo_responsavel_id, role in cases:
            with self.subTest(tipo=tipo, role=role):
                self._assert_rejeitado_antes_do_banco(
                    self._data(
                        tipo_movimentacao=tipo,
                        novo_responsavel_id=novo_responsavel_id,
                        destino_novo="   ",
                    ),
                    "Informe o novo destino/local.",
                    role=role,
                )

    def test_exige_novo_responsavel_nos_tipos_aplicaveis_antes_do_banco(self):
        cases = (
            ("TRANSFERIR", "Canteiro sul", "ADMIN"),
            ("ALTERAR_RESPONSAVEL_DESTINO", "Canteiro sul", "SUPERVISOR"),
        )
        for tipo, destino, role in cases:
            with self.subTest(tipo=tipo, role=role):
                self._assert_rejeitado_antes_do_banco(
                    self._data(
                        tipo_movimentacao=tipo,
                        novo_responsavel_id=None,
                        destino_novo=destino,
                    ),
                    "Informe o novo responsavel.",
                    role=role,
                )


class ResponsaveisAtivosEndpointTests(unittest.TestCase):
    class Cursor:
        def __init__(self):
            self.executed_sql = []

        def execute(self, sql, params=None):
            self.executed_sql.append((" ".join(sql.split()), params))

        def fetchall(self):
            return [
                {"id": 1, "username": "Alice", "role": "ADMIN"},
                {"id": 2, "username": "Carlos", "role": "SUPERVISOR"},
                {"id": 5, "username": "Jones", "role": "JARDINEIRO"},
            ]

    class Connection:
        def __init__(self):
            self.cursor_instance = ResponsaveisAtivosEndpointTests.Cursor()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def cursor(self, cursor_factory=None):
            return self.cursor_instance

    def test_endpoint_lista_admins_supervisores_e_jardineiros_ativos_sem_dados_sensiveis(self):
        user = {"id": 41, "role": "SUPERVISOR", "username": "ana"}
        conn = self.Connection()

        with (
            patch.object(backend_main, "require_user", return_value=user) as require_user,
            patch.object(backend_main, "require_admin_or_supervisor") as require_role,
            patch.object(backend_main, "get_conn", return_value=conn),
        ):
            result = backend_main.listar_responsaveis_ativos(x_user_id=41, x_role="SUPERVISOR")

        self.assertEqual(
            result,
            [
                {"id": 1, "username": "Alice", "role": "ADMIN"},
                {"id": 2, "username": "Carlos", "role": "SUPERVISOR"},
                {"id": 5, "username": "Jones", "role": "JARDINEIRO"},
            ],
        )
        require_user.assert_called_once_with(41, "SUPERVISOR")
        require_role.assert_called_once_with(user)
        sql = conn.cursor_instance.executed_sql[0][0]
        self.assertIn("SELECT id, username, role FROM usuarios", sql)
        self.assertIn("role IN ('SUPERVISOR', 'JARDINEIRO', 'ADMIN')", sql)
        self.assertIn("ativo=1", sql)
        self.assertIn("ORDER BY LOWER(username), id", sql)
        self.assertNotIn("senha", sql.lower())
        self.assertTrue(all("senha" not in item for item in result))
        self.assertNotIn("token", sql.lower())


class MovimentacaoMesmoNomeTests(unittest.TestCase):
    class Cursor:
        def __init__(self):
            self.last_sql = ""

        def execute(self, sql, params=None):
            self.last_sql = " ".join(sql.split())

        def fetchone(self):
            if "SELECT id, jardineiro_id, jardineiro_nome, status FROM movimentos" in self.last_sql:
                return {"id": 11, "jardineiro_id": 5, "jardineiro_nome": "Jones", "status": "ABERTO"}
            if "SELECT id, nome, ativo FROM ferramentas" in self.last_sql:
                return {"id": 13, "nome": "Tesoura", "ativo": 1}
            if "SELECT id, qtd_coletada, qtd_transferida_entrada, qtd_entregue," in self.last_sql:
                return {
                    "id": 21,
                    "qtd_coletada": 1,
                    "qtd_transferida_entrada": 0,
                    "qtd_entregue": 0,
                    "qtd_transferida_saida": 0,
                    "destino_atual": "Canteiro A",
                }
            if "SELECT id, username, role, ativo FROM usuarios" in self.last_sql:
                return {"id": 22, "username": "Jones", "role": "SUPERVISOR", "ativo": 1}
            return None

        def fetchall(self):
            return []

    class Connection:
        def __init__(self):
            self.cursor_instance = MovimentacaoMesmoNomeTests.Cursor()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def cursor(self, cursor_factory=None):
            return self.cursor_instance

    def test_mesmo_nome_com_id_diferente_nao_e_bloqueado_no_backend(self):
        user = {"id": 7, "username": "teste", "role": "SUPERVISOR"}
        conn = self.Connection()
        data = backend_main.MovimentarFerramentaIn(
            tipo_movimentacao="TRANSFERIR",
            quantidade=1,
            idempotency_key="op-mesmo-nome",
            novo_responsavel_id=22,
            destino_novo="Canteiro B",
            observacao="Troca de responsável",
        )

        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "require_admin_or_supervisor"),
            patch.object(backend_main, "get_conn", return_value=conn),
            patch.object(backend_main, "_buscar_evento_ferramenta_por_idempotencia_tx", return_value=None),
            patch.object(
                backend_main,
                "_buscar_movimento_compativel_tx",
                side_effect=RuntimeError("sentinela-pos-validacao"),
            ) as buscar_movimento_compativel,
        ):
            with self.assertRaisesRegex(RuntimeError, "sentinela-pos-validacao"):
                backend_main.movimentar_ferramenta_individual(
                    movimento_id=11,
                    ferramenta_id=13,
                    data=data,
                    x_user_id=7,
                    x_role="SUPERVISOR",
                )

        buscar_movimento_compativel.assert_called_once()


class NovoResponsavelNomeLivreTests(unittest.TestCase):
    """
    TRANSFERIR passou a aceitar um nome livre (sem cadastro) além do id, mesmo
    mecanismo já usado na criação manual de checklist (POST /movimentos): tenta casar
    por username e, se achar exatamente um usuário ativo, vincula o id automaticamente;
    senão grava o nome digitado com id nulo.
    """

    class Cursor:
        def __init__(self, usuarios_encontrados):
            self.last_sql = ""
            self._usuarios_encontrados = usuarios_encontrados

        def execute(self, sql, params=None):
            self.last_sql = " ".join(sql.split())

        def fetchone(self):
            if "SELECT id, jardineiro_id, jardineiro_nome, status FROM movimentos" in self.last_sql:
                return {"id": 11, "jardineiro_id": 5, "jardineiro_nome": "Jones", "status": "ABERTO"}
            if "SELECT id, nome, ativo FROM ferramentas" in self.last_sql:
                return {"id": 13, "nome": "Tesoura", "ativo": 1}
            if "SELECT id, qtd_coletada, qtd_transferida_entrada, qtd_entregue," in self.last_sql:
                return {
                    "id": 21,
                    "qtd_coletada": 1,
                    "qtd_transferida_entrada": 0,
                    "qtd_entregue": 0,
                    "qtd_transferida_saida": 0,
                    "destino_atual": "Canteiro A",
                }
            return None

        def fetchall(self):
            if "role IN ('JARDINEIRO', 'SUPERVISOR', 'ADMIN')" in self.last_sql:
                return self._usuarios_encontrados
            return []

    class Connection:
        def __init__(self, usuarios_encontrados):
            self.cursor_instance = NovoResponsavelNomeLivreTests.Cursor(usuarios_encontrados)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def cursor(self, cursor_factory=None):
            return self.cursor_instance

    def _executar_ate_buscar_movimento_compativel(self, *, nome_livre, usuarios_encontrados):
        user = {"id": 7, "username": "teste", "role": "SUPERVISOR"}
        conn = self.Connection(usuarios_encontrados)
        data = backend_main.MovimentarFerramentaIn(
            tipo_movimentacao="TRANSFERIR",
            quantidade=1,
            idempotency_key="op-nome-livre",
            novo_responsavel_nome=nome_livre,
            destino_novo="Canteiro B",
            observacao="Sem cadastro ainda",
        )

        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "require_admin_or_supervisor"),
            patch.object(backend_main, "get_conn", return_value=conn),
            patch.object(backend_main, "_buscar_evento_ferramenta_por_idempotencia_tx", return_value=None),
            patch.object(
                backend_main,
                "_buscar_movimento_compativel_tx",
                side_effect=RuntimeError("sentinela-pos-resolucao"),
            ) as buscar_movimento_compativel,
        ):
            with self.assertRaisesRegex(RuntimeError, "sentinela-pos-resolucao"):
                backend_main.movimentar_ferramenta_individual(
                    movimento_id=11,
                    ferramenta_id=13,
                    data=data,
                    x_user_id=7,
                    x_role="SUPERVISOR",
                )

        return buscar_movimento_compativel

    def test_nome_sem_match_e_gravado_com_id_nulo(self):
        buscar_movimento_compativel = self._executar_ate_buscar_movimento_compativel(
            nome_livre="Fulano sem cadastro",
            usuarios_encontrados=[],
        )

        kwargs = buscar_movimento_compativel.call_args.kwargs
        self.assertIsNone(kwargs["responsavel_id"])
        self.assertEqual(kwargs["responsavel_nome"], "Fulano sem cadastro")

    def test_nome_com_match_unico_vincula_id_automaticamente(self):
        buscar_movimento_compativel = self._executar_ate_buscar_movimento_compativel(
            nome_livre="Jones",
            usuarios_encontrados=[{"id": 22, "username": "Jones", "role": "SUPERVISOR", "ativo": 1}],
        )

        kwargs = buscar_movimento_compativel.call_args.kwargs
        self.assertEqual(kwargs["responsavel_id"], 22)
        self.assertEqual(kwargs["responsavel_nome"], "Jones")

    def test_transferir_sem_id_e_sem_nome_e_rejeitado_antes_do_banco(self):
        user = {"id": 7, "username": "teste", "role": "ADMIN"}
        data = backend_main.MovimentarFerramentaIn(
            tipo_movimentacao="TRANSFERIR",
            quantidade=1,
            idempotency_key="op-sem-responsavel",
            destino_novo="Canteiro B",
            observacao="Troca de responsável",
        )

        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(
                backend_main,
                "get_conn",
                side_effect=AssertionError("get_conn não deveria ser chamado"),
            ) as get_conn,
        ):
            with self.assertRaises(HTTPException) as raised:
                backend_main.movimentar_ferramenta_individual(
                    movimento_id=11,
                    ferramenta_id=13,
                    data=data,
                    x_user_id=7,
                    x_role="ADMIN",
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail, "Informe o novo responsavel.")
        get_conn.assert_not_called()


class RecalcularStatusMovimentoPermissaoTests(unittest.TestCase):
    """
    /movimentos/{id}/recalcular foi relaxado de require_admin para
    require_admin_or_supervisor - mesmo padrão de permissão de
    movimentar_ferramenta_individual, já que o recálculo é consequência direta de uma
    transferência e quem pode transferir precisa poder disparar esse recálculo.
    """

    class Cursor:
        def __init__(self):
            self.last_sql = ""

        def execute(self, sql, params=None):
            self.last_sql = " ".join(sql.split())

        def fetchone(self):
            if "SELECT id, status FROM movimentos WHERE id=%s" in self.last_sql:
                return {"id": 26, "status": "PENDENTE"}
            return None

        def fetchall(self):
            if "FROM movimentos_itens" in self.last_sql:
                return [
                    {
                        "qtd_coletada": 1,
                        "qtd_transferida_entrada": 0,
                        "qtd_entregue": 0,
                        "qtd_transferida_saida": 1,
                        "regularizado_em": None,
                    }
                ]
            return []

    class Connection:
        def __init__(self):
            self.cursor_instance = RecalcularStatusMovimentoPermissaoTests.Cursor()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def cursor(self, cursor_factory=None):
            return self.cursor_instance

        def commit(self):
            pass

    def test_supervisor_pode_chamar_recalcular(self):
        user = {"id": 7, "username": "ana", "role": "SUPERVISOR"}
        conn = self.Connection()
        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "get_conn", return_value=conn),
            patch.object(backend_main, "_registrar_evento_movimento_tx"),
        ):
            resultado = backend_main.recalcular_status_movimento(
                movimento_id=26, x_user_id=7, x_role="SUPERVISOR"
            )

        # Todos os itens têm saldo zerado (transferência já registrada em
        # qtd_transferida_saida) - o checklist volta a ser OK, não mais PENDENTE.
        self.assertEqual(resultado, {"status": "OK"})

    def test_admin_continua_podendo_chamar_recalcular(self):
        user = {"id": 1, "username": "admin", "role": "ADMIN"}
        conn = self.Connection()
        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(backend_main, "get_conn", return_value=conn),
            patch.object(backend_main, "_registrar_evento_movimento_tx"),
        ):
            resultado = backend_main.recalcular_status_movimento(
                movimento_id=26, x_user_id=1, x_role="ADMIN"
            )
        self.assertEqual(resultado, {"status": "OK"})

    def test_jardineiro_continua_bloqueado(self):
        user = {"id": 9, "username": "jardineiro", "role": "JARDINEIRO"}
        with (
            patch.object(backend_main, "require_user", return_value=user),
            patch.object(
                backend_main,
                "get_conn",
                side_effect=AssertionError("get_conn não deveria ser chamado"),
            ) as get_conn,
        ):
            with self.assertRaises(HTTPException) as raised:
                backend_main.recalcular_status_movimento(
                    movimento_id=26, x_user_id=9, x_role="JARDINEIRO"
                )

        self.assertEqual(raised.exception.status_code, 403)
        get_conn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
