# -*- coding: utf-8 -*-
"""AfirmePlay Ao Vivo: jogo em equipes (professor) e individual (aluno).

Usa os dados fictícios de tests/test_ao_vivo.py e um Redis simulado.
Execução: python -m pytest tests/test_ao_vivo_jogos.py
"""
import json
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from redis.exceptions import ConnectionError as RedisForaDoAr

from app import db
from app.ao_vivo import individual, pacotes
from app.ao_vivo.models import AoVivoPacote, AoVivoPartida
from app.models.question import Question
from app.models.student import Student
from app.models.test import Test
from app.models.testQuestion import TestQuestion
from tests.test_ao_vivo import (  # noqa: F401  (app é fixture)
    ANA, BIA, CIDADE, Q1, Q2, Q_CIENCIAS, Q_LER, Q_OUTRA_CIDADE, Q_PRIVADA, app, ident, permissoes, png, pyjwt,
)

SERIE = uuid.UUID(int=41)


class RedisFalso:
    def __init__(self):
        self.dados, self.prazos = {}, {}

    def set(self, chave, valor, ex=None):
        self.dados[chave], self.prazos[chave] = valor, ex

    def get(self, chave):
        return self.dados.get(chave)

    def hsetnx(self, chave, campo, valor):
        tabela = self.dados.setdefault(chave, {})
        return 0 if campo in tabela else (tabela.update({campo: valor}) or 1)

    def hget(self, chave, campo):
        return self.dados.get(chave, {}).get(campo)

    def expire(self, chave, prazo):
        self.prazos[chave] = prazo


@pytest.fixture
def jogo(app):  # noqa: F811
    with db.engine.execution_options(schema_translate_map={"public": None, "tenant": None}).begin() as conn:
        db.metadata.create_all(conn, tables=[Test.__table__, TestQuestion.__table__])
    db.session.get(Student, ANA).user_id = "aluno"
    db.session.commit()
    redis, baixados = RedisFalso(), []
    minio = SimpleNamespace(download_file=lambda b, o: baixados.append(o) or png())
    with patch.object(individual, "get_redis_client", lambda: redis), \
            patch.object(pacotes, "MinIOService", lambda: minio):
        yield SimpleNamespace(http=app.test_client(), redis=redis, baixados=baixados)


def chamar(jogo, metodo, caminho, corpo=None, usuario="aluno", papel="aluno"):
    token = pyjwt.encode(
        {"sub": usuario, "role": papel, "tenant_id": CIDADE, "type": "access", "jti": "x", "fresh": False, "iat": 0,
         "exp": 4102444800},
        permissoes.SECRET_KEY, algorithm="HS256",
    )
    return jogo.http.open(f"/ao-vivo/{caminho}", method=metodo, json=corpo, headers={"Authorization": f"Bearer {token}"})


def comecar(jogo, **corpo):
    r = chamar(jogo, "POST", "individual", corpo)
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def sorteadas(jogo, partida):
    return [q["id"] for q in json.loads(jogo.redis.dados[f"ao_vivo:individual:{partida['partida_id']}"])["questoes"]]


def com_imagem():
    iid = ident(900)
    db.session.add(Question(
        id=ident(400), subject_id="mat", grade_level=SERIE, question_type="multipleChoice", correct_answer="B",
        text="x", formatted_text=f'<p>Veja.</p><img src="/questions/{ident(400)}/images/{iid}"><p>Qual?</p>',
        formatted_solution="<p>Porque sim.</p>", images=[{"id": iid, "minio_bucket": "b", "minio_object_name": "fig"}],
        alternatives=[{"id": "option-0", "text": "um"}, {"id": "option-1", "text": "dois", "isCorrect": True}],
    ))
    db.session.commit()


# ------------------------------------------------------------ equipes


def test_equipes_recebem_questoes_completas_sem_gravar(jogo):
    com_imagem()
    r = chamar(jogo, "POST", "equipe/questoes", {"question_ids": [ident(400), Q1, Q_CIENCIAS, Q_OUTRA_CIDADE]},
               "prof", "professor")
    corpo = r.get_json()
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert [(q["id"], q["gabarito"]) for q in corpo["questoes"]] == [(ident(400), "B"), (Q1, "B")]
    assert corpo["questoes"][0]["explicacao"] == "Porque sim."
    assert corpo["questoes"][0]["imagens"][0].startswith("data:image/") and jogo.baixados == ["fig"]
    assert [x["question_id"] for x in corpo["recusadas"]] == [Q_CIENCIAS, Q_OUTRA_CIDADE]
    assert AoVivoPacote.query.count() == 0


