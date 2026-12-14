"""Gera a Figura 1 do artigo: diagrama de blocos do sistema.

A figura é desenhada por script, e não por editor gráfico, porque cada caixa
nomeia um módulo que existe no repositório: quando um módulo muda de nome ou de
constante, o diff deste arquivo mostra o que a figura passou a afirmar. A saída
sai em 300 dpi porque é o mínimo que o modelo de artigo exige para figura.

Uso: python3 figura-1-diagrama-blocos.py [saida.png]
"""

from __future__ import annotations

import sys

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

DPI = 300

# A identificação dos autores e da instituição fica fora da figura: a submissão
# é às cegas, e a figura viaja solta na pasta de imagens do entregável.
PLANT_FILL = "#eef2f7"
TWIN_FILL = "#f3f0ea"
BOX_FILL = "#ffffff"
FAULT_FILL = "#fbeaea"
EDGE = "#333333"

plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.sans-serif": ["Liberation Sans", "DejaVu Sans"],
        "savefig.facecolor": "white",
    }
)


def box(ax, x, y, w, h, text, *, fill=BOX_FILL, size=8.2, weight="normal", style="round,pad=0.02"):
    ax.add_patch(
        FancyBboxPatch(
            (x, y),
            w,
            h,
            boxstyle=style,
            linewidth=0.9,
            edgecolor=EDGE,
            facecolor=fill,
            mutation_aspect=0.5,
        )
    )
    ax.text(
        x + w / 2,
        y + h / 2,
        text,
        ha="center",
        va="center",
        fontsize=size,
        fontweight=weight,
        linespacing=1.35,
        color="#111111",
    )


def arrow(ax, p0, p1, *, style="-|>", lw=1.1, color=EDGE, dashed=False):
    ax.add_patch(
        FancyArrowPatch(
            p0,
            p1,
            arrowstyle=style,
            mutation_scale=11,
            linewidth=lw,
            color=color,
            linestyle=(0, (4, 2.5)) if dashed else "solid",
            shrinkA=0,
            shrinkB=0,
        )
    )


