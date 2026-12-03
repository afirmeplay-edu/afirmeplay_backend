# -*- coding: utf-8 -*-
"""Otimização pontual: mapa local school_id -> School no /avaliacoes.

Garante que as três funções da auditoria não disparam Class.school
(School.query.filter(...).first() por acesso) e preservam a semântica.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.models.studentClass import Class as ClassModel


def _raise_school_property(_self):
    raise AssertionError("Class.school não deve ser acessado neste caminho")


@pytest.fixture(scope="module")
def app():
    from app import create_app

    application = create_app()
    application.config["TESTING"] = True
    return application


@pytest.fixture
def bloquear_class_school():
    """Falha o teste se Class.school for acessado."""
    with patch.object(ClassModel, "school", property(_raise_school_property)):
        yield


def _cidade(cid="city-1", name="Maceió", state="ALAGOAS"):
    return SimpleNamespace(id=cid, name=name, state=state)


def _escola(sid, name, city):
    return SimpleNamespace(id=sid, name=name, city_id=city.id, city=city)


def _turma(tid, school_id, name=None, grade=None):
    return SimpleNamespace(
        id=tid,
        school_id=school_id,
        name=name or f"Turma {tid}",
        grade=grade,
        grade_id=getattr(grade, "id", None),
    )


def _class_test(tid, turma, test=None):
    return SimpleNamespace(
        id=f"ct-{tid}",
        class_id=turma.id if turma else None,
        class_=turma,
        test=test or SimpleNamespace(
            id="test-1",
            title="Prova",
            course=None,
            created_at=None,
            subjects_info=None,
        ),
        test_id="test-1",
        status="applied",
    )


def _stats_vazias():
    return {
        "total_alunos": 0,
        "alunos_participantes": 0,
        "alunos_pendentes": 0,
        "alunos_ausentes": 0,
        "percentual_comparecimento": 0.0,
        "media_nota": 0.0,
        "media_proficiencia": 0.0,
        "distribuicao_classificacao": {
            "abaixo_do_basico": 0,
            "basico": 0,
            "adequado": 0,
            "avancado": 0,
        },
        "nivel_classificacao": None,
    }


def _mock_query(all_value=None, get_value=None, first_value=None):
    q = MagicMock(name="Query")
    q.filter.return_value = q
    q.filter_by.return_value = q
    q.all.return_value = list(all_value or [])
    q.first.return_value = first_value
    q.get.return_value = get_value
    return q


# ---------------------------------------------------------------------------
# 1. _determinar_escopo_busca
# ---------------------------------------------------------------------------

def _rodar_escopo(app, avaliacao, municipio_id, escolas_db, classes, class_tests, escola="all", user=None):
    from app.routes import evaluation_results_routes as routes

    city = _cidade(municipio_id)
    school_q = _mock_query(all_value=escolas_db)
    city_q = _mock_query(get_value=city)
    ct_q = _mock_query(all_value=class_tests)
    class_q = _mock_query(all_value=classes)

    with app.app_context():
        with patch.object(routes.City, "query", city_q), \
             patch.object(routes.ClassTest, "query", ct_q), \
             patch.object(routes.Class, "query", class_q), \
             patch.object(routes.School, "query", school_q), \
             patch.object(routes, "verificar_permissao_filtros", return_value={"permitted": True, "scope": "all"}), \
             patch.object(routes, "parse_avaliacao_ids", return_value=[avaliacao]):
            result = routes._determinar_escopo_busca(
                "ALAGOAS", municipio_id, escola, "all", "all", avaliacao, user
            )
    return result, school_q


def test_escopo_multiplas_turmas_mesma_escola_uma_consulta_em_lote(app, bloquear_class_school):
    city = _cidade()
    escola_a = _escola("esc-a", "Escola A", city)
    t1 = _turma("turma-1", "esc-a")
    t2 = _turma("turma-2", "esc-a")
    cts = [_class_test("1", t1), _class_test("2", t2)]

    result, school_q = _rodar_escopo(app, "av-1", city.id, [escola_a], [t1, t2], cts)

    assert [e.id for e in result["escolas"]] == ["esc-a"]
    school_q.filter.assert_called_once()
    assert school_q.all.call_count == 1
    assert school_q.first.call_count == 0


def test_escopo_escolas_diferentes_preserva_ordem_primeira_turma(app, bloquear_class_school):
    city = _cidade()
    escola_a = _escola("esc-a", "Escola A", city)
    escola_b = _escola("esc-b", "Escola B", city)
    t1 = _turma("turma-1", "esc-b")  # B aparece primeiro
    t2 = _turma("turma-2", "esc-a")
    t3 = _turma("turma-3", "esc-b")
    cts = [_class_test("1", t1), _class_test("2", t2), _class_test("3", t3)]

    result, _ = _rodar_escopo(app, "av-1", city.id, [escola_a, escola_b], [t1, t2, t3], cts)

    assert [e.id for e in result["escolas"]] == ["esc-b", "esc-a"]


def test_escopo_filtra_por_municipio(app, bloquear_class_school):
    city = _cidade("city-1")
    outra = _cidade("city-2", name="Arapiraca")
    escola_ok = _escola("esc-ok", "Dentro", city)
    escola_fora = _escola("esc-fora", "Fora", outra)
    t1 = _turma("turma-1", "esc-ok")
    t2 = _turma("turma-2", "esc-fora")
    cts = [_class_test("1", t1), _class_test("2", t2)]

    result, _ = _rodar_escopo(
        app, "av-1", city.id, [escola_ok, escola_fora], [t1, t2], cts
    )

    assert [e.id for e in result["escolas"]] == ["esc-ok"]


def test_escopo_turma_sem_school_id_e_lista_vazia(app, bloquear_class_school):
    city = _cidade()
    t_sem = _turma("turma-x", None)
    result, school_q = _rodar_escopo(
        app, "av-1", city.id, [], [t_sem], [_class_test("1", t_sem)]
    )
    assert result["escolas"] == []
    school_q.filter.assert_not_called()

    result_vazio, school_q2 = _rodar_escopo(app, "av-1", city.id, [], [], [])
    assert result_vazio["escolas"] == []
    school_q2.filter.assert_not_called()


# ---------------------------------------------------------------------------
# 2. Contagem de escolas no card (total_escolas via school_id)
# ---------------------------------------------------------------------------

def _contar_escolas_como_no_card(class_tests):
    """Espelha a expressão de total_escolas após a otimização."""
    return len(set(
        ct.class_.school_id for ct in class_tests if ct.class_ and ct.class_.school_id
    ))


def test_card_conta_escolas_distintas_sem_school_property(bloquear_class_school):
    t1 = _turma("t1", "esc-a")
    t2 = _turma("t2", "esc-a")
    t3 = _turma("t3", "esc-b")
    t4 = _turma("t4", None)
    cts = [
        _class_test("1", t1),
        _class_test("2", t2),
        _class_test("3", t3),
        _class_test("4", t4),
        _class_test("5", None),
    ]
    assert _contar_escolas_como_no_card(cts) == 2
    assert _contar_escolas_como_no_card([]) == 0


def test_card_expressao_no_codigo_usa_school_id():
    import inspect
    from app.routes import evaluation_results_routes as routes

    src = inspect.getsource(routes._calcular_estatisticas_consolidadas_por_escopo)
    assert "ct.class_.school_id" in src
    assert "ct.class_.school.id" not in src
    assert '"total_escolas": len(set(ct.class_.school_id' in src


# ---------------------------------------------------------------------------
# 3. _gerar_resultados_detalhados_por_granularidade
# ---------------------------------------------------------------------------

def _rodar_detalhados(app, nivel, class_tests, escolas_db, scope_info=None):
    from app.routes import evaluation_results_routes as routes

    school_q = _mock_query(all_value=escolas_db)

    with app.app_context():
        with patch.object(routes.School, "query", school_q), \
             patch.object(routes, "_calcular_estatisticas_grupo", return_value=_stats_vazias()), \
             patch.object(routes, "_get_curso_nome", return_value="Anos Iniciais"), \
             patch.object(routes, "_titulo_avaliacao_detalhe", return_value="Prova"), \
             patch.object(routes, "_disciplina_avaliacao_detalhe", return_value="LP"), \
             patch.object(routes, "_formatar_data_para_evolucao", return_value=None):
            resultado = routes._gerar_resultados_detalhados_por_granularidade(
                class_tests, nivel, {}, scope_info or {}
            )
    return resultado, school_q


def test_detalhados_municipio_agrupa_por_escola_uma_consulta(app, bloquear_class_school):
    city = _cidade()
    escola_a = _escola("esc-a", "Escola A", city)
    escola_b = _escola("esc-b", "Escola B", city)
    # Escola fora de scope_info["escolas"] (cenário professor)
    t1 = _turma("t1", "esc-a")
    t2 = _turma("t2", "esc-a")
    t3 = _turma("t3", "esc-b")
    t4 = _turma("t4", None)
    cts = [
        _class_test("1", t1),
        _class_test("2", t2),
        _class_test("3", t3),
        _class_test("4", t4),
    ]
    scope = {"escolas": [escola_a]}  # esc-b deliberadamente ausente

    resultado, school_q = _rodar_detalhados(
        app, "municipio", cts, [escola_a, escola_b], scope
    )

    ids = sorted(r["id"] for r in resultado)
    assert ids == ["escola_esc-a", "escola_esc-b"]
    por_id = {r["id"]: r for r in resultado}
    assert por_id["escola_esc-a"]["escola"] == "Escola A"
    assert por_id["escola_esc-a"]["municipio"] == "Maceió"
    assert por_id["escola_esc-b"]["escola"] == "Escola B"
    school_q.filter.assert_called_once()
    assert school_q.all.call_count == 1
    assert school_q.first.call_count == 0


def test_detalhados_lista_vazia_e_sem_school_id(app, bloquear_class_school):
    resultado, school_q = _rodar_detalhados(app, "municipio", [], [])
    assert resultado == []
    school_q.filter.assert_not_called()

    t = _turma("t1", None)
    resultado2, school_q2 = _rodar_detalhados(
        app, "municipio", [_class_test("1", t)], []
    )
    assert resultado2 == []
    school_q2.filter.assert_not_called()


def test_detalhados_nivel_escola_usa_mapa(app, bloquear_class_school):
    city = _cidade()
    escola_a = _escola("esc-a", "Escola A", city)
    grade = SimpleNamespace(id="g1", name="1º Ano")
    t1 = _turma("t1", "esc-a", name="A", grade=grade)
    t2 = _turma("t2", "esc-a", name="B", grade=grade)
    cts = [_class_test("1", t1), _class_test("2", t2)]

    resultado, school_q = _rodar_detalhados(app, "escola", cts, [escola_a])

    assert len(resultado) == 2
    assert all(r["escola"] == "Escola A" for r in resultado)
    assert all(r["municipio"] == "Maceió" for r in resultado)
    school_q.filter.assert_called_once()