@pytest.mark.parametrize("corpo", [None, {}, {"question_ids": []}, {"question_ids": [1]},
                                   {"question_ids": [str(i) for i in range(101)]}])
def test_equipes_pedido_invalido(jogo, corpo):
    assert chamar(jogo, "POST", "equipe/questoes", corpo, "prof", "professor").status_code == 400


def test_papeis(jogo):
    assert chamar(jogo, "POST", "equipe/questoes", {"question_ids": [Q1]}).status_code == 403
    for metodo, caminho in (("GET", "individual"), ("POST", "individual"), ("GET", "individual/x/questoes/1"),
                            ("POST", "individual/x/respostas")):
        assert chamar(jogo, metodo, caminho, {}, "prof", "professor").status_code == 403
        assert jogo.http.open(f"/ao-vivo/{caminho}", method=metodo).status_code == 401


# ------------------------------------------------------------ individual


def test_sorteio_respeita_escopo_e_deixa_provas_de_fora(jogo):
    assert set(sorteadas(jogo, comecar(jogo))) == {Q1, Q2}  # sem Ciências, Ler, privada e de outra cidade
    db.session.add(Test(id="prova", title="Prova", created_by="prof"))
    db.session.flush()
    db.session.add(TestQuestion(test_id="prova", question_id=Q1))
    db.session.commit()
    partida = comecar(jogo, quantidade=5)
    assert sorteadas(jogo, partida) == [Q2] and partida["total"] == 1 and partida["ano"] == 5
    assert chamar(jogo, "GET", "individual").get_json() == {
        "ano": 5, "maximo": 40, "bingo": 0,
        "disciplinas": [{"nome": "Língua Portuguesa", "questoes": 0}, {"nome": "Matemática", "questoes": 1}],
    }
    assert chamar(jogo, "POST", "individual", {"disciplina": "Língua Portuguesa"}).status_code == 422


def test_questao_que_o_jogo_nao_mostra_nao_e_sorteada(jogo):
    db.session.get(Question, Q1).alternatives = [{"id": "option-0", "text": "só uma"}]
    db.session.commit()
    assert sorteadas(jogo, comecar(jogo)) == [Q2]


def test_gabarito_so_aparece_depois_da_resposta(jogo):
    com_imagem()
    for i in (Q1, Q2):
        db.session.get(Question, i).scope_type = "PRIVATE"
    db.session.commit()
    inicio = chamar(jogo, "POST", "individual", {"disciplina": "Matemática", "quantidade": 1})
    partida = inicio.get_json()["partida_id"]
    assert jogo.baixados == []  # o sorteio não lê imagens
    r = chamar(jogo, "GET", f"individual/{partida}/questoes/1")
    questao = r.get_json()
    assert set(questao) == {"numero", "ano", "disciplina", "habilidade", "dificuldade", "texto", "enunciado",
                            "alternativas", "imagens", "imagensAlternativas"}
    assert questao["alternativas"] == ["um", "dois"] and questao["imagens"][0].startswith("data:image/")
    for texto in (inicio.get_data(as_text=True), r.get_data(as_text=True)):
        assert not any(x in texto for x in ("gabarito", "Porque sim", "isCorrect", "explicacao", ident(400)))
    assert r.headers["Cache-Control"] == "no-store"
    correcao = chamar(jogo, "POST", f"individual/{partida}/respostas", {"numero": 1, "resposta": "A"}).get_json()
    assert correcao == {"numero": 1, "resposta": "A", "correta": False, "gabarito": "B", "explicacao": "Porque sim."}


