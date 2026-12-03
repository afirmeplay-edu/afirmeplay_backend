"""GERAL com Matemática deve usar a mesma escala de nota da disciplina."""

from types import SimpleNamespace

from app.routes.evaluation_results_routes import (
    _has_matematica_para_geral,
    _nome_indica_matematica,
    _test_has_matematica,
)
from app.services.evaluation_calculator import EvaluationCalculator as EC
from app.utils.school_equal_weight_means import hierarchical_mean_grade_and_proficiency


def test_nome_indica_matematica():
    assert _nome_indica_matematica("Matemática") is True
    assert _nome_indica_matematica("matematica") is True
    assert _nome_indica_matematica("Português") is False


def test_test_has_matematica_from_subject_rel():
    test_mat = SimpleNamespace(
        subject_rel=SimpleNamespace(name="Matemática"),
        subjects_info=None,
    )
    test_pt = SimpleNamespace(
        subject_rel=SimpleNamespace(name="Português"),
        subjects_info=None,
    )
    assert _test_has_matematica(test_mat) is True
    assert _test_has_matematica(test_pt) is False


def test_has_matematica_from_grupo_disciplinas():
    scope = {"grupo": {"disciplinas": ["Português", "Matemática"]}}
    assert _has_matematica_para_geral(scope_info=scope) is True
    scope_pt = {"grupo": {"disciplinas": ["Português"]}}
    assert _has_matematica_para_geral(scope_info=scope_pt) is False


def test_calculate_grade_geral_with_matematica_matches_disciplina():
    """Caso real: prof 235.63 → Mat 6.7; GERAL legado dava 6.79."""
    p = 235.63
    nota_mat = EC.calculate_grade(p, "Anos Iniciais", "Matemática")
    nota_geral_legado = EC.calculate_grade(p, "Anos Iniciais", "GERAL")
    nota_geral_fix = EC.calculate_grade(
        p, "Anos Iniciais", "GERAL", has_matematica=True
    )
    assert nota_mat == 6.7
    assert nota_geral_legado == 6.79
    assert nota_geral_fix == nota_mat


def test_hierarchical_geral_math_only_matches_subject_grade():
    results = [
        SimpleNamespace(
            grade=6.7,
            proficiency=235.63,
            school_id_snapshot="s1",
            class_id_snapshot="c1",
            grade_id_snapshot="g1",
        )
    ]
    media_nota_geral, media_prof = hierarchical_mean_grade_and_proficiency(
        results,
        "turma",
        course_name="Anos Iniciais",
        subject_name="GERAL",
        has_matematica=True,
    )
    media_nota_mat, _ = hierarchical_mean_grade_and_proficiency(
        results,
        "turma",
        course_name="Anos Iniciais",
        subject_name="Matemática",
    )
    assert media_prof == 235.63
    assert media_nota_geral == media_nota_mat == 6.7


def test_geral_regra_b_nao_media_das_notas_dos_cards():
    """GERAL = calculate_grade(média das profs), não média das notas disciplinares."""
    from app.utils.decimal_helpers import round_to_two_decimals

    results = [
        SimpleNamespace(
            student_id="a1",
            grade=0.0,
            proficiency=0.0,
            school_id_snapshot="s1",
            class_id_snapshot="c1",
            grade_id_snapshot="g1",
            subject_results={
                "pt": {"subject_name": "Português", "proficiency": 172.75, "grade": 4.5},
                "mat": {"subject_name": "Matemática", "proficiency": 235.63, "grade": 6.7},
            },
        )
    ]
    nota, prof = hierarchical_mean_grade_and_proficiency(
        results,
        "turma",
        course_name="Anos Iniciais",
        subject_name="GERAL",
        has_matematica=True,
    )
    media_prof = round_to_two_decimals((172.75 + 235.63) / 2)
    assert round(prof, 2) == media_prof
    assert nota == EC.calculate_grade(
        media_prof, "Anos Iniciais", "GERAL", has_matematica=True
    )
    assert nota != 5.6  # média das notas (fórmula paralela antiga)


def test_aplicar_media_geral_das_disciplinas_nao_sobrescreve():
    """Hook legado virou no-op: GERAL permanece o valor Regra B já calculado."""
    from app.routes.evaluation_results_routes import (
        _aplicar_media_geral_das_disciplinas_grupo,
    )

    payload = {
        "media_nota_geral": 5.5,
        "media_proficiencia_geral": 204.19,
        "por_disciplina": [
            {"disciplina": "Português", "media_nota": 4.5, "media_proficiencia": 172.75},
            {"disciplina": "Matemática", "media_nota": 6.7, "media_proficiencia": 235.63},
        ],
    }
    _aplicar_media_geral_das_disciplinas_grupo(payload, {"grupo": {"agrupado": True}})
    assert payload["media_nota_geral"] == 5.5
    assert payload["media_proficiencia_geral"] == 204.19


def test_anexar_cards_nao_altera_geral(monkeypatch):
    from app.routes import evaluation_results_routes as routes

    def _cards(_class_tests, scope_info, _nivel, matriculados=None):
        return [
            {"disciplina": "Português", "media_nota": 5.97, "media_proficiencia": 213.3},
        ]

    monkeypatch.setattr(
        routes,
        "_calcular_estatisticas_gerais_por_disciplina_escopo",
        _cards,
    )
    payload = {
        "media_nota_geral": 5.86,
        "media_proficiencia_geral": 210.1,
    }
    routes._anexar_cards_e_media_geral(payload, [], {}, "municipio")
    assert payload["por_disciplina"][0]["disciplina"] == "Português"
    # GERAL permanece o já calculado (Regra B / ResultadoEscopo).
    assert payload["media_nota_geral"] == 5.86
    assert payload["media_proficiencia_geral"] == 210.1
