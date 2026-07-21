import unittest
import inspect
from unittest.mock import Mock, patch

import main as app_main
import repo
from backend import main as backend_main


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
            ["DEVOLVER_ESTOQUE", "TRANSFERIR"],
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

    def test_lista_inclui_admin_ativo_mas_nao_inativo_sem_id_valido_ou_duplicado(self):
        responsaveis = app_main.normalizar_lista_responsaveis(
            [
                {"id": 1, "nome": "Alice", "role": "ADMIN", "ativo": 1},
                {"id": 2, "nome": "Carlos", "role": "SUPERVISOR", "ativo": 0},
                {"id": None, "nome": "Sem ID", "role": "JARDINEIRO", "ativo": 1},
                {"id": 7, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
                {"id": 7, "nome": "Jones repetido", "role": "JARDINEIRO", "ativo": 1},
            ]
        )

        self.assertEqual([item["id"] for item in responsaveis], [1, 7])

    def test_admin_aparece_antes_de_supervisor_e_jardineiro(self):
        responsaveis = app_main.normalizar_lista_responsaveis(
            [
                {"id": 7, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
                {"id": 2, "nome": "Carlos", "role": "SUPERVISOR", "ativo": 1},
                {"id": 1, "nome": "Alice", "role": "ADMIN", "ativo": 1},
            ]
        )

        self.assertEqual(
            [app_main.formatar_label_responsavel(item) for item in responsaveis],
            ["Alice — Administrador", "Carlos — Supervisor", "Jones — Jardineiro"],
        )

    def test_nomes_iguais_com_ids_diferentes_nao_quebram_selecao(self):
        responsaveis = app_main.normalizar_lista_responsaveis(
            [
                {"id": 5, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
                {"id": 8, "nome": "Jones", "role": "SUPERVISOR", "ativo": 1},
            ]
        )
        mapa = {item["id"]: item for item in responsaveis}

        selecionado_id, nome_livre, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            "8",
            mapa,
            5,
        )

        self.assertEqual(selecionado_id, 8)
        self.assertIsNone(nome_livre)
        self.assertIsNone(erro)

    def test_troca_para_o_proprio_responsavel_e_bloqueada(self):
        mapa = {
            5: {"id": 5, "nome": "Jones", "role": "JARDINEIRO", "ativo": 1},
            8: {"id": 8, "nome": "Carlos", "role": "SUPERVISOR", "ativo": 1},
        }

        selecionado_id, nome_livre, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            "5",
            mapa,
            5,
        )

        self.assertIsNone(selecionado_id)
        self.assertIsNone(nome_livre)
        self.assertEqual(erro, "Selecione um responsável diferente do atual.")

    def test_sem_responsaveis_disponiveis_retorna_mensagem_clara(self):
        selecionado_id, nome_livre, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            None,
            {},
            5,
        )

        self.assertIsNone(selecionado_id)
        self.assertIsNone(nome_livre)
        self.assertEqual(erro, app_main.MOVIMENTACAO_SEM_RESPONSAVEIS_MSG)

    def test_nome_livre_e_aceito_mesmo_sem_lista_de_responsaveis_carregada(self):
        # Mesmo se a lista de cadastrados falhar/estiver vazia, o texto livre continua
        # funcionando - mesma UX de digitar o nome na abertura manual de checklist.
        selecionado_id, nome_livre, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            None,
            {},
            5,
            nome_livre="  João da Silva  ",
        )

        self.assertIsNone(selecionado_id)
        self.assertEqual(nome_livre, "João da Silva")
        self.assertIsNone(erro)

    def test_nome_livre_tem_precedencia_sobre_selecao_da_lista(self):
        mapa = {8: {"id": 8, "nome": "Carlos", "role": "SUPERVISOR", "ativo": 1}}

        selecionado_id, nome_livre, erro = app_main.validar_novo_responsavel_movimentacao(
            "TRANSFERIR",
            "8",
            mapa,
            5,
            nome_livre="Novo nome digitado",
        )

        self.assertIsNone(selecionado_id)
        self.assertEqual(nome_livre, "Novo nome digitado")
        self.assertIsNone(erro)

    def test_tipo_que_nao_exige_responsavel_ignora_nome_livre(self):
        selecionado_id, nome_livre, erro = app_main.validar_novo_responsavel_movimentacao(
            "DEVOLVER_ESTOQUE",
            None,
            {},
            5,
            nome_livre="Alguém",
        )

        self.assertIsNone(selecionado_id)
        self.assertIsNone(nome_livre)
        self.assertIsNone(erro)


