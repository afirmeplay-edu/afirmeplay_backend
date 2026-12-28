# -*- coding: utf-8 -*-
"""Converte uma questão do banco (HTML, LaTeX, imagens no MinIO) para o formato do jogo.

O jogo mostra texto simples e imagens. O que não puder ser mostrado fielmente vira
QuestaoRecusada, com o motivo, em vez de chegar alterado para a turma.
"""
from __future__ import annotations

import base64
import re
import unicodedata
from html.parser import HTMLParser
from io import BytesIO
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from app.mapa_questoes.helpers import gabarito_letter, is_discursive_question, parse_alternatives
from app.utils.pdf_question_image_optimizer import optimize_question_image

LIMITE_IMAGEM = 2_000_000  # caracteres do data URI, igual ao programa do professor
MAX_IMAGENS = 6
_FORMATOS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


class QuestaoRecusada(ValueError):
    """O motivo é mostrado ao professor."""


# ---------------------------------------------------------------- fórmulas

_SOBRESCRITO = dict(zip("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ"))
_SUBSCRITO = dict(zip("0123456789+-=()aeox", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓ"))
_COMANDOS = {
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
    "neq": "≠", "ne": "≠", "approx": "≈", "equiv": "≡", "infty": "∞", "pi": "π", "alpha": "α",
    "beta": "β", "gamma": "γ", "theta": "θ", "delta": "δ", "Delta": "Δ", "circ": "°", "degree": "°",
    "angle": "∠", "in": "∈", "notin": "∉", "cup": "∪", "cap": "∩", "subset": "⊂", "to": "→",
    "rightarrow": "→", "Rightarrow": "⇒", "ldots": "…", "dots": "…", "cdots": "⋯", "quad": " ",
    "left": "", "right": "", "%": "%", "$": "$", "{": "{", "}": "}", ",": " ", ";": " ", ":": " ", " ": " ", "!": "",
}
# Mesma regra de src/utils/renderMath.ts: "$" colado a uma letra (R$, US$) não abre fórmula.
_FORMULA = re.compile(r"\$\$([\s\S]+?)\$\$|(?<![^\W\d_])\$([^$\n]+?)\$")


def _indice(conteudo: str, tabela: Dict[str, str], sinal: str) -> str:
    if conteudo == "°":
        return conteudo
    if all(c in tabela for c in conteudo):
        return "".join(tabela[c] for c in conteudo)
    return f"{sinal}{conteudo}" if len(conteudo) == 1 else f"{sinal}({conteudo})"


def latex_para_texto(latex: str) -> str:
    """Fórmulas de uma linha em texto. Levanta QuestaoRecusada no que não souber mostrar."""
    pos = 0

    def recusar():
        raise QuestaoRecusada("Tem uma fórmula que o jogo ainda não consegue mostrar.")

    def argumento() -> str:
        nonlocal pos
        while pos < len(latex) and latex[pos] == " ":
            pos += 1
        if pos >= len(latex):
            recusar()
        if latex[pos] == "{":
            pos += 1
            return sequencia("}")
        if latex[pos] == "\\":
            return comando()
        pos += 1
        return latex[pos - 1]

    def agrupado(s: str) -> str:
        return s if re.fullmatch(r"[\w,.°]*", s) else f"({s})"

    def comando() -> str:
        nonlocal pos
        m = re.compile(r"\\([A-Za-z]+|.)", re.S).match(latex, pos)
        if not m:
            recusar()
        pos = m.end()
        nome = m.group(1)
        if nome in ("frac", "dfrac", "tfrac"):
            cima, baixo = argumento(), argumento()
            return f"{agrupado(cima)}/{agrupado(baixo)}"
        if nome == "sqrt":
            grau = ""
            if latex[pos:pos + 1] == "[":
                pos += 1
                grau = sequencia("]")
            if grau not in ("", "2", "3", "4"):
                recusar()
            return {"3": "∛", "4": "∜"}.get(grau, "√") + agrupado(argumento())
        if nome in ("text", "mathrm", "mathbf", "textbf"):
            return argumento()
        if nome not in _COMANDOS:
            recusar()
        return _COMANDOS[nome]

    def sequencia(fim: str) -> str:
        nonlocal pos
        saida = ""
        while pos < len(latex):
            c = latex[pos]
            if c == fim:
                pos += 1
                return saida
            if c == "\\":
                saida += comando()
            elif c == "{":
                pos += 1
                saida += sequencia("}")
            elif c in "^_":
                pos += 1
                saida += _indice(argumento(), _SOBRESCRITO if c == "^" else _SUBSCRITO, c)
            elif c in "}&":
                recusar()
            else:
                saida += c
                pos += 1
        if fim:
            recusar()
        return saida

    return sequencia("").strip()


def _formulas(texto: str) -> str:
    return _FORMULA.sub(lambda m: latex_para_texto(m.group(1) or m.group(2)), texto)


# ---------------------------------------------------------------- HTML

_BLOCOS = {
    "p", "div", "li", "ul", "ol", "tr", "table", "tbody", "thead", "h1", "h2", "h3", "h4", "h5", "h6",
    "blockquote", "section", "figure", "figcaption", "pre", "hr",
}
_TAGS = _BLOCOS | {
    "a", "b", "br", "code", "col", "colgroup", "em", "font", "i", "img", "mark", "s", "small", "span", "strike",
    "strong", "style", "script", "sub", "sup", "td", "th", "u", "del", "video", "audio", "iframe", "math", "svg",
}
# "3 < 5" e "a<c" são texto; só as tags conhecidas são marcação.
_MENOR_SOLTO = re.compile(r"<(?!/?(?:%s)\b[^<>]*>)" % "|".join(sorted(_TAGS)), re.I)


class _Leitor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes: List[str] = []
        self.imagens: List[str] = []
        self.sublinhado = False
        self._indices: List[Tuple[str, int]] = []
        self._mudo = 0

    def handle_starttag(self, tag, attrs):
        atributos = dict(attrs)
        if tag in ("script", "style"):
            self._mudo += 1
        elif tag in ("video", "audio", "iframe", "math", "svg"):
            raise QuestaoRecusada("Tem um conteúdo que o jogo não consegue mostrar (vídeo, áudio ou desenho).")
        elif tag == "img":
            self.imagens.append(atributos.get("src") or "")
        elif tag == "br":
            self.partes.append("\n")
        elif tag in _BLOCOS:
            self.partes.append("\n")
        elif tag in ("td", "th"):
            self.partes.append("\t")
        elif tag in ("sup", "sub"):
            self._indices.append((tag, len(self.partes)))
        if tag == "u" or "underline" in (atributos.get("style") or ""):
            self.sublinhado = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._mudo = max(0, self._mudo - 1)
        elif tag in _BLOCOS:
            self.partes.append("\n")
        elif tag in ("sup", "sub") and self._indices:
            tipo, inicio = self._indices.pop()
            conteudo = "".join(self.partes[inicio:]).strip()
            del self.partes[inicio:]
            if conteudo in ("o", "a", "os", "as", "º", "ª"):  # 1<sup>o</sup>
                conteudo = {"o": "º", "a": "ª", "os": "ºs", "as": "ªs"}.get(conteudo, conteudo)
                self.partes.append(conteudo)
            elif conteudo:
                sobre = tipo == "sup"
                self.partes.append(_indice(conteudo, _SOBRESCRITO if sobre else _SUBSCRITO, "^" if sobre else "_"))

    def handle_data(self, data):
        if not self._mudo:
            self.partes.append(data)


def html_para_texto(html: Any) -> Tuple[str, List[str], bool]:
    """Devolve (texto, src das imagens, tem sublinhado). Um parágrafo por linha."""
    leitor = _Leitor()
    bruto = str(html or "")
    # Em texto sem tags as quebras de linha são do autor; em HTML são só espaço.
    if re.search(r"<(p|div|br|li|table)\b", bruto, re.I):
        bruto = re.sub(r"[\r\n]+", " ", bruto)
    leitor.feed(_MENOR_SOLTO.sub("&lt;", bruto))
    leitor.close()
    texto = unicodedata.normalize("NFC", "".join(leitor.partes)).replace("\xa0", " ")
    texto = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", _formulas(texto))
    linhas = []
    for linha in texto.split("\n"):
        celulas = [re.sub(r"\s+", " ", c).strip() for c in linha.split("\t")]
        linha = " | ".join(c for c in celulas if c)
        if linha:
            linhas.append(linha)
    return "\n".join(linhas), leitor.imagens, leitor.sublinhado


# ---------------------------------------------------------------- imagens

def imagem_para_data_uri(dados: bytes, mime: str) -> str:
    """PNG, JPEG ou WebP já reduzido. Outros formatos (ex.: GIF) viram PNG."""
    try:
        resultado = optimize_question_image(dados, mime)
        dados = resultado.data
        with Image.open(BytesIO(dados)) as img:
            img.load()
            tipo = _FORMATOS.get(img.format)
            if not tipo:
                saida = BytesIO()
                img.convert("RGBA").save(saida, "PNG", optimize=True)
                dados, tipo = saida.getvalue(), "image/png"
    except Exception as exc:
        raise QuestaoRecusada("Tem uma imagem que não pôde ser lida.") from exc
    uri = f"data:{tipo};base64,{base64.b64encode(dados).decode('ascii')}"
    if len(uri) > LIMITE_IMAGEM:
        raise QuestaoRecusada("Tem uma imagem grande demais para o jogo.")
    return uri


def _ler_imagem(referencia: Any, catalogo: Dict[str, dict], baixar: Callable[[str, str], bytes]) -> str:
    """referencia: src do HTML ou metadados gravados na alternativa."""
    if isinstance(referencia, dict):
        meta = referencia
        embutida = referencia.get("data") or referencia.get("base64")
    else:
        embutida = referencia if str(referencia).startswith("data:") else None
        achado = re.search(r"/questions/[^/]+/images/([0-9a-fA-F-]{36})", str(referencia))
        meta = catalogo.get(achado.group(1)) if achado else None
    if embutida:
        cabecalho, _, corpo = str(embutida).rpartition(",")
        try:
            return imagem_para_data_uri(base64.b64decode(corpo), cabecalho[5:].split(";")[0] or "image/png")
        except ValueError as exc:
            if isinstance(exc, QuestaoRecusada):
                raise
            raise QuestaoRecusada("Tem uma imagem que não pôde ser lida.") from exc
    meta = catalogo.get(str((meta or {}).get("id")), meta)
    if not meta or not meta.get("minio_bucket") or not meta.get("minio_object_name"):
        # Endereços externos não são baixados: o servidor não deve abrir links do enunciado.
        raise QuestaoRecusada("Tem uma imagem que não está guardada no AfirmePlay.")
    try:
        dados = baixar(meta["minio_bucket"], meta["minio_object_name"])
    except Exception as exc:
        raise QuestaoRecusada("Uma imagem da questão não foi encontrada.") from exc
    return imagem_para_data_uri(dados, meta.get("type") or "image/png")


# ---------------------------------------------------------------- questão

_REFERENCIA = re.compile(r"^\W*(fonte|dispon[ií]vel|adaptad[oa]|acesso em|https?:)", re.I)


def ano_da_serie(nome: Any) -> Optional[int]:
    achado = re.match(r"\s*([1-9])\s*[ºª°o]?\s*ano\b", str(nome or ""), re.I)
    return int(achado.group(1)) if achado else None


def disciplina_do_jogo(nome: Any) -> str:
    chave = unicodedata.normalize("NFD", str(nome or "").strip().lower())
    chave = "".join(c for c in chave if not unicodedata.combining(c))
    if chave == "matematica":
        return "Matemática"
    if chave in ("portugues", "lingua portuguesa"):
        return "Língua Portuguesa"
    raise QuestaoRecusada("O jogo aceita questões de Matemática e Língua Portuguesa.")


def _cabe(texto: str, limite: int, campo: str) -> str:
    # O programa conta em UTF-16, como o JavaScript.
    if len(texto.encode("utf-16-le")) // 2 > limite:
        raise QuestaoRecusada(f"O campo {campo} é longo demais para o jogo.")
    return texto


def converter_questao(
    q: Any, habilidade: str, ano_da_turma: Optional[int], baixar: Callable[[str, str], bytes]
) -> Tuple[Dict[str, Any], List[str]]:
    """Devolve (questão no formato do jogo, avisos)."""
    avisos: List[str] = []
    if is_discursive_question(q.question_type):
        raise QuestaoRecusada("O jogo aceita só questões de múltipla escolha.")
    disciplina = disciplina_do_jogo(q.subject.name if q.subject else None)
    ano = ano_da_serie(q.grade.name) if q.grade else ano_da_turma
    if not ano:
        raise QuestaoRecusada("A questão precisa ser do 1º ao 9º ano.")

    alternativas = parse_alternatives(q.alternatives)
    if not 2 <= len(alternativas) <= 5:
        raise QuestaoRecusada("O jogo aceita de 2 a 5 alternativas.")
    gabarito = gabarito_letter(q.correct_answer, alternativas)
    if not gabarito or gabarito not in "ABCDE"[: len(alternativas)]:
        raise QuestaoRecusada("A questão está sem gabarito válido.")

    catalogo = {str(i["id"]): i for i in (q.images or []) if isinstance(i, dict) and i.get("id")}
    usadas = set()

    def ler(ref):
        if isinstance(ref, dict):
            usadas.add(str(ref.get("id")))
        elif not ref.startswith("data:"):
            usadas.update(re.findall(r"/images/([0-9a-fA-F-]{36})", ref))
        return _ler_imagem(ref, catalogo, baixar)

    paragrafos, imagens, sublinhado = [], [], False
    for campo in (q.formatted_text or q.text, q.secondstatement):
        texto, fontes, marcado = html_para_texto(campo)
        paragrafos += texto.split("\n") if texto else []
        imagens += [ler(f) for f in fontes]
        sublinhado = sublinhado or marcado

    textos, figuras = [], []
    for i, alternativa in enumerate(alternativas):
        if not isinstance(alternativa, dict):
            alternativa = {"text": alternativa}
        rico = alternativa.get("formattedText") or alternativa.get("formatted_text")
        texto, fontes, marcado = html_para_texto(rico or alternativa.get("text") or alternativa.get("answer"))
        if not texto and rico:
            texto = html_para_texto(alternativa.get("text") or alternativa.get("answer"))[0]
        sublinhado = sublinhado or marcado
        imagem = alternativa.get("image") or (fontes[0] if fontes else None)
        if len(fontes) > 1:
            raise QuestaoRecusada("Uma alternativa tem mais de uma imagem.")
        figura = ler(imagem) if imagem else ""
        if not texto and not figura:
            raise QuestaoRecusada(f"A alternativa {'ABCDE'[i]} está vazia.")
        textos.append(_cabe(texto or f"Figura {'ABCDE'[i]}", 6000, "alternativa"))
        figuras.append(figura)

    solucao = str(q.formatted_solution or "")
    # Questões antigas: a figura está no cadastro, mas não aparece no enunciado.
    for iid in catalogo:
        if iid not in usadas and iid not in solucao:
            imagens.append(ler(catalogo[iid]))
    if len(imagens) > MAX_IMAGENS:
        raise QuestaoRecusada(f"O jogo aceita até {MAX_IMAGENS} imagens no enunciado.")

    if not paragrafos:
        if not imagens:
            raise QuestaoRecusada("A questão está sem enunciado.")
        paragrafos = ["Observe a imagem e responda."]
    # O jogo destaca a pergunta e mostra o restante como material de apoio.
    pergunta = next((i for i in range(len(paragrafos) - 1, -1, -1) if not _REFERENCIA.match(paragrafos[i])),
                    len(paragrafos) - 1)
    enunciado = paragrafos.pop(pergunta)

    try:
        explicacao = html_para_texto(q.formatted_solution)[0]
        if re.fullmatch(r"(gabarito\s*:?\s*)?[A-H]\W?", explicacao, re.I):
            explicacao = ""
        _cabe(explicacao, 12000, "explicação")
    except QuestaoRecusada:
        explicacao = ""
        avisos.append("A explicação não será mostrada porque o jogo não consegue exibi-la.")
    if sublinhado:
        avisos.append("Tem trecho sublinhado, que aparecerá sem o sublinhado.")

    item = {
        "id": _cabe(str(q.id), 120, "id"),
        "ano": ano,
        "disciplina": disciplina,
        "habilidade": (habilidade or "Sem código")[:160],
        "texto": _cabe("\n".join(paragrafos), 16000, "texto de apoio"),
        "enunciado": _cabe(enunciado, 16000, "enunciado"),
        "alternativas": textos,
        "gabarito": gabarito,
        "explicacao": explicacao,
        "dificuldade": str(q.difficulty_level or "")[:100],
        "imagens": imagens,
        "imagensAlternativas": figuras if any(figuras) else [],
    }
    return item, avisos
