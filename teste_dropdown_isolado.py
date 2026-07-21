import flet as ft

# Etapa B: replica os 10 controles reais do diálogo "Movimentar ferramenta"
# (main.py, abrir_dialogo_movimentar_ferramenta), na mesma ordem, com os mesmos
# estilos e os mesmos on_change - só com dados fixos de teste em vez de API real.

MOVIMENTACAO_TIPO_OPTIONS = (
    ("TRANSFERIR", "Transferir para outro jardineiro responsável"),
    ("DEVOLVER_ESTOQUE", "Devolver parcialmente ao estoque"),
    ("ALTERAR_DESTINO", "Alterar destino/local"),
    ("ALTERAR_RESPONSAVEL_DESTINO", "Alterar responsável e informar novo destino"),
)

RESPONSAVEIS_TESTE = {
    5: {"id": 5, "nome": "Jones", "role": "SUPERVISOR", "role_label": "Supervisor"},
}

MOVIMENTACAO_SEM_RESPONSAVEIS_MSG = "Não há jardineiros ou supervisores ativos disponíveis."


def tipo_movimentacao_exige_responsavel(tipo):
    return (tipo or "").strip().upper() in {"TRANSFERIR", "ALTERAR_RESPONSAVEL_DESTINO"}


def tipo_movimentacao_exige_destino(tipo):
    return (tipo or "").strip().upper() in {"ALTERAR_DESTINO", "ALTERAR_RESPONSAVEL_DESTINO"}


def formatar_label_responsavel(usuario):
    return f"{usuario.get('nome')} — {usuario.get('role_label')}"


