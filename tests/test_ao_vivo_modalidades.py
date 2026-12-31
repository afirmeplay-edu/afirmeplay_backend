# -*- coding: utf-8 -*-
"""AfirmePlay Ao Vivo: bingo, quizzes, Rumo ao Milhão e Expedição na sala online."""
import json

import pytest

from app.ao_vivo.modalidades import JOGOS_NOVOS, SalaNova, nova_sala
from app.ao_vivo.rodadas import RegraErro


def questao(n, **extra):
    return {
        "id": f"id-{n}", "ano": 5, "disciplina": "Matemática", "habilidade": "EF05MA07",
        "texto": "", "enunciado": f"Questão {n}", "alternativas": ["1", "2", "3", "4"],
        "gabarito": "B", "explicacao": "Porque sim.", **extra,
    }


BINGO = [questao(i, gabarito="ABCD"[i % 4]) for i in range(9)]
QUATRO = [questao(i) for i in range(4)]


class Relogio:
    def __init__(self, t=1_800_000_000_000):
        self.t = t

    def __call__(self):
        return self.t


def criar(jogo, questoes=None, **opcoes):
    relogio = Relogio()
    args = {"codigo": "012345", "titulo": "Turma 5º A",
            "questoes": QUATRO if questoes is None else questoes,
            "segundos": 10, "jogo": jogo, **opcoes}
    return SalaNova.nova(**args, agora=relogio), relogio


def texto(dados):
    return json.dumps(dados, ensure_ascii=False)


@pytest.mark.parametrize("opcao", [
    {"codigo": ""}, {"questoes": []}, {"questoes": [questao(1)] * 41}, {"segundos": 4},
    {"jogo": 10}, {"jogo": 16}, {"valor_estrela": 0},
    {"jogo": 11, "questoes": BINGO[:8]},
    {"jogo": 11, "questoes": [{**q, "alternativas": ["1", "2", "3"]} for q in BINGO]},
])
def test_configuracao_invalida(opcao):
    with pytest.raises(RegraErro):
        criar(opcao.get("jogo", 12), **{k: v for k, v in opcao.items() if k != "jogo"})


def test_fabrica_mantem_os_jogos_antigos():
    sala = nova_sala("012345", QUATRO[:2], 10, "Turma", 0)
    assert sala.dados["jogo"] == 0 and sala.nome_do_jogo == "Copa do Conhecimento"
    with pytest.raises(RegraErro):
        nova_sala("012345", QUATRO[:2], 10, "Turma", 16)


def test_gabarito_nao_sai_na_pergunta():
    sala, _ = criar(12)
    a = sala.entrar("Ana")
    sala.avancar()
    visao = sala.estado(a)
    assert visao["gabarito"] is None and visao["explicacao"] is None
    assert visao["questao"]["alternativas"] == QUATRO[0]["alternativas"]
    for segredo in (a, QUATRO[0]["explicacao"]):
        assert segredo not in texto(visao)


def test_quiz_relampago_pontua_sequencia():
    sala, relogio = criar(12, valor_estrela=10)
    a = sala.entrar("Ana")
    sala.avancar()
    sala.responder(a, 0, "B")
    sala.fechar()
    primeira = sala.estado(a)["eu"]
    assert primeira["acertos"] == 1 and primeira["bonus"] == 0 and primeira["pontos"] >= 500
    sala.avancar()
    relogio.t += 1000
    sala.responder(a, 1, "B")
    sala.fechar()
    eu = sala.estado(a)["eu"]
    assert eu["sequencia"] == 2 and eu["estrelas"] == 1 and eu["bonus"] == 10
    sala.avancar()
    sala.responder(a, 2, "A")
    sala.fechar()
    assert sala.estado(a)["eu"]["sequencia"] == 0


def test_duelo_equilibra_times():
    sala, _ = criar(13)
    a, b = sala.entrar("Ana"), sala.entrar("Bia")
    assert [p["equipe"] for p in sala.estado()["participantes"]] == ["Sol", "Lua"]
    sala.avancar()
    sala.responder(a, 0, "B")
    sala.responder(b, 0, "A")
    sala.fechar()
    equipes = {t["nome"]: t for t in sala.estado()["equipes"]}
    assert equipes["Sol"]["vitorias"] == 1 and equipes["Lua"]["vitorias"] == 0
    sala.finalizar()
    assert sala.estado()["vencedores"] == ["Sol"]


