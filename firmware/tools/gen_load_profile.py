#!/usr/bin/env python3
"""Gera a tabela PROGMEM de `firmware/src/load_profile.cpp`.

Fora do build: PlatformIO só compila `src/`, e o clang-format do CI só olha
`src/`, `include/` e `test/`. Este script existe para dar procedência à tabela — nenhum
dos 1440 números é digitado à mão, todos saem das 24 âncoras horárias abaixo.

Uso:
    python3 firmware/tools/gen_load_profile.py
    python3 firmware/tools/gen_load_profile.py --check

Sem argumento, imprime na stdout o bloco C++ da tabela, pronto para colar em
`load_profile.cpp`. Com `--check`, não imprime nada em stdout: regenera a
tabela, extrai a que está commitada em `src/load_profile.cpp` e sai com
código 1 se divergirem — é o que o CI roda para garantir que o script continua
sendo, de fato, a fonte da tabela (nada aqui builda com PlatformIO nem passa
pelo clang-format, então sem esse passo uma tabela desatualizada não seria
pega por nenhum outro job). Sem dependências: só a stdlib, para que qualquer
pessoa consiga regenerar e conferir byte a byte o que está commitado.

Por que spline cúbica periódica e não interpolação linear das âncoras:
a DoD da issue #2 exige que a emenda do dia (ponto 1439 → ponto 0) case em
valor *e* em inclinação. Uma spline cúbica com condição de contorno periódica é
C² no anel inteiro, incluindo a emenda — a curva reamostrada em 1440 pontos
herda essa continuidade, e o degrau residual fica no nível da quantização.
Interpolar linearmente as âncoras deixaria quinas em toda hora cheia, o que
excitaria o modelo térmico com derivadas descontínuas sem necessidade física.
"""

from __future__ import annotations

import pathlib
import re
import sys

# Caminho da tabela commitada, relativo a este script — usado só por --check.
DEFAULT_TABLE_PATH = pathlib.Path(__file__).resolve().parent.parent / "src" / "load_profile.cpp"

# Curva de carga residencial diária típica (perfil ONS), normalizada em
# K = I/I_r com o pico das 19 h valendo a corrente nominal (K = 1.0).
#
# A forma reproduz o que caracteriza um alimentador residencial brasileiro:
# vale profundo de madrugada (mínimo às 4 h, ~0.41), rampa matinal, patamar
# morno no meio do dia sustentado por refrigeração/comércio leve, leve recuo à
# tarde e a ponta pronunciada de 18 h–21 h, quando chuveiro, cocção e
# iluminação se somam. Fator de carga resultante ≈ 0.65, dentro da faixa
# esperada (0.5–0.7) para esse tipo de carga.
#
# Índice = hora cheia (0..23), valor = K naquela hora.
HOURLY_ANCHORS: tuple[float, ...] = (
    0.55,  # 00 h
    0.48,  # 01 h
    0.44,  # 02 h
    0.42,  # 03 h
    0.41,  # 04 h — mínimo diário
    0.44,  # 05 h
    0.52,  # 06 h
    0.60,  # 07 h
    0.64,  # 08 h
    0.66,  # 09 h
    0.67,  # 10 h
    0.68,  # 11 h
    0.70,  # 12 h
    0.68,  # 13 h
    0.66,  # 14 h
    0.65,  # 15 h
    0.66,  # 16 h
    0.72,  # 17 h
    0.88,  # 18 h
    1.00,  # 19 h — ponta
    0.98,  # 20 h
    0.90,  # 21 h
    0.78,  # 22 h
    0.65,  # 23 h
)

POINTS = 1440  # 1 ponto por minuto simulado
SCALE = 10000  # K armazenado como uint16 em unidades de 1e-4


