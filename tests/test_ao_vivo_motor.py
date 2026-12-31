# -*- coding: utf-8 -*-
"""AfirmePlay Ao Vivo: regras da partida e dos 11 jogos da sala online."""
import json
import re

import pytest

from app.ao_vivo.motor import Sala, nomes_de_exibicao
from app.ao_vivo.rodadas import JOGOS, RegraErro

PRIMEIRA = {
    "id": "id-privado", "ano": 5, "disciplina": "Matemática", "habilidade": "EF05MA07",
    "texto": "Joana tinha duas fichas e ganhou quatro.", "enunciado": "Com quantas fichas ela ficou?",
    "alternativas": ["4", "6", "7", "8"], "gabarito": "B", "explicacao": "Duas mais quatro são seis.",
    "notaInterna": "restrito",
}
SEGUNDA = {**PRIMEIRA, "id": "id-2", "texto": "", "enunciado": "Quanto é 12 menos 3?",
           "alternativas": ["5", "6", "7", "8", "9"], "gabarito": "E", "explicacao": "12 menos 3 são 9."}
Q = {"id": "a", "ano": 5, "disciplina": "Matemática", "habilidade": "EF05MA06", "descritor": "D26",
     "referencia": "SAEB 5º", "foco": "Porcentagens", "texto": "", "enunciado": "Quanto é 50% de 8?",
     "alternativas": ["2", "4", "5", "8"], "gabarito": "B"}


class Relogio:
    def __init__(self, t=1_800_000_000_000):
        self.t = t

    def __call__(self):
        return self.t


def criar(**opcoes):
    relogio = Relogio()
    args = {"codigo": "012345", "titulo": "Turma 5º A", "questoes": [PRIMEIRA, SEGUNDA], "segundos": 10, **opcoes}
    return Sala.nova(**args, agora=relogio), relogio


def texto(dados):
    return json.dumps(dados, ensure_ascii=False)


@pytest.mark.parametrize("opcao", [
    {"codigo": ""}, {"questoes": []}, {"questoes": [PRIMEIRA] * 41}, {"segundos": 4}, {"segundos": 301},
    {"segundos": 10.5}, {"segundos": "10"}, {"segundos": True}, {"questoes": [{**PRIMEIRA, "gabarito": "E"}]},
    {"questoes": [None]}, {"jogo": 11}, {"jogo": -2}, {"duracao_jogo": 9}, {"duracao_jogo": 121},
    *[{"valor_estrela": v} for v in (-1, None, 0, 1, 30, "10")],
])
def test_configuracao_invalida(opcao):
    with pytest.raises(RegraErro):
        criar(**opcao)


def test_espera_e_remocao():
    sala, _ = criar()
    assert (sala.indice, sala.fase) == (-1, "espera")
    with pytest.raises(RegraErro):
        sala.avancar()
    for nome in (" ", None, "a" * 31, "\u200b"):
        with pytest.raises(RegraErro):
            sala.entrar(nome)
    a = sala.entrar("  José  da   Silva ")
    assert re.fullmatch(r"[a-zA-Z0-9_-]{32}", a)
    with pytest.raises(RegraErro):
        sala.entrar("JOSE\u0301 DA SILVA")
    b = sala.entrar("Maria")
    assert sala.estado()["participantes"] == [{"nome": "José da Silva", "token": a}, {"nome": "Maria", "token": b}]
    visao = sala.estado(a)
    assert visao["participantes"] == [] and visao["questao"] is None and visao["eu"]["nome"] == "José da Silva"
    assert sala.estado()["eu"] is None
    for segredo in (a, b, PRIMEIRA["enunciado"], SEGUNDA["enunciado"]):
        assert segredo not in texto(visao)
    sala.remover(a)
    with pytest.raises(RegraErro):
        sala.estado(a)
    sala.avancar()
    for acao in (lambda: sala.remover(b), lambda: sala.entrar("Luiz"), lambda: sala.responder(a, 0, "B")):
        with pytest.raises(RegraErro):
            acao()


