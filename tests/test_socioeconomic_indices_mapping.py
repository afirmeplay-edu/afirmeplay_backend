# -*- coding: utf-8 -*-
"""Testes unitários leves (sem carregar o app Flask) para índices e aluno único."""

from datetime import datetime
from types import SimpleNamespace
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
UNIQUE_PATH = ROOT / "app" / "socioeconomic_forms" / "services" / "unique_response_scope.py"

spec = spec_from_file_location("unique_response_scope", UNIQUE_PATH)
unique_mod = module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(unique_mod)

normalize_option_text = unique_mod.normalize_option_text
answer_equals = unique_mod.answer_equals
answer_not_equals = unique_mod.answer_not_equals
extract_index_answer = unique_mod.extract_index_answer
matches_index_rule = unique_mod.matches_index_rule
form_has_answer_key = unique_mod.form_has_answer_key
pick_latest_unique_by_student = unique_mod.pick_latest_unique_by_student
response_recency_key = unique_mod.response_recency_key

MAP_REPROVACAO = {'key': 'q18', 'legacy_keys': ('q19',), 'positive_if_not': 'Não'}
MAP_WIFI = {'key': 'q14b', 'legacy_keys': ('q13b',), 'equals': 'Não'}
MAP_ENGAJAMENTO = {'key': 'q11b', 'legacy_keys': ('q10',), 'equals': 'Nunca'}


def _row(responses, student_id="s1", completed_at=None, resp_id="r1", form_id="f1"):
    response = SimpleNamespace(
        id=resp_id,
        form_id=form_id,
        responses=responses,
        completed_at=completed_at,
        updated_at=completed_at,
        started_at=completed_at,
    )
    user = SimpleNamespace(id="u1", name="Aluno")
    student = SimpleNamespace(id=student_id, birth_date=None)
    school = SimpleNamespace(id="sch", name="Escola")
    grade = SimpleNamespace(id="g", name="4º Ano", education_stage_id=None)
    class_ = SimpleNamespace(id="c", name="A")
    city = SimpleNamespace(id="city", name="Limoeiro", state="AL")
    return (response, user, student, school, grade, class_, city)


def test_normalize_option_text_case_and_spaces():
    assert normalize_option_text("  Não  ") == normalize_option_text("não")
    assert answer_equals("Nunca", "nunca")
    assert answer_equals("Sim, uma vez", " sim,  uma vez ")


def test_historico_reprovacao_q18_rule():
    assert matches_index_rule("Sim, uma vez", MAP_REPROVACAO)
    assert matches_index_rule("Sim, duas vezes ou mais", MAP_REPROVACAO)
    assert not matches_index_rule("Não", MAP_REPROVACAO)
    assert not matches_index_rule(None, MAP_REPROVACAO)
    assert not matches_index_rule("", MAP_REPROVACAO)


def test_sem_internet_q14b_rule():
    assert matches_index_rule("Não", MAP_WIFI)
    assert matches_index_rule("não", MAP_WIFI)
    assert not matches_index_rule("Sim", MAP_WIFI)
    assert not matches_index_rule("Nenhum", MAP_WIFI)


def test_engajamento_q11b_rule():
    assert matches_index_rule("Nunca", MAP_ENGAJAMENTO)
    assert matches_index_rule("nunca", MAP_ENGAJAMENTO)
    assert not matches_index_rule("Sempre", MAP_ENGAJAMENTO)
    assert not matches_index_rule("Ensino Médio completo", MAP_ENGAJAMENTO)


def test_no_per_response_legacy_when_template_has_primary():
    """Template com q18: q18 vazio NÃO pode cair em q19 ('Nunca' ≠ 'Não')."""
    responses = {"q18": "", "q19": "Nunca"}
    use_legacy = not form_has_answer_key({"q18", "q19"}, "q18")
    assert use_legacy is False
    answer = extract_index_answer(responses, MAP_REPROVACAO, use_legacy=use_legacy)
    assert answer is None
    assert not matches_index_rule(answer, MAP_REPROVACAO)


def test_empty_primary_not_in_numerator_for_all_three_cards():
    saeb_keys = {"q18", "q14b", "q11b", "q19", "q13b", "q10"}
    cases = [
        ({"q18": None, "q19": "Sim, uma vez"}, MAP_REPROVACAO, "q18"),
        ({"q14b": "  ", "q13b": "Não"}, MAP_WIFI, "q14b"),
        ({"q11b": "", "q10": "Nunca"}, MAP_ENGAJAMENTO, "q11b"),
    ]
    for responses, mapping, key in cases:
        use_legacy = not form_has_answer_key(saeb_keys, key)
        answer = extract_index_answer(responses, mapping, use_legacy=use_legacy)
        assert answer is None
        assert not matches_index_rule(answer, mapping)


def test_legacy_only_when_form_template_lacks_primary():
    """Formulário legado sem q18: aí sim usa q19."""
    legacy_keys = {"q19", "q13b", "q10"}
    assert form_has_answer_key(legacy_keys, "q18") is False
    answer = extract_index_answer(
        {"q19": "Sim, uma vez"},
        MAP_REPROVACAO,
        use_legacy=True,
    )
    assert answer == "Sim, uma vez"
    assert matches_index_rule(answer, MAP_REPROVACAO)

    # Mesmo com q19='Nunca', legado de reprovação (positive_if_not Não) conta
    never = extract_index_answer({"q19": "Nunca"}, MAP_REPROVACAO, use_legacy=True)
    assert never == "Nunca"
    assert matches_index_rule(never, MAP_REPROVACAO)


def test_legacy_wifi_and_engajamento_only_without_primary_on_form():
    assert extract_index_answer({"q13b": "Não"}, MAP_WIFI, use_legacy=False) is None
    assert extract_index_answer({"q13b": "Não"}, MAP_WIFI, use_legacy=True) == "Não"
    assert extract_index_answer({"q10": "Nunca"}, MAP_ENGAJAMENTO, use_legacy=False) is None
    assert extract_index_answer({"q10": "Nunca"}, MAP_ENGAJAMENTO, use_legacy=True) == "Nunca"


def test_pick_latest_unique_by_student():
    older = _row({"q1": "A"}, student_id="s1", completed_at=datetime(2026, 1, 1), resp_id="old")
    newer = _row({"q1": "B"}, student_id="s1", completed_at=datetime(2026, 10, 9), resp_id="new")
    other = _row({"q1": "C"}, student_id="s2", completed_at=datetime(2026, 5, 1), resp_id="oth")
    picked = pick_latest_unique_by_student([older, newer, other])
    assert len(picked) == 2
    by_student = {r[2].id: r[0].responses["q1"] for r in picked}
    assert by_student["s1"] == "B"
    assert by_student["s2"] == "C"
    assert response_recency_key(newer[0]) > response_recency_key(older[0])