def periodic_spline_moments(y: tuple[float, ...]) -> list[float]:
    """Segundas derivadas M_i da spline cúbica periódica sobre nós uniformes.

    Com espaçamento h = 1 (uma hora), a continuidade da primeira derivada em
    cada nó dá o sistema cíclico  M[i-1] + 4*M[i] + M[i+1] = 6*(y[i+1] - 2*y[i]
    + y[i-1]), com os índices tomados módulo n. São 24 incógnitas: eliminação
    de Gauss densa resolve em microssegundos e evita depender de numpy/scipy.
    """
    n = len(y)
    a = [[0.0] * (n + 1) for _ in range(n)]
    for i in range(n):
        a[i][(i - 1) % n] += 1.0
        a[i][i] += 4.0
        a[i][(i + 1) % n] += 1.0
        a[i][n] = 6.0 * (y[(i + 1) % n] - 2.0 * y[i] + y[(i - 1) % n])

    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        a[col], a[pivot] = a[pivot], a[col]
        inv = 1.0 / a[col][col]
        for j in range(col, n + 1):
            a[col][j] *= inv
        for row in range(n):
            if row == col or a[row][col] == 0.0:
                continue
            factor = a[row][col]
            for j in range(col, n + 1):
                a[row][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


def resample(y: tuple[float, ...], points: int) -> list[float]:
    """Avalia a spline periódica em `points` amostras igualmente espaçadas."""
    n = len(y)
    m = periodic_spline_moments(y)
    out: list[float] = []
    for idx in range(points):
        x = idx * n / points  # posição em horas
        i = int(x) % n
        j = (i + 1) % n
        t = x - int(x)  # fração dentro do intervalo de 1 h
        u = 1.0 - t
        value = (
            m[i] * u**3 / 6.0
            + m[j] * t**3 / 6.0
            + (y[i] - m[i] / 6.0) * u
            + (y[j] - m[j] / 6.0) * t
        )
        out.append(value)
    return out


def quantize(values: list[float]) -> list[int]:
    """K real → uint16 em unidades de 1e-4, com clamp na faixa física."""
    return [max(0, min(65535, round(v * SCALE))) for v in values]


def emit(counts: list[int]) -> str:
    """Corpo da lista de inicialização: 12 valores por linha, com o horário.

    A grade alinhada só sobrevive porque a tabela fica entre `clang-format
    off/on` no .cpp — solta, a lista seria reempacotada de um jeito que depende
    da versão do clang-format, e o CI (que roda outra versão) acusaria diff.
    Cada linha cabe em 97 colunas, abaixo do ColumnLimit de 100 do projeto.
    """
    lines = []
    for start in range(0, len(counts), 12):
        row = ", ".join(f"{v:5d}" for v in counts[start : start + 12])
        lines.append(f"    {row},  // {start // 60:02d}:{start % 60:02d}")
    return "\n".join(lines)


def load_committed_table(path: pathlib.Path) -> list[int]:
    """Extrai os uint16 da tabela `kProfile` já commitada em `load_profile.cpp`."""
    text = path.read_text(encoding="utf-8")
    match = re.search(r"kProfile\[kPoints\]\s*PROGMEM\s*=\s*\{(.*?)\};", text, re.DOTALL)
    if match is None:
        raise ValueError(f"tabela kProfile não encontrada em {path}")
    body = re.sub(r"//.*", "", match.group(1))
    return [int(tok) for tok in re.findall(r"\d+", body)]


def check(path: pathlib.Path) -> bool:
    """Regenera a tabela e confere, ponto a ponto, contra o que está commitado."""
    expected = quantize(resample(HOURLY_ANCHORS, POINTS))
    actual = load_committed_table(path)
    if len(actual) != len(expected):
        print(
            f"DIVERGENCIA: {path} tem {len(actual)} pontos, o gerador produz "
            f"{len(expected)}.",
            file=sys.stderr,
        )
        return False

    mismatches = [(i, e, a) for i, (e, a) in enumerate(zip(expected, actual)) if e != a]
    if not mismatches:
        print(f"OK: {path} bate com o gerador ({len(expected)} pontos).", file=sys.stderr)
        return True

    print(
        f"DIVERGENCIA: {len(mismatches)} de {len(expected)} pontos nao batem entre "
        f"o gerador e {path}. Rode `python3 {pathlib.Path(__file__).name}` e cole o "
        "bloco novo em load_profile.cpp.",
        file=sys.stderr,
    )
    for i, expected_v, actual_v in mismatches[:10]:
        print(f"  indice {i}: gerador={expected_v} commitado={actual_v}", file=sys.stderr)
    return False


def main() -> None:
    if "--check" in sys.argv:
        sys.exit(0 if check(DEFAULT_TABLE_PATH) else 1)

    counts = quantize(resample(HOURLY_ANCHORS, POINTS))
    seam = abs(counts[0] - counts[-1])
    inner = max(abs(counts[i + 1] - counts[i]) for i in range(len(counts) - 1))
    print(
        f"pontos={len(counts)} min={min(counts)} max={max(counts)} "
        f"|delta| na emenda={seam} vs |delta| maximo interno={inner} (unidades de 1e-4)",
        file=sys.stderr,
    )
    print(emit(counts))


if __name__ == "__main__":
    main()
