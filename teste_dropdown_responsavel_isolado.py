import time

import flet as ft

# Teste isolado - "Novo responsável" como Dropdown (em vez da lista de Containers
# clicáveis atual), para avaliar se dá pra compactar a UI sem reintroduzir a "caixa
# cinza" que fez a gente abandonar Dropdown/DropdownM2 para esse campo especificamente.
#
# HISTÓRICO IMPORTANTE (ver comentários em main.py perto de
# movimentacao_novo_responsavel_estado): o Dropdown/DropdownM2 antigo desse campo
# ficava "preso aberto" (caixa cinza) quando REAPROVEITADO com .options atribuídas
# dinamicamente após uma busca de rede - redesenho forçado, troca M3->M2 e THREADING
# foram tentados e nenhum resolveu; só abandonar Dropdown resolveu. Ou seja, mover a
# busca pra thread (o que este teste faz) já foi tentado antes e não bastou sozinho -
# a causa raiz separada do "overlay_color" (essa sim resolvida) era outro bug, no
# dropdown de TIPO, não no de responsável.
#
# Por isso este teste:
#   1) cria o Dropdown de responsável VAZIO (igual ao real: nasce sem options);
#   2) popula via page.run_thread (mesmo padrão de carregar_responsaveis_em_thread);
#   3) usa on_select (não on_change - Dropdown não tem essa propriedade de verdade);
#   4) usa só bgcolor/color/text_style simples nas opções, igual ao dropdown de tipo
#      hoje em produção (aplicar_estilo_dropdown_movimentacao/
#      estilo_opcao_dropdown_movimentacao) - nada de overlay_color;
#   5) permite abrir/fechar/reabrir o diálogo VÁRIAS VEZES seguidas, reaproveitando o
#      MESMO Dropdown a cada vez - é exatamente esse reuso repetido que quebrava antes.
#
# Teste visual: abra o diálogo várias vezes seguidas (o botão já reabre automaticamente
# depois de fechar), espere o "Carregando responsáveis..." sumir a cada vez, selecione
# um item do dropdown, digite um nome livre (deve limpar a seleção do dropdown e
# vice-versa), e confira se NUNCA aparece uma caixa cinza ou um dropdown que não abre
# mais depois de algumas repetições.

RESPONSAVEIS_TESTE = [
    {"id": 1, "nome": "Admin", "role": "ADMIN", "role_label": "Administrador"},
    {"id": 2, "nome": "Halan", "role": "SUPERVISOR", "role_label": "Supervisor"},
    {"id": 3, "nome": "Priscila", "role": "JARDINEIRO", "role_label": "Jardineiro"},
    {"id": 4, "nome": "Ricardo", "role": "JARDINEIRO", "role_label": "Jardineiro"},
]


def formatar_label_responsavel(usuario: dict) -> str:
    return f"{usuario.get('nome')} — {usuario.get('role_label')}"