class MensagemSucessoMovimentacaoTests(unittest.TestCase):
    """
    Depois que a movimentação é confirmada com sucesso, o toast deixou de mostrar um
    texto genérico e passou a diferenciar por tipo - mencionando o novo responsável na
    transferência (resolvido por id contra o mapa de responsáveis carregado, ou pelo
    texto livre digitado). Cobre também o fallback para quando o id não resolve contra
    o mapa (ex: dessincronia), pra nunca mostrar "None"/"null" pro usuário.
    """

    def test_devolucao_ao_estoque_usa_mensagem_fixa(self):
        mensagem = app_main.montar_mensagem_sucesso_movimentacao(
            "DEVOLVER_ESTOQUE", None, None, {}
        )
        self.assertEqual(mensagem, "Item devolvido ao estoque.")

    def test_transferencia_resolve_nome_pelo_id_no_mapa_de_responsaveis(self):
        mapa = {8: {"id": 8, "nome": "Carlos", "role": "SUPERVISOR"}}
        mensagem = app_main.montar_mensagem_sucesso_movimentacao(
            "TRANSFERIR", "8", None, mapa
        )
        self.assertEqual(mensagem, "Item transferido para Carlos.")

    def test_transferencia_usa_nome_livre_quando_nao_ha_id(self):
        mensagem = app_main.montar_mensagem_sucesso_movimentacao(
            "TRANSFERIR", None, "João da Silva", {}
        )
        self.assertEqual(mensagem, "Item transferido para João da Silva.")

    def test_transferencia_prefere_nome_livre_mesmo_se_id_tambem_vier(self):
        mapa = {8: {"id": 8, "nome": "Carlos", "role": "SUPERVISOR"}}
        mensagem = app_main.montar_mensagem_sucesso_movimentacao(
            "TRANSFERIR", "8", "Nome digitado", mapa
        )
        self.assertEqual(mensagem, "Item transferido para Nome digitado.")

    def test_transferencia_com_id_nao_encontrado_no_mapa_usa_fallback_generico(self):
        mensagem = app_main.montar_mensagem_sucesso_movimentacao(
            "TRANSFERIR", "999", None, {8: {"id": 8, "nome": "Carlos"}}
        )
        self.assertEqual(mensagem, "Item transferido para o novo responsável.")

    def test_transferencia_sem_id_e_sem_nome_usa_fallback_generico(self):
        mensagem = app_main.montar_mensagem_sucesso_movimentacao(
            "TRANSFERIR", None, None, {}
        )
        self.assertEqual(mensagem, "Item transferido para o novo responsável.")

    def test_mensagem_e_montada_na_confirmacao_e_lida_na_execucao(self):
        main_source = inspect.getsource(app_main.main)
        inicio = main_source.index("def obter_dados_movimentacao_validos() -> dict | None:")
        fim = main_source.index("def executar_movimentacao_ferramenta():", inicio)
        fluxo_validacao = main_source[inicio:fim]
        # Precisa ser calculada aqui - com o diálogo ainda aberto e
        # movimentacao_ferramenta_state["responsaveis"] intacto - e não só depois que a
        # resposta da API chegar (nesse ponto o estado já pode ter sido resetado por
        # uma nova abertura do diálogo).
        self.assertIn("mensagem_sucesso = montar_mensagem_sucesso_movimentacao(", fluxo_validacao)
        self.assertIn('"mensagem_sucesso": mensagem_sucesso,', fluxo_validacao)

        inicio_execucao = main_source.index("def executar_movimentacao_ferramenta():")
        fim_execucao = main_source.index("btn_cancelar_movimentacao =", inicio_execucao)
        fluxo_execucao = main_source[inicio_execucao:fim_execucao]
        self.assertIn(
            'mensagem = dados.get("mensagem_sucesso") or "Movimentação da ferramenta concluída com sucesso."',
            fluxo_execucao,
        )
        self.assertIn("toast(mensagem)", fluxo_execucao)

    def test_bloco_de_erro_e_fechamento_do_dialogo_nao_foram_alterados(self):
        # Regressão: a nova mensagem de sucesso não pode mexer no caminho de erro
        # (que precisa continuar mostrando toast vermelho e mantendo o diálogo aberto)
        # nem no fechamento do diálogo no sucesso, que já funcionava.
        main_source = inspect.getsource(app_main.main)
        inicio = main_source.index("def executar_movimentacao_ferramenta():")
        fim = main_source.index("btn_cancelar_movimentacao =", inicio)
        fluxo_execucao = main_source[inicio:fim]
        self.assertIn("dlg_movimentar_ferramenta.open = False", fluxo_execucao)
        bloco_falha = fluxo_execucao[fluxo_execucao.index("except Exception as ex:"):]
        self.assertNotIn("dlg_movimentar_ferramenta.open = False", bloco_falha)
        self.assertIn('toast(f"Não foi possível movimentar a ferramenta: {ex}", error=True)', bloco_falha)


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

    def test_troca_de_responsavel_exige_observacao_preenchida(self):
        inicio = self.main_source.index("def obter_dados_movimentacao_validos() -> dict | None:")
        fim = self.main_source.index("def executar_movimentacao_ferramenta():", inicio)
        fluxo_validacao = self.main_source[inicio:fim]
        self.assertIn(
            'if tipo_movimentacao_exige_responsavel(tipo) and not observacao:',
            fluxo_validacao,
        )
        self.assertIn(
            'toast("Informe o motivo da troca de responsável.", error=True)',
            fluxo_validacao,
        )
        # A observação só pode ser lida depois de calculada, e a checagem de
        # responsável precisa vir antes (mesmo padrão da checagem de devolução).
        self.assertLess(
            fluxo_validacao.index('observacao = (movimentacao_observacao.value or "").strip()'),
            fluxo_validacao.index('if tipo_movimentacao_exige_responsavel(tipo) and not observacao:'),
        )


