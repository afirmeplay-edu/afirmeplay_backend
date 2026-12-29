# -*- coding: utf-8 -*-
"""Leituras da tela Desafio ao Vivo: turmas, questões que o jogo aceita e partidas recebidas."""
from __future__ import annotations

from collections import Counter
from io import BytesIO
from typing import Any, Dict, List

from PIL import Image
from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from app import db
from app.ao_vivo.conversor import QuestaoRecusada, ano_da_serie, converter_questao, disciplina_do_jogo, html_para_texto
from app.ao_vivo.models import AoVivoPacote, AoVivoParticipante, AoVivoPartida, AoVivoResposta
from app.ao_vivo.pacotes import MAX_ALUNOS, AoVivoErro, codigos_de_habilidade, questoes_no_escopo
from app.mapa_questoes.helpers import is_discursive_question
from app.models.grades import Grade
from app.models.question import Question
from app.models.school import School
from app.models.student import Student
from app.models.studentClass import Class
from app.models.subject import Subject
from app.permissions.query_filters import filter_classes_by_user
from app.utils.uuid_helpers import ensure_uuid

POR_PAGINA = 20
_ACENTOS = "áàâãäéèêëíìîïóòôõöúùûüç"
_SEM_ACENTOS = "aaaaaeeeeiiiiooooouuuuc"


def _pagina(valor: Any) -> int:
    try:
        return min(max(int(valor or 1), 1), 100_000)
    except (TypeError, ValueError):
        return 1


def _turmas_da_pessoa(user: Dict[str, Any]) -> List[Class]:
    return filter_classes_by_user(Class.query, user).all()