def main(page: ft.Page):
    page.title = "Teste isolado - Diálogo completo (Etapa B)"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#0b1118"

    def themed_input_style(control):
        # Versão simplificada de themed_input_style (main.py), só com o tema escuro.
        input_bg = ft.Colors.with_opacity(0.40, "#151618")
        input_bg_focus = ft.Colors.with_opacity(0.53, "#1a1b1f")
        input_border = ft.Colors.with_opacity(0.50, "#2d3138")
        input_focus = "#7A7F87"
        input_text = ft.Colors.WHITE
        input_muted = ft.Colors.GREY_400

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
            control.hover_color = "#202227"
        if hasattr(control, "focus_color"):
            control.focus_color = "#2a2d33"
        control.label_style = ft.TextStyle(color=input_muted)
        control.hint_style = ft.TextStyle(color=input_muted)
        if hasattr(control, "text_style"):
            control.text_style = ft.TextStyle(color=input_text)

    def estilo_opcao_dropdown():
        return ft.ButtonStyle(
            color={ft.ControlState.DEFAULT: ft.Colors.WHITE},
            bgcolor={
                ft.ControlState.SELECTED: "#2D6A4F",
                ft.ControlState.HOVERED: "#24313B",
                ft.ControlState.PRESSED: "#31414C",
            },
            padding=ft.Padding.symmetric(horizontal=14, vertical=12),
            text_style={ft.ControlState.DEFAULT: ft.TextStyle(size=14, color=ft.Colors.WHITE)},
            shape=ft.RoundedRectangleBorder(radius=10),
        )

    def aplicar_estilo_dropdown_movimentacao(control):
        # bgcolor no Dropdown controla o fundo do MENU suspenso (não o do campo
        # fechado) - precisa ser sólido para não deixar vazar os controles atrás.
        control.bgcolor = "#161D24"
        control.menu_height = 280
        control.menu_style = ft.MenuStyle(
            bgcolor={ft.ControlState.DEFAULT: "#161D24"},
            shadow_color={ft.ControlState.DEFAULT: ft.Colors.with_opacity(0.30, ft.Colors.BLACK)},
            elevation={ft.ControlState.DEFAULT: 10},
            padding={ft.ControlState.DEFAULT: ft.Padding.symmetric(horizontal=6, vertical=6)},
            side={ft.ControlState.DEFAULT: ft.BorderSide(1, ft.Colors.with_opacity(0.35, ft.Colors.WHITE))},
            shape={ft.ControlState.DEFAULT: ft.RoundedRectangleBorder(radius=14)},
        )

    # ---- 10 controles reais, mesma ordem ----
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
            ft.dropdown.Option(chave, texto, style=estilo_opcao_dropdown())
            for chave, texto in MOVIMENTACAO_TIPO_OPTIONS
        ],
    )
    # Nasce vazio - mesmo padrão do movimentacao_novo_responsavel real (DropdownM2).
    movimentacao_novo_responsavel = ft.DropdownM2(
        label="Novo responsável",
        visible=True,
        helper=MOVIMENTACAO_SEM_RESPONSAVEIS_MSG,
        helper_style=ft.TextStyle(size=11),
        max_menu_height=280,
    )
    movimentacao_destino = ft.TextField(
        label="Destino/local (opcional na transferência)",
        hint_text="Informe o novo local da ferramenta",
        visible=True,
    )
    movimentacao_observacao = ft.TextField(
        label="Observação",
        hint_text="Na devolução ao estoque, informe o motivo.",
        multiline=True,
        min_lines=2,
        max_lines=4,
    )

    for controle in (
        movimentacao_quantidade,
        movimentacao_tipo,
        movimentacao_novo_responsavel,
        movimentacao_destino,
        movimentacao_observacao,
    ):
        themed_input_style(controle)

    aplicar_estilo_dropdown_movimentacao(movimentacao_tipo)

    def atualizar_resumo_operacao_movimentacao():
        tipo = (movimentacao_tipo.value or "").strip().upper()
        novo_responsavel_nome = ""
        if movimentacao_novo_responsavel.value:
            try:
                novo_responsavel_id = int(movimentacao_novo_responsavel.value)
            except (TypeError, ValueError):
                novo_responsavel_id = 0
            info = RESPONSAVEIS_TESTE.get(novo_responsavel_id) or {}
            novo_responsavel_nome = formatar_label_responsavel(info) if info else ""

        movimentacao_resumo_operacao.value = (
            f"[resumo simplificado] tipo={tipo} qtd={movimentacao_quantidade.value} "
            f"novo_responsavel={novo_responsavel_nome or '-'} "
            f"destino={movimentacao_destino.value or '-'}"
        )

    def atualizar_campos_dialogo_movimentacao(e=None):
        tipo = (movimentacao_tipo.value or "").strip().upper()
        movimentacao_novo_responsavel.visible = tipo_movimentacao_exige_responsavel(tipo)
        movimentacao_novo_responsavel.helper = (
            MOVIMENTACAO_SEM_RESPONSAVEIS_MSG if not RESPONSAVEIS_TESTE else None
        )
        movimentacao_destino.visible = tipo in {
            "TRANSFERIR",
            "ALTERAR_DESTINO",
            "ALTERAR_RESPONSAVEL_DESTINO",
        }
        movimentacao_destino.label = (
            "Novo destino/local"
            if tipo_movimentacao_exige_destino(tipo)
            else "Destino/local (opcional na transferência)"
        )
        movimentacao_observacao.label = (
            "Observação / motivo da devolução" if tipo == "DEVOLVER_ESTOQUE" else "Observação"
        )
        atualizar_resumo_operacao_movimentacao()
        if e is not None:
            page.update()

    movimentacao_tipo.on_change = atualizar_campos_dialogo_movimentacao
    movimentacao_quantidade.on_change = lambda e: atualizar_resumo_operacao_movimentacao()
    movimentacao_novo_responsavel.on_change = lambda e: atualizar_resumo_operacao_movimentacao()
    movimentacao_destino.on_change = lambda e: atualizar_resumo_operacao_movimentacao()
    movimentacao_observacao.on_change = lambda e: atualizar_resumo_operacao_movimentacao()

    def fechar_dialogo(e=None):
        dlg.open = False
        page.update()

    def confirmar(e=None):
        fechar_dialogo()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text("Movimentar ferramenta (teste)"),
        content=ft.Container(
            width=520,
            content=ft.Column(
                [
                    movimentacao_ferramenta_nome,
                    movimentacao_ferramenta_resumo,
                    movimentacao_responsavel_atual,
                    movimentacao_quantidade_selecionada,
                    movimentacao_quantidade,
                    movimentacao_tipo,
                    movimentacao_novo_responsavel,
                    movimentacao_destino,
                    movimentacao_observacao,
                    movimentacao_resumo_operacao,
                ],
                spacing=10,
                tight=True,
                scroll=ft.ScrollMode.AUTO,
            ),
        ),
        actions=[
            ft.TextButton("Cancelar", on_click=fechar_dialogo),
            ft.Button("Confirmar movimentação", icon=ft.Icons.SWAP_HORIZ, on_click=confirmar),
        ],
    )
    if dlg not in page.overlay:
        page.overlay.append(dlg)

    def abrir_dialogo(e=None):
        opcoes_responsaveis = [
            ft.dropdownm2.Option(
                key=str(uid),
                text=formatar_label_responsavel(info),
                text_style=ft.TextStyle(size=14, color=ft.Colors.WHITE),
            )
            for uid, info in RESPONSAVEIS_TESTE.items()
        ]

        movimentacao_ferramenta_nome.value = "Aparador"
        movimentacao_ferramenta_resumo.value = "Saldo atual: 2 • Entregue inicialmente: 2"
        movimentacao_responsavel_atual.value = "Responsável atual: Luís"
        movimentacao_quantidade_selecionada.value = "Quantidade selecionada: 1"
        movimentacao_quantidade.value = "1"
        movimentacao_tipo.value = "TRANSFERIR"
        movimentacao_novo_responsavel.value = (
            opcoes_responsaveis[0].key if opcoes_responsaveis else None
        )
        movimentacao_tipo.options = [
            ft.dropdown.Option(chave, texto, style=estilo_opcao_dropdown())
            for chave, texto in MOVIMENTACAO_TIPO_OPTIONS
        ]
        movimentacao_novo_responsavel.options = opcoes_responsaveis
        movimentacao_destino.value = ""
        movimentacao_observacao.value = ""
        aplicar_estilo_dropdown_movimentacao(movimentacao_tipo)
        atualizar_campos_dialogo_movimentacao()
        dlg.open = True
        page.update()

    page.add(
        ft.Text("Teste isolado - réplica completa do diálogo (Etapa B)", size=16),
        ft.Button("Abrir diálogo", on_click=abrir_dialogo),
    )


if __name__ == "__main__":
    ft.run(main)