class EditarPedidoIncluiMovimentoTransferidoTests(unittest.TestCase):
    """
    O gap 3c introduziu uma exceção em "Editar Pedido" (Entr.) para permitir editar
    direto um movimento criado por transferência (movimento_criado_por_transferencia=
    True) mesmo já liberado_para_coleta=True - mas isso fazia o mesmo checklist
    aparecer simultaneamente em Entr. e em Col. (Col. só olha liberado_para_coleta,
    sem exceção nenhuma). Revertido: liberado_para_coleta=True esconde de Entr. sem
    exceção, igual a qualquer outra entrega encerrada. Para editar um checklist criado
    por transferência agora é obrigatório "Reabrir Entrega" primeiro (que já limpa as
    duas flags juntas) - ele some de Col. e volta a aparecer em Entr., nunca nas duas
    ao mesmo tempo. A flag movimento_criado_por_transferencia continua sendo gravada/
    limpa (não foi removida), só não é mais lida em lugar nenhum.
    """

    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def test_dropdown_editar_pedido_esconde_qualquer_entrega_ja_liberada(self):
        inicio = self.main_source.index("def render_dropdown_abertos():")
        fim = self.main_source.index("def on_retomar(e):", inicio)
        fluxo_dropdown_abertos = self.main_source[inicio:fim]
        self.assertIn(
            "if movimento_liberado_para_coleta(mid_mv):\n                continue",
            fluxo_dropdown_abertos,
        )
        self.assertNotIn("movimento_criado_por_transferencia", fluxo_dropdown_abertos)

    def test_assinatura_auto_refresh_do_dropdown_abertos_sem_excecao(self):
        inicio = self.main_source.index(
            "def movimentos_filtrados_para_entrega_visual(movimentos: list[dict]) -> list[dict]:"
        )
        fim = self.main_source.index("def atualizar_auto_refresh_ferramentas():", inicio)
        fluxo_assinatura = self.main_source[inicio:fim]
        self.assertIn(
            "if movimento_liberado_para_coleta(mid_mv):\n                continue",
            fluxo_assinatura,
        )
        self.assertNotIn("movimento_criado_por_transferencia", fluxo_assinatura)

    def test_movimento_criado_por_transferencia_fica_como_codigo_morto_mas_nao_e_removido(self):
        # Combinado explicitamente: a função/cache continuam existindo (não remover),
        # só não devem mais ser lidos em nenhum filtro de dropdown.
        self.assertIn(
            "def movimento_criado_por_transferencia(movimento_id: int) -> bool:",
            self.main_source,
        )
        self.assertIn(
            "def marcar_movimento_criado_por_transferencia(movimento_id: int, criado: bool = True):",
            self.main_source,
        )
        self.assertEqual(
            self.main_source.count("movimento_criado_por_transferencia(mid_mv)"),
            0,
        )

    def test_aba_entrega_devolucao_continua_exigindo_liberado_para_coleta(self):
        # Regressão: a aba de Entrega/devolução (onde fica o botão de troca) deve
        # continuar só mostrando movimentos já liberados — esse comportamento não
        # deve ser afetado pelo ajuste do dropdown "Editar Pedido".
        self.assertIn(
            'elif not movimento_liberado_para_coleta(mid_mv):\n                motivo_oculto = "nao_liberado_para_coleta"',
            self.main_source,
        )

    def test_transferencia_marca_liberado_para_coleta_e_criado_por_transferencia(self):
        inicio = self.main_source.index(
            "def atualizar_telas_apos_movimentacao(resultado, contexto: str, movimento_visual: dict | None):"
        )
        fim = self.main_source.index("def definir_envio_movimentacao(enviando: bool):", inicio)
        fluxo_pos_movimentacao = self.main_source[inicio:fim]
        self.assertIn(
            "marcar_movimento_liberado_para_coleta(movimento_destino_id, True)",
            fluxo_pos_movimentacao,
        )
        self.assertIn(
            "marcar_movimento_criado_por_transferencia(movimento_destino_id, True)",
            fluxo_pos_movimentacao,
        )

    def test_flag_de_transferencia_e_limpa_em_todos_os_pontos_que_limpam_liberado_para_coleta(self):
        # Toda vez que marcar_movimento_liberado_para_coleta(..., False) roda, a nova
        # flag precisa ser limpa junto para não ficar "grudada" indefinidamente. Isso
        # não deve valer para as chamadas True do fluxo normal de "Encerrar entrega"
        # (on_encerrar_coleta), que não devem marcar movimento_criado_por_transferencia.
        ocorrencias_liberado_false = self.main_source.count(
            "marcar_movimento_liberado_para_coleta(int(mid), False)"
        ) + self.main_source.count("marcar_movimento_liberado_para_coleta(int(movimento_id), False)")
        ocorrencias_transferencia_false = self.main_source.count(
            "marcar_movimento_criado_por_transferencia(int(mid), False)"
        ) + self.main_source.count("marcar_movimento_criado_por_transferencia(int(movimento_id), False)")
        self.assertEqual(ocorrencias_transferencia_false, ocorrencias_liberado_false)
        self.assertEqual(ocorrencias_liberado_false, 7)

        # As chamadas True do encerramento normal (sem transferência) não devem
        # setar a flag de transferência.
        self.assertEqual(
            self.main_source.count("marcar_movimento_liberado_para_coleta(int(mid), True)"),
            2,
        )
        self.assertNotIn("marcar_movimento_criado_por_transferencia(int(mid), True)", self.main_source)