def build(path: str) -> None:
    fig, ax = plt.subplots(figsize=(10.0, 6.4))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 64)
    ax.axis("off")

    # --- planta -----------------------------------------------------------
    box(ax, 2, 10, 32, 50, "", fill=PLANT_FILL, style="round,pad=0.01")
    ax.text(18, 57.4, "PLANTA", ha="center", va="center", fontsize=9.6, fontweight="bold")
    ax.text(
        18,
        54.6,
        "firmware C++ no ESP32 (simulado no Wokwi)",
        ha="center",
        va="center",
        fontsize=7.6,
        color="#444444",
    )

    box(ax, 4.5, 47.0, 27, 5.6, "Perfil diário de carga $K(t)$ em memória de programa")
    box(
        ax,
        4.5,
        37.6,
        27,
        7.6,
        "Modelo térmico IEC 60076-7\nEq. (5) a (8), Runge-Kutta de 4ª ordem, $dt$ = 1 s",
    )
    box(
        ax,
        4.5,
        30.0,
        27,
        5.8,
        "Sensores simulados\nruído gaussiano, $\\sigma$ = 0,300 K, semente explícita",
    )
    box(
        ax,
        4.5,
        19.4,
        27,
        8.8,
        "Cliente HTTP\n"
        "tempo limite e repetição com espera exponencial\n"
        "anel de 300 amostras drenado em ordem",
    )
    box(ax, 4.5, 12.0, 27, 5.6, "Painel HTML embarcado\ncurvas, banda, CUSUM, alarme e hipótese")

    # --- gêmeo ------------------------------------------------------------
    box(ax, 66, 10, 32, 50, "", fill=TWIN_FILL, style="round,pad=0.01")
    ax.text(82, 57.4, "GÊMEO", ha="center", va="center", fontsize=9.6, fontweight="bold")
    ax.text(
        82,
        54.6,
        "serviço HTTP em Python (FastAPI), fora da malha",
        ha="center",
        va="center",
        fontsize=7.6,
        color="#444444",
    )

    box(
        ax,
        68.5,
        46.2,
        27,
        6.4,
        "Modelo nominal IEC 60076-7\nmesmas equações, integração LSODA",
    )
    box(ax, 68.5, 40.2, 27, 4.8, "Resíduo  $r = $ medido $-$ previsto")
    box(
        ax,
        68.5,
        33.0,
        27,
        6.0,
        "Banda de incerteza do resíduo\nMonte Carlo, $N$ = 500, em cache",
    )
    box(
        ax,
        68.5,
        25.8,
        27,
        6.0,
        "CUSUM bilateral de Page\n$k$ = 0,5 $\\sigma$,  $h$ = 12",
    )
    box(
        ax,
        68.5,
        18.6,
        27,
        6.0,
        "Alarme com histerese\ne hipótese de falha por árvore de decisão",
    )
    box(
        ax,
        68.5,
        12.0,
        27,
        5.4,
        "Estimador de vida consumida\nlei de Arrhenius sobre o ponto quente",
    )

    # fluxo interno de cada lado
    for x, ys in ((18, (47.0, 45.2)), (18, (37.6, 35.8)), (18, (30.0, 28.2))):
        arrow(ax, (x, ys[0]), (x, ys[1]))
    for ys in ((46.2, 45.0), (40.2, 39.0), (33.0, 31.8), (25.8, 24.6)):
        arrow(ax, (82, ys[0]), (82, ys[1]))

    # injeção de falhas: entra só na planta
    box(
        ax,
        36.5,
        40.0,
        27,
        6.6,
        "Injeção de falhas F-001 a F-005\n"
        "rota autenticada do próprio microcontrolador;\n"
        "altera a planta, e só a planta",
        fill=FAULT_FILL,
        size=7.8,
    )
    arrow(ax, (36.3, 42.0), (31.8, 42.0))

    # ensaio de identificação alimenta os parâmetros do gêmeo
    box(
        ax,
        36.5,
        48.6,
        27,
        7.0,
        "Ensaio de identificação\n"
        "degrau + PRBS, mínimos quadrados limitados,\n"
        "IC 95 % simultâneo e qualificação de $\\pm$10 %",
        size=7.8,
    )
    arrow(ax, (63.8, 51.5), (68.3, 49.4))

    # --- enlace -----------------------------------------------------------
    arrow(ax, (34.2, 26.4), (65.8, 26.4), lw=1.5)
    ax.text(
        50,
        28.9,
        "POST /twin/step",
        ha="center",
        va="center",
        fontsize=8.6,
        fontweight="bold",
        family="monospace",
    )
    ax.text(
        50,
        27.0,
        "uma amostra por passo: $t$, $K$, $\\theta_a$, $\\theta_o$, $\\theta_h$",
        ha="center",
        va="center",
        fontsize=7.8,
        color="#333333",
    )

    arrow(ax, (65.8, 21.6), (34.2, 21.6), lw=1.2, dashed=True)
    ax.text(
        50,
        19.9,
        "resposta JSON: previsão, resíduo, $\\sigma$ da banda,\n"
        "estado do CUSUM, alarme, hipótese e vida consumida",
        ha="center",
        va="center",
        fontsize=7.8,
        color="#333333",
    )
    ax.text(
        50,
        15.6,
        "A resposta alimenta apenas o painel:\nnão há ação de controle sobre a planta.",
        ha="center",
        va="center",
        fontsize=7.8,
        style="italic",
        color="#555555",
    )

    # persistência
    box(
        ax,
        68.5,
        3.4,
        27,
        5.0,
        "Persistência por sessão\nestado em SQLite e amostras em Parquet",
        size=7.8,
    )
    arrow(ax, (82, 11.9), (82, 8.6))

    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    fig.savefig(path, dpi=DPI)
    print(f"{path} escrito")


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "figura-1-diagrama-blocos.png")
