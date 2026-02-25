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
    existe_movimento_aberto_para,
    listar_itens_coletados,
    carregar_movimento_aberto,
    salvar_entregas_do_movimento,
    finalizar_movimento,
    # Auth / Users
    autenticar,
    criar_usuario,
    listar_usuarios,
    set_usuario_ativo,
    # Histórico
    listar_movimentos_finalizados,
    listar_itens_movimento_detalhado,
    regularizar_item,
    recalcular_status_movimento,
)

# =========================
# DATETIME HELPERS (UI)
# =========================
from datetime import datetime, timezone, timedelta
import offline_queue as oq
import repo  # pra registrar callback
import requests

TZ_BR = timezone(timedelta(hours=-3))  # Brasil (ex.: São Paulo)

def fmt_dt_br(dt_str: str | None) -> str:
    """
    Converte strings do Postgres/JSON tipo:
      '2026-02-25 12:40:28.038402+00'
      '2026-02-25T12:40:28.038402+00:00'
    para:
      '25/02 09:40'
    """
    if not dt_str:
        return ""

    s = str(dt_str).strip()

    # normaliza " " -> "T"
    s = s.replace(" ", "T")

    # normaliza timezone "+00" (do Postgres) para "+00:00" (ISO)
    if s.endswith("+00"):
        s = s + ":00"

    # se tiver microsegundos e timezone colados, o fromisoformat lida bem
    # se NÃO tiver timezone, vamos assumir UTC
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        # fallback: remove microsegundos se vierem quebrados
        if "." in s:
            left, right = s.split(".", 1)
            # tenta manter timezone se existir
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

    
    def sync_pending():
        fila = oq.get_all(page)
        if not fila:
            toast("Nenhuma pendência para sincronizar.")
            return

        removidos = set()
        ok_count = 0
        fail_count = 0

        for i, item in enumerate(fila):
            try:
                # tenta reenviar
                r = requests.request(
                    item["method"],
                    item["url"],
                    json=item.get("json"),
                    headers=item.get("headers"),
                    timeout=25,
                )
                if 200 <= r.status_code < 300:
                    removidos.add(i)
                    ok_count += 1
                else:
                    fail_count += 1
            except Exception:
                fail_count += 1

        if removidos:
            oq.remove_indexes(page, removidos)

        pend = oq.count(page)
        if fail_count == 0:
            toast(f"Sincronizado ✅ ({ok_count} enviado). Pendências: {pend}")
        else:
            toast(f"Parcial ⚠️ ({ok_count} enviado, {fail_count} falharam). Pendências: {pend}", error=True)

        atualizar_badge_sync()

    btn_sync = ft.Button("Sincronizar", icon=ft.Icons.SYNC, on_click=lambda e: sync_pending())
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
        # opcional: desabilita botão se não tem nada
        btn_sync.disabled = n == 0
        page.update()    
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

    def avisar_offline_profissional():
        toast(
            "Conexão instável. Sua ação foi salva no aparelho. "
            "Quando estiver com internet melhor, toque em “Sincronizar”.",
            error=True,
        )
        atualizar_badge_sync()

    def offline_enqueue(payload: dict):
        oq.enqueue(page, payload)

    repo.set_offline_queue_callback(offline_enqueue)

    def formatar_data_br(dt_str: str | None) -> str:
        return fmt_dt_br(dt_str) or "-"

    # =========================
    # Login / Logout
    # =========================
    login_user = ft.TextField(label="Usuário", autofocus=True)
    login_pass = ft.TextField(label="Senha", password=True, can_reveal_password=True)
    btn_login = ft.Button("Entrar", icon=ft.Icons.LOGIN)

    def mostrar_login():
        page.appbar = None
        page.controls.clear()
        page.add(login_view)
        page.update()

    def logout(e=None):
        usuario["id"] = None
        usuario["username"] = None
        usuario["role"] = None
        mostrar_login()
        toast("Você saiu do sistema.")

    btn_logout = ft.IconButton(icon=ft.Icons.LOGOUT, tooltip="Sair", on_click=logout)

        # Diagnóstico rápido de API (mostra pra onde o app está apontando)
    import os
    from repo import API_BASE_URL  # usa o mesmo valor do repo.py

    api_info = ft.Text(
        f"API: {API_BASE_URL}",
        size=11,
        color=ft.Colors.GREY_600,
        selectable=True,
    )

    login_view = ft.Column(
        [
            ft.Text("Login", size=22, weight="bold"),
            ft.Text("Entre para continuar.", size=12, color=ft.Colors.GREY_700),
            api_info,
            ft.Divider(),
            login_user,
            login_pass,
            btn_login,
            ft.Text("Admin padrão: admin / 1234 (trocar depois!)", size=12, color=ft.Colors.GREY_600),
        ],
        expand=True,
    )

    # ============================================================
    # VIEW: Ferramentas (CRUD)  [ADMIN]
    # ============================================================
    ferramentas_list = ft.Column(spacing=8, expand=True, scroll=ft.ScrollMode.AUTO)

    nome_ferr = ft.TextField(label="Nome da ferramenta", hint_text="Ex: Tesoura de poda", expand=True)
    cat_ferr = ft.TextField(label="Categoria (opcional)", hint_text="Ex: Corte, EPI, Limpeza", expand=True)
    show_inativas = ft.Switch(label="Mostrar inativas", value=False)

    def render_ferramentas():
        ferramentas_list.controls.clear()
        ferramentas = listar_ferramentas(ativas_only=not show_inativas.value)

        if not ferramentas:
            ferramentas_list.controls.append(
                ft.Container(content=ft.Text("Nenhuma ferramenta cadastrada ainda."), padding=12)
            )
            page.update()
            return

        for f in ferramentas:
            ativo = f["ativo"] == 1
            subtitle = f.get("categoria") or "Sem categoria"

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
                    desativar_ferramenta(fid, usuario)
                    toast("Ferramenta desativada.")
                    render_ferramentas()
                    render_coleta()
                return _handler

            def make_enable_handler(fid: int):
                def _handler(e):
                    if not is_admin():
                        toast("Apenas ADMIN pode reativar ferramentas.", error=True)
                        return
                    ativar_ferramenta(fid, usuario)
                    toast("Ferramenta reativada.")
                    render_ferramentas()
                    render_coleta()
                return _handler

            trailing = (
                ft.IconButton(
                    icon=ft.Icons.BLOCK,
                    tooltip="Desativar",
                    on_click=make_disable_handler(f["id"]),
                    icon_color=ft.Colors.RED_400,
                    disabled=not is_admin(),
                )
                if ativo
                else ft.IconButton(
                    icon=ft.Icons.UNDO,
                    tooltip="Reativar",
                    on_click=make_enable_handler(f["id"]),
                    icon_color=ft.Colors.GREEN_600,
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

            criar_ferramenta(nome_ferr.value, cat_ferr.value, usuario)
            nome_ferr.value = ""
            cat_ferr.value = ""
            toast("Ferramenta cadastrada!")
            render_ferramentas()
            render_coleta()
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    # BOTÃO travado até login (e liberado só pra ADMIN)
    btn_add_ferramenta = ft.Button(
        "Adicionar",
        icon=ft.Icons.ADD,
        on_click=on_add_ferramenta,
        disabled=True,  # começa travado e libera após login
    )

    show_inativas.on_change = lambda e: render_ferramentas()

    ferramentas_view = ft.Column(
        [
            ft.Text("Ferramentas", size=22, weight="bold"),
            ft.Text(
                "Cadastre as ferramentas disponíveis para usar nos checklists.",
                size=12,
                color=ft.Colors.GREY_700,
            ),
            ft.Divider(),
            ft.Row([nome_ferr]),
            ft.Row([cat_ferr, btn_add_ferramenta]),
            ft.Row([show_inativas]),
            ft.Divider(),
            ft.Text("Lista", weight="bold"),
            ferramentas_list,
        ],
        expand=True,
    )

    # ============================================================
    # VIEW: Usuários (somente ADMIN)
    # ============================================================
    usuarios_list = ft.Column(spacing=8, expand=True, scroll=ft.ScrollMode.AUTO)

    novo_user = ft.TextField(label="Usuário do supervisor", hint_text="Ex: supervisor1", expand=True)
    nova_senha = ft.TextField(label="Senha", password=True, can_reveal_password=True, expand=True)

    def render_usuarios():
        usuarios_list.controls.clear()

        if not is_admin():
            usuarios_list.controls.append(
                ft.Container(
                    content=ft.Text("Acesso restrito: somente ADMIN pode gerenciar usuários."),
                    padding=12,
                )
            )
            page.update()
            return

        usuarios = listar_usuarios(usuario)

        if not usuarios:
            usuarios_list.controls.append(ft.Container(content=ft.Text("Nenhum usuário cadastrado."), padding=12))
            page.update()
            return

        for u in usuarios:
            ativo = (u["ativo"] == 1)
            travar_admin = (u["username"] == "admin")

            def make_toggle(uid: int):
                def _toggle(e):
                    set_usuario_ativo(uid, 1 if e.control.value else 0, usuario)
                    toast("Usuário atualizado!")
                    render_usuarios()
                return _toggle

            usuarios_list.controls.append(
                ft.Container(
                    padding=12,
                    border=ft.Border.all(1, ft.Colors.GREY_200),
                    border_radius=12,
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(u["username"], weight="bold"),
                                    ft.Text(f"Role: {u['role']}", size=12, color=ft.Colors.GREY_600),
                                    ft.Text(
                                        f"Criado em: {u.get('criado_em') or '-'}",
                                        size=11,
                                        color=ft.Colors.GREY_600,
                                    ),
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.Switch(
                                label="Ativo",
                                value=ativo,
                                disabled=travar_admin,
                                on_change=make_toggle(u["id"]),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                )
            )

        page.update()

    def on_criar_supervisor(e):
        if not is_admin():
            toast("Somente ADMIN pode criar usuário.", error=True)
            return

        try:
            user = (novo_user.value or "").strip()
            senha = (nova_senha.value or "").strip()

            if not user:
                toast("Informe o usuário.", error=True)
                return
            if len(senha) < 4:
                toast("Senha deve ter pelo menos 4 caracteres.", error=True)
                return

            criar_usuario(user, senha, "SUPERVISOR", usuario)
            toast("Supervisor criado com sucesso!")

            novo_user.value = ""
            nova_senha.value = ""
            render_usuarios()
            page.update()

        except Exception as ex:
            toast(str(ex), error=True)

    btn_criar_supervisor = ft.Button("Criar supervisor", icon=ft.Icons.PERSON_ADD, on_click=on_criar_supervisor)

    usuarios_view = ft.Column(
        [
            ft.Text("Usuários", size=22, weight="bold"),
            ft.Text("Somente ADMIN cria e gerencia supervisores.", size=12, color=ft.Colors.GREY_700),
            ft.Divider(),
            ft.Row([novo_user]),
            ft.Row([nova_senha, btn_criar_supervisor]),
            ft.Divider(),
            ft.Text("Lista de usuários", weight="bold"),
            usuarios_list,
        ],
        expand=True,
    )

    # ============================================================
    # VIEW: Coleta (Check-out)
    # ============================================================
    coleta_title = ft.Text("Coleta (Check-out)", size=22, weight="bold")
    coleta_info = ft.Text("Inicie uma coleta e marque as quantidades recebidas.", size=12, color=ft.Colors.GREY_700)

    jardineiro_nome = ft.TextField(label="Nome do jardineiro", hint_text="Ex: João", expand=True)
    btn_iniciar = ft.Button("Iniciar coleta", icon=ft.Icons.PLAY_ARROW)

    status_coleta = ft.Text("", color=ft.Colors.GREY_700)

    coleta_movimento_id = {"id": None}
    qtd_map = {}
    ferramentas_coleta_list = ft.Column(spacing=8, expand=True, scroll=ft.ScrollMode.AUTO)

    def carregar_qtds_do_banco(movimento_id: int):
        qtd_map.clear()
        itens = listar_itens_movimento(movimento_id)
        for it in itens:
            qtd_map[it["ferramenta_id"]] = int(it["qtd_coletada"] or 0)

    def render_lista_ferramentas_coleta():
        ferramentas_coleta_list.controls.clear()
        ferramentas = listar_ferramentas(ativas_only=True)

        if not ferramentas:
            ferramentas_coleta_list.controls.append(ft.Container(content=ft.Text("Cadastre ferramentas primeiro."), padding=12))
            page.update()
            return

        if not coleta_movimento_id["id"]:
            ferramentas_coleta_list.controls.append(
                ft.Container(content=ft.Text("Inicie uma coleta para marcar as ferramentas."), padding=12)
            )
            page.update()
            return

        for f in ferramentas:
            fid = f["id"]
            qtd_atual = int(qtd_map.get(fid, 0))
            qtd_txt = ft.Text(str(qtd_atual), width=30, text_align=ft.TextAlign.CENTER)

            def make_plus(fid_local: int, txt: ft.Text):
                def _plus(e):
                    qtd_map[fid_local] = int(qtd_map.get(fid_local, 0)) + 1
                    txt.value = str(qtd_map[fid_local])
                    page.update()
                return _plus

            def make_minus(fid_local: int, txt: ft.Text):
                def _minus(e):
                    novo = max(0, int(qtd_map.get(fid_local, 0)) - 1)
                    qtd_map[fid_local] = novo
                    txt.value = str(novo)
                    page.update()
                return _minus

            row = ft.Container(
                content=ft.Row(
                    [
                        ft.Column(
                            [
                                ft.Text(f["nome"], weight="bold"),
                                ft.Text((f.get("categoria") or "Sem categoria"), size=12, color=ft.Colors.GREY_600),
                            ],
                            expand=True,
                            spacing=2,
                        ),
                        ft.IconButton(icon=ft.Icons.REMOVE, on_click=make_minus(fid, qtd_txt)),
                        qtd_txt,
                        ft.IconButton(icon=ft.Icons.ADD, on_click=make_plus(fid, qtd_txt)),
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

    btn_encerrar = ft.Button("Encerrar coleta", icon=ft.Icons.CHECK, disabled=True)

    def on_iniciar_coleta(e):
        try:
            nome = (jardineiro_nome.value or "").strip()
            if not nome:
                toast("Informe o nome do jardineiro.", error=True)
                return

            if existe_movimento_aberto_para(nome):
                toast("Já existe uma coleta ABERTA para esse jardineiro.", error=True)
                return

            mid = criar_movimento(
                nome,
                supervisor_id=usuario["id"],
                supervisor_nome=usuario["username"],
            )
            coleta_movimento_id["id"] = mid
            btn_encerrar.disabled = False

            qtd_map.clear()
            status_coleta.value = f"Coleta aberta (ID {mid}) para: {nome}"
            toast("Coleta iniciada!")
            render_lista_ferramentas_coleta()
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_iniciar.on_click = on_iniciar_coleta

    def on_encerrar_coleta(e):
        try:
            mid = coleta_movimento_id["id"]
            if not mid:
                toast("Nenhuma coleta aberta.", error=True)
                return

            gravou_algum = False
            for fid, qtd in list(qtd_map.items()):
                if int(qtd) > 0:
                    definir_item_coletado(mid, fid, int(qtd))
                    gravou_algum = True
                else:
                    remover_item_movimento(mid, fid)

            if not gravou_algum:
                toast("Não dá pra encerrar sem marcar ao menos 1 ferramenta.", error=True)
                return

            coleta_movimento_id["id"] = None
            qtd_map.clear()
            jardineiro_nome.value = ""
            status_coleta.value = "Coleta encerrada. Vá para a aba Entrega (Check-in)."
            btn_encerrar.disabled = True

            render_dropdown_abertos()
            render_lista_ferramentas_coleta()
            toast("Coleta encerrada!")
            page.update()
        except Exception:
            avisar_offline_profissional()   

    btn_encerrar.on_click = on_encerrar_coleta

    dropdown_abertos = ft.Dropdown(label="Retomar coleta aberta", expand=True)
    btn_retomar = ft.Button("Carregar", icon=ft.Icons.DOWNLOAD)

    def render_dropdown_abertos():
        abertos = listar_movimentos_abertos()
        dropdown_abertos.options = [
            ft.dropdown.Option(
                key=str(mv["id"]),
                text=f"{mv.get('jardineiro_nome','-')} — {fmt_dt_br(mv.get('dt_coleta'))} — {mv.get('supervisor_nome') or ''}"
            )
            for mv in abertos
        ]
        page.update()

    def on_retomar(e):
        try:
            if not dropdown_abertos.value:
                toast("Selecione uma coleta aberta.", error=True)
                return
            mid = int(dropdown_abertos.value)
            coleta_movimento_id["id"] = mid
            btn_encerrar.disabled = False

            mv_list = [m for m in listar_movimentos_abertos() if int(m["id"]) == mid]
            if mv_list:
                jardineiro_nome.value = mv_list[0]["jardineiro_nome"]
                status_coleta.value = f"Coleta aberta (ID {mid}) para: {jardineiro_nome.value}"
            else:
                status_coleta.value = f"Coleta aberta (ID {mid})"

            carregar_qtds_do_banco(mid)
            render_lista_ferramentas_coleta()
            toast("Coleta carregada!")
            page.update()
        except Exception as ex:
            toast(str(ex), error=True)

    btn_retomar.on_click = on_retomar

    def render_coleta():
        render_dropdown_abertos()
        render_lista_ferramentas_coleta()

    coleta_view = ft.Column(
        [
            coleta_title,
            coleta_info,
            ft.Divider(),
            ft.Row([dropdown_abertos, btn_retomar]),
            ft.Row([jardineiro_nome, btn_iniciar]),
            status_coleta,
            ft.Divider(),
            ft.Row([btn_encerrar]),
            ft.Divider(),
            ft.Text("Ferramentas (quantidade coletada)", weight="bold"),
            ferramentas_coleta_list,
        ],
        expand=True,
    )

    # ============================================================
    # VIEW: Entrega (Check-in)
    # ============================================================
    entrega_title = ft.Text("Entrega (Check-in)", size=22, weight="bold")
    entrega_info = ft.Text("Selecione uma coleta aberta e marque o que foi devolvido.", size=12, color=ft.Colors.GREY_700)

    entrega_status = ft.Text("", color=ft.Colors.GREY_700)
    entrega_list = ft.Column(spacing=8, expand=True, scroll=ft.ScrollMode.AUTO)

    btn_salvar_entrega = ft.Button("Salvar entrega", icon=ft.Icons.SAVE, disabled=True)
    obs_entrega = ft.TextField(label="Observação (opcional)", multiline=True, min_lines=2, max_lines=4)
    btn_finalizar = ft.Button("Finalizar", icon=ft.Icons.CHECK, disabled=True)

    entrega_movimento_id = {"id": None}
    entrega_qtd_map = {}

    def render_lista_entrega():
        entrega_list.controls.clear()

        mid = entrega_movimento_id["id"]
        if not mid:
            entrega_list.controls.append(ft.Container(content=ft.Text("Selecione uma coleta aberta para registrar a entrega."), padding=12))
            page.update()
            return

        itens = listar_itens_coletados(mid)

        if not itens:
            entrega_list.controls.append(
                ft.Container(content=ft.Text("Essa coleta não tem itens coletados. Volte na Coleta e marque quantidades."), padding=12)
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
                content=ft.Text(f"Coletado: {qtd_coletada}", size=11, color=ft.Colors.WHITE),
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=ft.Colors.BLUE_600,
                border_radius=999,
            )

            card = ft.Container(
                content=ft.Row(
                    [
                        ft.Column([ft.Text(nome, weight="bold"), ft.Text(cat, size=12, color=ft.Colors.GREY_600)],
                                  expand=True, spacing=2),
                        indicador,
                        ft.IconButton(icon=ft.Icons.REMOVE, on_click=make_minus(fid, qtd_txt)),
                        qtd_txt,
                        ft.IconButton(icon=ft.Icons.ADD, on_click=make_plus(fid, qtd_coletada, qtd_txt)),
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
            entrega_qtd_map.clear()
            entrega_status.value = ""
            btn_salvar_entrega.disabled = True
            btn_finalizar.disabled = True
            render_lista_entrega()
            page.update()
            return

        mid = int(value)
        mv = carregar_movimento_aberto(mid)
        if not mv:
            toast("Coleta não encontrada ou não está aberta.", error=True)
            dropdown_entrega_abertos.value = None
            carregar_entrega_value(None)
            return

        entrega_movimento_id["id"] = mid
        entrega_status.value = f"Entrega para #{mid} - {mv['jardineiro_nome']} (Coleta: {fmt_dt_br(mv.get('dt_coleta'))})"

        entrega_qtd_map.clear()
        itens = listar_itens_coletados(mid)
        for it in itens:
            entrega_qtd_map[it["ferramenta_id"]] = int(it["qtd_entregue"] or 0)

        btn_salvar_entrega.disabled = False
        btn_finalizar.disabled = False
        render_lista_entrega()
        page.update()

    dropdown_entrega_abertos = ft.Dropdown(label="Selecionar coleta aberta", expand=True)
    btn_carregar_entrega = ft.Button("Carregar", icon=ft.Icons.DOWNLOAD)

    def on_btn_carregar_entrega(e):
        carregar_entrega_value(dropdown_entrega_abertos.value)

    btn_carregar_entrega.on_click = on_btn_carregar_entrega

    def render_dropdown_entrega_abertos():
        abertos = listar_movimentos_abertos()
        dropdown_entrega_abertos.options = [
            ft.dropdown.Option(
                key=str(mv["id"]),
                text=f"{mv.get('jardineiro_nome','-')} — {fmt_dt_br(mv.get('dt_coleta'))} — {mv.get('supervisor_nome') or ''}"
            )
            for mv in abertos
        ]
        if not abertos:
            dropdown_entrega_abertos.value = None
            carregar_entrega_value(None)
        page.update()

    def on_salvar_entrega(e):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma coleta carregada.", error=True)
                return
            res = salvar_entregas_do_movimento(mid, entrega_qtd_map)
            if res == "OFFLINE_QUEUED":
                avisar_offline_profissional()
                return
            toast("Entrega salva!")
        except Exception:
            avisar_offline_profissional()

    btn_salvar_entrega.on_click = on_salvar_entrega

    def on_finalizar_entrega(e):
        try:
            mid = entrega_movimento_id["id"]
            if not mid:
                toast("Nenhuma coleta carregada.", error=True)
                return

            res1 = salvar_entregas_do_movimento(mid, entrega_qtd_map)
            if res1 == "OFFLINE_QUEUED":
                avisar_offline_profissional()
                return

            res2 = finalizar_movimento(mid, observacao=obs_entrega.value)
            if res2 == "OFFLINE_QUEUED":
                avisar_offline_profissional()
                return

            status, faltando = res2

            if status == "OK":
                toast("Finalizado: Tudo devolvido ✅")
                entrega_status.value = f"Finalizado: OK (#{mid})"
            else:
                nomes = ", ".join([f"{it['ferramenta_nome']} ({it['qtd_coletada'] - it['qtd_entregue']})" for it in faltando])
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
        except Exception:
            avisar_offline_profissional()

    btn_finalizar.on_click = on_finalizar_entrega

    entrega_view = ft.Column(
        [
            entrega_title,
            entrega_info,
            ft.Divider(),
            ft.Row([dropdown_entrega_abertos, btn_carregar_entrega]),
            entrega_status,
            ft.Divider(),
            ft.Row([btn_salvar_entrega, btn_finalizar]),
            obs_entrega,
            ft.Divider(),
            ft.Text("Itens coletados (marque o que foi devolvido)", weight="bold"),
            entrega_list,
        ],
        expand=True,
    )

    # ============================================================
    # VIEW: Histórico (movimentos finalizados) + Detalhes
    # ============================================================
    historico_title = ft.Text("Histórico", size=22, weight="bold")
    historico_info = ft.Text(
        "Aqui aparecem as coletas já finalizadas (OK ou PENDENTE). Toque em um item para ver detalhes.",
        size=12,
        color=ft.Colors.GREY_700,
    )

    filtro_pendentes = ft.Switch(label="Mostrar apenas pendentes", value=False)
    historico_list = ft.Column(spacing=8, expand=True, scroll=ft.ScrollMode.AUTO)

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

    def abrir_detalhe_movimento(mv: dict):
        try:
            mv_id = int(mv["id"])

            det_title.value = f"#{mv_id} - {mv.get('jardineiro_nome','-')}"            
            det_sub.value = (
                f"Status: {mv.get('status','-')} | "
                f"Aberto por: {mv.get('supervisor_nome') or '-'} | "
                f"Fechado por: {mv.get('supervisor_nome') or '-'} | "
                f"Coleta: {formatar_data_br(mv.get('dt_coleta'))} | "
                f"Entrega: {formatar_data_br(mv.get('dt_entrega'))}"
            )
            det_obs.value = f"Observação: {mv.get('observacao') or '-'}"

            itens = listar_itens_movimento_detalhado(mv_id)
            itens = [it for it in itens if int(it.get("qtd_coletada") or 0) > 0]
            det_resumo.value = f"Itens coletados: {len(itens)}"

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
                        st_bg = ft.Colors.AMBER_700  # laranja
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
                                    regularizar_item(mv_id_local, fid_local, qtd_entregue=None)
                                    novo_status = recalcular_status_movimento(mv_id_local)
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
                                                    ft.Text(f"Coletado: {qc} | Entregue: {qe}", size=12, color=ft.Colors.GREY_700),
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

            if dlg_det not in page.overlay:
                page.overlay.append(dlg_det)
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
            historico_list.controls.append(
                ft.Container(
                    padding=12,
                    content=ft.Text("Nenhum checklist finalizado ainda.", color=ft.Colors.GREY_700),
                )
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
                                ft.Text(f"Coleta: {dtc}", size=12, color=ft.Colors.GREY_600),
                                ft.Text(f"Entrega: {dte}", size=12, color=ft.Colors.GREY_600),
                            ],
                            spacing=0,
                        ),
                        trailing=badge,
                        on_click=make_open(mv),
                    ),
                )
            )

        page.update()

    filtro_pendentes.on_change = lambda e: render_historico()
    btn_atualizar_hist = ft.Button("Atualizar", icon=ft.Icons.REFRESH, on_click=lambda e: render_historico())

    historico_view = ft.Column(
        [
            historico_title,
            historico_info,
            ft.Divider(),
            ft.Row([filtro_pendentes, btn_atualizar_hist]),
            ft.Divider(),
            historico_list,
        ],
        expand=True,
    )

    # ============================================================
    # Montar app após login (ADMIN vs SUPERVISOR)
    # ============================================================
        # ============================================================
        # ============================================================
    # AJUDA (por aba) - botão "!" mostra instruções da aba atual
    # ============================================================
    aba_atual = {"key": "coleta"}  # default

    help_map = {
        "ferramentas": [
            "🛠 Ferramentas (somente ADMIN)",
            "",
            "1) Digite o NOME da ferramenta",
            "2) (Opcional) Digite a CATEGORIA",
            "3) Clique em ADICIONAR",
            "4) Para não aparecer mais na coleta, clique em DESATIVAR - (Botao redondo vermelho)" ,
            "5) Para voltar a usar, clique em REATIVAR - (Botao verde na quando selecionado mostrar inativas)",
            "6) Use 'Mostrar inativas' para visualizar as desativadas",
        ],
        "usuarios": [
            "👤 Usuários (somente ADMIN)",
            "",
            "1) Digite um usuário (ex: supervisor1)",
            "2) Digite uma senha (mín. 4 caracteres)",
            "3) Clique em 'Criar supervisor'",
            "4) Para bloquear/liberar alguém, use o switch 'Ativo'",
            "Obs: o usuário 'admin' não pode ser desativado",
        ],
        "coleta": [
            "✅ Coleta (Check-out)",
            "",
            "1) Digite o nome do jardineiro",
            "2) Clique em 'Iniciar coleta'",
            "3) Ajuste as quantidades coletadas (+ / -)",
            "4) Clique em 'Encerrar coleta'",
            "",
            "Retomar coleta:",
            "1) Selecione a coleta no dropdown",
            "2) Clique em 'Carregar'",
        ],
        "entrega": [
            "📦 Entrega (Check-in)",
            "",
            "1) Selecione a coleta aberta no dropdown",
            "2) Clique em 'Carregar'",
            "3) Ajuste as quantidades devolvidas (+ / -)",
            "4) (Opcional) escreva a observação",
            "5) Clique em 'Salvar entrega' ou 'Finalizar'",
            "",
            "Dica: 'Salvar entrega' salva parcial; 'Finalizar' fecha o checklist.",
        ],
        "historico": [
            "📜 Histórico",
            "",
            "1) Veja checklists finalizados (OK / PENDENTE / REGULARIZADO)",
            "2) Clique em um item para abrir os detalhes",
            "3) Se estiver FALTANDO, clique em 'Regularizar'",
            "4) Itens REGULARIZADOS ficam marcados em laranja",
            "",
            "Filtro:",
            "• 'Mostrar apenas pendentes' exibe só os que faltam itens",
        ],
    }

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
        linhas = help_map.get(key, ["Ajuda", "", "Sem instruções para esta aba."])

        # primeira linha vira título
        help_title.value = linhas[0] if linhas else "Ajuda"

        # resto vira corpo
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
    )

    def montar_app_pos_login():
        page.controls.clear()

        # libera botões travados após login
        btn_add_ferramenta.disabled = not is_admin()

        page.appbar = ft.AppBar(
            title=ft.Text(f"Checklist Jardinagem — {usuario.get('username') or ''}"),
            center_title=False,
            actions=[sync_badge, btn_sync, btn_help, btn_logout]
        )
        atualizar_badge_sync()
        content = ft.Container(expand=True)
        page.add(content)

        Destination = getattr(ft, "NavigationBarDestination", None) or getattr(ft, "NavigationDestination")

        def go_admin(i: int):
            if i == 0:
                aba_atual["key"] = "ferramentas"
                content.content = ferramentas_view
                render_ferramentas()
            elif i == 1:
                aba_atual["key"] = "usuarios"
                content.content = usuarios_view
                render_usuarios()
            elif i == 2:
                aba_atual["key"] = "coleta"
                content.content = coleta_view
                render_coleta()
            elif i == 3:
                aba_atual["key"] = "entrega"
                content.content = entrega_view
                render_dropdown_entrega_abertos()
                render_lista_entrega()
            else:
                aba_atual["key"] = "historico"
                content.content = historico_view
                render_historico()
            page.update()

        def go_supervisor(i: int):
            if i == 0:
                aba_atual["key"] = "coleta"
                content.content = coleta_view
                render_coleta()
            else:
                aba_atual["key"] = "entrega"
                content.content = entrega_view
                render_dropdown_entrega_abertos()
                if not dropdown_entrega_abertos.value and dropdown_entrega_abertos.options:
                    dropdown_entrega_abertos.value = dropdown_entrega_abertos.options[0].key
                render_lista_entrega()
            page.update()

        if is_admin():
            nav = ft.NavigationBar(
                selected_index=0,
                destinations=[
                    Destination(icon=ft.Icons.HANDYMAN, label="Ferramentas"),
                    Destination(icon=ft.Icons.PEOPLE, label="Usuários"),
                    Destination(icon=ft.Icons.LOGOUT, label="Coleta"),
                    Destination(icon=ft.Icons.LOGIN, label="Entrega"),
                    Destination(icon=ft.Icons.HISTORY, label="Histórico"),
                ],
                on_change=lambda e: go_admin(e.control.selected_index),
            )
            page.add(nav)
            go_admin(0)
        else:
            nav = ft.NavigationBar(
                selected_index=0,
                destinations=[
                    Destination(icon=ft.Icons.LOGOUT, label="Coleta"),
                    Destination(icon=ft.Icons.LOGIN, label="Entrega"),
                ],
                on_change=lambda e: go_supervisor(e.control.selected_index),
            )
            page.add(nav)
            go_supervisor(0)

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

            toast(f"Bem-vindo {usuario['username']} ({usuario['role']})")
            montar_app_pos_login()

        except Exception as ex:
            import traceback
            traceback.print_exc()
            toast(f"Falha no login: {ex}", error=True)
    btn_login.on_click = do_login

    # ============================================================
    # Tela inicial: LOGIN
    # ============================================================
    mostrar_login()


if __name__ == "__main__":
    ft.run(main)