def test_pergunta_nao_antecipa_gabarito():
    sala, relogio = criar()
    a, b = sala.entrar("Ana"), sala.entrar("Bia")
    sala.avancar()
    inicio = sala.estado()
    assert inicio["prazo"] == inicio["inicio"] + 10000 and inicio["participantes"] == []
    assert sala.responder(b, 0, "B")
    relogio.t += 2000
    assert sala.estado(a)["respondidas"] == 1 and sala.estado(a)["eu"]["resposta"] is None
    assert sala.estado(b)["eu"]["resposta"] == "B"
    sala.responder(a, 0, "D")
    for p in (sala.estado(), sala.estado(a), sala.estado(b)):
        assert p["fase"] == "pergunta" and p["respondidas"] == 2
        assert p["gabarito"] is None and p["explicacao"] is None and p["contagens"] == []
        assert p["ranking"] == inicio["ranking"]
        assert not p["eu"] or p["eu"]["ganho"] is None
        for segredo in (PRIMEIRA["id"], PRIMEIRA["explicacao"], PRIMEIRA["notaInterna"], SEGUNDA["enunciado"], a, b):
            assert segredo not in texto(p)
    with pytest.raises(RegraErro):
        sala.csv()
    assert not sala.expirar()
    sala.fechar()
    correcao = sala.estado(a)
    assert (correcao["fase"], correcao["gabarito"], correcao["explicacao"]) == ("correcao", "B", PRIMEIRA["explicacao"])
    assert correcao["contagens"] == [0, 1, 0, 1] and correcao["eu"]["ganho"] == 0
    assert correcao["ranking"] == [{"nome": "Bia", "pontos": 1000, "acertos": 1, "posicao": 1},
                                   {"nome": "Ana", "pontos": 0, "acertos": 0, "posicao": 2}]
    sala.avancar()
    assert sala.estado(a)["eu"]["resposta"] is None and sala.estado()["respondidas"] == 0
    assert sala.estado()["questao"]["enunciado"] == SEGUNDA["enunciado"]


def test_respostas_duplicadas_e_invalidas():
    sala, _ = criar()
    a = sala.entrar("Equipe 1")
    with pytest.raises(RegraErro):
        sala.responder(a, 0, "B")
    sala.avancar()
    for letra in ("", "AB", "E", 1, None, ["B"], "b"):
        with pytest.raises(RegraErro):
            sala.responder(a, 0, letra)
    for indice in (1, "0", False):
        with pytest.raises(RegraErro):
            sala.responder(a, indice, "A")
    assert sala.estado()["respondidas"] == 0
    sala.responder(a, 0, "B")
    with pytest.raises(RegraErro):
        sala.responder(a, 0, "A")
    sala.fechar()
    sala.avancar()
    assert sala.responder(a, 1, "E")
    sala.fechar()
    assert sala.estado()["contagens"] == [0, 0, 0, 0, 1] and sala.estado(a)["eu"]["pontos"] == 2000
    sala.avancar()
    assert sala.fase == "final" and sala.estado(a)["eu"]["acertos"] == 2


def test_pontuacao_pelo_relogio_do_servidor():
    sala, relogio = criar()
    ids = [sala.entrar(n) for n in ("Ana", "Bia", "Caio", "Davi", "Elisa", "João")]
    sala.avancar()
    relogio.t += 5
    sala.responder(ids[5], 0, "A")
    relogio.t += 3328
    sala.responder(ids[1], 0, "B")
    sala.responder(ids[2], 0, "B")
    relogio.t += 1667
    sala.responder(ids[0], 0, "B")
    relogio.t += 4999
    sala.responder(ids[3], 0, "B")
    assert not sala.expirar()
    relogio.t += 1
    with pytest.raises(RegraErro, match="tempo"):
        sala.responder(ids[4], 0, "B")
    assert sala.expirar() and not sala.expirar()
    e = sala.estado()
    assert e["respondidas"] == 5 and e["contagens"] == [1, 4, 0, 0]
    assert [x["pontos"] for x in e["ranking"]] == [833, 833, 750, 500, 0, 0]
    assert [x["posicao"] for x in e["ranking"]] == [1, 1, 3, 4, 5, 5]
    assert sala.estado(ids[4])["eu"]["ganho"] == 0 and sala.estado(ids[4])["eu"]["resposta"] is None