def listar_turmas(user: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Mesma permissão usada para gerar o pacote."""
    turmas = _turmas_da_pessoa(user)
    alunos = dict(
        db.session.query(Student.class_id, func.count(Student.id))
        .filter(Student.is_active.is_(True), func.trim(func.coalesce(Student.name, "")) != "")
        .group_by(Student.class_id).all()
    )
    escolas = {str(i): n for i, n in db.session.query(School.id, School.name).all()}
    series = {i: n for i, n in db.session.query(Grade.id, Grade.name).all()}
    linhas = [
        {
            "id": str(t.id), "nome": t.name or "", "turno": t.shift or "", "serie": series.get(t.grade_id) or "",
            "ano": ano_da_serie(series.get(t.grade_id)),
            "escola": {"id": t.school_id or "", "nome": escolas.get(str(t.school_id)) or ""},
            "alunos": alunos.get(t.id, 0),
            "disponivel": 0 < alunos.get(t.id, 0) <= MAX_ALUNOS,
        }
        for t in turmas
    ]
    return sorted(linhas, key=lambda x: (x["escola"]["nome"].lower(), x["serie"].lower(), x["nome"].lower()))


def imagem_de_exemplo(_bucket: str, _objeto: str) -> bytes:
    """Na lista basta saber que há imagem. As de verdade são lidas ao conferir."""
    saida = BytesIO()
    Image.new("RGB", (1, 1)).save(saida, "PNG")
    return saida.getvalue()


def _resumo(q: Question) -> str:
    try:
        return html_para_texto(q.formatted_text or q.text)[0][:300]
    except QuestaoRecusada:
        return (q.title or q.text or "Questão")[:300]


def _sem_acento(coluna):
    return func.translate(func.lower(func.coalesce(coluna, "")), _ACENTOS, _SEM_ACENTOS)


def questoes_do_jogo(user: Dict[str, Any], city_id: str, disciplina: Any = None, ano: Any = None):
    """Múltipla escolha de Matemática e Português, do 1º ao 9º ano, no escopo da pessoa.

    Devolve (query, {subject_id: disciplina}, {grade_id: ano}).
    """
    disciplinas = {}
    for ident, nome in db.session.query(Subject.id, Subject.name).all():
        try:
            disciplinas[ident] = disciplina_do_jogo(nome)
        except QuestaoRecusada:
            pass
    anos = {i: ano_da_serie(n) for i, n in db.session.query(Grade.id, Grade.name).all()}
    query = questoes_no_escopo(user, city_id).filter(
        Question.subject_id.in_([i for i, n in disciplinas.items() if not disciplina or n == disciplina]),
        Question.grade_level.in_([i for i, n in anos.items() if n and (not ano or str(n) == str(ano))]),
        Question.correct_answer.isnot(None), Question.correct_answer != "",
    )
    tipos = [t for (t,) in db.session.query(Question.question_type).distinct() if is_discursive_question(t)]
    if tipos:
        query = query.filter(or_(Question.question_type.is_(None), Question.question_type.notin_(tipos)))
    return query, disciplinas, anos


def listar_questoes(user: Dict[str, Any], city_id: str, filtros: Dict[str, Any]) -> Dict[str, Any]:
    """Questões que o jogo aceita, em páginas."""
    query, disciplinas, anos = questoes_do_jogo(user, city_id, filtros.get("disciplina"), filtros.get("ano"))
    if filtros.get("dificuldade"):
        query = query.filter(Question.difficulty_level == filtros["dificuldade"])
    if filtros.get("minhas") == "1":
        query = query.filter(Question.created_by == user["id"])
    for palavra in str(filtros.get("busca") or "").lower().split()[:6]:
        palavra = palavra.translate(str.maketrans(_ACENTOS, _SEM_ACENTOS))
        query = query.filter(
            or_(_sem_acento(Question.text).contains(palavra, autoescape=True),
                _sem_acento(Question.title).contains(palavra, autoescape=True))
        )
    total, pagina = query.count(), _pagina(filtros.get("pagina"))
    questoes = (
        query.options(joinedload(Question.subject), joinedload(Question.grade))
        .order_by(Question.created_at.desc(), Question.id).offset((pagina - 1) * POR_PAGINA).limit(POR_PAGINA).all()
    )
    codigos = codigos_de_habilidade(questoes)
    itens = []
    for q in questoes:
        linha = {
            "id": str(q.id), "resumo": _resumo(q), "disciplina": disciplinas[q.subject_id], "ano": anos[q.grade_level],
            "dificuldade": q.difficulty_level or "", "habilidade": codigos[str(q.id)], "motivo": "", "previa": None,
        }
        try:
            item, _ = converter_questao(q, codigos[str(q.id)], None, imagem_de_exemplo)
            linha["previa"] = {
                "texto": item["texto"], "enunciado": item["enunciado"], "alternativas": item["alternativas"],
                "gabarito": item["gabarito"], "imagens": len(item["imagens"]) + sum(map(bool, item["imagensAlternativas"])),
            }
        except QuestaoRecusada as exc:
            linha["motivo"] = str(exc)
        itens.append(linha)
    return {"questoes": itens, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA}


def _partidas_visiveis(user: Dict[str, Any]):
    query = db.session.query(AoVivoPartida, AoVivoPacote).join(AoVivoPacote, AoVivoPartida.pacote_id == AoVivoPacote.id)
    if str(user.get("role") or "").lower() in ("admin", "tecadm"):
        return query
    turmas = [str(t.id) for t in _turmas_da_pessoa(user)]
    return query.filter(or_(AoVivoPacote.class_id.in_(turmas), AoVivoPacote.created_by == user["id"]))


def _ficha(partida: AoVivoPartida, pacote: AoVivoPacote, turmas: Dict[str, str], escolas: Dict[str, str]) -> Dict[str, Any]:
    return {
        "id": partida.id, "titulo": partida.titulo or "", "jogo": partida.jogo or "", "situacao": partida.situacao,
        "criada_em": partida.criada_em.isoformat() + "Z",
        "questoes_corrigidas": partida.questoes_corrigidas, "questoes_previstas": partida.questoes_previstas,
        "turma": {"id": pacote.class_id, "nome": turmas.get(pacote.class_id) or "Turma removida"},
        "escola": {"id": pacote.school_id or "", "nome": escolas.get(str(pacote.school_id)) or ""},
    }


def _nomes(pacotes: List[AoVivoPacote]):
    ids = [i for i in {ensure_uuid(p.class_id) for p in pacotes} if i]
    turmas = {str(t.id): t.name or "" for t in Class.query.filter(Class.id.in_(ids)).all()} if ids else {}
    escolas = {str(p.school_id) for p in pacotes if p.school_id}
    nomes = db.session.query(School.id, School.name).filter(School.id.in_(escolas)).all() if escolas else []
    return turmas, {str(i): n for i, n in nomes}


def _percentual(parte: int, todo: int) -> int:
    return int(100 * parte / todo + 0.5) if todo else 0


def listar_partidas(user: Dict[str, Any], filtros: Dict[str, Any]) -> Dict[str, Any]:
    query = _partidas_visiveis(user)
    if filtros.get("class_id"):
        query = query.filter(AoVivoPacote.class_id == str(filtros["class_id"]))
    total, pagina = query.count(), _pagina(filtros.get("pagina"))
    linhas = (
        query.order_by(AoVivoPartida.criada_em.desc(), AoVivoPartida.id)
        .offset((pagina - 1) * POR_PAGINA).limit(POR_PAGINA).all()
    )
    turmas, escolas = _nomes([pacote for _, pacote in linhas])
    somas = {
        i: (n, int(a or 0)) for i, n, a in
        db.session.query(AoVivoParticipante.partida_id, func.count(AoVivoParticipante.id), func.sum(AoVivoParticipante.acertos))
        .filter(AoVivoParticipante.partida_id.in_([p.id for p, _ in linhas])).group_by(AoVivoParticipante.partida_id)
    } if linhas else {}
    partidas = []
    for partida, pacote in linhas:
        alunos, acertos = somas.get(partida.id, (0, 0))
        partidas.append({
            **_ficha(partida, pacote, turmas, escolas), "participantes": alunos,
            "aproveitamento": _percentual(acertos, alunos * partida.questoes_corrigidas),
        })
    return {"partidas": partidas, "total": total, "pagina": pagina, "por_pagina": POR_PAGINA}


def _nomes_distintos(alunos: Dict[str, str]) -> Dict[str, str]:
    """Nome de cada aluno; quem tem xará na turma leva a matrícula junto."""
    vezes = Counter(alunos.values())
    repetidos = [i for i, nome in alunos.items() if vezes[nome] > 1]
    if not repetidos:
        return dict(alunos)
    matriculas = {
        i: m for i, m in db.session.query(Student.id, Student.registration).filter(Student.id.in_(repetidos)) if m
    }
    return {i: f"{nome} (matrícula {matriculas[i]})" if i in matriculas else nome for i, nome in alunos.items()}


def ver_partida(user: Dict[str, Any], partida_id: str) -> Dict[str, Any]:
    achada = _partidas_visiveis(user).filter(AoVivoPartida.id == partida_id).first()
    if not achada:
        raise AoVivoErro("Partida não encontrada ou sem permissão.", 404)
    partida, pacote = achada
    participantes = (
        AoVivoParticipante.query.filter_by(partida_id=partida.id)
        .order_by(AoVivoParticipante.posicao, AoVivoParticipante.nome).all()
    )
    respostas: Dict[str, List[AoVivoResposta]] = {p.id: [] for p in participantes}
    for r in AoVivoResposta.query.filter(AoVivoResposta.participante_id.in_(list(respostas))).order_by(AoVivoResposta.ordem):
        respostas[r.participante_id].append(r)

    ordem = {r.ordem: r.question_id for lista in respostas.values() for r in lista}
    cadastro = {
        str(q.id): q for q in
        Question.query.options(joinedload(Question.subject)).filter(Question.id.in_(list(ordem.values()))).all()
    }
    codigos = codigos_de_habilidade(list(cadastro.values()))
    questoes = []
    for numero, question_id in sorted(ordem.items()):
        dadas = Counter(
            "branco" if r.resposta is None else "acerto" if r.correta else "erro"
            for lista in respostas.values() for r in lista if r.ordem == numero
        )
        q = cadastro.get(question_id)
        questoes.append({
            "ordem": numero, "question_id": question_id, "resumo": _resumo(q) if q else "Questão removida",
            "disciplina": q.subject.name if q and q.subject else "", "habilidade": codigos.get(question_id, ""),
            "gabarito": pacote.gabarito.get(question_id, ""),
            "acertos": dadas["acerto"], "erros": dadas["erro"], "brancos": dadas["branco"],
            "aproveitamento": _percentual(dadas["acerto"], len(participantes)),
        })
    presentes = {p.student_id for p in participantes}
    nomes = _nomes_distintos({**pacote.alunos, **{p.student_id: p.nome for p in participantes}})
    turmas, escolas = _nomes([pacote])
    return {
        **_ficha(partida, pacote, turmas, escolas),
        "aproveitamento": _percentual(sum(p.acertos for p in participantes), len(participantes) * partida.questoes_corrigidas),
        "participantes": [
            {
                "student_id": p.student_id, "nome": nomes[p.student_id], "posicao": p.posicao, "pontos": p.pontos,
                "acertos": p.acertos, "bonus": p.bonus, "estrelas": p.estrelas,
                "respostas": [{"ordem": r.ordem, "resposta": r.resposta, "correta": r.correta} for r in respostas[p.id]],
            }
            for p in participantes
        ],
        "ausentes": sorted(nomes[i] for i in pacote.alunos if i not in presentes),
        "questoes": questoes,
    }
