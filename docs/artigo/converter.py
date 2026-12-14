"""Converte o artigo para .docx e aplica o que o modelo do IFSP pede e o pandoc não faz.

O pandoc resolve estrutura, figuras, tabelas, notas e equações, mas três coisas
do modelo não saem dele: o título do artigo é centralizado enquanto os demais
títulos de nível 1 ficam à esquerda, as tabelas acadêmicas levam fio em cima, sob
o cabeçalho e embaixo, e a lista de referências é alinhada à esquerda, não
justificada (ABNT NBR 6023). Este script roda o pandoc e corrige as três no XML.

Uso: python3 converter.py entrada.md saida.docx [--reference-doc ref.docx]
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

BORDA = (
    "<w:tblBorders>"
    '<w:top w:val="single" w:sz="8" w:space="0" w:color="000000"/>'
    '<w:bottom w:val="single" w:sz="8" w:space="0" w:color="000000"/>'
    '<w:insideH w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
    '<w:insideV w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
    '<w:left w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
    '<w:right w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
    "</w:tblBorders>"
)
# fio sob o cabeçalho: vai na primeira linha, não no estilo, porque o pandoc
# não marca a linha de cabeçalho com um estilo próprio
FIO_CABECALHO = '<w:tcBorders><w:bottom w:val="single" w:sz="8" w:space="0" w:color="000000"/></w:tcBorders>'


def _centraliza_titulo(xml: str) -> str:
    """Centraliza só o primeiro título de nível 1, que é o título do artigo."""
    i = xml.find('<w:pStyle w:val="Heading1"')
    if i < 0:
        return xml
    fim = xml.find("</w:pPr>", i)
    return xml[:fim] + '<w:jc w:val="center"/>' + xml[fim:]


def _bordas(xml: str) -> str:
    """Fio em cima, sob o cabeçalho e embaixo, no estilo acadêmico."""
    # A ordem dentro de <w:tblPr> é fixada pelo esquema: tblStyle, tblW, ...,
    # tblBorders, tblLayout. Fora de ordem, o leitor descarta os dois elementos
    # — e sem `fixed` ele refaz as larguras pelo conteúdo, ignorando a grade e
    # voltando a quebrar palavra ao meio nas colunas estreitas.
    xml = re.sub(
        r"(<w:tblW[^/]*/>)",
        r"\1" + BORDA + '<w:tblLayout w:type="fixed"/>',
        xml,
    )
    saida: list[str] = []
    for bloco in re.split(r"(<w:tbl>)", xml):
        if saida and saida[-1] == "<w:tbl>":
            primeira = bloco.find("</w:tr>")
            if primeira > 0:
                cabecalho = bloco[:primeira]
                cabecalho = cabecalho.replace("<w:tcPr>", "<w:tcPr>" + FIO_CABECALHO)
                bloco = cabecalho + bloco[primeira:]
        saida.append(bloco)
    return "".join(saida)


def _largura_total(xml: str) -> str:
    """Estica as tabelas até a largura útil da página.

    O pandoc fixa a grade em 7 920 twips (5,5 polegadas), a largura que ele
    supõe para o texto, e marca a tabela como 100 %. Quem honra a marca estica,
    quem honra a grade deixa a tabela estreita e quebra palavra ao meio. Reescrever
    a grade na medida desta página faz as duas leituras coincidirem.
    """
    pg = re.search(r'<w:pgSz [^/]*w:w="(\d+)"', xml)
    mar = re.search(r"<w:pgMar [^/]*/>", xml)
    if not pg or not mar:
        return xml
    esq = re.search(r'w:left="(\d+)"', mar.group(0))
    dir_ = re.search(r'w:right="(\d+)"', mar.group(0))
    if not esq or not dir_:
        return xml
    util = int(pg.group(1)) - int(esq.group(1)) - int(dir_.group(1))

    def grade(m: re.Match[str]) -> str:
        larguras = [int(v) for v in re.findall(r'<w:gridCol w:w="(\d+)"', m.group(0))]
        total = sum(larguras) or 1
        novas = [round(v / total * util) for v in larguras]
        novas[-1] += util - sum(novas)
        colunas = "".join(f'<w:gridCol w:w="{v}"/>' for v in novas)
        return f"<w:tblGrid>{colunas}</w:tblGrid>"

    return re.sub(r"<w:tblGrid>.*?</w:tblGrid>", grade, xml, flags=re.DOTALL)


def _referencias_a_esquerda(xml: str) -> str:
    """A lista de referências é alinhada à esquerda (ABNT NBR 6023)."""
    marca = xml.find("Referências")
    if marca < 0:
        return xml
    inicio = xml.find("<w:p ", marca)
    if inicio < 0:
        inicio = xml.find("<w:p>", marca)
    cabeca, cauda = xml[:inicio], xml[inicio:]
    cauda = cauda.replace('<w:jc w:val="both"/>', '<w:jc w:val="left"/>')
    # parágrafo sem jc herda o justificado do estilo: declara o alinhamento
    cauda = re.sub(
        r'(<w:pStyle w:val="(?:BodyText|FirstParagraph)"/>)(?!.{0,200}?<w:jc )',
        r'\1<w:jc w:val="left"/>',
        cauda,
    )
    return cabeca + cauda


def patch(caminho: Path) -> None:
    temporario = caminho.with_suffix(".tmp.docx")
    with (
        zipfile.ZipFile(caminho) as origem,
        zipfile.ZipFile(temporario, "w", zipfile.ZIP_DEFLATED) as destino,
    ):
        for item in origem.infolist():
            dados = origem.read(item.filename)
            if item.filename == "word/document.xml":
                xml = dados.decode("utf-8")
                xml = _centraliza_titulo(xml)
                xml = _bordas(xml)
                xml = _largura_total(xml)
                xml = _referencias_a_esquerda(xml)
                dados = xml.encode("utf-8")
            destino.writestr(item, dados)
    shutil.move(str(temporario), str(caminho))


def main() -> None:
    argv = sys.argv[1:]
    referencia = None
    if "--reference-doc" in argv:
        i = argv.index("--reference-doc")
        referencia = argv[i + 1]
        del argv[i : i + 2]
    entrada, saida = Path(argv[0]), Path(argv[1])
    comando = [
        "pandoc",
        "-f",
        "markdown-implicit_figures",
        str(entrada),
        "--resource-path",
        str(Path(__file__).parent),
        "-o",
        str(saida),
    ]
    if referencia:
        comando += ["--reference-doc", referencia]
    subprocess.run(comando, check=True)
    patch(saida)
    print(f"{saida} escrito")


if __name__ == "__main__":
    main()