def main(page: ft.Page):
    page.title = "Teste isolado - Dropdown de responsável (reuso dinâmico)"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#0b1118"

    contador_aberturas = {"n": 0}

    def themed_input_style(control):
        input_bg = ft.Colors.with_opacity(0.40, "#151618")
        input_border = ft.Colors.with_opacity(0.50, "#2d3138")
        input_text = ft.Colors.WHITE
        input_muted = ft.Colors.GREY_400

        if hasattr(control, "filled"):
            control.filled = True
        if hasattr(control, "fill_color"):
            control.fill_color = input_bg
        control.bgcolor = input_bg
        control.color = input_text
        control.border_color = input_border
        if hasattr(control, "border_radius"):
            control.border_radius = 14
        if hasattr(control, "content_padding"):
            control.content_padding = ft.Padding.symmetric(horizontal=14, vertical=12)
        control.label_style = ft.TextStyle(color=input_muted)
        control.hint_style = ft.TextStyle(color=input_muted)
        if hasattr(control, "text_style"):
            control.text_style = ft.TextStyle(color=input_text)

    # Cópia fiel de estilo_opcao_dropdown_movimentacao/aplicar_estilo_dropdown_movimentacao
    # (main.py) - mesmas propriedades, sem overlay_color, sem novidade nenhuma de estilo.
    def estilo_opcao_dropdown() -> ft.ButtonStyle:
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

    def aplicar_estilo_dropdown_menu(control: ft.Dropdown):
        fundo_menu = "#161D24"
        borda = ft.Colors.with_opacity(0.35, ft.Colors.WHITE)
        control.bgcolor = fundo_menu
        control.menu_height = 280
        control.menu_style = ft.MenuStyle(
            bgcolor={ft.ControlState.DEFAULT: fundo_menu},
            shadow_color={ft.ControlState.DEFAULT: ft.Colors.with_opacity(0.30, ft.Colors.BLACK)},
            elevation={ft.ControlState.DEFAULT: 10},
            padding={ft.ControlState.DEFAULT: ft.Padding.symmetric(horizontal=6, vertical=6)},
            side={ft.ControlState.DEFAULT: ft.BorderSide(1, borda)},
            shape={ft.ControlState.DEFAULT: ft.RoundedRectangleBorder(radius=14)},
        )

    movimentacao_tipo = ft.Dropdown(
        label="Tipo de movimentação",
        value="TRANSFERIR",
        options=[
            ft.dropdown.Option("TRANSFERIR", "Transferir para outro responsável", style=estilo_opcao_dropdown()),
            ft.dropdown.Option("DEVOLVER_ESTOQUE", "Devolver ao estoque", style=estilo_opcao_dropdown()),
        ],
    )

    # Nasce vazio - só populado depois da "busca de rede" simulada, em thread.
    # É esse exato padrão (Dropdown vazio -> options atribuídas depois, em thread,
    # num controle reaproveitado a cada abertura) que já quebrou antes.
    movimentacao_novo_responsavel_dropdown = ft.Dropdown(
        label="Novo responsável",
        options=[],
        disabled=True,
    )
    movimentacao_novo_responsavel_nome_livre = ft.TextField(
        label="Ou digite um nome",
        hint_text="Para quem ainda não tem cadastro",
    )
    movimentacao_destino = ft.TextField(label="Novo destino/local")
    movimentacao_observacao = ft.TextField(label="Observação", multiline=True, min_lines=2, max_lines=3)
    movimentacao_resumo = ft.Text("", size=12, color=ft.Colors.GREY_400, selectable=True)
    status_carregamento = ft.Text("", size=12, color=ft.Colors.AMBER_300)

    for controle in (
        movimentacao_tipo,
        movimentacao_novo_responsavel_dropdown,
        movimentacao_novo_responsavel_nome_livre,
        movimentacao_destino,
        movimentacao_observacao,
    ):
        themed_input_style(controle)

    aplicar_estilo_dropdown_menu(movimentacao_tipo)
    aplicar_estilo_dropdown_menu(movimentacao_novo_responsavel_dropdown)

    def atualizar_resumo():
        nome_livre = (movimentacao_novo_responsavel_nome_livre.value or "").strip()
        if nome_livre:
            novo_responsavel_label = nome_livre
        else:
            uid = movimentacao_novo_responsavel_dropdown.value
            info = next((r for r in RESPONSAVEIS_TESTE if str(r["id"]) == str(uid)), None)
            novo_responsavel_label = formatar_label_responsavel(info) if info else "-"
        movimentacao_resumo.value = (
            f"[abertura #{contador_aberturas['n']}] tipo={movimentacao_tipo.value} "
            f"novo_responsavel={novo_responsavel_label} destino={movimentacao_destino.value or '-'}"
        )
        page.update()

    def selecionar_no_dropdown(e=None):
        # Mesma exclusão mútua do diálogo real: escolher no dropdown limpa o texto livre.
        if movimentacao_novo_responsavel_dropdown.value:
            movimentacao_novo_responsavel_nome_livre.value = ""
        atualizar_resumo()

    def digitar_nome_livre(e=None):
        # E digitar no texto livre limpa a seleção do dropdown.
        if (movimentacao_novo_responsavel_nome_livre.value or "").strip():
            movimentacao_novo_responsavel_dropdown.value = None
        atualizar_resumo()

    # on_select, não on_change - Dropdown não tem on_change de verdade nessa versão do
    # Flet (só on_select), confirmado contra o pacote instalado no teste automatizado.
    movimentacao_novo_responsavel_dropdown.on_select = selecionar_no_dropdown
    movimentacao_novo_responsavel_nome_livre.on_change = digitar_nome_livre
    movimentacao_tipo.on_select = lambda e: atualizar_resumo()
    movimentacao_destino.on_change = lambda e: atualizar_resumo()
    movimentacao_observacao.on_change = lambda e: atualizar_resumo()

    def fechar_dialogo(e=None):
        dlg.open = False
        page.update()

    def confirmar(e=None):
        fechar_dialogo()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text("Movimentar ferramenta (teste - responsável em Dropdown)"),
        content=ft.Container(
            width=520,
            content=ft.Column(
                [
                    status_carregamento,
                    movimentacao_tipo,
                    movimentacao_novo_responsavel_dropdown,
                    movimentacao_novo_responsavel_nome_livre,
                    movimentacao_destino,
                    movimentacao_observacao,
                    movimentacao_resumo,
                ],
                spacing=10,
                tight=True,
                scroll=ft.ScrollMode.AUTO,
            ),
        ),
        actions=[
            ft.TextButton("Cancelar", on_click=fechar_dialogo),
            ft.Button("Confirmar", icon=ft.Icons.SWAP_HORIZ, on_click=confirmar),
        ],
    )
    if dlg not in page.overlay:
        page.overlay.append(dlg)

    def abrir_dialogo(e=None):
        contador_aberturas["n"] += 1

        movimentacao_tipo.value = "TRANSFERIR"
        movimentacao_destino.value = ""
        movimentacao_observacao.value = ""
        movimentacao_novo_responsavel_nome_livre.value = ""

        # Reseta pra vazio a cada abertura, igual ao real (mostra "Carregando..." até a
        # busca terminar) - é o passo que estressa o reuso do mesmo Dropdown N vezes.
        movimentacao_novo_responsavel_dropdown.options = []
        movimentacao_novo_responsavel_dropdown.value = None
        movimentacao_novo_responsavel_dropdown.disabled = True
        status_carregamento.value = "Carregando responsáveis..."
        movimentacao_resumo.value = ""

        dlg.open = True
        page.update()

        def carregar_responsaveis_em_thread():
            time.sleep(1.2)  # simula a latência real de listar_responsaveis_ativos

            opcoes = [
                ft.dropdown.Option(
                    str(usuario["id"]),
                    formatar_label_responsavel(usuario),
                    style=estilo_opcao_dropdown(),
                )
                for usuario in RESPONSAVEIS_TESTE
            ]
            movimentacao_novo_responsavel_dropdown.options = opcoes
            movimentacao_novo_responsavel_dropdown.value = opcoes[0].key if opcoes else None
            movimentacao_novo_responsavel_dropdown.disabled = False
            status_carregamento.value = ""
            atualizar_resumo()
            page.update()

        page.run_thread(carregar_responsaveis_em_thread)

    page.add(
        ft.Text(
            "Teste isolado - 'Novo responsável' como Dropdown (reuso dinâmico via thread)",
            size=16,
        ),
        ft.Text(
            "Abra o diálogo VÁRIAS vezes seguidas (cancelar e abrir de novo) e confira se"
            " nunca trava numa caixa cinza nem para de abrir depois de algumas repetições.",
            size=12,
            color=ft.Colors.GREY_400,
        ),
        ft.Button("Abrir diálogo", on_click=abrir_dialogo),
    )


if __name__ == "__main__":
    ft.run(main)