class RecalcularStatusAposTransferenciaTests(unittest.TestCase):
    """
    Transferir uma ferramenta a partir do detalhe de um checklist já finalizado (ex:
    PENDENTE por falta de rastreio de destino) deixava o status congelado - a
    transferência resolvia a pendência de fato (qtd_transferida_saida cobre o saldo),
    mas o selo OK/PENDENTE do histórico só é gravado uma vez, na finalização, e nunca
    mais recalculado sozinho. Agora, logo depois de uma transferência bem-sucedida
    partindo do detalhe (contexto="detalhe"), o app chama recalcular_status_movimento
    para o movimento de ORIGEM. O destino nunca precisa disso - ele nasce/permanece
    ABERTO na transferência (recalcular um ABERTO prematuramente quebraria
    "Finalizar" depois, já que essa rota exige status='ABERTO'). A chamada é
    best-effort: falha não pode travar nem reverter a transferência já confirmada.
    """

    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def _fluxo_pos_movimentacao(self):
        inicio = self.main_source.index(
            "def atualizar_telas_apos_movimentacao(resultado, contexto: str, movimento_visual: dict | None):"
        )
        fim = self.main_source.index("def definir_envio_movimentacao(enviando: bool):", inicio)
        return self.main_source[inicio:fim]

    def test_recalcula_apenas_na_transferencia_partindo_do_detalhe(self):
        fluxo = self._fluxo_pos_movimentacao()
        self.assertIn(
            'if contexto == "detalhe" and tipo_confirmado == "TRANSFERIR":',
            fluxo,
        )
        self.assertIn(
            "recalcular_status_movimento(movimento_origem_id, user=usuario)",
            fluxo,
        )

    def test_falha_no_recalculo_e_engolida_sem_travar_o_fluxo(self):
        fluxo = self._fluxo_pos_movimentacao()
        inicio_bloco = fluxo.index(
            'if contexto == "detalhe" and tipo_confirmado == "TRANSFERIR":'
        )
        fim_bloco = fluxo.index("render_dropdown_abertos()", inicio_bloco)
        bloco_recalculo = fluxo[inicio_bloco:fim_bloco]
        self.assertIn("try:", bloco_recalculo)
        self.assertIn("except Exception as ex:", bloco_recalculo)
        # Não pode reverter nem re-lançar - só logar e seguir; o resto da função
        # (render_dropdown_abertos, render_lista_ferramentas_coleta etc.) continua
        # rodando normalmente depois desse bloco, esteja o try/except no que ele
        # tratar como falha ou não.
        self.assertNotIn("raise", bloco_recalculo)

    def test_destino_nao_e_recalculado(self):
        fluxo = self._fluxo_pos_movimentacao()
        self.assertNotIn("recalcular_status_movimento(movimento_destino_id", fluxo)
        self.assertEqual(fluxo.count("recalcular_status_movimento("), 1)