def test_vale_a_primeira_resposta_e_nada_e_gravado(jogo):
    caminho = f"individual/{comecar(jogo)['partida_id']}/respostas"
    assert chamar(jogo, "POST", caminho, {"numero": 1, "resposta": "A"}).get_json()["correta"] is False
    repetida = chamar(jogo, "POST", caminho, {"numero": 1, "resposta": "B"}).get_json()
    assert (repetida["resposta"], repetida["correta"]) == ("A", False)
    assert chamar(jogo, "POST", caminho, {"numero": 2, "resposta": None}).get_json()["correta"] is False
    depois = chamar(jogo, "POST", caminho, {"numero": 2, "resposta": "B"}).get_json()
    assert (depois["resposta"], depois["correta"]) == (None, False)  # tempo esgotado também encerra a questão
    assert all(jogo.redis.prazos[c] == individual.DURACAO for c in jogo.redis.dados)
    assert AoVivoPartida.query.count() == 0


def test_resposta_certa(jogo):
    caminho = f"individual/{comecar(jogo)['partida_id']}/respostas"
    assert chamar(jogo, "POST", caminho, {"numero": 1, "resposta": "B"}).get_json()["correta"] is True


@pytest.mark.parametrize("corpo", [None, {}, {"numero": 1}, {"numero": 1, "resposta": "C"}, {"numero": 1, "resposta": ""},
                                   {"numero": 1, "resposta": "AB"}, {"numero": 0, "resposta": "A"},
                                   {"numero": 3, "resposta": "A"}, {"numero": "1", "resposta": "A"},
                                   {"numero": True, "resposta": "A"}])
def test_resposta_invalida_nao_gasta_a_tentativa(jogo, corpo):
    caminho = f"individual/{comecar(jogo)['partida_id']}/respostas"
    r = chamar(jogo, "POST", caminho, corpo)
    assert r.status_code == 400 and "gabarito" not in r.get_data(as_text=True)
    assert chamar(jogo, "POST", caminho, {"numero": 1, "resposta": "B"}).get_json()["correta"] is True


@pytest.mark.parametrize("corpo", [{"disciplina": "Ciências"}, {"disciplina": ["x"]}, {"quantidade": 0},
                                   {"quantidade": 41}, {"quantidade": "5"}, {"quantidade": True}])
def test_inicio_invalido(jogo, corpo):
    assert chamar(jogo, "POST", "individual", corpo).status_code == 400


def test_partida_de_outro_aluno_ou_encerrada(jogo):
    partida = comecar(jogo)["partida_id"]
    db.session.get(Student, BIA).user_id = "prof2"
    db.session.execute(db.text("UPDATE users SET role = 'ALUNO' WHERE id = 'prof2'"))
    db.session.commit()
    for quem, qual in (("prof2", partida), ("aluno", ident(999)), ("aluno", "x")):
        assert chamar(jogo, "GET", f"individual/{qual}/questoes/1", None, quem).status_code == 404
        r = chamar(jogo, "POST", f"individual/{qual}/respostas", {"numero": 1, "resposta": "A"}, quem)
        assert r.status_code == 404 and "gabarito" not in r.get_data(as_text=True)


def test_questao_editada_ou_apagada_durante_a_partida(jogo):
    partida = comecar(jogo, quantidade=1)
    q = db.session.get(Question, sorteadas(jogo, partida)[0])
    q.correct_answer = "A"
    db.session.commit()
    assert chamar(jogo, "GET", f"individual/{partida['partida_id']}/questoes/1").status_code == 422
    Question.query.filter(Question.id == sorteadas(jogo, partida)[0]).delete()
    db.session.commit()
    assert chamar(jogo, "GET", f"individual/{partida['partida_id']}/questoes/1").status_code == 422


def test_aluno_sem_cadastro_ativo_ou_sem_turma(jogo):
    aluno = db.session.get(Student, ANA)
    aluno.class_id = None
    db.session.commit()
    assert chamar(jogo, "GET", "individual").status_code == 422
    db.session.get(Student, ANA).grade_id = SERIE
    db.session.commit()
    assert chamar(jogo, "GET", "individual").get_json()["ano"] == 5
    db.session.get(Student, ANA).is_active = False
    db.session.commit()
    assert chamar(jogo, "GET", "individual").status_code == 404