def test_csv_sem_formulas():
    sala, relogio = criar(titulo=" =SOMA(1)", questoes=[
        {**PRIMEIRA, "enunciado": 'A pergunta tem "aspas"; confira.', "habilidade": "\u200b@teste", "id": "-10"},
        SEGUNDA])
    a, b, c = sala.entrar("+Nome"), sala.entrar("Bia"), sala.entrar("Carol")
    sala.avancar()
    relogio.t += 1000
    sala.responder(a, 0, "B")
    sala.responder(b, 0, "C")
    sala.fechar()
    sala.finalizar()
    fim = sala.estado(a)
    assert fim["fase"] == "final" and fim["questao"] is None and fim["gabarito"] is None and fim["eu"]["pontos"] == 950
    csv = sala.csv()
    assert csv[0] == "\ufeff" and len(csv.rstrip().split("\r\n")) == 4
    for campo in ('"\'=SOMA(1)"', '"\'+Nome"', '"\'\u200b@teste"', '"\'-10"', '"A pergunta tem ""aspas""; confira."',
                  '"Acerto";"1000";"10";"950"', '"Erro";"1000";"10";"0"', '"Sem resposta";"";"10";"0"'):
        assert campo in csv
    for segredo in (a, b, c, SEGUNDA["enunciado"]):
        assert segredo not in csv


def test_imagens_e_duas_alternativas():
    img = "data:image/png;base64,exemplo"
    sala, _ = criar(questoes=[{**PRIMEIRA, "alternativas": ["Verdadeiro", "Falso"], "imagens": [img],
                               "imagensAlternativas": ["", img]}])
    a = sala.entrar("Ana")
    sala.avancar()
    visao = sala.estado(a)
    assert visao["questao"]["imagens"] == [img] and visao["questao"]["imagensAlternativas"] == ["", img]
    visao["questao"]["alternativas"][1] = "Alteração externa"
    assert sala.estado(a)["questao"]["alternativas"][1] == "Falso"
    sala.fechar()
    assert sala.estado()["contagens"] == [0, 0]


def test_capacidade_maxima():
    sala, relogio = criar(questoes=[{**PRIMEIRA, "id": i} for i in range(40)])
    ids = [sala.entrar(f"Time {i + 1}") for i in range(100)]
    with pytest.raises(RegraErro):
        sala.entrar("Excedente")
    for i in range(40):
        sala.avancar()
        for ident in ids:
            sala.responder(ident, i, "B")
            relogio.t += 20
        sala.fechar()
    sala.avancar()
    fim = sala.estado()
    assert fim["ranking"][0]["pontos"] == 40000 and fim["ranking"][99]["pontos"] == 36040
    assert len(sala.csv().rstrip().split("\r\n")) == 4001


def test_estado_sobrevive_a_serializacao():
    sala, relogio = criar(jogo=9)
    a = sala.entrar("Ana")
    sala.avancar()
    sala.responder(a, 0, "B")
    sala.fechar()
    sala.abrir_jogo()
    copia = Sala(json.loads(json.dumps(sala.dados)), sala.questoes, relogio)
    assert texto(copia.estado(a)) == texto(sala.estado(a))


def test_nomes_de_exibicao():
    longo = "Maria Aparecida dos Santos Oliveira Silva"
    nomes = list(nomes_de_exibicao([
        {"student_id": 1, "nome": longo, "matricula": "20250123"},
        {"student_id": 2, "nome": longo, "matricula": "20250456"},
        {"student_id": 3, "nome": "José", "matricula": ""}, {"student_id": 4, "nome": "JOSÉ", "matricula": ""},
    ]).values())
    assert len({n.lower() for n in nomes}) == 4 and all(len(n) <= 30 for n in nomes) and nomes[0].endswith("123")


# ---------------------------------------------------------------- jogos

