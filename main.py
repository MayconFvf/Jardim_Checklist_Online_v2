import flet as ft
from repo import (
    # Ferramentas
    listar_ferramentas,
    criar_ferramenta,
    atualizar_ferramenta,
    desativar_ferramenta,
    ativar_ferramenta,
    # Movimentos
    criar_movimento,
    listar_movimentos_abertos,
    listar_itens_movimento,
    definir_item_coletado,
    remover_item_movimento,
    listar_itens_coletados,
    carregar_movimento_aberto,
    salvar_entregas_do_movimento,
    finalizar_movimento,
    reabrir_entrega,
    registrar_evento_movimento,
    listar_eventos_movimento,
    listar_responsaveis_ativos,
    movimentar_ferramenta,
    # Auth / Users
    autenticar,
    criar_usuario,
    listar_usuarios,
    alterar_tipo_usuario,
    alterar_nome_usuario,
    redefinir_senha_usuario,
    set_usuario_ativo,
    obter_config_historico_supervisor,
    definir_config_historico_supervisor,
    # Histórico
    listar_movimentos_finalizados,
    listar_itens_movimento_detalhado,
    regularizar_item,
    recalcular_status_movimento,
        # Solicitações
    criar_solicitacao,
    listar_solicitacoes,
    listar_historico_solicitacoes,
    aprovar_solicitacao,
    cancelar_solicitacao,
    listar_itens_solicitacao,
    remover_item_solicitacao,
)

# =========================
# DATETIME HELPERS (UI)
# =========================
from datetime import datetime, timezone, timedelta
from uuid import uuid4
import offline_queue as oq
import repo  # pra registrar callback
import json
import os
import threading
import time
from openpyxl import Workbook



TZ_BR = timezone(timedelta(hours=-3))  # Brasil (ex.: São Paulo)
LOGIN_INCOMPATIBLE_RESPONSE_MESSAGE = (
    "O servidor retornou uma resposta de login incompatível. Verifique a versão da API."
)
VALID_LOGIN_ROLES = {"ADMIN", "SUPERVISOR", "JARDINEIRO"}
OFFLINE_QUEUE_SCHEMA_VERSION = 1
OFFLINE_QUEUE_AUTH_REQUIRED_MESSAGE = (
    "Não foi possível salvar a pendência offline: usuário autenticado inválido."
)
LEGACY_PENDING_ERROR_MESSAGE = "Pendência antiga sem identificação do usuário responsável."
LEGACY_PENDING_NOTICE = (
    "Esta pendência foi criada por uma versão antiga do aplicativo e não possui "
    "identificação do usuário responsável."
)
LEGACY_ASSIGNMENT_SOURCE_EVIDENCE = "EVIDENCE_CANDIDATE"
LEGACY_ASSIGNMENT_SOURCE_ADMIN_RESPONSIBILITY = "ADMIN_ASSUMED_RESPONSIBILITY"
LEGACY_ADMIN_RESPONSIBILITY_NOTICE = (
    "Você está assumindo a responsabilidade administrativa por uma pendência cuja "
    "autoria original não foi registrada."
)
LEGACY_ROLE_LABELS_PT = {
    "ADMIN": "Administrador",
    "SUPERVISOR": "Supervisor",
    "JARDINEIRO": "Jardineiro",
}
LEGACY_EVENTO_ORIGEM_AUTORIA = {
    "ENTREGA_FINALIZADA": "entregou o movimento",
    "COLETA_FINALIZADA": "coletou o movimento",
    "COLETA_INICIADA": "iniciou a coleta",
    "ENTREGA_INICIADA": "iniciou a entrega",
    "SOLICITACAO_APROVADA": "aprovou a solicitação",
}


class LoginResponseIncompatibleError(Exception):
    pass


class LegacyPendingMigrationError(Exception):
    pass


def validar_resposta_login(response) -> dict:
    if not isinstance(response, dict):
        raise LoginResponseIncompatibleError(LOGIN_INCOMPATIBLE_RESPONSE_MESSAGE)

    required_fields = ("id", "username", "role")
    if any(field not in response for field in required_fields):
        raise LoginResponseIncompatibleError(LOGIN_INCOMPATIBLE_RESPONSE_MESSAGE)

    user_id = response.get("id")
    if isinstance(user_id, bool):
        raise LoginResponseIncompatibleError(LOGIN_INCOMPATIBLE_RESPONSE_MESSAGE)
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        raise LoginResponseIncompatibleError(LOGIN_INCOMPATIBLE_RESPONSE_MESSAGE) from None

    username = str(response.get("username") or "").strip()
    role = str(response.get("role") or "").strip().upper()
    if user_id <= 0 or not username or role not in VALID_LOGIN_ROLES:
        raise LoginResponseIncompatibleError(LOGIN_INCOMPATIBLE_RESPONSE_MESSAGE)

    return {**response, "id": user_id, "username": username, "role": role}


def preparar_pendencia_offline(
    item: dict,
    usuario_atual: dict | None,
    *,
    queued_at: str | None = None,
) -> dict | None:
    """Cria uma cópia segura de uma nova pendência vinculada à sessão atual."""
    if not isinstance(item, dict):
        return None

    raw_user_id = (usuario_atual or {}).get("id")
    if isinstance(raw_user_id, bool):
        return None
    try:
        user_id = int(raw_user_id)
    except (TypeError, ValueError):
        return None
    if user_id <= 0:
        return None

    current = dict(item)
    for campo_sensivel in ("token", "authorization", "headers", "senha", "password"):
        current.pop(campo_sensivel, None)

    current["queued_by_user_id"] = user_id
    current["queued_at"] = queued_at or datetime.now(TZ_BR).isoformat(timespec="seconds")
    current["queue_schema_version"] = OFFLINE_QUEUE_SCHEMA_VERSION
    return current


def _id_positivo(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return None
    return normalized if normalized > 0 else None


def pendencia_legada_sem_autoria(item: dict | None) -> bool:
    return isinstance(item, dict) and not _id_positivo(item.get("queued_by_user_id"))


def usuario_admin_valido(usuario_atual: dict | None) -> bool:
    return (
        isinstance(usuario_atual, dict)
        and _id_positivo(usuario_atual.get("id")) is not None
        and str(usuario_atual.get("role") or "").strip().upper() == "ADMIN"
    )


def pendencia_legada_requer_revisao(item: dict | None, usuario_atual: dict | None) -> bool:
    return usuario_admin_valido(usuario_atual) and pendencia_legada_sem_autoria(item)


def montar_usuarios_por_id(usuarios: list[dict] | None) -> dict[int, dict]:
    """Indexa usuários (id -> username/role) para consulta rápida de evidências."""
    mapa: dict[int, dict] = {}
    for usuario in usuarios or []:
        if not isinstance(usuario, dict):
            continue
        user_id = _id_positivo(usuario.get("id"))
        username = str(usuario.get("username") or usuario.get("nome") or "").strip()
        role = str(usuario.get("role") or "").strip().upper()
        if not user_id or not username:
            continue
        mapa[user_id] = {"id": user_id, "username": username, "role": role}
    return mapa


def coletar_candidatos_autoria_legada(
    movimento: dict | None,
    eventos: list[dict] | None,
    usuarios_por_id: dict[int, dict] | None,
) -> list[dict]:
    """Retorna somente usuários com evidência direta de vínculo com o movimento.

    Usuários sem qualquer registro (responsável atual, abertura do movimento ou
    eventos do movimento) nunca aparecem como candidatos.
    """
    usuarios_por_id = usuarios_por_id or {}
    candidatos: dict[int, dict] = {}

    def registrar(user_id, origem: str):
        uid = _id_positivo(user_id)
        if not uid or uid in candidatos:
            return
        info = usuarios_por_id.get(uid)
        if not info:
            return
        candidatos[uid] = {
            "id": uid,
            "username": info["username"],
            "role": info["role"],
            "origem": origem,
        }

    movimento = movimento or {}
    registrar(movimento.get("jardineiro_id"), "responsável atual")
    registrar(movimento.get("supervisor_id"), "abriu o movimento")

    for evento in eventos or []:
        if not isinstance(evento, dict):
            continue
        tipo = str(evento.get("tipo_evento") or "").strip().upper()
        origem = LEGACY_EVENTO_ORIGEM_AUTORIA.get(tipo, "registrou evento no movimento")
        registrar(evento.get("usuario_id"), origem)

    return sorted(candidatos.values(), key=lambda item: (item["username"] or "").lower())


def formatar_label_candidato_autoria(candidato: dict) -> str:
    role_label = LEGACY_ROLE_LABELS_PT.get(
        str(candidato.get("role") or "").upper(), str(candidato.get("role") or "")
    )
    return f"{candidato['username']} — {role_label} — {candidato['origem']}"


def texto_seguro_pendencia_legada(value) -> str:
    texto = " ".join(str(value or "").split())
    if not texto:
        return "Sem erro registrado."
    if "pendência antiga incompatível" in texto.lower():
        return LEGACY_PENDING_ERROR_MESSAGE
    if any(marcador in texto.lower() for marcador in ("authorization", "bearer ", "token", "senha", "password", "headers")):
        return "Detalhes sensíveis omitidos."
    return texto


def resumo_pendencia_legada(item: dict | None) -> dict:
    current = item if isinstance(item, dict) else {}
    itens = current.get("itens") if isinstance(current.get("itens"), dict) else {}
    ferramentas = []
    for ferramenta_id, quantidade in sorted(itens.items(), key=lambda par: str(par[0])):
        ferramentas.append({"ferramenta_id": str(ferramenta_id), "quantidade": quantidade})
    return {
        "tipo": str(current.get("kind") or "http"),
        "movimento_id": current.get("movimento_id"),
        "ferramentas": ferramentas,
        "last_error": texto_seguro_pendencia_legada(current.get("last_error")),
    }


def associar_autor_evidenciado_pendencia_legada(
    item: dict,
    autor_id,
    admin_atual: dict | None,
    candidatos: list[dict] | None,
    *,
    assigned_at: str | None = None,
) -> dict:
    """Associa autoria apenas a um candidato com evidência de vínculo ao movimento.

    Nunca permite escolher livremente qualquer usuário ativo: o `autor_id` deve
    estar presente em `candidatos`, previamente calculado por
    `coletar_candidatos_autoria_legada`.
    """
    if not usuario_admin_valido(admin_atual):
        raise LegacyPendingMigrationError("Somente ADMIN pode associar autor a pendência antiga.")
    if not pendencia_legada_sem_autoria(item):
        raise LegacyPendingMigrationError("A pendência já possui identificação de usuário.")

    autor_normalizado = _id_positivo(autor_id)
    candidatos_por_id = {
        candidato["id"]: candidato
        for candidato in (candidatos or [])
        if isinstance(candidato, dict) and _id_positivo(candidato.get("id"))
    }
    if not autor_normalizado or autor_normalizado not in candidatos_por_id:
        raise LegacyPendingMigrationError(
            "Selecione um candidato com evidência de vínculo ao movimento."
        )

    candidato = candidatos_por_id[autor_normalizado]
    current = dict(item)
    current["queued_by_user_id"] = autor_normalizado
    current["legacy_author_assigned_by"] = _id_positivo(admin_atual.get("id"))
    current["legacy_author_assigned_at"] = (
        assigned_at or datetime.now(TZ_BR).isoformat(timespec="seconds")
    )
    current["legacy_assignment_source"] = LEGACY_ASSIGNMENT_SOURCE_EVIDENCE
    current["legacy_assignment_evidence"] = candidato["origem"]
    current["queue_schema_version"] = OFFLINE_QUEUE_SCHEMA_VERSION
    return current


def assumir_responsabilidade_administrativa_pendencia_legada(
    item: dict,
    admin_atual: dict | None,
    justificativa: str,
    *,
    assigned_at: str | None = None,
) -> dict:
    """ADMIN assume a responsabilidade administrativa quando não há candidato confiável.

    Isso nunca é registrado como autoria original: fica marcado explicitamente com
    `legacy_assignment_source = "ADMIN_ASSUMED_RESPONSIBILITY"` e exige justificativa.
    """
    if not usuario_admin_valido(admin_atual):
        raise LegacyPendingMigrationError(
            "Somente ADMIN pode assumir responsabilidade administrativa."
        )
    if not pendencia_legada_sem_autoria(item):
        raise LegacyPendingMigrationError("A pendência já possui identificação de usuário.")

    justificativa_normalizada = " ".join(str(justificativa or "").split())
    if not justificativa_normalizada:
        raise LegacyPendingMigrationError(
            "Informe uma justificativa para assumir a responsabilidade administrativa."
        )

    admin_id = _id_positivo(admin_atual.get("id"))
    current = dict(item)
    current["queued_by_user_id"] = admin_id
    current["legacy_author_assigned_by"] = admin_id
    current["legacy_author_assigned_at"] = (
        assigned_at or datetime.now(TZ_BR).isoformat(timespec="seconds")
    )
    current["legacy_assignment_reason"] = justificativa_normalizada
    current["legacy_assignment_source"] = LEGACY_ASSIGNMENT_SOURCE_ADMIN_RESPONSIBILITY
    current["queue_schema_version"] = OFFLINE_QUEUE_SCHEMA_VERSION
    return current


def descartar_pendencia_legada(
    fila: list[dict] | None,
    indice: int,
    admin_atual: dict | None,
    *,
    confirmado: bool = False,
) -> list[dict]:
    if not usuario_admin_valido(admin_atual):
        raise LegacyPendingMigrationError("Somente ADMIN pode descartar pendência antiga.")

    atual = list(fila or [])
    if not confirmado:
        return atual
    if indice < 0 or indice >= len(atual) or not pendencia_legada_sem_autoria(atual[indice]):
        raise LegacyPendingMigrationError("A pendência antiga não está mais disponível para descarte.")
    return [item for posicao, item in enumerate(atual) if posicao != indice]


def formatar_mensagem_resultado_sync(
    enviados: int,
    falhas: int,
    pendencias: int,
    itens_pendentes: list[dict] | None = None,
) -> str:
    if falhas == 0:
        return f"Sincronizado ✅ ({enviados} enviado). Pendências: {pendencias}"

    motivo = next(
        (
            texto_seguro_pendencia_legada(item.get("last_error"))
            for item in itens_pendentes or []
            if isinstance(item, dict) and str(item.get("last_error") or "").strip()
        ),
        "Não foi possível identificar o motivo da falha.",
    )
    falha_label = "falhou" if falhas == 1 else "falharam"
    return (
        f"Parcial: {enviados} enviado, {falhas} {falha_label}. "
        f"Pendências: {pendencias}.\nMotivo: {motivo}"
    )


SYNC_MAX_TENTATIVAS_ANTES_REVISAO = 3


def chave_dependencia_item(item: dict) -> str | None:
    """Identifica pendencias offline que nao podem ser sincronizadas fora de
    ordem entre si (mesmo movimento/rascunho). Itens sem essa relacao (ex:
    chamadas http avulsas) retornam None e nunca bloqueiam ninguem."""
    kind = item.get("kind") or "http"
    if kind == "movimento_create_with_items":
        local_id = str(item.get("local_id") or "").strip()
        return f"local:{local_id}" if local_id else None
    mid = item.get("movimento_id")
    if mid:
        try:
            return f"mid:{int(mid)}"
        except Exception:
            return None
    return None


def processar_fila_sincronizacao(
    fila: list[dict],
    sync_fn,
    *,
    max_tentativas: int = SYNC_MAX_TENTATIVAS_ANTES_REVISAO,
    gerar_review_id=None,
) -> dict:
    """Tenta sincronizar cada pendencia da fila, sem parar a fila inteira no
    primeiro item que falhar. So adia itens que dependem (mesmo movimento_id
    ou rascunho local) de outro item que falhou nesta mesma passada. Um item
    que falha repetidamente e' marcado para revisao manual em vez de ser
    re-tentado para sempre."""
    if gerar_review_id is None:
        gerar_review_id = lambda: str(uuid4())

    ok_count = 0
    fail_count = 0
    travados_count = 0
    chaves_bloqueadas: set[str] = set()
    nova_fila = []

    for item in fila:
        chave = chave_dependencia_item(item)

        if item.get("needs_manual_review"):
            if chave is not None:
                chaves_bloqueadas.add(chave)
            nova_fila.append(item)
            continue

        if chave is not None and chave in chaves_bloqueadas:
            nova_fila.append(item)
            continue

        try:
            ok, pendente = sync_fn(item)
        except Exception as ex:
            ok = False
            pendente = {**item, "last_error": str(ex)}

        if ok:
            ok_count += 1
            continue

        fail_count += 1
        if chave is not None:
            chaves_bloqueadas.add(chave)

        atual = dict(pendente or item)
        atual["sync_attempts"] = int(atual.get("sync_attempts") or 0) + 1
        if atual["sync_attempts"] >= max_tentativas:
            atual["needs_manual_review"] = True
            atual.setdefault("_review_id", gerar_review_id())
            travados_count += 1
        nova_fila.append(atual)

    return {
        "nova_fila": nova_fila,
        "ok_count": ok_count,
        "fail_count": fail_count,
        "travados_count": travados_count,
    }


def acoes_disponiveis_pendencia_travada(usuario_atual: dict | None) -> list[str]:
    acoes = ["tentar_novamente"]
    if usuario_admin_valido(usuario_atual):
        acoes.append("descartar")
    return acoes


def fmt_dt_br(dt_str: str | None) -> str:
    """
    Converte strings do Postgres/JSON tipo:
      '2026-02-25 12:40:28.038402+00'
      '2026-02-25T12:40:28.038402+00:00'
    para:
      '25/02/26 09:40'
    """
    if not dt_str:
        return ""

    s = str(dt_str).strip()
    s = s.replace(" ", "T")

    if s.endswith("+00"):
        s = s + ":00"

    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        if "." in s:
            left, right = s.split(".", 1)
            if "+" in right:
                tz = "+" + right.split("+", 1)[1]
                s2 = left + tz
            else:
                s2 = left
            dt = datetime.fromisoformat(s2)
        else:
            dt = datetime.fromisoformat(s)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    dt_br = dt.astimezone(TZ_BR)
    return dt_br.strftime("%d/%m/%y %H:%M")


MOVIMENTACAO_TIPO_OPTIONS = (
    ("DEVOLVER_ESTOQUE", "Devolver ao estoque"),
    ("TRANSFERIR", "Transferir para outro responsável"),
)
MOVIMENTACAO_RESPONSAVEL_ROLES = {
    "ADMIN": "Administrador",
    "SUPERVISOR": "Supervisor",
    "JARDINEIRO": "Jardineiro",
}
MOVIMENTACAO_RESPONSAVEL_ROLE_ORDEM = {"ADMIN": 0, "SUPERVISOR": 1, "JARDINEIRO": 2}
MOVIMENTACAO_SEM_RESPONSAVEIS_MSG = "Não há jardineiros, supervisores ou administradores ativos disponíveis."


def limitar_quantidade_selecionada(valor_atual, saldo_disponivel) -> int:
    try:
        atual = max(0, int(valor_atual or 0))
    except (TypeError, ValueError):
        atual = 0
    try:
        saldo = max(0, int(saldo_disponivel or 0))
    except (TypeError, ValueError):
        saldo = 0
    return min(atual, saldo)


def botao_movimentacao_item_habilitado(
    quantidade_selecionada,
    saldo_disponivel,
    *,
    usuario_autorizado: bool = True,
) -> bool:
    try:
        quantidade = int(quantidade_selecionada or 0)
    except (TypeError, ValueError):
        quantidade = 0
    try:
        saldo = int(saldo_disponivel or 0)
    except (TypeError, ValueError):
        saldo = 0
    return bool(usuario_autorizado and quantidade >= 1 and saldo >= 1)


def erro_limite_quantidade_movimentacao(
    quantidade,
    quantidade_selecionada,
    saldo_disponivel,
) -> str | None:
    try:
        qtd = int(quantidade)
    except (TypeError, ValueError):
        return "Quantidade a movimentar deve ser um número inteiro."
    try:
        selecionada = max(0, int(quantidade_selecionada or 0))
    except (TypeError, ValueError):
        selecionada = 0
    try:
        saldo = max(0, int(saldo_disponivel or 0))
    except (TypeError, ValueError):
        saldo = 0
    if qtd < 1:
        return "Quantidade a movimentar deve ser maior que zero."
    if qtd > selecionada:
        return f"A quantidade não pode superar a quantidade selecionada de {selecionada}."
    if qtd > saldo:
        return f"A quantidade não pode superar o saldo atual de {saldo}."
    return None


def ajustar_quantidades_coleta_apos_movimentacao(
    quantidades_locais: dict | None,
    ferramenta_id,
    quantidade_movimentada,
) -> dict:
    ajustadas = dict(quantidades_locais or {})
    try:
        fid = int(ferramenta_id)
    except (TypeError, ValueError):
        return ajustadas
    try:
        movimentada = max(0, int(quantidade_movimentada or 0))
    except (TypeError, ValueError):
        movimentada = 0
    try:
        atual = max(0, int(ajustadas.get(fid) or 0))
    except (TypeError, ValueError):
        atual = 0
    ajustadas[fid] = max(0, atual - movimentada)
    return ajustadas


def montar_resumo_confirmacao_movimentacao(
    *,
    ferramenta_nome: str,
    movimento_id,
    responsavel_atual_nome: str,
    destino_atual: str,
    saldo_disponivel: int,
    tipo_operacao: str,
    quantidade_movimentar,
    novo_responsavel_nome: str = "",
    novo_destino: str = "",
) -> str:
    tipo_upper = (tipo_operacao or "").strip().upper()
    tipo_label = dict(MOVIMENTACAO_TIPO_OPTIONS).get(tipo_upper, tipo_upper or "-")
    try:
        movimento_id_int = int(movimento_id or 0)
    except (TypeError, ValueError):
        movimento_id_int = 0
    linhas = [
        f"Ferramenta: {ferramenta_nome or '-'}",
        f"Movimento: #{movimento_id_int}" if movimento_id_int > 0 else "Movimento: -",
        f"Responsável atual: {responsavel_atual_nome or '-'}",
        f"Destino atual: {destino_atual or '-'}",
        f"Quantidade disponível: {max(0, int(saldo_disponivel or 0))}",
        f"Tipo da operação: {tipo_label or '-'}",
        f"Quantidade a movimentar: {quantidade_movimentar or '-'}",
    ]
    if tipo_movimentacao_exige_responsavel(tipo_upper):
        linhas.append(f"Novo responsável: {novo_responsavel_nome or '-'}")
    if tipo_upper == "TRANSFERIR":
        linhas.append(f"Novo destino: {novo_destino or '-'}")
    return "\n".join(linhas)


def montar_mensagem_sucesso_movimentacao(
    tipo: str | None,
    novo_responsavel_id,
    novo_responsavel_nome: str | None,
    responsaveis_por_id: dict | None,
) -> str:
    tipo_normalizado = (tipo or "").strip().upper()
    if tipo_normalizado == "DEVOLVER_ESTOQUE":
        return "Item devolvido ao estoque."
    if tipo_normalizado != "TRANSFERIR":
        return "Movimentação da ferramenta concluída com sucesso."

    nome = (novo_responsavel_nome or "").strip()
    if not nome and novo_responsavel_id:
        try:
            responsavel_id_int = int(novo_responsavel_id)
        except (TypeError, ValueError):
            responsavel_id_int = None
        if responsavel_id_int is not None:
            info = (responsaveis_por_id or {}).get(responsavel_id_int) or {}
            nome = str(info.get("nome") or "").strip()

    if nome:
        return f"Item transferido para {nome}."
    return "Item transferido para o novo responsável."


def tipo_movimentacao_exige_responsavel(tipo: str | None) -> bool:
    return (tipo or "").strip().upper() == "TRANSFERIR"


def tipo_movimentacao_exige_destino(tipo: str | None) -> bool:
    return (tipo or "").strip().upper() == "TRANSFERIR"


def normalizar_lista_responsaveis(resultado) -> list[dict]:
    if isinstance(resultado, dict):
        for chave in ("responsaveis", "jardineiros", "usuarios", "items", "dados"):
            if isinstance(resultado.get(chave), list):
                resultado = resultado[chave]
                break
    if not isinstance(resultado, list):
        return []

    responsaveis_por_id: dict[int, dict] = {}
    for usuario in resultado:
        if not isinstance(usuario, dict):
            continue
        role = (usuario.get("role") or "").strip().upper()
        if role not in MOVIMENTACAO_RESPONSAVEL_ROLES:
            continue
        ativo = str(usuario.get("ativo", 1)).strip().lower()
        if ativo in {"0", "false", "não", "nao"}:
            continue
        try:
            uid = int(usuario.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if uid <= 0:
            continue

        nome = str(usuario.get("nome") or usuario.get("username") or "").strip()
        if not nome:
            continue

        atual = dict(usuario)
        atual["id"] = uid
        atual["role"] = role
        atual["nome"] = nome
        atual["username"] = str(usuario.get("username") or nome).strip()
        atual["role_label"] = MOVIMENTACAO_RESPONSAVEL_ROLES[role]
        responsaveis_por_id[uid] = atual

    responsaveis = list(responsaveis_por_id.values())
    responsaveis.sort(
        key=lambda item: (
            MOVIMENTACAO_RESPONSAVEL_ROLE_ORDEM.get(item.get("role"), 99),
            (item.get("nome") or "").casefold(),
            int(item.get("id") or 0),
        )
    )
    return responsaveis


def formatar_label_responsavel(usuario: dict) -> str:
    nome = str(usuario.get("nome") or usuario.get("username") or "").strip()
    role = (usuario.get("role") or "").strip().upper()
    role_label = MOVIMENTACAO_RESPONSAVEL_ROLES.get(role, role.title() or "Usuário")
    return f"{nome} — {role_label}"


def validar_novo_responsavel_movimentacao(
    tipo: str | None,
    novo_responsavel_valor,
    responsaveis_por_id: dict[int, dict],
    responsavel_atual_id,
    *,
    nome_livre: str | None = None,
) -> tuple[int | None, str | None, str | None]:
    """Retorna (id_selecionado, nome_livre, erro).

    Exatamente um entre id_selecionado e nome_livre vem preenchido quando erro é None -
    id_selecionado quando a pessoa veio da lista de cadastrados, nome_livre quando foi
    digitada à mão (mesma semântica de responsável sem cadastro usada na criação manual
    de checklist: o backend tenta casar pelo nome e, se não achar, grava o nome livre).
    """
    tipo_normalizado = (tipo or "").strip().upper()
    if not tipo_movimentacao_exige_responsavel(tipo_normalizado):
        return None, None, None

    nome_livre_normalizado = (nome_livre or "").strip()
    if nome_livre_normalizado:
        return None, nome_livre_normalizado, None

    if not responsaveis_por_id:
        return None, None, MOVIMENTACAO_SEM_RESPONSAVEIS_MSG

    try:
        novo_responsavel_id = int(novo_responsavel_valor or 0)
    except (TypeError, ValueError):
        novo_responsavel_id = 0
    if novo_responsavel_id <= 0 or novo_responsavel_id not in responsaveis_por_id:
        return None, None, "Selecione o novo responsável ou digite um nome."

    try:
        responsavel_atual_id_int = int(responsavel_atual_id or 0)
    except (TypeError, ValueError):
        responsavel_atual_id_int = 0
    if responsavel_atual_id_int > 0 and novo_responsavel_id == responsavel_atual_id_int:
        return None, None, "Selecione um responsável diferente do atual."

    return novo_responsavel_id, None, None


def main(page: ft.Page):
    page.theme_mode = ft.ThemeMode.SYSTEM
    page.title = "Checklist Jardinagem"
    page.padding = 0
    page.spacing = 0
    if hasattr(page, "margin"):
        page.margin = 0
    if hasattr(page, "window_full_screen"):
        page.window_full_screen = True
    if hasattr(page, "window_frameless"):
        page.window_frameless = True

    LIGHT_COLORS = {
        "page_bg": "#F4F7F2",
        "background": "#F4F7F2",
        "background_overlay": ft.Colors.with_opacity(0.05, ft.Colors.WHITE),
        "login_bg": "#F4F7F2",
        "login_overlay": ft.Colors.with_opacity(0.11, ft.Colors.WHITE),
        "card_bg": ft.Colors.with_opacity(0.58, ft.Colors.WHITE),
        "card_border": ft.Colors.with_opacity(0.55, "#D7E0D2"),
        "text": "#17231B",
        "text_muted": "#536055",
        "text_on_image": "#FFFFFF",
        "input_bg": "#FFFFFF",
        "input_border": "#9CAF9A",
        "primary": "#2E7D32",
        "primary_text": "#FFFFFF",
        "appbar_bg": "#FFFFFF",
        "nav_bg": "#FFFFFF",
        "nav_indicator": "#DDEEDB",
    }

    DARK_COLORS = {
        "page_bg": "#0b1118",
        "background": "#0b1118",
        "background_overlay": ft.Colors.with_opacity(0.05, ft.Colors.BLACK),
        "login_bg": "#0b1118",
        "login_overlay": ft.Colors.with_opacity(0.11, ft.Colors.BLACK),
        "card_bg": ft.Colors.with_opacity(0.5, "#0f1720"),
        "card_border": ft.Colors.GREY_200,
        "text": ft.Colors.WHITE,
        "text_muted": ft.Colors.GREY_400,
        "text_on_image": ft.Colors.WHITE,
        "input_bg": None,
        "input_border": None,
        "primary": None,
        "primary_text": None,
        "appbar_bg": None,
        "nav_bg": None,
        "nav_indicator": None,
    }

    def is_dark_mode() -> bool:
        if page.theme_mode == ft.ThemeMode.DARK:
            return True
        if page.theme_mode == ft.ThemeMode.LIGHT:
            return False
        brightness = getattr(page, "platform_brightness", None)
        return brightness == ft.Brightness.DARK

    def get_theme_colors():
        return DARK_COLORS if is_dark_mode() else LIGHT_COLORS

    def themed_text_color(on_image: bool = False):
        colors = get_theme_colors()
        return colors["text_on_image"] if on_image else colors["text"]

    def themed_card_bg():
        return None if is_dark_mode() else get_theme_colors()["card_bg"]

    def themed_input_style(control):
        colors = get_theme_colors()
        dark = is_dark_mode()

        input_bg = ft.Colors.with_opacity(0.40, "#151618") if dark else colors["input_bg"]
        input_bg_focus = ft.Colors.with_opacity(0.53, "#1a1b1f") if dark else colors["input_bg"]
        input_border = ft.Colors.with_opacity(0.50, "#2d3138") if dark else colors["input_border"]
        input_focus = "#7A7F87" if dark else colors["primary"]
        input_text = ft.Colors.WHITE if dark else colors["text"]
        input_muted = ft.Colors.GREY_400 if dark else colors["text_muted"]

        if hasattr(control, "filled"):
            control.filled = True
        if hasattr(control, "fill_color"):
            control.fill_color = input_bg
        if hasattr(control, "focused_bgcolor"):
            control.focused_bgcolor = input_bg_focus
        control.bgcolor = input_bg
        control.color = input_text
        control.border_color = input_border
        control.focused_border_color = input_focus
        if hasattr(control, "border_width"):
            control.border_width = 1
        if hasattr(control, "focused_border_width"):
            control.focused_border_width = 2
        if hasattr(control, "border_radius"):
            control.border_radius = 14
        if hasattr(control, "content_padding"):
            control.content_padding = ft.Padding.symmetric(horizontal=14, vertical=12)
        if hasattr(control, "hover_color"):
            control.hover_color = "#202227" if dark else "#F0F3EC"
        if hasattr(control, "focus_color"):
            control.focus_color = "#2a2d33" if dark else "#E8EFE3"
        if hasattr(control, "cursor_color"):
            control.cursor_color = input_focus
        control.label_style = ft.TextStyle(color=input_muted)
        control.hint_style = ft.TextStyle(color=input_muted)
        if hasattr(control, "text_style"):
            control.text_style = ft.TextStyle(color=input_text)

    def themed_button_style():
        colors = get_theme_colors()
        if is_dark_mode():
            return ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=12, vertical=12),
            )
        return ft.ButtonStyle(
            padding=ft.Padding.symmetric(horizontal=12, vertical=12),
            bgcolor=colors["primary"],
            color=colors["primary_text"],
        )

    def estilo_opcao_dropdown_movimentacao() -> ft.ButtonStyle:
        dark = is_dark_mode()
        texto = ft.Colors.WHITE if dark else "#17231B"
        selecionado = "#2D6A4F" if dark else "#DDEEDB"
        hover = "#24313B" if dark else "#EAF3E4"
        pressed = "#31414C" if dark else "#D7E8D1"
        return ft.ButtonStyle(
            color={ft.ControlState.DEFAULT: texto},
            bgcolor={
                ft.ControlState.SELECTED: selecionado,
                ft.ControlState.HOVERED: hover,
                ft.ControlState.PRESSED: pressed,
            },
            padding=ft.Padding.symmetric(horizontal=14, vertical=12),
            text_style={
                ft.ControlState.DEFAULT: ft.TextStyle(size=14, color=texto),
            },
            shape=ft.RoundedRectangleBorder(radius=10),
        )

    def aplicar_estilo_dropdown_movimentacao(control: ft.Dropdown):
        dark = is_dark_mode()
        fundo_menu = "#161D24" if dark else "#FFFFFF"
        sombra = ft.Colors.with_opacity(0.30, ft.Colors.BLACK)
        borda = ft.Colors.with_opacity(0.35, ft.Colors.WHITE) if dark else "#D7E0D2"
        # themed_input_style() aplica um bgcolor translúcido pensado para o campo de
        # texto fechado; para o Dropdown, porém, bgcolor controla o fundo do MENU
        # suspenso (não o do campo). Sobrescreve aqui com uma cor sólida e opaca para
        # o menu não deixar vazar os controles atrás dele (ex.: lista de responsáveis).
        control.bgcolor = fundo_menu
        control.menu_height = 280
        control.menu_style = ft.MenuStyle(
            bgcolor={ft.ControlState.DEFAULT: fundo_menu},
            shadow_color={ft.ControlState.DEFAULT: sombra},
            elevation={ft.ControlState.DEFAULT: 10},
            padding={ft.ControlState.DEFAULT: ft.Padding.symmetric(horizontal=6, vertical=6)},
            side={ft.ControlState.DEFAULT: ft.BorderSide(1, borda)},
            shape={ft.ControlState.DEFAULT: ft.RoundedRectangleBorder(radius=14)},
        )

    page.bgcolor = get_theme_colors()["page_bg"]

    # -------------------------
    # Sessão do usuário logado
    # -------------------------
    usuario = {"id": None, "username": None, "role": None}

    def is_admin() -> bool:
        return usuario.get("role") == "ADMIN"

    # -------------------------
    # Helpers UI
    # -------------------------
    def toast_bottom_margin() -> int:
        for control in page.controls:
            if isinstance(control, ft.NavigationBar):
                return 108
        return 16

    def toast(msg: str, error: bool = False):
        snack = ft.SnackBar(
            content=ft.Text(str(msg), color=ft.Colors.WHITE),
            bgcolor=ft.Colors.RED_600 if error else ft.Colors.GREEN_600,
            behavior=ft.SnackBarBehavior.FLOATING,
            margin=ft.Margin.only(left=12, right=12, bottom=toast_bottom_margin()),
            show_close_icon=True,
            close_icon_color=ft.Colors.WHITE,
            duration=6000 if error else 3500,
        )
        if hasattr(page, "show_dialog"):
            page.show_dialog(snack)
            return

        snack.open = True
        page.snack_bar = snack
        page.update()

    # =========================
    # Offline queue / Sync
    # =========================
    ui_cache_mem = {}
    ui_cache_file = os.path.join(os.path.dirname(__file__), "ui_cache_store.json")
    ui_cache_loaded = {"done": False}

    def _load_ui_cache_file():
        try:
            if not os.path.exists(ui_cache_file):
                return {}
            with open(ui_cache_file, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            if isinstance(data, dict):
                return data
        except Exception:
            return {}
        return {}

    def _save_ui_cache_file():
        try:
            tmp_path = f"{ui_cache_file}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as fp:
                json.dump(ui_cache_mem, fp, ensure_ascii=False, indent=2)
            os.replace(tmp_path, ui_cache_file)
        except Exception:
            pass

    def _ensure_ui_cache_loaded():
        if ui_cache_loaded["done"]:
            return
        ui_cache_loaded["done"] = True
        ui_cache_mem.update(_load_ui_cache_file())

    sync_pending_lock = threading.Lock()

    def sync_pending():
        if not sync_pending_lock.acquire(blocking=False):
            toast("A sincronização já está em andamento.")
            return

        try:
            fila = oq.get_all(page)
            if not fila:
                toast("Nenhuma pendência para sincronizar.")
                return

            if oq.get_legacy_items(page):
                if is_admin():
                    abrir_revisao_pendencia_legada()
                else:
                    toast(LEGACY_PENDING_ERROR_MESSAGE, error=True)
                return

            resultado = processar_fila_sincronizacao(fila, repo.sync_offline_item)
            nova_fila = resultado["nova_fila"]
            ok_count = resultado["ok_count"]
            fail_count = resultado["fail_count"]
            travados_count = resultado["travados_count"]

            oq.set_all(page, nova_fila)

            pend = oq.count(page)
            mensagem = formatar_mensagem_resultado_sync(ok_count, fail_count, pend, nova_fila)
            if travados_count:
                mensagem += (
                    f" | {travados_count} pendência(s) exigem revisão manual "
                    "(toque no ícone de aviso)."
                )
            toast(mensagem, error=(fail_count > 0 or travados_count > 0))

            atualizar_badge_sync()
            if usuario.get("id"):
                try:
                    render_dropdown_abertos()
                    render_dropdown_entrega_abertos()
                    render_historico()
                except Exception:
                    pass
        finally:
            sync_pending_lock.release()

    btn_sync = ft.Button(
        "Sync",
        icon=ft.Icons.SYNC,
        on_click=lambda e: sync_pending(),
        style=ft.ButtonStyle(
            padding=ft.Padding.symmetric(horizontal=10, vertical=0),
        ),
    )
    sync_badge = ft.Container(
        content=ft.Text("", color=ft.Colors.WHITE, size=11, weight="bold"),
        bgcolor=ft.Colors.RED_600,
        border_radius=999,
        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        visible=False,
    )

    def abrir_revisao_pendencia_legada(e=None):
        if not is_admin():
            toast("Somente ADMIN pode revisar pendências antigas.", error=True)
            return

        fila = oq.get_all(page)
        indice_legado = next(
            (indice for indice, item in enumerate(fila) if pendencia_legada_sem_autoria(item)),
            None,
        )
        if indice_legado is None:
            toast("Não há pendências antigas para revisar.")
            return

        pendencia_legada = fila[indice_legado]
        movimento_id = _id_positivo(pendencia_legada.get("movimento_id"))

        try:
            usuarios_por_id = montar_usuarios_por_id(listar_usuarios(usuario))
        except Exception:
            usuarios_por_id = {}

        movimento_evidencia = None
        eventos_evidencia = []
        if movimento_id:
            try:
                movimento_evidencia = carregar_movimento_aberto(movimento_id)
            except Exception:
                movimento_evidencia = None
            try:
                eventos_evidencia = listar_eventos_movimento(movimento_id, user=usuario) or []
            except Exception:
                eventos_evidencia = []

        candidatos = coletar_candidatos_autoria_legada(
            movimento_evidencia, eventos_evidencia, usuarios_por_id
        )

        resumo = resumo_pendencia_legada(pendencia_legada)

        seletor_autor = ft.Dropdown(
            label="Candidato com evidência de vínculo",
            hint_text="Selecione o usuário relacionado a este movimento",
            options=[
                ft.dropdown.Option(
                    key=str(candidato["id"]),
                    text=formatar_label_candidato_autoria(candidato),
                )
                for candidato in candidatos
            ],
        )
        themed_input_style(seletor_autor)

        linhas_ferramentas = [
            ft.Text(
                f"Ferramenta {item['ferramenta_id']}: {item['quantidade']}",
                selectable=True,
            )
            for item in resumo["ferramentas"]
        ] or [ft.Text("Nenhuma ferramenta registrada nesta pendência.")]

        def fechar_revisao(e=None):
            dialog_revisao.open = False
            page.update()

        def gravar_associacao(*, tentar_sincronizar: bool):
            autor_id = _id_positivo(seletor_autor.value)
            if not autor_id:
                toast("Selecione um candidato com evidência de vínculo ao movimento.", error=True)
                return

            fila_atual = oq.get_all(page)
            try:
                pendencia_atualizada = associar_autor_evidenciado_pendencia_legada(
                    fila_atual[indice_legado],
                    autor_id,
                    usuario,
                    candidatos,
                )
            except (IndexError, LegacyPendingMigrationError) as ex:
                toast(str(ex), error=True)
                return

            fila_atual[indice_legado] = pendencia_atualizada
            oq.set_all(page, fila_atual)
            atualizar_badge_sync()
            fechar_revisao()

            if not tentar_sincronizar:
                toast("Autor associado. A pendência foi mantida na fila.")
                return

            def cancelar_tentativa(e=None):
                dialog_confirmar_sync.open = False
                page.update()

            def confirmar_tentativa(e=None):
                dialog_confirmar_sync.open = False
                page.update()
                sync_pending()

            dialog_confirmar_sync = ft.AlertDialog(
                modal=True,
                title=ft.Text("Confirmar sincronização"),
                content=ft.Text(
                    "Autor associado. Deseja tentar sincronizar esta pendência agora?"
                ),
                actions=[
                    ft.TextButton("Manter na fila", on_click=cancelar_tentativa),
                    ft.Button("Sincronizar agora", on_click=confirmar_tentativa),
                ],
            )
            page.overlay.append(dialog_confirmar_sync)
            dialog_confirmar_sync.open = True
            page.update()

        def abrir_confirmacao_descarte(e=None):
            def cancelar_descarte(e=None):
                dialog_confirmar_descarte.open = False
                page.update()

            def confirmar_descarte(e=None):
                fila_atual = oq.get_all(page)
                try:
                    nova_fila = descartar_pendencia_legada(
                        fila_atual,
                        indice_legado,
                        usuario,
                        confirmado=True,
                    )
                except LegacyPendingMigrationError as ex:
                    toast(str(ex), error=True)
                    return

                oq.set_all(page, nova_fila)
                dialog_confirmar_descarte.open = False
                fechar_revisao()
                atualizar_badge_sync()
                toast("Pendência antiga descartada.")

            dialog_confirmar_descarte = ft.AlertDialog(
                modal=True,
                title=ft.Text("Confirmar descarte"),
                content=ft.Text(
                    "Deseja descartar esta pendência antiga? Esta ação não pode ser desfeita."
                ),
                actions=[
                    ft.TextButton("Cancelar", on_click=cancelar_descarte),
                    ft.Button(
                        "Descartar pendência",
                        icon=ft.Icons.DELETE_FOREVER,
                        on_click=confirmar_descarte,
                    ),
                ],
            )
            page.overlay.append(dialog_confirmar_descarte)
            dialog_confirmar_descarte.open = True
            page.update()

        def abrir_assumir_responsabilidade(e=None):
            justificativa_field = ft.TextField(
                label="Justificativa",
                hint_text="Explique por que está assumindo esta pendência",
                multiline=True,
                min_lines=2,
                max_lines=4,
            )
            themed_input_style(justificativa_field)

            def fechar_assumir(e=None):
                dialog_assumir.open = False
                page.update()

            def abrir_confirmacao_final(e=None):
                justificativa_valor = (justificativa_field.value or "").strip()
                if not justificativa_valor:
                    toast(
                        "Informe uma justificativa para assumir a responsabilidade administrativa.",
                        error=True,
                    )
                    return

                def cancelar_confirmacao_final(e=None):
                    dialog_confirmar_assumir.open = False
                    page.update()

                def confirmar_assumir(e=None):
                    fila_atual = oq.get_all(page)
                    try:
                        pendencia_atualizada = assumir_responsabilidade_administrativa_pendencia_legada(
                            fila_atual[indice_legado],
                            usuario,
                            justificativa_valor,
                        )
                    except (IndexError, LegacyPendingMigrationError) as ex:
                        toast(str(ex), error=True)
                        return

                    fila_atual[indice_legado] = pendencia_atualizada
                    oq.set_all(page, fila_atual)
                    atualizar_badge_sync()
                    dialog_confirmar_assumir.open = False
                    fechar_assumir()
                    fechar_revisao()
                    toast(
                        "Responsabilidade administrativa registrada. A pendência foi mantida na fila."
                    )

                dialog_confirmar_assumir = ft.AlertDialog(
                    modal=True,
                    title=ft.Text("Confirmar responsabilidade administrativa"),
                    content=ft.Column(
                        [
                            ft.Text(LEGACY_ADMIN_RESPONSIBILITY_NOTICE),
                            ft.Text(f"Justificativa: {justificativa_valor}", selectable=True),
                        ],
                        tight=True,
                        spacing=8,
                    ),
                    actions=[
                        ft.TextButton("Cancelar", on_click=cancelar_confirmacao_final),
                        ft.Button("Confirmar assunção", on_click=confirmar_assumir),
                    ],
                )
                page.overlay.append(dialog_confirmar_assumir)
                dialog_confirmar_assumir.open = True
                page.update()

            dialog_assumir = ft.AlertDialog(
                modal=True,
                title=ft.Text("Assumir responsabilidade administrativa"),
                content=ft.Column(
                    [
                        ft.Text(LEGACY_ADMIN_RESPONSIBILITY_NOTICE),
                        justificativa_field,
                    ],
                    tight=True,
                    spacing=10,
                ),
                actions=[
                    ft.TextButton("Cancelar", on_click=fechar_assumir),
                    ft.Button("Continuar", on_click=abrir_confirmacao_final),
                ],
            )
            page.overlay.append(dialog_assumir)
            dialog_assumir.open = True
            page.update()

        conteudo_dialogo = [
            ft.Text(LEGACY_PENDING_NOTICE),
            ft.Text(f"Tipo: {resumo['tipo']}"),
            ft.Text(f"Movimento: {resumo['movimento_id'] or '-'}"),
            ft.Text("Ferramentas e quantidades:"),
            *linhas_ferramentas,
            ft.Text(f"Último erro: {resumo['last_error']}"),
        ]
        acoes_dialogo = [ft.TextButton("Cancelar", on_click=fechar_revisao)]

        if candidatos:
            conteudo_dialogo.append(seletor_autor)
            acoes_dialogo.append(
                ft.TextButton("Descartar pendência", on_click=abrir_confirmacao_descarte)
            )
            acoes_dialogo.append(
                ft.Button(
                    "Associar e manter na fila",
                    on_click=lambda e: gravar_associacao(tentar_sincronizar=False),
                )
            )
            acoes_dialogo.append(
                ft.Button(
                    "Associar e sincronizar",
                    on_click=lambda e: gravar_associacao(tentar_sincronizar=True),
                )
            )
        else:
            conteudo_dialogo.append(
                ft.Text(
                    "Nenhum usuário com evidência de vínculo a este movimento foi encontrado. "
                    "Não é permitido atribuir esta pendência a outra pessoa sem evidência."
                )
            )
            acoes_dialogo.append(
                ft.TextButton("Descartar pendência", on_click=abrir_confirmacao_descarte)
            )
            acoes_dialogo.append(
                ft.Button(
                    "ADMIN assumir responsabilidade",
                    on_click=abrir_assumir_responsabilidade,
                )
            )

        dialog_revisao = ft.AlertDialog(
            modal=True,
            title=ft.Text("Revisar pendência antiga"),
            content=ft.Column(
                conteudo_dialogo,
                tight=True,
                spacing=10,
                scroll=ft.ScrollMode.AUTO,
            ),
            actions=acoes_dialogo,
        )
        page.overlay.append(dialog_revisao)
        dialog_revisao.open = True
        page.update()

    btn_revisar_pendencias_legadas = ft.IconButton(
        icon=ft.Icons.MANAGE_SEARCH,
        tooltip="Revisar pendências antigas",
        on_click=abrir_revisao_pendencia_legada,
    )

    def _descricao_item_offline(item: dict) -> str:
        kind = item_kind(item)
        if kind == "movimento_create_with_items":
            return f"Nova coleta para {item.get('jardineiro_nome') or '-'}"
        rotulos = {
            "movimento_set_itens": "Itens coletados",
            "movimento_save_entregas": "Entregas",
            "movimento_save_and_finalize": "Finalização",
        }
        if kind in rotulos:
            return f"{rotulos[kind]} do movimento #{item.get('movimento_id') or '-'}"
        if kind == "http":
            return f"{(item.get('method') or 'POST').upper()} {item.get('url') or ''}"
        return kind

    def abrir_revisao_pendencias_travadas(e=None):
        travados = oq.get_stuck_items(page)
        if not travados:
            toast("Não há pendências travadas para revisar.")
            return

        def fechar_travadas(e=None):
            dialog_travadas.open = False
            page.update()

        def _reabrir():
            fechar_travadas()
            abrir_revisao_pendencias_travadas()

        def tentar_novamente(review_id: str):
            def _executar(e=None):
                fila_atual = oq.get_all(page)
                item = next((it for it in fila_atual if it.get("_review_id") == review_id), None)
                if item is None:
                    toast("Pendência não encontrada (pode já ter sido resolvida).")
                    _reabrir()
                    return

                try:
                    ok, pendente = repo.sync_offline_item(item)
                except Exception as ex:
                    ok = False
                    pendente = {**item, "last_error": str(ex)}

                fila_atual = oq.get_all(page)
                if ok:
                    nova = [it for it in fila_atual if it.get("_review_id") != review_id]
                    toast("Pendência sincronizada com sucesso.")
                else:
                    atual = dict(pendente or item)
                    atual["_review_id"] = review_id
                    atual["needs_manual_review"] = True
                    atual["sync_attempts"] = int(item.get("sync_attempts") or 0) + 1
                    nova = [
                        (atual if it.get("_review_id") == review_id else it)
                        for it in fila_atual
                    ]
                    toast("Ainda não foi possível sincronizar essa pendência.", error=True)

                oq.set_all(page, nova)
                atualizar_badge_sync()
                _reabrir()

            return _executar

        def confirmar_descarte(review_id: str, descricao: str):
            def _abrir_confirmacao(e=None):
                if not usuario_admin_valido(usuario):
                    toast("Somente ADMIN pode descartar uma pendência travada.", error=True)
                    return

                def _cancelar(e=None):
                    dlg_confirmar_descarte.open = False
                    page.update()

                def _confirmar(e=None):
                    dlg_confirmar_descarte.open = False
                    fila_atual = oq.get_all(page)
                    nova = [it for it in fila_atual if it.get("_review_id") != review_id]
                    oq.set_all(page, nova)
                    atualizar_badge_sync()
                    toast("Pendência descartada.")
                    _reabrir()

                dlg_confirmar_descarte = ft.AlertDialog(
                    modal=True,
                    title=ft.Text("Descartar pendência?"),
                    content=ft.Text(
                        f"\"{descricao}\" será descartada permanentemente sem sincronizar "
                        "com o servidor. Isso pode representar perda de registro de "
                        "finalização/entrega de ferramenta. Confirma?"
                    ),
                    actions=[
                        ft.TextButton("Cancelar", on_click=_cancelar),
                        ft.Button("Sim, descartar", icon=ft.Icons.DELETE_FOREVER, on_click=_confirmar),
                    ],
                )
                page.overlay.append(dlg_confirmar_descarte)
                dlg_confirmar_descarte.open = True
                page.update()

            return _abrir_confirmacao

        linhas = []
        for item in travados:
            review_id = item.get("_review_id")
            descricao = _descricao_item_offline(item)
            acoes = [ft.TextButton("Tentar novamente", on_click=tentar_novamente(review_id))]
            if "descartar" in acoes_disponiveis_pendencia_travada(usuario):
                acoes.append(
                    ft.TextButton(
                        "Descartar",
                        style=ft.ButtonStyle(color=ft.Colors.RED_600),
                        on_click=confirmar_descarte(review_id, descricao),
                    )
                )
            linhas.append(
                ft.Column(
                    [
                        ft.Text(descricao, weight="bold", selectable=True),
                        ft.Text(
                            item.get("last_error") or "Sem detalhes do erro.",
                            size=12,
                            selectable=True,
                        ),
                        ft.Text(
                            f"Tentativas: {int(item.get('sync_attempts') or 0)}",
                            size=11,
                        ),
                        ft.Row(acoes),
                        ft.Divider(),
                    ],
                    spacing=4,
                    tight=True,
                )
            )

        dialog_travadas = ft.AlertDialog(
            modal=True,
            title=ft.Text("Pendências que precisam de revisão manual"),
            content=ft.Container(
                content=ft.Column(linhas, tight=True, scroll=ft.ScrollMode.AUTO, spacing=6),
                width=420,
                height=420,
            ),
            actions=[ft.TextButton("Fechar", on_click=fechar_travadas)],
        )
        page.overlay.append(dialog_travadas)
        dialog_travadas.open = True
        page.update()

    btn_revisar_pendencias_travadas = ft.IconButton(
        icon=ft.Icons.SYNC_PROBLEM,
        tooltip="Nenhuma pendência travada",
        on_click=abrir_revisao_pendencias_travadas,
    )

    def atualizar_badge_sync():
        n = oq.count(page)
        legacy_count = len(oq.get_legacy_items(page))
        stuck_count = len(oq.get_stuck_items(page))
        sync_badge.visible = n > 0
        sync_badge.content.value = str(n) if n > 0 else ""
        btn_sync.disabled = n == 0
        btn_revisar_pendencias_legadas.disabled = not (is_admin() and legacy_count)
        btn_revisar_pendencias_legadas.tooltip = (
            f"Revisar {legacy_count} pendência(s) antiga(s)"
            if legacy_count
            else "Nenhuma pendência antiga para revisar"
        )
        btn_revisar_pendencias_travadas.disabled = stuck_count == 0
        btn_revisar_pendencias_travadas.tooltip = (
            f"{stuck_count} pendência(s) travada(s) — revisar"
            if stuck_count
            else "Nenhuma pendência travada"
        )
        page.update()

    def avisar_offline_profissional():
        toast(
            "Conexão instável. Sua ação foi salva no aparelho. "
            "Quando estiver com internet melhor, toque em “Sincronizar”.",
            error=True,
        )
        atualizar_badge_sync()

    def _cache_key(nome: str) -> str:
        return f"ui_cache::{nome}"

    def cache_get(nome: str, default=None):
        _ensure_ui_cache_loaded()
        key = _cache_key(nome)
        if key in ui_cache_mem:
            return ui_cache_mem[key]

        if hasattr(page, "client_storage") and page.client_storage is not None:
            try:
                value = page.client_storage.get(key)
                if value is not None:
                    ui_cache_mem[key] = value
                    _save_ui_cache_file()
                    return value
            except Exception:
                pass

        return default

    def cache_set(nome: str, value):
        _ensure_ui_cache_loaded()
        key = _cache_key(nome)
        ui_cache_mem[key] = value
        _save_ui_cache_file()

        if hasattr(page, "client_storage") and page.client_storage is not None:
            try:
                page.client_storage.set(key, value)
            except Exception:
                pass

    def cache_delete(nome: str):
        _ensure_ui_cache_loaded()
        key = _cache_key(nome)

        if key in ui_cache_mem:
            del ui_cache_mem[key]
            _save_ui_cache_file()

        if hasattr(page, "client_storage") and page.client_storage is not None:
            try:
                page.client_storage.remove(key)
            except Exception:
                try:
                    page.client_storage.set(key, None)
                except Exception:
                    pass

    def cache_delete_prefix(prefixo: str):
        _ensure_ui_cache_loaded()
        prefixo_key = _cache_key(prefixo)

        chaves_para_remover = [
            key for key in list(ui_cache_mem.keys())
            if str(key).startswith(prefixo_key)
        ]

        for key in chaves_para_remover:
            ui_cache_mem.pop(key, None)

        if chaves_para_remover:
            _save_ui_cache_file()

        if hasattr(page, "client_storage") and page.client_storage is not None:
            for key in chaves_para_remover:
                try:
                    page.client_storage.remove(key)
                except Exception:
                    try:
                        page.client_storage.set(key, None)
                    except Exception:
                        pass

    def marcar_movimento_liberado_para_coleta(movimento_id: int, liberado: bool = True):
        cache_name = f"movimento_liberado_para_coleta_{int(movimento_id)}"
        if liberado:
            cache_set(cache_name, True)
        else:
            cache_delete(cache_name)

    def movimento_liberado_para_coleta(movimento_id: int) -> bool:
        return bool(cache_get(f"movimento_liberado_para_coleta_{int(movimento_id)}", False))

    def marcar_movimento_criado_por_transferencia(movimento_id: int, criado: bool = True):
        cache_name = f"movimento_criado_por_transferencia_{int(movimento_id)}"
        if criado:
            cache_set(cache_name, True)
        else:
            cache_delete(cache_name)

    def movimento_criado_por_transferencia(movimento_id: int) -> bool:
        return bool(cache_get(f"movimento_criado_por_transferencia_{int(movimento_id)}", False))

    def marcar_movimento_finalizado_localmente(movimento_id: int, finalizado: bool = True):
        cache_name = f"movimento_finalizado_localmente_{int(movimento_id)}"
        if finalizado:
            cache_set(cache_name, True)
        else:
            cache_delete(cache_name)

    def movimento_finalizado_localmente(movimento_id: int) -> bool:
        return bool(cache_get(f"movimento_finalizado_localmente_{int(movimento_id)}", False))

    DEBUG_COL_DROPDOWN = os.getenv("DEBUG_COL_DROPDOWN", "0").strip().lower() not in {"0", "false", "no", "off"}

    def log_col_dropdown(mensagem: str):
        if DEBUG_COL_DROPDOWN:
            print(f"[COL_DROPDOWN] {mensagem}")

    def normalizar_nome_jardineiro_cache(nome: str | None) -> str:
        return "_".join((nome or "").strip().lower().split())

    def marcar_jardineiro_finalizado_localmente(nome: str | None, finalizado: bool = True, finalizado_em: str | None = None):
        nome_norm = normalizar_nome_jardineiro_cache(nome)
        if not nome_norm:
            return
        cache_name = f"jardineiro_finalizado_localmente_{nome_norm}"
        if finalizado:
            cache_set(cache_name, finalizado_em or agora_local_iso())
        else:
            cache_delete(cache_name)

    def jardineiro_finalizado_localmente_em(nome: str | None):
        nome_norm = normalizar_nome_jardineiro_cache(nome)
        if not nome_norm:
            return None
        return cache_get(f"jardineiro_finalizado_localmente_{nome_norm}", None)

    def filtrar_movimentos_nao_finalizados_localmente(movimentos: list[dict] | None) -> list[dict]:
        filtrados = []
        for mv in movimentos or []:
            try:
                mid = int(mv.get("id") or 0)
            except Exception:
                continue
            if mid <= 0:
                continue
            if movimento_finalizado_localmente(mid):
                continue
            filtrados.append(mv)
        return filtrados

    def marcar_movimento_reaberto_entrega(movimento_id: int, reaberto: bool = True):
        cache_name = f"movimento_reaberto_entrega_{int(movimento_id)}"
        if reaberto:
            cache_set(cache_name, True)
        else:
            cache_delete(cache_name)

    def movimento_reaberto_entrega(movimento_id: int) -> bool:
        return bool(cache_get(f"movimento_reaberto_entrega_{int(movimento_id)}", False))

    def marcar_movimento_alterado_pos_reabertura(movimento_id: int, registrado: bool = True):
        cache_name = f"movimento_alterado_pos_reabertura_{int(movimento_id)}"
        if registrado:
            cache_set(cache_name, True)
        else:
            cache_delete(cache_name)

    def movimento_alterado_pos_reabertura(movimento_id: int) -> bool:
        return bool(cache_get(f"movimento_alterado_pos_reabertura_{int(movimento_id)}", False))

    def limpar_estado_reabertura_movimento(movimento_id: int):
        marcar_movimento_reaberto_entrega(movimento_id, False)
        marcar_movimento_alterado_pos_reabertura(movimento_id, False)

    EVENTO_PEDIDO_ALTERADO_REABERTURA = "Pedido alterado após reabertura"
    EVENTO_ENTREGA_FINALIZADA_REABERTURA = "Entrega finalizada após reabertura"

    def registrar_evento_movimento_seguro(
        movimento_id: int,
        evento: str,
        tipo_evento: str,
        detalhes: str | None = None,
    ) -> bool:
        try:
            res = registrar_evento_movimento(
                int(movimento_id),
                evento,
                usuario,
                tipo_evento=tipo_evento,
                detalhes=detalhes,
            )
            if repo.is_offline_queued(res):
                avisar_offline_profissional()
            return True
        except Exception as ex:
            toast(f"Movimento atualizado, mas não foi possível registrar o histórico: {ex}", error=True)
            return False

    def registrar_evento_reabertura_movimento(
        movimento_id: int,
        evento: str,
        tipo_evento: str = "PEDIDO_EDITADO",
        detalhes: str | None = None,
    ) -> bool:
        return registrar_evento_movimento_seguro(
            movimento_id,
            evento,
            tipo_evento,
            detalhes,
        )

    def registrar_alteracao_apos_reabertura(movimento_id: int):
        mid = int(movimento_id)
        if not movimento_reaberto_entrega(mid):
            return
        if movimento_alterado_pos_reabertura(mid):
            return
        if registrar_evento_reabertura_movimento(
            mid,
            EVENTO_PEDIDO_ALTERADO_REABERTURA,
            "PEDIDO_EDITADO",
            "Pedido alterado apos reabertura.",
        ):
            marcar_movimento_alterado_pos_reabertura(mid, True)

    def registrar_finalizacao_apos_reabertura(movimento_id: int):
        mid = int(movimento_id)
        if not movimento_reaberto_entrega(mid):
            return
        limpar_estado_reabertura_movimento(mid)

    def limpar_cache_movimento_finalizado(movimento_id, finalizado: bool = True):
        try:
            mid = int(movimento_id)
        except Exception:
            return

        movimento_snapshot = cache_get(f"movimento_aberto_{mid}", {}) or {}
        movimentos_cache = cache_get("movimentos_abertos", [])
        nome_jardineiro = ""
        if isinstance(movimento_snapshot, dict):
            nome_jardineiro = movimento_snapshot.get("jardineiro_nome") or ""
        if not nome_jardineiro and isinstance(movimentos_cache, list):
            for mv in movimentos_cache:
                try:
                    if int(mv.get("id") or 0) == mid:
                        nome_jardineiro = mv.get("jardineiro_nome") or ""
                        break
                except Exception:
                    continue

        marcar_movimento_finalizado_localmente(mid, finalizado)
        marcar_jardineiro_finalizado_localmente(nome_jardineiro, finalizado)
        log_col_dropdown(
            f"limpar_cache_movimento_finalizado mid={mid} finalizado={finalizado} "
            f"jardineiro={nome_jardineiro or '-'}"
        )
        if finalizado:
            limpar_estado_reabertura_movimento(mid)

        cache_delete(f"movimento_aberto_{mid}")
        cache_delete(f"itens_movimento_{mid}")
        cache_delete(f"itens_coletados_{mid}")
        cache_delete(f"itens_detalhado_{mid}")
        cache_delete(f"movimento_liberado_para_coleta_{mid}")

        if isinstance(movimentos_cache, list):
            movimentos_cache = [
                mv for mv in movimentos_cache
                if int(mv.get("id") or 0) != mid
            ]
            cache_set("movimentos_abertos", movimentos_cache)

        cache_delete_prefix("movimentos_finalizados_")

    app_config = {"supervisor_pode_ver_historico": False}

    def aplicar_config_historico_local(habilitado: bool) -> bool:
        valor = bool(habilitado)
        app_config["supervisor_pode_ver_historico"] = valor
        cache_set("config_supervisor_pode_ver_historico", valor)
        return valor

    def supervisor_pode_ver_historico() -> bool:
        return bool(app_config.get("supervisor_pode_ver_historico"))

    def carregar_config_historico_supervisor() -> bool:
        valor_cache = bool(
            cache_get(
                "config_supervisor_pode_ver_historico",
                app_config["supervisor_pode_ver_historico"],
            )
        )
        app_config["supervisor_pode_ver_historico"] = valor_cache

        if not usuario.get("id") or not usuario.get("role"):
            return valor_cache

        try:
            return aplicar_config_historico_local(
                obter_config_historico_supervisor(usuario)
            )
        except Exception:
            return valor_cache

    def normalizar_mapa_int(valores: dict | None) -> dict[int, int]:
        return {int(k): max(0, int(v or 0)) for k, v in (valores or {}).items()}

    def inteiro_nao_negativo(valor) -> int:
        try:
            return max(0, int(valor or 0))
        except (TypeError, ValueError):
            return 0

    def saldo_atual_item_movimento(item: dict | None) -> int:
        item = item or {}
        if item.get("saldo_atual") is not None:
            return inteiro_nao_negativo(item.get("saldo_atual"))
        if item.get("qtd_vinculada") is not None:
            return inteiro_nao_negativo(item.get("qtd_vinculada"))

        qtd_coletada = inteiro_nao_negativo(item.get("qtd_coletada"))
        qtd_entregue = inteiro_nao_negativo(item.get("qtd_entregue"))
        qtd_transferida_entrada = inteiro_nao_negativo(item.get("qtd_transferida_entrada"))
        qtd_transferida_saida = inteiro_nao_negativo(item.get("qtd_transferida_saida"))
        return max(
            0,
            qtd_coletada + qtd_transferida_entrada - qtd_entregue - qtd_transferida_saida,
        )

    def item_kind(item: dict) -> str:
        return item.get("kind") or "http"

    def enfileirar_operacao_offline(item: dict, replace_predicate=None):
        current = preparar_pendencia_offline(item, usuario)
        if current is None:
            toast(OFFLINE_QUEUE_AUTH_REQUIRED_MESSAGE, error=True)
            return False

        fila = oq.get_all(page)
        if replace_predicate:
            fila = [existente for existente in fila if not replace_predicate(existente)]
        fila.append(current)
        oq.set_all(page, fila)
        atualizar_badge_sync()
        return True

    def remover_operacoes_offline(predicate):
        fila = oq.get_all(page)
        nova = [item for item in fila if not predicate(item)]
        if len(nova) != len(fila):
            oq.set_all(page, nova)
            atualizar_badge_sync()

    def agora_local_iso() -> str:
        return datetime.now(TZ_BR).isoformat(timespec="seconds")

    def gerar_local_movimento_id() -> str:
        return f"offline:{int(datetime.now(TZ_BR).timestamp() * 1000)}"

    def movimento_offline_local_id(item: dict) -> str:
        local_id = str(item.get("local_id") or "").strip()
        if local_id:
            return local_id
        nome = (item.get("jardineiro_nome") or "").strip().lower().replace(" ", "_") or "sem_nome"
        marcador = item.get("dt_coleta_local") or item.get("server_movimento_id") or "legacy"
        return f"offline:legacy:{nome}:{marcador}"

    def listar_movimentos_offline_local(include_finalizados: bool | None = None) -> list[dict]:
        movimentos = []
        for item in oq.get_all(page):
            if item_kind(item) != "movimento_create_with_items":
                continue
            atual = dict(item)
            atual["local_id"] = movimento_offline_local_id(atual)
            atual["itens"] = normalizar_mapa_int(atual.get("itens"))
            atual["entregas"] = normalizar_mapa_int(atual.get("entregas"))
            finalizado = bool(atual.get("finalize_after_sync"))
            if include_finalizados is True and not finalizado:
                continue
            if include_finalizados is False and finalizado:
                continue
            movimentos.append(atual)

        movimentos.sort(
            key=lambda mv: str(mv.get("dt_entrega_local") or mv.get("dt_coleta_local") or ""),
            reverse=True,
        )
        return movimentos

    def motivo_movimento_offline_oculto_para_coleta(movimento: dict | None) -> str:
        if not movimento:
            return "sem_movimento"
        if movimento.get("finalize_after_sync"):
            return "finalize_after_sync"

        try:
            server_mid = int(movimento.get("server_movimento_id") or 0)
        except Exception:
            server_mid = 0

        if server_mid > 0 and movimento_finalizado_localmente(server_mid):
            return f"server_finalizado_localmente:{server_mid}"

        nome_jardineiro = movimento.get("jardineiro_nome") or ""
        finalizado_em = jardineiro_finalizado_localmente_em(nome_jardineiro)
        if finalizado_em:
            dt_movimento = str(
                movimento.get("dt_coleta_local")
                or movimento.get("dt_entrega_local")
                or movimento.get("updated_at_local")
                or ""
            )
            if not dt_movimento or dt_movimento <= str(finalizado_em):
                return f"jardineiro_finalizado_localmente:{finalizado_em}"

        return ""

    def movimento_offline_visivel_para_coleta(movimento: dict | None) -> bool:
        return not motivo_movimento_offline_oculto_para_coleta(movimento)

    def listar_movimentos_offline_abertos_para_coleta() -> list[dict]:
        return [
            mv
            for mv in listar_movimentos_offline_local(include_finalizados=False)
            if movimento_offline_visivel_para_coleta(mv)
        ]

    def obter_movimento_offline_local(local_id: str | None):
        if not local_id:
            return None
        local_id = str(local_id)
        for item in listar_movimentos_offline_local():
            if movimento_offline_local_id(item) == local_id:
                return item
        return None

    def salvar_movimento_offline_local(item: dict):
        atual = dict(item)
        atual["kind"] = "movimento_create_with_items"
        atual["local_id"] = movimento_offline_local_id(atual)
        atual["itens"] = normalizar_mapa_int(atual.get("itens"))
        atual["entregas"] = normalizar_mapa_int(atual.get("entregas"))
        atual["dt_coleta_local"] = atual.get("dt_coleta_local") or agora_local_iso()
        atual["updated_at_local"] = agora_local_iso()
        enfileirar_operacao_offline(
            atual,
            replace_predicate=lambda existente: (
                item_kind(existente) == "movimento_create_with_items"
                and movimento_offline_local_id(existente) == atual["local_id"]
            ),
        )
        return atual

    def movimento_ids_finalizacao_pendente() -> set[int]:
        ids = set()
        for item in oq.get_all(page):
            if item_kind(item) == "movimento_save_and_finalize":
                movimento_id = int(item.get("movimento_id") or 0)
                if movimento_id > 0:
                    ids.add(movimento_id)
                continue

            if item_kind(item) != "movimento_create_with_items":
                continue
            if not item.get("finalize_after_sync"):
                continue

            movimento_id = int(item.get("server_movimento_id") or 0)
            if movimento_id > 0:
                ids.add(movimento_id)

        return ids

    def mapa_ferramentas_cached() -> dict[int, dict]:
        ferramentas = cache_get("ferramentas_todas", None)
        if not ferramentas:
            ferramentas = cache_get("ferramentas_ativas", [])
        if not ferramentas:
            try:
                ferramentas = listar_ferramentas_cached(ativas_only=False)
            except Exception:
                ferramentas = []

        mapa = {}
        for ferramenta in ferramentas or []:
            try:
                mapa[int(ferramenta["id"])] = ferramenta
            except Exception:
                continue
        return mapa

    def listar_itens_offline_para_exibicao(movimento: dict) -> list[dict]:
        itens = normalizar_mapa_int(movimento.get("itens"))
        entregas = normalizar_mapa_int(movimento.get("entregas"))
        ferramentas_idx = mapa_ferramentas_cached()
        registros = []

        for fid, qtd_coletada in itens.items():
            qtd_coletada = int(qtd_coletada or 0)
            if qtd_coletada <= 0:
                continue

            ferr = ferramentas_idx.get(int(fid), {})
            qtd_entregue = int(entregas.get(int(fid), 0))
            status_calc = "PENDENTE"
            if movimento.get("finalize_after_sync"):
                if qtd_entregue == qtd_coletada:
                    status_calc = "OK"
                elif qtd_entregue > qtd_coletada:
                    status_calc = "SOBRA"
                else:
                    status_calc = "FALTANDO"

            registros.append(
                {
                    "ferramenta_id": int(fid),
                    "ferramenta_nome": ferr.get("nome") or f"Ferramenta #{int(fid)}",
                    "ferramenta_categoria": ferr.get("categoria") or "Sem categoria",
                    "qtd_coletada": qtd_coletada,
                    "qtd_entregue": qtd_entregue,
                    "status_calc": status_calc,
                }
            )

        registros.sort(key=lambda item: (item.get("ferramenta_nome") or "").lower())
        return registros

    def cache_movimento_snapshot(
        movimento_id: int,
        jardineiro_nome_local: str,
        supervisor_nome_local: str | None,
        itens: dict[int, int],
        entregas: dict[int, int] | None = None,
        dt_coleta_local: str | None = None,
    ):
        ferramentas_idx = mapa_ferramentas_cached()
        itens_norm = normalizar_mapa_int(itens)
        entregas_norm = normalizar_mapa_int(entregas)
        dt_coleta_resolvida = dt_coleta_local or agora_local_iso()

        itens_movimento_cache = []
        itens_coletados_cache = []

        for fid, qtd_coletada in itens_norm.items():
            qtd_coletada = int(qtd_coletada or 0)
            if qtd_coletada <= 0:
                continue

            ferr = ferramentas_idx.get(int(fid), {})
            qtd_entregue = int(entregas_norm.get(int(fid), 0))
            itens_movimento_cache.append(
                {
                    "ferramenta_id": int(fid),
                    "qtd_coletada": qtd_coletada,
                }
            )
            itens_coletados_cache.append(
                {
                    "ferramenta_id": int(fid),
                    "ferramenta_nome": ferr.get("nome") or f"Ferramenta #{int(fid)}",
                    "ferramenta_categoria": ferr.get("categoria") or "Sem categoria",
                    "qtd_coletada": qtd_coletada,
                    "qtd_entregue": qtd_entregue,
                }
            )

        cache_set(
            f"movimento_aberto_{int(movimento_id)}",
            {
                "id": int(movimento_id),
                "jardineiro_nome": jardineiro_nome_local,
                "supervisor_nome": supervisor_nome_local,
                "dt_coleta": dt_coleta_resolvida,
            },
        )
        cache_set(f"itens_movimento_{int(movimento_id)}", itens_movimento_cache)
        cache_set(f"itens_coletados_{int(movimento_id)}", itens_coletados_cache)

    def listar_ferramentas_cached(ativas_only: bool = True):
        cache_name = "ferramentas_ativas" if ativas_only else "ferramentas_todas"
        try:
            ferramentas = listar_ferramentas(ativas_only=ativas_only)
            cache_set(cache_name, ferramentas)
            return ferramentas
        except Exception:
            cached = cache_get(cache_name, [])
            if cached:
                return cached
            raise

    def listar_movimentos_abertos_cached():
        try:
            movimentos = listar_movimentos_abertos()
            movimentos = filtrar_movimentos_nao_finalizados_localmente(movimentos)
            cache_set("movimentos_abertos", movimentos)
            return movimentos
        except Exception:
            cached = cache_get("movimentos_abertos", None)
            if cached is not None:
                cached = filtrar_movimentos_nao_finalizados_localmente(cached)
                cache_set("movimentos_abertos", cached)
                return cached
            raise

    def carregar_movimento_aberto_cached(movimento_id: int):
        cache_name = f"movimento_aberto_{int(movimento_id)}"
        try:
            movimento = carregar_movimento_aberto(movimento_id)
            cache_set(cache_name, movimento)
            return movimento
        except Exception:
            cached = cache_get(cache_name, None)
            if cached:
                return cached
            raise

    def listar_itens_movimento_cached(movimento_id: int):
        cache_name = f"itens_movimento_{int(movimento_id)}"
        try:
            itens = listar_itens_movimento(movimento_id)
            cache_set(cache_name, itens)
            return itens
        except Exception:
            cached = cache_get(cache_name, None)
            if cached is not None:
                return cached
            raise

    def listar_itens_coletados_cached(movimento_id: int):
        cache_name = f"itens_coletados_{int(movimento_id)}"
        try:
            itens = listar_itens_coletados(movimento_id)
            cache_set(cache_name, itens)
            return itens
        except Exception:
            cached = cache_get(cache_name, None)
            if cached is not None:
                return cached
            raise

    def listar_movimentos_finalizados_cached(limit: int = 300, user: dict | None = None):
        cache_name = f"movimentos_finalizados_{int(limit)}"
        try:
            movimentos = listar_movimentos_finalizados(limit=limit, user=user)
            cache_set(cache_name, movimentos)
            return movimentos
        except Exception:
            cached = cache_get(cache_name, None)
            if cached is not None:
                return cached
            raise

    def listar_usuarios_cached(user_admin: dict | None = None):
        cache_name = "usuarios_lista"
        try:
            usuarios_cache = listar_usuarios(user_admin)
            cache_set(cache_name, usuarios_cache)
            return usuarios_cache
        except Exception:
            cached = cache_get(cache_name, None)
            if cached is not None:
                return cached
            raise

    def listar_itens_movimento_detalhado_cached(movimento_id: int, user: dict | None = None):
        cache_name = f"itens_detalhado_{int(movimento_id)}"
        try:
            itens = listar_itens_movimento_detalhado(movimento_id, user=user)
            cache_set(cache_name, itens)
            return itens
        except Exception:
            cached = cache_get(cache_name, None)
            if cached is not None:
                return cached
            raise

    def cache_snapshot_entrega_atual(movimento_id: int, entregas: dict[int, int] | None = None):
        try:
            movimento = carregar_movimento_aberto_cached(movimento_id)
        except Exception:
            movimento = cache_get(f"movimento_aberto_{int(movimento_id)}", {}) or {}

        try:
            itens = listar_itens_coletados_cached(movimento_id)
        except Exception:
            itens = cache_get(f"itens_coletados_{int(movimento_id)}", []) or []

        itens_map = {
            int(it.get("ferramenta_id")): (
                inteiro_nao_negativo(it.get("qtd_coletada"))
                + inteiro_nao_negativo(it.get("qtd_transferida_entrada"))
            )
            for it in itens
            if (
                inteiro_nao_negativo(it.get("qtd_coletada"))
                + inteiro_nao_negativo(it.get("qtd_transferida_entrada"))
            ) > 0
        }
        if not itens_map:
            return

        cache_movimento_snapshot(
            int(movimento_id),
            movimento.get("jardineiro_nome") or "-",
            movimento.get("supervisor_nome") or usuario["username"],
            itens_map,
            entregas=entregas,
            dt_coleta_local=movimento.get("dt_coleta"),
        )

        entregas_norm = normalizar_mapa_int(entregas)
        itens_enriquecidos = []
        for item in itens:
            atual = dict(item)
            fid = int(atual.get("ferramenta_id") or 0)
            if fid <= 0:
                continue
            qtd_coletada = inteiro_nao_negativo(atual.get("qtd_coletada"))
            qtd_transferida_entrada = inteiro_nao_negativo(
                atual.get("qtd_transferida_entrada")
            )
            qtd_transferida_saida = inteiro_nao_negativo(
                atual.get("qtd_transferida_saida")
            )
            if qtd_coletada + qtd_transferida_entrada <= 0:
                continue
            qtd_entregue = inteiro_nao_negativo(
                entregas_norm.get(fid, atual.get("qtd_entregue"))
            )
            saldo = max(
                0,
                qtd_coletada
                + qtd_transferida_entrada
                - qtd_entregue
                - qtd_transferida_saida,
            )
            atual["qtd_entregue"] = qtd_entregue
            atual["qtd_vinculada"] = saldo
            atual["saldo_atual"] = saldo
            itens_enriquecidos.append(atual)
        cache_set(f"itens_coletados_{int(movimento_id)}", itens_enriquecidos)

    def existe_movimento_pendente_offline_para(nome: str) -> bool:
        nome_norm = (nome or "").strip().lower()
        if not nome_norm:
            return False

        for item in oq.get_all(page):
            if item_kind(item) != "movimento_create_with_items":
                continue
            if not movimento_offline_visivel_para_coleta(item):
                continue
            if (item.get("jardineiro_nome") or "").strip().lower() == nome_norm:
                return True
        return False

    def offline_enqueue(payload: dict):
        enfileirar_operacao_offline(payload)

    repo.set_offline_queue_callback(offline_enqueue)

    def formatar_data_br(dt_str: str | None) -> str:
        return fmt_dt_br(dt_str) or "-"

    def criar_aba_rolavel(controles):
        return ft.Container(
            expand=True,
            padding=ft.Padding.only(left=16, right=16, top=12, bottom=24),
            content=ft.Column(
                controles,
                expand=True,
                scroll=ft.ScrollMode.AUTO,
            ),
        )

    # =========================================================
    # IMPORT EXCEL - POR CAMINHO DO ARQUIVO
    # =========================================================
    excel_path = ft.TextField(
        label="Importar ferramentas por Excel (.xlsx)",
        hint_text=r"Ex: C:\Users\SeuNome\Desktop\ferramentas.xlsx",
        col={"xs": 12},
    )

    excel_hint = ft.Text(
        "No Windows, cole o caminho completo da planilha .xlsx. No Android, cadastre manualmente.",
        size=11,
        color=ft.Colors.GREY_600,
    )
    def criar_planilha_modelo_excel():
        try:
            pasta_base = os.path.join(os.path.expanduser("~"), "Desktop")
            if not os.path.exists(pasta_base):
                pasta_base = os.path.join(os.path.expanduser("~"), "Downloads")
            if not os.path.exists(pasta_base):
                pasta_base = os.path.expanduser("~")

            caminho_arquivo = os.path.join(pasta_base, "modelo_ferramentas_jardinagem.xlsx")

            wb = Workbook()
            ws = wb.active
            ws.title = "Ferramentas"

            # Cabeçalhos
            ws["A1"] = "nome"
            ws["B1"] = "categoria"
            ws["C1"] = "quantidade_Total"

            # Exemplos
            ws["A2"] = "Tesoura de poda"
            ws["B2"] = "Corte"            

            ws["A3"] = "Enxada"
            ws["B3"] = "Solo"

            ws["A4"] = "Luvas"
            ws["B4"] = "EPI"

            # Largura das colunas
            ws.column_dimensions["A"].width = 28
            ws.column_dimensions["B"].width = 20
            ws.column_dimensions["C"].width = 18

            wb.save(caminho_arquivo)

            toast(f"Planilha modelo criada com sucesso em: {caminho_arquivo}")
            excel_path.value = caminho_arquivo
            page.update()

        except Exception as ex:
            toast(f"Erro ao criar planilha modelo: {ex}", error=True)

    def importar_ferramentas_excel(path: str):
        """
        Excel .xlsx:
        A: nome (obrigatório)
        B: categoria (obrigatória)
        Linha 1 = cabeçalho
        """
        if not is_admin():
            toast("Apenas ADMIN pode importar ferramentas.", error=True)
            return

        if not path:
            toast("Caminho do arquivo vazio.", error=True)
            return

        path = str(path).strip().strip('"').strip("'")

        if not os.path.exists(path):
            toast("Arquivo não encontrado. Confira o caminho.", error=True)
            return

        if not path.lower().endswith(".xlsx"):
            toast("Selecione um arquivo .xlsx", error=True)
            return

        try:
            from openpyxl import load_workbook

            wb = load_workbook(path)
            ws = wb.active

            total = 0
            importadas = 0
            ignoradas = 0
            erros = 0
            sem_categoria = 0

            existentes = listar_ferramentas(ativas_only=False)
            nomes_existentes = set([(f.get("nome") or "").strip().lower() for f in existentes])

            for row in ws.iter_rows(min_row=2, values_only=True):
                total += 1
                nome = (row[0] or "")
                cat = (row[1] or "")
                qtd_total = int(row[2] or 1)

                nome = str(nome).strip()
                cat = str(cat).strip() if cat is not None else ""

                if not nome:
                    ignoradas += 1
                    continue
                if not cat:
                    sem_categoria += 1
                    ignoradas += 1
                    continue

                chave = nome.lower()
                if chave in nomes_existentes:
                    ignoradas += 1
                    continue

                try:
                    criar_ferramenta(nome, cat, qtd_total, usuario)
                    importadas += 1
                    nomes_existentes.add(chave)
                except Exception:
                    erros += 1

            render_ferramentas()
            render_coleta()
            page.update()

            if erros == 0 and sem_categoria == 0:
                toast(
                    f"Importação concluída ✅ Total: {total} | Importadas: {importadas} | Ignoradas: {ignoradas}"
                )
            else:
                toast(
                    f"Importação parcial ⚠️ Total: {total} | Importadas: {importadas} | Ignoradas: {ignoradas} | Sem categoria: {sem_categoria} | Erros: {erros}. Informe a categoria antes do cadastro da ferramenta.",
                    error=True,
                )

        except Exception as ex:
            toast(f"Falha ao importar Excel: {ex}", error=True)

    def on_importar_excel_click(e):
        if not is_admin():
            toast("Apenas ADMIN pode importar ferramentas.", error=True)
            return

        caminho = (excel_path.value or "").strip()
        if not caminho:
            toast("Informe o caminho completo do arquivo .xlsx.", error=True)
            return

        importar_ferramentas_excel(caminho)

    # =========================
    # Login / Logout
    # =========================
    login_user = ft.TextField(label="Usuário", autofocus=True)
    login_pass = ft.TextField(label="Senha", password=True, can_reveal_password=True)
    lembrar_login = ft.Checkbox(label="Lembrar de mim", value=False)
    btn_login = ft.Button("Entrar", icon=ft.Icons.LOGIN)
    login_progress = ft.ProgressRing(width=18, height=18, stroke_width=2, visible=False)
    login_status = ft.Text("", size=12, color=ft.Colors.GREY_400, text_align=ft.TextAlign.CENTER)
    login_state = {
        "running": False,
        "session_seq": 0,
        "active_session_id": 0,
        "navigated_session_id": 0,
    }
    login_state_lock = threading.Lock()
    login_ui_lock = threading.Lock()

    def _log_login(msg: str):
        print(f"[LOGIN] {msg}")

    def _is_login_session_active(session_id: int | None) -> bool:
        if not session_id:
            return False
        with login_state_lock:
            return bool(
                login_state["running"]
                and login_state["active_session_id"] == int(session_id)
            )

    def _start_login_session() -> int | None:
        with login_state_lock:
            if login_state["running"]:
                return None
            login_state["session_seq"] += 1
            session_id = int(login_state["session_seq"])
            login_state["running"] = True
            login_state["active_session_id"] = session_id
            login_state["navigated_session_id"] = 0
            return session_id

    def _close_login_session(session_id: int, reason: str) -> bool:
        with login_state_lock:
            if login_state["active_session_id"] != int(session_id):
                return False
            login_state["running"] = False
            login_state["active_session_id"] = 0
            login_state["navigated_session_id"] = 0
        _log_login(f"loading encerrado | sessao={session_id} motivo={reason}")
        return True

    def _cancel_active_login_session(reason: str):
        with login_state_lock:
            active_session_id = int(login_state.get("active_session_id") or 0)
            was_running = bool(login_state.get("running"))
            login_state["running"] = False
            login_state["active_session_id"] = 0
            login_state["navigated_session_id"] = 0

        if active_session_id or was_running:
            _log_login(
                f"sessao cancelada | sessao={active_session_id} motivo={reason}"
            )

    def _mark_navigation_once(session_id: int) -> bool:
        with login_state_lock:
            if not (
                login_state["running"]
                and login_state["active_session_id"] == int(session_id)
            ):
                return False
            if login_state["navigated_session_id"] == int(session_id):
                return False
            login_state["navigated_session_id"] = int(session_id)
            return True

    def carregar_preferencia_login():
        lembrar = bool(cache_get("login_remember", False))
        username_salvo = cache_get("login_username", "") if lembrar else ""
        login_user.value = username_salvo or ""
        login_pass.value = ""
        lembrar_login.value = lembrar
        login_user.autofocus = not bool(login_user.value)
        login_pass.autofocus = bool(login_user.value)

    def salvar_preferencia_login():
        if lembrar_login.value:
            cache_set("login_remember", True)
            cache_set("login_username", (login_user.value or "").strip())
        else:
            cache_set("login_remember", False)
            cache_set("login_username", "")

    def resetar_estado_login(atualizar: bool = True):
        with login_ui_lock:
            btn_login.disabled = False
            login_user.disabled = False
            login_pass.disabled = False
            lembrar_login.disabled = False
            login_progress.visible = False
            login_status.value = ""
            login_status.color = get_theme_colors()["text_muted"]
            if atualizar:
                page.update()

    def mostrar_login():
        try:
            parar_auto_refresh_solicitacoes()
        except Exception:
            pass
        try:
            parar_auto_refresh_telas()
        except Exception:
            pass
        _cancel_active_login_session("volta para tela de login")
        repo.set_auth_context(None)
        carregar_preferencia_login()
        resetar_estado_login(atualizar=False)
        aplicar_tema_visual(atualizar=False)
        page.appbar = None
        page.controls.clear()
        page.add(login_view)
        page.update()

    def logout(e=None):
        _cancel_active_login_session("logout solicitado")
        repo.set_auth_context(None)
        usuario["id"] = None
        usuario["username"] = None
        usuario["role"] = None
        mostrar_login()
        toast("Você saiu do sistema.")

    btn_logout = ft.IconButton(icon=ft.Icons.LOGOUT, tooltip="Sair", on_click=logout)

    from repo import API_BASE_URL_FALLBACK, API_BASE_URL_PRIMARY

    api_info = ft.Text(
        (
            f"API principal: {API_BASE_URL_PRIMARY}"
            + (f"\nAPI reserva: {API_BASE_URL_FALLBACK}" if API_BASE_URL_FALLBACK else "")
        ),
        size=11,
        color=ft.Colors.GREY_500,
        selectable=True,
        text_align=ft.TextAlign.CENTER,
    )

    login_title_bemvindo = ft.Text(
        "Bem-vindo",
        size=32,
        weight="bold",
        text_align=ft.TextAlign.CENTER,
    )
    login_title_login = ft.Text(
        "Login",
        size=28,
        weight="bold",
        text_align=ft.TextAlign.CENTER,
    )
    login_subtitle = ft.Text(
        "Entre para continuar.",
        size=14,
        color=ft.Colors.GREY_400,
        text_align=ft.TextAlign.CENTER,
    )
    login_background = ft.Container(
        expand=True,
        image=ft.DecorationImage(
            src="assets/logo_p_garden.png",
            #tela ajustada para destacar o card de login, evitando mostrar detalhes da imagem que podem distrair ou não ficarem bem em telas menores
            fit="cover",
            #tela cortada propositalmente para dar destaque ao card de login, evitando mostrar detalhes da imagem que podem distrair ou não ficarem bem em telas menores
            #fit="contain",
            opacity=0.2,
        ),
        bgcolor="#0b1118",
    )
    login_overlay = ft.Container(
        expand=True,
        bgcolor=ft.Colors.with_opacity(0.11, ft.Colors.BLACK),
    )
    login_card = ft.Container(
        width=420,
        padding=30,
        border_radius=20,
        bgcolor=ft.Colors.with_opacity(0.66, "#0f1720"),
        content=ft.Column(
            [
                ft.Container(height=28),
                login_title_bemvindo,
                login_title_login,
                login_subtitle,
                ft.Container(height=10),
                #api_info,
                ft.Divider(),
                ft.Container(height=38),
                login_user,
                login_pass,
                lembrar_login,
                btn_login,
                ft.Row(
                    [login_progress, login_status],
                    alignment=ft.MainAxisAlignment.CENTER,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                ),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
        ),
    )

    login_view = ft.Container(
        expand=True,
        content=ft.Stack(
            [
                login_background,
                login_overlay,
                ft.Container(
                    expand=True,
                    alignment=ft.Alignment(0, 0),
                    content=login_card,
                ),
            ],
            expand=True,
        ),
    )

    # ============================================================
    # VIEW: Ferramentas (CRUD)  [ADMIN]
    # ============================================================
    ferramentas_list = ft.Column(spacing=8)

    campo_tela_inteira = {"xs": 12}
    campo_largo = {"xs": 12, "sm": 7, "md": 8}
    campo_curto = {"xs": 12, "sm": 5, "md": 2}
    botao_form = {"xs": 12, "sm": 12, "md": 2}
    botao_importacao = {"xs": 12, "sm": 6}
    ferramenta_card_info_col = {"xs": 7, "sm": 8}
    ferramenta_card_acoes_col = {"xs": 5, "sm": 4}
    estilo_botao_form = themed_button_style()

    nome_ferr = ft.TextField(
        label="Nome da ferramenta",
        hint_text="Ex: Tesoura de poda",
        col=campo_tela_inteira,
    )
    cat_ferr = ft.TextField(
        label="Categoria",
        hint_text="Ex: Corte, EPI, Limpeza",
        col=campo_largo,
    )
    qtd_total_ferr = ft.TextField(
        label="Quantidade total",
        hint_text="Ex: 2",
        keyboard_type=ft.KeyboardType.NUMBER,
        value="1",
        col=campo_curto,
    )
    show_inativas = ft.Switch(label="Mostrar inativas", value=False)
    editar_qtd_ferr_state = {"id": None, "nome": "", "categoria": ""}
    editar_qtd_ferr_nome = ft.Text("", size=12, color=ft.Colors.GREY_700)
    editar_qtd_ferr_nome_input = ft.TextField(
        label="Nome da ferramenta",
        hint_text="Ex: Tesoura de poda",
        autofocus=True,
    )
    editar_qtd_ferr_categoria_input = ft.TextField(
        label="Categoria",
        hint_text="Ex: Corte, EPI, Limpeza",
    )
    editar_qtd_ferr_input = ft.TextField(
        label="Quantidade total",
        hint_text="Ex: 2",
        keyboard_type=ft.KeyboardType.NUMBER,
    )

    def fechar_editar_qtd_ferramenta(e=None):
        dlg_editar_qtd_ferr.open = False
        editar_qtd_ferr_state["id"] = None
        editar_qtd_ferr_state["nome"] = ""
        editar_qtd_ferr_state["categoria"] = ""
        editar_qtd_ferr_nome.value = ""
        editar_qtd_ferr_nome_input.value = ""
        editar_qtd_ferr_categoria_input.value = ""
        editar_qtd_ferr_input.value = ""
        page.update()

    def confirmar_editar_qtd_ferramenta(e=None):
        if not is_admin():
            toast("Apenas ADMIN pode editar ferramentas.", error=True)
            return

        fid = editar_qtd_ferr_state.get("id")
        if not fid:
            toast("Ferramenta inválida para edição.", error=True)
            return

        nome = (editar_qtd_ferr_nome_input.value or "").strip()
        categoria = (editar_qtd_ferr_categoria_input.value or "").strip()
        if not nome:
            toast("Informe o nome da ferramenta.", error=True)
            return
        if not categoria:
            toast("Informe a categoria da ferramenta.", error=True)
            return

        try:
            qtd_total = int((editar_qtd_ferr_input.value or "").strip())
        except ValueError:
            toast("Quantidade total deve ser um número inteiro.", error=True)
            return

        if qtd_total <= 0:
            toast("Quantidade total deve ser maior que zero.", error=True)
            return

        try:
            res = atualizar_ferramenta(int(fid), nome, categoria, qtd_total, usuario)
            dlg_editar_qtd_ferr.open = False
            if repo.is_offline_queued(res):
                avisar_offline_profissional()
            else:
                toast("Ferramenta atualizada!")
                render_ferramentas()
                render_coleta()
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    dlg_editar_qtd_ferr = ft.AlertDialog(
        modal=True,
        title=ft.Text("Editar ferramenta"),
        content=ft.Column(
            [
                editar_qtd_ferr_nome,
                ft.Text(
                    "Atualize nome, categoria e quantidade total da ferramenta.",
                    size=12,
                    color=ft.Colors.GREY_700,
                ),
                editar_qtd_ferr_nome_input,
                editar_qtd_ferr_categoria_input,
                editar_qtd_ferr_input,
            ],
            tight=True,
            width=360,
        ),
        actions=[
            ft.TextButton("Cancelar", on_click=fechar_editar_qtd_ferramenta),
            ft.Button("Salvar", icon=ft.Icons.SAVE, on_click=lambda e: executar_operacao_ui(confirmar_editar_qtd_ferramenta, e)),
        ],
    )
    if dlg_editar_qtd_ferr not in page.overlay:
        page.overlay.append(dlg_editar_qtd_ferr)

    def abrir_editar_qtd_ferramenta(ferramenta: dict):
        editar_qtd_ferr_state["id"] = int(ferramenta["id"])
        editar_qtd_ferr_state["nome"] = ferramenta.get("nome") or ""
        editar_qtd_ferr_state["categoria"] = ferramenta.get("categoria") or ""
        editar_qtd_ferr_nome.value = f"Ferramenta: {editar_qtd_ferr_state['nome']}"
        editar_qtd_ferr_nome_input.value = editar_qtd_ferr_state["nome"]
        editar_qtd_ferr_categoria_input.value = editar_qtd_ferr_state["categoria"]
        editar_qtd_ferr_input.value = str(int(ferramenta.get("quantidade_total") or 1))
        dlg_editar_qtd_ferr.open = True
        page.update()

    def render_ferramentas():
        ferramentas_list.controls.clear()
        try:
            ferramentas = listar_ferramentas_cached(ativas_only=not show_inativas.value)
        except Exception:
            ferramentas = []
        registrar_assinatura_auto_refresh(
            "ferramentas",
            {
                "ativas_only": not show_inativas.value,
                "itens": ferramentas,
            },
        )

        if not ferramentas:
            ferramentas_list.controls.append(
                ft.Container(content=ft.Text("Nenhuma ferramenta cadastrada ainda."), padding=12)
            )
            page.update()
            return

        for f in ferramentas:
            colors = get_theme_colors()
            ativo = f["ativo"] == 1
            categoria_txt = f.get("categoria") or "Sem categoria"
            qtd_total_txt = int(f.get("quantidade_total") or 0)
            subtitle = f"{categoria_txt} • Total: {qtd_total_txt}"

            badge = ft.Container(
                content=ft.Text("ATIVA" if ativo else "INATIVA", size=11, color=ft.Colors.WHITE),
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=ft.Colors.GREEN_600 if ativo else ft.Colors.GREY_600,
                border_radius=999,
            )

            def make_disable_handler(fid: int):
                def _handler(e):
                    if not is_admin():
                        toast("Apenas ADMIN pode desativar ferramentas.", error=True)
                        return
                    res = desativar_ferramenta(fid, usuario)
                    if repo.is_offline_queued(res):
                        avisar_offline_profissional()
                        return
                    toast("Ferramenta desativada.")
                    render_ferramentas()
                    render_coleta()
                return _handler

            def make_enable_handler(fid: int):
                def _handler(e):
                    if not is_admin():
                        toast("Apenas ADMIN pode reativar ferramentas.", error=True)
                        return
                    res = ativar_ferramenta(fid, usuario)
                    if repo.is_offline_queued(res):
                        avisar_offline_profissional()
                        return
                    toast("Ferramenta reativada.")
                    render_ferramentas()
                    render_coleta()
                return _handler

            def make_edit_qtd_handler(ferramenta_local: dict):
                def _handler(e):
                    if not is_admin():
                        toast("Apenas ADMIN pode editar ferramentas.", error=True)
                        return
                    abrir_editar_qtd_ferramenta(ferramenta_local)
                return _handler

            edit_qtd_button = ft.IconButton(
                icon=ft.Icons.EDIT,
                tooltip="Editar ferramenta",
                on_click=make_edit_qtd_handler(dict(f)),
                icon_color=colors["primary"] if not is_dark_mode() else ft.Colors.BLUE_300,
                disabled=not is_admin(),
                icon_size=21,
                width=36,
                height=36,
                padding=0,
            )

            trailing = (
                ft.IconButton(
                    icon=ft.Icons.BLOCK,
                    tooltip="Desativar",
                    on_click=make_disable_handler(f["id"]),
                    icon_color=ft.Colors.RED_700 if not is_dark_mode() else ft.Colors.RED_400,
                    disabled=not is_admin(),
                    icon_size=22,
                    width=36,
                    height=36,
                    padding=0,
                )
                if ativo
                else ft.IconButton(
                    icon=ft.Icons.UNDO,
                    tooltip="Reativar",
                    on_click=make_enable_handler(f["id"]),
                    icon_color=ft.Colors.GREEN_700 if not is_dark_mode() else ft.Colors.GREEN_600,
                    disabled=not is_admin(),
                    icon_size=22,
                    width=36,
                    height=36,
                    padding=0,
                )
            )

            card = ft.Container(
                content=ft.ResponsiveRow(
                    [
                        ft.Column(
                            [
                                ft.Text(
                                    f["nome"],
                                    weight="bold",
                                    color=colors["text"] if not is_dark_mode() else None,
                                    max_lines=2,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                ft.Text(
                                    subtitle,
                                    size=12,
                                    color=colors["text_muted"] if not is_dark_mode() else ft.Colors.GREY_600,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                            ],
                            col=ferramenta_card_info_col,
                            spacing=2,
                        ),
                        ft.Row(
                            [badge, edit_qtd_button, trailing],
                            alignment=ft.MainAxisAlignment.END,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=4,
                            wrap=True,
                            col=ferramenta_card_acoes_col,
                        ),
                    ],
                    spacing=8,
                    run_spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=12,
                bgcolor=themed_card_bg(),
                border=ft.Border.all(1, colors["card_border"]),
                border_radius=12,
            )
            ferramentas_list.controls.append(card)

        page.update()

    def on_add_ferramenta(e):
        try:
            if not is_admin():
                toast("Apenas ADMIN pode adicionar ferramentas.", error=True)
                return

            nome = (nome_ferr.value or "").strip()
            categoria = (cat_ferr.value or "").strip()
            qtd_total_str = (qtd_total_ferr.value or "1").strip()

            if not nome:
                toast("Informe o nome da ferramenta.", error=True)
                return
            if not categoria:
                toast("Informe a categoria antes de cadastrar a ferramenta.", error=True)
                return

            try:
                qtd_total = int(qtd_total_str)
            except ValueError:
                toast("Quantidade total deve ser um número inteiro.", error=True)
                return

            if qtd_total <= 0:
                toast("Quantidade total deve ser maior que zero.", error=True)
                return

            res = criar_ferramenta(nome, categoria, qtd_total, usuario)

            nome_ferr.value = ""
            cat_ferr.value = ""
            qtd_total_ferr.value = "1"

            if repo.is_offline_queued(res):
                avisar_offline_profissional()
            else:
                toast("Ferramenta cadastrada!")
                render_ferramentas()
                render_coleta()

            page.update()

        except Exception as ex:
            toast(str(ex), error=True)

    btn_add_ferramenta = ft.Button(
        "Adicionar",
        icon=ft.Icons.ADD,
        on_click=lambda e: executar_operacao_ui(on_add_ferramenta, e),
        disabled=True,
        style=estilo_botao_form,
        col=botao_form,
    )

    btn_importar_excel = ft.Button(
        "Importar Excel",
        icon=ft.Icons.UPLOAD_FILE,
        on_click=lambda e: executar_operacao_ui(on_importar_excel_click, e),
        disabled=True,
        style=estilo_botao_form,
        col=botao_importacao,
    )
    btn_modelo_excel = ft.Button(
        "Criar planilha modelo",
        icon=ft.Icons.DESCRIPTION,
        on_click=lambda e: criar_planilha_modelo_excel(),
        disabled=True,
        style=estilo_botao_form,
        col=botao_importacao,
        )

    show_inativas.on_change = lambda e: render_ferramentas()

    ferramentas_view = criar_aba_rolavel(
        [
            ft.Text("Ferramentas", size=22, weight="bold"),
            ft.Text(
                "Cadastre as ferramentas disponíveis para usar nos checklists.",
                size=12,
                color=ft.Colors.GREY_700,
                max_lines=2,
            ),
            ft.Divider(),
            ft.ResponsiveRow([nome_ferr], spacing=8, run_spacing=8),
            ft.ResponsiveRow(
                [cat_ferr, qtd_total_ferr, btn_add_ferramenta],
                spacing=8,
                run_spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.ResponsiveRow([excel_path], spacing=8, run_spacing=8),
            ft.ResponsiveRow(
                [btn_modelo_excel, btn_importar_excel],
                spacing=8,
                run_spacing=8,
            ),
            excel_hint,
            ft.Row([show_inativas]),
            ft.Divider(),
            ft.Text("Lista", weight="bold"),
            ferramentas_list,
        ],
    )

    # ============================================================
    # VIEW: Usuários (somente ADMIN)
    # ============================================================
    usuarios_list = ft.Column(spacing=8)

    usuario_senha_col = {"xs": 12, "sm": 6, "md": 5}
    usuario_role_col = {"xs": 12, "sm": 6, "md": 4}
    usuario_botao_col = {"xs": 12, "md": 3}
    usuario_info_col = {"xs": 12, "sm": 7}
    usuario_acoes_col = {"xs": 12, "sm": 5}

    novo_user = ft.TextField(
        label="Usuário",
        hint_text="Ex: supervisor1",
        col=campo_tela_inteira,
    )
    nova_senha = ft.TextField(
        label="Senha",
        password=True,
        can_reveal_password=True,
        col=usuario_senha_col,
    )
    novo_role = ft.Dropdown(
        label="Tipo de acesso",
        value="SUPERVISOR",
        col=usuario_role_col,
        options=[
            ft.dropdown.Option("SUPERVISOR"),
            ft.dropdown.Option("ADMIN"),
            ft.dropdown.Option("JARDINEIRO"),
        ],
    )
    senha_reset_user = {"id": None, "username": None}
    reset_senha_usuario = ft.Text("", size=12, color=ft.Colors.GREY_700)
    reset_senha_input = ft.TextField(
        label="Nova senha",
        password=True,
        can_reveal_password=True,
        autofocus=True,
    )
    usuario_editando_id = {"id": None}

    def fechar_reset_senha(e=None):
        dlg_reset_senha.open = False
        reset_senha_input.value = ""
        senha_reset_user["id"] = None
        senha_reset_user["username"] = None
        page.update()

    def confirmar_reset_senha(e=None):
        if not is_admin():
            toast("Somente ADMIN pode redefinir senha.", error=True)
            return

        uid = senha_reset_user.get("id")
        username = senha_reset_user.get("username") or ""
        nova = (reset_senha_input.value or "").strip()

        if not uid:
            toast("Usuário inválido para redefinição.", error=True)
            return
        if len(nova) < 4:
            toast("A nova senha deve ter pelo menos 4 caracteres.", error=True)
            return

        try:
            redefinir_senha_usuario(int(uid), nova, usuario)
            senha_reset_user["id"] = None
            senha_reset_user["username"] = None
            dlg_reset_senha.open = False
            reset_senha_input.value = ""
            toast(f"Senha do usuário {username} redefinida com sucesso!")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    dlg_reset_senha = ft.AlertDialog(
        modal=True,
        title=ft.Text("Redefinir senha do usuário"),
        content=ft.Column(
            [
                reset_senha_usuario,
                ft.Text(
                    "A senha atual não é exibida por segurança. Informe uma nova senha para recuperação.",
                    size=12,
                    color=ft.Colors.GREY_700,
                ),
                reset_senha_input,
            ],
            tight=True,
            width=420,
        ),
        actions=[
            ft.TextButton("Cancelar", on_click=fechar_reset_senha),
            ft.TextButton("Salvar nova senha", on_click=confirmar_reset_senha),
        ],
    )
    if dlg_reset_senha not in page.overlay:
        page.overlay.append(dlg_reset_senha)

    def abrir_reset_senha(uid: int, username: str):
        senha_reset_user["id"] = int(uid)
        senha_reset_user["username"] = username
        reset_senha_usuario.value = f"Usuário: {username}"
        reset_senha_input.value = ""
        dlg_reset_senha.open = True
        page.update()

    def render_usuarios():
        usuarios_list.controls.clear()

        if not is_admin():
            usuarios_list.controls.append(
                ft.Container(content=ft.Text("Acesso restrito: somente ADMIN pode gerenciar usuários."), padding=12)
            )
            page.update()
            return

        try:
            usuarios = listar_usuarios_cached(usuario)
        except Exception:
            usuarios_list.controls.append(
                ft.Container(
                    content=ft.Text("Sem internet e sem lista de usuários salva localmente para mostrar agora."),
                    padding=12,
                )
            )
            page.update()
            return

        if not usuarios:
            usuarios_list.controls.append(ft.Container(content=ft.Text("Nenhum usuário cadastrado."), padding=12))
            page.update()
            return

        for u in usuarios:
            uid = int(u.get("id") or 0)
            ativo = u["ativo"] == 1
            username = u.get("username") or ""
            role_atual = (u.get("role") or "SUPERVISOR").strip().upper()
            status_atual = "Ativo" if ativo else "Inativo"
            travar_admin = username == "admin"
            editando = usuario_editando_id.get("id") == uid

            def make_toggle(uid: int):
                def _toggle(e):
                    try:
                        res = set_usuario_ativo(uid, 1 if e.control.value else 0, usuario)
                        if repo.is_offline_queued(res):
                            avisar_offline_profissional()
                            return
                        toast("Usuário atualizado!")
                        render_usuarios()
                    except Exception as ex:
                        toast(str(ex), error=True)
                return _toggle

            def make_reset(uid: int, username: str):
                def _reset(e):
                    abrir_reset_senha(uid, username)
                return _reset

            def make_editar(uid: int, username: str):
                def _editar(e):
                    if not is_admin():
                        toast("Somente ADMIN pode editar usuários.", error=True)
                        return
                    if username == "admin":
                        toast("Não é permitido editar o admin padrão.", error=True)
                        return
                    usuario_editando_id["id"] = uid
                    render_usuarios()
                return _editar

            def make_cancelar_edicao():
                def _cancelar(e):
                    usuario_editando_id["id"] = None
                    render_usuarios()
                return _cancelar

            def make_salvar_edicao(uid: int, username: str, role_atual: str, nome_field, perfil_dropdown):
                def _salvar(e):
                    if not is_admin():
                        toast("Somente ADMIN pode editar usuários.", error=True)
                        return
                    if username == "admin":
                        toast("Não é permitido editar o admin padrão.", error=True)
                        return

                    novo_username = (nome_field.value or "").strip()
                    novo_role = (perfil_dropdown.value or "").strip().upper()
                    if not novo_username:
                        toast("Informe o nome do usuário.", error=True)
                        return
                    if novo_role not in ("ADMIN", "SUPERVISOR", "JARDINEIRO"):
                        toast("Selecione um perfil válido.", error=True)
                        return

                    nome_alterado = novo_username != username
                    perfil_alterado = novo_role != role_atual
                    if not nome_alterado and not perfil_alterado:
                        usuario_editando_id["id"] = None
                        toast("Nenhuma alteração feita.")
                        render_usuarios()
                        return

                    try:
                        offline = False
                        if nome_alterado:
                            res = alterar_nome_usuario(uid, novo_username, usuario)
                            offline = repo.is_offline_queued(res) or offline
                        if perfil_alterado:
                            res = alterar_tipo_usuario(uid, novo_role, usuario)
                            offline = repo.is_offline_queued(res) or offline

                        cache_delete("usuarios_lista")
                        usuario_editando_id["id"] = None
                        if not offline and int(usuario.get("id") or 0) == int(uid):
                            if nome_alterado:
                                usuario["username"] = novo_username
                            if perfil_alterado:
                                usuario["role"] = novo_role

                        if offline:
                            avisar_offline_profissional()
                        else:
                            partes = []
                            if nome_alterado:
                                partes.append("nome")
                            if perfil_alterado:
                                partes.append("perfil")
                            toast(f"Usuário atualizado: {', '.join(partes)}.")
                        render_usuarios()
                    except Exception as ex:
                        toast(str(ex), error=True)
                return _salvar

            if editando:
                nome_usuario_field = ft.TextField(
                    label="Nome",
                    value=username,
                    disabled=travar_admin,
                    col={"xs": 12, "md": 7},
                )
                perfil_dropdown = ft.Dropdown(
                    label="Perfil",
                    value=role_atual,
                    disabled=travar_admin,
                    options=[
                        ft.dropdown.Option("ADMIN"),
                        ft.dropdown.Option("SUPERVISOR"),
                        ft.dropdown.Option("JARDINEIRO"),
                    ],
                    col={"xs": 12, "md": 5},
                )
                themed_input_style(nome_usuario_field)
                themed_input_style(perfil_dropdown)

                controles_usuario = ft.Column(
                    [
                        ft.ResponsiveRow(
                            [nome_usuario_field, perfil_dropdown],
                            spacing=8,
                            run_spacing=8,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row(
                            [
                                ft.Button(
                                    "Salvar",
                                    icon=ft.Icons.SAVE,
                                    disabled=travar_admin,
                                    on_click=make_salvar_edicao(
                                        uid,
                                        username,
                                        role_atual,
                                        nome_usuario_field,
                                        perfil_dropdown,
                                    ),
                                    style=estilo_botao_form,
                                ),
                                ft.TextButton(
                                    "Cancelar",
                                    icon=ft.Icons.CLOSE,
                                    on_click=make_cancelar_edicao(),
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.END,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=8,
                            wrap=True,
                        ),
                    ],
                    spacing=8,
                    col=usuario_acoes_col,
                )
            else:
                controles_usuario = ft.Row(
                    [
                        ft.Switch(
                            label=status_atual,
                            value=ativo,
                            disabled=travar_admin,
                            on_change=make_toggle(uid),
                        ),
                        ft.TextButton(
                            "Redefinir senha",
                            icon=ft.Icons.KEY,
                            disabled=travar_admin,
                            on_click=make_reset(uid, username),
                        ),
                        ft.IconButton(
                            icon=ft.Icons.EDIT,
                            tooltip="Editar usuário",
                            disabled=travar_admin,
                            on_click=make_editar(uid, username),
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.END,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                    wrap=True,
                    col=usuario_acoes_col,
                )

            usuarios_list.controls.append(
                ft.Container(
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                    content=ft.ResponsiveRow(
                        [
                            ft.Column(
                                [
                                    ft.Text(
                                        u["username"],
                                        weight="bold",
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text(
                                        f"Perfil atual: {role_atual}",
                                        size=12,
                                        color=ft.Colors.GREY_600,
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text(
                                        f"Status: {status_atual}",
                                        size=11,
                                        color=ft.Colors.GREY_600,
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                ],
                                col=usuario_info_col,
                                spacing=2,
                            ),
                            controles_usuario,
                        ],
                        spacing=8,
                        run_spacing=8,
                    ),
                )
            )

        page.update()

    def on_criar_usuario(e):
        if not is_admin():
            toast("Somente ADMIN pode criar usuário.", error=True)
            return

        try:
            user = (novo_user.value or "").strip()
            senha = (nova_senha.value or "").strip()
            role = (novo_role.value or "SUPERVISOR").strip().upper()

            if not user:
                toast("Informe o usuário.", error=True)
                return
            if len(senha) < 4:
                toast("Senha deve ter pelo menos 4 caracteres.", error=True)
                return
            if role not in ("SUPERVISOR", "ADMIN", "JARDINEIRO"):
                toast("Selecione um tipo de acesso válido.", error=True)
                return

            res = criar_usuario(user, senha, role, usuario)
            novo_user.value = ""
            nova_senha.value = ""
            novo_role.value = "SUPERVISOR"
            if repo.is_offline_queued(res):
                avisar_offline_profissional()
            else:
                toast(f"Usuário {role} criado com sucesso!")
                render_usuarios()
            page.update()

        except Exception as ex:
            toast(str(ex), error=True)

    btn_criar_usuario = ft.Button(
        "Criar usuário",
        icon=ft.Icons.PERSON_ADD,
        on_click=on_criar_usuario,
        style=estilo_botao_form,
        col=usuario_botao_col,
    )

    usuarios_view = criar_aba_rolavel(
        [
            ft.Text("Usuários", size=22, weight="bold"),
            ft.Text(
                "Somente ADMIN cria e gerencia usuários, inclusive outros administradores quando necessário.",
                size=12,
                color=ft.Colors.GREY_700,
                max_lines=3,
            ),
            ft.Divider(),
            ft.ResponsiveRow([novo_user], spacing=8, run_spacing=8),
            ft.ResponsiveRow(
                [nova_senha, novo_role, btn_criar_usuario],
                spacing=8,
                run_spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Divider(),
            ft.Text("Lista de usuários", weight="bold"),
            usuarios_list,
        ],
    )

    # ============================================================
    # VIEW: Solicitações (JARDINEIRO + Aprovação)
    # ============================================================
    solicitacao_obs_obra = ft.TextField(
        label="Observação da obra",
        hint_text="Ex: Condomínio Alpha - poda externa",
        multiline=True,
        min_lines=2,
        max_lines=4,
    )

    solicitacao_busca = ft.TextField(
        label="Pesquisar ferramenta",
        hint_text="Digite o nome da ferramenta",
        prefix_icon=ft.Icons.SEARCH,
        col=campo_tela_inteira,
    )

    solicitacao_qtd_map = {}
    solicitacao_ferramentas_list = ft.Column(spacing=8)
    solicitacao_item_info_col = {"xs": 12, "sm": 7}
    solicitacao_item_qtd_col = {"xs": 12, "sm": 5}
    solicitacao_acao_col = {"xs": 12, "sm": 4}
    solicitacao_botao_fluxo_col = {"xs": 12, "sm": 6}
    solicitacao_nav_destinations = []
    solicitacao_nav_badges = []
    btn_enviar_solicitacao = ft.Button(
        "Enviar solicitação",
        icon=ft.Icons.SEND,
        style=estilo_botao_form,
        col=solicitacao_botao_fluxo_col,
    )

    historico_solicitacoes_list = ft.Column(spacing=8)

    solicitacoes_pendentes_list = ft.Column(spacing=8)
    solicitacoes_pendentes_state = {"assinatura": None, "quantidade": 0}
    solicitacoes_render_lock = threading.Lock()
    navegacao_tabs_lock = threading.RLock()
    navegacao_loading_lock = threading.Lock()
    navegacao_loading_state = {
        "ativo": False,
        "overlay": None,
        "texto": None,
        "nav": None,
    }
    LOADING_NAVEGACAO_RENDER_DELAY = 0.05
    auto_refresh_solicitacoes_state = {"ativo": False, "thread": None}
    AUTO_REFRESH_SOLICITACOES_INTERVALO = 5
    auto_refresh_telas_state = {
        "ativo": False,
        "thread": None,
        "versao": 0,
        "assinaturas": {},
        "ultimo_historico": 0.0,
    }
    auto_refresh_telas_lock = threading.RLock()
    operacao_ui_state = {"em_andamento": 0}
    operacao_ui_lock = threading.Lock()
    AUTO_REFRESH_TELAS_INTERVALO = 20
    AUTO_REFRESH_HISTORICO_INTERVALO = 60
    solicitacao_fluxo_state = {"ativo": False}

    def lock_ocupado_por_outra_thread(lock) -> bool:
        try:
            adquirido = lock.acquire(blocking=False)
        except Exception:
            return False
        if adquirido:
            lock.release()
            return False
        return True

    def assinatura_auto_refresh(dados) -> str:
        try:
            return json.dumps(dados, sort_keys=True, ensure_ascii=False, default=str)
        except Exception:
            return repr(dados)

    def registrar_assinatura_auto_refresh(chave: str, dados):
        assinatura = assinatura_auto_refresh(dados)
        with auto_refresh_telas_lock:
            auto_refresh_telas_state["assinaturas"][chave] = assinatura
        return assinatura

    def auto_refresh_dados_mudaram(chave: str, dados) -> bool:
        assinatura = assinatura_auto_refresh(dados)
        with auto_refresh_telas_lock:
            assinaturas = auto_refresh_telas_state["assinaturas"]
            if assinatura == assinaturas.get(chave):
                return False
            assinaturas[chave] = assinatura
        return True

    def iniciar_operacao_ui():
        with operacao_ui_lock:
            operacao_ui_state["em_andamento"] = int(operacao_ui_state.get("em_andamento") or 0) + 1

    def finalizar_operacao_ui():
        with operacao_ui_lock:
            operacao_ui_state["em_andamento"] = max(0, int(operacao_ui_state.get("em_andamento") or 0) - 1)

    def operacao_ui_em_andamento() -> bool:
        with operacao_ui_lock:
            return int(operacao_ui_state.get("em_andamento") or 0) > 0

    def executar_operacao_ui(func, *args, **kwargs):
        iniciar_operacao_ui()
        try:
            return func(*args, **kwargs)
        finally:
            finalizar_operacao_ui()

    def atualizar_loading_navegacao(contexto: str):
        try:
            page.update()
        except Exception as ex:
            print(f"Erro ao atualizar loading de navegação ({contexto}): {ex}")

    def mostrar_loading_navegacao(mensagem="Carregando...", atualizar=True):
        with navegacao_loading_lock:
            if navegacao_loading_state["ativo"]:
                return False
            navegacao_loading_state["ativo"] = True
            overlay = navegacao_loading_state.get("overlay")
            texto = navegacao_loading_state.get("texto")
            nav = navegacao_loading_state.get("nav")

        if texto is not None:
            texto.value = mensagem
        if overlay is not None:
            overlay.visible = True
        if nav is not None and hasattr(nav, "disabled"):
            nav.disabled = True

        if atualizar:
            atualizar_loading_navegacao("mostrar")
        return True

    def esconder_loading_navegacao(atualizar=True):
        with navegacao_loading_lock:
            if not navegacao_loading_state["ativo"]:
                return
            navegacao_loading_state["ativo"] = False
            overlay = navegacao_loading_state.get("overlay")
            texto = navegacao_loading_state.get("texto")
            nav = navegacao_loading_state.get("nav")

        if texto is not None:
            texto.value = "Carregando..."
        if overlay is not None:
            overlay.visible = False
        if nav is not None and hasattr(nav, "disabled"):
            nav.disabled = False

        if atualizar:
            atualizar_loading_navegacao("esconder")

    def executar_com_loading(mensagem, func):
        if not mostrar_loading_navegacao(mensagem, atualizar=False):
            return None
        try:
            atualizar_loading_navegacao("mostrar")
            time.sleep(LOADING_NAVEGACAO_RENDER_DELAY)
            return func()
        finally:
            esconder_loading_navegacao(atualizar=False)
            atualizar_loading_navegacao("esconder")

    def texto_badge_solicitacoes(qtd: int) -> str:
        qtd = max(0, int(qtd or 0))
        return "99+" if qtd > 99 else str(qtd)

    def criar_icone_solicitacoes_menu():
        badge_text = ft.Text(
            "",
            size=9,
            color=ft.Colors.WHITE,
            weight="bold",
            text_align=ft.TextAlign.CENTER,
        )
        badge_box = ft.Container(
            content=badge_text,
            visible=False,
            bgcolor=ft.Colors.RED_600,
            border_radius=999,
            height=16,
            width=16,
            alignment=ft.Alignment(0, 0),
            right=-2,
            top=-2,
        )
        solicitacao_nav_badges.append({"box": badge_box, "text": badge_text})

        return ft.Stack(
            [
                ft.Icon(ft.Icons.ASSIGNMENT, size=26),
                badge_box,
            ],
            width=34,
            height=30,
            alignment=ft.Alignment(0, 0),
            clip_behavior=ft.ClipBehavior.NONE,
        )

    def atualizar_badge_solicitacoes_pendentes(qtd: int | None = None, atualizar: bool = False):
        if usuario.get("role") not in ("ADMIN", "SUPERVISOR"):
            qtd = 0
        elif qtd is None:
            try:
                qtd = len(listar_solicitacoes("SOLICITADA", usuario))
            except Exception:
                qtd = int(solicitacoes_pendentes_state.get("quantidade") or 0)

        qtd = max(0, int(qtd or 0))
        solicitacoes_pendentes_state["quantidade"] = qtd
        label = texto_badge_solicitacoes(qtd)

        for badge in solicitacao_nav_badges:
            badge["box"].visible = qtd > 0
            badge["box"].width = 24 if qtd > 99 else 18 if qtd > 9 else 16
            badge["text"].value = label if qtd > 0 else ""

        if atualizar:
            page.update()

    btn_iniciar_solicitacao = ft.ElevatedButton(
        "Iniciar solicitacao",
        icon=ft.Icons.PLAY_ARROW,
        style=estilo_botao_form,
    )
    btn_cancelar_solicitacao = ft.TextButton(
        "Fechar",
        icon=ft.Icons.CLOSE,
        style=estilo_botao_form,
        col=solicitacao_botao_fluxo_col,
    )
    solicitacao_feedback_titulo = ft.Text("", weight="bold", size=16)
    solicitacao_feedback_subtitulo = ft.Text("", size=12, color=ft.Colors.GREY_700)
    solicitacao_feedback_box = ft.Container(
        visible=False,
        padding=14,
        border=ft.Border.all(1, ft.Colors.GREEN_300),
        border_radius=14,
        bgcolor="#17361f",
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.CHECK_CIRCLE, color=ft.Colors.GREEN_300),
                        solicitacao_feedback_titulo,
                    ],
                    spacing=10,
                ),
                solicitacao_feedback_subtitulo,
            ],
            spacing=6,
        ),
    )
    solicitacao_editor = ft.Column(visible=False, spacing=12)
    solicitacao_obs_obra.label = "Local / obra de destino"
    solicitacao_obs_obra.hint_text = "Ex: Condominio Alpha - poda externa"

    def limpar_solicitacao_form():
        solicitacao_obs_obra.value = ""
        solicitacao_busca.value = ""
        solicitacao_qtd_map.clear()

    def atualizar_visibilidade_fluxo_solicitacao():
        ativo = bool(solicitacao_fluxo_state["ativo"])
        btn_iniciar_solicitacao.visible = not ativo
        solicitacao_editor.visible = ativo

    def iniciar_fluxo_solicitacao(e=None):
        solicitacao_fluxo_state["ativo"] = True
        solicitacao_feedback_box.visible = False
        atualizar_visibilidade_fluxo_solicitacao()
        render_lista_ferramentas_solicitacao()
        page.update()

    def encerrar_fluxo_solicitacao(
        feedback_titulo: str | None = None,
        feedback_subtitulo: str | None = None,
    ):
        solicitacao_fluxo_state["ativo"] = False
        limpar_solicitacao_form()
        solicitacao_ferramentas_list.controls.clear()
        if feedback_titulo:
            solicitacao_feedback_titulo.value = feedback_titulo
            solicitacao_feedback_subtitulo.value = feedback_subtitulo or ""
            solicitacao_feedback_box.visible = True
        else:
            solicitacao_feedback_box.visible = False
        atualizar_visibilidade_fluxo_solicitacao()
        page.update()

    def obter_local_obra_solicitacao(sol: dict) -> str:
        local_obra = (sol.get("local_obra") or "").strip()
        if local_obra:
            return local_obra

        observacao = (sol.get("observacao") or "").strip()
        if not observacao:
            return ""

        marcadores_analise = (
            "Item removido:",
            "Analise:",
            "Aprovacao:",
            "Cancelamento:",
        )
        if any(marcador in observacao for marcador in marcadores_analise):
            return ""

        return observacao

    def obter_observacao_analise_solicitacao(sol: dict) -> str:
        observacao = (sol.get("observacao") or "").strip()
        if not observacao:
            return ""

        if (sol.get("local_obra") or "").strip():
            return observacao

        if "Item removido:" in observacao:
            return observacao

        return ""

    def limite_disponivel_solicitacao(ferramenta: dict) -> int:
        valor = ferramenta.get("quantidade_disponivel")
        if valor is None:
            valor = ferramenta.get("quantidade_total")
        try:
            return max(0, int(valor or 0))
        except Exception:
            return 0

    def erro_estoque_solicitacao(ex: Exception) -> bool:
        texto = str(ex or "").lower()
        return (
            "quantidade indispon" in texto
            or "estoque suficiente" in texto
            or "disponivel agora" in texto
            or "disponível agora" in texto
        )

    def fechar_solicitacao_por_estoque(msg: str):
        toast(msg, error=True)
        encerrar_fluxo_solicitacao()

    def ajustar_quantidades_solicitacao(ferramentas: list[dict], avisar_ajustes: bool = False):
        ferramentas_por_id = {
            int(f["id"]): f
            for f in ferramentas
            if f.get("id") is not None
        }
        ajustes = []
        for fid, qtd in list(solicitacao_qtd_map.items()):
            fid_int = int(fid)
            qtd_int = int(qtd or 0)
            if qtd_int <= 0:
                continue
            ferramenta = ferramentas_por_id.get(fid_int)
            if not ferramenta:
                solicitacao_qtd_map[fid_int] = 0
                ajustes.append("uma ferramenta escolhida ficou indisponivel")
                continue
            limite = limite_disponivel_solicitacao(ferramenta)
            if qtd_int > limite:
                solicitacao_qtd_map[fid_int] = limite
                nome = ferramenta.get("nome") or f"#{fid_int}"
                ajustes.append(f"{nome}: ajustado para {limite}")
        if ajustes and avisar_ajustes:
            toast("Estoque atualizado: " + "; ".join(ajustes[:3]), error=True)

    def render_lista_ferramentas_solicitacao(avisar_ajustes: bool = False):
        solicitacao_ferramentas_list.controls.clear()

        if not solicitacao_fluxo_state["ativo"]:
            page.update()
            return

        try:
            ferramentas = listar_ferramentas_cached(ativas_only=True)
        except Exception:
            ferramentas = []
        registrar_assinatura_auto_refresh("solicitacao_ferramentas", ferramentas)
        ajustar_quantidades_solicitacao(ferramentas, avisar_ajustes=avisar_ajustes)

        texto_busca = (solicitacao_busca.value or "").strip().lower()
        if texto_busca:
            ferramentas = [
                f for f in ferramentas
                if texto_busca in (f.get("nome") or "").lower()
                or texto_busca in (f.get("categoria") or "").lower()
            ]

        if not ferramentas:
            solicitacao_ferramentas_list.controls.append(
                ft.Container(
                    content=ft.Text("Nenhuma ferramenta disponível para solicitar."),
                    padding=12,
                )
            )
            page.update()
            return

        for f in ferramentas:
            fid = int(f["id"])
            limite_disponivel = limite_disponivel_solicitacao(f)
            qtd_atual = min(int(solicitacao_qtd_map.get(fid, 0)), limite_disponivel)
            solicitacao_qtd_map[fid] = qtd_atual
            qtd_txt = ft.Text(str(qtd_atual), width=30, text_align=ft.TextAlign.CENTER)

            def make_plus(fid_local: int, txt: ft.Text, limite_local: int, nome_local: str):
                def _plus(e):
                    atual = int(solicitacao_qtd_map.get(fid_local, 0))
                    if atual >= limite_local:
                        solicitacao_qtd_map[fid_local] = limite_local
                        txt.value = str(limite_local)
                        toast(f"Limite disponivel para '{nome_local}': {limite_local}.", error=True)
                        page.update()
                        return
                    solicitacao_qtd_map[fid_local] = min(limite_local, atual + 1)
                    txt.value = str(solicitacao_qtd_map[fid_local])
                    page.update()
                return _plus

            def make_minus(fid_local: int, txt: ft.Text):
                def _minus(e):
                    novo = max(0, int(solicitacao_qtd_map.get(fid_local, 0)) - 1)
                    solicitacao_qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    page.update()
                return _minus

            subtitle = (
                f"{f.get('categoria') or 'Sem categoria'} - "
                f"Disponivel: {limite_disponivel} - "
                f"Estoque total: {int(f.get('quantidade_total') or 0)}"
            )

            solicitacao_ferramentas_list.controls.append(
                ft.Container(
                    content=ft.ResponsiveRow(
                        [
                            ft.Column(
                                [
                                    ft.Text(
                                        f["nome"],
                                        weight="bold",
                                        max_lines=2,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text(
                                        subtitle,
                                        size=12,
                                        color=ft.Colors.GREY_600,
                                        max_lines=2,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                ],
                                col=solicitacao_item_info_col,
                                spacing=2,
                            ),
                            ft.Row(
                                [
                                    ft.IconButton(icon=ft.Icons.REMOVE, on_click=make_minus(fid, qtd_txt)),
                                    qtd_txt,
                                    ft.IconButton(
                                        icon=ft.Icons.ADD,
                                        on_click=make_plus(
                                            fid,
                                            qtd_txt,
                                            limite_disponivel,
                                            f.get("nome") or f"#{fid}",
                                        ),
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.END,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                spacing=4,
                                col=solicitacao_item_qtd_col,
                            ),
                        ],
                        spacing=8,
                        run_spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                )
            )

        page.update()

    solicitacao_busca.on_change = lambda e: render_lista_ferramentas_solicitacao()

    def on_enviar_solicitacao(e):
        try:
            itens = {
                int(fid): int(qtd)
                for fid, qtd in solicitacao_qtd_map.items()
                if int(qtd or 0) > 0
            }
            if not itens:
                toast("Selecione ao menos 1 ferramenta.", error=True)
                return

            try:
                ferramentas_atualizadas = listar_ferramentas_cached(ativas_only=True)
                ferramentas_por_id = {
                    int(f["id"]): f
                    for f in ferramentas_atualizadas
                    if f.get("id") is not None
                }
                for fid, qtd in itens.items():
                    ferramenta = ferramentas_por_id.get(int(fid))
                    if not ferramenta:
                        continue
                    limite = limite_disponivel_solicitacao(ferramenta)
                    if int(qtd) > limite:
                        nome = ferramenta.get("nome") or f"#{fid}"
                        fechar_solicitacao_por_estoque(
                            f"Estoque atualizado: '{nome}' tem {limite} disponivel agora. Abra uma nova solicitacao."
                        )
                        return
            except Exception:
                pass

            local_obra = (solicitacao_obs_obra.value or "").strip()
            if not local_obra:
                toast("Informe o local / obra de destino.", error=True)
                return

            solicitacao_id = criar_solicitacao(local_obra, itens, usuario)

            toast(f"Solicitação enviada com sucesso! #{solicitacao_id}")
            encerrar_fluxo_solicitacao(
                feedback_titulo=f"Solicitação #{solicitacao_id} enviada com sucesso",
                feedback_subtitulo=f"Destino informado: {local_obra}",
            )
            render_historico_solicitacoes()
            page.update()

        except Exception as ex:
            if erro_estoque_solicitacao(ex):
                fechar_solicitacao_por_estoque(
                    f"Erro ao enviar solicitacao: {ex}. Abra uma nova solicitacao para ver o estoque atualizado."
                )
                return
            toast(f"Erro ao enviar solicitação: {ex}", error=True)

    def abrir_dialogo_aprovar_solicitacao(sol: dict):
        local_obra = obter_local_obra_solicitacao(sol)
        campo_obs_analise = ft.TextField(
            label="Observacao da analise ao aprovar (opcional)",
            hint_text="Ex: Pedido conferido e liberado para retirada. Use este campo para orientar o jardineiro ou registrar algum ajuste.",
            multiline=True,
            min_lines=2,
            max_lines=4,
        )
        themed_input_style(campo_obs_analise)

        dlg = None

        def fechar_dlg(e=None):
            dlg.open = False
            page.update()

        def confirmar(e):
            try:
                movimento_id = aprovar_solicitacao(
                    int(sol["id"]),
                    usuario,
                    (campo_obs_analise.value or "").strip(),
                )
                marcar_movimento_finalizado_localmente(int(movimento_id), False)
                marcar_jardineiro_finalizado_localmente(sol.get("jardineiro_nome"), False)
                marcar_movimento_liberado_para_coleta(int(movimento_id), False)
                marcar_movimento_criado_por_transferencia(int(movimento_id), False)
                fechar_dlg()
                toast(f"Solicitacao aprovada! Movimento #{movimento_id} criado.")
                render_solicitacoes_pendentes()
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
            except Exception as ex:
                toast(str(ex), error=True)

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Aprovar solicitacao #{sol.get('id')}"),
            content=ft.Container(
                width=480,
                content=ft.Column(
                    [
                        ft.Text(f"Jardineiro: {sol.get('jardineiro_nome') or '-'}"),
                        ft.Text(f"Local / obra: {local_obra or '-'}"),
                        campo_obs_analise,
                    ],
                    spacing=10,
                    tight=True,
                ),
            ),
            actions=[
                ft.TextButton("Fechar", on_click=fechar_dlg),
                ft.Button("Aprovar", icon=ft.Icons.CHECK, on_click=confirmar),
            ],
        )

        page.overlay.append(dlg)
        dlg.open = True
        page.update()

    def abrir_dialogo_cancelar_solicitacao(sol: dict):
        local_obra = obter_local_obra_solicitacao(sol)
        campo_motivo_cancelamento = ft.TextField(
            label="Motivo do cancelamento",
            hint_text="Explique por que o pedido nao foi aprovado e o que o jardineiro precisa corrigir ou refazer antes de solicitar novamente.",
            multiline=True,
            min_lines=2,
            max_lines=4,
        )
        themed_input_style(campo_motivo_cancelamento)

        dlg = None

        def fechar_dlg(e=None):
            dlg.open = False
            page.update()

        def confirmar(e):
            motivo_cancelamento = (campo_motivo_cancelamento.value or "").strip()
            if not motivo_cancelamento:
                toast("Informe o motivo do cancelamento.", error=True)
                return

            try:
                cancelar_solicitacao(int(sol["id"]), usuario, motivo_cancelamento)
                fechar_dlg()
                toast("Solicitacao cancelada.")
                render_solicitacoes_pendentes()
            except Exception as ex:
                toast(str(ex), error=True)

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Cancelar solicitacao #{sol.get('id')}"),
            content=ft.Container(
                width=480,
                content=ft.Column(
                    [
                        ft.Text(f"Jardineiro: {sol.get('jardineiro_nome') or '-'}"),
                        ft.Text(f"Local / obra: {local_obra or '-'}"),
                        ft.Text(
                            "O motivo informado ficara visivel no historico da solicitacao.",
                            size=12,
                            color=ft.Colors.GREY_700,
                        ),
                        campo_motivo_cancelamento,
                    ],
                    spacing=10,
                    tight=True,
                ),
            ),
            actions=[
                ft.TextButton("Fechar", on_click=fechar_dlg),
                ft.Button("Cancelar solicitacao", icon=ft.Icons.CLOSE, on_click=confirmar),
            ],
        )

        page.overlay.append(dlg)
        dlg.open = True
        page.update()

    def abrir_detalhe_solicitacao(sol: dict, modo_admin: bool = False):
        local_obra = obter_local_obra_solicitacao(sol)
        observacao_analise = obter_observacao_analise_solicitacao(sol)
        motivo_cancelamento = (sol.get("motivo_cancelamento") or "").strip()
        detalhes_list = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO)

        def fechar_dlg(e=None):
            dlg.open = False
            page.update()

        def recarregar():
            try:
                itens = listar_itens_solicitacao(int(sol["id"]), usuario)
            except Exception as ex:
                detalhes_list.controls = [ft.Text(f"Erro ao carregar itens: {ex}", color=ft.Colors.RED_400)]
                page.update()
                return

            detalhes_list.controls.clear()

            if not itens:
                detalhes_list.controls.append(
                    ft.Text("Sem itens nessa solicitação.", color=ft.Colors.GREY_700)
                )
            else:
                for it in itens:
                    fid = int(it["ferramenta_id"])
                    nome = it.get("ferramenta_nome") or f"Ferramenta #{fid}"
                    cat = it.get("ferramenta_categoria") or "Sem categoria"
                    qtd = int(it.get("qtd_solicitada") or 0)

                    actions = ft.Row([], alignment=ft.MainAxisAlignment.END)

                    if modo_admin and sol.get("status") == "SOLICITADA":
                        def make_remover(fid_local: int, nome_local: str):
                            def _remover(e):
                                obs = (campo_obs_remocao.value or "").strip()
                                if not obs:
                                    toast("Informe a observação antes de remover o item.", error=True)
                                    return
                                try:
                                    remover_item_solicitacao(int(sol["id"]), fid_local, obs, usuario)
                                    toast(f"Item '{nome_local}' removido.")
                                    recarregar()
                                    render_solicitacoes_pendentes()
                                except Exception as ex:
                                    toast(str(ex), error=True)
                            return _remover

                        actions = ft.Row(
                            [
                                ft.Button(
                                    "Remover item",
                                    icon=ft.Icons.DELETE_OUTLINE,
                                    on_click=make_remover(fid, nome),
                                )
                            ],
                            alignment=ft.MainAxisAlignment.END,
                        )

                    detalhes_list.controls.append(
                        ft.Container(
                            padding=12,
                            border=ft.Border.all(1, ft.Colors.GREY_200),
                            border_radius=12,
                            content=ft.Column(
                                [
                                    ft.Text(nome, weight="bold"),
                                    ft.Text(cat, size=12, color=ft.Colors.GREY_600),
                                    ft.Text(f"Quantidade solicitada: {qtd}", size=12),
                                    actions,
                                ],
                                spacing=6,
                            ),
                        )
                    )

            page.update()

        campo_obs_remocao = ft.TextField(
            label="Observação para remover item",
            hint_text="Ex: Sem estoque suficiente / item não autorizado",
            multiline=True,
            min_lines=2,
            max_lines=3,
            visible=modo_admin and sol.get("status") == "SOLICITADA",
        )
        themed_input_style(campo_obs_remocao)
        campo_obs_remocao.label = "Observacao da analise para remover item"
        resumo_solicitacao_controls = [
            ft.Text(f"Status: {sol.get('status') or '-'}"),
            ft.Text(f"Jardineiro: {sol.get('jardineiro_nome') or '-'}"),
        ]
        if local_obra:
            resumo_solicitacao_controls.append(ft.Text(f"Local / obra: {local_obra}"))
        if observacao_analise:
            resumo_solicitacao_controls.append(
                ft.Text(f"Observacao da analise: {observacao_analise}")
            )
        if motivo_cancelamento:
            resumo_solicitacao_controls.append(
                ft.Text(f"Motivo do cancelamento: {motivo_cancelamento}")
            )
        resumo_solicitacao_controls.append(
            ft.Text(f"Solicitado em: {formatar_data_br(sol.get('dt_solicitacao'))}")
        )
        resumo_solicitacao_controls.append(
            ft.Text(f"Expira em: {formatar_data_br(sol.get('dt_expiracao'))}")
        )
        if sol.get("aprovado_por_nome"):
            resumo_solicitacao_controls.append(
                ft.Text(f"Aprovado por: {sol.get('aprovado_por_nome')}")
            )
        if sol.get("dt_aprovacao"):
            resumo_solicitacao_controls.append(
                ft.Text(f"Aprovado em: {formatar_data_br(sol.get('dt_aprovacao'))}")
            )
        if sol.get("cancelado_por_nome"):
            resumo_solicitacao_controls.append(
                ft.Text(f"Cancelado por: {sol.get('cancelado_por_nome')}")
            )
        if sol.get("dt_cancelamento"):
            resumo_solicitacao_controls.append(
                ft.Text(f"Cancelado em: {formatar_data_br(sol.get('dt_cancelamento'))}")
            )
        if campo_obs_remocao.visible:
            resumo_solicitacao_controls.append(campo_obs_remocao)
        resumo_solicitacao_controls.extend([ft.Divider(), detalhes_list])

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Solicitação #{sol.get('id')}"),
            content=ft.Container(
                width=580,
                height=560,
                content=ft.Column(
                    resumo_solicitacao_controls,
                    spacing=8,
                    scroll=ft.ScrollMode.AUTO,
                ),
            ),
            actions=[ft.TextButton("Fechar", on_click=fechar_dlg)],
        )

        page.overlay.append(dlg)
        dlg.open = True
        recarregar()
        page.update()

    def fechar_dialogo_temp(dlg):
        dlg.open = False
        page.update()

    def render_historico_solicitacoes():
        historico_solicitacoes_list.controls.clear()

        try:
            solicitacoes = listar_solicitacoes(user=usuario)
        except Exception as ex:
            historico_solicitacoes_list.controls.append(
                ft.Container(content=ft.Text(f"Não foi possível carregar as solicitações: {ex}"), padding=12)
            )
            page.update()
            return

        if not solicitacoes:
            historico_solicitacoes_list.controls.append(
                ft.Container(content=ft.Text("Nenhuma solicitação encontrada."), padding=12)
            )
            page.update()
            return

        for sol in solicitacoes:
            status = sol.get("status") or "-"
            local_obra = obter_local_obra_solicitacao(sol)
            observacao_analise = obter_observacao_analise_solicitacao(sol)
            motivo_cancelamento = (sol.get("motivo_cancelamento") or "").strip()
            badge_bg = ft.Colors.BLUE_600
            if status == "CONVERTIDA":
                badge_bg = ft.Colors.GREEN_600
            elif status in ("CANCELADA", "EXPIRADA"):
                badge_bg = ft.Colors.RED_600

            badge = ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=badge_bg,
                border_radius=999,
                content=ft.Text(status, color=ft.Colors.WHITE, size=11, weight="bold"),
            )

            def make_open(sol_local):
                def _open(e):
                    abrir_detalhe_solicitacao(sol_local, modo_admin=False)
                return _open

            historico_subtitle_controls = [
                ft.Text(
                    f"Local / obra: {local_obra or '-'}",
                    size=12,
                    color=ft.Colors.GREY_600,
                ),
                ft.Text(
                    f"Solicitado em: {formatar_data_br(sol.get('dt_solicitacao'))}",
                    size=12,
                    color=ft.Colors.GREY_600,
                ),
                ft.Text(
                    f"Aprovado por: {sol.get('aprovado_por_nome') or '-'}",
                    size=12,
                    color=ft.Colors.GREY_600,
                ),
                ft.Text(
                    f"Aprovado em: {formatar_data_br(sol.get('dt_aprovacao'))}",
                    size=12,
                    color=ft.Colors.GREY_600,
                ),
            ]
            if observacao_analise:
                historico_subtitle_controls.append(
                    ft.Text(
                        f"Observacao da analise: {observacao_analise}",
                        size=12,
                        color=ft.Colors.GREY_600,
                    )
                )
            if motivo_cancelamento:
                historico_subtitle_controls.append(
                    ft.Text(
                        f"Motivo do cancelamento: {motivo_cancelamento}",
                        size=12,
                        color=ft.Colors.RED_400,
                    )
                )

            historico_solicitacoes_list.controls.append(
                ft.Container(
                    padding=4,
                    content=ft.ListTile(
                        title=ft.Text(
                            f"#{sol.get('id')} - {local_obra or 'Solicitacao sem local informado'}",
                            weight="bold",
                        ),
                        subtitle=ft.Column(historico_subtitle_controls, spacing=0),
                        trailing=badge,
                        on_click=make_open(sol),
                    ),
                )
            )

        page.update()

    btn_iniciar_solicitacao.on_click = iniciar_fluxo_solicitacao
    btn_cancelar_solicitacao.on_click = lambda e: encerrar_fluxo_solicitacao()
    solicitacao_editor.controls = [
        solicitacao_obs_obra,
        ft.ResponsiveRow([solicitacao_busca], spacing=8, run_spacing=8),
        ft.Text("Ferramentas para solicitar", weight="bold"),
        solicitacao_ferramentas_list,
        ft.ResponsiveRow(
            [btn_cancelar_solicitacao, btn_enviar_solicitacao],
            spacing=8,
            run_spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    ]
    atualizar_visibilidade_fluxo_solicitacao()

    solicitacao_view = criar_aba_rolavel(
        [
            ft.Text("Solicitação", size=22, weight="bold"),
            ft.Text(
                "Inicie a solicitação, escolha as ferramentas e conclua. Depois disso a tela fecha sozinha para confirmar que o pedido foi enviado.",
                size=12,
                color=ft.Colors.GREY_700,
                max_lines=3,
            ),
            ft.Divider(),
            btn_iniciar_solicitacao,
            solicitacao_feedback_box,
            solicitacao_editor,
        ],
    )

    historico_solicitacoes_view = criar_aba_rolavel(
        [
            ft.Text("Histórico de solicitações", size=22, weight="bold"),
            ft.Text("Aqui aparecem todas as suas solicitações com status e aprovação.", size=12, color=ft.Colors.GREY_700),
            ft.Divider(),
            historico_solicitacoes_list,
        ],
    )

    btn_enviar_solicitacao.on_click = lambda e: executar_operacao_ui(on_enviar_solicitacao, e)

    def assinatura_solicitacoes_pendentes(solicitacoes: list[dict]) -> tuple:
        return tuple(
            (
                int(sol.get("id") or 0),
                str(sol.get("status") or ""),
                str(sol.get("jardineiro_nome") or ""),
                str(sol.get("local_obra") or ""),
                str(sol.get("observacao") or ""),
                str(sol.get("dt_solicitacao") or ""),
                str(sol.get("dt_expiracao") or ""),
            )
            for sol in (solicitacoes or [])
        )

    def existe_dialogo_aberto() -> bool:
        try:
            return any(bool(getattr(ctrl, "open", False)) for ctrl in page.overlay)
        except Exception:
            return False

    def aba_solicitacoes_ativa() -> bool:
        try:
            return (
                aba_atual.get("key") == "solicitacoes"
                and usuario.get("role") in ("ADMIN", "SUPERVISOR")
            )
        except Exception:
            return False

    def atualizar_solicitacoes_pendentes_se_mudou():
        if usuario.get("role") not in ("ADMIN", "SUPERVISOR") or existe_dialogo_aberto():
            return
        if lock_ocupado_por_outra_thread(navegacao_tabs_lock):
            return

        if not solicitacoes_render_lock.acquire(blocking=False):
            return

        try:
            solicitacoes = listar_solicitacoes("SOLICITADA", usuario)
            atualizar_badge_solicitacoes_pendentes(len(solicitacoes), atualizar=True)
            assinatura = assinatura_solicitacoes_pendentes(solicitacoes)
            if not aba_solicitacoes_ativa():
                solicitacoes_pendentes_state["assinatura"] = assinatura
                return
            if assinatura == solicitacoes_pendentes_state.get("assinatura"):
                return
            if not aba_solicitacoes_ativa() or existe_dialogo_aberto():
                return
            render_solicitacoes_pendentes()
        except Exception as ex:
            print(f"Auto-refresh solicitacoes falhou: {ex}")
        finally:
            solicitacoes_render_lock.release()

    def loop_auto_refresh_solicitacoes():
        while auto_refresh_solicitacoes_state.get("ativo"):
            time.sleep(AUTO_REFRESH_SOLICITACOES_INTERVALO)
            if not auto_refresh_solicitacoes_state.get("ativo"):
                break
            atualizar_solicitacoes_pendentes_se_mudou()

    def iniciar_auto_refresh_solicitacoes():
        if usuario.get("role") not in ("ADMIN", "SUPERVISOR"):
            return
        auto_refresh_solicitacoes_state["ativo"] = True
        thread = auto_refresh_solicitacoes_state.get("thread")
        if thread and thread.is_alive():
            return
        thread = threading.Thread(
            target=loop_auto_refresh_solicitacoes,
            name="solicitacoes-auto-refresh",
            daemon=True,
        )
        auto_refresh_solicitacoes_state["thread"] = thread
        thread.start()

    def parar_auto_refresh_solicitacoes():
        auto_refresh_solicitacoes_state["ativo"] = False

    def sincronizar_auto_refresh_solicitacoes():
        if usuario.get("role") in ("ADMIN", "SUPERVISOR"):
            iniciar_auto_refresh_solicitacoes()
        else:
            parar_auto_refresh_solicitacoes()

    def cadastro_ferramenta_em_edicao() -> bool:
        try:
            return bool(
                (nome_ferr.value or "").strip()
                or (cat_ferr.value or "").strip()
                or (qtd_total_ferr.value or "1").strip() not in ("", "1")
            )
        except Exception:
            return True

    def tela_entrega_visual_ocupada() -> bool:
        try:
            return bool(
                coleta_movimento_id.get("id")
                or dropdown_abertos.value
                or (jardineiro_nome.value or "").strip()
                or (busca_coleta.value or "").strip()
                or (busca_coleta_state.get("texto_aplicado") or "").strip()
                or any(int(qtd or 0) > 0 for qtd in qtd_map.values())
            )
        except Exception:
            return True

    def tela_coleta_visual_ocupada() -> bool:
        try:
            return bool(
                entrega_movimento_id.get("id")
                or dropdown_entrega_abertos.value
                or (obs_entrega.value or "").strip()
                or any(int(qtd or 0) > 0 for qtd in entrega_qtd_map.values())
            )
        except Exception:
            return True

    def historico_ocupado_para_auto_refresh() -> bool:
        try:
            if modo_historico_admin_solicitacoes():
                return filtros_historico_solicitacoes_ativos()
            return filtros_historico_ativos()
        except Exception:
            return True

    def movimentos_filtrados_para_entrega_visual(movimentos: list[dict]) -> list[dict]:
        finalizacoes_pendentes = movimento_ids_finalizacao_pendente()
        abertos_filtrados = []
        for mv in movimentos or []:
            try:
                mid_mv = int(mv.get("id") or 0)
            except Exception:
                continue
            if mid_mv <= 0:
                continue
            if mid_mv in finalizacoes_pendentes:
                continue
            if movimento_finalizado_localmente(mid_mv):
                continue
            if movimento_liberado_para_coleta(mid_mv):
                continue
            abertos_filtrados.append(mv)
        return abertos_filtrados

    def atualizar_auto_refresh_ferramentas():
        if not is_admin() or cadastro_ferramenta_em_edicao():
            return
        ferramentas = listar_ferramentas_cached(ativas_only=not show_inativas.value)
        dados = {
            "ativas_only": not show_inativas.value,
            "itens": ferramentas,
        }
        if auto_refresh_dados_mudaram("ferramentas", dados):
            render_ferramentas()

    def atualizar_auto_refresh_entrega_visual():
        if tela_entrega_visual_ocupada():
            return
        movimentos = listar_movimentos_abertos_cached()
        movimentos = movimentos_filtrados_para_entrega_visual(movimentos)
        if auto_refresh_dados_mudaram("coleta_movimentos_abertos", movimentos):
            render_dropdown_abertos()

    def atualizar_auto_refresh_coleta_visual():
        if tela_coleta_visual_ocupada():
            return
        movimentos = listar_movimentos_abertos_cached()
        try:
            offline_raw = listar_movimentos_offline_local(include_finalizados=False)
        except Exception:
            offline_raw = []
        dados = {
            "backend": movimentos,
            "offline": offline_raw,
            "finalizacoes_pendentes": sorted(movimento_ids_finalizacao_pendente()),
        }
        if auto_refresh_dados_mudaram("entrega_movimentos_abertos", dados):
            render_dropdown_entrega_abertos()

    def atualizar_auto_refresh_solicitacao_jardineiro():
        if usuario.get("role") != "JARDINEIRO" or not solicitacao_fluxo_state["ativo"]:
            return
        ferramentas = listar_ferramentas_cached(ativas_only=True)
        if auto_refresh_dados_mudaram("solicitacao_ferramentas", ferramentas):
            render_lista_ferramentas_solicitacao(avisar_ajustes=True)

    def atualizar_auto_refresh_historico():
        if historico_ocupado_para_auto_refresh():
            return
        agora = time.monotonic()
        ultimo = float(auto_refresh_telas_state.get("ultimo_historico") or 0.0)
        if agora - ultimo < AUTO_REFRESH_HISTORICO_INTERVALO:
            return
        auto_refresh_telas_state["ultimo_historico"] = agora
        if modo_historico_admin_solicitacoes():
            solicitacoes = listar_historico_solicitacoes(user=usuario)
            if auto_refresh_dados_mudaram("historico_solicitacoes_admin", solicitacoes):
                historico_solicitacoes_state["carregado"] = False
                render_historico(recarregar=True)
            return
        movimentos = listar_movimentos_finalizados_cached(limit=300, user=usuario)
        if auto_refresh_dados_mudaram("historico_movimentos", movimentos):
            historico_state["carregado"] = False
            render_historico(recarregar=True)

    def atualizar_aba_atual_se_mudou():
        if not usuario.get("id") or existe_dialogo_aberto() or operacao_ui_em_andamento():
            return
        if not navegacao_tabs_lock.acquire(blocking=False):
            return
        if not auto_refresh_telas_lock.acquire(blocking=False):
            navegacao_tabs_lock.release()
            return
        try:
            key = aba_atual.get("key")
            if key == "ferramentas":
                atualizar_auto_refresh_ferramentas()
            elif key == "coleta":
                atualizar_auto_refresh_entrega_visual()
            elif key == "entrega":
                atualizar_auto_refresh_coleta_visual()
            elif key == "solicitacao":
                atualizar_auto_refresh_solicitacao_jardineiro()
            elif key == "historico":
                atualizar_auto_refresh_historico()
        except Exception as ex:
            print(f"Auto-refresh telas falhou: {ex}")
        finally:
            auto_refresh_telas_lock.release()
            navegacao_tabs_lock.release()

    def loop_auto_refresh_telas(versao: int):
        while (
            auto_refresh_telas_state.get("ativo")
            and int(auto_refresh_telas_state.get("versao") or 0) == int(versao)
        ):
            time.sleep(AUTO_REFRESH_TELAS_INTERVALO)
            if not (
                auto_refresh_telas_state.get("ativo")
                and int(auto_refresh_telas_state.get("versao") or 0) == int(versao)
            ):
                break
            atualizar_aba_atual_se_mudou()

    def iniciar_auto_refresh_telas():
        if not usuario.get("id"):
            return
        with auto_refresh_telas_lock:
            thread = auto_refresh_telas_state.get("thread")
            if auto_refresh_telas_state.get("ativo") and thread and thread.is_alive():
                return
            auto_refresh_telas_state["ativo"] = True
            auto_refresh_telas_state["versao"] = int(auto_refresh_telas_state.get("versao") or 0) + 1
            auto_refresh_telas_state["ultimo_historico"] = 0.0
            versao = int(auto_refresh_telas_state["versao"])
            thread = threading.Thread(
                target=loop_auto_refresh_telas,
                args=(versao,),
                name="telas-auto-refresh",
                daemon=True,
            )
            auto_refresh_telas_state["thread"] = thread
            thread.start()

    def parar_auto_refresh_telas():
        with auto_refresh_telas_lock:
            auto_refresh_telas_state["ativo"] = False
            auto_refresh_telas_state["versao"] = int(auto_refresh_telas_state.get("versao") or 0) + 1

    def render_solicitacoes_pendentes():
        solicitacoes_pendentes_list.controls.clear()

        try:
            solicitacoes = listar_solicitacoes("SOLICITADA", usuario)
            solicitacoes_pendentes_state["assinatura"] = assinatura_solicitacoes_pendentes(solicitacoes)
            atualizar_badge_solicitacoes_pendentes(len(solicitacoes), atualizar=False)
        except Exception as ex:
            solicitacoes_pendentes_list.controls.append(
                ft.Container(content=ft.Text(f"Erro ao carregar solicitações: {ex}"), padding=12)
            )
            page.update()
            return

        if not solicitacoes:
            solicitacoes_pendentes_list.controls.append(
                ft.Container(
                    content=ft.Text(
                        "Nenhuma solicitação pendente. Quando chegar um pedido novo, abra 'Detalhes' para revisar os itens e depois aprove ou cancele.",
                    ),
                    padding=12,
                )
            )
            page.update()
            return

        for sol in solicitacoes:
            local_obra = obter_local_obra_solicitacao(sol)
            observacao_analise = obter_observacao_analise_solicitacao(sol)
            def make_aprovar(sol_local):
                def _aprovar(e):
                    try:
                        abrir_dialogo_aprovar_solicitacao(sol_local)
                    except Exception as ex:
                        toast(str(ex), error=True)
                return _aprovar

            def make_cancelar(sol_local):
                def _cancelar(e):
                    try:
                        abrir_dialogo_cancelar_solicitacao(sol_local)
                    except Exception as ex:
                        toast(str(ex), error=True)
                return _cancelar

            card_controls = [
                ft.Text(
                    f"Solicitação #{sol.get('id')} - {sol.get('jardineiro_nome') or '-'}",
                    weight="bold",
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    f"Local / obra: {local_obra or '-'}",
                    size=12,
                    color=ft.Colors.GREY_600,
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    f"Solicitada em: {formatar_data_br(sol.get('dt_solicitacao'))}",
                    size=12,
                    color=ft.Colors.GREY_600,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    f"Expira em: {formatar_data_br(sol.get('dt_expiracao'))}",
                    size=12,
                    color=ft.Colors.GREY_600,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
            ]
            if observacao_analise:
                card_controls.append(
                    ft.Text(
                        f"Observação da análise: {observacao_analise}",
                        size=12,
                        color=ft.Colors.GREY_600,
                        max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    )
                )
            card_controls.append(
                ft.ResponsiveRow(
                    [
                        ft.Button(
                            "Detalhes",
                            icon=ft.Icons.VISIBILITY,
                            on_click=lambda e, sol_local=sol: abrir_detalhe_solicitacao(sol_local, modo_admin=True),
                            style=estilo_botao_form,
                            col=solicitacao_acao_col,
                        ),
                        ft.Button(
                            "Aprovar",
                            icon=ft.Icons.CHECK,
                            on_click=make_aprovar(sol),
                            style=estilo_botao_form,
                            col=solicitacao_acao_col,
                        ),
                        ft.Button(
                            "Cancelar",
                            icon=ft.Icons.CLOSE,
                            on_click=make_cancelar(sol),
                            style=estilo_botao_form,
                            col=solicitacao_acao_col,
                        ),
                    ],
                    spacing=8,
                    run_spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )

            solicitacoes_pendentes_list.controls.append(
                ft.Container(
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                    content=ft.Column(card_controls, spacing=8),
                )
            )

        page.update()

    solicitacoes_pendentes_view = criar_aba_rolavel(
        [
            ft.Text("Solicitações", size=22, weight="bold", max_lines=1),
            ft.Text(
                "Use 'Detalhes' para revisar os itens. Ao aprovar, o pedido vira uma entrega e a auditoria registra quem aprovou.",
                size=12,
                color=ft.Colors.GREY_700,
                max_lines=4,
            ),
            ft.Divider(),
            solicitacoes_pendentes_list,
        ],
    )
    
    # ============================================================
    # VIEW: Coleta (Check-out)
    # ============================================================
    coleta_title = ft.Text("Entrega", size=22, weight="bold")
    coleta_info = ft.Text(
        "Inicie ou edite uma entrega, pesquise ferramentas e confirme em 'Encerrar entrega'.",
        size=12,
        color=ft.Colors.GREY_700,
    )

    jardineiro_nome = ft.TextField(label="Nome do jardineiro", hint_text="Ex: João", expand=True)
    btn_iniciar = ft.Button("Iniciar entrega", icon=ft.Icons.PLAY_ARROW)

    status_coleta = ft.Text("", color=ft.Colors.GREY_700)

    coleta_movimento_id = {"id": None, "modo": None}
    qtd_map = {}
    # Itens recebidos por transferência (qtd_transferida_entrada > 0) ficam somente
    # leitura na tela Entr. - o backend já bloqueia edição/remoção desses itens
    # (histórico estruturado), então a UI precisa refletir isso antes de tentar.
    entrega_itens_transferidos = {}
    ferramentas_coleta_list = ft.Column(spacing=8)
    busca_coleta_state = {"texto_aplicado": ""}
    busca_coleta_input_col = {"xs": 12, "sm": 12, "md": 8}
    busca_coleta_botao_col = {"xs": 12, "sm": 6, "md": 2}

    busca_coleta = ft.TextField(
        label="Pesquisar ferramenta",
        hint_text="Digite e clique em Pesquisar",
        prefix_icon=ft.Icons.SEARCH,
        col=busca_coleta_input_col,
    )
    btn_pesquisar_coleta = ft.Button(
        "Pesquisar",
        icon=ft.Icons.SEARCH,
        style=estilo_botao_form,
        col=busca_coleta_botao_col,
    )
    btn_limpar_busca_coleta = ft.TextButton(
        "Limpar",
        icon=ft.Icons.CLEAR_ALL,
        style=estilo_botao_form,
        col=busca_coleta_botao_col,
    )

    def carregar_qtds_do_banco(movimento_id: int):
        qtd_map.clear()
        entrega_itens_transferidos.clear()
        itens = listar_itens_movimento_cached(movimento_id)
        for it in itens:
            fid = it["ferramenta_id"]
            qtd_map[fid] = max(
                0,
                inteiro_nao_negativo(it.get("qtd_coletada"))
                + inteiro_nao_negativo(it.get("qtd_transferida_entrada"))
                - inteiro_nao_negativo(it.get("qtd_transferida_saida")),
            )
            qtd_transferida_entrada = inteiro_nao_negativo(it.get("qtd_transferida_entrada"))
            if qtd_transferida_entrada > 0:
                entrega_itens_transferidos[fid] = qtd_transferida_entrada

    def limpar_estado_coleta(status_msg: str = ""):
        coleta_movimento_id["id"] = None
        coleta_movimento_id["modo"] = None
        coleta_movimento_id["editando_pedido"] = False
        qtd_map.clear()
        entrega_itens_transferidos.clear()
        jardineiro_nome.value = ""
        status_coleta.value = status_msg
        btn_encerrar.disabled = True

    def salvar_entrega_offline_pendente(local_id: str, nome: str, itens: dict[int, int]):
        atual = obter_movimento_offline_local(local_id) or {}
        atual.update(
            {
                "local_id": local_id,
                "jardineiro_nome": nome,
                "supervisor_id": usuario["id"],
                "supervisor_nome": usuario["username"],
                "itens": {int(fid): int(qtd) for fid, qtd in itens.items() if int(qtd) > 0},
                "dt_coleta_local": atual.get("dt_coleta_local") or agora_local_iso(),
                "evento_after_itens": {
                    "tipo_evento": "ENTREGA_FINALIZADA",
                    "evento": "Entrega finalizada",
                    "detalhes": "Entrega inicial finalizada offline e sincronizada depois.",
                    "idempotency_key": str(uuid4()),
                },
            }
        )
        salvar_movimento_offline_local(atual)

    def render_lista_ferramentas_coleta():
        ferramentas_coleta_list.controls.clear()

        try:
            ferramentas = listar_ferramentas_cached(ativas_only=True)
        except Exception:
            ferramentas = []

        texto_busca = (busca_coleta_state.get("texto_aplicado") or "").strip().lower()
        if texto_busca:
            ferramentas = [
                f for f in ferramentas
                if texto_busca in (f.get("nome") or "").lower()
                or texto_busca in (f.get("categoria") or "").lower()
            ]

        if not ferramentas:
            ferramentas_coleta_list.controls.append(
                ft.Container(content=ft.Text("Cadastre ferramentas primeiro."), padding=12)
            )
            page.update()
            return

        if not coleta_movimento_id["id"]:
            ferramentas_coleta_list.controls.append(
                ft.Container(content=ft.Text("Inicie uma entrega para marcar as ferramentas."), padding=12)
            )
            page.update()
            return

        # movimentos abertos no servidor
        try:
            movimentos_abertos = listar_movimentos_abertos_cached()
        except Exception:
            movimentos_abertos = []

        # movimentos offline abertos
        try:
            offline_abertos = listar_movimentos_offline_abertos_para_coleta()
        except Exception:
            offline_abertos = []

        movimento_atual_id = str(coleta_movimento_id["id"])

        # Reservas de servidor são usadas somente como fallback para backends antigos.
        # O backend atual já devolve quantidade_disponivel considerando movimentos PENDENTE.
        reservado_outros_servidor = {}
        reservado_outros_offline = {}

        # servidor
        for mv in movimentos_abertos:
            mv_id = str(mv.get("id"))
            if mv_id == movimento_atual_id:
                continue

            try:
                itens_mv = listar_itens_movimento_cached(int(mv["id"]))
            except Exception:
                itens_mv = []

            for it in itens_mv:
                fid = int(it.get("ferramenta_id") or 0)
                qtd = saldo_atual_item_movimento(it)
                if fid <= 0 or qtd <= 0:
                    continue
                reservado_outros_servidor[fid] = reservado_outros_servidor.get(fid, 0) + qtd

        # offline
        for mv in offline_abertos:
            local_id = str(mv.get("local_id") or "")
            if local_id and local_id == movimento_atual_id:
                continue

            itens_mv = normalizar_mapa_int(mv.get("itens"))
            for fid, qtd in itens_mv.items():
                fid = int(fid)
                qtd = int(qtd or 0)
                if fid <= 0 or qtd <= 0:
                    continue
                reservado_outros_offline[fid] = reservado_outros_offline.get(fid, 0) + qtd

        for f in ferramentas:
            fid = int(f["id"])
            qtd_atual = int(qtd_map.get(fid, 0))
            qtd_total = int(f.get("quantidade_total") or 0)
            reservado_offline = int(reservado_outros_offline.get(fid, 0))
            disponivel_backend = f.get("quantidade_disponivel")
            if disponivel_backend is not None:
                disponivel_real = max(
                    0,
                    inteiro_nao_negativo(disponivel_backend) - reservado_offline,
                )
                reservado = max(0, qtd_total - disponivel_real)
            else:
                reservado = (
                    int(reservado_outros_servidor.get(fid, 0))
                    + reservado_offline
                )
                disponivel_real = max(0, qtd_total - reservado)
            limite_para_esse_movimento = max(0, disponivel_real + qtd_atual)
            somente_leitura = int(entrega_itens_transferidos.get(fid, 0)) > 0

            qtd_txt = ft.Text(str(qtd_atual), width=30, text_align=ft.TextAlign.CENTER)

            def make_plus(fid_local: int, txt: ft.Text, limite_local: int):
                def _plus(e):
                    atual = int(qtd_map.get(fid_local, 0))
                    novo = min(limite_local, atual + 1)

                    if novo == atual and atual >= limite_local:
                        toast("Quantidade máxima disponível já atingida para esta ferramenta.", error=True)
                        return

                    qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    page.update()
                return _plus

            def make_minus(fid_local: int, txt: ft.Text):
                def _minus(e):
                    novo = max(0, int(qtd_map.get(fid_local, 0)) - 1)
                    qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    page.update()
                return _minus

            info_estoque = ft.Text(
                f"Categoria: {f.get('categoria') or 'Sem categoria'} • Total: {qtd_total} • Em uso: {reservado} • Disponível: {disponivel_real}",
                size=11,
                color=ft.Colors.GREY_600,
            )

            coluna_nome_itens = [
                ft.Text(f["nome"], weight="bold"),
                info_estoque,
            ]
            if somente_leitura:
                coluna_nome_itens.append(
                    ft.Container(
                        content=ft.Text(
                            "Recebido por transferência — reabra a entrega de origem para ajustar",
                            size=11,
                            color=ft.Colors.WHITE,
                        ),
                        bgcolor="#2D6A4F",
                        border_radius=6,
                        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                    )
                )

            controles_linha = [
                ft.Column(coluna_nome_itens, expand=True, spacing=4),
            ]
            if somente_leitura:
                controles_linha.append(qtd_txt)
            else:
                controles_linha.extend(
                    [
                        ft.IconButton(icon=ft.Icons.REMOVE, on_click=make_minus(fid, qtd_txt)),
                        qtd_txt,
                        ft.IconButton(
                            icon=ft.Icons.ADD,
                            on_click=make_plus(fid, qtd_txt, limite_para_esse_movimento),
                        ),
                    ]
                )

            row = ft.Container(
                content=ft.Row(
                    controles_linha,
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=12,
                border=ft.Border.all(1, ft.Colors.GREY_200),
                border_radius=12,
            )
            ferramentas_coleta_list.controls.append(row)

        page.update()

    def aplicar_busca_coleta(e=None):
        busca_coleta_state["texto_aplicado"] = (busca_coleta.value or "").strip()
        render_lista_ferramentas_coleta()

    def limpar_busca_coleta(e=None):
        busca_coleta.value = ""
        busca_coleta_state["texto_aplicado"] = ""
        render_lista_ferramentas_coleta()

    btn_pesquisar_coleta.on_click = aplicar_busca_coleta
    btn_limpar_busca_coleta.on_click = limpar_busca_coleta
    busca_coleta.on_submit = aplicar_busca_coleta

    btn_encerrar = ft.Button("Encerrar entrega", icon=ft.Icons.CHECK, disabled=True)

    def on_iniciar_coleta(e):
        try:
            nome = (jardineiro_nome.value or "").strip()
            if not nome:
                toast("Informe o nome do jardineiro.", error=True)
                return

            if existe_movimento_pendente_offline_para(nome):
                toast("Já existe uma entrega ABERTA para esse jardineiro.", error=True)
                return

            try:
                movimentos_abertos = listar_movimentos_abertos_cached()
            except Exception:
                movimentos_abertos = []

            if any((m.get("jardineiro_nome") or "").strip().lower() == nome.lower() for m in movimentos_abertos):
                toast("JÃ¡ existe uma entrega ABERTA para esse jardineiro.", error=True)
                return

            mid = criar_movimento(
                nome,
                supervisor_id=usuario["id"],
                supervisor_nome=usuario["username"],
            )
            if repo.is_offline_queued(mid):
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and (item.get("method") or "").upper() == "POST"
                        and item.get("url") == f"{repo.API_BASE_URL}/movimentos"
                        and (item.get("json") or {}).get("jardineiro_nome") == nome
                    )
                )
                coleta_movimento_id["id"] = gerar_local_movimento_id()
                coleta_movimento_id["modo"] = "offline_draft"
                coleta_movimento_id["editando_pedido"] = False
                btn_encerrar.disabled = False
                qtd_map.clear()
                entrega_itens_transferidos.clear()
                status_coleta.value = f"Entrega offline preparada para: {nome}"
                marcar_jardineiro_finalizado_localmente(nome, False)
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return

            marcar_movimento_finalizado_localmente(int(mid), False)
            marcar_jardineiro_finalizado_localmente(nome, False)
            coleta_movimento_id["id"] = mid
            coleta_movimento_id["modo"] = "server"
            coleta_movimento_id["editando_pedido"] = False
            btn_encerrar.disabled = False

            qtd_map.clear()
            entrega_itens_transferidos.clear()
            status_coleta.value = f"Entrega aberta (ID {mid}) para: {nome}"
            toast("Entrega iniciada!")
            render_lista_ferramentas_coleta()
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_iniciar.on_click = lambda e: executar_operacao_ui(on_iniciar_coleta, e)

    def _legacy_on_encerrar_coleta_obsoleto(e):
        try:
            mid = coleta_movimento_id["id"]
            if not mid:
                toast("Nenhuma Entrega aberta.", error=True)
                return

            itens_atuais = normalizar_mapa_int(qtd_map)
            if not any(int(qtd) > 0 for qtd in itens_atuais.values()):
                toast("NÃ£o dÃ¡ pra encerrar sem marcar ao menos 1 ferramenta.", error=True)
                return

            if coleta_movimento_id.get("modo") == "offline_draft":
                salvar_entrega_offline_pendente(
                    str(coleta_movimento_id["id"]),
                    (jardineiro_nome.value or "").strip(),
                    itens_atuais,
                )
                limpar_estado_coleta("Entrega salva offline. Sincronize para enviar ao servidor.")
                render_dropdown_abertos()
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return

            entrou_offline = False
            for fid, qtd in itens_atuais.items():
                if int(qtd) > 0:
                    res = definir_item_coletado(mid, fid, int(qtd))
                else:
                    res = remover_item_movimento(mid, fid)

                if repo.is_offline_queued(res):
                    entrou_offline = True
                    break

            if entrou_offline:
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and str(item.get("url") or "").startswith(f"{repo.API_BASE_URL}/movimentos/{int(mid)}/itens/")
                    )
                )
                enfileirar_operacao_offline(
                    {
                        "kind": "movimento_set_itens",
                        "movimento_id": int(mid),
                        "itens": itens_atuais,
                        "evento_after_itens": {
                            "tipo_evento": "ENTREGA_FINALIZADA",
                            "evento": "Entrega finalizada",
                            "detalhes": "Entrega inicial finalizada apos sincronizacao offline.",
                            "idempotency_key": str(uuid4()),
                        },
                    },
                    replace_predicate=lambda item: (
                        item_kind(item) == "movimento_set_itens"
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                limpar_estado_coleta("Entrega salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return
                toast("Não dá pra encerrar sem marcar ao menos 1 ferramenta.", error=True)
                return

            limpar_estado_coleta("Entrega encerrada. VÃ¡ para a aba Coleta.")
            qtd_map.clear()
            jardineiro_nome.value = ""
            status_coleta.value = "Entrega encerrada. Vá para a aba Coleta."
            btn_encerrar.disabled = True

            render_dropdown_abertos()
            render_lista_ferramentas_coleta()
            toast("Entrega encerrada!")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    def on_encerrar_coleta(e):
        try:
            mid = coleta_movimento_id["id"]
            if not mid:
                toast("Nenhuma Entrega aberta.", error=True)
                return

            itens_atuais = normalizar_mapa_int(qtd_map)
            nome_jardineiro_atual = (jardineiro_nome.value or "").strip()
            pedido_editado_confirmado = bool(coleta_movimento_id.get("editando_pedido")) and not movimento_reaberto_entrega(int(mid))
            if not any(int(qtd) > 0 for qtd in itens_atuais.values()):
                toast("Não dá pra encerrar sem marcar ao menos 1 ferramenta.", error=True)
                return

            if coleta_movimento_id.get("modo") == "offline_draft":
                salvar_entrega_offline_pendente(str(mid), nome_jardineiro_atual, itens_atuais)
                limpar_estado_coleta("Entrega salva offline. Sincronize para enviar ao servidor.")
                render_dropdown_abertos()
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return

            # Itens recebidos por transferência não passam por aqui - a UI já os
            # mostra somente leitura, e o backend bloqueia edição/remoção deles
            # (histórico estruturado). Reenviar o saldo já mesclado de qtd_map
            # via definir_item_coletado sobrescreveria/duplicaria qtd_coletada.
            itens_para_salvar = {
                fid: qtd
                for fid, qtd in itens_atuais.items()
                if int(entrega_itens_transferidos.get(fid, 0)) <= 0
            }

            entrou_offline = False
            for fid, qtd in itens_para_salvar.items():
                if int(qtd) > 0:
                    res = definir_item_coletado(mid, fid, int(qtd))
                else:
                    res = remover_item_movimento(mid, fid)

                if repo.is_offline_queued(res):
                    entrou_offline = True
                    break

            if entrou_offline:
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and str(item.get("url") or "").startswith(f"{repo.API_BASE_URL}/movimentos/{int(mid)}/itens/")
                    )
                )
                enfileirar_operacao_offline(
                    {
                        "kind": "movimento_set_itens",
                        "movimento_id": int(mid),
                        "itens": itens_para_salvar,
                    },
                    replace_predicate=lambda item: (
                        item_kind(item) == "movimento_set_itens"
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                cache_movimento_snapshot(int(mid), nome_jardineiro_atual, usuario["username"], itens_atuais)
                marcar_movimento_liberado_para_coleta(int(mid), True)
                registrar_alteracao_apos_reabertura(int(mid))
                if pedido_editado_confirmado:
                    registrar_evento_movimento_seguro(
                        int(mid),
                        "Pedido editado",
                        "PEDIDO_EDITADO",
                        "Pedido editado na aba Entr. e salvo offline para sincronizacao.",
                    )
                limpar_estado_coleta("Entrega salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return

            cache_movimento_snapshot(int(mid), nome_jardineiro_atual, usuario["username"], itens_atuais)
            marcar_movimento_liberado_para_coleta(int(mid), True)
            registrar_alteracao_apos_reabertura(int(mid))
            if pedido_editado_confirmado:
                registrar_evento_movimento_seguro(
                    int(mid),
                    "Pedido editado",
                    "PEDIDO_EDITADO",
                    "Pedido editado na aba Entr.",
                )
            registrar_evento_movimento_seguro(
                int(mid),
                "Entrega finalizada",
                "ENTREGA_FINALIZADA",
                "Entrega inicial finalizada e liberada para coleta/devolucao.",
            )
            limpar_estado_coleta("Entrega encerrada. Vá para a aba Coleta.")
            render_dropdown_abertos()
            render_dropdown_entrega_abertos()
            render_lista_ferramentas_coleta()
            toast("Entrega encerrada!")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_encerrar.on_click = on_encerrar_coleta

    dropdown_abertos = ft.Dropdown(
        label="Retomar entrega aberta",
        expand=True,
        col={"xs": 12, "md": 6},
    )
    btn_retomar = ft.Button(
        "Carregar",
        icon=ft.Icons.DOWNLOAD,
        col={"xs": 12, "sm": 6, "md": 3},
    )
    btn_editar_pedido = ft.Button(
        "Editar Pedido",
        icon=ft.Icons.EDIT,
        col={"xs": 12, "sm": 6, "md": 3},
    )

    def render_dropdown_abertos():
        try:
            abertos = listar_movimentos_abertos_cached()
        except Exception:
            abertos = []
        finalizacoes_pendentes = movimento_ids_finalizacao_pendente()
        abertos_filtrados = []
        for mv in abertos:
            try:
                mid_mv = int(mv.get("id") or 0)
            except Exception:
                continue
            if mid_mv <= 0:
                continue
            if mid_mv in finalizacoes_pendentes:
                continue
            if movimento_finalizado_localmente(mid_mv):
                continue
            if movimento_liberado_para_coleta(mid_mv):
                continue
            abertos_filtrados.append(mv)
        abertos = abertos_filtrados
        registrar_assinatura_auto_refresh("coleta_movimentos_abertos", abertos)
        dropdown_abertos.options = [
            ft.dropdown.Option(
                key=str(mv["id"]),
                text=f"{mv.get('jardineiro_nome','-')} — {fmt_dt_br(mv.get('dt_coleta'))} — {mv.get('supervisor_nome') or ''}",
            )
            for mv in abertos
        ]
        valid_keys = {opt.key for opt in dropdown_abertos.options}
        if dropdown_abertos.value not in valid_keys:
            dropdown_abertos.value = None
        page.update()

    def on_retomar(e):
        try:
            if not dropdown_abertos.value:
                toast("Selecione uma entrega aberta.", error=True)
                return
            mid = int(dropdown_abertos.value)
            if movimento_finalizado_localmente(mid):
                toast("Esse movimento já foi finalizado. A lista foi atualizada.", error=True)
                limpar_estado_coleta()
                render_dropdown_abertos()
                render_lista_ferramentas_coleta()
                page.update()
                return
            coleta_movimento_id["id"] = mid
            coleta_movimento_id["modo"] = "server"
            coleta_movimento_id["editando_pedido"] = getattr(e, "control", None) == btn_editar_pedido
            btn_encerrar.disabled = False

            try:
                movimentos_abertos = listar_movimentos_abertos_cached()
            except Exception:
                movimentos_abertos = []
            mv_list = [m for m in movimentos_abertos if int(m["id"]) == mid]
            if mv_list:
                jardineiro_nome.value = mv_list[0]["jardineiro_nome"]
                status_coleta.value = f"Entrega aberta (ID {mid}) para: {jardineiro_nome.value}"
            else:
                status_coleta.value = f"Entrega aberta (ID {mid})"

            carregar_qtds_do_banco(mid)
            render_lista_ferramentas_coleta()
            toast("Entrega carregada!")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_retomar.on_click = lambda e: executar_operacao_ui(on_retomar, e)
    btn_editar_pedido.on_click = lambda e: executar_operacao_ui(on_retomar, e)

    def render_coleta():
        render_dropdown_abertos()
        render_lista_ferramentas_coleta()

    coleta_view = criar_aba_rolavel(
        [
            coleta_title,
            coleta_info,
            ft.Divider(),
            ft.ResponsiveRow(
                [dropdown_abertos, btn_retomar, btn_editar_pedido],
                spacing=8,
                run_spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Row([jardineiro_nome, btn_iniciar]),
            status_coleta,
            ft.Divider(),
            ft.Row([btn_encerrar]),
            ft.Divider(),
            ft.ResponsiveRow(
                [busca_coleta, btn_pesquisar_coleta, btn_limpar_busca_coleta],
                spacing=8,
                run_spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Text("Ferramentas (quantidade entregue)", weight="bold"),
            ferramentas_coleta_list,
        ],
    )

    # ============================================================
    # VIEW: Entrega (Check-in)
    # ============================================================
    entrega_title = ft.Text("Coleta", size=22, weight="bold")
    entrega_info = ft.Text(
        "Carregue a entrega, marque a devolução, salve/finalize ou reabra o pedido quando precisar editar.",
        size=12,
        color=ft.Colors.GREY_700,
    )

    entrega_status = ft.Text("", color=ft.Colors.GREY_700)
    entrega_list = ft.Column(spacing=8)
    entrega_acao_meia_col = {"xs": 6, "sm": 4}
    entrega_acao_larga_col = {"xs": 12, "sm": 4}

    btn_salvar_entrega = ft.Button(
        "Salvar Coleta",
        icon=ft.Icons.SAVE,
        disabled=True,
        col=entrega_acao_meia_col,
    )
    obs_entrega = ft.TextField(label="Observação (opcional)", multiline=True, min_lines=2, max_lines=4)
    btn_finalizar = ft.Button(
        "Finalizar",
        icon=ft.Icons.CHECK,
        disabled=True,
        col=entrega_acao_meia_col,
    )
    btn_reabrir_entrega = ft.Button(
        "Reabrir Entrega",
        icon=ft.Icons.UNDO,
        disabled=True,
        col=entrega_acao_larga_col,
    )

    entrega_movimento_id = {"id": None, "modo": None}
    entrega_qtd_map = {}

    MENSAGEM_MOVIMENTACAO_OFFLINE = (
        "A movimentação de ferramenta exige conexão com o servidor para evitar conflito de estoque."
    )
    TIPOS_MOVIMENTACAO_FERRAMENTA = {
        "TRANSFERIR",
        "DEVOLVER_ESTOQUE",
    }
    movimentacao_ferramenta_state = {
        "movimento_id": None,
        "ferramenta_id": None,
        "ferramenta_nome": "",
        "saldo_atual": 0,
        "quantidade_selecionada": 0,
        "responsavel_atual_id": None,
        "responsavel_atual_nome": "",
        "destino_atual": "",
        "idempotency_key": None,
        "enviando": False,
        "carregando_responsaveis": False,
        "responsaveis": {},
        "contexto": "entrega",
        "movimento_visual": None,
        "dados_confirmados": None,
    }
    movimentacao_ferramenta_lock = threading.Lock()

    movimentacao_ferramenta_nome = ft.Text("", weight="bold", size=16)
    movimentacao_ferramenta_resumo = ft.Text("", size=12, color=ft.Colors.GREY_700)
    movimentacao_responsavel_atual = ft.Text("", size=12, color=ft.Colors.GREY_700)
    movimentacao_quantidade_selecionada = ft.Text("", size=12, color=ft.Colors.GREY_700)
    movimentacao_resumo_operacao = ft.Text("", size=11, color=ft.Colors.GREY_700)
    movimentacao_quantidade = ft.TextField(
        label="Quantidade a movimentar",
        value="1",
        keyboard_type=ft.KeyboardType.NUMBER,
    )
    movimentacao_tipo = ft.Dropdown(
        label="Tipo de movimentação",
        value="TRANSFERIR",
        options=[
            ft.dropdown.Option(chave, texto, style=estilo_opcao_dropdown_movimentacao())
            for chave, texto in MOVIMENTACAO_TIPO_OPTIONS
        ],
    )
    # Histórico: esse campo já foi Dropdown/DropdownM2 antes e ficava "preso aberto"
    # (caixa cinza) quando reaproveitado com options atribuídas dinamicamente após
    # busca de rede - foi trocado por uma lista de itens clicáveis enquanto a causa
    # exata não estava clara. Depois descobrimos, no dropdown de TIPO logo abaixo, que
    # o sintoma tinha uma causa simples: ft.Dropdown nessa versão do Flet não tem
    # on_change de verdade (só on_select) - o handler antigo nunca era chamado. Com
    # on_select correto e sem overlay_color, validamos em
    # teste_dropdown_responsavel_isolado.py (Dropdown vazio, populado via thread,
    # reaberto repetidas vezes) que o padrão funciona sem caixa cinza - por isso
    # voltamos para Dropdown aqui, mais compacto com muitos usuários cadastrados. Não
    # apague esse teste isolado - é a referência caso o problema volte.
    movimentacao_novo_responsavel_dropdown = ft.Dropdown(
        label="Novo responsável",
        options=[],
        disabled=True,
    )
    movimentacao_novo_responsavel_mensagem = ft.Text(
        MOVIMENTACAO_SEM_RESPONSAVEIS_MSG, size=11, color=ft.Colors.GREY_500, visible=False
    )
    # Além do dropdown (usuários cadastrados), aceita nome livre - mesmo padrão já
    # usado no campo "Nome do jardineiro" da abertura manual de checklist: um
    # TextField simples, sem sugestões. Selecionar uma opção limpa este campo e
    # vice-versa (mutuamente exclusivos - só um dos dois é enviado ao backend).
    movimentacao_novo_responsavel_nome_livre = ft.TextField(
        label="Ou digite um nome",
        hint_text="Para quem ainda não tem cadastro",
    )
    movimentacao_novo_responsavel_container = ft.Container(
        visible=True,
        content=ft.Column(
            [
                movimentacao_novo_responsavel_dropdown,
                movimentacao_novo_responsavel_mensagem,
                movimentacao_novo_responsavel_nome_livre,
            ],
            spacing=6,
            tight=True,
        ),
    )
    movimentacao_destino = ft.TextField(
        label="Novo destino/local",
        hint_text="Informe o novo local da ferramenta",
        visible=True,
    )
    movimentacao_observacao = ft.TextField(
        label="Observação",
        hint_text="Informe o motivo da devolução ou da troca de responsável.",
        multiline=True,
        min_lines=2,
        max_lines=4,
    )
    movimentacao_progress = ft.ProgressRing(width=20, height=20, stroke_width=2, visible=False)

    for controle_movimentacao in (
        movimentacao_quantidade,
        movimentacao_tipo,
        movimentacao_novo_responsavel_dropdown,
        movimentacao_destino,
        movimentacao_observacao,
        movimentacao_novo_responsavel_nome_livre,
    ):
        themed_input_style(controle_movimentacao)

    aplicar_estilo_dropdown_movimentacao(movimentacao_tipo)
    aplicar_estilo_dropdown_movimentacao(movimentacao_novo_responsavel_dropdown)

    def construir_options_novo_responsavel(
        responsaveis_disponiveis: list[dict], responsavel_atual_id
    ) -> list[ft.dropdown.Option]:
        elegiveis = [
            responsavel
            for responsavel in responsaveis_disponiveis
            if responsavel_atual_id is None or int(responsavel["id"]) != responsavel_atual_id
        ]
        return [
            ft.dropdown.Option(
                str(int(responsavel["id"])),
                formatar_label_responsavel(responsavel),
                style=estilo_opcao_dropdown_movimentacao(),
            )
            for responsavel in elegiveis
        ]

    def selecionar_novo_responsavel_dropdown(e=None):
        if movimentacao_novo_responsavel_dropdown.value:
            movimentacao_novo_responsavel_nome_livre.value = ""
        atualizar_resumo_operacao_movimentacao()
        page.update()

    def alterar_nome_livre_novo_responsavel(e=None):
        if (movimentacao_novo_responsavel_nome_livre.value or "").strip():
            movimentacao_novo_responsavel_dropdown.value = None
        atualizar_resumo_operacao_movimentacao()
        page.update()

    # on_select, não on_change - ft.Dropdown não tem on_change de verdade nessa
    # versão do Flet (só on_select); ver histórico no comentário da declaração acima.
    movimentacao_novo_responsavel_dropdown.on_select = selecionar_novo_responsavel_dropdown
    movimentacao_novo_responsavel_nome_livre.on_change = alterar_nome_livre_novo_responsavel

    def atualizar_resumo_operacao_movimentacao():
        tipo = (movimentacao_tipo.value or "").strip().upper()
        novo_responsavel_nome = (movimentacao_novo_responsavel_nome_livre.value or "").strip()
        if not novo_responsavel_nome:
            try:
                novo_responsavel_id = int(movimentacao_novo_responsavel_dropdown.value or 0) or None
            except (TypeError, ValueError):
                novo_responsavel_id = None
            if novo_responsavel_id:
                info = (movimentacao_ferramenta_state.get("responsaveis") or {}).get(novo_responsavel_id) or {}
                novo_responsavel_nome = formatar_label_responsavel(info) if info else ""

        movimentacao_resumo_operacao.value = montar_resumo_confirmacao_movimentacao(
            ferramenta_nome=movimentacao_ferramenta_state.get("ferramenta_nome") or "",
            movimento_id=movimentacao_ferramenta_state.get("movimento_id"),
            responsavel_atual_nome=movimentacao_ferramenta_state.get("responsavel_atual_nome") or "",
            destino_atual=movimentacao_ferramenta_state.get("destino_atual") or "",
            saldo_disponivel=int(movimentacao_ferramenta_state.get("saldo_atual") or 0),
            tipo_operacao=tipo,
            quantidade_movimentar=(movimentacao_quantidade.value or "").strip() or "-",
            novo_responsavel_nome=novo_responsavel_nome,
            novo_destino=(movimentacao_destino.value or "").strip(),
        )

    def atualizar_campos_dialogo_movimentacao(e=None):
        tipo = (movimentacao_tipo.value or "").strip().upper()
        movimentacao_novo_responsavel_container.visible = tipo_movimentacao_exige_responsavel(tipo)
        movimentacao_novo_responsavel_mensagem.visible = not movimentacao_ferramenta_state.get(
            "responsaveis"
        )
        movimentacao_destino.visible = tipo == "TRANSFERIR"
        movimentacao_destino.label = "Novo destino/local"
        if tipo == "DEVOLVER_ESTOQUE":
            movimentacao_observacao.label = "Observação / motivo da devolução"
        elif tipo_movimentacao_exige_responsavel(tipo):
            movimentacao_observacao.label = "Observação / motivo da troca de responsável"
        else:
            movimentacao_observacao.label = "Observação"
        atualizar_resumo_operacao_movimentacao()
        if e is not None:
            page.update()

    movimentacao_tipo.on_select = atualizar_campos_dialogo_movimentacao
    movimentacao_quantidade.on_change = lambda e: atualizar_resumo_operacao_movimentacao()
    # A seleção do dropdown de responsável já atualiza o resumo via on_select
    # (selecionar_novo_responsavel_dropdown), não precisa de handler aqui.
    movimentacao_destino.on_change = lambda e: atualizar_resumo_operacao_movimentacao()
    movimentacao_observacao.on_change = lambda e: atualizar_resumo_operacao_movimentacao()

    def erro_conexao_movimentacao(ex: Exception) -> bool:
        if isinstance(ex, repo.TemporaryConnectionError):
            return True
        detalhe = str(ex or "").strip().lower()
        if MENSAGEM_MOVIMENTACAO_OFFLINE.casefold() in detalhe.casefold():
            return True
        return any(
            termo in detalhe
            for termo in (
                "sem conexão",
                "sem conexao",
                "exige conexão",
                "exige conexao",
                "connection",
                "timeout",
                "offline",
                "temporarily unavailable",
                "max retries",
            )
        )

    def extrair_movimento_destino_id(resultado) -> int | None:
        if not isinstance(resultado, dict):
            return None
        for chave in ("movimento_destino_id", "destino_movimento_id"):
            try:
                valor = int(resultado.get(chave) or 0)
            except (TypeError, ValueError):
                valor = 0
            if valor > 0:
                return valor
        movimento_destino = resultado.get("movimento_destino")
        if isinstance(movimento_destino, dict):
            try:
                valor = int(movimento_destino.get("id") or 0)
            except (TypeError, ValueError):
                valor = 0
            if valor > 0:
                return valor
        return None

    def invalidar_cache_apos_movimentacao(movimento_origem_id: int, movimento_destino_id: int | None = None):
        ids_movimentos = {int(movimento_origem_id)}
        if movimento_destino_id:
            ids_movimentos.add(int(movimento_destino_id))

        for mid_cache in ids_movimentos:
            cache_delete(f"movimento_aberto_{mid_cache}")
            cache_delete(f"itens_movimento_{mid_cache}")
            cache_delete(f"itens_coletados_{mid_cache}")
            cache_delete(f"itens_detalhado_{mid_cache}")

        cache_delete("movimentos_abertos")
        cache_delete("ferramentas_ativas")
        cache_delete("ferramentas_todas")
        cache_delete_prefix("movimentos_finalizados_")

    def atualizar_telas_apos_movimentacao(resultado, contexto: str, movimento_visual: dict | None):
        movimento_origem_id = int(movimentacao_ferramenta_state["movimento_id"])
        ferramenta_movimentada_id = int(movimentacao_ferramenta_state["ferramenta_id"])
        quantidade_movimentada = int(
            (movimentacao_ferramenta_state.get("dados_confirmados") or {}).get("quantidade") or 0
        )
        movimento_destino_id = extrair_movimento_destino_id(resultado)
        ids_alterados = {movimento_origem_id}
        if movimento_destino_id:
            ids_alterados.add(movimento_destino_id)
            marcar_movimento_finalizado_localmente(movimento_destino_id, False)
            marcar_movimento_liberado_para_coleta(movimento_destino_id, True)
            marcar_movimento_criado_por_transferencia(movimento_destino_id, True)

        movimento_carregado = entrega_movimento_id.get("id")
        try:
            movimento_carregado_id = int(movimento_carregado or 0)
        except (TypeError, ValueError):
            movimento_carregado_id = 0
        recarregar_entrega_carregada = (
            entrega_movimento_id.get("modo") == "server"
            and movimento_carregado_id in ids_alterados
        )

        quantidades_locais_apos_movimentacao = dict(entrega_qtd_map)
        if recarregar_entrega_carregada:
            quantidades_locais_apos_movimentacao = ajustar_quantidades_coleta_apos_movimentacao(
                quantidades_locais_apos_movimentacao,
                ferramenta_movimentada_id,
                quantidade_movimentada,
            )

        invalidar_cache_apos_movimentacao(movimento_origem_id, movimento_destino_id)
        historico_state["carregado"] = False

        # Best-effort: sincroniza o status OK/PENDENTE do movimento de origem quando a
        # transferência parte do detalhe de um checklist já finalizado - só nesse caso
        # o movimento não está mais ABERTO (recalcular um ABERTO prematuramente
        # impediria "Finalizar" normalmente depois, já que essa rota exige
        # status='ABERTO'). O destino nunca precisa disso: ele nasce/permanece ABERTO
        # na transferência, só ganha status quando for finalizado. Falha aqui não deve
        # travar nem reverter a transferência, que já está confirmada - só ignora.
        tipo_confirmado = (movimentacao_ferramenta_state.get("dados_confirmados") or {}).get("tipo")
        if contexto == "detalhe" and tipo_confirmado == "TRANSFERIR":
            try:
                recalcular_status_movimento(movimento_origem_id, user=usuario)
            except Exception as ex:
                print(f"[movimentacao] falha ao recalcular status do movimento {movimento_origem_id}: {ex}")

        render_dropdown_abertos()
        render_dropdown_entrega_abertos()

        if recarregar_entrega_carregada:
            chave_movimento = str(movimento_carregado_id)
            chaves_validas = {str(opcao.key) for opcao in dropdown_entrega_abertos.options}
            if chave_movimento in chaves_validas:
                dropdown_entrega_abertos.value = chave_movimento
                carregar_entrega_value(chave_movimento)
                entrega_qtd_map.update(quantidades_locais_apos_movimentacao)
                render_lista_entrega()
            else:
                limpar_estado_entrega("Movimentação concluída. Atualize a seleção para continuar.")
                render_lista_entrega()
        elif aba_atual.get("key") == "entrega" or contexto == "entrega":
            render_lista_entrega()

        render_lista_ferramentas_coleta()
        if aba_atual.get("key") == "historico" or contexto == "detalhe":
            render_historico(recarregar=True)

        if contexto == "detalhe" and movimento_visual:
            abrir_detalhe_movimento(dict(movimento_visual))

    def definir_envio_movimentacao(enviando: bool):
        with movimentacao_ferramenta_lock:
            if enviando and movimentacao_ferramenta_state.get("enviando"):
                return False
            movimentacao_ferramenta_state["enviando"] = bool(enviando)
        btn_confirmar_movimentacao.disabled = bool(enviando)
        btn_cancelar_movimentacao.disabled = bool(enviando)
        movimentacao_progress.visible = bool(enviando)
        for controle in (
            movimentacao_quantidade,
            movimentacao_tipo,
            movimentacao_novo_responsavel_container,
            movimentacao_destino,
            movimentacao_observacao,
        ):
            controle.disabled = bool(enviando)
        page.update()
        return True

    def fechar_dialogo_movimentacao(e=None):
        with movimentacao_ferramenta_lock:
            if movimentacao_ferramenta_state.get("enviando"):
                return
        dlg_movimentar_ferramenta.open = False
        if movimentacao_ferramenta_state.get("contexto") == "detalhe":
            dlg_det.open = True
        page.update()

    def obter_dados_movimentacao_validos() -> dict | None:
        movimento_id = movimentacao_ferramenta_state.get("movimento_id")
        ferramenta_id = movimentacao_ferramenta_state.get("ferramenta_id")
        saldo_atual = inteiro_nao_negativo(movimentacao_ferramenta_state.get("saldo_atual"))
        quantidade_selecionada = inteiro_nao_negativo(
            movimentacao_ferramenta_state.get("quantidade_selecionada")
        )
        tipo = (movimentacao_tipo.value or "").strip().upper()

        if not movimento_id or not ferramenta_id or saldo_atual <= 0:
            toast("A ferramenta não possui saldo disponível para movimentação.", error=True)
            return
        if tipo not in TIPOS_MOVIMENTACAO_FERRAMENTA:
            toast("Selecione um tipo de movimentação válido.", error=True)
            return

        quantidade_texto = (movimentacao_quantidade.value or "").strip()
        erro_quantidade = erro_limite_quantidade_movimentacao(
            quantidade_texto,
            quantidade_selecionada,
            saldo_atual,
        )
        if erro_quantidade:
            toast(erro_quantidade, error=True)
            return None
        quantidade = int(quantidade_texto)

        novo_responsavel_id, novo_responsavel_nome, erro_responsavel = validar_novo_responsavel_movimentacao(
            tipo,
            movimentacao_novo_responsavel_dropdown.value,
            movimentacao_ferramenta_state.get("responsaveis") or {},
            movimentacao_ferramenta_state.get("responsavel_atual_id"),
            nome_livre=movimentacao_novo_responsavel_nome_livre.value,
        )
        if erro_responsavel:
            toast(erro_responsavel, error=True)
            return

        destino_novo = (movimentacao_destino.value or "").strip() if tipo == "TRANSFERIR" else ""
        if tipo_movimentacao_exige_destino(tipo) and not destino_novo:
            toast("Informe o novo destino/local da ferramenta.", error=True)
            return

        observacao = (movimentacao_observacao.value or "").strip()
        if tipo == "DEVOLVER_ESTOQUE" and not observacao:
            toast("Informe o motivo da devolução parcial ao estoque.", error=True)
            return None
        if tipo_movimentacao_exige_responsavel(tipo) and not observacao:
            toast("Informe o motivo da troca de responsável.", error=True)
            return None

        # Resolvido agora, com o diálogo ainda aberto e movimentacao_ferramenta_state
        # intacto - não depende de nada que sobreviva até a resposta da API chegar.
        mensagem_sucesso = montar_mensagem_sucesso_movimentacao(
            tipo,
            novo_responsavel_id,
            novo_responsavel_nome,
            movimentacao_ferramenta_state.get("responsaveis") or {},
        )

        idempotency_key = movimentacao_ferramenta_state.get("idempotency_key") or str(uuid4())
        movimentacao_ferramenta_state["idempotency_key"] = idempotency_key
        return {
            "movimento_id": int(movimento_id),
            "ferramenta_id": int(ferramenta_id),
            "tipo": tipo,
            "quantidade": quantidade,
            "novo_responsavel_id": novo_responsavel_id,
            "novo_responsavel_nome": novo_responsavel_nome,
            "destino_novo": destino_novo or None,
            "observacao": observacao or None,
            "idempotency_key": idempotency_key,
            "mensagem_sucesso": mensagem_sucesso,
        }

    def executar_movimentacao_ferramenta():
        dados = dict(movimentacao_ferramenta_state.get("dados_confirmados") or {})
        if not dados:
            definir_envio_movimentacao(False)
            return
        contexto = movimentacao_ferramenta_state.get("contexto") or "entrega"
        movimento_visual = movimentacao_ferramenta_state.get("movimento_visual")
        try:
            resultado = movimentar_ferramenta(
                dados["movimento_id"],
                dados["ferramenta_id"],
                dados["tipo"],
                dados["quantidade"],
                novo_responsavel_id=dados["novo_responsavel_id"],
                novo_responsavel_nome=dados["novo_responsavel_nome"],
                destino_novo=dados["destino_novo"],
                observacao=dados["observacao"],
                idempotency_key=dados["idempotency_key"],
                user=usuario,
            )
            if repo.is_offline_queued(resultado):
                toast(MENSAGEM_MOVIMENTACAO_OFFLINE, error=True)
                return

            dlg_movimentar_ferramenta.open = False
            mensagem = dados.get("mensagem_sucesso") or "Movimentação da ferramenta concluída com sucesso."
            if isinstance(resultado, dict) and resultado.get("mensagem"):
                mensagem = str(resultado["mensagem"])
            toast(mensagem)
            try:
                atualizar_telas_apos_movimentacao(resultado, contexto, movimento_visual)
            except Exception as ex:
                if contexto == "detalhe":
                    dlg_det.open = True
                toast(
                    f"Movimentação concluída, mas não foi possível atualizar todas as telas: {ex}",
                    error=True,
                )
        except Exception as ex:
            if erro_conexao_movimentacao(ex):
                toast(MENSAGEM_MOVIMENTACAO_OFFLINE, error=True)
            else:
                toast(f"Não foi possível movimentar a ferramenta: {ex}", error=True)
        finally:
            definir_envio_movimentacao(False)

    btn_cancelar_movimentacao = ft.TextButton(
        "Cancelar",
        icon=ft.Icons.CLOSE,
        on_click=fechar_dialogo_movimentacao,
    )

    resumo_confirmacao_final_movimentacao = ft.Text("", selectable=True)

    def fechar_confirmacao_final_movimentacao(e=None):
        dlg_confirmacao_final_movimentacao.open = False
        page.update()

    def abrir_confirmacao_final_movimentacao(e=None):
        dados = obter_dados_movimentacao_validos()
        if not dados:
            return
        movimentacao_ferramenta_state["dados_confirmados"] = dados
        atualizar_resumo_operacao_movimentacao()
        resumo_confirmacao_final_movimentacao.value = movimentacao_resumo_operacao.value
        dlg_confirmacao_final_movimentacao.open = True
        page.update()

    def confirmar_movimentacao_apos_resumo(e=None):
        if not definir_envio_movimentacao(True):
            return
        dlg_confirmacao_final_movimentacao.open = False
        page.update()
        executar_operacao_ui(executar_movimentacao_ferramenta)

    dlg_confirmacao_final_movimentacao = ft.AlertDialog(
        modal=True,
        title=ft.Text("Confirmar movimentação"),
        content=ft.Column(
            [
                ft.Text("Revise o resumo abaixo antes de concluir:"),
                resumo_confirmacao_final_movimentacao,
            ],
            tight=True,
            spacing=8,
        ),
        actions=[
            ft.TextButton("Cancelar", on_click=fechar_confirmacao_final_movimentacao),
            ft.Button(
                "Confirmar movimentação",
                icon=ft.Icons.CHECK,
                on_click=confirmar_movimentacao_apos_resumo,
            ),
        ],
    )
    if dlg_confirmacao_final_movimentacao not in page.overlay:
        page.overlay.append(dlg_confirmacao_final_movimentacao)

    btn_confirmar_movimentacao = ft.Button(
        "Confirmar movimentação",
        icon=ft.Icons.SWAP_HORIZ,
        on_click=abrir_confirmacao_final_movimentacao,
    )

    # Migrado de AlertDialog para BottomSheet durante a investigação da "caixa
    # cinza" (a causa raiz real acabou sendo um ButtonStyle.overlay_color inválido
    # em estilo_opcao_dropdown_movimentacao - ver commit que remove essa
    # propriedade). Mantido em BottomSheet porque já está funcionando; título e
    # ações, que antes eram propriedades dedicadas do AlertDialog (title=/actions=),
    # viraram parte do próprio content, já que BottomSheet só tem "content".
    dlg_movimentar_ferramenta = ft.BottomSheet(
        dismissible=False,
        scrollable=True,
        content=ft.Container(
            width=520,
            height=560,
            padding=ft.Padding.symmetric(horizontal=20, vertical=16),
            content=ft.Column(
                [
                    ft.Text("Movimentar ferramenta", size=20, weight=ft.FontWeight.W_600),
                    ft.Divider(height=1),
                    movimentacao_ferramenta_nome,
                    movimentacao_ferramenta_resumo,
                    movimentacao_responsavel_atual,
                    movimentacao_quantidade_selecionada,
                    movimentacao_quantidade,
                    movimentacao_tipo,
                    movimentacao_novo_responsavel_container,
                    movimentacao_destino,
                    movimentacao_observacao,
                    movimentacao_resumo_operacao,
                    ft.Row(
                        [
                            btn_cancelar_movimentacao,
                            movimentacao_progress,
                            btn_confirmar_movimentacao,
                        ],
                        alignment=ft.MainAxisAlignment.END,
                        spacing=8,
                    ),
                ],
                spacing=10,
                tight=True,
                scroll=ft.ScrollMode.AUTO,
            ),
        ),
    )
    if dlg_movimentar_ferramenta not in page.overlay:
        page.overlay.append(dlg_movimentar_ferramenta)

    def abrir_dialogo_movimentar_ferramenta(
        movimento_id,
        item: dict,
        *,
        modo: str = "server",
        movimento_visual: dict | None = None,
        contexto: str = "entrega",
    ):
        if modo != "server" or str(movimento_id).startswith("offline"):
            toast(MENSAGEM_MOVIMENTACAO_OFFLINE, error=True)
            return
        if usuario.get("role") not in ("ADMIN", "SUPERVISOR"):
            toast("Você não tem permissão para movimentar ferramentas.", error=True)
            return

        saldo_atual = saldo_atual_item_movimento(item)
        if saldo_atual <= 0:
            toast("A ferramenta não possui saldo disponível para movimentação.", error=True)
            return
        quantidade_selecionada = inteiro_nao_negativo(item.get("quantidade_selecionada"))
        if contexto == "entrega" and quantidade_selecionada <= 0:
            toast("Selecione pelo menos uma unidade desta ferramenta para movimentar.", error=True)
            return
        if contexto != "entrega" and quantidade_selecionada <= 0:
            quantidade_selecionada = saldo_atual

        # Causa raiz da "caixa cinza" do dropdown de responsável: listar_responsaveis_ativos
        # era chamada de forma síncrona/bloqueante aqui dentro do próprio handler de
        # clique, travando o event loop da sessão do Flet durante a requisição de rede
        # (confirmado no código-fonte do pacote: base_control.py chama o handler síncrono
        # direto, sem thread/executor). A busca agora roda em page.run_thread, no mesmo
        # padrão já usado com sucesso em login_worker/do_login.
        with movimentacao_ferramenta_lock:
            if movimentacao_ferramenta_state.get("carregando_responsaveis"):
                toast("Aguarde o carregamento dos responsáveis em andamento.", error=True)
                return
            movimentacao_ferramenta_state["carregando_responsaveis"] = True

        ferramenta_id = int(item.get("ferramenta_id") or 0)
        ferramenta_nome = item.get("ferramenta_nome") or f"Ferramenta #{ferramenta_id}"
        movimento_visual = dict(movimento_visual or {})
        responsavel_atual_id = (
            item.get("responsavel_atual_id")
            or item.get("responsavel_id")
            or item.get("jardineiro_id")
            or movimento_visual.get("jardineiro_id")
            or movimento_visual.get("responsavel_id")
        )
        responsavel_atual_nome = (
            item.get("responsavel_atual_nome")
            or item.get("responsavel_nome")
            or item.get("jardineiro_nome")
            or movimento_visual.get("jardineiro_nome")
            or entrega_movimento_id.get("jardineiro_nome")
            or ""
        )
        destino_atual = (
            item.get("destino_atual")
            or item.get("destino")
            or movimento_visual.get("destino_atual")
            or movimento_visual.get("destino")
            or movimento_visual.get("local_obra")
            or ""
        )

        try:
            responsavel_atual_id = int(responsavel_atual_id or 0) or None
        except (TypeError, ValueError):
            responsavel_atual_id = None

        movimentacao_ferramenta_state.update(
            {
                "movimento_id": int(movimento_id),
                "ferramenta_id": ferramenta_id,
                "ferramenta_nome": ferramenta_nome,
                "saldo_atual": saldo_atual,
                "quantidade_selecionada": quantidade_selecionada,
                "responsavel_atual_id": responsavel_atual_id,
                "responsavel_atual_nome": responsavel_atual_nome,
                "destino_atual": destino_atual,
                "idempotency_key": str(uuid4()),
                "enviando": False,
                "responsaveis": {},
                "contexto": contexto,
                "movimento_visual": movimento_visual or None,
                "dados_confirmados": None,
            }
        )

        qtd_coletada = inteiro_nao_negativo(item.get("qtd_coletada"))
        qtd_entregue = inteiro_nao_negativo(item.get("qtd_entregue"))
        qtd_transferida_entrada = inteiro_nao_negativo(item.get("qtd_transferida_entrada"))
        qtd_transferida_saida = inteiro_nao_negativo(item.get("qtd_transferida_saida"))
        partes_resumo = [f"Saldo atual: {saldo_atual}", f"Entregue inicialmente: {qtd_coletada}"]
        if qtd_transferida_entrada > 0:
            partes_resumo.append(f"Recebido por transferência: {qtd_transferida_entrada}")
        if qtd_entregue > 0:
            partes_resumo.append(f"Devolvido: {qtd_entregue}")
        if qtd_transferida_saida > 0:
            partes_resumo.append(f"Transferido: {qtd_transferida_saida}")

        movimentacao_ferramenta_nome.value = ferramenta_nome
        movimentacao_ferramenta_resumo.value = " • ".join(partes_resumo)
        movimentacao_responsavel_atual.value = (
            f"Responsável atual: {responsavel_atual_nome or '-'}"
            + (f" • Destino atual: {destino_atual}" if destino_atual else "")
        )
        movimentacao_quantidade_selecionada.value = (
            f"Quantidade selecionada: {quantidade_selecionada}"
        )
        movimentacao_quantidade.value = str(quantidade_selecionada)
        movimentacao_tipo.value = "TRANSFERIR"
        movimentacao_tipo.options = [
            ft.dropdown.Option(chave, texto, style=estilo_opcao_dropdown_movimentacao())
            for chave, texto in MOVIMENTACAO_TIPO_OPTIONS
        ]
        movimentacao_destino.value = ""
        movimentacao_observacao.value = ""
        movimentacao_novo_responsavel_nome_livre.value = ""
        aplicar_estilo_dropdown_movimentacao(movimentacao_tipo)
        atualizar_campos_dialogo_movimentacao()
        definir_envio_movimentacao(False)

        # Estado de carregamento do dropdown de responsável - precisa vir DEPOIS de
        # atualizar_campos_dialogo_movimentacao()/definir_envio_movimentacao(False)
        # acima, senão eles sobrescrevem esses valores.
        movimentacao_novo_responsavel_dropdown.options = []
        movimentacao_novo_responsavel_dropdown.value = None
        movimentacao_novo_responsavel_mensagem.value = "Carregando responsáveis..."
        movimentacao_novo_responsavel_mensagem.visible = True
        movimentacao_novo_responsavel_container.disabled = True
        btn_confirmar_movimentacao.disabled = True
        movimentacao_progress.visible = True

        if contexto == "detalhe":
            dlg_det.open = False
        dlg_movimentar_ferramenta.open = True
        page.update()

        def carregar_responsaveis_em_thread():
            try:
                try:
                    responsaveis = normalizar_lista_responsaveis(
                        listar_responsaveis_ativos(user=usuario)
                    )
                except Exception as ex:
                    dlg_movimentar_ferramenta.open = False
                    movimentacao_progress.visible = False
                    page.update()
                    if erro_conexao_movimentacao(ex):
                        toast(MENSAGEM_MOVIMENTACAO_OFFLINE, error=True)
                    else:
                        toast(
                            f"Não foi possível carregar os responsáveis ativos: {ex}",
                            error=True,
                        )
                    return

                mapa_responsaveis = {
                    int(responsavel["id"]): responsavel for responsavel in responsaveis
                }
                movimentacao_ferramenta_state["responsaveis"] = mapa_responsaveis
                opcoes_novo_responsavel = construir_options_novo_responsavel(
                    responsaveis, responsavel_atual_id
                )
                movimentacao_novo_responsavel_dropdown.options = opcoes_novo_responsavel
                movimentacao_novo_responsavel_dropdown.value = (
                    opcoes_novo_responsavel[0].key if opcoes_novo_responsavel else None
                )
                movimentacao_novo_responsavel_mensagem.value = MOVIMENTACAO_SEM_RESPONSAVEIS_MSG
                movimentacao_novo_responsavel_container.disabled = False
                movimentacao_novo_responsavel_dropdown.disabled = False
                btn_confirmar_movimentacao.disabled = False
                movimentacao_progress.visible = False
                atualizar_campos_dialogo_movimentacao()
                page.update()
            finally:
                with movimentacao_ferramenta_lock:
                    movimentacao_ferramenta_state["carregando_responsaveis"] = False

        page.run_thread(carregar_responsaveis_em_thread)

    def limpar_estado_entrega(status_msg: str = ""):
        entrega_movimento_id.clear()
        entrega_movimento_id.update({"id": None, "modo": None})
        entrega_qtd_map.clear()
        dropdown_entrega_abertos.value = None
        btn_salvar_entrega.disabled = True
        btn_finalizar.disabled = True
        btn_reabrir_entrega.disabled = True
        obs_entrega.value = ""
        entrega_status.value = status_msg

    def render_lista_entrega():
        entrega_list.controls.clear()

        mid = entrega_movimento_id["id"]
        if not mid:
            entrega_list.controls.append(
                ft.Container(content=ft.Text("Selecione uma entrega aberta para registrar a coleta."), padding=12)
            )
            page.update()
            return

        if entrega_movimento_id.get("modo") == "offline_local":
            movimento = obter_movimento_offline_local(str(mid))
            if not movimento:
                entrega_list.controls.append(
                    ft.Container(
                        content=ft.Text("Esse registro offline não foi encontrado. Tente sincronizar ou recriar a entrega."),
                        padding=12,
                    )
                )
                page.update()
                return
            itens = listar_itens_offline_para_exibicao(movimento)
        else:
            try:
                itens = listar_itens_coletados_cached(int(mid))
            except Exception as ex:
                entrega_list.controls.append(
                    ft.Container(
                        content=ft.Text(f"Sem internet e sem cache local para essa entrega: {ex}"),
                        padding=12,
                    )
                )
                page.update()
                return

        if not itens:
            entrega_list.controls.append(
                ft.Container(
                    content=ft.Text("Essa entrega não tem itens registrado. Volte na entrega e marque quantidades."),
                    padding=12,
                )
            )
            page.update()
            return

        for it in itens:
            fid = int(it["ferramenta_id"])
            nome = it["ferramenta_nome"]
            cat = it.get("ferramenta_categoria") or "Sem categoria"
            qtd_coletada = inteiro_nao_negativo(it.get("qtd_coletada"))
            qtd_transferida_entrada = inteiro_nao_negativo(it.get("qtd_transferida_entrada"))
            qtd_transferida_saida = inteiro_nao_negativo(it.get("qtd_transferida_saida"))
            maximo_devolucao = max(
                0,
                qtd_coletada + qtd_transferida_entrada - qtd_transferida_saida,
            )
            qtd_entregue_servidor = inteiro_nao_negativo(it.get("qtd_entregue"))
            saldo_servidor = saldo_atual_item_movimento(it)
            maximo_selecao = min(maximo_devolucao, saldo_servidor)
            qtd_entregue_atual = limitar_quantidade_selecionada(
                entrega_qtd_map.get(fid, qtd_entregue_servidor),
                maximo_selecao,
            )
            entrega_qtd_map[fid] = qtd_entregue_atual
            saldo_visual = saldo_servidor

            qtd_txt = ft.Text(str(qtd_entregue_atual), width=30, text_align=ft.TextAlign.CENTER)
            saldo_txt = ft.Text(f"Saldo: {saldo_visual}", size=11, color=ft.Colors.WHITE)
            botao_movimentacao_ref = {"controle": None}
            botoes_quantidade_ref = {"mais": None, "menos": None}

            def make_plus(
                fid_local: int,
                maximo: int,
                saldo_servidor_local: int,
                txt: ft.Text,
                saldo_controle: ft.Text,
                botao_ref: dict,
                botoes_ref: dict,
            ):
                def _plus(e):
                    atual = int(entrega_qtd_map.get(fid_local, 0))
                    novo = limitar_quantidade_selecionada(atual + 1, maximo)
                    entrega_qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    saldo_controle.value = f"Saldo: {saldo_servidor_local}"
                    botao = botao_ref.get("controle")
                    if botao is not None:
                        botao.disabled = not botao_movimentacao_item_habilitado(
                            novo,
                            saldo_servidor_local,
                            usuario_autorizado=True,
                        )
                    if botoes_ref.get("mais") is not None:
                        botoes_ref["mais"].disabled = novo >= maximo
                    if botoes_ref.get("menos") is not None:
                        botoes_ref["menos"].disabled = novo <= 0
                    page.update()
                return _plus

            def make_minus(
                fid_local: int,
                saldo_servidor_local: int,
                txt: ft.Text,
                saldo_controle: ft.Text,
                botao_ref: dict,
                botoes_ref: dict,
                maximo: int,
            ):
                def _minus(e):
                    atual = int(entrega_qtd_map.get(fid_local, 0))
                    novo = max(0, atual - 1)
                    entrega_qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    saldo_controle.value = f"Saldo: {saldo_servidor_local}"
                    botao = botao_ref.get("controle")
                    if botao is not None:
                        botao.disabled = not botao_movimentacao_item_habilitado(
                            novo,
                            saldo_servidor_local,
                            usuario_autorizado=True,
                        )
                    if botoes_ref.get("mais") is not None:
                        botoes_ref["mais"].disabled = novo >= maximo
                    if botoes_ref.get("menos") is not None:
                        botoes_ref["menos"].disabled = novo <= 0
                    page.update()
                return _minus

            indicador = ft.Container(
                content=saldo_txt,
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=ft.Colors.GREEN_700 if saldo_servidor > 0 else ft.Colors.GREY_600,
                border_radius=999,
            )

            detalhes_quantidades = [
                f"Entrega inicial: {qtd_coletada}",
                f"Devolvido: {qtd_entregue_servidor}",
            ]
            if qtd_transferida_entrada > 0:
                detalhes_quantidades.append(
                    f"Recebido por transferência: {qtd_transferida_entrada}"
                )
            if qtd_transferida_saida > 0:
                detalhes_quantidades.append(f"Transferido: {qtd_transferida_saida}")

            item_movimentacao = dict(it)
            item_movimentacao["saldo_atual"] = saldo_servidor

            def make_movimentar(item_local: dict):
                def _movimentar(e):
                    modo_atual = entrega_movimento_id.get("modo") or "server"
                    if modo_atual != "server":
                        toast(MENSAGEM_MOVIMENTACAO_OFFLINE, error=True)
                        return
                    movimento_visual = {
                        "id": entrega_movimento_id.get("id"),
                        "jardineiro_id": entrega_movimento_id.get("jardineiro_id"),
                        "jardineiro_nome": entrega_movimento_id.get("jardineiro_nome"),
                        "destino": entrega_movimento_id.get("destino"),
                    }
                    item_modal = dict(item_local)
                    item_modal["quantidade_selecionada"] = inteiro_nao_negativo(
                        entrega_qtd_map.get(int(item_local.get("ferramenta_id") or 0))
                    )
                    abrir_dialogo_movimentar_ferramenta(
                        entrega_movimento_id.get("id"),
                        item_modal,
                        modo=modo_atual,
                        movimento_visual=movimento_visual,
                        contexto="entrega",
                    )
                return _movimentar

            btn_movimentar_item = None
            if usuario.get("role") in ("ADMIN", "SUPERVISOR"):
                btn_movimentar_item = ft.IconButton(
                    icon=ft.Icons.SWAP_HORIZ,
                    tooltip="Movimentar ferramenta",
                    on_click=make_movimentar(item_movimentacao),
                    disabled=not botao_movimentacao_item_habilitado(
                        qtd_entregue_atual,
                        saldo_servidor,
                        usuario_autorizado=True,
                    ),
                )
                botao_movimentacao_ref["controle"] = btn_movimentar_item

            btn_menos_quantidade = ft.IconButton(
                icon=ft.Icons.REMOVE,
                disabled=qtd_entregue_atual <= 0,
                on_click=make_minus(
                    fid,
                    saldo_servidor,
                    qtd_txt,
                    saldo_txt,
                    botao_movimentacao_ref,
                    botoes_quantidade_ref,
                    maximo_selecao,
                ),
            )
            btn_mais_quantidade = ft.IconButton(
                icon=ft.Icons.ADD,
                disabled=maximo_selecao <= 0 or qtd_entregue_atual >= maximo_selecao,
                on_click=make_plus(
                    fid,
                    maximo_selecao,
                    saldo_servidor,
                    qtd_txt,
                    saldo_txt,
                    botao_movimentacao_ref,
                    botoes_quantidade_ref,
                ),
            )
            botoes_quantidade_ref["menos"] = btn_menos_quantidade
            botoes_quantidade_ref["mais"] = btn_mais_quantidade

            card = ft.Container(
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Column(
                                    [
                                        ft.Text(nome, weight="bold"),
                                        ft.Text(cat, size=12, color=ft.Colors.GREY_600),
                                        ft.Text(
                                            " • ".join(detalhes_quantidades),
                                            size=11,
                                            color=ft.Colors.GREY_600,
                                        ),
                                    ],
                                    expand=True,
                                    spacing=2,
                                ),
                                indicador,
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row(
                            [
                                *([btn_movimentar_item] if btn_movimentar_item else []),
                                btn_menos_quantidade,
                                qtd_txt,
                                btn_mais_quantidade,
                            ],
                            alignment=ft.MainAxisAlignment.END,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    ],
                    spacing=8,
                ),
                padding=12,
                border=ft.Border.all(1, ft.Colors.GREY_200),
                border_radius=12,
            )
            entrega_list.controls.append(card)

        page.update()

    def limpar_telas_fluxo_completo(mensagem_entrega: str = ""):
        coleta_movimento_id["id"] = None
        coleta_movimento_id["modo"] = None
        qtd_map.clear()
        entrega_itens_transferidos.clear()
        jardineiro_nome.value = ""
        status_coleta.value = ""
        btn_encerrar.disabled = True
        dropdown_abertos.value = None
        dropdown_abertos.options = []
        busca_coleta.value = ""
        busca_coleta_state["texto_aplicado"] = ""

        entrega_movimento_id.clear()
        entrega_movimento_id.update({"id": None, "modo": None})
        entrega_qtd_map.clear()
        entrega_status.value = mensagem_entrega or ""
        obs_entrega.value = ""
        btn_salvar_entrega.disabled = True
        btn_finalizar.disabled = True
        btn_reabrir_entrega.disabled = True
        resetar_dropdown_entrega_visual()

        render_lista_ferramentas_coleta()
        render_lista_entrega()

    def carregar_entrega_value(value: str | None):
        if not value:
            entrega_movimento_id.clear()
            entrega_movimento_id.update({"id": None, "modo": None})
            entrega_qtd_map.clear()
            entrega_status.value = ""
            obs_entrega.value = ""
            btn_salvar_entrega.disabled = True
            btn_finalizar.disabled = True
            btn_reabrir_entrega.disabled = True
            render_lista_entrega()
            page.update()
            return

        if str(value).startswith("offline::"):
            local_id = str(value).split("::", 1)[1]
            movimento = obter_movimento_offline_local(local_id)
            motivo_oculto = motivo_movimento_offline_oculto_para_coleta(movimento)
            if motivo_oculto:
                log_col_dropdown(
                    f"carregar bloqueado origem=offline local_id={local_id} "
                    f"motivo={motivo_oculto}"
                )
                toast("Entrega offline não encontrada ou já finalizada.", error=True)
                limpar_estado_entrega()
                render_dropdown_entrega_abertos()
                render_lista_entrega()
                page.update()
                return

            entrega_movimento_id.clear()
            entrega_movimento_id.update(
                {
                    "id": local_id,
                    "modo": "offline_local",
                    "jardineiro_nome": movimento.get("jardineiro_nome") or "",
                    "destino": movimento.get("destino") or movimento.get("local_obra") or "",
                }
            )
            entrega_status.value = (
                f"Coleta offline para {movimento.get('jardineiro_nome') or '-'} "
                f"(Entrega: {fmt_dt_br(movimento.get('dt_coleta_local')) or '-'})"
            )

            entrega_qtd_map.clear()
            for fid, qtd in normalizar_mapa_int(movimento.get("entregas")).items():
                entrega_qtd_map[int(fid)] = int(qtd)

            btn_salvar_entrega.disabled = False
            btn_finalizar.disabled = False
            btn_reabrir_entrega.disabled = True
            render_lista_entrega()
            page.update()
            return

        mid = int(value)
        if movimento_finalizado_localmente(mid):
            log_col_dropdown(f"carregar bloqueado origem=backend mid={mid} motivo=finalizado_localmente")
            toast("Esse movimento já foi finalizado. A lista foi atualizada.", error=True)
            limpar_estado_entrega()
            render_dropdown_entrega_abertos()
            render_lista_entrega()
            page.update()
            return
        try:
            mv = carregar_movimento_aberto_cached(mid)
        except Exception as ex:
            toast(f"Entrega não encontrada no servidor e sem cache local: {ex}", error=True)
            dropdown_entrega_abertos.value = None
            carregar_entrega_value(None)
            return

        if not mv:
            toast("Entrega não encontrada ou não está aberta.", error=True)
            dropdown_entrega_abertos.value = None
            carregar_entrega_value(None)
            return

        entrega_movimento_id.clear()
        entrega_movimento_id.update(
            {
                "id": mid,
                "modo": "server",
                "jardineiro_id": mv.get("jardineiro_id") or mv.get("responsavel_id"),
                "jardineiro_nome": mv.get("jardineiro_nome") or "",
                "destino": mv.get("destino") or mv.get("local_obra") or "",
            }
        )
        entrega_status.value = f"Coleta para #{mid} - {mv['jardineiro_nome']} (Entrega: {fmt_dt_br(mv.get('dt_coleta'))})"

        entrega_qtd_map.clear()
        try:
            itens = listar_itens_coletados_cached(mid)
        except Exception as ex:
            toast(f"Sem internet e sem cache dos itens dessa entrega: {ex}", error=True)
            itens = []
        for it in itens:
            entrega_qtd_map[it["ferramenta_id"]] = int(it["qtd_entregue"] or 0)

        btn_salvar_entrega.disabled = False
        btn_finalizar.disabled = False
        btn_reabrir_entrega.disabled = False
        render_lista_entrega()
        page.update()

    def criar_dropdown_entrega_abertos_control():
        ctrl = ft.Dropdown(label="Selecionar Entrega aberta", expand=True)
        try:
            themed_input_style(ctrl)
        except Exception:
            pass
        return ctrl

    dropdown_entrega_abertos = criar_dropdown_entrega_abertos_control()
    btn_carregar_entrega = ft.Button("Carregar", icon=ft.Icons.DOWNLOAD)
    linha_dropdown_entrega = ft.Row([dropdown_entrega_abertos, btn_carregar_entrega])
    dropdown_entrega_visual_state = {"versao": 0}

    def resetar_dropdown_entrega_visual():
        nonlocal dropdown_entrega_abertos
        dropdown_entrega_visual_state["versao"] += 1
        novo_dropdown = criar_dropdown_entrega_abertos_control()
        novo_dropdown.key = f"dropdown_entrega_abertos_vazio_{dropdown_entrega_visual_state['versao']}"
        novo_dropdown.value = None
        novo_dropdown.options = []
        dropdown_entrega_abertos = novo_dropdown
        linha_dropdown_entrega.controls[0] = dropdown_entrega_abertos

    def on_btn_carregar_entrega(e):
        carregar_entrega_value(dropdown_entrega_abertos.value)

    btn_carregar_entrega.on_click = lambda e: executar_operacao_ui(on_btn_carregar_entrega, e)

    def executar_reabertura_entrega(e=None):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma coleta carregada para reabrir.", error=True)
                return
            if entrega_movimento_id.get("modo") != "server":
                toast("Sincronize essa entrega antes de reabrir.", error=True)
                return

            res = reabrir_entrega(int(mid), usuario)
            if repo.is_offline_queued(res):
                toast("Sem conexão para reabrir agora. Tente novamente com internet.", error=True)
                return

            marcar_movimento_liberado_para_coleta(int(mid), False)
            marcar_movimento_criado_por_transferencia(int(mid), False)
            marcar_movimento_reaberto_entrega(int(mid), True)
            marcar_movimento_alterado_pos_reabertura(int(mid), False)
            limpar_cache_movimento_finalizado(int(mid), finalizado=False)
            marcar_jardineiro_finalizado_localmente(res.get("jardineiro_nome"), False)
            movimentos_cache = cache_get("movimentos_abertos", [])
            if isinstance(movimentos_cache, list):
                movimentos_cache = [
                    mv for mv in movimentos_cache
                    if int(mv.get("id") or 0) != int(mid)
                ]
                movimentos_cache.insert(
                    0,
                    {
                        "id": int(mid),
                        "jardineiro_nome": res.get("jardineiro_nome") or "-",
                        "dt_coleta": res.get("dt_coleta"),
                        "supervisor_nome": res.get("supervisor_nome") or usuario["username"],
                    },
                )
                cache_set("movimentos_abertos", movimentos_cache)

            entrega_movimento_id["id"] = None
            entrega_movimento_id["modo"] = None
            entrega_qtd_map.clear()
            dropdown_entrega_abertos.value = None
            btn_salvar_entrega.disabled = True
            btn_finalizar.disabled = True
            btn_reabrir_entrega.disabled = True
            obs_entrega.value = ""
            entrega_status.value = "Entrega reaberta. Abra Entr. para editar o pedido."

            render_dropdown_abertos()
            if any(str(opt.key) == str(mid) for opt in dropdown_abertos.options):
                dropdown_abertos.value = str(mid)
            render_dropdown_entrega_abertos()
            render_lista_entrega()
            render_lista_ferramentas_coleta()
            toast("Entrega reaberta. O pedido voltou para Entr.")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    def fechar_confirmar_reabertura(e=None):
        dlg_confirmar_reabertura.open = False
        page.update()

    def confirmar_reabertura_entrega(e=None):
        fechar_confirmar_reabertura()
        executar_reabertura_entrega()

    dlg_confirmar_reabertura = ft.AlertDialog(
        modal=True,
        title=ft.Text("Confirmar reabertura"),
        content=ft.Text("Tem certeza que deseja reabrir esta entrega?"),
        actions=[
            ft.TextButton("Não", on_click=fechar_confirmar_reabertura),
            ft.Button("Sim, reabrir", icon=ft.Icons.UNDO, on_click=confirmar_reabertura_entrega),
        ],
    )
    if dlg_confirmar_reabertura not in page.overlay:
        page.overlay.append(dlg_confirmar_reabertura)

    def on_reabrir_entrega(e):
        mid = entrega_movimento_id["id"]
        if not mid:
            toast("Nenhuma coleta carregada para reabrir.", error=True)
            return
        if entrega_movimento_id.get("modo") != "server":
            toast("Sincronize essa entrega antes de reabrir.", error=True)
            return
        dlg_confirmar_reabertura.open = True
        page.update()

    btn_reabrir_entrega.on_click = on_reabrir_entrega

    def render_dropdown_entrega_abertos():
        try:
            abertos = listar_movimentos_abertos_cached()
        except Exception as ex:
            log_col_dropdown(f"backend erro ao listar abertos: {ex}")
            abertos = []

        try:
            offline_raw = listar_movimentos_offline_local(include_finalizados=False)
        except Exception as ex:
            log_col_dropdown(f"offline erro ao listar fila local: {ex}")
            offline_raw = []
        abertos_para_assinatura = list(abertos or [])
        offline_raw_para_assinatura = list(offline_raw or [])

        offline_abertos = []
        offline_descartados = []
        for mv in offline_raw:
            motivo_oculto = motivo_movimento_offline_oculto_para_coleta(mv)
            if motivo_oculto:
                offline_descartados.append((mv, motivo_oculto))
                continue
            offline_abertos.append(mv)

        finalizacoes_pendentes = movimento_ids_finalizacao_pendente()
        offline_server_ids = set()
        for mv in offline_abertos:
            try:
                server_mid = int(mv.get("server_movimento_id") or 0)
            except Exception:
                server_mid = 0
            if server_mid > 0:
                offline_server_ids.add(server_mid)

        log_col_dropdown(
            "render inicio "
            f"backend_pos_cache={len(abertos)} offline_raw={len(offline_raw)} "
            f"offline_visivel={len(offline_abertos)} "
            f"finalizacoes_pendentes={sorted(finalizacoes_pendentes)} "
            f"offline_server_ids={sorted(offline_server_ids)} "
            f"value_atual={dropdown_entrega_abertos.value!r}"
        )

        abertos_filtrados = []
        backend_descartados = []
        for mv in abertos:
            try:
                mid_mv = int(mv.get("id") or 0)
            except Exception:
                backend_descartados.append((0, mv, "id_invalido"))
                continue

            motivo_oculto = ""
            if mid_mv <= 0:
                motivo_oculto = "id_vazio"
            elif mid_mv in finalizacoes_pendentes:
                motivo_oculto = "finalizacao_pendente"
            elif mid_mv in offline_server_ids:
                motivo_oculto = "duplicado_na_fila_offline"
            elif movimento_finalizado_localmente(mid_mv):
                motivo_oculto = "finalizado_localmente"
            elif not movimento_liberado_para_coleta(mid_mv):
                motivo_oculto = "nao_liberado_para_coleta"

            if motivo_oculto:
                backend_descartados.append((mid_mv, mv, motivo_oculto))
                continue

            abertos_filtrados.append(mv)
        abertos = abertos_filtrados

        for mid_mv, mv, motivo in backend_descartados:
            log_col_dropdown(
                f"backend filtrado id={mid_mv} jardineiro={mv.get('jardineiro_nome') or '-'} "
                f"motivo={motivo}"
            )
        for mv in abertos:
            log_col_dropdown(
                f"backend opcao id={mv.get('id')} jardineiro={mv.get('jardineiro_nome') or '-'} "
                f"liberado={movimento_liberado_para_coleta(int(mv.get('id') or 0))}"
            )

        for mv, motivo in offline_descartados:
            log_col_dropdown(
                f"offline filtrado local_id={movimento_offline_local_id(mv)} "
                f"server_id={mv.get('server_movimento_id') or '-'} "
                f"jardineiro={mv.get('jardineiro_nome') or '-'} "
                f"finalize_after_sync={bool(mv.get('finalize_after_sync'))} "
                f"motivo={motivo}"
            )
        for mv in offline_abertos:
            log_col_dropdown(
                f"offline opcao local_id={movimento_offline_local_id(mv)} "
                f"server_id={mv.get('server_movimento_id') or '-'} "
                f"jardineiro={mv.get('jardineiro_nome') or '-'}"
            )

        opcoes = [
            ft.dropdown.Option(
                key=str(mv["id"]),
                text=f"{mv.get('jardineiro_nome','-')} — {fmt_dt_br(mv.get('dt_coleta'))} — {mv.get('supervisor_nome') or ''}",
            )
            for mv in abertos
        ]
        opcoes.extend(
            [
                ft.dropdown.Option(
                    key=f"offline::{movimento_offline_local_id(mv)}",
                    text=(
                        f"{mv.get('jardineiro_nome','-')} — "
                        f"{fmt_dt_br(mv.get('dt_coleta_local')) or '-'} — OFFLINE"
                    ),
                )
                for mv in offline_abertos
            ]
        )
        registrar_assinatura_auto_refresh(
            "entrega_movimentos_abertos",
            {
                "backend": abertos_para_assinatura,
                "offline": offline_raw_para_assinatura,
                "finalizacoes_pendentes": sorted(finalizacoes_pendentes),
            },
        )
        log_col_dropdown(
            f"opcoes_finais qtd={len(opcoes)} "
            f"opcoes={[f'{opt.key}:{opt.text}' for opt in opcoes]}"
        )
        if not opcoes:
            log_col_dropdown("value limpo motivo=sem_opcoes")
            resetar_dropdown_entrega_visual()
            carregar_entrega_value(None)
            page.update()
            return

        valor_atual = dropdown_entrega_abertos.value
        dropdown_entrega_abertos.options = opcoes

        valid_keys = {opt.key for opt in opcoes}
        if valor_atual is not None and valor_atual in valid_keys:
            dropdown_entrega_abertos.value = valor_atual
        elif valor_atual is not None:
            log_col_dropdown(
                f"value removido value={valor_atual!r} motivo=fora_das_opcoes"
            )
            dropdown_entrega_abertos.value = None
            carregar_entrega_value(None)
        page.update()

    def on_salvar_entrega(e):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma entrega carregada.", error=True)
                return False

            entregas_atuais = normalizar_mapa_int(entrega_qtd_map)
            if entrega_movimento_id.get("modo") == "offline_local":
                movimento = obter_movimento_offline_local(str(mid))
                if not movimento:
                    toast("Entrega offline não encontrada.", error=True)
                    return False
                movimento["entregas"] = entregas_atuais
                salvar_movimento_offline_local(movimento)
                entrega_status.value = "Coleta salva offline. Sincronize para enviar ao servidor."
                render_lista_entrega()
                avisar_offline_profissional()
                page.update()
                return True

            res = salvar_entregas_do_movimento(mid, entregas_atuais)
            if repo.is_offline_queued(res):
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and item.get("url") == f"{repo.API_BASE_URL}/movimentos/{int(mid)}/entregas"
                    )
                )
                enfileirar_operacao_offline(
                    {
                        "kind": "movimento_save_entregas",
                        "movimento_id": int(mid),
                        "entregas": entregas_atuais,
                    },
                    replace_predicate=lambda item: (
                        item_kind(item) == "movimento_save_entregas"
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                cache_snapshot_entrega_atual(int(mid), entregas_atuais)
                avisar_offline_profissional()
                return False
            cache_snapshot_entrega_atual(int(mid), entregas_atuais)
            toast("Coleta salva!")
            return True
        except Exception as ex:
            toast(str(ex), error=True)
            return False

    btn_salvar_entrega.on_click = lambda e: executar_operacao_ui(on_salvar_entrega, e)

    def _legacy_on_finalizar_entrega_obsoleto(e):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma coleta carregada.", error=True)
                return

            entregas_atuais = normalizar_mapa_int(entrega_qtd_map)
            if entrega_movimento_id.get("modo") == "offline_local":
                movimento = obter_movimento_offline_local(str(mid))
                if not movimento:
                    toast("Entrega offline não encontrada.", error=True)
                    return

                movimento["entregas"] = entregas_atuais
                movimento["observacao"] = obs_entrega.value
                movimento["finalize_after_sync"] = True
                movimento["dt_entrega_local"] = agora_local_iso()
                marcar_jardineiro_finalizado_localmente(
                    movimento.get("jardineiro_nome"),
                    True,
                    movimento["dt_entrega_local"],
                )
                salvar_movimento_offline_local(movimento)
                limpar_cache_movimento_finalizado(mid)
                limpar_telas_fluxo_completo("Finalização salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()

                limpar_estado_entrega("Finalização salva offline. Sincronize para concluir no servidor.")
                render_dropdown_entrega_abertos()
                render_lista_entrega()
                render_historico()
                avisar_offline_profissional()
                page.update()
                return

            op_finalizar_offline = {
                "kind": "movimento_save_and_finalize",
                "movimento_id": int(mid),
                "entregas": entregas_atuais,
                "observacao": obs_entrega.value,
                "dt_entrega_local": agora_local_iso(),
            }

            res1 = salvar_entregas_do_movimento(mid, entregas_atuais)
            if repo.is_offline_queued(res1):
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and item.get("url") in {
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/entregas",
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/finalizar",
                        }
                    )
                )
                enfileirar_operacao_offline(
                    op_finalizar_offline,
                    replace_predicate=lambda item: (
                        item_kind(item) in {"movimento_save_entregas", "movimento_save_and_finalize"}
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                marcar_movimento_liberado_para_coleta(int(mid), False)
                marcar_movimento_criado_por_transferencia(int(mid), False)
                entrega_movimento_id["id"] = None
                entrega_qtd_map.clear()
                dropdown_entrega_abertos.value = None
                btn_salvar_entrega.disabled = True
                btn_finalizar.disabled = True
                obs_entrega.value = ""
                entrega_status.value = "Finalização salva offline. Sincronize para concluir no servidor."
                render_dropdown_entrega_abertos()
                render_lista_entrega()
                avisar_offline_profissional()
                page.update()
                return

            faltando_previsto = []
            for it in listar_itens_coletados(mid):
                qc = int(it.get("qtd_coletada") or 0)
                qe = int(entrega_qtd_map.get(it["ferramenta_id"], int(it.get("qtd_entregue") or 0)))
                if qe < qc:
                    faltando_previsto.append(it)

            justificativa_falta = None
            if faltando_previsto:
                justificativa_falta = (obs_entrega.value or "").strip()
                if not justificativa_falta:
                    toast("Quando houver item faltando, a justificativa é obrigatória.", error=True)
                    return

            res2 = finalizar_movimento(
                mid,
                observacao=obs_entrega.value,
                justificativa_falta=justificativa_falta,
            )
            if repo.is_offline_queued(res2):
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and item.get("url") in {
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/entregas",
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/finalizar",
                        }
                    )
                )
                enfileirar_operacao_offline(
                    op_finalizar_offline,
                    replace_predicate=lambda item: (
                        item_kind(item) in {"movimento_save_entregas", "movimento_save_and_finalize"}
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                entrega_movimento_id["id"] = None
                entrega_qtd_map.clear()
                dropdown_entrega_abertos.value = None
                btn_salvar_entrega.disabled = True
                btn_finalizar.disabled = True
                obs_entrega.value = ""
                entrega_status.value = "Finalização salva offline. Sincronize para concluir no servidor."
                render_dropdown_entrega_abertos()
                render_lista_entrega()
                marcar_movimento_liberado_para_coleta(int(mid), False)
                marcar_movimento_criado_por_transferencia(int(mid), False)
                avisar_offline_profissional()
                page.update()
                return

            status, faltando = res2

            if status == "OK":
                toast("Finalizado: Tudo devolvido ✅")
                entrega_status.value = f"Finalizado: OK (#{mid})"
            else:
                nomes = ", ".join(
                    [f"{it['ferramenta_nome']} ({it['qtd_coletada'] - it['qtd_entregue']})" for it in faltando]
                )
                toast("Finalizado: PENDENTE ⚠️", error=True)
                entrega_status.value = f"Finalizado: PENDENTE (faltando: {nomes})"

            entrega_movimento_id["id"] = None
            entrega_qtd_map.clear()
            dropdown_entrega_abertos.value = None
            btn_salvar_entrega.disabled = True
            btn_finalizar.disabled = True
            obs_entrega.value = ""

            render_dropdown_entrega_abertos()
            render_lista_entrega()
            render_historico()
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    def on_finalizar_entrega(e):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma coleta carregada.", error=True)
                return

            entregas_atuais = normalizar_mapa_int(entrega_qtd_map)
            if entrega_movimento_id.get("modo") == "offline_local":
                movimento = obter_movimento_offline_local(str(mid))
                if not movimento:
                    toast("Entrega offline não encontrada.", error=True)
                    return

                faltando_previsto = []
                for fid, qtd_coletada in normalizar_mapa_int(movimento.get("itens")).items():
                    qc = int(qtd_coletada or 0)
                    qe = int(entregas_atuais.get(int(fid), 0))
                    if qc > 0 and qe < qc:
                        faltando_previsto.append({"ferramenta_id": int(fid), "qtd_coletada": qc, "qtd_entregue": qe})

                justificativa_falta = None
                if faltando_previsto:
                    justificativa_falta = (obs_entrega.value or "").strip()
                    if not justificativa_falta:
                        toast("Quando houver item faltando, a justificativa é obrigatória.", error=True)
                        return

                movimento["entregas"] = entregas_atuais
                movimento["observacao"] = obs_entrega.value
                movimento["justificativa_falta"] = justificativa_falta
                movimento["finalize_after_sync"] = True
                movimento["dt_entrega_local"] = agora_local_iso()
                marcar_jardineiro_finalizado_localmente(
                    movimento.get("jardineiro_nome"),
                    True,
                    movimento["dt_entrega_local"],
                )
                salvar_movimento_offline_local(movimento)
                limpar_cache_movimento_finalizado(mid)
                limpar_telas_fluxo_completo("Finalização salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()

                limpar_estado_entrega("Finalização salva offline. Sincronize para concluir no servidor.")
                render_dropdown_entrega_abertos()
                render_lista_entrega()
                render_historico()
                avisar_offline_profissional()
                page.update()
                return

            faltando_previsto = []
            try:
                itens_coletados = listar_itens_coletados_cached(int(mid))
            except Exception as ex:
                toast(f"Não foi possível conferir itens faltantes: {ex}", error=True)
                return

            for it in itens_coletados:
                maximo_devolucao = max(
                    0,
                    inteiro_nao_negativo(it.get("qtd_coletada"))
                    + inteiro_nao_negativo(it.get("qtd_transferida_entrada"))
                    - inteiro_nao_negativo(it.get("qtd_transferida_saida")),
                )
                qe = int(entregas_atuais.get(it["ferramenta_id"], int(it.get("qtd_entregue") or 0)))
                if qe < maximo_devolucao:
                    faltando_previsto.append(it)

            justificativa_falta = None
            if faltando_previsto:
                justificativa_falta = (obs_entrega.value or "").strip()
                if not justificativa_falta:
                    toast("Quando houver item faltando, a justificativa é obrigatória.", error=True)
                    return

            op_finalizar_offline = {
                "kind": "movimento_save_and_finalize",
                "movimento_id": int(mid),
                "entregas": entregas_atuais,
                "observacao": obs_entrega.value,
                "justificativa_falta": justificativa_falta,
                "dt_entrega_local": agora_local_iso(),
            }

            res1 = salvar_entregas_do_movimento(mid, entregas_atuais)
            if repo.is_offline_queued(res1):
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and item.get("url") in {
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/entregas",
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/finalizar",
                        }
                    )
                )
                enfileirar_operacao_offline(
                    op_finalizar_offline,
                    replace_predicate=lambda item: (
                        item_kind(item) in {"movimento_save_entregas", "movimento_save_and_finalize"}
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                registrar_finalizacao_apos_reabertura(int(mid))
                limpar_cache_movimento_finalizado(mid)
                marcar_movimento_liberado_para_coleta(int(mid), False)
                marcar_movimento_criado_por_transferencia(int(mid), False)
                limpar_telas_fluxo_completo("Finalização salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_historico()
                avisar_offline_profissional()
                page.update()
                return

            res2 = finalizar_movimento(
                mid,
                observacao=obs_entrega.value,
                justificativa_falta=justificativa_falta,
            )
            if repo.is_offline_queued(res2):
                remover_operacoes_offline(
                    lambda item: (
                        item_kind(item) == "http"
                        and item.get("url") in {
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/entregas",
                            f"{repo.API_BASE_URL}/movimentos/{int(mid)}/finalizar",
                        }
                    )
                )
                enfileirar_operacao_offline(
                    op_finalizar_offline,
                    replace_predicate=lambda item: (
                        item_kind(item) in {"movimento_save_entregas", "movimento_save_and_finalize"}
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                registrar_finalizacao_apos_reabertura(int(mid))
                limpar_cache_movimento_finalizado(mid)
                marcar_movimento_liberado_para_coleta(int(mid), False)
                marcar_movimento_criado_por_transferencia(int(mid), False)
                limpar_telas_fluxo_completo("Finalização salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_historico()
                avisar_offline_profissional()
                page.update()
                return

            status, faltando = res2

            if status == "OK":
                toast("Finalizado: Tudo devolvido OK")
                entrega_status.value = f"Finalizado: OK (#{mid})"
                mensagem_finalizacao = "Coleta finalizada com sucesso."
            else:
                nomes = ", ".join(
                    [
                        f"{it['ferramenta_nome']} ({saldo_atual_item_movimento(it)})"
                        for it in faltando
                    ]
                )
                toast("Finalizado: PENDENTE", error=True)
                entrega_status.value = f"Finalizado: PENDENTE (faltando: {nomes})"
                mensagem_finalizacao = f"Coleta finalizada com pendência: {nomes}"

            registrar_finalizacao_apos_reabertura(int(mid))
            limpar_cache_movimento_finalizado(mid)
            marcar_movimento_liberado_para_coleta(int(mid), False)
            marcar_movimento_criado_por_transferencia(int(mid), False)
            limpar_telas_fluxo_completo(mensagem_finalizacao)
            render_dropdown_abertos()
            render_dropdown_entrega_abertos()
            render_historico()
            page.update()
            return
        except Exception as ex:
            toast(str(ex), error=True)

    btn_finalizar.on_click = lambda e: executar_operacao_ui(on_finalizar_entrega, e)

    entrega_view = criar_aba_rolavel(
        [
            entrega_title,
            entrega_info,
            ft.Divider(),
            linha_dropdown_entrega,
            entrega_status,
            ft.Divider(),
            ft.ResponsiveRow(
                [btn_salvar_entrega, btn_finalizar, btn_reabrir_entrega],
                spacing=8,
                run_spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            obs_entrega,
            ft.Divider(),
            ft.Text("Itens da entrega (marque o que foi coletado/devolvido)", weight="bold"),
            entrega_list,
        ],
    )

    # ============================================================
    # VIEW: Histórico (movimentos finalizados) + Detalhes
    # ============================================================
    historico_header_texto_col = {"xs": 12, "md": 7}
    historico_header_admin_col = {"xs": 12, "md": 5}
    historico_tipo_col = {"xs": 12, "sm": 7, "md": 6}
    historico_botao_col = {"xs": 12, "sm": 5, "md": 3}
    historico_data_tipo_col = {"xs": 12, "sm": 5}
    historico_data_col = {"xs": 12, "sm": 7}
    historico_filtro_busca_col = {"xs": 12, "sm": 8}
    historico_limpar_col = {"xs": 12, "sm": 4}
    historico_card_info_col = {"xs": 12, "sm": 8}
    historico_card_status_col = {"xs": 12, "sm": 4}

    historico_title = ft.Text("Histórico", size=22, weight="bold", max_lines=1)
    historico_info = ft.Text(
        "Aqui aparecem checklists finalizados. Toque em um item para ver detalhes e auditoria do movimento.",
        size=12,
        color=ft.Colors.GREY_700,
        max_lines=4,
    )
    historico_tipo_admin = ft.Dropdown(
        label="Exibir",
        value="movimentos",
        col=historico_tipo_col,
        visible=False,
        options=[
            ft.dropdown.Option("movimentos", "Checklists concluídos"),
            ft.dropdown.Option("solicitacoes", "Histórico de solicitações"),
        ],
    )

    historico_supervisor_switch = ft.Switch(
        label="Liberar para supervisores",
        value=False,
        visible=False,
    )
    historico_supervisor_info = ft.Text(
        "",
        size=11,
        color=ft.Colors.GREY_700,
        visible=False,
        text_align=ft.TextAlign.START,
        max_lines=2,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    historico_header = ft.ResponsiveRow(
        [
            ft.Column(
                [historico_title, historico_info],
                spacing=4,
                col=historico_header_texto_col,
            ),
            ft.Column(
                [historico_supervisor_switch, historico_supervisor_info],
                spacing=2,
                horizontal_alignment=ft.CrossAxisAlignment.START,
                col=historico_header_admin_col,
            ),
        ],
        spacing=8,
        run_spacing=8,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )

    filtro_pendentes = ft.Switch(
        label="Mostrar apenas pendentes",
        value=False,
        col=historico_filtro_busca_col,
    )
    filtro_nome_historico = ft.TextField(
        label="Filtrar por nome",
        hint_text="Jardineiro ou supervisor",
        prefix_icon=ft.Icons.SEARCH,
        col=campo_tela_inteira,
    )
    filtro_nome_historico_solicitacoes = ft.TextField(
        label="Buscar no historico de solicitacoes",
        hint_text="Jardineiro, aprovador ou cancelador",
        prefix_icon=ft.Icons.SEARCH,
        col=historico_filtro_busca_col,
    )
    filtro_tipo_data_historico = ft.Dropdown(
        label="Tipo da data",
        value="dt_coleta",
        col=historico_data_tipo_col,
        options=[
            ft.dropdown.Option("dt_coleta", "Coleta"),
            ft.dropdown.Option("dt_entrega", "Entrega"),
        ],
    )
    filtro_data_historico = ft.TextField(
        label="Filtrar por data",
        hint_text="dd/mm/aa ou dd/mm/aaaa",
        prefix_icon=ft.Icons.CALENDAR_MONTH,
        keyboard_type=ft.KeyboardType.NUMBER,
        col=historico_data_col,
    )
    historico_filtros_movimentos = ft.Column(spacing=12)
    historico_filtros_solicitacoes = ft.Column(spacing=12, visible=False)
    historico_list = ft.Column(spacing=8)

    def texto_card_historico(
        valor,
        size: int = 12,
        color=ft.Colors.GREY_600,
        weight=None,
        max_lines: int = 1,
    ):
        return ft.Text(
            str(valor or ""),
            size=size,
            color=color,
            weight=weight,
            max_lines=max_lines,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

    det_title = ft.Text("", size=18, weight="bold")
    det_sub = ft.Text("", size=12, color=ft.Colors.GREY_700)
    det_resumo = ft.Text("", size=12, color=ft.Colors.GREY_700)
    det_obs = ft.Text("", size=12, color=ft.Colors.GREY_700)
    det_list = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO)

    def fechar_det(e=None):
        dlg_det.open = False
        page.update()

    dlg_det = ft.AlertDialog(
        modal=True,
        title=ft.Text("Detalhes do checklist"),
        content=ft.Column(
            [det_title, det_sub, det_resumo, det_obs, ft.Divider(), det_list],
            tight=True,
            scroll=ft.ScrollMode.AUTO,
            width=520,
            height=520,
        ),
        actions=[ft.TextButton("Fechar", on_click=fechar_det)],
    )
    if dlg_det not in page.overlay:
        page.overlay.append(dlg_det)

    regularizar_item_state: dict = {}
    campo_motivo_regularizacao = ft.TextField(
        label="Motivo/justificativa da pendência",
        multiline=True,
        min_lines=2,
        max_lines=4,
    )
    themed_input_style(campo_motivo_regularizacao)

    def fechar_dialogo_regularizar_item(e=None):
        dlg_regularizar_item.open = False
        regularizar_item_state.clear()
        page.update()

    def confirmar_regularizar_item(e=None):
        motivo = (campo_motivo_regularizacao.value or "").strip()
        if not motivo:
            toast("Informe o motivo/justificativa antes de regularizar.", error=True)
            return

        estado = dict(regularizar_item_state)
        mv_id_local = estado.get("movimento_id")
        fid_local = estado.get("ferramenta_id")
        mv_local = estado.get("movimento_visual") or {}
        on_sucesso = estado.get("on_sucesso")

        try:
            res = regularizar_item(mv_id_local, fid_local, qtd_entregue=None, observacao=motivo, user=usuario)
            if repo.is_offline_queued(res):
                avisar_offline_profissional()
                return

            novo_status = recalcular_status_movimento(mv_id_local, user=usuario)
            if repo.is_offline_queued(novo_status):
                avisar_offline_profissional()
                return

            toast(f"Item regularizado! Checklist agora: {novo_status}")
            fechar_dialogo_regularizar_item()
            render_historico()
            if on_sucesso:
                on_sucesso(novo_status, mv_local)
        except Exception as ex:
            toast(f"Erro ao regularizar: {ex}", error=True)

    dlg_regularizar_item = ft.AlertDialog(
        modal=True,
        title=ft.Text("Regularizar item"),
        content=ft.Container(
            width=420,
            content=ft.Column(
                [
                    ft.Text(
                        "Essa ferramenta ficou para trás: não foi devolvida nem transferida. "
                        "Informe o motivo antes de regularizar."
                    ),
                    campo_motivo_regularizacao,
                ],
                tight=True,
            ),
        ),
        actions=[
            ft.TextButton("Cancelar", on_click=fechar_dialogo_regularizar_item),
            ft.ElevatedButton(
                "Confirmar",
                icon=ft.Icons.DONE_ALL,
                on_click=confirmar_regularizar_item,
            ),
        ],
    )
    if dlg_regularizar_item not in page.overlay:
        page.overlay.append(dlg_regularizar_item)

    def abrir_dialogo_regularizar_item(
        movimento_id: int,
        ferramenta_id: int,
        movimento_visual: dict | None,
        on_sucesso=None,
    ):
        regularizar_item_state.clear()
        regularizar_item_state.update(
            {
                "movimento_id": movimento_id,
                "ferramenta_id": ferramenta_id,
                "movimento_visual": movimento_visual,
                "on_sucesso": on_sucesso,
            }
        )
        campo_motivo_regularizacao.value = ""
        dlg_regularizar_item.open = True
        page.update()

    def _legacy_abrir_detalhe_movimento_obsoleto(mv: dict):
        try:
            mv_id = int(mv["id"])

            det_title.value = f"#{mv_id} - {mv.get('jardineiro_nome','-')}"
            det_sub.value = (
                f"Status: {mv.get('status','-')} | "
                f"Aberto por: {mv.get('supervisor_nome') or '-'} | "
                f"Fechado por: {mv.get('supervisor_nome') or '-'} | "
                f"Entrega: {formatar_data_br(mv.get('dt_coleta'))} | "
                f"Coleta: {formatar_data_br(mv.get('dt_entrega'))}"
            )
            det_obs.value = f"Observação: {mv.get('observacao') or '-'}"

            itens = listar_itens_movimento_detalhado(mv_id)
            itens = [it for it in itens if int(it.get("qtd_coletada") or 0) > 0]
            det_resumo.value = f"Itens registrados: {len(itens)}"

            det_list.controls.clear()

            if not itens:
                det_list.controls.append(ft.Text("Sem itens coletados nesse checklist.", color=ft.Colors.GREY_700))
            else:
                for it in itens:
                    fid = int(it.get("ferramenta_id"))
                    nome = it.get("ferramenta_nome") or "-"
                    cat = it.get("ferramenta_categoria") or "Sem categoria"
                    qc = int(it.get("qtd_coletada") or 0)
                    qe = int(it.get("qtd_entregue") or 0)
                    st = (it.get("status_calc") or "PENDENTE").upper()
                    reg_em = it.get("regularizado_em")
                    reg_obs = (it.get("regularizado_obs") or "").strip()

                    if st == "OK":
                        st_bg = ft.Colors.GREEN_600
                    elif st == "FALTANDO":
                        st_bg = ft.Colors.RED_600
                    elif st == "REGULARIZADO":
                        st_bg = ft.Colors.AMBER_700
                    elif st == "SOBRA":
                        st_bg = ft.Colors.BLUE_600
                    else:
                        st_bg = ft.Colors.GREY_600

                    badge = ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                        bgcolor=st_bg,
                        border_radius=999,
                        content=ft.Text(st, color=ft.Colors.WHITE, size=11, weight="bold"),
                    )

                    extra = []
                    if reg_em:
                        extra.append(
                            ft.Text(
                                f"Regularizado em: {formatar_data_br(reg_em)}",
                                size=11,
                                color=ft.Colors.GREY_600,
                            )
                        )
                        if reg_obs:
                            extra.append(
                                ft.Text(
                                    f"Motivo: {reg_obs}",
                                    size=11,
                                    color=ft.Colors.GREY_600,
                                )
                            )

                    btn_reg = None
                    if st == "FALTANDO":

                        def make_reg(mv_id_local: int, fid_local: int, mv_local: dict):
                            def _reg(e):
                                def _on_sucesso(novo_status, mv_local=mv_local):
                                    mv_atual = dict(mv_local)
                                    mv_atual["status"] = novo_status
                                    abrir_detalhe_movimento(mv_atual)

                                abrir_dialogo_regularizar_item(
                                    mv_id_local,
                                    fid_local,
                                    mv_local,
                                    on_sucesso=_on_sucesso,
                                )

                            return _reg

                        btn_reg = ft.ElevatedButton(
                            "Regularizar",
                            icon=ft.Icons.DONE_ALL,
                            on_click=make_reg(mv_id, fid, mv),
                            style=estilo_botao_form,
                            col=campo_tela_inteira,
                        )

                    det_list.controls.append(
                        ft.Container(
                            padding=12,
                            border=ft.Border.all(1, ft.Colors.GREY_200),
                            border_radius=12,
                            content=ft.Column(
                                [
                                    ft.Row(
                                        [
                                            ft.Column(
                                                [
                                                    ft.Text(nome, weight="bold"),
                                                    ft.Text(cat, size=12, color=ft.Colors.GREY_600),
                                                    ft.Text(
                                                        f"Entrega: {qc} | Coletado: {qe}",
                                                        size=12,
                                                        color=ft.Colors.GREY_700,
                                                    ),
                                                    *extra,
                                                ],
                                                expand=True,
                                                spacing=2,
                                            ),
                                            badge,
                                        ],
                                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                        vertical_alignment=ft.CrossAxisAlignment.START,
                                    ),
                                    ft.Row([btn_reg], alignment=ft.MainAxisAlignment.END) if btn_reg else ft.Container(),
                                ],
                                spacing=8,
                            ),
                        )
                    )

            dlg_det.open = True
            page.update()

        except Exception as ex:
            toast(f"Erro ao abrir detalhes: {ex}", error=True)

    def _legacy_render_historico_obsoleto():
        historico_list.controls.clear()
        movimentos = listar_movimentos_finalizados(limit=300)

        if filtro_pendentes.value:
            movimentos = [m for m in movimentos if (m.get("status") == "PENDENTE")]

        if not movimentos:
            if filtros_historico_ativos():
                mensagem = "Nenhum checklist encontrado com os filtros informados."
            if filtros_historico_ativos():
                mensagem = "Nenhum checklist encontrado com os filtros informados."
            historico_list.controls.append(
                ft.Container(padding=12, content=ft.Text("Nenhum checklist finalizado ainda.", color=ft.Colors.GREY_700))
            )
            page.update()
            return

        for mv in movimentos:
            status = mv.get("status") or "-"
            jid = mv["id"]
            nome = mv.get("jardineiro_nome") or "-"
            sup = mv.get("supervisor_nome") or "-"
            dtc = formatar_data_br(mv.get("dt_coleta"))
            dte = formatar_data_br(mv.get("dt_entrega"))

            if status == "OK":
                badge_bg = ft.Colors.GREEN_600
            elif status == "REGULARIZADO":
                badge_bg = ft.Colors.AMBER_700
            else:
                badge_bg = ft.Colors.RED_600

            badge = ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=badge_bg,
                border_radius=999,
                content=ft.Text(status, color=ft.Colors.WHITE, size=11, weight="bold"),
            )

            def make_open(mv_local):
                def _open(e):
                    abrir_detalhe_movimento(mv_local)
                return _open

            historico_list.controls.append(
                ft.Container(
                    padding=4,
                    content=ft.ListTile(
                        title=ft.Text(f"#{jid} - {nome}", weight="bold"),
                        subtitle=ft.Column(
                            [
                                ft.Text(f"Supervisor: {sup}", size=12, color=ft.Colors.GREY_600),
                                ft.Text(f"Entrega: {dtc}", size=12, color=ft.Colors.GREY_600),
                                ft.Text(f"Coleta: {dte}", size=12, color=ft.Colors.GREY_600),
                            ],
                            spacing=0,
                        ),
                        trailing=badge,
                        on_click=make_open(mv),
                    ),
                )
            )

        page.update()

    def listar_historico_offline_local() -> list[dict]:
        movimentos = []
        for movimento in listar_movimentos_offline_local(include_finalizados=True):
            movimentos.append(
                {
                    "id": f"offline::{movimento_offline_local_id(movimento)}",
                    "offline_local_id": movimento_offline_local_id(movimento),
                    "status": "PENDENTE_SYNC",
                    "jardineiro_nome": movimento.get("jardineiro_nome") or "-",
                    "supervisor_nome": movimento.get("supervisor_nome") or "-",
                    "dt_coleta": movimento.get("dt_coleta_local"),
                    "dt_entrega": movimento.get("dt_entrega_local"),
                    "observacao": movimento.get("observacao"),
                }
            )
        movimentos.sort(key=lambda mv: str(mv.get("dt_entrega") or mv.get("dt_coleta") or ""), reverse=True)
        return movimentos

    EVENTOS_MOVIMENTO_LABELS = {
        "SOLICITACAO_CRIADA": "Solicitação criada",
        "SOLICITACAO_APROVADA": "Solicitação aprovada",
        "PEDIDO_CRIADO": "Pedido criado",
        "ENTREGA_INICIADA": "Entrega iniciada",
        "ENTREGA_FINALIZADA": "Entrega finalizada",
        "COLETA_INICIADA": "Coleta iniciada",
        "COLETA_FINALIZADA": "Coleta finalizada",
        "PEDIDO_REABERTO": "Pedido reaberto",
        "PEDIDO_EDITADO": "Pedido editado",
        "ITEM_ADICIONADO": "Item adicionado",
        "ITEM_REMOVIDO": "Item removido",
        "QUANTIDADE_ITEM_ALTERADA": "Quantidade alterada",
        "STATUS_RECALCULADO": "Status recalculado",
        "REGULARIZACAO_ITEM": "Regularização de item",
        "FERRAMENTA_TRANSFERIDA": "Ferramenta transferida",
        "FERRAMENTA_RECEBIDA_TRANSFERENCIA": "Ferramenta recebida por transferência",
        "FERRAMENTA_DEVOLVIDA_PARCIAL": "Ferramenta devolvida parcialmente",
        "DESTINO_FERRAMENTA_ALTERADO": "Destino da ferramenta alterado",
        "RESPONSAVEL_FERRAMENTA_ALTERADO": "Responsável da ferramenta alterado",
    }

    def dados_ferramenta_evento(evento: dict) -> dict:
        dados = evento.get("dados_ferramenta") or evento.get("ferramenta_evento")
        if isinstance(dados, str):
            try:
                dados = json.loads(dados)
            except (TypeError, ValueError, json.JSONDecodeError):
                dados = None
        return dados if isinstance(dados, dict) else {}

    def primeiro_dado_evento(dados: dict, evento: dict, *chaves, padrao=None):
        for chave in chaves:
            valor = dados.get(chave)
            if valor not in (None, ""):
                return valor
            valor = evento.get(chave)
            if valor not in (None, ""):
                return valor
        return padrao

    def formatar_quantidade_ferramenta(quantidade) -> tuple[int, str]:
        qtd = inteiro_nao_negativo(quantidade)
        return qtd, "unidade" if qtd == 1 else "unidades"

    def formatar_evento_ferramenta_estruturado(
        evento: dict,
        movimento_exibido_id: int | None,
    ) -> str | None:
        dados = dados_ferramenta_evento(evento)
        if not dados:
            return None

        tipo = (evento.get("tipo_evento") or dados.get("tipo_evento") or "").strip().upper()
        ferramenta_nome = str(
            primeiro_dado_evento(
                dados,
                evento,
                "ferramenta_nome",
                padrao="Ferramenta",
            )
        )
        quantidade, unidade = formatar_quantidade_ferramenta(
            primeiro_dado_evento(dados, evento, "quantidade", "quantidade_movimentada", padrao=0)
        )
        responsavel_anterior = str(
            primeiro_dado_evento(
                dados,
                evento,
                "responsavel_anterior_nome",
                "jardineiro_anterior_nome",
                padrao="-",
            )
        )
        responsavel_novo = str(
            primeiro_dado_evento(
                dados,
                evento,
                "responsavel_novo_nome",
                "jardineiro_novo_nome",
                padrao="-",
            )
        )
        destino_anterior = str(
            primeiro_dado_evento(dados, evento, "destino_anterior", padrao="-")
        )
        destino_novo = str(
            primeiro_dado_evento(dados, evento, "destino_novo", padrao="-")
        )
        executor = str(
            primeiro_dado_evento(
                dados,
                evento,
                "usuario_executor_nome",
                "executor_nome",
                "usuario_nome",
                padrao="-",
            )
        )
        observacao = str(
            primeiro_dado_evento(dados, evento, "observacao", padrao="") or ""
        ).strip()

        def id_evento(*chaves) -> int | None:
            valor = primeiro_dado_evento(dados, evento, *chaves)
            try:
                valor = int(valor or 0)
            except (TypeError, ValueError):
                valor = 0
            return valor if valor > 0 else None

        movimento_origem_id = id_evento("movimento_origem_id")
        movimento_destino_id = id_evento("movimento_destino_id")
        try:
            movimento_exibido_id = int(movimento_exibido_id or 0) or None
        except (TypeError, ValueError):
            movimento_exibido_id = None

        executor_ja_descrito = False
        if tipo in {"FERRAMENTA_TRANSFERIDA", "FERRAMENTA_RECEBIDA_TRANSFERENCIA"}:
            exibindo_destino = (
                movimento_exibido_id is not None
                and movimento_destino_id is not None
                and movimento_exibido_id == movimento_destino_id
                and movimento_exibido_id != movimento_origem_id
            )
            if tipo == "FERRAMENTA_RECEBIDA_TRANSFERENCIA" or exibindo_destino:
                origem_texto = (
                    f" do movimento #{movimento_origem_id}"
                    if movimento_origem_id
                    else ""
                )
                texto = (
                    f"{quantidade} {unidade} de {ferramenta_nome} recebida"
                    f"{'s' if quantidade != 1 else ''} por transferência{origem_texto}, "
                    f"anteriormente sob responsabilidade de {responsavel_anterior}"
                )
            else:
                texto = (
                    f"{quantidade} {unidade} de {ferramenta_nome} transferida"
                    f"{'s' if quantidade != 1 else ''} de {responsavel_anterior} "
                    f"para {responsavel_novo}"
                )
                if movimento_destino_id:
                    texto += f" no movimento #{movimento_destino_id}"
            if destino_novo != "-":
                texto += f", com destino {destino_novo}"
        elif tipo == "FERRAMENTA_DEVOLVIDA_PARCIAL":
            texto = (
                f"{quantidade} {unidade} de {ferramenta_nome} devolvida"
                f"{'s' if quantidade != 1 else ''} parcialmente ao estoque "
                f"por {responsavel_anterior}"
            )
            if executor != "-":
                texto += f" e confirmada{'s' if quantidade != 1 else ''} por {executor}"
                executor_ja_descrito = True
        elif tipo == "DESTINO_FERRAMENTA_ALTERADO":
            exibindo_destino = (
                movimento_exibido_id is not None
                and movimento_destino_id is not None
                and movimento_exibido_id == movimento_destino_id
                and movimento_exibido_id != movimento_origem_id
            )
            if exibindo_destino:
                origem_texto = (
                    f" do movimento #{movimento_origem_id}"
                    if movimento_origem_id
                    else ""
                )
                texto = (
                    f"{quantidade} {unidade} de {ferramenta_nome} recebida"
                    f"{'s' if quantidade != 1 else ''}{origem_texto} no destino {destino_novo}"
                )
            else:
                texto = (
                    f"Destino de {ferramenta_nome} alterado de {destino_anterior} "
                    f"para {destino_novo}"
                )
        elif tipo == "RESPONSAVEL_FERRAMENTA_ALTERADO":
            prefixo_quantidade = f"{quantidade} {unidade} de " if quantidade > 0 else ""
            texto = (
                f"Responsável por {prefixo_quantidade}{ferramenta_nome} alterado "
                f"de {responsavel_anterior} para {responsavel_novo}"
            )
            if destino_novo != "-":
                texto += f", com destino {destino_novo}"
        else:
            return None

        if executor != "-" and not executor_ja_descrito:
            texto += f" por {executor}"
        if observacao:
            texto += f". Observação: {observacao}"
        return texto

    def adicionar_auditoria_movimento(movimento_id: int | None, offline: bool = False):
        det_list.controls.append(ft.Divider())
        det_list.controls.append(ft.Text("Auditoria", weight="bold"))

        if offline:
            det_list.controls.append(
                ft.Text(
                    "Eventos serão exibidos depois que este registro for sincronizado.",
                    size=12,
                    color=ft.Colors.GREY_600,
                )
            )
            return

        try:
            eventos = listar_eventos_movimento(int(movimento_id), usuario)
        except Exception as ex:
            det_list.controls.append(
                ft.Text(
                    f"Não foi possível carregar os eventos do movimento: {ex}",
                    size=12,
                    color=ft.Colors.RED_400,
                )
            )
            return

        if not eventos:
            det_list.controls.append(
                ft.Text(
                    "Sem eventos estruturados para este movimento antigo.",
                    size=12,
                    color=ft.Colors.GREY_600,
                )
            )
            return

        for evento in eventos:
            tipo = (evento.get("tipo_evento") or "").upper()
            label = EVENTOS_MOVIMENTO_LABELS.get(tipo, tipo or "Evento")
            quando = formatar_data_br(evento.get("criado_em")) or "-"
            usuario_evento = evento.get("usuario_nome") or "-"
            detalhes = (evento.get("detalhes") or "").strip()
            evento_estruturado = formatar_evento_ferramenta_estruturado(
                evento,
                movimento_id,
            )
            if evento_estruturado:
                texto = f"{quando} — {evento_estruturado}"
            else:
                texto = f"{quando} — {label} por {usuario_evento}"
                if detalhes:
                    texto = f"{texto}. {detalhes}"
            det_list.controls.append(
                ft.Text(
                    texto,
                    size=12,
                    color=ft.Colors.GREY_700,
                    selectable=True,
                )
            )

    def abrir_detalhe_movimento(mv: dict):
        try:
            det_list.controls.clear()

            if not is_admin():
                carregar_config_historico_supervisor()
            if not is_admin() and not supervisor_pode_ver_historico():
                toast("Historico indisponivel para supervisores.", error=True)
                return

            if mv.get("offline_local_id"):
                movimento = obter_movimento_offline_local(mv.get("offline_local_id"))
                if not movimento:
                    raise Exception("Registro offline não encontrado.")

                det_title.value = f"OFFLINE - {movimento.get('jardineiro_nome','-')}"
                det_sub.value = (
                    f"Status: {mv.get('status','PENDENTE_SYNC')} | "
                    f"Aberto por: {movimento.get('supervisor_nome') or '-'} | "
                    f"Entrega: {formatar_data_br(movimento.get('dt_coleta_local'))} | "
                    f"Coleta: {formatar_data_br(movimento.get('dt_entrega_local'))}"
                )
                det_obs.value = f"Observação: {movimento.get('observacao') or '-'}"

                itens = listar_itens_offline_para_exibicao(movimento)
                det_resumo.value = f"Itens registrados: {len(itens)}"

                if not itens:
                    det_list.controls.append(ft.Text("Sem itens coletados nesse checklist.", color=ft.Colors.GREY_700))
                else:
                    for it in itens:
                        st = (it.get("status_calc") or "PENDENTE").upper()
                        if st == "OK":
                            st_bg = ft.Colors.GREEN_600
                        elif st == "FALTANDO":
                            st_bg = ft.Colors.RED_600
                        elif st == "SOBRA":
                            st_bg = ft.Colors.BLUE_600
                        else:
                            st_bg = ft.Colors.GREY_600

                        badge = ft.Container(
                            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                            bgcolor=st_bg,
                            border_radius=999,
                            content=ft.Text(st, color=ft.Colors.WHITE, size=11, weight="bold"),
                        )

                        det_list.controls.append(
                            ft.Container(
                                padding=12,
                                border=ft.Border.all(1, ft.Colors.GREY_200),
                                border_radius=12,
                                content=ft.Row(
                                    [
                                        ft.Column(
                                            [
                                                ft.Text(it.get("ferramenta_nome") or "-", weight="bold"),
                                                ft.Text(
                                                    it.get("ferramenta_categoria") or "Sem categoria",
                                                    size=12,
                                                    color=ft.Colors.GREY_600,
                                                ),
                                                ft.Text(
                                                    f"Entrega: {int(it.get('qtd_coletada') or 0)} | "
                                                    f"Coletado: {int(it.get('qtd_entregue') or 0)}",
                                                    size=12,
                                                    color=ft.Colors.GREY_700,
                                                ),
                                            ],
                                            expand=True,
                                            spacing=2,
                                        ),
                                        badge,
                                    ],
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                            )
                        )

                adicionar_auditoria_movimento(None, offline=True)
                dlg_det.open = True
                page.update()
                return

            mv_id = int(mv["id"])
            det_title.value = f"#{mv_id} - {mv.get('jardineiro_nome','-')}"
            det_sub.value = (
                f"Status: {mv.get('status','-')} | "
                f"Aberto por: {mv.get('supervisor_nome') or '-'} | "
                f"Fechado por: {mv.get('supervisor_nome') or '-'} | "
                f"Entrega: {formatar_data_br(mv.get('dt_coleta'))} | "
                f"Coleta: {formatar_data_br(mv.get('dt_entrega'))}"
            )
            det_obs.value = f"Observação: {mv.get('observacao') or '-'}"

            itens = listar_itens_movimento_detalhado_cached(mv_id, user=usuario)
            itens = [
                it
                for it in itens
                if (
                    inteiro_nao_negativo(it.get("qtd_coletada"))
                    + inteiro_nao_negativo(it.get("qtd_transferida_entrada"))
                ) > 0
            ]
            det_resumo.value = f"Itens registrados: {len(itens)}"

            if not itens:
                det_list.controls.append(ft.Text("Sem itens coletados nesse checklist.", color=ft.Colors.GREY_700))
            else:
                for it in itens:
                    fid = int(it.get("ferramenta_id"))
                    st = (it.get("status_calc") or "PENDENTE").upper()
                    reg_em = it.get("regularizado_em")
                    reg_obs = (it.get("regularizado_obs") or "").strip()
                    qtd_coletada = inteiro_nao_negativo(it.get("qtd_coletada"))
                    qtd_entregue = inteiro_nao_negativo(it.get("qtd_entregue"))
                    qtd_transferida_entrada = inteiro_nao_negativo(
                        it.get("qtd_transferida_entrada")
                    )
                    qtd_transferida_saida = inteiro_nao_negativo(
                        it.get("qtd_transferida_saida")
                    )
                    saldo_atual = saldo_atual_item_movimento(it)

                    if st == "OK":
                        st_bg = ft.Colors.GREEN_600
                    elif st == "FALTANDO":
                        st_bg = ft.Colors.RED_600
                    elif st == "REGULARIZADO":
                        st_bg = ft.Colors.AMBER_700
                    elif st == "SOBRA":
                        st_bg = ft.Colors.BLUE_600
                    else:
                        st_bg = ft.Colors.GREY_600

                    badge = ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                        bgcolor=st_bg,
                        border_radius=999,
                        content=ft.Text(st, color=ft.Colors.WHITE, size=11, weight="bold"),
                    )

                    extra = []
                    if reg_em:
                        extra.append(
                            ft.Text(
                                f"Regularizado em: {formatar_data_br(reg_em)}",
                                size=11,
                                color=ft.Colors.GREY_600,
                            )
                        )
                        if reg_obs:
                            extra.append(
                                ft.Text(
                                    f"Motivo: {reg_obs}",
                                    size=11,
                                    color=ft.Colors.GREY_600,
                                )
                            )
                    if qtd_transferida_entrada > 0:
                        extra.append(
                            ft.Text(
                                f"Recebido por transferência: {qtd_transferida_entrada}",
                                size=11,
                                color=ft.Colors.GREY_600,
                            )
                        )
                    if qtd_transferida_saida > 0:
                        extra.append(
                            ft.Text(
                                f"Transferido para outro responsável: {qtd_transferida_saida}",
                                size=11,
                                color=ft.Colors.GREY_600,
                            )
                        )

                    btn_reg = None
                    if st == "FALTANDO" and is_admin():

                        def make_reg(mv_id_local: int, fid_local: int, mv_local: dict):
                            def _reg(e):
                                def _on_sucesso(novo_status, mv_local=mv_local):
                                    mv_atual = dict(mv_local)
                                    mv_atual["status"] = novo_status
                                    abrir_detalhe_movimento(mv_atual)

                                abrir_dialogo_regularizar_item(
                                    mv_id_local,
                                    fid_local,
                                    mv_local,
                                    on_sucesso=_on_sucesso,
                                )

                            return _reg

                        btn_reg = ft.ElevatedButton(
                            "Regularizar",
                            icon=ft.Icons.DONE_ALL,
                            on_click=make_reg(mv_id, fid, mv),
                            style=estilo_botao_form,
                            col=campo_tela_inteira,
                        )

                    btn_movimentar_detalhe = None
                    if saldo_atual > 0 and usuario.get("role") in ("ADMIN", "SUPERVISOR"):

                        def make_movimentar_detalhe(
                            mv_id_local: int,
                            item_local: dict,
                            mv_local: dict,
                        ):
                            def _movimentar(e):
                                abrir_dialogo_movimentar_ferramenta(
                                    mv_id_local,
                                    item_local,
                                    modo="server",
                                    movimento_visual=mv_local,
                                    contexto="detalhe",
                                )
                            return _movimentar

                        item_movimentacao = dict(it)
                        item_movimentacao["saldo_atual"] = saldo_atual
                        btn_movimentar_detalhe = ft.Button(
                            "Movimentar ferramenta",
                            icon=ft.Icons.SWAP_HORIZ,
                            on_click=make_movimentar_detalhe(
                                mv_id,
                                item_movimentacao,
                                dict(mv),
                            ),
                            style=estilo_botao_form,
                            col=campo_tela_inteira,
                        )

                    acoes_item = [
                        acao
                        for acao in (btn_movimentar_detalhe, btn_reg)
                        if acao is not None
                    ]

                    det_list.controls.append(
                        ft.Container(
                            padding=12,
                            border=ft.Border.all(1, ft.Colors.GREY_200),
                            border_radius=12,
                            content=ft.Column(
                                [
                                    ft.ResponsiveRow(
                                        [
                                            ft.Column(
                                                [
                                                    ft.Text(
                                                        it.get("ferramenta_nome") or "-",
                                                        weight="bold",
                                                        max_lines=2,
                                                        overflow=ft.TextOverflow.ELLIPSIS,
                                                    ),
                                                    ft.Text(
                                                        it.get("ferramenta_categoria") or "Sem categoria",
                                                        size=12,
                                                        color=ft.Colors.GREY_600,
                                                        max_lines=1,
                                                        overflow=ft.TextOverflow.ELLIPSIS,
                                                    ),
                                                    ft.Text(
                                                        f"Entrega inicial: {qtd_coletada} | "
                                                        f"Devolvido: {qtd_entregue} | Saldo atual: {saldo_atual}",
                                                        size=12,
                                                        color=ft.Colors.GREY_700,
                                                        max_lines=1,
                                                        overflow=ft.TextOverflow.ELLIPSIS,
                                                    ),
                                                    *extra,
                                                ],
                                                col=historico_card_info_col,
                                                spacing=2,
                                            ),
                                            ft.Row(
                                                [badge],
                                                alignment=ft.MainAxisAlignment.END,
                                                col=historico_card_status_col,
                                            ),
                                        ],
                                        spacing=8,
                                        run_spacing=8,
                                        vertical_alignment=ft.CrossAxisAlignment.START,
                                    ),
                                    ft.ResponsiveRow(acoes_item, spacing=8, run_spacing=8)
                                    if acoes_item
                                    else ft.Container(),
                                ],
                                spacing=8,
                            ),
                        )
                    )

            adicionar_auditoria_movimento(mv_id)
            dlg_det.open = True
            page.update()

        except Exception as ex:
            toast(f"Erro ao abrir detalhes: {ex}", error=True)

    def atualizar_controle_historico_supervisor():
        visivel = is_admin()
        historico_tipo_admin.visible = visivel
        historico_supervisor_switch.visible = visivel
        historico_supervisor_switch.disabled = not visivel
        historico_supervisor_switch.value = supervisor_pode_ver_historico()
        historico_supervisor_info.visible = visivel
        historico_supervisor_info.value = (
            "Supervisores podem ver o historico."
            if supervisor_pode_ver_historico()
            else "Supervisores nao podem ver o historico."
        )

    def on_toggle_historico_supervisor(e):
        if not is_admin():
            toast("Somente ADMIN pode alterar essa chave.", error=True)
            atualizar_controle_historico_supervisor()
            page.update()
            return

        novo_valor = bool(e.control.value)
        aplicar_config_historico_local(novo_valor)
        atualizar_controle_historico_supervisor()
        page.update()

        try:
            res = definir_config_historico_supervisor(novo_valor, usuario)
            if repo.is_offline_queued(res):
                historico_supervisor_info.value = (
                    "Alteracao salva no aparelho. Toque em Sync para enviar."
                )
                avisar_offline_profissional()
            else:
                aplicar_config_historico_local(res)
                toast("Visibilidade do historico atualizada!")
        except Exception as ex:
            historico_supervisor_info.value = (
                "Alteracao aplicada so neste aparelho. Atualize/publice o backend para sincronizar em todos."
            )
            toast(
                f"Falha ao sincronizar a chave no servidor: {ex}. "
                "Ela ficou salva localmente neste aparelho.",
                error=True,
            )

        atualizar_controle_historico_supervisor()
        page.update()

    historico_state = {
        "movimentos_servidor": [],
        "usando_cache": False,
        "carregado": False,
    }
    historico_solicitacoes_state = {
        "solicitacoes_servidor": [],
        "usando_cache": False,
        "carregado": False,
        "erro": "",
    }

    def normalizar_filtro_texto(valor: str | None) -> str:
        return str(valor or "").strip().lower()

    def normalizar_filtro_data(valor: str | None) -> str:
        return "".join(ch for ch in str(valor or "") if ch.isdigit())

    def formatar_mascara_data(valor: str | None) -> str:
        digitos = normalizar_filtro_data(valor)[:8]
        if len(digitos) <= 2:
            return digitos
        if len(digitos) <= 4:
            return f"{digitos[:2]}/{digitos[2:]}"
        return f"{digitos[:2]}/{digitos[2:4]}/{digitos[4:]}"

    filtro_data_state = {"formatando": False}

    def on_change_filtro_data_historico(e):
        valor_formatado = formatar_mascara_data(e.control.value)

        if filtro_data_state["formatando"]:
            return

        if e.control.value != valor_formatado:
            filtro_data_state["formatando"] = True
            e.control.value = valor_formatado
            filtro_data_state["formatando"] = False

        render_historico(recarregar=False)

    def datas_filtro_movimento(mv: dict, chave_data: str | None = None) -> list[str]:
        datas = []
        chaves = [chave_data] if chave_data in ("dt_coleta", "dt_entrega") else ["dt_coleta", "dt_entrega"]
        for chave in chaves:
            data_formatada = formatar_data_br(mv.get(chave))
            if not data_formatada or data_formatada == "-":
                continue

            data_curta = data_formatada.split()[0]
            data_curta_norm = normalizar_filtro_data(data_curta)
            if data_curta_norm:
                datas.append(data_curta_norm)

            try:
                data_longa = datetime.strptime(
                    data_curta,
                    "%d/%m/%y",
                ).strftime("%d%m%Y")
            except ValueError:
                data_longa = ""

            if data_longa:
                datas.append(data_longa)

        return datas

    def aplicar_filtros_historico(movimentos: list[dict]) -> list[dict]:
        nome_busca = normalizar_filtro_texto(filtro_nome_historico.value)
        data_busca = normalizar_filtro_data(filtro_data_historico.value)
        chave_data = filtro_tipo_data_historico.value or "dt_coleta"
        filtrados = []

        for mv in movimentos:
            if filtro_pendentes.value and not str(mv.get("status") or "").upper().startswith("PENDENTE"):
                continue

            if nome_busca:
                texto_busca = " ".join(
                    [
                        str(mv.get("jardineiro_nome") or ""),
                        str(mv.get("supervisor_nome") or ""),
                    ]
                ).lower()
                if nome_busca not in texto_busca:
                    continue

            if data_busca:
                if not any(data_busca in data for data in datas_filtro_movimento(mv, chave_data=chave_data)):
                    continue

            filtrados.append(mv)

        return filtrados

    def filtros_historico_solicitacoes_ativos() -> bool:
        return bool(normalizar_filtro_texto(filtro_nome_historico_solicitacoes.value))

    def aplicar_filtro_nome_historico_solicitacoes(solicitacoes: list[dict]) -> list[dict]:
        nome_busca = normalizar_filtro_texto(filtro_nome_historico_solicitacoes.value)
        if not nome_busca:
            return solicitacoes

        filtradas = []
        for sol in solicitacoes:
            texto_busca = " ".join(
                [
                    str(sol.get("jardineiro_nome") or ""),
                    str(sol.get("aprovado_por_nome") or ""),
                    str(sol.get("cancelado_por_nome") or ""),
                    str(sol.get("supervisor_nome") or ""),
                ]
            ).lower()
            if nome_busca in texto_busca:
                filtradas.append(sol)

        return filtradas

    def modo_historico_admin_solicitacoes() -> bool:
        return is_admin() and (historico_tipo_admin.value or "movimentos") == "solicitacoes"

    def formatar_erro_historico_solicitacoes(ex: Exception) -> str:
        detalhe = str(ex or "").strip()
        detalhe_lower = detalhe.lower()

        if "404" in detalhe_lower or "not found" in detalhe_lower:
            return (
                "O backend publicado ainda nao possui o historico de solicitacoes. "
                "Atualize ou reinicie o backend e toque em Atualizar."
            )
        if "403" in detalhe_lower:
            return "Seu usuario nao tem permissao para ver o historico de solicitacoes."
        if any(
            termo in detalhe_lower
            for termo in ("timeout", "connection", "offline", "temporarily unavailable", "max retries")
        ):
            return "Sem internet para carregar o historico de solicitacoes agora."
        if detalhe:
            return f"Nao foi possivel carregar o historico de solicitacoes: {detalhe}"
        return "Nao foi possivel carregar o historico de solicitacoes agora."

    def render_historico_solicitacoes_admin(recarregar: bool = True):
        if recarregar or not historico_solicitacoes_state["carregado"]:
            try:
                historico_solicitacoes_state["solicitacoes_servidor"] = listar_historico_solicitacoes(
                    user=usuario,
                )
                historico_solicitacoes_state["usando_cache"] = False
                historico_solicitacoes_state["erro"] = ""
            except Exception as ex:
                historico_solicitacoes_state["solicitacoes_servidor"] = []
                historico_solicitacoes_state["usando_cache"] = True
                historico_solicitacoes_state["erro"] = formatar_erro_historico_solicitacoes(ex)
            historico_solicitacoes_state["carregado"] = True
        registrar_assinatura_auto_refresh(
            "historico_solicitacoes_admin",
            historico_solicitacoes_state["solicitacoes_servidor"],
        )

        solicitacoes = list(historico_solicitacoes_state["solicitacoes_servidor"] or [])
        solicitacoes = aplicar_filtro_nome_historico_solicitacoes(solicitacoes)
        if not solicitacoes:
            mensagem = "Nenhum histórico de solicitação encontrado."
            if historico_solicitacoes_state["erro"]:
                mensagem = historico_solicitacoes_state["erro"]
            elif filtros_historico_solicitacoes_ativos():
                mensagem = "Nenhuma solicitacao encontrada para o nome informado."
            historico_list.controls.append(
                ft.Container(padding=12, content=ft.Text(mensagem, color=ft.Colors.GREY_700))
            )
            page.update()
            return

        for sol in solicitacoes:
            status = (sol.get("status") or "-").upper()
            local_obra = obter_local_obra_solicitacao(sol)
            observacao_analise = obter_observacao_analise_solicitacao(sol)
            motivo_cancelamento = (sol.get("motivo_cancelamento") or "").strip()

            if status == "CONVERTIDA":
                badge_bg = ft.Colors.GREEN_600
            elif status == "EXPIRADA":
                badge_bg = ft.Colors.AMBER_700
            else:
                badge_bg = ft.Colors.RED_600

            badge = ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=badge_bg,
                border_radius=999,
                content=ft.Text(status, color=ft.Colors.WHITE, size=11, weight="bold"),
            )

            resumo_controls = [
                texto_card_historico(f"Local / obra: {local_obra or '-'}", max_lines=2),
                texto_card_historico(f"Solicitado em: {formatar_data_br(sol.get('dt_solicitacao'))}"),
            ]
            if sol.get("aprovado_por_nome"):
                resumo_controls.append(
                    texto_card_historico(
                        f"Aprovado por: {sol.get('aprovado_por_nome')}",
                    )
                )
            if sol.get("cancelado_por_nome"):
                resumo_controls.append(
                    texto_card_historico(
                        f"Cancelado por: {sol.get('cancelado_por_nome')}",
                    )
                )
            if observacao_analise:
                resumo_controls.append(
                    texto_card_historico(
                        f"Observação da análise: {observacao_analise}",
                        max_lines=2,
                    )
                )
            if motivo_cancelamento:
                resumo_controls.append(
                    texto_card_historico(
                        f"Motivo do cancelamento: {motivo_cancelamento}",
                        color=ft.Colors.RED_400,
                        max_lines=2,
                    )
                )

            def make_open(sol_local):
                def _open(e):
                    abrir_detalhe_solicitacao(sol_local, modo_admin=False)
                return _open

            historico_list.controls.append(
                ft.Container(
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                    ink=True,
                    on_click=make_open(sol),
                    content=ft.ResponsiveRow(
                        [
                            ft.Column(
                                [
                                    texto_card_historico(
                                        f"Solicitação #{sol.get('id')} - {sol.get('jardineiro_nome') or '-'}",
                                        size=14,
                                        color=None,
                                        weight="bold",
                                        max_lines=2,
                                    ),
                                    *resumo_controls,
                                ],
                                spacing=2,
                                col=historico_card_info_col,
                            ),
                            ft.Row(
                                [
                                    badge,
                                    ft.Icon(
                                        ft.Icons.CHEVRON_RIGHT,
                                        size=18,
                                        color=ft.Colors.GREY_600,
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.END,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                spacing=6,
                                col=historico_card_status_col,
                            ),
                        ],
                        spacing=8,
                        run_spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )

        page.update()

    def filtros_historico_ativos() -> bool:
        return bool(
            filtro_pendentes.value
            or normalizar_filtro_texto(filtro_nome_historico.value)
            or normalizar_filtro_data(filtro_data_historico.value)
        )

    def limpar_filtros_historico(e=None):
        filtro_nome_historico.value = ""
        filtro_nome_historico_solicitacoes.value = ""
        filtro_tipo_data_historico.value = "dt_coleta"
        filtro_data_historico.value = ""
        filtro_pendentes.value = False
        render_historico(recarregar=False)

    def render_historico(recarregar: bool = True):
        historico_list.controls.clear()
        carregar_config_historico_supervisor()
        atualizar_controle_historico_supervisor()
        em_historico_solicitacoes = modo_historico_admin_solicitacoes()
        historico_filtros_movimentos.visible = not em_historico_solicitacoes
        historico_filtros_solicitacoes.visible = em_historico_solicitacoes

        if not is_admin():
            if not supervisor_pode_ver_historico():
                historico_list.controls.append(
                    ft.Container(
                        padding=12,
                        content=ft.Text(
                            "Historico indisponivel para supervisores no momento.",
                            color=ft.Colors.GREY_700,
                        ),
                    )
                )
                page.update()
                return

        if em_historico_solicitacoes:
            historico_info.value = (
                "Aqui aparecem solicitacoes ja analisadas. Para ver a auditoria do checklist criado, abra o movimento em Checklists concluidos."
            )
            render_historico_solicitacoes_admin(recarregar=recarregar)
            return

        historico_info.value = (
            "Aqui aparecem checklists finalizados. Toque em um item para ver detalhes, itens e Auditoria."
        )

        if recarregar or not historico_state["carregado"]:
            try:
                historico_state["movimentos_servidor"] = listar_movimentos_finalizados_cached(
                    limit=300,
                    user=usuario,
                )
                historico_state["usando_cache"] = False
            except Exception:
                historico_state["movimentos_servidor"] = []
                historico_state["usando_cache"] = True
            historico_state["carregado"] = True
        registrar_assinatura_auto_refresh(
            "historico_movimentos",
            historico_state["movimentos_servidor"],
        )

        usando_cache = historico_state["usando_cache"]
        movimentos = listar_historico_offline_local() + list(historico_state["movimentos_servidor"] or [])
        movimentos = aplicar_filtros_historico(movimentos)

        if not movimentos:
            mensagem = "Nenhum checklist finalizado ainda."
            if filtros_historico_ativos():
                mensagem = "Nenhum checklist encontrado com os filtros informados."
            if usando_cache:
                mensagem = "Sem internet e sem histórico salvo localmente para mostrar agora."
            historico_list.controls.append(
                ft.Container(padding=12, content=ft.Text(mensagem, color=ft.Colors.GREY_700))
            )
            page.update()
            return

        for mv in movimentos:
            status = (mv.get("status") or "-").upper()
            nome = mv.get("jardineiro_nome") or "-"
            sup = mv.get("supervisor_nome") or "-"
            dtc = formatar_data_br(mv.get("dt_coleta"))
            dte = formatar_data_br(mv.get("dt_entrega"))

            if status == "OK":
                badge_bg = ft.Colors.GREEN_600
            elif status == "REGULARIZADO":
                badge_bg = ft.Colors.AMBER_700
            elif status == "PENDENTE_SYNC":
                badge_bg = ft.Colors.BLUE_600
            else:
                badge_bg = ft.Colors.RED_600

            badge = ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=badge_bg,
                border_radius=999,
                content=ft.Text(status, color=ft.Colors.WHITE, size=11, weight="bold"),
            )

            titulo = f"#{mv['id']} - {nome}"
            if mv.get("offline_local_id"):
                titulo = f"OFFLINE - {nome}"

            def make_open(mv_local):
                def _open(e):
                    abrir_detalhe_movimento(mv_local)
                return _open

            historico_list.controls.append(
                ft.Container(
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                    ink=True,
                    on_click=make_open(mv),
                    content=ft.ResponsiveRow(
                        [
                            ft.Column(
                                [
                                    texto_card_historico(
                                        titulo,
                                        size=14,
                                        color=None,
                                        weight="bold",
                                        max_lines=2,
                                    ),
                                    texto_card_historico(f"Supervisor: {sup}"),
                                    texto_card_historico(f"Entrega: {dtc}"),
                                    texto_card_historico(f"Coleta: {dte}"),
                                ],
                                spacing=2,
                                col=historico_card_info_col,
                            ),
                            ft.Row(
                                [
                                    badge,
                                    ft.Icon(
                                        ft.Icons.CHEVRON_RIGHT,
                                        size=18,
                                        color=ft.Colors.GREY_600,
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.END,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                spacing=6,
                                col=historico_card_status_col,
                            ),
                        ],
                        spacing=8,
                        run_spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )

        page.update()

    historico_supervisor_switch.on_change = on_toggle_historico_supervisor
    filtro_pendentes.on_change = lambda e: render_historico(recarregar=False)
    filtro_nome_historico.on_change = lambda e: render_historico(recarregar=False)
    filtro_nome_historico_solicitacoes.on_change = lambda e: render_historico(recarregar=False)
    filtro_tipo_data_historico.on_change = lambda e: render_historico(recarregar=False)
    filtro_data_historico.on_change = on_change_filtro_data_historico
    historico_tipo_admin.on_change = lambda e: render_historico(recarregar=False)
    btn_atualizar_hist = ft.Button(
        "Atualizar",
        icon=ft.Icons.REFRESH,
        on_click=lambda e: render_historico(),
        style=estilo_botao_form,
        col=historico_botao_col,
    )
    btn_limpar_hist = ft.TextButton(
        "Limpar filtros",
        icon=ft.Icons.CLEAR_ALL,
        on_click=limpar_filtros_historico,
        style=estilo_botao_form,
        col=historico_limpar_col,
    )
    btn_limpar_hist_solicitacoes = ft.TextButton(
        "Limpar busca",
        icon=ft.Icons.CLEAR_ALL,
        on_click=limpar_filtros_historico,
        style=estilo_botao_form,
        col=historico_limpar_col,
    )
    historico_filtros_movimentos.controls = [
        ft.ResponsiveRow([filtro_nome_historico], spacing=8, run_spacing=8),
        ft.ResponsiveRow(
            [filtro_tipo_data_historico, filtro_data_historico],
            spacing=8,
            run_spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        ft.ResponsiveRow(
            [filtro_pendentes, btn_limpar_hist],
            spacing=8,
            run_spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    ]
    historico_filtros_solicitacoes.controls = [
        ft.ResponsiveRow(
            [filtro_nome_historico_solicitacoes, btn_limpar_hist_solicitacoes],
            spacing=8,
            run_spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    ]

    historico_view = criar_aba_rolavel(
        [
            historico_header,
            ft.Divider(),
            ft.ResponsiveRow(
                [historico_tipo_admin, btn_atualizar_hist],
                spacing=8,
                run_spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                visible=True,
            ),
            historico_filtros_movimentos,
            historico_filtros_solicitacoes,
            ft.Divider(),
            historico_list,
        ],
    )

    # ============================================================
    # AJUDA (por aba)
    # ============================================================
    aba_atual = {"key": "coleta"}  # default

    help_map = {
        "ferramentas": [
            "🛠 Ferramentas (somente ADMIN)",
            "",
            "1) Digite o NOME da ferramenta",
            "2) (Opcional) Digite a CATEGORIA",
            "3) Clique em ADICIONAR",
            "4) Para não aparecer mais na coleta, clique em DESATIVAR (botão vermelho)",
            "5) Para voltar a usar, clique em REATIVAR (botão verde, com 'Mostrar inativas')",
            "6) Use 'Mostrar inativas' para visualizar as desativadas",
            "",
            "Importar por Excel:",
            "1) Clique em 'Criar planilha modelo'",
            "2) Preencha a planilha nas colunas: nome e categoria e quantidade total",
            "3) Salve o arquivo",
            "4) Cole o caminho completo de onde se encontra o arquivo no campo definido",
            "5) Clique em 'Importar Excel'",
            "",
            "No Android:",
            "• Cadastre as ferramentas manualmente pelo app",
        ],
        "usuarios": [
            "👤 Usuários (somente ADMIN)",
            "",
            "Criar usuário:",
            "1) Digite um usuário (ex: supervisor1).",
            "2) Digite uma senha com no mínimo 4 caracteres.",
            "3) Escolha o tipo de acesso: ADMIN, SUPERVISOR ou JARDINEIRO.",
            "4) Clique em 'Criar usuário'.",
            "",
            "Editar usuário existente:",
            "1) Na lista, cada card mostra nome, perfil atual, status, senha e lápis.",
            "2) Clique no lápis para abrir o modo edição daquele usuário.",
            "3) Altere nome e/ou perfil.",
            "4) Clique em 'Salvar' para confirmar ou 'Cancelar' para descartar.",
            "5) O campo de perfil fica escondido até clicar no lápis para evitar troca acidental.",
            "",
            "Senha e status:",
            "1) Use 'Redefinir senha' apenas quando precisar trocar a senha de recuperação.",
            "2) Use o switch 'Ativo/Inativo' para bloquear ou liberar login.",
            "",
            "Proteção:",
            "1) Apenas ADMIN gerencia usuários.",
            "2) O usuário padrão 'admin' é protegido e não pode ser editado, desativado ou ter senha alterada.",
        ],
        "coleta": [
            "🚚 Entrega",
            "",
            "Entrega nova:",
            "1) Digite o nome do jardineiro.",
            "2) Clique em 'Iniciar entrega'.",
            "3) Pesquise a ferramenta digitando o nome e clicando em 'Pesquisar'.",
            "4) Ajuste as quantidades entregues (+ / -).",
            "5) Clique em 'Encerrar entrega' para confirmar a entrega.",
            "6) A auditoria registra quem iniciou e quem finalizou a entrega.",
            "",
            "Regras:",
            "1) O sistema não deixa entregar acima do disponível em estoque.",
            "2) Um jardineiro não pode abrir outra entrega sem fechar a atual.",
            "",
            "Retomar entrega:",
            "1) Selecione a entrega no dropdown.",
            "2) Clique em 'Carregar' para continuar a marcação.",
            "",
            "Editar pedido:",
            "1) Use 'Editar Pedido' para alterar ferramentas de uma entrega já aberta.",
            "2) Depois de ajustar, clique em 'Encerrar entrega' para salvar.",
            "3) Quando for uma edição real, o histórico registra 'Pedido editado'.",
        ],
        "entrega": [
            "📦 Coleta",
            "",
            "Coleta/devolução:",
            "1) Selecione a entrega aberta no dropdown.",
            "2) Clique em 'Carregar'.",
            "3) Ajuste as quantidades coletadas/devolvidas (+ / -).",
            "4) Clique em 'Salvar Coleta' para salvar uma devolução parcial.",
            "5) Clique em 'Finalizar' para fechar o checklist.",
            "6) A auditoria registra quem iniciou/salvou a coleta e quem finalizou.",
            "",
            "Pendência:",
            "1) Se devolver menos do que pegou, informe a observação/justificativa.",
            "2) Quando houver falta, um alerta é gerado para os administradores.",
            "",
            "Reabrir entrega:",
            "1) Use 'Reabrir Entrega' quando o pedido precisar voltar para Entr.",
            "2) O mesmo movimento volta para edição, sem criar nova solicitação ou novo ID.",
            "3) Depois de editar em Entr., encerre novamente para voltar para Col.",
        ],
        "historico": [
            "📜 Histórico",
            "",
            "1) Veja checklists finalizados (OK / PENDENTE / REGULARIZADO)",
            "2) Clique em um item para abrir os detalhes",
            "3) Se estiver FALTANDO, clique em 'Regularizar'",
            "4) Itens REGULARIZADOS ficam marcados em laranja",
            "5) O ADMIN pode liberar ou bloquear essa aba para supervisores no switch do topo",
            "",
            "Filtro:",
            "• 'Mostrar apenas pendentes' exibe só os que faltam itens",
        ],
        "historico": [
            "Historico",
            "",
            "1) Aqui voce ve os checklists que ja foram encerrados.",
            "2) Toque em um item da lista para abrir os detalhes.",
            "",
            "O que aparece nos detalhes:",
            "1) Nome do jardineiro.",
            "2) Nome do supervisor.",
            "3) Data de entrega e data de coleta.",
            "4) Observacao, quando existir.",
            "5) Lista das ferramentas e o status de cada uma.",
            "",
            "Filtros:",
            "1) 'Filtrar por nome' procura por jardineiro ou supervisor.",
            "2) Em 'Tipo da data', escolha se quer buscar por Coleta ou Entrega.",
            "3) Em 'Filtrar por data', digite a data e a barra entra sozinha.",
            "4) 'Mostrar apenas pendentes' mostra so os checklists com falta.",
            "5) 'Atualizar' recarrega a lista.",
            "6) 'Limpar filtros' limpa a busca e mostra tudo de novo.",
            "",
            "Status:",
            "1) OK: tudo foi devolvido certo.",
            "2) PENDENTE: ainda falta ferramenta.",
            "3) REGULARIZADO: faltava algo, mas depois foi acertado.",
            "4) PENDENTE_SYNC: foi finalizado offline e ainda falta sincronizar.",
            "",
            "Importante:",
            "1) So o ADMIN pode regularizar item faltando.",
            "2) O ADMIN tambem pode liberar ou bloquear essa aba para os supervisores no botao do topo.",
        ],
    }

    help_sync_map = {
        "ferramentas": [
            "Offline / Sync:",
            "1) Se a internet cair ao adicionar, ativar ou desativar, a ação pode ficar salva no aparelho.",
            "2) O número vermelho ao lado de 'Sync' mostra quantas pendências offline existem.",
            "3) Quando a internet voltar, toque em 'Sync' no topo da tela.",
            "4) Aguarde a mensagem de confirmação. Se ainda houver pendência, toque de novo.",
            "5) A lista completa depende de internet ou de cache salvo antes.",
        ],
        "usuarios": [
            "Offline / Sync:",
            "1) Se a internet cair ao criar usuário, editar perfil/nome ou alterar 'Ativo', a ação pode ficar pendente no aparelho.",
            "2) O número vermelho ao lado de 'Sync' mostra quantas pendências offline existem.",
            "3) Quando a internet voltar, toque em 'Sync' para enviar as alterações.",
            "4) Redefinição de senha precisa internet na hora para valer no login.",
            "5) O login não funciona offline: para entrar no app é preciso internet.",
            "6) Se essa tela abrir sem rede, ela mostra o que estiver salvo em cache local.",
        ],
        "coleta": [
            "Offline / Sync:",
            "1) Se faltar internet durante a entrega, os dados podem ser salvos no aparelho.",
            "2) Termine a marcação normalmente e confira se apareceu número vermelho ao lado de 'Sync'.",
            "3) Quando a internet voltar, toque em 'Sync' para enviar a entrega ao servidor.",
            "4) Se você fechar e abrir o app, a pendência continua guardada para sincronizar depois.",
            "5) Depois do sync, a entrega segue normalmente para a próxima etapa.",
            "6) Eventos de auditoria da entrega offline aparecem no histórico depois da sincronização.",
        ],
        "entrega": [
            "Offline / Sync:",
            "1) 'Salvar coleta' e 'Finalizar' também podem ficar salvos offline no aparelho.",
            "2) O número vermelho ao lado de 'Sync' mostra quantas ações ainda faltam enviar.",
            "3) Quando a internet voltar, toque em 'Sync' para mandar a coleta ou a finalização.",
            "4) Se você finalizou offline, o fechamento no servidor acontece só depois do sync.",
            "5) Se ainda restar pendência depois do primeiro toque, toque em 'Sync' novamente.",
            "6) A auditoria de coleta/finalização offline fica visível após sincronizar e atualizar o histórico.",
        ],
        "historico": [
            "Offline / Sync:",
            "1) Finalizações feitas offline podem aparecer aqui como pendentes de sincronização.",
            "2) O botão 'Sync' no topo envia essas pendências quando a internet voltar.",
            "3) O número vermelho ao lado de 'Sync' mostra o que ainda falta enviar.",
            "4) Depois do sync, atualize a tela para ver o status final já confirmado pelo servidor.",
            "5) Se não houver internet nem cache salvo, algumas informações antigas podem não aparecer.",
        ],
        "historico": [
            "Offline / Sync:",
            "1) Se o checklist for finalizado sem internet, ele pode aparecer como PENDENTE_SYNC.",
            "2) Quando a internet voltar, toque em 'Sync' no topo.",
            "3) O numero vermelho ao lado de 'Sync' mostra quantas pendencias ainda faltam enviar.",
            "4) Depois do sync, toque em 'Atualizar' para ver o status mais novo.",
            "5) Se estiver sem internet, o app tenta mostrar o historico salvo neste aparelho.",
            "6) Se nao houver internet nem cache salvo, parte do historico pode nao aparecer.",
        ],
    }
    help_map["solicitacoes"] = [
        "Solicitacoes para analisar",
        "",
        "1) Revise quem fez o pedido, local / obra e data da solicitacao.",
        "2) Toque em 'Detalhes' para conferir os itens antes da decisao.",
        "3) Use 'Aprovar' quando o pedido puder virar uma entrega/checklist.",
        "4) Ao aprovar, o sistema registra quem aprovou e cria a entrega para a aba Entr.",
        "5) Use 'Cancelar' quando o pedido nao puder seguir e informe o motivo.",
        "6) Depois da analise, o pedido some desta aba e vai para o historico de solicitacoes.",
    ]
    help_map["solicitacao"] = [
        "Solicitacao",
        "",
        "1) Toque em 'Iniciar solicitacao'.",
        "2) Informe o local / obra de destino.",
        "3) Escolha as ferramentas e ajuste as quantidades.",
        "4) Toque em 'Enviar solicitacao'.",
        "5) Depois do envio, a tela fecha sozinha e mostra uma confirmacao.",
        "6) Quando o pedido for aprovado, ele vira uma entrega/checklist para o supervisor.",
        "7) Se quiser desistir antes de enviar, toque em 'Fechar'.",
    ]
    help_map["historico_solicitacoes"] = [
        "Meus pedidos",
        "",
        "1) Aqui aparecem as solicitacoes feitas pelo jardineiro.",
        "2) Toque em um pedido para abrir os detalhes.",
        "3) Quando o pedido for aprovado, ele vira um checklist/entrega para o supervisor.",
        "",
        "Status da solicitacao:",
        "1) SOLICITADA: pedido enviado e aguardando analise.",
        "2) CONVERTIDA: pedido aprovado e transformado em entrega/checklist.",
        "3) CANCELADA: pedido recusado; veja o motivo quando ele foi informado.",
        "4) EXPIRADA: o prazo do pedido terminou sem seguir adiante.",
        "",
        "Importante:",
        "1) 'Observacao da analise' mostra ajustes feitos por admin ou supervisor.",
    ]
    help_map["historico"] = [
        "Historico",
        "",
        "1) Aqui aparecem os checklists que ja foram encerrados.",
        "2) Use os filtros por nome, data e pendencia para localizar mais rapido.",
        "3) Toque em um item da lista para abrir os detalhes.",
        "4) Nos detalhes, veja ferramentas, observacao e a seção Auditoria.",
        "",
        "Status do checklist finalizado:",
        "1) OK: tudo foi devolvido corretamente e o checklist foi fechado sem pendencia.",
        "2) PENDENTE: faltou ferramenta ou quantidade na devolucao.",
        "3) REGULARIZADO: havia pendencia, mas ela foi corrigida depois.",
        "4) PENDENTE_SYNC: o checklist foi finalizado offline e ainda espera sincronizacao.",
        "",
        "Auditoria:",
        "1) Mostra eventos em ordem, com data/hora e usuario responsavel.",
        "2) Eventos novos incluem aprovacao, entrega iniciada/finalizada, pedido reaberto/editado, coleta iniciada/finalizada e regularizacao.",
        "3) O campo 'Supervisor' continua aparecendo por compatibilidade, mas a Auditoria e o local correto para ver quem fez cada acao.",
        "4) Movimentos antigos podem aparecer sem eventos estruturados.",
        "",
        "Importante:",
        "1) So o ADMIN pode regularizar item faltando.",
        "2) O ADMIN tambem pode liberar ou bloquear essa aba para supervisores no topo.",
    ]
    help_map["historico_solicitacoes_admin"] = [
        "Historico de solicitacoes",
        "",
        "1) Selecione 'Historico de solicitacoes' no campo 'Exibir'.",
        "2) Use a busca por nome para localizar jardineiro, aprovador ou cancelador mais rapido.",
        "3) Aqui aparecem os pedidos ja analisados.",
        "4) Para ver a auditoria do checklist criado, volte para 'Checklists concluidos' e abra o movimento.",
        "",
        "Status da solicitacao:",
        "1) CONVERTIDA: o pedido foi aprovado e virou uma entrega/checklist.",
        "2) CANCELADA: o pedido foi recusado; veja o motivo no detalhe.",
        "3) EXPIRADA: o pedido perdeu o prazo e nao seguiu adiante.",
        "4) SOLICITADA: enquanto ainda aguarda analise, fica na aba 'Solicitacoes'.",
        "",
        "Importante:",
        "1) Toque em um item para abrir local, itens e observacoes da analise.",
        "2) Se a lista nao carregar, toque em 'Atualizar'.",
        "3) Se aparecer aviso de backend desatualizado, publique ou reinicie o backend.",
    ]
    help_sync_map["solicitacoes"] = [
        "Offline / Sync:",
        "1) A aprovacao ou cancelamento precisa internet para gravar no servidor.",
        "2) Se a conexao falhar, toque em 'Sync' e confira a aba novamente.",
        "3) Os pedidos ja analisados aparecem no historico depois que o backend confirma a mudanca.",
        "4) A auditoria da aprovacao aparece no movimento criado, dentro do historico de checklists.",
    ]
    help_sync_map["solicitacao"] = [
        "Offline / Sync:",
        "1) O envio da solicitacao precisa internet para confirmar no servidor.",
        "2) Se a internet falhar, confira o botao 'Sync' e tente novamente depois.",
        "3) A confirmacao na tela so vale quando o pedido foi aceito pela API.",
    ]
    help_sync_map["historico_solicitacoes"] = [
        "Offline / Sync:",
        "1) O historico depende do servidor para trazer os status mais novos.",
        "2) Se o app estiver sem internet, alguns pedidos podem nao aparecer atualizados.",
        "3) Toque em 'Sync' e depois volte na tela para conferir novamente.",
    ]
    help_sync_map["historico"] = [
        "Offline / Sync:",
        "1) Em 'Checklists concluidos', registros offline podem aparecer como PENDENTE_SYNC.",
        "2) Em 'Historico de solicitacoes', a lista depende do backend atualizado.",
        "3) Toque em 'Atualizar' depois do Sync para recarregar os dados.",
        "4) A seção Auditoria depende do servidor; eventos offline aparecem depois que a pendencia for sincronizada.",
        "5) Movimentos antigos sem auditoria estruturada continuam abrindo normalmente.",
    ]
    help_sync_map["historico_solicitacoes_admin"] = help_sync_map["historico"]

    help_title = ft.Text("", size=18, weight="bold")
    help_body = ft.Column([], tight=True, spacing=6, scroll=ft.ScrollMode.AUTO)

    def fechar_ajuda(e=None):
        dlg_help.open = False
        page.update()

    dlg_help = ft.AlertDialog(
        modal=True,
        title=help_title,
        content=ft.Container(content=help_body, width=520, height=520),
        actions=[ft.TextButton("Fechar", on_click=fechar_ajuda)],
    )

    if dlg_help not in page.overlay:
        page.overlay.append(dlg_help)

    def abrir_ajuda(e=None):
        key = aba_atual.get("key", "coleta")
        if key == "historico" and modo_historico_admin_solicitacoes():
            key = "historico_solicitacoes_admin"
        linhas = list(help_map.get(key, ["Ajuda", "", "Sem instruções para esta aba."]))
        sync_linhas = help_sync_map.get(key, [])
        if sync_linhas:
            linhas.extend([""] + sync_linhas)

        help_title.value = linhas[0] if linhas else "Ajuda"
        help_body.controls.clear()
        for linha in linhas[1:]:
            if linha.strip() == "":
                help_body.controls.append(ft.Divider())
            else:
                help_body.controls.append(ft.Text(linha))

        dlg_help.open = True
        page.update()

    btn_help = ft.IconButton(icon=ft.Icons.ERROR_OUTLINE, tooltip="Ajuda da tela", on_click=abrir_ajuda)

    # ============================================================
    # Montar app após login (ADMIN vs SUPERVISOR)
    # ============================================================
    def montar_app_pos_login():
        parar_auto_refresh_solicitacoes()
        parar_auto_refresh_telas()
        page.controls.clear()
        with navegacao_loading_lock:
            navegacao_loading_state["ativo"] = False
            navegacao_loading_state["overlay"] = None
            navegacao_loading_state["texto"] = None
            navegacao_loading_state["nav"] = None
        carregar_config_historico_supervisor()
        atualizar_controle_historico_supervisor()
        aplicar_tema_visual(atualizar=False)
        colors = get_theme_colors()
        dark = is_dark_mode()

        # libera botões travados após login
        btn_add_ferramenta.disabled = not is_admin()
        btn_importar_excel.disabled = not is_admin()
        btn_modelo_excel.disabled = not is_admin()

        page.appbar = ft.AppBar(
            title=ft.Container(
                expand=True,
                padding=ft.Padding.only(right=4),
                content=ft.Row(
                    [
                        ft.Image(
                            src="assets/logo_p_garden.png",
                            width=28,
                            height=28,
                        ),
                        ft.Text(
                            f"P. Garden - {usuario.get('username') or ''}",
                            size=16,
                            weight="bold",
                            color=colors["text"] if not is_dark_mode() else None,
                            max_lines=1,
                            no_wrap=True,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                    ],
                    spacing=8,
                    tight=True,
                ),
            ),
            center_title=False,
            bgcolor=colors["appbar_bg"],
            color=colors["text"] if not is_dark_mode() else None,
            actions=(
                [sync_badge, btn_sync, btn_revisar_pendencias_travadas]
                + ([btn_revisar_pendencias_legadas] if is_admin() else [])
                + [btn_help, btn_logout]
            ),
        )

        atualizar_badge_sync()

        main_content = ft.Container(expand=True)
        loading_navegacao_text = ft.Text(
            "Carregando...",
            size=16,
            weight="bold",
            color=colors["text_on_image"] if dark else colors["text"],
            text_align=ft.TextAlign.CENTER,
        )
        loading_navegacao_overlay = ft.Container(
            expand=True,
            visible=False,
            bgcolor=ft.Colors.with_opacity(0.38, ft.Colors.BLACK),
            alignment=ft.Alignment(0, 0),
            content=ft.Container(
                width=260,
                padding=24,
                border_radius=18,
                bgcolor=(
                    ft.Colors.with_opacity(0.9, "#0f1720")
                    if dark
                    else ft.Colors.with_opacity(0.96, ft.Colors.WHITE)
                ),
                border=None if dark else ft.Border.all(1, colors["card_border"]),
                content=ft.Column(
                    [
                        ft.ProgressRing(width=34, height=34, stroke_width=3),
                        loading_navegacao_text,
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=14,
                    tight=True,
                ),
            ),
        )
        with navegacao_loading_lock:
            navegacao_loading_state["overlay"] = loading_navegacao_overlay
            navegacao_loading_state["texto"] = loading_navegacao_text

        content = ft.Stack(
            [
                ft.Container(
                    expand=True,
                    image=ft.DecorationImage(
                        src="assets/logo_p_garden.png",
                        fit="cover",
                        opacity=0.07,
                    ),
                    bgcolor=colors["background"],
                ),
                ft.Container(
                    expand=True,
                    bgcolor=colors["background_overlay"],
                ),
                main_content,
                loading_navegacao_overlay,
            ],
            expand=True,
        )

        page.add(content)

        Destination = getattr(ft, "NavigationBarDestination", None) or getattr(ft, "NavigationDestination")
        solicitacao_nav_destinations.clear()
        solicitacao_nav_badges.clear()

        def destino_solicitacoes_menu():
            destino = Destination(
                icon=criar_icone_solicitacoes_menu(),
                label="Solic.",
            )
            solicitacao_nav_destinations.append(destino)
            return destino

        def go_admin(i: int):
            if not navegacao_tabs_lock.acquire(blocking=False):
                return

            def abrir_aba_admin():
                if i == 0:
                    aba_atual["key"] = "ferramentas"
                    main_content.content = ferramentas_view
                    page.update()
                    render_ferramentas()
                elif i == 1:
                    aba_atual["key"] = "usuarios"
                    main_content.content = usuarios_view
                    page.update()
                    render_usuarios()
                elif i == 2:
                    aba_atual["key"] = "solicitacoes"
                    main_content.content = solicitacoes_pendentes_view
                    page.update()
                    render_solicitacoes_pendentes()
                elif i == 3:
                    aba_atual["key"] = "coleta"
                    main_content.content = coleta_view
                    page.update()
                    render_coleta()
                elif i == 4:
                    aba_atual["key"] = "entrega"
                    main_content.content = entrega_view
                    page.update()
                    render_dropdown_entrega_abertos()
                    render_lista_entrega()
                else:
                    aba_atual["key"] = "historico"
                    main_content.content = historico_view
                    page.update()
                    render_historico()
                sincronizar_auto_refresh_solicitacoes()
                page.update()

            try:
                executar_com_loading("Carregando...", abrir_aba_admin)
            except Exception as ex:
                print(f"Erro ao abrir aba admin {i}: {ex}")
                toast("Não foi possível abrir essa aba agora.", error=True)
            finally:
                navegacao_tabs_lock.release()

        def go_supervisor(i: int):
            if not navegacao_tabs_lock.acquire(blocking=False):
                return

            def abrir_aba_supervisor():
                permissao_anterior = supervisor_pode_ver_historico()
                permissao_atual = carregar_config_historico_supervisor()
                atualizar_controle_historico_supervisor()

                if permissao_atual != permissao_anterior:
                    montar_app_pos_login()
                    return

                if i == 0:
                    aba_atual["key"] = "solicitacoes"
                    main_content.content = solicitacoes_pendentes_view
                    page.update()
                    render_solicitacoes_pendentes()
                elif i == 1:
                    aba_atual["key"] = "coleta"
                    main_content.content = coleta_view
                    page.update()
                    render_coleta()
                elif i == 2:
                    aba_atual["key"] = "entrega"
                    main_content.content = entrega_view
                    page.update()
                    render_dropdown_entrega_abertos()
                    render_lista_entrega()
                else:
                    aba_atual["key"] = "historico"
                    main_content.content = historico_view
                    page.update()
                    render_historico()
                sincronizar_auto_refresh_solicitacoes()
                page.update()

            try:
                executar_com_loading("Carregando...", abrir_aba_supervisor)
            except Exception as ex:
                print(f"Erro ao abrir aba supervisor {i}: {ex}")
                toast("Não foi possível abrir essa aba agora.", error=True)
            finally:
                navegacao_tabs_lock.release()

        def go_jardineiro(i: int):
            if not navegacao_tabs_lock.acquire(blocking=False):
                return

            def abrir_aba_jardineiro():
                if i == 0:
                    aba_atual["key"] = "solicitacao"
                    main_content.content = solicitacao_view
                    page.update()
                    atualizar_visibilidade_fluxo_solicitacao()
                    if solicitacao_fluxo_state["ativo"]:
                        render_lista_ferramentas_solicitacao()
                else:
                    aba_atual["key"] = "historico_solicitacoes"
                    main_content.content = historico_solicitacoes_view
                    page.update()
                    render_historico_solicitacoes()
                sincronizar_auto_refresh_solicitacoes()
                page.update()

            try:
                executar_com_loading("Carregando...", abrir_aba_jardineiro)
            except Exception as ex:
                print(f"Erro ao abrir aba jardineiro {i}: {ex}")
                toast("Não foi possível abrir essa aba agora.", error=True)
            finally:
                navegacao_tabs_lock.release()

        if usuario.get("role") == "ADMIN":
            nav = ft.NavigationBar(
                selected_index=0,
                bgcolor=colors["nav_bg"],
                indicator_color=colors["nav_indicator"],
                destinations=[
                    Destination(icon=ft.Icons.HANDYMAN, label="Ferr."),
                    Destination(icon=ft.Icons.PEOPLE, label="Usu."),
                    destino_solicitacoes_menu(),
                    Destination(icon=ft.Icons.LOGOUT, label="Entr."),
                    Destination(icon=ft.Icons.LOGIN, label="Col."),
                    Destination(icon=ft.Icons.HISTORY, label="Hist."),
                ],
                label_padding=ft.Padding.only(top=2),
                on_change=lambda e: go_admin(e.control.selected_index),
            )
            with navegacao_loading_lock:
                navegacao_loading_state["nav"] = nav
            page.add(nav)
            atualizar_badge_solicitacoes_pendentes(atualizar=False)
            go_admin(0)

        elif usuario.get("role") == "SUPERVISOR":
            destinos_supervisor = [
                destino_solicitacoes_menu(),
                Destination(icon=ft.Icons.LOGOUT, label="Entr."),
                Destination(icon=ft.Icons.LOGIN, label="Col."),
            ]

            if supervisor_pode_ver_historico():
                destinos_supervisor.append(
                    Destination(icon=ft.Icons.HISTORY, label="Hist.")
                )

            nav = ft.NavigationBar(
                selected_index=0,
                bgcolor=colors["nav_bg"],
                indicator_color=colors["nav_indicator"],
                destinations=destinos_supervisor,
                label_padding=ft.Padding.only(top=2),
                on_change=lambda e: go_supervisor(e.control.selected_index),
            )
            with navegacao_loading_lock:
                navegacao_loading_state["nav"] = nav
            page.add(nav)
            atualizar_badge_solicitacoes_pendentes(atualizar=False)
            go_supervisor(0)

        else:
            nav = ft.NavigationBar(
                selected_index=0,
                bgcolor=colors["nav_bg"],
                indicator_color=colors["nav_indicator"],
                destinations=[
                    Destination(icon=ft.Icons.ASSIGNMENT_ADD, label="Solicitar"),
                    Destination(icon=ft.Icons.HISTORY, label="Pedidos"),
                ],
                label_padding=ft.Padding.only(top=2),
                on_change=lambda e: go_jardineiro(e.control.selected_index),
            )
            with navegacao_loading_lock:
                navegacao_loading_state["nav"] = nav
            page.add(nav)
            go_jardineiro(0)

        iniciar_auto_refresh_telas()
        page.update()

    # ============================================================
    # Login handler
    # ============================================================
    def atualizar_status_login(
        msg: str = "",
        carregando: bool = False,
        erro: bool = False,
        *,
        session_id: int | None = None,
        force: bool = False,
    ):
        if session_id is not None and not force and not _is_login_session_active(session_id):
            return
        with login_ui_lock:
            login_status.value = msg
            login_status.color = ft.Colors.RED_600 if erro and not is_dark_mode() else (
                ft.Colors.RED_200 if erro else get_theme_colors()["text_muted"]
            )
            login_progress.visible = bool(carregando)
            page.update()

    def travar_login(
        travado: bool,
        *,
        session_id: int | None = None,
        force: bool = False,
    ):
        if session_id is not None and not force and not _is_login_session_active(session_id):
            return
        with login_ui_lock:
            btn_login.disabled = bool(travado)
            login_user.disabled = bool(travado)
            login_pass.disabled = bool(travado)
            lembrar_login.disabled = bool(travado)
            login_progress.visible = bool(travado)
            page.update()

    def do_login(e):
        session_id = _start_login_session()
        if session_id is None:
            _log_login("disparo ignorado | motivo=tentativa já em andamento")
            return

        username = (login_user.value or "").strip()
        senha = (login_pass.value or "").strip()
        _log_login(f"login iniciado | sessao={session_id} usuario={username}")

        def login_attempt_callback(attempt, total):
            if not _is_login_session_active(session_id):
                return
            _log_login(f"tentativa número {attempt}/{total} | sessao={session_id}")

        def login_retry_callback(attempt, total, ex, delay):
            if not _is_login_session_active(session_id):
                return
            _log_login(
                f"tentativa número {attempt}/{total} falhou | sessao={session_id} "
                f"erro={ex.__class__.__name__} retry_em={delay}s"
            )
            atualizar_status_login(
                repo.FRIENDLY_RETRY_MESSAGE,
                carregando=True,
                session_id=session_id,
            )

        def login_failover_callback(from_label, to_label):
            if not _is_login_session_active(session_id):
                return
            _log_login(
                f"failover acionado | sessao={session_id} de={from_label} para={to_label}"
            )
            if from_label == "primário" and to_label == "fallback":
                atualizar_status_login(
                    "Servidor principal indisponível. Tentando servidor reserva...",
                    carregando=True,
                    session_id=session_id,
                )

        def login_worker():
            final_state = "desconhecido"
            try:
                u = autenticar(
                    username,
                    senha,
                    on_attempt=login_attempt_callback,
                    on_retry=login_retry_callback,
                    on_failover=login_failover_callback,
                )

                if not _is_login_session_active(session_id):
                    _log_login(
                        f"resposta tardia ignorada | sessao={session_id} estado_ativo_foi_alterado"
                    )
                    final_state = "resposta_tardia_ignorada"
                    return

                try:
                    u = validar_resposta_login(u)
                except LoginResponseIncompatibleError:
                    repo.set_auth_context(None)
                    raise

                _log_login(
                    f"resposta recebida | sessao={session_id} usuario_id={u['id']} "
                    f"role={u['role']}"
                )

                usuario["id"] = u["id"]
                usuario["username"] = u["username"]
                usuario["role"] = u["role"]
                repo.set_auth_context(u)
                salvar_preferencia_login()

                atualizar_status_login(
                    "Carregando dados iniciais...",
                    carregando=True,
                    session_id=session_id,
                )

                if not _mark_navigation_once(session_id):
                    _log_login(
                        f"navegação ignorada | sessao={session_id} motivo=já executada ou sessão inativa"
                    )
                    final_state = "navegacao_ignorada"
                    return

                _log_login(f"sucesso final | sessao={session_id} usuario={usuario['username']}")
                _log_login(f"navegação executada | sessao={session_id}")
                montar_app_pos_login()
                toast(f"Bem-vindo {usuario['username']} ({usuario['role']})")
                final_state = "sucesso_com_navegacao"

            except repo.TemporaryConnectionError as ex:
                if not _is_login_session_active(session_id):
                    _log_login(
                        f"falha tardia ignorada | sessao={session_id} erro={ex.__class__.__name__}"
                    )
                    final_state = "falha_tardia_ignorada"
                    return
                _log_login(
                    f"falha final | sessao={session_id} tipo=TemporaryConnectionError msg={repo.FRIENDLY_CONNECTION_ERROR}"
                )
                atualizar_status_login(
                    repo.FRIENDLY_CONNECTION_ERROR,
                    carregando=False,
                    erro=True,
                    session_id=session_id,
                )
                toast(repo.FRIENDLY_CONNECTION_ERROR, error=True)
                final_state = "falha_conexao"
            except Exception as ex:
                if not _is_login_session_active(session_id):
                    _log_login(
                        f"falha tardia ignorada | sessao={session_id} erro={ex.__class__.__name__}"
                    )
                    final_state = "falha_tardia_ignorada"
                    return
                msg = str(ex) or "Falha no login."
                _log_login(f"falha final | sessao={session_id} tipo={ex.__class__.__name__} msg={msg}")
                atualizar_status_login(
                    msg,
                    carregando=False,
                    erro=True,
                    session_id=session_id,
                )
                toast(msg, error=True)
                final_state = "falha_geral"
            finally:
                if _close_login_session(session_id, final_state):
                    if page.controls and page.controls[0] == login_view:
                        resetar_estado_login(atualizar=True)
                    else:
                        resetar_estado_login(atualizar=False)

        atualizar_status_login(
            "Conectando ao servidor...",
            carregando=True,
            session_id=session_id,
        )
        travar_login(True, session_id=session_id)
        page.run_thread(login_worker)

    def aplicar_tema_visual(atualizar: bool = True):
        colors = get_theme_colors()
        dark = is_dark_mode()
        page.bgcolor = colors["page_bg"]

        login_background.bgcolor = colors["login_bg"]
        login_background.image.opacity = 0.2
        login_overlay.bgcolor = colors["login_overlay"]
        login_card.bgcolor = colors["card_bg"]
        login_card.border = None if dark else ft.Border.all(1, colors["card_border"])

        for text_control in (login_title_bemvindo, login_title_login):
            text_control.color = None if dark else colors["text"]
        login_subtitle.color = ft.Colors.GREY_400 if dark else colors["text_muted"]
        api_info.color = ft.Colors.GREY_500 if dark else colors["text_muted"]
        lembrar_login.label_style = None if dark else ft.TextStyle(color=colors["text"])
        login_status.color = colors["text_muted"]

        inputs = [
            excel_path,
            login_user,
            login_pass,
            nome_ferr,
            cat_ferr,
            qtd_total_ferr,
            editar_qtd_ferr_nome_input,
            editar_qtd_ferr_categoria_input,
            editar_qtd_ferr_input,
            novo_user,
            nova_senha,
            novo_role,
            reset_senha_input,
            solicitacao_obs_obra,
            solicitacao_busca,
            jardineiro_nome,
            busca_coleta,
            dropdown_abertos,
            obs_entrega,
            dropdown_entrega_abertos,
            historico_tipo_admin,
            filtro_nome_historico,
            filtro_nome_historico_solicitacoes,
            filtro_tipo_data_historico,
            filtro_data_historico,
        ]
        for control in inputs:
            themed_input_style(control)

        form_style = themed_button_style()
        for button in (
            btn_add_ferramenta,
            btn_importar_excel,
            btn_modelo_excel,
            btn_retomar,
            btn_editar_pedido,
            btn_pesquisar_coleta,
            btn_limpar_busca_coleta,
            btn_carregar_entrega,
            btn_salvar_entrega,
            btn_finalizar,
            btn_reabrir_entrega,
            btn_login,
        ):
            button.style = form_style

        excel_hint.color = ft.Colors.GREY_600 if dark else colors["text_muted"]
        editar_qtd_ferr_nome.color = ft.Colors.GREY_700 if dark else colors["text"]
        reset_senha_usuario.color = ft.Colors.GREY_700 if dark else colors["text"]
        show_inativas.label_style = None if dark else ft.TextStyle(color=colors["text"])

        if atualizar:
            page.update()

    def on_platform_brightness_change(e):
        aplicar_tema_visual(atualizar=False)
        if usuario.get("id"):
            montar_app_pos_login()
        else:
            page.update()

    page.on_platform_brightness_change = on_platform_brightness_change

    aplicar_tema_visual(atualizar=False)

    btn_login.on_click = do_login
    login_pass.on_submit = do_login

    # Tela inicial
    mostrar_login()


if __name__ == "__main__":
    ft.run(main)
