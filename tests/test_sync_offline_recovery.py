# tests/test_sync_offline_recovery.py
import unittest
from unittest.mock import Mock, patch

import requests

import main as app_main
import repo


def resposta_api(status_code, payload, text=""):
    resposta = Mock(status_code=status_code, text=text)
    resposta.json.return_value = payload
    return resposta


class SyncMovimentoSaveAndFinalizeTests(unittest.TestCase):
    def test_400_de_entregas_com_movimento_ja_fechado_e_tratado_como_sucesso(self):
        item = {
            "movimento_id": 42,
            "entregas": {1: 2},
            "observacao": None,
            "justificativa_falta": None,
        }
        resposta_entregas_400 = resposta_api(
            400, {"detail": "Esse movimento não está aberto."}
        )
        resposta_aberto_null = resposta_api(200, None)

        with patch.object(
            repo,
            "_request_no_queue",
            side_effect=[resposta_entregas_400, resposta_aberto_null],
        ) as request:
            ok, pendente = repo._sync_movimento_save_and_finalize(item)

        self.assertTrue(ok)
        self.assertIsNone(pendente)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[1].args[0], "GET")
        self.assertTrue(request.call_args_list[1].args[1].endswith("/movimentos/aberto/42"))

    def test_400_de_entregas_com_movimento_ainda_aberto_continua_como_falha(self):
        item = {
            "movimento_id": 42,
            "entregas": {1: 999},
            "observacao": None,
            "justificativa_falta": None,
        }
        resposta_entregas_400 = resposta_api(
            400,
            {"detail": "A coleta/devolucao da ferramenta 1 nao pode exceder o saldo nao transferido (3)."},
        )
        resposta_aberto_dict = resposta_api(200, {"id": 42, "status": "ABERTO"})

        with patch.object(
            repo,
            "_request_no_queue",
            side_effect=[resposta_entregas_400, resposta_aberto_dict],
        ):
            ok, pendente = repo._sync_movimento_save_and_finalize(item)

        self.assertFalse(ok)
        self.assertIsNotNone(pendente)
        self.assertIn("saldo", pendente["last_error"])

    def test_400_do_finalizar_com_movimento_ja_fechado_e_tratado_como_sucesso(self):
        item = {
            "movimento_id": 7,
            "entregas": {},
            "observacao": "ok",
            "justificativa_falta": None,
        }
        resposta_entregas_200 = resposta_api(200, {"ok": True})
        resposta_finalizar_400 = resposta_api(
            400, {"detail": "Esse movimento nao esta aberto."}
        )
        resposta_aberto_null = resposta_api(200, None)

        with patch.object(
            repo,
            "_request_no_queue",
            side_effect=[resposta_entregas_200, resposta_finalizar_400, resposta_aberto_null],
        ) as request:
            ok, pendente = repo._sync_movimento_save_and_finalize(item)

        self.assertTrue(ok)
        self.assertIsNone(pendente)
        self.assertEqual(request.call_count, 3)

    def test_falha_de_rede_na_checagem_de_estado_nunca_assume_sucesso(self):
        item = {
            "movimento_id": 42,
            "entregas": {1: 2},
            "observacao": None,
            "justificativa_falta": None,
        }
        resposta_entregas_400 = resposta_api(
            400, {"detail": "Esse movimento não está aberto."}
        )

        def side_effect(method, url, **kwargs):
            if url.endswith("/entregas"):
                return resposta_entregas_400
            raise requests.exceptions.ConnectionError("sem rede")

        with patch.object(repo, "_request_no_queue", side_effect=side_effect):
            ok, pendente = repo._sync_movimento_save_and_finalize(item)

        self.assertFalse(ok)
        self.assertIsNotNone(pendente)