class ItemTransferidoSomenteLeituraNaEntregaTests(unittest.TestCase):
    """
    Um item recebido por transferência (qtd_transferida_entrada > 0) não pode ser
    editado/removido pela tela Entr. - o backend já bloqueia isso em
    DELETE /movimentos/{id}/itens/{fid} (409 "possui devolucao, transferencia ou
    historico estruturado"). Antes a UI não sabia disso e deixava o usuário tentar
    mexer, batendo nesse erro sem explicação. Agora o item aparece somente leitura,
    com selo, e nem entra no loop que chama
    definir_item_coletado/remover_item_movimento no "Encerrar entrega".
    """

    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def test_carregar_qtds_do_banco_registra_itens_transferidos(self):
        inicio = self.main_source.index("def carregar_qtds_do_banco(movimento_id: int):")
        fim = self.main_source.index('def limpar_estado_coleta(status_msg: str = "")', inicio)
        fluxo = self.main_source[inicio:fim]
        self.assertIn("entrega_itens_transferidos.clear()", fluxo)
        self.assertIn("entrega_itens_transferidos[fid] = qtd_transferida_entrada", fluxo)

    def test_item_transferido_esconde_botoes_e_mostra_selo(self):
        inicio = self.main_source.index("def render_lista_ferramentas_coleta():")
        fim = self.main_source.index("def aplicar_busca_coleta(e=None):", inicio)
        fluxo = self.main_source[inicio:fim]
        self.assertIn(
            "somente_leitura = int(entrega_itens_transferidos.get(fid, 0)) > 0",
            fluxo,
        )
        self.assertIn("Recebido por transferência", fluxo)
        self.assertIn(
            "if somente_leitura:\n                controles_linha.append(qtd_txt)",
            fluxo,
        )
        self.assertIn(
            "ft.IconButton(icon=ft.Icons.REMOVE, on_click=make_minus(fid, qtd_txt)),",
            fluxo,
        )

    def test_encerrar_entrega_filtra_itens_transferidos_antes_de_salvar(self):
        inicio = self.main_source.index("def on_encerrar_coleta(e):")
        fim = self.main_source.index("btn_encerrar.on_click = on_encerrar_coleta", inicio)
        fluxo = self.main_source[inicio:fim]
        self.assertIn("if int(entrega_itens_transferidos.get(fid, 0)) <= 0", fluxo)
        self.assertIn("for fid, qtd in itens_para_salvar.items():", fluxo)
        self.assertNotIn("for fid, qtd in itens_atuais.items():", fluxo)

    def test_validacao_de_ao_menos_1_item_usa_lista_completa_nao_filtrada(self):
        # Regressão: se um movimento reaberto só tem o item transferido (intocado) e
        # nada novo foi adicionado, "Encerrar entrega" ainda precisa funcionar - a
        # checagem de "pelo menos 1 item" tem que rodar ANTES do filtro, sobre
        # itens_atuais (não itens_para_salvar, que ficaria vazio nesse caso).
        inicio = self.main_source.index("def on_encerrar_coleta(e):")
        fim = self.main_source.index("btn_encerrar.on_click = on_encerrar_coleta", inicio)
        fluxo = self.main_source[inicio:fim]
        indice_validacao = fluxo.index(
            "if not any(int(qtd) > 0 for qtd in itens_atuais.values()):"
        )
        indice_filtro = fluxo.index("itens_para_salvar = {")
        self.assertLess(indice_validacao, indice_filtro)

    def test_cache_snapshot_continua_usando_itens_completos(self):
        # O cache local (usado pra exibição offline) precisa continuar refletindo
        # TODOS os itens, incluindo o transferido - só a chamada à API é que pula ele.
        inicio = self.main_source.index("def on_encerrar_coleta(e):")
        fim = self.main_source.index("btn_encerrar.on_click = on_encerrar_coleta", inicio)
        fluxo = self.main_source[inicio:fim]
        self.assertEqual(
            fluxo.count(
                'cache_movimento_snapshot(int(mid), nome_jardineiro_atual, usuario["username"], itens_atuais)'
            ),
            2,
        )

    def test_entrega_itens_transferidos_e_limpo_em_todos_os_resets_relevantes(self):
        # 5 pontos precisam limpar isso junto com qtd_map: carregar_qtds_do_banco,
        # limpar_estado_coleta, on_iniciar_coleta (ramos offline_draft e server) e
        # limpar_telas_fluxo_completo - senão o selo/bloqueio de uma entrega antiga
        # vaza pra próxima. (_legacy_on_encerrar_coleta_obsoleto é código morto sem
        # uso e não precisa espelhar isso.)
        self.assertEqual(
            self.main_source.count("entrega_itens_transferidos.clear()"),
            5,
        )
        self.assertIn("_legacy_on_encerrar_coleta_obsoleto", self.main_source)