def preparar(jogo, empate=False):
    relogio = Relogio(0)
    s = Sala.nova("030405", [Q, {**Q, "id": "b"}], 10, "Turma", jogo, 20, agora=relogio)
    a, b, e = s.entrar("Ana"), s.entrar("Leo"), s.entrar("Eva")
    s.avancar()
    s.responder(a, 0, "B")
    if not empate:
        relogio.t += 1000
    s.responder(b, 0, "B")
    s.responder(e, 0, "C")
    with pytest.raises(RegraErro):
        s.abrir_jogo()
    assert s.estado(b)["gabarito"] is None
    s.fechar()
    return s, a, b, e, relogio


def mover(s, t, a, i=None, **extra):
    u = s.estado(t)
    s.jogar(t, {"indice": u["indice"], "rev": u["minhaVez"]["revisao"], "a": a, "i": i, **extra})


def jogar(g, s, t):
    inicial = s.estado(t)["minhaVez"]
    if g == 0:
        mover(s, t, "chutar", 1)
    elif g == 1:
        mover(s, t, "gift", 1)
    elif g == 2:
        mover(s, t, "safe")
    elif g == 3:
        mover(s, t, "fuel", 0, pos=51)
    elif g == 4:
        mover(s, t, "chest", 0)
        assert s.estado(t)["minhaVez"]["hidden"][2] is None
        mover(s, t, "keep")
    elif g == 5:
        mover(s, t, "flip")
        assert s.estado(t)["minhaVez"]["hidden"] == [None] * 6
        mover(s, t, "pair", 0)
        with pytest.raises(RegraErro):
            mover(s, t, "pair", 0)
        mover(s, t, "pair", inicial["hidden"].index(inicial["hidden"][0], 1))
    elif g == 7:
        mover(s, t, "roleta")
    elif g == 8:
        mover(s, t, "alvo", 0, x=40, y=50, cx=40, w=25, h=50)
    elif g == 9:
        mover(s, t, "navDisparo", 0)
    elif g == 10:
        mover(s, t, "minaAbrir", 2)


@pytest.mark.parametrize("g", range(len(JOGOS)), ids=JOGOS)
def test_jogo(g):
    s, a, b, e, _ = preparar(g)
    assert s.estado()["habilitados"] == 2
    s.abrir_jogo()
    with pytest.raises(RegraErro):
        s.abrir_jogo()
    with pytest.raises(RegraErro):
        s.jogar(e, {"a": "safe", "indice": 0, "rev": 0})
    assert s.estado(e)["minhaVez"] is None and s.estado(a)["jogo"] == g and s.estado(a)["destaques"] == []
    if g != 6:
        with pytest.raises(RegraErro):
            s.avancar()
        with pytest.raises(RegraErro):
            s.jogar(b, {"indice": 0, "rev": 10, "a": "safe"})
        with pytest.raises(RegraErro):
            s.jogar(a, {"indice": 0, "rev": 0, "a": "x", "i": 99, "pts": 1000})
        if g not in (4, 5):
            assert "hidden" not in s.estado(a)["minhaVez"]
    if g > 8:
        assert not re.search("minas|frota", texto(s.estado(a)["minhaVez"]["mapa"]))
    jogar(g, s, a)
    assert s.estado(a)["minhaVez"]["pronto"]
    with pytest.raises(RegraErro):
        s.jogar(a, {"indice": 0, "rev": 1, "a": "safe"})
    if g != 6:
        assert not s.estado(b)["minhaVez"]["pronto"]
    jogar(g, s, b)
    estado = s.estado()
    assert estado["concluidos"] == 2 and estado["fechado"] and len(estado["destaques"]) == 2
    assert [x["pontosRespostas"] for x in estado["ranking"]] == [1000, 950, 0]
    for i, t in enumerate((a, b)):
        u = s.estado(t)
        v = u["minhaVez"]["estrelas"]
        assert u["minhaVez"]["bonus"] == 10 * v and u["eu"]["pontos"] == 1000 - i * 50 + v * 10
        assert u["eu"]["bonusRodada"] == v * 10
    assert s.estado(e)["eu"]["pontos"] == 0 and a not in texto(s.estado(e))
    assert "D26" in s.csv()
    s.avancar()
    assert s.estado()["gabarito"] is None and "minhaVez" not in s.estado(b)
    s.responder(a, 1, "B")
    s.fechar()
    s.abrir_jogo()
    if g in (9, 10):
        assert (0 if g == 9 else 2) in s.estado(a)["minhaVez"]["mapa"]["feitas"]
    with pytest.raises(RegraErro):
        s.jogar(a, {"indice": 0, "rev": 0, "a": "safe"})
    if g != 6:
        s.encerrar_jogo()
    s.avancar()
    assert s.fase == "final" and s.estado()["balanco"][0]["acertos"] == 3 and "balanco" not in s.estado(a)
    assert JOGOS[g] in s.csv()


