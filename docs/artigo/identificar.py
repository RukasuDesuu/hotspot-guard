"""Escreve a versão identificada do artigo a partir da versão às cegas.

O `artigo.md` é escrito sem nomes, instituição ou câmpus, porque é essa a forma
que a submissão pede. A entrega ao grupo, porém, quer o artigo identificado — é
o que diz o nome da pasta `01 - Template com identificação`. Manter dois textos
faria o segundo envelhecer na primeira correção do primeiro, então a versão
identificada é *gerada*: este script troca a assinatura, acrescenta as notas de
rodapé de identificação e resolve "Autor N" para o nome de cada um.

Os dados vêm de `ficha-dados.md` §2 e são só os públicos: nome, afiliação,
ORCID e, do orientador, o e-mail institucional que a página do câmpus publica.
CPF, celular e e-mail dos alunos não entram aqui nem no repositório: o modelo
pede um e-mail por autor, então eles entram em tempo de geração, por um arquivo
de contatos que fica fora do repositório (a fonte é a ficha oficial, pasta 04 do
Drive). Sem esse arquivo o e-mail de cada aluno sai como lacuna visível, que é
melhor que um endereço inventado.

Uso: python3 identificar.py [artigo.md] [artigo-identificado.md] [--contatos arquivo]

O arquivo de contatos tem uma linha `rotulo=email` por autor, com o rótulo da
versão às cegas (`Autor 1`, `Autor 2`, `Autor 3`, `Orientador`); `#` comenta.
"""

from __future__ import annotations

import sys
from pathlib import Path

ALUNO = (
    "Graduando em Engenharia de Controle e Automação, Instituto Federal de Educação, Ciência e "
    "Tecnologia de São Paulo, Câmpus São José dos Campos."
)
ORIENTADOR = (
    "Professor Titular, Instituto Federal de Educação, Ciência e Tecnologia de São Paulo, "
    "Câmpus São José dos Campos."
)

# ordem de autoria definida pelo grupo em 2026-12-04; o orientador é o último autor
AUTORES = (
    ("Autor 1", "Paulo Ricardo Rotband Rangel", ALUNO, "0009-0008-6492-0339", None),
    ("Autor 2", "Lucas Camargo Ekroth", ALUNO, "0009-0004-5589-7860", None),
    ("Autor 3", "César Henrique Almeida Kerber", ALUNO, "0009-0002-3987-0575", None),
    (
        "Orientador",
        "Valdeci Donizete Gonçalves",
        ORIENTADOR,
        "0009-0006-0188-4540",
        "valdecidgoncalves@ifsp.edu.br",
    ),
)

# sem chamadas de nota: a versão às cegas não traz as notas de identificação,
# e o marcador solto sai como dígito colado ao rótulo ("Autor 11")
ASSINATURA_CEGA = "Autor 1, Autor 2, Autor 3, Orientador"

AVISO = """<!--
GERADO por identificar.py a partir de artigo.md — não editar à mão: a próxima
geração desfaz. Corrija o artigo.md, ou este script, e gere de novo.
-->"""


def _contatos(caminho: Path) -> dict[str, str]:
    mapa: dict[str, str] = {}
    for linha in caminho.read_text().splitlines():
        linha = linha.split("#", 1)[0].strip()
        if not linha:
            continue
        rotulo, _, email = linha.partition("=")
        mapa[rotulo.strip()] = email.strip()
    desconhecidos = set(mapa) - {rotulo for rotulo, *_ in AUTORES}
    if desconhecidos:
        raise SystemExit(f"rótulo que não existe na assinatura: {sorted(desconhecidos)}")
    return mapa


def _com_contatos(mapa: dict[str, str]) -> None:
    global AUTORES
    AUTORES = tuple(
        (rotulo, nome, vinculo, orcid, mapa.get(rotulo) or email)
        for rotulo, nome, vinculo, orcid, email in AUTORES
    )


def _assinatura() -> str:
    return ", ".join(f"{nome}[^{i}]" for i, (_, nome, _, _, _) in enumerate(AUTORES, start=1))


def _notas() -> str:
    linhas = []
    for i, (_, _, vinculo, orcid, email) in enumerate(AUTORES, start=1):
        # o e-mail de quem ainda não informou o institucional fica como lacuna visível: o modelo
        # pede um por autor, e inventar um endereço é pior que mostrar o que falta
        contato = email or "[ e-mail institucional ]"
        correspondente = " Autor correspondente." if i == len(AUTORES) else ""
        linhas.append(f"[^{i}]: {vinculo} E-mail: {contato}. ORCID: {orcid}.{correspondente}")
    return "\n\n".join(linhas)


# o endereço do repositório identifica os autores, então ele só existe na versão identificada
DADOS_CEGO = """disponíveis mediante solicitação ao autor
correspondente."""
DADOS_IDENTIFICADO = """disponíveis em
https://github.com/RukasuDesuu/hotspot-guard."""


# o comentário que manda identificar os autores deixa de valer no arquivo identificado
INSTRUCAO_CEGA = """<!-- Na versão final aprovada, substituir pelos nomes completos sem abreviações, na ordem de
contribuição, com o orientador por último, e preencher as notas de rodapé no padrão IFSP:
curso ou titulação, vínculo de bolsa, instituição, câmpus, e-mail institucional e ORCID.
Nome de citação e ORCID de cada autor estão em ficha-dados.md; CPF, celular e e-mail só na
ficha oficial, pasta 04 do Drive. -->

"""


def identificar(texto: str) -> str:
    if ASSINATURA_CEGA not in texto:
        raise SystemExit("a assinatura às cegas não está no artigo: o cabeçalho mudou de forma")
    texto = texto.replace(ASSINATURA_CEGA, _assinatura() + "\n\n" + _notas(), 1)
    texto = texto.replace(INSTRUCAO_CEGA, "", 1)
    texto = texto.replace(
        "Escrito na forma de avaliação às cegas: sem nomes, instituição ou câmpus no corpo.",
        "Versão identificada, gerada da versão às cegas por identificar.py.",
        1,
    )
    if DADOS_CEGO not in texto:
        raise SystemExit("a frase de disponibilidade dos dados mudou de forma")
    texto = texto.replace(DADOS_CEGO, DADOS_IDENTIFICADO, 1)
    for rotulo, nome, _, _, _ in AUTORES:
        texto = texto.replace(f"| {rotulo} |", f"| {nome} |")
    return AVISO + "\n" + texto


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--contatos" in argv:
        i = argv.index("--contatos")
        _com_contatos(_contatos(Path(argv[i + 1])))
        del argv[i : i + 2]
    origem = Path(argv[0] if argv else "artigo.md")
    destino = Path(argv[1] if len(argv) > 1 else "artigo-identificado.md")
    destino.write_text(identificar(origem.read_text()))
    print(f"{destino} escrito")
