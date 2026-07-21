import unittest
from unittest.mock import Mock, patch

import repo


class _ResponseStub:
    def __init__(self, status_code, data, text=""):
        self.status_code = status_code
        self._data = data
        self.text = text

    def json(self):
        return self._data


class RepoMovimentacaoFerramentaTests(unittest.TestCase):
    def setUp(self):
        self.user = {
            "id": 41,
            "role": "SUPERVISOR",
            "username": "ana",
        }

    def test_listar_jardineiros_ativos_usa_request_sem_fila_e_headers(self):
        jardineiros = [
            {"id": 7, "username": "joao"},
            {"id": 9, "username": "maria"},
        ]
        response = _ResponseStub(200, jardineiros)

        with (
            patch.object(repo, "_request_no_queue", return_value=response) as request_no_queue,
            patch.object(repo, "_request") as request_com_fila,
        ):
            result = repo.listar_jardineiros_ativos(user=self.user)

        self.assertEqual(result, jardineiros)
        request_no_queue.assert_called_once_with(
            "GET",
            f"{repo.API_BASE_URL}/jardineiros/ativos",
            headers={
                "accept": "application/json",
                "x-user-id": "41",
                "x-role": "SUPERVISOR",
                "x-username": "ana",
            },
        )
        request_com_fila.assert_not_called()

    def test_listar_jardineiros_ativos_falha_temporaria_nao_enfileira(self):
        queue_callback = Mock()

        with (
            patch.object(
                repo,
                "_request_no_queue",
                side_effect=repo.TemporaryConnectionError("offline"),
            ) as request_no_queue,
            patch.object(repo, "_request") as request_com_fila,
            patch.object(repo, "OFFLINE_QUEUE_CB", queue_callback),
        ):
            with self.assertRaisesRegex(
                Exception,
                "^A movimentação de ferramenta exige conexão com o servidor para evitar conflito de estoque\\.$",
            ):
                repo.listar_jardineiros_ativos(user=self.user)

        request_no_queue.assert_called_once()
        request_com_fila.assert_not_called()
        queue_callback.assert_not_called()

    def test_listar_responsaveis_ativos_usa_endpoint_especifico_sem_fila(self):
        responsaveis = [
            {"id": 3, "nome": "Carlos", "role": "SUPERVISOR"},
            {"id": 7, "nome": "Jones", "role": "JARDINEIRO"},
        ]
        response = _ResponseStub(200, responsaveis)

        with (
            patch.object(repo, "_request_no_queue", return_value=response) as request_no_queue,
            patch.object(repo, "_request") as request_com_fila,
        ):
            result = repo.listar_responsaveis_ativos(user=self.user)

        self.assertEqual(result, responsaveis)
        request_no_queue.assert_called_once_with(
            "GET",
            f"{repo.API_BASE_URL}/responsaveis/ativos",
            headers={
                "accept": "application/json",
                "x-user-id": "41",
                "x-role": "SUPERVISOR",
                "x-username": "ana",
            },
        )
        request_com_fila.assert_not_called()

    def test_movimentar_ferramenta_envia_payload_headers_e_retorna_dict(self):
        api_result = {
            "movimento_id": 12,
            "ferramenta_id": 7,
            "saldo": 3,
        }
        response = _ResponseStub(200, api_result)

        with (
            patch.object(repo, "_request_no_queue", return_value=response) as request_no_queue,
            patch.object(repo, "_request") as request_com_fila,
        ):
            result = repo.movimentar_ferramenta(
                "12",
                "7",
                " transferir ",
                "2",
                novo_responsavel_id="9",
                destino_novo="  Galpão B  ",
                observacao="  Mudança de equipe  ",
                idempotency_key="  op-123  ",
                user=self.user,
            )

        self.assertEqual(result, api_result)
        request_no_queue.assert_called_once_with(
            "POST",
            f"{repo.API_BASE_URL}/movimentos/12/itens/7/movimentar",
            json={
                "tipo_movimentacao": "TRANSFERIR",
                "quantidade": 2,
                "novo_responsavel_id": 9,
                "novo_responsavel_nome": None,
                "destino_novo": "Galpão B",
                "observacao": "Mudança de equipe",
                "idempotency_key": "op-123",
            },
            headers={
                "accept": "application/json",
                "x-user-id": "41",
                "x-role": "SUPERVISOR",
                "x-username": "ana",
            },
        )
        request_com_fila.assert_not_called()

    def test_movimentar_ferramenta_envia_nome_livre_quando_nao_ha_id(self):
        response = _ResponseStub(200, {"movimento_id": 12})

        with (
            patch.object(repo, "_request_no_queue", return_value=response) as request_no_queue,
            patch.object(repo, "_request") as request_com_fila,
        ):
            repo.movimentar_ferramenta(
                12,
                7,
                "TRANSFERIR",
                1,
                novo_responsavel_nome="  João da Silva  ",
                destino_novo="Galpão B",
                observacao="Sem cadastro ainda",
                idempotency_key="op-nome-livre",
                user=self.user,
            )

        payload_enviado = request_no_queue.call_args.kwargs["json"]
        self.assertIsNone(payload_enviado["novo_responsavel_id"])
        self.assertEqual(payload_enviado["novo_responsavel_nome"], "João da Silva")
        request_com_fila.assert_not_called()

    def test_movimentar_ferramenta_falha_temporaria_nao_enfileira(self):
        queue_callback = Mock()

        with (
            patch.object(
                repo,
                "_request_no_queue",
                side_effect=repo.TemporaryConnectionError("offline"),
            ) as request_no_queue,
            patch.object(repo, "_request") as request_com_fila,
            patch.object(repo, "OFFLINE_QUEUE_CB", queue_callback),
        ):
            with self.assertRaisesRegex(
                Exception,
                "^A movimentação de ferramenta exige conexão com o servidor para evitar conflito de estoque\\.$",
            ):
                repo.movimentar_ferramenta(
                    12,
                    7,
                    "RETIRAR",
                    1,
                    idempotency_key="op-124",
                    user=self.user,
                )

        request_no_queue.assert_called_once()
        request_com_fila.assert_not_called()
        queue_callback.assert_not_called()

    def test_movimentar_ferramenta_rejeita_idempotencia_vazia_antes_da_rede(self):
        for idempotency_key in (None, "", "   "):
            with self.subTest(idempotency_key=idempotency_key):
                with (
                    patch.object(repo, "_request_no_queue") as request_no_queue,
                    patch.object(repo, "_request") as request_com_fila,
                ):
                    with self.assertRaisesRegex(
                        ValueError,
                        "^A chave de idempotência da movimentação é obrigatória\\.$",
                    ):
                        repo.movimentar_ferramenta(
                            12,
                            7,
                            "RETIRAR",
                            1,
                            idempotency_key=idempotency_key,
                            user=self.user,
                        )

                request_no_queue.assert_not_called()
                request_com_fila.assert_not_called()

    def test_movimentar_ferramenta_propaga_detail_de_erro_da_api(self):
        response = _ResponseStub(
            409,
            {"detail": "Saldo insuficiente para retirada."},
            text="Conflict",
        )

        with (
            patch.object(repo, "_request_no_queue", return_value=response) as request_no_queue,
            patch.object(repo, "_request") as request_com_fila,
        ):
            with self.assertRaisesRegex(
                Exception,
                "^Saldo insuficiente para retirada\\.$",
            ):
                repo.movimentar_ferramenta(
                    12,
                    7,
                    "RETIRAR",
                    99,
                    idempotency_key="op-125",
                    user=self.user,
                )

        request_no_queue.assert_called_once()
        request_com_fila.assert_not_called()


if __name__ == "__main__":
    unittest.main()
