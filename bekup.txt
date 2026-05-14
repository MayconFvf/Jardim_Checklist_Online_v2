import flet as ft
from repo import (
    # Ferramentas
    listar_ferramentas,
    criar_ferramenta,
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
    # Auth / Users
    autenticar,
    criar_usuario,
    listar_usuarios,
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
import offline_queue as oq
import repo  # pra registrar callback
import json
import os
from openpyxl import Workbook


TZ_BR = timezone(timedelta(hours=-3))  # Brasil (ex.: São Paulo)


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


def main(page: ft.Page):
    page.title = "Checklist Jardinagem"
    page.padding = 16

    # -------------------------
    # Sessão do usuário logado
    # -------------------------
    usuario = {"id": None, "username": None, "role": None}

    def is_admin() -> bool:
        return usuario.get("role") == "ADMIN"

    # -------------------------
    # Helpers UI
    # -------------------------
    def toast(msg: str, error: bool = False):
        page.snack_bar = ft.SnackBar(
            content=ft.Text(msg),
            bgcolor=ft.Colors.RED_400 if error else ft.Colors.GREEN_500,
            open=True,
        )
        page.update()

    COLOR_PRIMARY = "#2563EB"
    COLOR_SUCCESS = "#16A34A"
    COLOR_NEUTRAL = "#475569"
    COLOR_INFO = "#0F766E"
    COLOR_WARNING = "#D97706"
    COLOR_DANGER = "#DC2626"
    COLOR_DISABLED_BG = "#CBD5E1"
    COLOR_DISABLED_FG = "#64748B"

    def build_button_style(
        bg_color: str,
        fg_color: str = ft.Colors.WHITE,
        *,
        compact: bool = False,
        elevation: int = 2,
    ) -> ft.ButtonStyle:
        return ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: bg_color,
                ft.ControlState.DISABLED: COLOR_DISABLED_BG,
            },
            color={
                ft.ControlState.DEFAULT: fg_color,
                ft.ControlState.DISABLED: COLOR_DISABLED_FG,
            },
            icon_color={
                ft.ControlState.DEFAULT: fg_color,
                ft.ControlState.DISABLED: COLOR_DISABLED_FG,
            },
            elevation={
                ft.ControlState.DEFAULT: elevation,
                ft.ControlState.PRESSED: 0,
                ft.ControlState.DISABLED: 0,
            },
            padding=ft.Padding.symmetric(
                horizontal=14 if compact else 18,
                vertical=10 if compact else 14,
            ),
            shape=ft.RoundedRectangleBorder(radius=14 if compact else 16),
        )

    def build_text_button_style(
        text_color: str,
        bg_color: str,
        *,
        compact: bool = False,
    ) -> ft.ButtonStyle:
        return ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: bg_color,
                ft.ControlState.DISABLED: "#E2E8F0",
            },
            color={
                ft.ControlState.DEFAULT: text_color,
                ft.ControlState.DISABLED: COLOR_DISABLED_FG,
            },
            icon_color={
                ft.ControlState.DEFAULT: text_color,
                ft.ControlState.DISABLED: COLOR_DISABLED_FG,
            },
            padding=ft.Padding.symmetric(
                horizontal=12 if compact else 16,
                vertical=10 if compact else 12,
            ),
            shape=ft.RoundedRectangleBorder(radius=14 if compact else 16),
        )

    def build_transparent_text_button_style(
        text_color: str,
        *,
        compact: bool = False,
    ) -> ft.ButtonStyle:
        return ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: "#00000000",
                ft.ControlState.DISABLED: "#00000000",
            },
            color={
                ft.ControlState.DEFAULT: text_color,
                ft.ControlState.DISABLED: "#7C8AA0",
            },
            icon_color={
                ft.ControlState.DEFAULT: text_color,
                ft.ControlState.DISABLED: "#7C8AA0",
            },
            overlay_color={
                ft.ControlState.HOVERED: "#1D4ED814",
                ft.ControlState.PRESSED: "#1D4ED820",
            },
            padding=ft.Padding.symmetric(
                horizontal=8 if compact else 12,
                vertical=8 if compact else 10,
            ),
            shape=ft.RoundedRectangleBorder(radius=14 if compact else 16),
        )

    def build_icon_button_style(
        icon_color: str,
        bg_color: str,
        *,
        compact: bool = True,
    ) -> ft.ButtonStyle:
        return ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: bg_color,
                ft.ControlState.DISABLED: "#E2E8F0",
            },
            icon_color={
                ft.ControlState.DEFAULT: icon_color,
                ft.ControlState.DISABLED: COLOR_DISABLED_FG,
            },
            padding=ft.Padding.symmetric(
                horizontal=8 if compact else 10,
                vertical=8 if compact else 10,
            ),
            shape=ft.RoundedRectangleBorder(radius=12 if compact else 14),
            icon_size=18 if compact else 20,
        )

    def build_ghost_button_style(
        fg_color: str,
        *,
        compact: bool = True,
    ) -> ft.ButtonStyle:
        return ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: "#00000000",
                ft.ControlState.DISABLED: "#00000000",
            },
            color={
                ft.ControlState.DEFAULT: fg_color,
                ft.ControlState.DISABLED: "#7C8AA0",
            },
            icon_color={
                ft.ControlState.DEFAULT: fg_color,
                ft.ControlState.DISABLED: "#7C8AA0",
            },
            elevation={
                ft.ControlState.DEFAULT: 0,
                ft.ControlState.PRESSED: 0,
                ft.ControlState.DISABLED: 0,
            },
            side={
                ft.ControlState.DEFAULT: ft.BorderSide(1, "#64748B"),
                ft.ControlState.DISABLED: ft.BorderSide(1, "#475569"),
            },
            padding=ft.Padding.symmetric(
                horizontal=10 if compact else 12,
                vertical=8 if compact else 10,
            ),
            shape=ft.RoundedRectangleBorder(radius=16 if compact else 18),
        )

    def build_stepper_icon_style() -> ft.ButtonStyle:
        return ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: "#00000000",
                ft.ControlState.DISABLED: "#00000000",
            },
            icon_color={
                ft.ControlState.DEFAULT: "#60A5FA",
                ft.ControlState.DISABLED: "#94A3B8",
            },
            side={
                ft.ControlState.DEFAULT: ft.BorderSide(1, "#3B82F680"),
                ft.ControlState.DISABLED: ft.BorderSide(1, "#94A3B840"),
            },
            elevation={
                ft.ControlState.DEFAULT: 0,
                ft.ControlState.PRESSED: 0,
                ft.ControlState.DISABLED: 0,
            },
            padding=ft.Padding.symmetric(horizontal=4, vertical=4),
            shape=ft.RoundedRectangleBorder(radius=999),
            icon_size=16,
        )

    def build_plain_icon_style(
        icon_color: str,
        *,
        compact: bool = True,
    ) -> ft.ButtonStyle:
        return ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: "#00000000",
                ft.ControlState.DISABLED: "#00000000",
            },
            icon_color={
                ft.ControlState.DEFAULT: icon_color,
                ft.ControlState.DISABLED: COLOR_DISABLED_FG,
            },
            padding=ft.Padding.symmetric(
                horizontal=4 if compact else 6,
                vertical=4 if compact else 6,
            ),
            shape=ft.RoundedRectangleBorder(radius=999),
            icon_size=18 if compact else 20,
        )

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

    def sync_pending():
        fila = oq.get_all(page)
        if not fila:
            toast("Nenhuma pendência para sincronizar.")
            return

        ok_count = 0
        fail_count = 0
        nova_fila = []

        for item in fila:
            try:
                ok, pendente = repo.sync_offline_item(item)
                if ok:
                    ok_count += 1
                else:
                    fail_count += 1
                    nova_fila.append(pendente or item)
            except Exception:
                fail_count += 1
                nova_fila.append(item)

        oq.set_all(page, nova_fila)

        pend = oq.count(page)
        if fail_count == 0:
            toast(f"Sincronizado ✅ ({ok_count} enviado). Pendências: {pend}")
        else:
            toast(
                f"Parcial: {ok_count} enviado, {fail_count} falharam. Pendências: {pend}",
                error=True,
            )

        atualizar_badge_sync()
        if usuario.get("id"):
            try:
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_historico()
            except Exception:
                pass

    btn_sync = ft.Button(
        "Sync",
        icon=ft.Icons.SYNC,
        on_click=lambda e: sync_pending(),
        style=build_ghost_button_style("#8FA4BF", compact=True),
    )
    sync_badge = ft.Container(
        content=ft.Text("", color=ft.Colors.WHITE, size=11, weight="bold"),
        bgcolor=ft.Colors.RED_600,
        border_radius=999,
        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        visible=False,
    )

    def atualizar_badge_sync():
        n = oq.count(page)
        sync_badge.visible = n > 0
        sync_badge.content.value = str(n) if n > 0 else ""
        btn_sync.disabled = n == 0
        page.update()

    def avisar_offline_profissional():
        toast(
            "Conexão instável. Sua ação foi salva no aparelho. "
            'Quando estiver com internet melhor, toque em "Sincronizar".',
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
            ui_cache_mem.pop(key, None)
            _save_ui_cache_file()

        if hasattr(page, "client_storage") and page.client_storage is not None:
            try:
                page.client_storage.remove(key)
            except Exception:
                pass

    def movimentos_prontos_para_coleta_ids() -> set[int]:
        bruto = cache_get("movimentos_prontos_para_coleta_ids", []) or []
        ids = set()
        if isinstance(bruto, (list, tuple, set)):
            for valor in bruto:
                try:
                    movimento_id = int(valor)
                except Exception:
                    continue
                if movimento_id > 0:
                    ids.add(movimento_id)
        return ids

    def salvar_movimentos_prontos_para_coleta(ids) -> list[int]:
        ids_norm = []
        for valor in ids or []:
            try:
                movimento_id = int(valor)
            except Exception:
                continue
            if movimento_id > 0:
                ids_norm.append(movimento_id)
        ids_norm = sorted(set(ids_norm))
        cache_set("movimentos_prontos_para_coleta_ids", ids_norm)
        return ids_norm

    def marcar_movimento_pronto_para_coleta(movimento_id: int):
        movimento_id = int(movimento_id or 0)
        if movimento_id <= 0:
            return
        ids = movimentos_prontos_para_coleta_ids()
        if movimento_id in ids:
            return
        ids.add(movimento_id)
        salvar_movimentos_prontos_para_coleta(ids)

    def desmarcar_movimento_pronto_para_coleta(movimento_id: int):
        movimento_id = int(movimento_id or 0)
        if movimento_id <= 0:
            return
        ids = movimentos_prontos_para_coleta_ids()
        if movimento_id not in ids:
            return
        ids.remove(movimento_id)
        salvar_movimentos_prontos_para_coleta(ids)

    def sincronizar_movimentos_prontos_para_coleta(abertos: list[dict]) -> set[int]:
        ids_abertos = set()
        for movimento in abertos or []:
            try:
                movimento_id = int(movimento.get("id") or 0)
            except Exception:
                continue
            if movimento_id > 0:
                ids_abertos.add(movimento_id)

        ids_prontos = movimentos_prontos_para_coleta_ids()
        ids_filtrados = {movimento_id for movimento_id in ids_prontos if movimento_id in ids_abertos}
        if ids_filtrados != ids_prontos:
            salvar_movimentos_prontos_para_coleta(ids_filtrados)
        return ids_filtrados

    def detectar_movimentos_prontos_para_coleta(abertos: list[dict]) -> set[int]:
        ids = set()
        for movimento in abertos or []:
            try:
                movimento_id = int(movimento.get("id") or 0)
            except Exception:
                continue
            if movimento_id <= 0:
                continue

            detalhe_movimento = cache_get(f"movimento_aberto_{movimento_id}", None)
            if not isinstance(detalhe_movimento, dict):
                try:
                    detalhe_movimento = carregar_movimento_aberto_cached(movimento_id)
                except Exception:
                    detalhe_movimento = {}

            try:
                solicitacao_id = int((detalhe_movimento or {}).get("solicitacao_id") or 0)
            except Exception:
                solicitacao_id = 0

            # Movimentos criados por solicitacao aprovada devem continuar
            # na aba inicial (botao "Entrega"), mesmo com itens pre-preenchidos.
            if solicitacao_id > 0:
                continue

            itens = None
            try:
                itens = listar_itens_movimento_cached(movimento_id)
            except Exception:
                itens = cache_get(f"itens_movimento_{movimento_id}", None)

            if not isinstance(itens, list):
                continue

            for item in itens:
                try:
                    qtd_coletada = int(item.get("qtd_coletada") or 0)
                except Exception:
                    qtd_coletada = 0
                if qtd_coletada > 0:
                    ids.add(movimento_id)
                    break
        return ids

    def resolver_movimentos_prontos_para_coleta(abertos: list[dict]) -> set[int]:
        ids_cache = sincronizar_movimentos_prontos_para_coleta(abertos)
        ids_detectados = detectar_movimentos_prontos_para_coleta(abertos)
        ids_resolvidos = set(ids_cache).union(ids_detectados)
        if ids_resolvidos != set(ids_cache):
            salvar_movimentos_prontos_para_coleta(ids_resolvidos)
        return ids_resolvidos

    def remover_movimento_aberto_do_cache(movimento_id: int):
        movimento_id = int(movimento_id or 0)
        if movimento_id <= 0:
            return

        movimentos = cache_get("movimentos_abertos", None)
        if isinstance(movimentos, list):
            filtrados = []
            alterado = False
            for movimento in movimentos:
                try:
                    atual_id = int((movimento or {}).get("id") or 0)
                except Exception:
                    atual_id = 0
                if atual_id == movimento_id:
                    alterado = True
                    continue
                filtrados.append(movimento)
            if alterado:
                cache_set("movimentos_abertos", filtrados)

        cache_set(f"movimento_aberto_{movimento_id}", None)

    def limpar_cache_movimentos_servidor():
        cache_set("movimentos_abertos", [])

        prefixos = (
            _cache_key("movimento_aberto_"),
            _cache_key("itens_movimento_"),
            _cache_key("itens_coletados_"),
        )
        for chave in list(ui_cache_mem.keys()):
            if any(str(chave).startswith(prefixo) for prefixo in prefixos):
                nome = str(chave).replace("ui_cache::", "", 1)
                cache_delete(nome)

    def nome_abriu_movimento(mv: dict) -> str:
        return str(mv.get("supervisor_nome") or "-")

    def nome_fechou_movimento(mv: dict) -> str:
        return str(mv.get("finalizado_por_nome") or mv.get("supervisor_nome") or "-")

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

    def item_kind(item: dict) -> str:
        return item.get("kind") or "http"

    def enfileirar_operacao_offline(item: dict, replace_predicate=None):
        fila = oq.get_all(page)
        if replace_predicate:
            fila = [existente for existente in fila if not replace_predicate(existente)]
        fila.append(item)
        oq.set_all(page, fila)
        atualizar_badge_sync()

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
            cache_set("movimentos_abertos", movimentos)
            return movimentos
        except Exception:
            cached = cache_get("movimentos_abertos", [])
            if cached:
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
            int(it.get("ferramenta_id")): int(it.get("qtd_coletada") or 0)
            for it in itens
            if int(it.get("qtd_coletada") or 0) > 0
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

    def existe_movimento_pendente_offline_para(nome: str) -> bool:
        nome_norm = (nome or "").strip().lower()
        if not nome_norm:
            return False

        for item in oq.get_all(page):
            if item_kind(item) != "movimento_create_with_items":
                continue
            if (item.get("jardineiro_nome") or "").strip().lower() == nome_norm:
                return True
        return False

    def offline_enqueue(payload: dict):
        oq.enqueue(page, payload)
        atualizar_badge_sync()

    repo.set_offline_queue_callback(offline_enqueue)

    def formatar_data_br(dt_str: str | None) -> str:
        return fmt_dt_br(dt_str) or "-"

    def criar_aba_rolavel(controles):
        return ft.Container(
            expand=True,
            padding=ft.Padding.only(bottom=24),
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
        expand=True,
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
        B: categoria (opcional)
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

            if erros == 0:
                toast(
                    f"Importação concluída ✅ Total: {total} | Importadas: {importadas} | Ignoradas: {ignoradas}"
                )
            else:
                toast(
                    f"Importação parcial: Total: {total} | Importadas: {importadas} | Ignoradas: {ignoradas} | Erros: {erros}",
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
    btn_login = ft.Button(
        "Entrar",
        icon=ft.Icons.LOGIN,
        style=build_button_style(COLOR_PRIMARY),
    )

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

    def mostrar_login():
        repo.set_auth_context(None)
        limpar_cache_movimentos_servidor()
        carregar_preferencia_login()
        page.appbar = None
        page.controls.clear()
        page.add(login_view)
        page.update()

    def logout(e=None):
        repo.set_auth_context(None)
        limpar_cache_movimentos_servidor()
        usuario["id"] = None
        usuario["username"] = None
        usuario["role"] = None
        mostrar_login()
        toast("Você saiu do sistema.")

    btn_logout = ft.IconButton(
        icon=ft.Icons.LOGOUT,
        tooltip="Sair",
        on_click=logout,
        style=build_ghost_button_style("#D6A5A5", compact=False),
    )

    from repo import API_BASE_URL

    api_info = ft.Text(
        f"API: {API_BASE_URL}",
        size=11,
        color=ft.Colors.GREY_500,
        selectable=True,
        text_align=ft.TextAlign.CENTER,
    )

    login_view = ft.Container(
        expand=True,
        content=ft.Stack(
            [
                # FUNDO
                ft.Container(
                    expand=True,
                    image=ft.DecorationImage(
                        src="assets/logo_p_garden.png",
                        fit="cover",
                        opacity=0.22,
                    ),
                    bgcolor="#0b1118",
                ),
                # CAMADA ESCURA LEVE
                ft.Container(
                    expand=True,
                    bgcolor="#00000022",
                ),
                # CARD CENTRAL
                ft.Container(
                    expand=True,
                    alignment=ft.Alignment(0, 0),
                    content=ft.Container(
                        width=420,
                        padding=30,
                        border_radius=20,
                        bgcolor="#0f1720cc",
                        content=ft.Column(
                            [
                                ft.Text(
                                    "Bem-vindo",
                                    size=32,
                                    weight="bold",
                                    text_align=ft.TextAlign.CENTER,
                                ),
                                ft.Text(
                                    "Login",
                                    size=28,
                                    weight="bold",
                                    text_align=ft.TextAlign.CENTER,
                                ),
                                ft.Text(
                                    "Entre para continuar.",
                                    size=14,
                                    color=ft.Colors.GREY_400,
                                    text_align=ft.TextAlign.CENTER,
                                ),
                                ft.Container(height=10),
                                api_info,
                                ft.Divider(),
                                login_user,
                                login_pass,
                                lembrar_login,
                                btn_login,
                            ],
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            tight=True,
                        ),
                    ),
                ),
                ft.Container(
                    expand=True,
                    alignment=ft.Alignment(0.97, 0.97),
                    ignore_interactions=True,
                    content=ft.Container(
                        padding=ft.Padding.only(right=14, bottom=12),
                        content=ft.Image(
                            src="assets/mydev_logo.png",
                            width=65,
                            fit="contain",
                            opacity=0.88,
                        ),
                    ),
                ),
            ],
            expand=True,
        ),
    )

    # ============================================================
    # VIEW: Ferramentas (CRUD)  [ADMIN]
    # ============================================================
    ferramentas_list = ft.Column(spacing=8)

    nome_ferr = ft.TextField(label="Nome da ferramenta", hint_text="Ex: Tesoura de poda", expand=True)
    cat_ferr = ft.TextField(label="Categoria (opcional)", hint_text="Ex: Corte, EPI, Limpeza", expand=True)
    qtd_total_ferr = ft.TextField(label="Quantidade total", hint_text="Ex: 2", width=180, keyboard_type=ft.KeyboardType.NUMBER, value="1")
    show_inativas = ft.Switch(label="Mostrar inativas", value=False)

    def render_ferramentas():
        ferramentas_list.controls.clear()
        try:
            ferramentas = listar_ferramentas_cached(ativas_only=not show_inativas.value)
        except Exception:
            ferramentas = []

        if not ferramentas:
            ferramentas_list.controls.append(
                ft.Container(content=ft.Text("Nenhuma ferramenta cadastrada ainda."), padding=12)
            )
            page.update()
            return

        for f in ferramentas:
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

            trailing = (
                ft.IconButton(
                    icon=ft.Icons.BLOCK,
                    tooltip="Desativar",
                    on_click=make_disable_handler(f["id"]),
                    style=build_plain_icon_style("#DC2626"),
                    disabled=not is_admin(),
                )
                if ativo
                else ft.IconButton(
                    icon=ft.Icons.UNDO,
                    tooltip="Reativar",
                    on_click=make_enable_handler(f["id"]),
                    style=build_plain_icon_style("#16A34A"),
                    disabled=not is_admin(),
                )
            )

            card = ft.Container(
                content=ft.Row(
                    [
                        ft.Column(
                            [
                                ft.Text(f["nome"], weight="bold"),
                                ft.Text(subtitle, size=12, color=ft.Colors.GREY_600),
                            ],
                            expand=True,
                            spacing=2,
                        ),
                        badge,
                        trailing,
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                padding=12,
                border=ft.Border.all(1, ft.Colors.GREY_200),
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
        on_click=on_add_ferramenta,
        disabled=True,
        style=build_button_style(COLOR_PRIMARY),
    )

    btn_importar_excel = ft.Button(
        "Importar Excel",
        icon=ft.Icons.UPLOAD_FILE,
        on_click=on_importar_excel_click,
        disabled=True,
        style=build_button_style(COLOR_INFO),
    )
    btn_modelo_excel = ft.Button(
        "Criar planilha modelo",
        icon=ft.Icons.DESCRIPTION,
        on_click=lambda e: criar_planilha_modelo_excel(),
        disabled=True,
        style=build_button_style(COLOR_NEUTRAL),
        )

    show_inativas.on_change = lambda e: render_ferramentas()

    def usar_layout_mobile() -> bool:
        try:
            if page.platform in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS, ft.PagePlatform.ANDROID_TV):
                return True
        except Exception:
            pass
        try:
            largura = float(page.width or 0)
            return 0 < largura <= 520
        except Exception:
            return False

    def bloco_responsivo(control, xs=12, sm=None, md=None):
        col = {"xs": xs}
        if sm is not None:
            col["sm"] = sm
        if md is not None:
            col["md"] = md
        return ft.Container(content=control, col=col)

    def linha_responsiva(*controles):
        responsive_row = getattr(ft, "ResponsiveRow", None)
        if responsive_row is not None:
            return responsive_row(list(controles), spacing=12, run_spacing=12)
        return ft.Row(list(controles), wrap=True, spacing=12)

    def montar_ferramentas_view():
        form_rows = [
            linha_responsiva(
                bloco_responsivo(nome_ferr),
            ),
            linha_responsiva(
                bloco_responsivo(cat_ferr, xs=12, md=6),
                bloco_responsivo(qtd_total_ferr, xs=12, sm=6, md=3),
                bloco_responsivo(btn_add_ferramenta, xs=12, sm=6, md=3),
            ),
            linha_responsiva(
                bloco_responsivo(excel_path),
            ),
            linha_responsiva(
                bloco_responsivo(btn_modelo_excel, xs=12, md=6),
                bloco_responsivo(btn_importar_excel, xs=12, md=6),
            ),
        ]

        return criar_aba_rolavel(
            [
                ft.Text("Ferramentas", size=22, weight="bold"),
                ft.Text(
                    "Cadastre as ferramentas disponíveis para usar nos checklists.",
                    size=12,
                    color=ft.Colors.GREY_700,
                ),
                ft.Divider(),
                *form_rows,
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

    novo_user = ft.TextField(label="Usuário", hint_text="Ex: supervisor1", expand=True)
    nova_senha = ft.TextField(label="Senha", password=True, can_reveal_password=True, expand=True)
    novo_role = ft.Dropdown(
        label="Tipo de acesso",
        width=220,
        value="SUPERVISOR",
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
            ft.TextButton(
                "Cancelar",
                on_click=fechar_reset_senha,
                style=build_text_button_style("#334155", "#F1F5F9"),
            ),
            ft.TextButton(
                "Salvar nova senha",
                on_click=confirmar_reset_senha,
                style=build_text_button_style(COLOR_PRIMARY, "#EFF6FF"),
            ),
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
            ativo = u["ativo"] == 1
            travar_admin = u["username"] == "admin"
            alinhamento_acoes = (
                ft.CrossAxisAlignment.START if usar_layout_mobile() else ft.CrossAxisAlignment.END
            )
            alinhamento_linha_acoes = (
                ft.MainAxisAlignment.START if usar_layout_mobile() else ft.MainAxisAlignment.END
            )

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

            usuarios_list.controls.append(
                ft.Container(
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                    content=linha_responsiva(
                        bloco_responsivo(
                            ft.Column(
                                [
                                    ft.Text(u["username"], weight="bold"),
                                    ft.Text(f"Role: {u['role']}", size=12, color=ft.Colors.GREY_600),
                                    ft.Text("Senha atual protegida. Se esquecer, use 'Redefinir senha'.", size=11, color=ft.Colors.GREY_600),
                                    ft.Text(f"Criado em: {u.get('criado_em') or '-'}", size=11, color=ft.Colors.GREY_600),
                                ],
                                spacing=2,
                            ),
                            xs=12,
                            md=8,
                        ),
                        bloco_responsivo(
                            ft.Row(
                                [
                                    ft.Column(
                                        [
                                            ft.Switch(
                                                label="Ativo",
                                                value=ativo,
                                                disabled=travar_admin,
                                                active_color="#2563EB",
                                                active_track_color="#00000000",
                                                inactive_thumb_color="#94A3B8",
                                                inactive_track_color="#00000000",
                                                track_outline_color={
                                                    ft.ControlState.DEFAULT: "#64748B",
                                                    ft.ControlState.SELECTED: "#60A5FA",
                                                    ft.ControlState.DISABLED: "#475569",
                                                },
                                                track_outline_width=1.4,
                                                label_text_style=ft.TextStyle(
                                                    color=ft.Colors.GREY_300,
                                                    size=12,
                                                ),
                                                on_change=make_toggle(u["id"]),
                                            ),
                                            ft.TextButton(
                                                "Redefinir senha",
                                                icon=ft.Icons.KEY,
                                                disabled=travar_admin,
                                                on_click=make_reset(u["id"], u["username"]),
                                                style=build_transparent_text_button_style("#60A5FA", compact=True),
                                            ),
                                        ],
                                        horizontal_alignment=alinhamento_acoes,
                                        spacing=6,
                                    ),
                                ],
                                alignment=alinhamento_linha_acoes,
                            ),
                            xs=12,
                            md=4,
                        ),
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
        style=build_button_style(COLOR_PRIMARY),
    )

    def montar_usuarios_view():
        return criar_aba_rolavel(
            [
                ft.Text("Usuários", size=22, weight="bold"),
                ft.Text(
                    "Somente ADMIN cria e gerencia usuários, inclusive outros administradores quando necessário.",
                    size=12,
                    color=ft.Colors.GREY_700,
                ),
                ft.Divider(),
                linha_responsiva(
                    bloco_responsivo(novo_user),
                ),
                linha_responsiva(
                    bloco_responsivo(nova_senha, xs=12, md=5),
                    bloco_responsivo(novo_role, xs=12, md=4),
                    bloco_responsivo(btn_criar_usuario, xs=12, md=3),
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
        expand=True,
    )

    solicitacao_qtd_map = {}
    solicitacao_ferramentas_list = ft.Column(spacing=8)
    btn_enviar_solicitacao = ft.Button(
        "Enviar solicitação",
        icon=ft.Icons.SEND,
        style=build_button_style(COLOR_PRIMARY),
    )

    historico_solicitacoes_list = ft.Column(spacing=8)

    solicitacoes_pendentes_list = ft.Column(spacing=8)
    solicitacao_fluxo_state = {"ativo": False}
    btn_iniciar_solicitacao = ft.ElevatedButton(
        "Iniciar solicitacao",
        icon=ft.Icons.PLAY_ARROW,
        style=build_button_style(COLOR_PRIMARY),
    )
    btn_cancelar_solicitacao = ft.TextButton(
        "Fechar",
        icon=ft.Icons.CLOSE,
        style=build_text_button_style("#334155", "#F1F5F9"),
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

    def render_lista_ferramentas_solicitacao():
        solicitacao_ferramentas_list.controls.clear()

        if not solicitacao_fluxo_state["ativo"]:
            page.update()
            return

        try:
            ferramentas = listar_ferramentas_cached(ativas_only=True)
        except Exception:
            ferramentas = []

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

        # ── calcula reservas em movimentos abertos (servidor + offline) ──
        reservado_global = {}

        try:
            movimentos_abertos = listar_movimentos_abertos_cached()
        except Exception:
            movimentos_abertos = []

        for mv in movimentos_abertos:
            try:
                itens_mv = listar_itens_movimento_cached(int(mv["id"]))
            except Exception:
                itens_mv = []
            for it in itens_mv:
                fid_it = int(it.get("ferramenta_id") or 0)
                qtd_it = int(it.get("qtd_coletada") or 0)
                if fid_it > 0 and qtd_it > 0:
                    reservado_global[fid_it] = reservado_global.get(fid_it, 0) + qtd_it

        try:
            offline_abertos = listar_movimentos_offline_local(include_finalizados=False)
        except Exception:
            offline_abertos = []

        for mv in offline_abertos:
            for fid_it, qtd_it in normalizar_mapa_int(mv.get("itens")).items():
                if fid_it > 0 and qtd_it > 0:
                    reservado_global[fid_it] = reservado_global.get(fid_it, 0) + qtd_it
        # ─────────────────────────────────────────────────────────────────

        for f in ferramentas:
            fid = int(f["id"])
            qtd_total = int(f.get("quantidade_total") or 0)
            reservado = int(reservado_global.get(fid, 0))
            disponivel = max(0, qtd_total - reservado)

            qtd_atual = min(int(solicitacao_qtd_map.get(fid, 0)), disponivel)
            solicitacao_qtd_map[fid] = qtd_atual

            qtd_txt = ft.Text(str(qtd_atual), width=30, text_align=ft.TextAlign.CENTER)

            def make_plus(fid_local: int, txt: ft.Text, limite_local: int):
                def _plus(e):
                    atual = int(solicitacao_qtd_map.get(fid_local, 0))
                    if atual >= limite_local:
                        toast("Quantidade máxima disponível já atingida para esta ferramenta.", error=True)
                        return
                    novo = atual + 1
                    solicitacao_qtd_map[fid_local] = novo
                    txt.value = str(novo)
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
                f"{f.get('categoria') or 'Sem categoria'} "
                f"• Total: {qtd_total} • Em uso: {reservado} • Disponível: {disponivel}"
            )

            solicitacao_ferramentas_list.controls.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(f["nome"], weight="bold"),
                                    ft.Text(subtitle, size=12, color=ft.Colors.GREY_600),
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.REMOVE,
                                on_click=make_minus(fid, qtd_txt),
                                style=build_stepper_icon_style(),
                            ),
                            qtd_txt,
                            ft.IconButton(
                                icon=ft.Icons.ADD,
                                on_click=make_plus(fid, qtd_txt, disponivel),
                                disabled=disponivel <= 0,
                                style=build_stepper_icon_style(),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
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
                fechar_dlg()
                toast(f"Solicitacao aprovada! Movimento #{movimento_id} criado.")
                render_solicitacoes_pendentes()
                render_dropdown_abertos()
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
                ft.TextButton(
                    "Fechar",
                    on_click=fechar_dlg,
                    style=build_text_button_style("#334155", "#F1F5F9"),
                ),
                ft.Button(
                    "Aprovar",
                    icon=ft.Icons.CHECK,
                    on_click=confirmar,
                    style=build_button_style(COLOR_SUCCESS),
                ),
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
                ft.TextButton(
                    "Fechar",
                    on_click=fechar_dlg,
                    style=build_text_button_style("#334155", "#F1F5F9"),
                ),
                ft.Button(
                    "Cancelar solicitacao",
                    icon=ft.Icons.CLOSE,
                    on_click=confirmar,
                    style=build_button_style(COLOR_DANGER),
                ),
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
                                    style=build_button_style(COLOR_DANGER, compact=True),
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
            actions=[
                ft.TextButton(
                    "Fechar",
                    on_click=fechar_dlg,
                    style=build_text_button_style("#334155", "#F1F5F9"),
                )
            ],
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
        solicitacao_busca,
        ft.Text("Ferramentas para solicitar", weight="bold"),
        solicitacao_ferramentas_list,
        ft.Row(
            [btn_cancelar_solicitacao, btn_enviar_solicitacao],
            alignment=ft.MainAxisAlignment.END,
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

    btn_enviar_solicitacao.on_click = on_enviar_solicitacao

    def render_solicitacoes_pendentes():
        solicitacoes_pendentes_list.controls.clear()

        try:
            solicitacoes = listar_solicitacoes("SOLICITADA", usuario)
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
                ft.Text(f"Solicitação #{sol.get('id')} - {sol.get('jardineiro_nome') or '-'}", weight="bold"),
                ft.Text(f"Local / obra: {local_obra or '-'}", size=12, color=ft.Colors.GREY_600),
                ft.Text(f"Solicitada em: {formatar_data_br(sol.get('dt_solicitacao'))}", size=12, color=ft.Colors.GREY_600),
                ft.Text(f"Expira em: {formatar_data_br(sol.get('dt_expiracao'))}", size=12, color=ft.Colors.GREY_600),
            ]
            if observacao_analise:
                card_controls.append(
                    ft.Text(
                        f"Observação da análise: {observacao_analise}",
                        size=12,
                        color=ft.Colors.GREY_600,
                    )
                )
            card_controls.append(
                linha_responsiva(
                    bloco_responsivo(
                        ft.Button(
                            "Detalhes",
                            icon=ft.Icons.VISIBILITY,
                            on_click=lambda e, sol_local=sol: abrir_detalhe_solicitacao(sol_local, modo_admin=True),
                            style=build_button_style(COLOR_NEUTRAL, compact=True),
                            expand=True,
                        ),
                        xs=12,
                        sm=6,
                        md=4,
                    ),
                    bloco_responsivo(
                        ft.Button(
                            "Aprovar",
                            icon=ft.Icons.CHECK,
                            on_click=make_aprovar(sol),
                            style=build_button_style(COLOR_SUCCESS, compact=True),
                            expand=True,
                        ),
                        xs=12,
                        sm=6,
                        md=4,
                    ),
                    bloco_responsivo(
                        ft.Button(
                            "Cancelar",
                            icon=ft.Icons.CLOSE,
                            on_click=make_cancelar(sol),
                            style=build_button_style(COLOR_DANGER, compact=True),
                            expand=True,
                        ),
                        xs=12,
                        sm=6,
                        md=4,
                    ),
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
            ft.Text("Solicitações", size=22, weight="bold"),
            ft.Text(
                "Use 'Detalhes' para revisar os itens. Depois aprove ou cancele o pedido e registre a orientacao no campo de texto da acao escolhida.",
                size=12,
                color=ft.Colors.GREY_700,
            ),
            ft.Divider(),
            solicitacoes_pendentes_list,
        ],
    )
    
    # ============================================================
    # VIEW: Coleta (Check-out)
    # ============================================================
    coleta_title = ft.Text("Entrega", size=22, weight="bold")
    coleta_info = ft.Text("Inicie uma entrega e marque as quantidades recebidas.", size=12, color=ft.Colors.GREY_700)

    jardineiro_nome = ft.TextField(label="Nome do jardineiro", hint_text="Ex: João", expand=True)
    btn_iniciar = ft.Button(
        "Iniciar entrega",
        icon=ft.Icons.PLAY_ARROW,
        style=build_button_style(COLOR_PRIMARY),
    )

    status_coleta = ft.Text("", color=ft.Colors.GREY_700)

    coleta_movimento_id = {"id": None, "modo": None}
    qtd_map = {}
    ferramentas_coleta_list = ft.Column(spacing=8)

    busca_coleta = ft.TextField(
        label="Pesquisar ferramenta",
        hint_text="Digite o nome da ferramenta",
        prefix_icon=ft.Icons.SEARCH,
        expand=True,
    )

    def carregar_qtds_do_banco(movimento_id: int):
        qtd_map.clear()
        itens = listar_itens_movimento_cached(movimento_id)
        for it in itens:
            qtd_map[it["ferramenta_id"]] = int(it["qtd_coletada"] or 0)

    def limpar_estado_coleta(status_msg: str = ""):
        coleta_movimento_id["id"] = None
        coleta_movimento_id["modo"] = None
        qtd_map.clear()
        jardineiro_nome.value = ""
        status_coleta.value = status_msg
        btn_encerrar.disabled = True
        coleta_editavel["value"] = True
        btn_editar_coleta.visible = False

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
            }
        )
        salvar_movimento_offline_local(atual)

    def render_lista_ferramentas_coleta():
        ferramentas_coleta_list.controls.clear()

        try:
            ferramentas = listar_ferramentas_cached(ativas_only=True)
        except Exception:
            ferramentas = []

        texto_busca = (busca_coleta.value or "").strip().lower()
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
            offline_abertos = listar_movimentos_offline_local(include_finalizados=False)
        except Exception:
            offline_abertos = []

        movimento_atual_id = str(coleta_movimento_id["id"])

        # reserva total por ferramenta em OUTROS movimentos abertos
        reservado_outros = {}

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
                qtd = int(it.get("qtd_coletada") or 0)
                if fid <= 0 or qtd <= 0:
                    continue
                reservado_outros[fid] = reservado_outros.get(fid, 0) + qtd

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
                reservado_outros[fid] = reservado_outros.get(fid, 0) + qtd

        for f in ferramentas:
            fid = int(f["id"])
            qtd_atual = int(qtd_map.get(fid, 0))
            qtd_total = int(f.get("quantidade_total") or 0)
            reservado = int(reservado_outros.get(fid, 0))

            disponivel_real = max(0, qtd_total - reservado)
            limite_para_esse_movimento = max(0, disponivel_real + qtd_atual)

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
                f"Categoria: {f.get('categoria') or 'Sem categoria'} • Total: {qtd_total} • Em uso: {reservado} • Disponível: {max(0, qtd_total - reservado)}",
                size=11,
                color=ft.Colors.GREY_600,
            )

            # ── modo bloqueado: só exibe, sem +/- ──
            if not coleta_editavel["value"]:
                row = ft.Container(
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(f["nome"], weight="bold"),
                                    info_estoque,
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.Container(
                                content=ft.Text(
                                    str(qtd_atual),
                                    width=30,
                                    text_align=ft.TextAlign.CENTER,
                                    weight="bold",
                                ),
                            ),
                            ft.Icon(ft.Icons.LOCK_OUTLINE, color=ft.Colors.GREY_500, size=18),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                    bgcolor=ft.Colors.with_opacity(0.04, ft.Colors.GREY_400),
                )
            else:
                row = ft.Container(
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(f["nome"], weight="bold"),
                                    info_estoque,
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.REMOVE,
                                on_click=make_minus(fid, qtd_txt),
                                style=build_stepper_icon_style(),
                            ),
                            qtd_txt,
                            ft.IconButton(
                                icon=ft.Icons.ADD,
                                on_click=make_plus(fid, qtd_txt, limite_para_esse_movimento),
                                style=build_stepper_icon_style(),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                )
            ferramentas_coleta_list.controls.append(row)

        page.update()

    busca_coleta.on_change = lambda e: render_lista_ferramentas_coleta()

    btn_encerrar = ft.Button(
        "Encerrar entrega",
        icon=ft.Icons.CHECK,
        disabled=True,
        style=build_button_style(COLOR_SUCCESS),
    )

    coleta_editavel = {"value": True}

    btn_editar_coleta = ft.Button(
        "Editar quantidades",
        icon=ft.Icons.EDIT,
        visible=False,
        style=build_button_style(COLOR_NEUTRAL),
    )

    def on_editar_coleta(e):
        coleta_editavel["value"] = True
        btn_editar_coleta.visible = False
        render_lista_ferramentas_coleta()
        page.update()

    btn_editar_coleta.on_click = on_editar_coleta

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
                toast("Já existe uma entrega ABERTA para esse jardineiro.", error=True)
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
                btn_encerrar.disabled = False
                qtd_map.clear()
                coleta_editavel["value"] = True
                btn_editar_coleta.visible = False
                status_coleta.value = f"Entrega offline preparada para: {nome}"
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return

            coleta_movimento_id["id"] = mid
            coleta_movimento_id["modo"] = "server"
            btn_encerrar.disabled = False

            qtd_map.clear()
            status_coleta.value = f"Entrega aberta (ID {mid}) para: {nome}"
            toast("Entrega iniciada!")
            render_lista_ferramentas_coleta()
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_iniciar.on_click = on_iniciar_coleta

    def on_encerrar_coleta(e):
        try:
            mid = coleta_movimento_id["id"]
            if not mid:
                toast("Nenhuma Entrega aberta.", error=True)
                return

            itens_atuais = normalizar_mapa_int(qtd_map)
            if not any(int(qtd) > 0 for qtd in itens_atuais.values()):
                toast("Não dá pra encerrar sem marcar ao menos 1 ferramenta.", error=True)
                return

            if coleta_movimento_id.get("modo") == "offline_draft":
                salvar_entrega_offline_pendente(
                    str(coleta_movimento_id["id"]),
                    (jardineiro_nome.value or "").strip(),
                    itens_atuais,
                )
                limpar_estado_coleta("Entrega salva offline. Sincronize para enviar ao servidor.")
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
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
                    },
                    replace_predicate=lambda item: (
                        item_kind(item) == "movimento_set_itens"
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                limpar_estado_coleta("Entrega salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return
                toast("Não dá pra encerrar sem marcar ao menos 1 ferramenta.", error=True)
                return

            limpar_estado_coleta("Entrega encerrada. Vá para a aba Coleta.")
            qtd_map.clear()
            jardineiro_nome.value = ""
            status_coleta.value = "Entrega encerrada. Vá para a aba Coleta."
            btn_encerrar.disabled = True

            render_dropdown_abertos()
            render_dropdown_entrega_abertos()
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
                    },
                    replace_predicate=lambda item: (
                        item_kind(item) == "movimento_set_itens"
                        and int(item.get("movimento_id") or 0) == int(mid)
                    ),
                )
                cache_movimento_snapshot(int(mid), nome_jardineiro_atual, usuario["username"], itens_atuais)
                marcar_movimento_pronto_para_coleta(int(mid))
                limpar_estado_coleta("Entrega salva offline. Sincronize para concluir no servidor.")
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_lista_ferramentas_coleta()
                avisar_offline_profissional()
                page.update()
                return

            cache_movimento_snapshot(int(mid), nome_jardineiro_atual, usuario["username"], itens_atuais)
            marcar_movimento_pronto_para_coleta(int(mid))
            limpar_estado_coleta("Entrega encerrada. Vá para a aba Coleta.")
            render_dropdown_abertos()
            render_dropdown_entrega_abertos()
            render_lista_ferramentas_coleta()
            toast("Entrega encerrada!")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_encerrar.on_click = on_encerrar_coleta

    dropdown_abertos = ft.Dropdown(label="Retomar entrega aberta", expand=True)
    btn_retomar = ft.Button(
        "Carregar",
        icon=ft.Icons.DOWNLOAD,
        style=build_button_style(COLOR_NEUTRAL),
    )

    def render_dropdown_abertos():
        try:
            abertos = listar_movimentos_abertos_cached()
        except Exception:
            abertos = []
        finalizacoes_pendentes = movimento_ids_finalizacao_pendente()
        movimentos_prontos = resolver_movimentos_prontos_para_coleta(abertos)
        abertos = [
            mv
            for mv in abertos
            if int(mv.get("id") or 0) not in finalizacoes_pendentes
            and int(mv.get("id") or 0) not in movimentos_prontos
        ]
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
            coleta_movimento_id["id"] = mid
            coleta_movimento_id["modo"] = "server"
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

            # Bloqueia edição se movimento já tem itens (veio de aprovação)
            if any(v > 0 for v in qtd_map.values()):
                coleta_editavel["value"] = False
                btn_editar_coleta.visible = True
            else:
                coleta_editavel["value"] = True
                btn_editar_coleta.visible = False

            render_lista_ferramentas_coleta()
            toast("Entrega carregada!")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_retomar.on_click = on_retomar

    def render_coleta():
        render_dropdown_abertos()
        render_lista_ferramentas_coleta()

    def montar_coleta_view():
        header_rows = [
            linha_responsiva(
                bloco_responsivo(dropdown_abertos, xs=12, md=8),
                bloco_responsivo(btn_retomar, xs=12, md=4),
            ),
            linha_responsiva(
                bloco_responsivo(jardineiro_nome, xs=12, md=8),
                bloco_responsivo(btn_iniciar, xs=12, md=4),
            ),
        ]
        action_rows = [
            linha_responsiva(
                bloco_responsivo(btn_encerrar, xs=12, md=6),
                bloco_responsivo(btn_editar_coleta, xs=12, md=6),
            ),
        ]

        return criar_aba_rolavel(
            [
                coleta_title,
                coleta_info,
                ft.Divider(),
                *header_rows,
                status_coleta,
                ft.Divider(),
                *action_rows,
                ft.Divider(),
                busca_coleta,
                ft.Text("Ferramentas (quantidade entregue)", weight="bold"),
                ferramentas_coleta_list,
            ],
        )

    # ============================================================
    # VIEW: Entrega (Check-in)
    # ============================================================
    entrega_title = ft.Text("Coleta", size=22, weight="bold")
    entrega_info = ft.Text("Selecione uma entrega aberta e marque o que foi devolvido.", size=12, color=ft.Colors.GREY_700)

    entrega_status = ft.Text("", color=ft.Colors.GREY_700)
    entrega_list = ft.Column(spacing=8)

    btn_salvar_entrega = ft.Button(
        "Salvar Coleta",
        icon=ft.Icons.SAVE,
        disabled=True,
        style=build_button_style(COLOR_INFO),
    )
    obs_entrega = ft.TextField(label="Observação (opcional)", multiline=True, min_lines=2, max_lines=4)
    btn_finalizar = ft.Button(
        "Finalizar",
        icon=ft.Icons.CHECK,
        disabled=True,
        style=build_button_style(COLOR_SUCCESS),
    )

    entrega_movimento_id = {"id": None, "modo": None}
    entrega_qtd_map = {}

    def limpar_estado_entrega(status_msg: str = ""):
        entrega_movimento_id["id"] = None
        entrega_movimento_id["modo"] = None
        entrega_qtd_map.clear()
        dropdown_entrega_abertos.value = None
        btn_salvar_entrega.disabled = True
        btn_finalizar.disabled = True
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
            fid = it["ferramenta_id"]
            nome = it["ferramenta_nome"]
            cat = it.get("ferramenta_categoria") or "Sem categoria"
            qtd_coletada = int(it["qtd_coletada"] or 0)

            qtd_entregue_atual = int(entrega_qtd_map.get(fid, int(it["qtd_entregue"] or 0)))
            entrega_qtd_map[fid] = qtd_entregue_atual

            qtd_txt = ft.Text(str(qtd_entregue_atual), width=30, text_align=ft.TextAlign.CENTER)

            def make_plus(fid_local: int, maximo: int, txt: ft.Text):
                def _plus(e):
                    atual = int(entrega_qtd_map.get(fid_local, 0))
                    novo = min(maximo, atual + 1)
                    entrega_qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    page.update()
                return _plus

            def make_minus(fid_local: int, txt: ft.Text):
                def _minus(e):
                    atual = int(entrega_qtd_map.get(fid_local, 0))
                    novo = max(0, atual - 1)
                    entrega_qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    page.update()
                return _minus

            indicador = ft.Container(
                content=ft.Text(f"Entregue: {qtd_coletada}", size=11, color=ft.Colors.WHITE),
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=ft.Colors.BLUE_600,
                border_radius=999,
            )

            card = ft.Container(
                content=ft.Row(
                    [
                        ft.Column(
                            [ft.Text(nome, weight="bold"), ft.Text(cat, size=12, color=ft.Colors.GREY_600)],
                            expand=True,
                            spacing=2,
                        ),
                        indicador,
                        ft.IconButton(
                            icon=ft.Icons.REMOVE,
                            on_click=make_minus(fid, qtd_txt),
                            style=build_stepper_icon_style(),
                        ),
                        qtd_txt,
                        ft.IconButton(
                            icon=ft.Icons.ADD,
                            on_click=make_plus(fid, qtd_coletada, qtd_txt),
                            style=build_stepper_icon_style(),
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=12,
                border=ft.Border.all(1, ft.Colors.GREY_200),
                border_radius=12,
            )
            entrega_list.controls.append(card)

        page.update()

    def carregar_entrega_value(value: str | None):
        if not value:
            entrega_movimento_id["id"] = None
            entrega_movimento_id["modo"] = None
            entrega_qtd_map.clear()
            entrega_status.value = ""
            obs_entrega.value = ""
            btn_salvar_entrega.disabled = True
            btn_finalizar.disabled = True
            render_lista_entrega()
            page.update()
            return

        if str(value).startswith("offline::"):
            local_id = str(value).split("::", 1)[1]
            movimento = obter_movimento_offline_local(local_id)
            if not movimento:
                toast("Entrega offline não encontrada.", error=True)
                limpar_estado_entrega()
                render_lista_entrega()
                page.update()
                return

            entrega_movimento_id["id"] = local_id
            entrega_movimento_id["modo"] = "offline_local"
            entrega_status.value = (
                f"Coleta offline para {movimento.get('jardineiro_nome') or '-'} "
                f"(Entrega: {fmt_dt_br(movimento.get('dt_coleta_local')) or '-'})"
            )

            entrega_qtd_map.clear()
            for fid, qtd in normalizar_mapa_int(movimento.get("entregas")).items():
                entrega_qtd_map[int(fid)] = int(qtd)

            btn_salvar_entrega.disabled = False
            btn_finalizar.disabled = False
            render_lista_entrega()
            page.update()
            return

        mid = int(value)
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

        entrega_movimento_id["id"] = mid
        entrega_movimento_id["modo"] = "server"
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
        render_lista_entrega()
        page.update()

    dropdown_entrega_abertos = ft.Dropdown(label="Selecionar Entrega aberta", expand=True)
    btn_carregar_entrega = ft.Button(
        "Carregar",
        icon=ft.Icons.DOWNLOAD,
        style=build_button_style(COLOR_NEUTRAL),
    )

    def on_btn_carregar_entrega(e):
        carregar_entrega_value(dropdown_entrega_abertos.value)

    btn_carregar_entrega.on_click = on_btn_carregar_entrega

    def render_dropdown_entrega_abertos():
        try:
            abertos = listar_movimentos_abertos_cached()
        except Exception:
            abertos = []
        offline_abertos = listar_movimentos_offline_local(include_finalizados=False)
        finalizacoes_pendentes = movimento_ids_finalizacao_pendente()
        movimentos_prontos = resolver_movimentos_prontos_para_coleta(abertos)
        offline_server_ids = {
            int(mv.get("server_movimento_id") or 0)
            for mv in offline_abertos
            if int(mv.get("server_movimento_id") or 0) > 0
        }
        abertos = [
            mv
            for mv in abertos
            if int(mv.get("id") or 0) in movimentos_prontos
            and int(mv.get("id") or 0) not in finalizacoes_pendentes
            and int(mv.get("id") or 0) not in offline_server_ids
        ]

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
        dropdown_entrega_abertos.options = opcoes

        valid_keys = {opt.key for opt in opcoes}
        if dropdown_entrega_abertos.value is not None and dropdown_entrega_abertos.value not in valid_keys:
            carregar_entrega_value(None)
        elif not opcoes:
            carregar_entrega_value(None)
        page.update()

    def on_salvar_entrega(e):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma entrega carregada.", error=True)
                return

            entregas_atuais = normalizar_mapa_int(entrega_qtd_map)
            if entrega_movimento_id.get("modo") == "offline_local":
                movimento = obter_movimento_offline_local(str(mid))
                if not movimento:
                    toast("Entrega offline não encontrada.", error=True)
                    return
                movimento["entregas"] = entregas_atuais
                salvar_movimento_offline_local(movimento)
                entrega_status.value = "Coleta salva offline. Sincronize para enviar ao servidor."
                render_lista_entrega()
                avisar_offline_profissional()
                page.update()
                return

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
                return
            cache_snapshot_entrega_atual(int(mid), entregas_atuais)
            toast("Coleta salva!")
        except Exception as ex:
            toast(str(ex), error=True)

    btn_salvar_entrega.on_click = on_salvar_entrega

    def on_finalizar_entrega(e):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma coleta carregada.", error=True)
                return

            entregas_atuais = normalizar_mapa_int(entrega_qtd_map)
            justificativa_falta = None
            if entrega_movimento_id.get("modo") == "offline_local":
                movimento = obter_movimento_offline_local(str(mid))
                if not movimento:
                    toast("Entrega offline não encontrada.", error=True)
                    return

                movimento["entregas"] = entregas_atuais
                movimento["observacao"] = obs_entrega.value
                movimento["finalize_after_sync"] = True
                movimento["dt_entrega_local"] = agora_local_iso()
                movimento["finalizado_por_id"] = usuario["id"]
                movimento["finalizado_por_nome"] = usuario["username"]
                salvar_movimento_offline_local(movimento)

                remover_movimento_aberto_do_cache(int(mid))
                limpar_estado_entrega("Finalização salva offline. Sincronize para concluir no servidor.")
                desmarcar_movimento_pronto_para_coleta(int(mid))
                render_dropdown_abertos()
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
                remover_movimento_aberto_do_cache(int(mid))
                desmarcar_movimento_pronto_para_coleta(int(mid))
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_lista_entrega()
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
                toast("Finalizado: PENDENTE", error=True)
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
            justificativa_falta = None
            if entrega_movimento_id.get("modo") == "offline_local":
                movimento = obter_movimento_offline_local(str(mid))
                if not movimento:
                    toast("Entrega offline não encontrada.", error=True)
                    return

                itens_offline = normalizar_mapa_int(movimento.get("itens"))
                faltando_offline = [
                    int(fid)
                    for fid, qtd_coletada in itens_offline.items()
                    if int(entregas_atuais.get(int(fid), 0)) < int(qtd_coletada or 0)
                ]
                if faltando_offline:
                    justificativa_falta = (obs_entrega.value or "").strip()
                    if not justificativa_falta:
                        toast("Quando houver item faltando, a justificativa e obrigatoria.", error=True)
                        return

                movimento["entregas"] = entregas_atuais
                movimento["observacao"] = obs_entrega.value
                movimento["justificativa_falta"] = justificativa_falta
                movimento["finalize_after_sync"] = True
                movimento["dt_entrega_local"] = agora_local_iso()
                movimento["finalizado_por_id"] = usuario["id"]
                movimento["finalizado_por_nome"] = usuario["username"]
                salvar_movimento_offline_local(movimento)

                limpar_estado_entrega("Finalizacao salva offline. Sincronize para concluir no servidor.")
                render_dropdown_entrega_abertos()
                render_lista_entrega()
                render_historico()
                avisar_offline_profissional()
                page.update()
                return

            itens_para_validacao = []
            try:
                itens_para_validacao = listar_itens_coletados_cached(int(mid))
            except Exception:
                itens_para_validacao = []

            faltando_previsto = []
            for it in itens_para_validacao:
                fid = int(it.get("ferramenta_id") or 0)
                if fid <= 0:
                    continue
                qtd_coletada = int(it.get("qtd_coletada") or 0)
                qtd_entregue = int(entregas_atuais.get(fid, int(it.get("qtd_entregue") or 0)))
                if qtd_entregue < qtd_coletada:
                    faltando_previsto.append(it)

            if faltando_previsto:
                justificativa_falta = (obs_entrega.value or "").strip()
                if not justificativa_falta:
                    toast("Quando houver item faltando, a justificativa e obrigatoria.", error=True)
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
                remover_movimento_aberto_do_cache(int(mid))
                limpar_estado_entrega("Finalizacao salva offline. Sincronize para concluir no servidor.")
                desmarcar_movimento_pronto_para_coleta(int(mid))
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_lista_entrega()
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
                remover_movimento_aberto_do_cache(int(mid))
                limpar_estado_entrega("Finalizacao salva offline. Sincronize para concluir no servidor.")
                desmarcar_movimento_pronto_para_coleta(int(mid))
                render_dropdown_abertos()
                render_dropdown_entrega_abertos()
                render_lista_entrega()
                avisar_offline_profissional()
                page.update()
                return

            status, faltando = res2

            if status == "OK":
                toast("Finalizado: Tudo devolvido OK")
                entrega_status.value = f"Finalizado: OK (#{mid})"
            else:
                nomes = ", ".join(
                    [f"{it['ferramenta_nome']} ({it['qtd_coletada'] - it['qtd_entregue']})" for it in faltando]
                )
                toast("Finalizado: PENDENTE", error=True)
                entrega_status.value = f"Finalizado: PENDENTE (faltando: {nomes})"

            remover_movimento_aberto_do_cache(int(mid))
            desmarcar_movimento_pronto_para_coleta(int(mid))
            limpar_estado_entrega(entrega_status.value)
            render_dropdown_abertos()
            render_dropdown_entrega_abertos()
            render_lista_entrega()
            render_historico()
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)
    btn_finalizar.on_click = on_finalizar_entrega

    def montar_entrega_view():
        top_rows = [
            linha_responsiva(
                bloco_responsivo(dropdown_entrega_abertos, xs=12, md=8),
                bloco_responsivo(btn_carregar_entrega, xs=12, md=4),
            ),
        ]
        action_rows = [
            linha_responsiva(
                bloco_responsivo(btn_salvar_entrega, xs=12, md=6),
                bloco_responsivo(btn_finalizar, xs=12, md=6),
            ),
        ]

        return criar_aba_rolavel(
            [
                entrega_title,
                entrega_info,
                ft.Divider(),
                *top_rows,
                entrega_status,
                ft.Divider(),
                *action_rows,
                obs_entrega,
                ft.Divider(),
                ft.Text("Itens da entrega (marque o que foi coletado/devolvido)", weight="bold"),
                entrega_list,
            ],
        )

    # ============================================================
    # VIEW: Histórico (movimentos finalizados) + Detalhes
    # ============================================================
    historico_title = ft.Text("Histórico", size=22, weight="bold")
    historico_info = ft.Text(
        "Aqui aparecem os checklists já finalizadas (OK ou PENDENTE). Toque em um item para ver detalhes.",
        size=12,
        color=ft.Colors.GREY_700,
    )
    historico_tipo_admin = ft.Dropdown(
        label="Exibir",
        value="movimentos",
        width=280,
        visible=False,
        options=[
            ft.dropdown.Option("movimentos", "Checklists concluídos"),
            ft.dropdown.Option("solicitacoes", "Histórico de solicitações"),
        ],
    )

    historico_supervisor_switch = ft.Switch(
        label="Liberar historico para supervisores",
        value=False,
        visible=False,
    )
    historico_supervisor_info = ft.Text(
        "",
        size=11,
        color=ft.Colors.GREY_700,
        visible=False,
        text_align=ft.TextAlign.RIGHT,
    )
    historico_header = linha_responsiva(
        bloco_responsivo(
            ft.Column([historico_title, historico_info], spacing=4),
            xs=12,
            md=7,
        ),
        bloco_responsivo(
            ft.Row(
                [
                    ft.Column(
                        [historico_supervisor_switch, historico_supervisor_info],
                        spacing=2,
                        horizontal_alignment=ft.CrossAxisAlignment.END,
                    )
                ],
                alignment=ft.MainAxisAlignment.END,
            ),
            xs=12,
            md=5,
        ),
    )

    filtro_pendentes = ft.Switch(label="Mostrar apenas pendentes", value=False)
    filtro_nome_historico = ft.TextField(
        label="Filtrar por nome",
        hint_text="Jardineiro ou supervisor",
        prefix_icon=ft.Icons.SEARCH,
        expand=True,
    )
    filtro_nome_historico_solicitacoes = ft.TextField(
        label="Buscar no historico de solicitacoes",
        hint_text="Jardineiro, aprovador ou cancelador",
        prefix_icon=ft.Icons.SEARCH,
        expand=True,
    )
    filtro_tipo_data_historico = ft.Dropdown(
        label="Tipo da data",
        value="dt_coleta",
        width=180,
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
        width=220,
    )
    historico_tipo_admin.width = None
    historico_tipo_admin.expand = True
    filtro_tipo_data_historico.width = None
    filtro_tipo_data_historico.expand = True
    filtro_data_historico.width = None
    filtro_data_historico.expand = True
    historico_filtros_movimentos = ft.Column(spacing=12)
    historico_filtros_solicitacoes = ft.Column(spacing=12, visible=False)
    historico_list = ft.Column(spacing=8)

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
        actions=[
            ft.TextButton(
                "Fechar",
                on_click=fechar_det,
                style=build_text_button_style("#334155", "#F1F5F9"),
            )
        ],
    )
    if dlg_det not in page.overlay:
        page.overlay.append(dlg_det)

    def abrir_detalhe_movimento(mv: dict):
        try:
            mv_id = int(mv["id"])

            det_title.value = f"#{mv_id} - {mv.get('jardineiro_nome','-')}"
            det_sub.value = (
                f"Status: {mv.get('status','-')} | "
                f"Aberto por: {nome_abriu_movimento(mv)} | "
                f"Fechado por: {nome_fechou_movimento(mv)} | "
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

                    btn_reg = None
                    if st == "FALTANDO":

                        def make_reg(mv_id_local: int, fid_local: int, mv_local: dict):
                            def _reg(e):
                                try:
                                    res = regularizar_item(mv_id_local, fid_local, qtd_entregue=None)
                                    if repo.is_offline_queued(res):
                                        avisar_offline_profissional()
                                        return

                                    novo_status = recalcular_status_movimento(mv_id_local)
                                    if repo.is_offline_queued(novo_status):
                                        avisar_offline_profissional()
                                        return

                                    toast(f"Item regularizado! Checklist agora: {novo_status}")
                                    render_historico()
                                    mv_atual = dict(mv_local)
                                    mv_atual["status"] = novo_status
                                    abrir_detalhe_movimento(mv_atual)
                                except Exception as ex:
                                    toast(f"Erro ao regularizar: {ex}", error=True)

                            return _reg

                        btn_reg = ft.ElevatedButton(
                            "Regularizar",
                            icon=ft.Icons.DONE_ALL,
                            on_click=make_reg(mv_id, fid, mv),
                            style=build_button_style(COLOR_WARNING, compact=True),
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

    def render_historico():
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
            sup_abertura = nome_abriu_movimento(mv)
            sup_fechamento = nome_fechou_movimento(mv)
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
                                ft.Text(f"Aberto por: {sup_abertura}", size=12, color=ft.Colors.GREY_600),
                                ft.Text(f"Fechado por: {sup_fechamento}", size=12, color=ft.Colors.GREY_600),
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
                    "finalizado_por_nome": movimento.get("finalizado_por_nome") or movimento.get("supervisor_nome") or "-",
                    "dt_coleta": movimento.get("dt_coleta_local"),
                    "dt_entrega": movimento.get("dt_entrega_local"),
                    "observacao": movimento.get("observacao"),
                }
            )
        movimentos.sort(key=lambda mv: str(mv.get("dt_entrega") or mv.get("dt_coleta") or ""), reverse=True)
        return movimentos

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
                    f"Fechado por: {movimento.get('finalizado_por_nome') or movimento.get('supervisor_nome') or '-'} | "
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

                dlg_det.open = True
                page.update()
                return

            mv_id = int(mv["id"])
            det_title.value = f"#{mv_id} - {mv.get('jardineiro_nome','-')}"
            det_sub.value = (
                f"Status: {mv.get('status','-')} | "
                f"Aberto por: {nome_abriu_movimento(mv)} | "
                f"Fechado por: {nome_fechou_movimento(mv)} | "
                f"Entrega: {formatar_data_br(mv.get('dt_coleta'))} | "
                f"Coleta: {formatar_data_br(mv.get('dt_entrega'))}"
            )
            det_obs.value = f"Observação: {mv.get('observacao') or '-'}"

            itens = listar_itens_movimento_detalhado_cached(mv_id, user=usuario)
            itens = [it for it in itens if int(it.get("qtd_coletada") or 0) > 0]
            det_resumo.value = f"Itens registrados: {len(itens)}"

            if not itens:
                det_list.controls.append(ft.Text("Sem itens coletados nesse checklist.", color=ft.Colors.GREY_700))
            else:
                for it in itens:
                    fid = int(it.get("ferramenta_id"))
                    st = (it.get("status_calc") or "PENDENTE").upper()
                    reg_em = it.get("regularizado_em")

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

                    btn_reg = None
                    if st == "FALTANDO" and is_admin():

                        def make_reg(mv_id_local: int, fid_local: int, mv_local: dict):
                            def _reg(e):
                                try:
                                    res = regularizar_item(
                                        mv_id_local,
                                        fid_local,
                                        qtd_entregue=None,
                                        user=usuario,
                                    )
                                    if repo.is_offline_queued(res):
                                        avisar_offline_profissional()
                                        return

                                    novo_status = recalcular_status_movimento(
                                        mv_id_local,
                                        user=usuario,
                                    )
                                    if repo.is_offline_queued(novo_status):
                                        avisar_offline_profissional()
                                        return

                                    toast(f"Item regularizado! Checklist agora: {novo_status}")
                                    render_historico()
                                    mv_atual = dict(mv_local)
                                    mv_atual["status"] = novo_status
                                    abrir_detalhe_movimento(mv_atual)
                                except Exception as ex:
                                    toast(f"Erro ao regularizar: {ex}", error=True)

                            return _reg

                        btn_reg = ft.ElevatedButton(
                            "Regularizar",
                            icon=ft.Icons.DONE_ALL,
                            on_click=make_reg(mv_id, fid, mv),
                            style=build_button_style(COLOR_WARNING, compact=True),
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
                        str(mv.get("finalizado_por_nome") or ""),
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
                ft.Text(f"Local / obra: {local_obra or '-'}", size=12, color=ft.Colors.GREY_600),
                ft.Text(
                    f"Solicitado em: {formatar_data_br(sol.get('dt_solicitacao'))}",
                    size=12,
                    color=ft.Colors.GREY_600,
                ),
            ]
            if sol.get("aprovado_por_nome"):
                resumo_controls.append(
                    ft.Text(
                        f"Aprovado por: {sol.get('aprovado_por_nome')}",
                        size=12,
                        color=ft.Colors.GREY_600,
                    )
                )
            if sol.get("cancelado_por_nome"):
                resumo_controls.append(
                    ft.Text(
                        f"Cancelado por: {sol.get('cancelado_por_nome')}",
                        size=12,
                        color=ft.Colors.GREY_600,
                    )
                )
            if observacao_analise:
                resumo_controls.append(
                    ft.Text(
                        f"Observação da análise: {observacao_analise}",
                        size=12,
                        color=ft.Colors.GREY_600,
                    )
                )
            if motivo_cancelamento:
                resumo_controls.append(
                    ft.Text(
                        f"Motivo do cancelamento: {motivo_cancelamento}",
                        size=12,
                        color=ft.Colors.RED_400,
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
                    content=ft.Column(
                        [
                            linha_responsiva(
                                bloco_responsivo(
                                    ft.Text(
                                        f"Solicitacao #{sol.get('id')} - {sol.get('jardineiro_nome') or '-'}",
                                        weight="bold",
                                    ),
                                    xs=12,
                                    md=8,
                                ),
                                bloco_responsivo(
                                    ft.Row(
                                        [badge],
                                        alignment=ft.MainAxisAlignment.START if usar_layout_mobile() else ft.MainAxisAlignment.END,
                                    ),
                                    xs=12,
                                    md=4,
                                ),
                            ),
                            ft.Column(resumo_controls, spacing=2),
                        ],
                        spacing=8,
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
                "Aqui aparecem as solicitacoes ja analisadas. Use a busca por nome para localizar mais rapido. Pendentes continuam na aba de solicitacoes."
            )
            render_historico_solicitacoes_admin(recarregar=recarregar)
            return

        historico_info.value = (
            "Aqui aparecem os checklists já finalizados (OK ou PENDENTE). Toque em um item para ver detalhes."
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
            sup_abertura = nome_abriu_movimento(mv)
            sup_fechamento = nome_fechou_movimento(mv)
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
                    content=ft.Column(
                        [
                            linha_responsiva(
                                bloco_responsivo(
                                    ft.Text(titulo, weight="bold"),
                                    xs=12,
                                    md=8,
                                ),
                                bloco_responsivo(
                                    ft.Row(
                                        [badge],
                                        alignment=ft.MainAxisAlignment.START if usar_layout_mobile() else ft.MainAxisAlignment.END,
                                    ),
                                    xs=12,
                                    md=4,
                                ),
                            ),
                            ft.Column(
                                [
                                    ft.Text(f"Aberto por: {sup_abertura}", size=12, color=ft.Colors.GREY_600),
                                    ft.Text(f"Fechado por: {sup_fechamento}", size=12, color=ft.Colors.GREY_600),
                                    ft.Text(f"Entrega: {dtc}", size=12, color=ft.Colors.GREY_600),
                                    ft.Text(f"Coleta: {dte}", size=12, color=ft.Colors.GREY_600),
                                ],
                                spacing=2,
                            ),
                        ],
                        spacing=8,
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
        style=build_button_style(COLOR_NEUTRAL),
    )
    btn_atualizar_hist.expand = True
    btn_limpar_hist = ft.TextButton(
        "Limpar filtros",
        icon=ft.Icons.CLEAR_ALL,
        on_click=limpar_filtros_historico,
        style=build_text_button_style("#334155", "#F1F5F9"),
    )
    btn_limpar_hist.expand = True
    btn_limpar_hist_solicitacoes = ft.TextButton(
        "Limpar busca",
        icon=ft.Icons.CLEAR_ALL,
        on_click=limpar_filtros_historico,
        style=build_text_button_style("#334155", "#F1F5F9"),
    )
    btn_limpar_hist_solicitacoes.expand = True
    historico_filtros_movimentos.controls = [
        linha_responsiva(
            bloco_responsivo(filtro_nome_historico),
        ),
        linha_responsiva(
            bloco_responsivo(filtro_tipo_data_historico, xs=12, sm=6, md=4),
            bloco_responsivo(filtro_data_historico, xs=12, sm=6, md=4),
            bloco_responsivo(btn_limpar_hist, xs=12, md=4),
        ),
        linha_responsiva(
            bloco_responsivo(filtro_pendentes, xs=12, md=8),
        ),
    ]
    historico_filtros_solicitacoes.controls = [
        linha_responsiva(
            bloco_responsivo(filtro_nome_historico_solicitacoes, xs=12, md=8),
            bloco_responsivo(btn_limpar_hist_solicitacoes, xs=12, md=4),
        ),
    ]

    historico_view = criar_aba_rolavel(
        [
            historico_header,
            ft.Divider(),
            linha_responsiva(
                bloco_responsivo(historico_tipo_admin, xs=12, md=8),
                bloco_responsivo(btn_atualizar_hist, xs=12, md=4),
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
            "1) Digite um usuário (ex: supervisor1)",
            "2) Digite uma senha (mín. 4 caracteres)",
            "3) Escolha o tipo de acesso (SUPERVISOR, ADMIN ou JARDINEIRO)",
            "4) Clique em 'Criar usuário'",
            "5) Se alguém esquecer a senha, clique em 'Redefinir senha' e informe uma nova senha",
            "6) Para bloquear/liberar alguém, use o switch 'Ativo'",
            "Obs: a senha atual não aparece na lista por segurança",
            "Obs: o usuário padrão 'admin' com senha 1234 é protegido por segurança",
            "Obs: o usuário 'admin' não pode ser desativado nem ter a senha alterada",
        ],
        "coleta": [
            "🚚 Entrega",
            "",
            "1) Digite o nome do jardineiro",
            "2) Clique em 'Iniciar entrega'",
            "3) Ajuste as quantidades entregues (+ / -)",
            "4) Clique em 'Encerrar entrega'",
            "5) O sistema não deixa entregar acima do disponivel em estoque",
            "6) Um jardineiro não pode abrir outra entrega sem fechar a atual",
            "",
            "Retomar entrega:",
            "1) Selecione a entrega no dropdown",
            "2) Clique em 'Carregar'",
        ],
        "entrega": [
            "📦 Coleta",
            "",
            "1) Selecione a entrega aberta no dropdown",
            "2) Clique em 'Carregar'",
            "3) Ajuste as quantidades coletadas/devolvidas (+ / -)",
            "4) Se devolver menos do que pegou, a justificativa é obrigatória",
            "5) Clique em 'Salvar coleta' ou 'Finalizar'",
            "6) Quando houver falta, um alerta é gerado para os administradores",
            "",
            "Dica: 'Salvar coleta' salva parcial; 'Finalizar' fecha o checklist.",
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
            "1) Se a internet cair ao criar usuário ou alterar 'Ativo', a ação pode ficar pendente no aparelho.",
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
        ],
        "entrega": [
            "Offline / Sync:",
            "1) 'Salvar coleta' e 'Finalizar' também podem ficar salvos offline no aparelho.",
            "2) O número vermelho ao lado de 'Sync' mostra quantas ações ainda faltam enviar.",
            "3) Quando a internet voltar, toque em 'Sync' para mandar a coleta ou a finalização.",
            "4) Se você finalizou offline, o fechamento no servidor acontece só depois do sync.",
            "5) Se ainda restar pendência depois do primeiro toque, toque em 'Sync' novamente.",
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
        "4) Use 'Cancelar' quando o pedido nao puder seguir e informe o motivo.",
        "5) Depois da analise, o pedido some desta aba e vai para o historico de solicitacoes.",
    ]
    help_map["solicitacao"] = [
        "Solicitacao",
        "",
        "1) Toque em 'Iniciar solicitacao'.",
        "2) Informe o local / obra de destino.",
        "3) Escolha as ferramentas e ajuste as quantidades.",
        "4) Toque em 'Enviar solicitacao'.",
        "5) Depois do envio, a tela fecha sozinha e mostra uma confirmacao.",
        "6) Se quiser desistir antes de enviar, toque em 'Fechar'.",
    ]
    help_map["historico_solicitacoes"] = [
        "Meus pedidos",
        "",
        "1) Aqui aparecem as solicitacoes feitas pelo jardineiro.",
        "2) Toque em um pedido para abrir os detalhes.",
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
        "",
        "Status do checklist finalizado:",
        "1) OK: tudo foi devolvido corretamente e o checklist foi fechado sem pendencia.",
        "2) PENDENTE: faltou ferramenta ou quantidade na devolucao.",
        "3) REGULARIZADO: havia pendencia, mas ela foi corrigida depois.",
        "4) PENDENTE_SYNC: o checklist foi finalizado offline e ainda espera sincronizacao.",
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
        actions=[
            ft.TextButton(
                "Fechar",
                on_click=fechar_ajuda,
                style=build_text_button_style("#334155", "#F1F5F9"),
            )
        ],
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

    btn_help = ft.IconButton(
        icon=ft.Icons.ERROR_OUTLINE,
        tooltip="Ajuda",
        on_click=abrir_ajuda,
        style=build_ghost_button_style("#93C5FD", compact=False),
    )

    # ============================================================
    # Montar app após login (ADMIN vs SUPERVISOR)
    # ============================================================
    def montar_app_pos_login():
        page.controls.clear()
        carregar_config_historico_supervisor()
        atualizar_controle_historico_supervisor()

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
            actions=[sync_badge, btn_sync, btn_help, btn_logout],
        )

        atualizar_badge_sync()

        main_content = ft.Container(expand=True)

        content = ft.Stack(
            [
                ft.Container(
                    expand=True,
                    image=ft.DecorationImage(
                        src="assets/logo_p_garden.png",
                        fit="cover",
                        opacity=0.08,
                    ),
                    bgcolor="#0b1118",
                ),
                ft.Container(
                    expand=True,
                    bgcolor="#00000010",
                ),
                main_content,
            ],
            expand=True,
        )

        page.add(content)

        Destination = getattr(ft, "NavigationBarDestination", None) or getattr(ft, "NavigationDestination")
        nav_kwargs = {}
        nav_label_behavior = getattr(getattr(ft, "NavigationBarLabelBehavior", None), "ONLY_SHOW_SELECTED", None)
        if nav_label_behavior is not None:
            nav_kwargs["label_behavior"] = nav_label_behavior

        def go_admin(i: int):
            try:
                if i == 0:
                    aba_atual["key"] = "ferramentas"
                    main_content.content = montar_ferramentas_view()
                    render_ferramentas()
                elif i == 1:
                    aba_atual["key"] = "usuarios"
                    main_content.content = montar_usuarios_view()
                    render_usuarios()
                elif i == 2:
                    aba_atual["key"] = "solicitacoes"
                    main_content.content = solicitacoes_pendentes_view
                    render_solicitacoes_pendentes()
                elif i == 3:
                    aba_atual["key"] = "coleta"
                    main_content.content = montar_coleta_view()
                    render_coleta()
                elif i == 4:
                    aba_atual["key"] = "entrega"
                    main_content.content = montar_entrega_view()
                    render_dropdown_entrega_abertos()
                    render_lista_entrega()
                else:
                    aba_atual["key"] = "historico"
                    main_content.content = historico_view
                    render_historico()
                page.update()
            except Exception as ex:
                print(f"Erro ao abrir aba admin {i}: {ex}")
                toast("Não foi possível abrir essa aba agora.", error=True)

        def go_supervisor(i: int):
            try:
                permissao_anterior = supervisor_pode_ver_historico()
                permissao_atual = carregar_config_historico_supervisor()
                atualizar_controle_historico_supervisor()

                if permissao_atual != permissao_anterior:
                    montar_app_pos_login()
                    return

                if i == 0:
                    aba_atual["key"] = "solicitacoes"
                    main_content.content = solicitacoes_pendentes_view
                    render_solicitacoes_pendentes()
                elif i == 1:
                    aba_atual["key"] = "coleta"
                    main_content.content = montar_coleta_view()
                    render_coleta()
                elif i == 2:
                    aba_atual["key"] = "entrega"
                    main_content.content = montar_entrega_view()
                    render_dropdown_entrega_abertos()
                    if not dropdown_entrega_abertos.value and dropdown_entrega_abertos.options:
                        dropdown_entrega_abertos.value = dropdown_entrega_abertos.options[0].key
                    render_lista_entrega()
                else:
                    aba_atual["key"] = "historico"
                    main_content.content = historico_view
                    render_historico()
                page.update()
            except Exception as ex:
                print(f"Erro ao abrir aba supervisor {i}: {ex}")
                toast("Não foi possível abrir essa aba agora.", error=True)

        def go_jardineiro(i: int):
            try:
                if i == 0:
                    aba_atual["key"] = "solicitacao"
                    main_content.content = solicitacao_view
                    atualizar_visibilidade_fluxo_solicitacao()
                    if solicitacao_fluxo_state["ativo"]:
                        render_lista_ferramentas_solicitacao()
                    else:
                        page.update()
                else:
                    aba_atual["key"] = "historico_solicitacoes"
                    main_content.content = historico_solicitacoes_view
                    render_historico_solicitacoes()
                page.update()
            except Exception as ex:
                print(f"Erro ao abrir aba jardineiro {i}: {ex}")
                toast("Não foi possível abrir essa aba agora.", error=True)        

        if usuario.get("role") == "ADMIN":
            nav = ft.NavigationBar(
                selected_index=0,
                destinations=[
                    Destination(icon=ft.Icons.HANDYMAN, label="Ferram."),
                    Destination(icon=ft.Icons.PEOPLE, label="Usuarios"),
                    Destination(icon=ft.Icons.ASSIGNMENT, label="Pedidos"),
                    Destination(icon=ft.Icons.LOGOUT, label="Entrega"),
                    Destination(icon=ft.Icons.LOGIN, label="Coleta"),
                    Destination(icon=ft.Icons.HISTORY, label="Hist."),
                ],
                on_change=lambda e: go_admin(e.control.selected_index),
                **nav_kwargs,
            )
            page.add(nav)
            go_admin(0)

        elif usuario.get("role") == "SUPERVISOR":
            destinos_supervisor = [
                Destination(icon=ft.Icons.ASSIGNMENT, label="Pedidos"),
                Destination(icon=ft.Icons.LOGOUT, label="Entrega"),
                Destination(icon=ft.Icons.LOGIN, label="Coleta"),
            ]

            if supervisor_pode_ver_historico():
                destinos_supervisor.append(
                    Destination(icon=ft.Icons.HISTORY, label="Hist.")
                )

            nav = ft.NavigationBar(
                selected_index=0,
                destinations=destinos_supervisor,
                on_change=lambda e: go_supervisor(e.control.selected_index),
                **nav_kwargs,
            )
            page.add(nav)
            go_supervisor(0)

        else:
            nav = ft.NavigationBar(
                selected_index=0,
                destinations=[
                    Destination(icon=ft.Icons.ASSIGNMENT_ADD, label="Pedir"),
                    Destination(icon=ft.Icons.HISTORY, label="Pedidos"),
                ],
                on_change=lambda e: go_jardineiro(e.control.selected_index),
                **nav_kwargs,
            )
            page.add(nav)
            go_jardineiro(0)

        page.update()

    # ============================================================
    # Login handler
    # ============================================================
    def do_login(e):
        try:
            print("Tentando login:", login_user.value)
            u = autenticar((login_user.value or "").strip(), (login_pass.value or "").strip())
            print("Resposta autenticar:", u)

            if not u or not isinstance(u, dict) or "id" not in u:
                toast(f"Resposta inválida da API: {u}", error=True)
                return

            usuario["id"] = u["id"]
            usuario["username"] = u["username"]
            usuario["role"] = u["role"]
            repo.set_auth_context(usuario)
            limpar_cache_movimentos_servidor()
            salvar_preferencia_login()

            toast(f"Bem-vindo {usuario['username']} ({usuario['role']})")
            montar_app_pos_login()

        except Exception as ex:
            import traceback
            traceback.print_exc()
            toast(f"Falha no login: {ex}", error=True)

    btn_login.on_click = do_login
    login_pass.on_submit = do_login

    # Tela inicial
    mostrar_login()


if __name__ == "__main__":
    ft.run(main)