class RegularizarItemComMotivoTests(unittest.TestCase):
    """
    Cobre o gap 3 (ferramenta que ficou para trás): a rota /regularizar já suporta
    data + motivo, mas o frontend não coletava o motivo nem exibia. Estes testes
    travam o diálogo obrigatório de motivo e a exibição de regularizado_obs.
    """

    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def test_confirmar_regularizacao_bloqueia_sem_motivo_preenchido(self):
        inicio = self.main_source.index("def confirmar_regularizar_item(e=None):")
        fim = self.main_source.index("dlg_regularizar_item = ft.AlertDialog(", inicio)
        fluxo_confirmar = self.main_source[inicio:fim]
        self.assertIn('if not motivo:', fluxo_confirmar)
        self.assertIn(
            'toast("Informe o motivo/justificativa antes de regularizar.", error=True)',
            fluxo_confirmar,
        )
        self.assertIn("return", fluxo_confirmar)
        # A chamada real à API só pode acontecer depois da validação do motivo.
        self.assertLess(
            fluxo_confirmar.index("if not motivo:"),
            fluxo_confirmar.index("res = regularizar_item("),
        )

    def test_confirmar_regularizacao_envia_motivo_como_observacao(self):
        inicio = self.main_source.index("def confirmar_regularizar_item(e=None):")
        fim = self.main_source.index("dlg_regularizar_item = ft.AlertDialog(", inicio)
        fluxo_confirmar = self.main_source[inicio:fim]
        self.assertIn("observacao=motivo", fluxo_confirmar)

    def test_botoes_regularizar_abrem_dialogo_em_vez_de_chamar_api_direto(self):
        # Os dois pontos onde o botão "Regularizar" existe devem abrir o diálogo de
        # motivo, não chamar regularizar_item diretamente.
        ocorrencias_make_reg = self.main_source.count(
            "def make_reg(mv_id_local: int, fid_local: int, mv_local: dict):"
        )
        self.assertEqual(ocorrencias_make_reg, 2)
        # 1 definição da função + 2 chamadas (uma por botão "Regularizar").
        self.assertEqual(self.main_source.count("abrir_dialogo_regularizar_item("), 3)
        self.assertEqual(self.main_source.count("on_sucesso=_on_sucesso,"), 2)
        self.assertEqual(self.main_source.count("res = regularizar_item("), 1)

    def test_motivo_aparece_no_historico_do_item_junto_com_a_data(self):
        self.assertEqual(self.main_source.count('f"Motivo: {reg_obs}"'), 2)
        self.assertEqual(self.main_source.count('it.get("regularizado_obs")'), 2)

    def test_evento_de_regularizacao_no_backend_inclui_motivo(self):
        fonte_backend = inspect.getsource(backend_main.regularizar_item)
        self.assertIn("if observacao:", fonte_backend)
        self.assertIn('detalhe_regularizacao = f"{detalhe_regularizacao} Motivo: {observacao}."', fonte_backend)