def _quatro(jogo, n=9):
    serie = db.session.get(Question, Q1).grade_level
    ids = [ident(100 + i) for i in range(n)]
    db.session.add_all([
        Question(
            id=i, text=f"Bingo {k}?", subject_id="mat", grade_level=serie, question_type="multipleChoice",
            correct_answer="B",
            alternatives=[{"text": "a"}, {"text": "b"}, {"text": "c"}, {"text": "d"}],
        )
        for k, i in enumerate(ids)
    ])
    db.session.commit()
    return ids


def test_modalidade_individual_esconde_gabarito_e_corrige(jogo):
    _quatro(jogo, 2)
    inicio = chamar(jogo, "POST", "individual", {"jogo": 12, "quantidade": 1, "segundos": 30})
    assert inicio.status_code == 201, inicio.get_json()
    corpo = inicio.get_json()
    estado = corpo["estado"]
    partida = corpo["partida_id"]
    assert estado["jogo"] == 12 and estado["fase"] == "pergunta" and estado["gabarito"] is None
    assert "explicacao" not in (estado.get("questao") or {}) or estado["questao"].get("explicacao") in (None, "")
    assert estado["questao"]["alternativas"] == ["a", "b", "c", "d"]
    bruto = jogo.redis.dados[f"ao_vivo:individual:{partida}"]
    assert '"gabarito"' in bruto
    resposta = chamar(jogo, "POST", f"individual/{partida}/respostas", {"indice": 0, "letra": "B"})
    assert resposta.status_code == 200, resposta.get_json()
    corrigida = resposta.get_json()
    assert corrigida["fase"] == "correcao" and corrigida["gabarito"] == "B" and corrigida["eu"]["acertos"] == 1
    fim = chamar(jogo, "POST", f"individual/{partida}/avancar", {"indice": 0, "fase": "correcao"})
    assert fim.status_code == 200 and fim.get_json()["fase"] == "final"


def test_bingo_individual_exige_nove_e_sorteia_no_fim(jogo):
    assert chamar(jogo, "POST", "individual", {"jogo": 11}).status_code == 422
    _quatro(jogo, 9)
    assert chamar(jogo, "GET", "individual").get_json()["bingo"] == 9
    inicio = chamar(jogo, "POST", "individual", {"jogo": 11, "segundos": 30}).get_json()
    partida, estado = inicio["partida_id"], inicio["estado"]
    assert estado["total"] == 9 and estado["gabarito"] is None
    for i in range(9):
        r = chamar(jogo, "POST", f"individual/{partida}/respostas", {"indice": i, "letra": "B"})
        assert r.status_code == 200 and r.get_json()["fase"] == "pergunta" and r.get_json()["gabarito"] is None
        avanco = chamar(jogo, "POST", f"individual/{partida}/avancar", {"indice": i, "fase": "pergunta"})
        assert avanco.status_code == 200, avanco.get_json()
    assert avanco.get_json()["fase"] == "sorteio"
    for n in range(9):
        bola = chamar(jogo, "POST", f"individual/{partida}/sortear", {"n": n})
        assert bola.status_code == 200, bola.get_json()
    assert bola.get_json()["fase"] == "final" and len(bola.get_json()["sorteados"]) == 9


def test_modalidade_individual_recusa_jogo_e_outra_pessoa(jogo):
    assert chamar(jogo, "POST", "individual", {"jogo": 10}).status_code == 400
    _quatro(jogo, 1)
    partida = chamar(jogo, "POST", "individual", {"jogo": 15, "quantidade": 1, "segundos": 20}).get_json()["partida_id"]
    assert chamar(jogo, "GET", f"individual/{partida}", None, "prof", "professor").status_code == 403
    assert chamar(jogo, "POST", f"individual/{partida}/respostas", {"indice": 0, "letra": "A", "rota": "ousada"}).status_code == 200


def test_redis_fora_do_ar(jogo):
    with patch.object(individual, "get_redis_client", lambda: None):
        assert chamar(jogo, "POST", "individual", {}).status_code == 503
    partida = comecar(jogo)["partida_id"]

    def cair(*_):
        raise RedisForaDoAr("caiu")

    with patch.object(jogo.redis, "get", cair):
        r = chamar(jogo, "GET", f"individual/{partida}/questoes/1")
    assert r.status_code == 503 and "erro" in r.get_json()