class ProcessarFilaSincronizacaoTests(unittest.TestCase):
    def test_item_permanentemente_quebrado_nao_bloqueia_itens_de_outros_movimentos(self):
        fila = [
            {"kind": "movimento_set_itens", "movimento_id": 1},
            {"kind": "movimento_save_and_finalize", "movimento_id": 2},
            {"kind": "movimento_set_itens", "movimento_id": 3},
        ]

        def sync_fn(item):
            if item["movimento_id"] == 2:
                return False, {**item, "last_error": "erro simulado"}
            return True, None

        resultado = app_main.processar_fila_sincronizacao(fila, sync_fn, max_tentativas=10)

        self.assertEqual(resultado["ok_count"], 2)
        self.assertEqual(resultado["fail_count"], 1)
        self.assertEqual(len(resultado["nova_fila"]), 1)
        self.assertEqual(resultado["nova_fila"][0]["movimento_id"], 2)

    def test_apos_esgotar_tentativas_item_vai_para_revisao_manual_e_para_de_ser_tentado(self):
        item_quebrado = {"kind": "movimento_save_and_finalize", "movimento_id": 99}
        sync_fn = Mock(
            side_effect=lambda item: (False, {**item, "last_error": "sempre falha"})
        )

        fila = [item_quebrado]
        for _ in range(app_main.SYNC_MAX_TENTATIVAS_ANTES_REVISAO):
            resultado = app_main.processar_fila_sincronizacao(fila, sync_fn)
            fila = resultado["nova_fila"]

        self.assertEqual(sync_fn.call_count, app_main.SYNC_MAX_TENTATIVAS_ANTES_REVISAO)
        self.assertEqual(len(fila), 1)
        self.assertTrue(fila[0]["needs_manual_review"])
        self.assertTrue(fila[0]["_review_id"])
        self.assertEqual(resultado["travados_count"], 1)

        chamadas_antes = sync_fn.call_count
        resultado_extra = app_main.processar_fila_sincronizacao(fila, sync_fn)
        self.assertEqual(sync_fn.call_count, chamadas_antes)
        self.assertEqual(len(resultado_extra["nova_fila"]), 1)
        self.assertTrue(resultado_extra["nova_fila"][0]["needs_manual_review"])

    def test_dois_itens_do_mesmo_movimento_respeitam_ordem_quando_o_primeiro_falha(self):
        item_a = {"kind": "movimento_set_itens", "movimento_id": 5, "etapa": "itens"}
        item_b = {"kind": "movimento_save_and_finalize", "movimento_id": 5, "etapa": "finalizar"}
        fila = [item_a, item_b]

        sync_fn = Mock(return_value=(False, {**item_a, "last_error": "falhou"}))

        resultado = app_main.processar_fila_sincronizacao(fila, sync_fn, max_tentativas=10)

        sync_fn.assert_called_once()
        self.assertEqual(sync_fn.call_args[0][0]["etapa"], "itens")
        self.assertEqual(len(resultado["nova_fila"]), 2)
        self.assertEqual(resultado["nova_fila"][1]["etapa"], "finalizar")
        self.assertNotIn("sync_attempts", resultado["nova_fila"][1])

    def test_fluxo_normal_sem_falhas_sincroniza_tudo(self):
        fila = [
            {"kind": "movimento_set_itens", "movimento_id": 1},
            {"kind": "movimento_save_and_finalize", "movimento_id": 2},
            {"kind": "http", "method": "POST", "url": "https://api/x"},
        ]
        sync_fn = Mock(return_value=(True, None))

        resultado = app_main.processar_fila_sincronizacao(fila, sync_fn)

        self.assertEqual(resultado["ok_count"], 3)
        self.assertEqual(resultado["fail_count"], 0)
        self.assertEqual(resultado["travados_count"], 0)
        self.assertEqual(resultado["nova_fila"], [])
        self.assertEqual(sync_fn.call_count, 3)


class AcoesDisponiveisPendenciaTravadaTests(unittest.TestCase):
    def test_admin_pode_descartar(self):
        acoes = app_main.acoes_disponiveis_pendencia_travada(
            {"id": 1, "username": "admin1", "role": "ADMIN"}
        )
        self.assertIn("tentar_novamente", acoes)
        self.assertIn("descartar", acoes)

    def test_supervisor_nao_pode_descartar_mas_pode_tentar_novamente(self):
        acoes = app_main.acoes_disponiveis_pendencia_travada(
            {"id": 2, "username": "sup1", "role": "SUPERVISOR"}
        )
        self.assertIn("tentar_novamente", acoes)
        self.assertNotIn("descartar", acoes)

    def test_jardineiro_nao_pode_descartar(self):
        acoes = app_main.acoes_disponiveis_pendencia_travada(
            {"id": 3, "username": "jard1", "role": "JARDINEIRO"}
        )
        self.assertNotIn("descartar", acoes)

    def test_usuario_ausente_nao_pode_descartar(self):
        acoes = app_main.acoes_disponiveis_pendencia_travada(None)
        self.assertEqual(acoes, ["tentar_novamente"])


if __name__ == "__main__":
    unittest.main()
