# -*- coding: utf-8 -*-
"""Regra única do ranking individual (ResultadoEscopo), sem banco."""
from types import SimpleNamespace

import app.routes.evaluation_results_routes as routes
import app.services.adap_resultado_pareado as pareado
from app.services.evaluation_group_service import GroupTestInfo
from app.services.ranking_report_service import RankingReportService
from app.services.resultado_escopo import ranking_alunos_de_validos, resultados_validos

TESTS_INFO = [
    GroupTestInfo("lp", "LP", "serie", "1º Ano", [{"id": "lp", "name": "Língua Portuguesa"}]),
    GroupTestInfo("mat", "MAT", "serie", "1º Ano", [{"id": "mat", "name": "Matemática"}]),
]


def _er(student_id, test_id, *, proficiency=250.0, grade=7.0, correct=10, total=22):
    return SimpleNamespace(
        id=f"{student_id}-{test_id}",
        student_id=student_id,
        test_id=test_id,
        correct_answers=correct,
        total_questions=total,
        score_percentage=100.0 * correct / total,
        grade=grade,
        proficiency=proficiency,
        classification="Adequado",
        subject_results=None,
        school_id_snapshot="esc",
        class_id_snapshot="turma",
        grade_id_snapshot="serie",
        enrollment_id_snapshot=None,
        calculated_at=None,
    )


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._rows)


def _marcar_adap(monkeypatch, adap_ids):
    monkeypatch.setattr(
        pareado,
        "adap_students_level_12",
        lambda students: {
            str(s.id): SimpleNamespace(is_special=True, level=2)
            for s in students
            if str(s.id) in adap_ids
        },
    )


# ---------- Política ADAP (adap_resultado_pareado) ----------

def test_adap_entra_no_ranking_so_com_filtro_adap():
    assert pareado.adap_entra_no_ranking("adap")
    assert pareado.adap_entra_no_ranking(" ADAP ")
    assert not pareado.adap_entra_no_ranking("todos")
    assert not pareado.adap_entra_no_ranking("regular_adap")
    assert not pareado.adap_entra_no_ranking(None)


def test_filtrar_resultados_ranking_adap(monkeypatch):
    _marcar_adap(monkeypatch, {"a1"})
    alunos = [SimpleNamespace(id="r1"), SimpleNamespace(id="a1")]
    rows = [_er("r1", "lp"), _er("a1", "lp")]
    assert [r.student_id for r in pareado.filtrar_resultados_ranking_adap(rows, alunos, "todos")] == ["r1"]
    assert [r.student_id for r in pareado.filtrar_resultados_ranking_adap(rows, alunos, "adap")] == ["r1", "a1"]


# ---------- Seleção (resultados_validos) ----------

def test_resultados_validos_tira_inconsistente_e_pendente(monkeypatch):
    """ADAP que fez a regular é inconsistente; sem prova é pendente; só ADAP válido fica."""
    alunos = [
        SimpleNamespace(id="inconsistente", class_id="turma", class_=None),
        SimpleNamespace(id="valido", class_id="turma", class_=None),
        SimpleNamespace(id="pendente", class_id="turma", class_=None),
    ]
    regulares = [_er("inconsistente", "reg", total=44)]
    adap_valido = _er("valido", "adap-lp", total=11, correct=10)

    monkeypatch.setattr(
        "app.services.resultado_universo.filtrar_alunos_resultado",
        lambda students, filtro: list(students),
    )
    _marcar_adap(monkeypatch, {"inconsistente", "valido", "pendente"})
    monkeypatch.setattr(
        pareado,
        "find_paired_adap_tests",
        lambda *_a, **_k: [SimpleNamespace(id="adap-lp", title="ADAP II - LP")],
    )
    fake_er = SimpleNamespace(
        query=_FakeQuery([adap_valido]),
        test_id=SimpleNamespace(in_=lambda ids: True),
        student_id=SimpleNamespace(in_=lambda ids: True),
    )
    monkeypatch.setattr("app.models.evaluationResult.EvaluationResult", fake_er)

    out = resultados_validos(["reg"], alunos, regulares, alunos="adap")

    assert [r.student_id for r in out] == ["valido"]
    assert out[0].test_id == "reg"
    assert out[0].total_questions == 11


# ---------- Ranking central (ranking_alunos_de_validos) ----------

def _cenario_grupo():
    alunos = [
        SimpleNamespace(id="adap1", name="ADAP UM"),
        SimpleNamespace(id="adap2", name="ADAP DOIS"),
        SimpleNamespace(id="parcial", name="SO LP"),
        SimpleNamespace(id="reg", name="REGULAR"),
    ]
    validos = [
        # ADAP 1: prova maior, mais acertos, proficiência menor
        _er("adap1", "lp", proficiency=300.0, correct=20, total=22),
        _er("adap1", "mat", proficiency=300.0, correct=20, total=22),
        # ADAP 2: prova menor, menos acertos, proficiência maior
        _er("adap2", "lp", proficiency=320.0, correct=10, total=11),
        _er("adap2", "mat", proficiency=320.0, correct=10, total=11),
        _er("parcial", "lp", proficiency=350.0, correct=22, total=22),
        _er("reg", "lp", proficiency=310.0, correct=40, total=44),
        _er("reg", "mat", proficiency=310.0, correct=40, total=44),
    ]
    return alunos, validos