def test_bingo_sem_correcao_entre_perguntas():
    sala, relogio = criar(11, BINGO)
    a = sala.entrar("Ana")
    sala.avancar()
    sala.responder(a, 0, "A")
    visao = sala.estado(a)
    assert visao["eu"]["cartela"][0] == 1 and visao["eu"]["acertos"] == 0
    assert visao["gabarito"] is None and visao["revisao"] == []
    sala.fechar()
    assert (sala.fase, sala.indice) == ("pergunta", 1)
    assert sala.estado()["questao"] is not None
    relogio.t = sala.dados["prazo"]
    assert sala.expirar() and sala.fase == "pergunta" and sala.estado()["tempoEsgotado"]
    with pytest.raises(RegraErro):
        sala.responder(a, 1, "B")
    sala.mais_tempo()
    assert not sala.estado()["tempoEsgotado"]
    sala.responder(a, 1, "B")
    for i in range(1, 9):
        if i > 1:
            sala.responder(a, i, BINGO[i]["gabarito"])
        sala.fechar()
    assert sala.fase == "sorteio" and sala.estado()["gabarito"] is None
    assert sala.estado(a)["cartelas"] == [] and sala.estado()["cartelas"]
    for n in range(9):
        sala.sortear(n)
    assert sala.fase == "final"
    fim = sala.estado(a)
    assert len(fim["revisao"]) == 9 and fim["eu"]["marcados"] == 9
    assert fim["vencedores"] == ["Ana"]
    csv = sala.csv()
    assert "Bingo dos Descritores" in csv and "id-0" in csv


def test_bingo_rejeita_bola_repetida():
    sala, _ = criar(11, BINGO)
    sala.entrar("Ana")
    sala.avancar()
    for _ in range(9):
        sala.fechar()
    sala.sortear(0)
    with pytest.raises(RegraErro):
        sala.sortear(0)


def test_milhao_so_o_titular_responde():
    sala, _ = criar(14, QUATRO)
    a, b = sala.entrar("Ana"), sala.entrar("Bia")
    sala.avancar()
    assert sala.estado()["total"] == 4 and sala.estado()["turno"]["porPessoa"] == 2
    assert sala.estado(a)["turno"]["minha"] and not sala.estado(b)["turno"]["minha"]
    with pytest.raises(RegraErro):
        sala.responder(b, 0, "B")
    eliminadas = sala.ajuda(a, 0)
    assert len(eliminadas) == 2 and "B" not in eliminadas
    with pytest.raises(RegraErro):
        sala.responder(a, 0, eliminadas[0])
    sala.responder(a, 0, "B")
    sala.fechar()
    assert sala.estado(a)["eu"]["degrau"] == 1 and sala.estado()["gabarito"] == "B"
    with pytest.raises(RegraErro):
        sala.ajuda(a, 0)
    sala.avancar()
    sala.responder(a, 1, "A")
    sala.fechar()
    # A primeira casa é proteção: o erro volta ao prêmio já garantido.
    assert sala.estado(a)["eu"]["degrau"] == 1 and sala.estado(a)["eu"]["pontos"] == 250000
    sala.avancar()
    assert sala.estado()["turno"]["nome"] == "Bia"
    sala.responder(b, 2, "B")
    sala.fechar()
    sala.avancar()
    sala.responder(b, 3, "B")
    sala.fechar()
    sala.avancar()
    assert sala.fase == "final"
    assert "Rumo ao Milhão" in sala.csv()


def test_milhao_reduz_questoes_ao_tamanho_do_grupo():
    sala, _ = criar(14, QUATRO)
    sala.entrar("Ana")
    sala.entrar("Bia")
    sala.entrar("Caio")
    sala.avancar()
    assert sala.dados["porPessoa"] == 1 and sala.estado()["total"] == 3


def test_expedicao_respeita_a_rota():
    sala, _ = criar(15, QUATRO[:2])
    a = sala.entrar("Ana")
    sala.avancar()
    sala.responder(a, 0, "B", "ousada")
    sala.fechar()
    assert sala.estado(a)["eu"]["casas"] == 2
    sala.avancar()
    sala.responder(a, 1, "A", "ousada")
    sala.fechar()
    assert sala.estado(a)["eu"]["casas"] == 1
    with pytest.raises(RegraErro):
        sala.abrir_jogo()


def test_modalidade_nao_aceita_jogada_separada():
    sala, _ = criar(12)
    sala.entrar("Ana")
    sala.avancar()
    sala.fechar()
    with pytest.raises(RegraErro):
        sala.abrir_jogo()
    assert JOGOS_NOVOS[1] == "Quiz Relâmpago"