class NovoResponsavelDropdownTests(unittest.TestCase):
    """
    "Novo responsável" já foi Dropdown/DropdownM2, virou lista de itens clicáveis
    (construída do zero a cada carregamento, mesmo padrão de entrega_list) enquanto a
    causa da "caixa cinza" não estava clara, e voltou a ser Dropdown depois que
    descobrimos que a causa era o dropdown de TIPO usar on_change (que não existe de
    verdade em ft.Dropdown - só on_select). Validado antes em
    teste_dropdown_responsavel_isolado.py (não apagar esse arquivo). Estes testes
    travam a arquitetura em Dropdown atual.
    """

    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def test_dropdown_m2_antigo_nao_existe_mais(self):
        self.assertNotIn("ft.DropdownM2(", self.main_source)
        self.assertNotIn("ft.dropdownm2.Option(", self.main_source)

    def test_container_com_dropdown_esta_na_arvore_do_dialogo(self):
        inicio = self.main_source.index("dlg_movimentar_ferramenta = ft.BottomSheet(")
        fim = self.main_source.index("if dlg_movimentar_ferramenta not in page.overlay:", inicio)
        fluxo_dialogo = self.main_source[inicio:fim]
        self.assertIn("movimentacao_novo_responsavel_container,", fluxo_dialogo)

    def test_dropdown_nasce_vazio_e_desabilitado(self):
        inicio = self.main_source.index("movimentacao_novo_responsavel_dropdown = ft.Dropdown(")
        fim = self.main_source.index(")", inicio)
        fluxo_declaracao = self.main_source[inicio:fim]
        self.assertIn("options=[]", fluxo_declaracao)
        self.assertIn("disabled=True", fluxo_declaracao)

    def test_options_excluem_responsavel_atual(self):
        inicio = self.main_source.index(
            "def construir_options_novo_responsavel("
        )
        fim = self.main_source.index("def selecionar_novo_responsavel_dropdown(", inicio)
        fluxo_construir_options = self.main_source[inicio:fim]
        self.assertIn(
            "if responsavel_atual_id is None or int(responsavel[\"id\"]) != responsavel_atual_id",
            fluxo_construir_options,
        )
        # A key da Option precisa ser string (Dropdown.value vem como string do Flet).
        self.assertIn('str(int(responsavel["id"]))', fluxo_construir_options)

    def test_options_usam_o_mesmo_estilo_solido_do_dropdown_de_tipo(self):
        inicio = self.main_source.index("def construir_options_novo_responsavel(")
        fim = self.main_source.index("def selecionar_novo_responsavel_dropdown(", inicio)
        fluxo_construir_options = self.main_source[inicio:fim]
        self.assertIn("style=estilo_opcao_dropdown_movimentacao()", fluxo_construir_options)
        self.assertNotIn("overlay_color", fluxo_construir_options)

    def test_mensagem_de_lista_vazia_usa_constante_existente(self):
        inicio = self.main_source.index("movimentacao_novo_responsavel_mensagem = ft.Text(")
        fim = self.main_source.index(")", inicio)
        self.assertIn("MOVIMENTACAO_SEM_RESPONSAVEIS_MSG", self.main_source[inicio:fim])
        inicio_atualizar = self.main_source.index("def atualizar_campos_dialogo_movimentacao(e=None):")
        fim_atualizar = self.main_source.index("def ", inicio_atualizar + 10)
        fluxo_atualizar = self.main_source[inicio_atualizar:fim_atualizar]
        self.assertIn("movimentacao_novo_responsavel_mensagem.visible", fluxo_atualizar)

    def test_visibilidade_continua_condicionada_ao_tipo(self):
        inicio = self.main_source.index("def atualizar_campos_dialogo_movimentacao(e=None):")
        fim = self.main_source.index("def ", inicio + 10)
        fluxo_atualizar = self.main_source[inicio:fim]
        self.assertIn(
            "movimentacao_novo_responsavel_container.visible = tipo_movimentacao_exige_responsavel(tipo)",
            fluxo_atualizar,
        )

    def test_dropdown_usa_on_select_nao_on_change(self):
        inicio = self.main_source.index("def construir_options_novo_responsavel(")
        fim = self.main_source.index("def atualizar_resumo_operacao_movimentacao():", inicio)
        fluxo_wiring = self.main_source[inicio:fim]
        self.assertIn(
            "movimentacao_novo_responsavel_dropdown.on_select = selecionar_novo_responsavel_dropdown",
            fluxo_wiring,
        )
        self.assertNotIn("movimentacao_novo_responsavel_dropdown.on_change", self.main_source)

    def test_selecao_no_dropdown_atualiza_resumo(self):
        inicio = self.main_source.index("def selecionar_novo_responsavel_dropdown(e=None):")
        fim = self.main_source.index("def alterar_nome_livre_novo_responsavel(", inicio)
        fluxo_selecionar = self.main_source[inicio:fim]
        self.assertIn("atualizar_resumo_operacao_movimentacao()", fluxo_selecionar)
        self.assertIn("page.update()", fluxo_selecionar)

    def test_validacao_e_resumo_leem_value_do_dropdown(self):
        self.assertIn(
            "movimentacao_novo_responsavel_dropdown.value,",
            self.main_source,
        )
        self.assertIn(
            "int(movimentacao_novo_responsavel_dropdown.value or 0) or None",
            self.main_source,
        )
        self.assertNotIn("movimentacao_novo_responsavel_estado", self.main_source)

    def test_carregamento_continua_em_thread_separada(self):
        inicio = self.main_source.index("def abrir_dialogo_movimentar_ferramenta(")
        fim = self.main_source.index("def limpar_estado_entrega(", inicio)
        fluxo_abrir = self.main_source[inicio:fim]
        self.assertIn("def carregar_responsaveis_em_thread():", fluxo_abrir)
        self.assertIn("page.run_thread(carregar_responsaveis_em_thread)", fluxo_abrir)
        self.assertIn("construir_options_novo_responsavel(", fluxo_abrir)

    def test_thread_popula_options_e_pre_seleciona_primeira(self):
        inicio = self.main_source.index("def carregar_responsaveis_em_thread():")
        fim = self.main_source.index("page.run_thread(carregar_responsaveis_em_thread)", inicio)
        fluxo_thread = self.main_source[inicio:fim]
        self.assertIn(
            "movimentacao_novo_responsavel_dropdown.options = opcoes_novo_responsavel",
            fluxo_thread,
        )
        self.assertIn(
            "opcoes_novo_responsavel[0].key if opcoes_novo_responsavel else None",
            fluxo_thread,
        )

    def test_carregamento_com_sucesso_reabilita_container_e_o_proprio_dropdown(self):
        # Regressão: reabilitar só o Container não bastava - o próprio Dropdown tinha
        # disabled=True fixado na criação e nada resetava para False, deixando-o com
        # aparência "apagada"/travado (sem seta, sem abrir) mesmo depois do
        # carregamento terminar com sucesso e popular as options.
        inicio = self.main_source.index("def carregar_responsaveis_em_thread():")
        fim = self.main_source.index("page.run_thread(carregar_responsaveis_em_thread)", inicio)
        fluxo_thread = self.main_source[inicio:fim]
        self.assertIn("movimentacao_novo_responsavel_container.disabled = False", fluxo_thread)
        self.assertIn("movimentacao_novo_responsavel_dropdown.disabled = False", fluxo_thread)

    def test_reabertura_reseta_dropdown_para_vazio_e_desabilitado(self):
        inicio = self.main_source.index(
            "# Estado de carregamento do dropdown de responsável - precisa vir DEPOIS de"
        )
        fim = self.main_source.index("def carregar_responsaveis_em_thread():", inicio)
        fluxo_reset = self.main_source[inicio:fim]
        self.assertIn("movimentacao_novo_responsavel_dropdown.options = []", fluxo_reset)
        self.assertIn("movimentacao_novo_responsavel_dropdown.value = None", fluxo_reset)
        self.assertIn("movimentacao_novo_responsavel_container.disabled = True", fluxo_reset)


