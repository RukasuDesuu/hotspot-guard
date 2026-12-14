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
    # A figura entra na página com 15,5 cm de largura. Desenhá-la grande e deixar o pandoc
    # encolher foi o erro da primeira versão: o texto chegava na página em corpo 6. Esta é
    # desenhada perto do tamanho final, com pouca palavra por caixa — o detalhe vai na nota
    # abaixo da figura, que é texto do corpo.
    fig, ax = plt.subplots(figsize=(5.15, 3.35))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 72)
    ax.axis("off")

    # --- planta -----------------------------------------------------------
    box(ax, 0.5, 15, 31, 47.5, "", fill=PLANT_FILL, style="round,pad=0.01")
    ax.text(16.0, 69.0, "PLANTA", ha="center", va="center", fontsize=9.5, fontweight="bold")
    ax.text(16.0, 65.3, "firmware no ESP32", ha="center", va="center", fontsize=8, color="#444444")

    box(ax, 2.0, 54.5, 28, 6.5, "Perfil de carga $K(t)$", size=8.4)
    box(ax, 2.0, 44.5, 28, 8.5, "Modelo térmico\nIEC 60076-7", size=8.4)
    box(ax, 2.0, 35.5, 28, 7.0, "Sensores\n$\\sigma$ = 0,300 K", size=8.4)
    box(ax, 2.0, 26.5, 28, 7.0, "Cliente HTTP\ncom buffer", size=8.4)
    box(ax, 2.0, 17.5, 28, 7.0, "Painel HTML", size=8.4)

    # --- gêmeo ------------------------------------------------------------
    box(ax, 68.5, 15, 31, 47.5, "", fill=TWIN_FILL, style="round,pad=0.01")
    ax.text(84.5, 69.0, "GÊMEO", ha="center", va="center", fontsize=9.5, fontweight="bold")
    ax.text(84.5, 65.3, "serviço HTTP", ha="center", va="center", fontsize=8, color="#444444")

    box(ax, 70.0, 54.5, 28, 6.5, "Modelo nominal", size=8.4)
    box(ax, 70.0, 46.5, 28, 6.5, "Resíduo", size=8.4)
    box(ax, 70.0, 38.5, 28, 6.5, "Banda de incerteza", size=8.4)
    box(ax, 70.0, 30.5, 28, 6.5, "CUSUM  $h$ = 12", size=8.4)
    box(ax, 70.0, 22.5, 28, 6.5, "Alarme e hipótese", size=8.4)
    box(ax, 70.0, 15.5, 28, 5.8, "Vida consumida", size=8.4)

    for y0, y1 in ((54.5, 53.0), (44.5, 42.5), (35.5, 33.5), (26.5, 24.5)):
        arrow(ax, (16.0, y0), (16.0, y1))
    for y0, y1 in ((54.5, 53.0), (46.5, 45.0), (38.5, 37.0), (30.5, 29.0), (22.5, 21.3)):
        arrow(ax, (84.5, y0), (84.5, y1))

    # injeção de falhas: entra só na planta
    box(ax, 36.5, 45.5, 27, 7.0, "Injeção de falhas\nF-001 a F-005", fill=FAULT_FILL, size=8.4)
    arrow(ax, (36.3, 49.0), (31.3, 49.0))

    # o ensaio de identificação fixa os parâmetros do gêmeo
    box(ax, 36.5, 54.5, 27, 6.5, "Ensaio de\nidentificação", size=8.4)
    arrow(ax, (63.8, 57.8), (68.7, 57.8))

    # --- enlace -----------------------------------------------------------
    arrow(ax, (31.3, 36.0), (68.3, 36.0), lw=1.4)
    ax.text(50, 37.4, "uma amostra", ha="center", va="center", fontsize=8.4)

    arrow(ax, (68.3, 29.5), (31.3, 29.5), lw=1.1, dashed=True)
    ax.text(50, 30.9, "resposta", ha="center", va="center", fontsize=8.4)

    ax.text(
        50,
        24.0,
        "sem ação de controle",
        ha="center",
        va="center",
        fontsize=7.8,
        style="italic",
        color="#555555",
    )

    # persistência
    box(ax, 70.0, 6.0, 28, 6.0, "SQLite + Parquet", size=8.4)
    arrow(ax, (84.5, 15.4), (84.5, 12.3))

    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    fig.savefig(path, dpi=DPI)
    print(f"{path} escrito")


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "figura-1-diagrama-blocos.png")