def test_bonus_e_quem_nao_jogou():
    s, a, b, _, relogio = preparar(2, empate=True)
    s.abrir_jogo()
    mover(s, b, "safe")
    relogio.t += 20000
    assert s.expirar() and not s.expirar()
    with pytest.raises(RegraErro):
        mover(s, a, "safe")
    assert s.estado(b)["eu"]["posicao"] == 1
    assert s.estado(a)["eu"]["posicao"] == 2 and s.estado(a)["eu"]["pontos"] == 1000


def test_sem_acerto_sem_rodada():
    s, *_ = preparar(0)
    s.avancar()
    s.fechar()
    with pytest.raises(RegraErro):
        s.abrir_jogo()
    s.avancar()
    assert s.fase == "final"


@pytest.mark.parametrize("g", [9, 10])
def test_tabuleiros_individuais(g):
    s = Sala.nova("987600", [Q] * 40, 40, jogo=g)
    ids = [s.entrar(f"Equipe {i}") for i in range(100)]
    for i in range(40):
        s.avancar()
        for t in ids:
            s.responder(t, i, "B")
        s.fechar()
        s.abrir_jogo()
        for t in ids:
            feitas = s.jogadores[t]["mapa"]["feitas"]
            p = next(v for v in range(25) if v not in feitas)
            s.jogar(t, {"a": "navDisparo" if g == 9 else "minaAbrir", "i": p, "indice": i, "rev": 0})
        assert s.estado()["concluidos"] == 100
    assert s.estado(ids[0])["minhaVez"]["mapa"]["mapa"] >= 2
    s.finalizar()
    assert s.estado()["balanco"][0]["acertos"] == 4000


@pytest.mark.parametrize("valor", [5, 10, 15, 20])
def test_valor_da_estrela(valor):
    relogio = Relogio(0)
    s = Sala.nova("030409", [Q], 10, jogo=3, valor_estrela=valor, agora=relogio)
    a, b, d = s.entrar("Um"), s.entrar("Dois"), s.entrar("Três")
    s.avancar()
    s.responder(a, 0, "B")
    relogio.t += 40
    s.responder(b, 0, "B")
    s.responder(d, 0, "A")
    s.fechar()
    s.abrir_jogo()
    mover(s, b, "fuel", 0, pos=50, bonus=9000, estrelas=9000)
    mover(s, a, "fuel", 0, pos=0)
    u = s.estado(b)
    assert u["eu"]["bonus"] == 3 * valor and u["eu"]["ganho"] == 998 and u["eu"]["pontos"] == 998 + 3 * valor
    assert u["eu"]["posicao"] == 1 and s.estado(a)["eu"]["posicao"] == 2
    with pytest.raises(RegraErro):
        mover(s, b, "fuel", 0, pos=50)
    assert s.estado(b)["eu"] == u["eu"]


def test_bau_sem_confirmar_nao_rende():
    s, a, b, _, relogio = preparar(4)
    s.abrir_jogo()
    mover(s, a, "chest", 0)
    relogio.t += 20100
    assert s.expirar()
    with pytest.raises(RegraErro):
        mover(s, a, "keep")
    assert s.estado(a)["eu"]["bonus"] == 0 and s.estado(b)["eu"]["pontos"] == 950
