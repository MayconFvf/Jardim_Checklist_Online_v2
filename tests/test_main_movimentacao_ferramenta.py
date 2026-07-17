import unittest
import inspect
from unittest.mock import Mock, patch

import main as app_main
import repo


def resposta_api(status_code, payload, text=""):
    resposta = Mock(status_code=status_code, text=text)
    resposta.json.return_value = payload
    return resposta


class ResponsaveisAtivosFallbackTests(unittest.TestCase):
    def test_404_em_responsaveis_ativos_usa_jardineiros_ativos(self):
        jardineiros = [
            {"id": 7, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
        ]
        respostas = [
            resposta_api(404, {"detail": "Not Found"}),
            resposta_api(200, jardineiros),
        ]

        with patch.object(repo, "_request_no_queue", side_effect=respostas) as request:
            resultado = repo.listar_responsaveis_ativos(
                {"id": 2, "role": "SUPERVISOR"}
            )

        self.assertEqual(resultado, jardineiros)
        self.assertEqual(request.call_count, 2)
        self.assertTrue(request.call_args_list[0].args[1].endswith("/responsaveis/ativos"))
        self.assertTrue(request.call_args_list[1].args[1].endswith("/jardineiros/ativos"))
        self.assertEqual(
            [item["id"] for item in app_main.normalizar_lista_responsaveis(resultado)],
            [7],
        )

    def test_outro_erro_nao_faz_fallback_silencioso(self):
        resposta = resposta_api(500, {"detail": "Falha interna"})

        with patch.object(repo, "_request_no_queue", return_value=resposta) as request:
            with self.assertRaisesRegex(Exception, "^Falha interna$"):
                repo.listar_responsaveis_ativos({"id": 2, "role": "SUPERVISOR"})

        request.assert_called_once()


class MovimentacaoFerramentaUiHelpersTests(unittest.TestCase):
    def test_tipos_de_movimentacao_mantem_mesmos_valores_internos(self):
        self.assertEqual(
            [chave for chave, _ in app_main.MOVIMENTACAO_TIPO_OPTIONS],
            [
                "TRANSFERIR",
                "DEVOLVER_ESTOQUE",
                "ALTERAR_DESTINO",
                "ALTERAR_RESPONSAVEL_DESTINO",
            ],
        )

    def test_lista_inclui_jardineiro_e_supervisor_ativos(self):
        responsaveis = app_main.normalizar_lista_responsaveis(
            [
                {"id": 5, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
                {"id": 2, "nome": "Carlos", "role": "SUPERVISOR", "ativo": 1},
            ]
        )

        self.assertEqual(
            [app_main.formatar_label_responsavel(item) for item in responsaveis],
            ["Carlos — Supervisor", "Jones — Jardineiro"],
        )

    def test_lista_nao_inclui_admin_inativo_sem_id_valido_ou_duplicado(self):
        responsaveis = app_main.normalizar_lista_responsaveis(
            [
                {"id": 1, "nome": "Alice", "role": "ADMIN", "ativo": 1},
                {"id": 2, "nome": "Carlos", "role": "SUPERVISOR", "ativo": 0},
                {"id": None, "nome": "Sem ID", "role": "JARDINEIRO", "ativo": 1},
                {"id": 7, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
                {"id": 7, "nome": "Jones repetido", "role": "JARDINEIRO", "ativo": 1},
            ]
        )

        self.assertEqual([item["id"] for item in responsaveis], [7])

    def test_nomes_iguais_com_ids_diferentes_nao_quebram_selecao(self):
        responsaveis = app_main.normalizar_lista_responsaveis(
            [
                {"id": 5, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
                {"id": 8, "nome": "Jones", "role": "SUPERVISOR", "ativo": 1},
            ]
        )
        mapa = {item["id"]: item for item in responsaveis}

        selecionado_id, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            "8",
            mapa,
            5,
        )

        self.assertEqual(selecionado_id, 8)
        self.assertIsNone(erro)

    def test_troca_para_o_proprio_responsavel_e_bloqueada(self):
        mapa = {
            5: {"id": 5, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
            8: {"id": 8, "nome": "Carlos", "role": "SUPERVISOR", "ativo": 1},
        }

        selecionado_id, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            "5",
            mapa,
            5,
        )

        self.assertIsNone(selecionado_id)
        self.assertEqual(erro, "Selecione um responsável diferente do atual.")

    def test_sem_responsaveis_disponiveis_retorna_mensagem_clara(self):
        selecionado_id, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            None,
            {},
            5,
        )

        self.assertIsNone(selecionado_id)
        self.assertEqual(erro, app_main.MOVIMENTACAO_SEM_RESPONSAVEIS_MSG)


class MovimentacaoFerramentaFluxoColetaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def test_quantidade_zero_mantem_botao_desabilitado(self):
        self.assertFalse(app_main.botao_movimentacao_item_habilitado(0, 5))

    def test_saldo_zero_inicia_quantidade_zero(self):
        self.assertEqual(app_main.limitar_quantidade_selecionada(1, 0), 0)

    def test_saldo_zero_bloqueia_movimentacao_e_botao_mais(self):
        self.assertFalse(app_main.botao_movimentacao_item_habilitado(1, 0))
        self.assertIn(
            "disabled=maximo_selecao <= 0 or qtd_entregue_atual >= maximo_selecao",
            self.main_source,
        )

    def test_quantidade_selecionada_nunca_supera_saldo(self):
        self.assertEqual(app_main.limitar_quantidade_selecionada(8, 3), 3)
        self.assertEqual(app_main.limitar_quantidade_selecionada(2, 3), 2)

    def test_quantidade_um_habilita_botao(self):
        self.assertTrue(app_main.botao_movimentacao_item_habilitado(1, 5))

    def test_voltar_para_zero_desabilita_novamente(self):
        estados = [
            app_main.botao_movimentacao_item_habilitado(qtd, 5)
            for qtd in (0, 1, 0)
        ]
        self.assertEqual(estados, [False, True, False])

    def test_alteracao_em_outro_item_nao_habilita_botao_errado(self):
        quantidades = {10: 0, 20: 1}
        self.assertFalse(app_main.botao_movimentacao_item_habilitado(quantidades[10], 5))
        self.assertTrue(app_main.botao_movimentacao_item_habilitado(quantidades[20], 5))

    def test_clique_habilitado_abre_modal_diretamente(self):
        inicio = self.main_source.index("def make_movimentar(item_local: dict):")
        fim = self.main_source.index("btn_movimentar_item = None", inicio)
        fluxo_clique = self.main_source[inicio:fim]
        self.assertIn("abrir_dialogo_movimentar_ferramenta(", fluxo_clique)
        self.assertNotIn("on_salvar_entrega", fluxo_clique)
        self.assertNotIn("carregar_entrega_value", fluxo_clique)

    def test_dialogo_antigo_nao_e_mais_criado(self):
        self.assertNotIn("Alterações da coleta não salvas", self.main_source)
        self.assertNotIn("Salvar e continuar", self.main_source)
        self.assertNotIn("Descartar e continuar", self.main_source)

    def test_quantidade_inicial_do_modal_corresponde_a_selecionada(self):
        self.assertIn(
            'movimentacao_quantidade.value = str(quantidade_selecionada)',
            self.main_source,
        )

    def test_quantidade_maior_que_selecionada_e_bloqueada(self):
        erro = app_main.erro_limite_quantidade_movimentacao(3, 2, 10)
        self.assertEqual(erro, "A quantidade não pode superar a quantidade selecionada de 2.")

    def test_quantidade_maior_que_saldo_e_bloqueada(self):
        erro = app_main.erro_limite_quantidade_movimentacao(6, 8, 5)
        self.assertEqual(erro, "A quantidade não pode superar o saldo atual de 5.")

    def test_cancelar_nao_altera_dados(self):
        inicio = self.main_source.index("def fechar_dialogo_movimentacao(e=None):")
        fim = self.main_source.index("def obter_dados_movimentacao_validos", inicio)
        fluxo_cancelar = self.main_source[inicio:fim]
        self.assertNotIn("entrega_qtd_map", fluxo_cancelar)
        self.assertNotIn("movimentar_ferramenta(", fluxo_cancelar)

    def test_confirmar_uma_vez_possui_trava_de_requisicao_unica(self):
        inicio = self.main_source.index("def confirmar_movimentacao_apos_resumo(e=None):")
        fim = self.main_source.index("dlg_confirmacao_final_movimentacao =", inicio)
        fluxo_confirmacao = self.main_source[inicio:fim]
        self.assertIn("if not definir_envio_movimentacao(True):", fluxo_confirmacao)
        self.assertEqual(self.main_source.count("resultado = movimentar_ferramenta("), 1)

    def test_sucesso_ajusta_so_item_movimentado_e_preserva_demais(self):
        ajustadas = app_main.ajustar_quantidades_coleta_apos_movimentacao(
            {10: 3, 20: 4},
            10,
            2,
        )
        self.assertEqual(ajustadas, {10: 1, 20: 4})
        self.assertIn("invalidar_cache_apos_movimentacao", self.main_source)
        self.assertIn("render_lista_ferramentas_coleta()", self.main_source)

    def test_falha_mantem_modal_aberto_e_nao_altera_dados(self):
        inicio = self.main_source.index("def executar_movimentacao_ferramenta():")
        fim = self.main_source.index("btn_cancelar_movimentacao =", inicio)
        fluxo_requisicao = self.main_source[inicio:fim]
        bloco_falha = fluxo_requisicao[fluxo_requisicao.index("except Exception as ex:"):]
        self.assertNotIn("dlg_movimentar_ferramenta.open = False", bloco_falha)
        self.assertNotIn("entrega_qtd_map", bloco_falha)
        self.assertIn("definir_envio_movimentacao(False)", bloco_falha)


if __name__ == "__main__":
    unittest.main()