def test_ranking_central_com_adap_lista_completos_por_nota_e_proficiencia(monkeypatch):
    _marcar_adap(monkeypatch, {"adap1", "adap2", "parcial"})
    alunos, validos = _cenario_grupo()

    linhas = ranking_alunos_de_validos(
        ["lp", "mat"], alunos, validos, alunos="adap", tests_info=TESTS_INFO, course_name="Anos Iniciais"
    )

    assert [l.student_id for l in linhas] == ["adap2", "reg", "adap1"]
    assert all(l.completo for l in linhas)


def test_ranking_central_com_todos_tira_adap(monkeypatch):
    _marcar_adap(monkeypatch, {"adap1", "adap2", "parcial"})
    alunos, validos = _cenario_grupo()

    linhas = ranking_alunos_de_validos(
        ["lp", "mat"], alunos, validos, alunos="todos", tests_info=TESTS_INFO, course_name="Anos Iniciais"
    )

    assert [l.student_id for l in linhas] == ["reg"]


def test_ranking_central_empate_desempata_por_nome(monkeypatch):
    _marcar_adap(monkeypatch, set())
    alunos = [SimpleNamespace(id="b", name="BRUNO"), SimpleNamespace(id="a", name="ANA")]
    validos = [_er("b", "lp", grade=8.0, proficiency=280.0), _er("a", "lp", grade=8.0, proficiency=280.0)]

    linhas = ranking_alunos_de_validos(["lp"], alunos, validos, alunos="todos")

    assert [l.student_id for l in linhas] == ["a", "b"]


# ---------- Consumidores: /avaliacoes e ranking geral ----------

def _patch_rota(monkeypatch, alunos, validos):
    monkeypatch.setattr(
        routes, "_obter_alunos_base_escopo_relatorio", lambda *a, **k: list(alunos)
    )
    monkeypatch.setattr(
        "app.services.evaluation_result_snapshot.class_ids_for_evaluation_in_scope",
        lambda *a, **k: ["turma"],
    )
    monkeypatch.setattr(
        "app.services.evaluation_result_snapshot.query_evaluation_results_for_stats",
        lambda *a, **k: _FakeQuery(validos),
    )
    monkeypatch.setattr(
        "app.services.evaluation_result_snapshot.prefetch_placement_from_results",
        lambda rows: ({}, {}, {}),
    )
    monkeypatch.setattr(
        "app.services.evaluation_result_snapshot.resolve_participant_display_context",
        lambda student, resultado, *a: {
            "nome": getattr(student, "name", ""),
            "escola_id": "esc",
            "escola": "Escola",
            "serie": "1º Ano",
            "turma": "A",
            "shift": "",
            "contexto_colocacao": "snapshot",
        },
    )
    monkeypatch.setattr(
        "app.services.alunos_resultado_filtro.aplicar_universo_alunos",
        lambda students, filtro, rows: (list(students), list(rows)),
    )
    # Resultados do cenário já são os válidos (o pareamento tem teste próprio).
    monkeypatch.setattr(
        "app.services.resultado_escopo.resultados_validos",
        lambda test_ids, students, rows, alunos="todos": list(rows),
    )


def test_avaliacoes_e_ranking_geral_dao_o_mesmo_ranking(monkeypatch):
    _marcar_adap(monkeypatch, {"adap1", "adap2", "parcial"})
    alunos, validos = _cenario_grupo()
    _patch_rota(monkeypatch, alunos, validos)
    monkeypatch.setattr(
        "app.services.resultado_escopo._tests_info_das_provas", lambda ids: TESTS_INFO
    )
    monkeypatch.setattr(
        "app.services.resultado_escopo.resolve_contexto_avaliacao",
        lambda ids, results=None: ("Anos Iniciais", True),
    )
    scope_info = {
        "alunos": "adap",
        "adap_pareamento": True,
        "municipio_id": "cidade",
        "grupo_tests_info": TESTS_INFO,
    }

    rota = routes._calcular_ranking_resultado_escopo(
        ["lp", "mat"], scope_info, "municipio", {"role": "admin"}
    )
    geral = RankingReportService._alunos_do_pacote(
        {
            "students": alunos,
            "notas_por_prova": validos,
            "alunos_filtro": "adap",
            "evaluation_id": "lp",
            "evaluation_ids": ["lp", "mat"],
        }
    )

    assert [(r["posicao"], r["aluno"]["id"]) for r in rota] == [(1, "adap2"), (2, "reg"), (3, "adap1")]
    assert [(r["position"], r["student_id"]) for r in geral] == [(1, "adap2"), (2, "reg"), (3, "adap1")]
    for linha_rota, linha_geral in zip(rota, geral):
        assert linha_rota["aluno"]["nota"] == linha_geral["average_score"]
        assert linha_rota["aluno"]["proficiencia"] == round(linha_geral["average_proficiency"], 2)
    assert rota[0]["aluno"]["participacao"]["completo"] is True
    assert geral[0]["completed_evaluations"] == 2


def test_ranking_pelo_resultado_escopo_so_com_parametro_alunos():
    assert routes._ranking_pelo_resultado_escopo({"alunos": "todos", "adap_pareamento": True})
    assert routes._ranking_pelo_resultado_escopo({"alunos": "adap", "adap_pareamento": True})
    assert not routes._ranking_pelo_resultado_escopo({"alunos": "regular"})
    assert not routes._ranking_pelo_resultado_escopo(None)