class NovoResponsavelNomeLivreUiTests(unittest.TestCase):
    """
    Com a simplificação para 2 tipos de movimentação, TRANSFERIR passou a aceitar um
    nome livre no campo "Novo responsável" (mesmo padrão do campo de nome da abertura
    manual de checklist), além do dropdown de cadastrados. Os dois são mutuamente
    exclusivos: selecionar no dropdown limpa o texto livre e vice-versa.
    """

    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def test_campo_nome_livre_existe_no_container(self):
        inicio = self.main_source.index("movimentacao_novo_responsavel_container = ft.Container(")
        fim = self.main_source.index("movimentacao_destino = ft.TextField(", inicio)
        fluxo_container = self.main_source[inicio:fim]
        self.assertIn("movimentacao_novo_responsavel_nome_livre,", fluxo_container)

    def test_selecionar_no_dropdown_limpa_o_nome_livre(self):
        inicio = self.main_source.index("def selecionar_novo_responsavel_dropdown(e=None):")
        fim = self.main_source.index("def alterar_nome_livre_novo_responsavel(", inicio)
        fluxo_selecionar = self.main_source[inicio:fim]
        self.assertIn('movimentacao_novo_responsavel_nome_livre.value = ""', fluxo_selecionar)

    def test_digitar_nome_livre_limpa_selecao_do_dropdown(self):
        inicio = self.main_source.index("def alterar_nome_livre_novo_responsavel(e=None):")
        fim = self.main_source.index("movimentacao_novo_responsavel_nome_livre.on_change =", inicio)
        fluxo_alterar = self.main_source[inicio:fim]
        self.assertIn("movimentacao_novo_responsavel_dropdown.value = None", fluxo_alterar)

    def test_validacao_recebe_nome_livre_do_campo_de_texto(self):
        inicio = self.main_source.index("def obter_dados_movimentacao_validos() -> dict | None:")
        fim = self.main_source.index("def executar_movimentacao_ferramenta():", inicio)
        fluxo_validacao = self.main_source[inicio:fim]
        self.assertIn(
            "nome_livre=movimentacao_novo_responsavel_nome_livre.value,",
            fluxo_validacao,
        )

    def test_nome_livre_e_encaminhado_para_a_api(self):
        inicio = self.main_source.index("def executar_movimentacao_ferramenta():")
        fim = self.main_source.index("btn_cancelar_movimentacao =", inicio)
        fluxo_execucao = self.main_source[inicio:fim]
        self.assertIn('novo_responsavel_nome=dados["novo_responsavel_nome"],', fluxo_execucao)

    def test_destino_passa_a_ser_obrigatorio_na_transferencia(self):
        self.assertTrue(app_main.tipo_movimentacao_exige_destino("TRANSFERIR"))
        self.assertFalse(app_main.tipo_movimentacao_exige_destino("DEVOLVER_ESTOQUE"))


class DropdownMovimentacaoTipoUsaOnSelectTests(unittest.TestCase):
    """
    ft.Dropdown nessa versão do Flet (baseado no widget Material 3 DropdownMenu) não
    tem propriedade on_change - o evento de troca de seleção se chama on_select.
    Atribuir on_change não dá erro (a classe aceita atributo solto), só nunca é
    chamado pela runtime - por isso atualizar_campos_dialogo_movimentacao nunca
    rodava de novo quando o usuário trocava o tipo com o diálogo já aberto (a lista
    de responsável ficava "grudada" no estado da abertura). Trava aqui para essa
    regressão não passar despercebida de novo - assertIn no código-fonte sozinho não
    pega bug de nome de evento errado, por isso o segundo teste também confirma
    contra o pacote flet instalado.
    """

    @classmethod
    def setUpClass(cls):
        cls.main_source = inspect.getsource(app_main.main)

    def test_movimentacao_tipo_usa_on_select_nao_on_change(self):
        self.assertIn(
            "movimentacao_tipo.on_select = atualizar_campos_dialogo_movimentacao",
            self.main_source,
        )
        self.assertNotIn(
            "movimentacao_tipo.on_change = atualizar_campos_dialogo_movimentacao",
            self.main_source,
        )

    def test_dropdown_real_do_flet_nao_tem_on_change(self):
        # Confirma contra o pacote flet instalado (não só contra o texto do
        # código-fonte) que ft.Dropdown não expõe on_change - só on_select.
        import dataclasses

        import flet as ft

        campos = {f.name for f in dataclasses.fields(ft.Dropdown(options=[ft.dropdown.Option("a", "a")]))}
        self.assertIn("on_select", campos)
        self.assertNotIn("on_change", campos)


if __name__ == "__main__":
    unittest.main()
