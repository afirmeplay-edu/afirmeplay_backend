# -*- coding: utf-8 -*-
"""
Serviço para comparar duas avaliações e mostrar evolução
"""
from app import db
from app.models.test import Test
from app.models.question import Question
from app.models.testQuestion import TestQuestion
from app.models.evaluationResult import EvaluationResult
from app.models.studentAnswer import StudentAnswer
from app.models.subject import Subject
from app.models.skill import Skill
from app.services.evaluation_calculator import EvaluationCalculator
from datetime import datetime, timezone
import logging
from typing import Dict, Any, Optional, List, Tuple
import json
import dateutil.parser


def _as_naive_utc(value: Any) -> datetime:
    """Normaliza datetime para naive UTC, evitando TypeError naive vs aware no sort."""
    if value is None:
        return datetime.min
    if not isinstance(value, datetime):
        try:
            value = dateutil.parser.parse(str(value))
        except Exception:
            return datetime.min
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


class _ComparisonPoint:
    """Ponto do comparativo. ``id`` é o id recebido; ``instrument_id`` é a prova."""

    def __init__(self, test, point_id, application_id=None):
        object.__setattr__(self, "_test", test)
        object.__setattr__(self, "id", str(point_id))
        object.__setattr__(self, "instrument_id", str(test.id))
        object.__setattr__(self, "application_id", str(application_id) if application_id else None)

    def __getattr__(self, name):
        return getattr(self._test, name)


def _instrument_id(test_or_id) -> str:
    instrument = getattr(test_or_id, "instrument_id", None)
    if instrument:
        return str(instrument)
    raw = str(getattr(test_or_id, "id", test_or_id))
    from app.services.evolution_points_service import _resolve_evolution_point

    resolved, _application_id = _resolve_evolution_point(raw)
    return resolved


class EvaluationComparisonService:
    
    @staticmethod
    def compare_evaluations(
        test_ids: List[str],
        *,
        escopo_calculo: Optional[Dict[str, Any]] = None,
        nivel_granularidade: str = "municipio",
        filtros_aplicados: Optional[Dict[str, Any]] = None,
        grupos: Optional[List[List[str]]] = None,
        nomes: Optional[List[Optional[str]]] = None,
        alunos_filtro: str = "todos",
        parear: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Compara múltiplas avaliações e retorna a evolução sequencial entre elas

        ``grupos`` opcional: cada lista interna é um ponto. Com 2+ IDs, o ponto
        usa a mescla de Resultados. Sem grupos mesclados, o fluxo atual não muda.

        Pontos de séries diferentes ficam na ordem enviada (não por data), sem
        comparação de habilidades, e a resposta traz ``series_diferentes: true``.
        ``nomes`` opcional substitui o título de cada ponto (mesma posição).
        
        Args:
            test_ids: Lista de IDs das avaliações (mínimo 2)
            escopo_calculo: escopo hierárquico (municipio/escola/serie/turma) — mesma
                semântica de evaluation-results. Se None, usa todos os resultados.
            nivel_granularidade: nivel para agregação hierárquica
            filtros_aplicados: eco dos filtros do body (opcional)
            
        Returns:
            Dicionário com comparação completa ou None se erro
        """
        from app.services.evolution_points_service import comparison_uses_cycles, resolve_comparison_tests

        uses_cycles = False
        if grupos:
            _tests, _missing, resolved = resolve_comparison_tests(
                [item for group in grupos for item in group]
            )
            uses_cycles = comparison_uses_cycles(resolved)
        if grupos and (uses_cycles or any(len(group) > 1 for group in grupos)):
            return EvaluationComparisonService.compare_grouped_points(
                grupos,
                escopo_calculo=escopo_calculo,
                nivel_granularidade=nivel_granularidade,
                filtros_aplicados=filtros_aplicados,
                nomes=nomes,
                alunos_filtro=alunos_filtro,
                parear=parear,
            )

        import time
        service_start = time.time()
        
        try:
            from app.utils.school_equal_weight_means import (
                granularidade_to_hierarchical_target,
            )

            aggregation_level = granularidade_to_hierarchical_target(nivel_granularidade)
            
            if len(test_ids) < 2:
                logging.error(f"Mínimo de 2 avaliações necessário. Recebido: {len(test_ids)}")
                return None
            
            # Buscar todas as avaliações
            query_start = time.time()
            tests = Test.query.filter(Test.id.in_(test_ids)).all()
            query_time = time.time() - query_start
            
            if len(tests) != len(test_ids):
                missing_ids = set(test_ids) - {t.id for t in tests}
                logging.error(f"Avaliações não encontradas: {missing_ids}")
                return None
            
            # Buscar datas de aplicação e ordenar cronologicamente
            dates_start = time.time()
            from app.models.classTest import ClassTest
            from app.services.application_cycle_service import cycle_filter_from_request

            tests_with_dates = []
            
            for test in tests:
                # Buscar data de aplicação mais antiga do ciclo pedido
                class_tests = cycle_filter_from_request(
                    ClassTest.query.filter_by(test_id=test.id),
                    ClassTest,
                    [str(test.id)],
                ).all()
                application_date = None
                
                for ct in class_tests:
                    if ct.application:
                        try:
                            parsed_date = _as_naive_utc(dateutil.parser.parse(ct.application))
                            if application_date is None or parsed_date < application_date:
                                application_date = parsed_date
                        except Exception as e:
                            logging.warning(f"Erro ao parsear data de aplicação para teste {test.id}: {e}")
                
                # Se não encontrar data de aplicação, usar created_at como fallback
                if application_date is None:
                    application_date = _as_naive_utc(test.created_at) if test.created_at else datetime.min
                
                tests_with_dates.append({
                    'test': test,
                    'application_date': application_date
                })
            
            dates_time = time.time() - dates_start

            grade_info_by_test = {
                test.id: EvaluationComparisonService._resolve_test_grade_info(test)
                for test in tests
            }
            series_diferentes = EvaluationComparisonService._series_diferentes(
                grade_info_by_test.values()
            )

            if series_diferentes:
                # Séries diferentes: ordem escolhida pelo usuário.
                user_order = {str(test_id): index for index, test_id in enumerate(test_ids)}
                tests_with_dates.sort(key=lambda x: user_order.get(str(x['test'].id), len(user_order)))
            else:
                # Ordenar por data de aplicação (primeira aplicada primeiro)
                tests_with_dates.sort(key=lambda x: _as_naive_utc(x['application_date']))
            ordered_tests = [item['test'] for item in tests_with_dates]
            
            # Verificar se todas têm resultados (respeitando escopo quando informado)
            results_start = time.time()
            all_results = {}
            class_ids_by_test: Dict[str, List[Any]] = {}
            for test in ordered_tests:
                if escopo_calculo:
                    from app.models.student import Student
                    from app.services.evaluation_result_snapshot import (
                        class_ids_for_evaluation_in_scope,
                        query_evaluation_results_for_class_group,
                    )
                    from app.routes.evaluation_results_routes import (
                        _dedupe_evaluation_results_by_student,
                    )

                    class_ids = class_ids_for_evaluation_in_scope(
                        str(test.id), escopo_calculo
                    )
                    class_ids_by_test[test.id] = class_ids
                    base_ids = [
                        s.id
                        for s in Student.query.filter(Student.class_id.in_(class_ids)).all()
                    ] if class_ids else []
                    results = query_evaluation_results_for_class_group(
                        str(test.id), class_ids, base_ids
                    ).all()
                    results = _dedupe_evaluation_results_by_student(results)
                else:
                    class_ids_by_test[test.id] = []
                    results = cycle_filter_from_request(
                        EvaluationResult.query.filter_by(test_id=test.id),
                        EvaluationResult,
                        [str(test.id)],
                    ).all()
                results = EvaluationComparisonService._notas_do_ponto(
                    test.id,
                    class_ids_by_test.get(test.id) or [],
                    results,
                    alunos_filtro,
                    parear,
                )
                if not results:
                    logging.warning(
                        f"Avaliação {test.id} não possui resultados no escopo ({nivel_granularidade})"
                    )
                    return None
                all_results[test.id] = results
            
            results_time = time.time() - results_start

            custom_titles = {
                str(test_id): name
                for test_id, name in zip(test_ids, nomes or [])
                if name
            }

            # Preparar dados básicos das avaliações ordenadas
            evaluations_data = []
            for i, item in enumerate(tests_with_dates):
                test = item['test']
                evaluations_data.append(
                    EvaluationComparisonService._build_test_evaluation_entry(
                        test,
                        i + 1,
                        item['application_date'],
                        grade_info_by_test.get(test.id),
                    )
                )
                if str(test.id) in custom_titles:
                    evaluations_data[-1]["title"] = custom_titles[str(test.id)]
            
            # Fazer comparações sequenciais (1→2, 2→3, 3→4, etc.)
            comparisons_start = time.time()
            comparisons = []
            num_comparisons = len(ordered_tests) - 1
            municipio_escopo = (escopo_calculo or {}).get("municipio_id")
            
            for i in range(num_comparisons):
                comp_start = time.time()
                test_from = ordered_tests[i]
                test_to = ordered_tests[i + 1]
                results_from = all_results[test_from.id]
                results_to = all_results[test_to.id]
                
                
                # Comparação geral
                gen_start = time.time()
                general_comparison = EvaluationComparisonService._get_general_comparison(
                    results_from,
                    results_to,
                    test_from,
                    test_to,
                    aggregation_level=aggregation_level,
                    escopos=(
                        EvaluationComparisonService._escopo_resultado(
                            class_ids_by_test.get(test_from.id), municipio_escopo
                        ),
                        EvaluationComparisonService._escopo_resultado(
                            class_ids_by_test.get(test_to.id), municipio_escopo
                        ),
                    ),
                    alunos_filtro=alunos_filtro,
                )
                gen_time = time.time() - gen_start
                
                # Comparação por disciplina
                subj_start = time.time()
                subject_comparison = EvaluationComparisonService._get_subject_comparison(
                    test_from,
                    test_to,
                    results_from,
                    results_to,
                    aggregation_level=aggregation_level,
                )
                subj_time = time.time() - subj_start
                
                # Comparação por habilidade (só dentro da mesma série)
                skills_start = time.time()
                if series_diferentes:
                    skills_comparison = {}
                else:
                    skills_comparison = EvaluationComparisonService._get_skills_comparison(test_from, test_to, results_from, results_to)
                skills_time = time.time() - skills_start
                
                comparison_entry = {
                    "from_evaluation": EvaluationComparisonService._build_test_evaluation_ref(
                        test_from, i + 1, grade_info_by_test.get(test_from.id)
                    ),
                    "to_evaluation": EvaluationComparisonService._build_test_evaluation_ref(
                        test_to, i + 2, grade_info_by_test.get(test_to.id)
                    ),
                    "general_comparison": general_comparison,
                    "subject_comparison": subject_comparison,
                    "skills_comparison": skills_comparison
                }
                for ref_key, ref_test in (("from_evaluation", test_from), ("to_evaluation", test_to)):
                    if str(ref_test.id) in custom_titles:
                        comparison_entry[ref_key]["title"] = custom_titles[str(ref_test.id)]
                if series_diferentes:
                    comparison_entry["subjects_without_comparison"] = (
                        EvaluationComparisonService._subjects_without_comparison(
                            EvaluationComparisonService._extract_subjects_from_test(test_from),
                            EvaluationComparisonService._extract_subjects_from_test(test_to),
                            subject_comparison,
                        )
                    )
                comparisons.append(comparison_entry)
                
                comp_time = time.time() - comp_start
            
            comparisons_time = time.time() - comparisons_start
            
            # Calcular dados de participação para cada avaliação
            participation_start = time.time()
            participation_data = {
                "general": {},
                "by_school": {}
            }
            
            municipio_id = (escopo_calculo or {}).get("municipio_id")
            for i, test in enumerate(ordered_tests):
                eval_key = f"evaluation_{i+1}"
                scoped_ids = class_ids_by_test.get(test.id)
                if escopo_calculo is not None:
                    general_participation = EvaluationComparisonService._get_general_participation(
                        test.id,
                        class_ids=scoped_ids if scoped_ids is not None else [],
                        alunos_filtro=alunos_filtro,
                        municipio_id=municipio_id,
                    )
                    school_participation = EvaluationComparisonService._get_participation_by_school(
                        test.id,
                        class_ids=scoped_ids if scoped_ids is not None else [],
                        alunos_filtro=alunos_filtro,
                        municipio_id=municipio_id,
                    )
                else:
                    general_participation = EvaluationComparisonService._get_general_participation(
                        test.id, alunos_filtro=alunos_filtro, municipio_id=municipio_id
                    )
                    school_participation = EvaluationComparisonService._get_participation_by_school(
                        test.id, alunos_filtro=alunos_filtro, municipio_id=municipio_id
                    )
                participation_data["general"][eval_key] = general_participation
                participation_data["by_school"][eval_key] = school_participation
                
            
            participation_time = time.time() - participation_start
            total_service_time = time.time() - service_start
            
            response = {
                "nivel_granularidade": nivel_granularidade,
                "filtros_aplicados": filtros_aplicados,
                "evaluations": evaluations_data,
                "total_evaluations": len(ordered_tests),
                "comparisons": comparisons,
                "total_comparisons": len(comparisons),
                "participation": participation_data,
                "media_geral": EvaluationComparisonService._media_geral(
                    comparisons,
                    [
                        EvaluationComparisonService._contexto_teste(test.id, test)
                        for test in ordered_tests
                    ],
                ),
            }
            if series_diferentes:
                response["series_diferentes"] = True
            return response
            
        except Exception as e:
            logging.error(f"Erro ao comparar avaliações {test_ids}: {str(e)}", exc_info=True)
            return None

    @staticmethod
    def compare_grouped_points(
        grupos: List[List[str]],
        *,
        escopo_calculo: Optional[Dict[str, Any]] = None,
        nivel_granularidade: str = "municipio",
        filtros_aplicados: Optional[Dict[str, Any]] = None,
        nomes: Optional[List[Optional[str]]] = None,
        alunos_filtro: str = "todos",
        parear: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Um ponto por grupo. O GERAL do grupo mesclado reutiliza a mescla de Resultados."""
        from app.utils.school_equal_weight_means import (
            granularidade_to_hierarchical_target,
            hierarchical_mean_from_subject_rows,
        )
        from app.services.evolution_points_service import build_comparison_points

        aggregation_level = granularidade_to_hierarchical_target(nivel_granularidade)
        points = build_comparison_points(
            grupos,
            escopo_calculo,
            alunos_filtro=alunos_filtro,
            parear=parear,
        )
        series_diferentes = EvaluationComparisonService._series_diferentes(
            point.grade_info for point in points
        )
        for index, point in enumerate(points):
            name = nomes[index] if nomes and index < len(nomes) else None
            if name:
                point.title = name
            elif series_diferentes and point.is_group:
                grade_name = (point.grade_info or {}).get("grade_name")
                if grade_name and grade_name not in point.title:
                    point.title = f"{point.title} ({grade_name})"
        if not series_diferentes:
            points.sort(key=lambda point: _as_naive_utc(point.application_date))

        evaluations_data = []
        for index, point in enumerate(points):
            application = point.application_date
            created = point.created_at
            evaluations_data.append({
                "order": index + 1,
                "id": point.point_id,
                "title": point.title,
                "created_at": created.isoformat() if hasattr(created, "isoformat") else None,
                "application_date": application.isoformat() if hasattr(application, "isoformat") else None,
                "test_ids": point.ids,
                "agrupado": point.is_group,
                **(point.grade_info or {}),
            })

        comparisons = []
        municipio_escopo = (escopo_calculo or {}).get("municipio_id")
        for index in range(len(points) - 1):
            left = points[index]
            right = points[index + 1]
            if not left.is_group and not right.is_group:
                subject_comparison = EvaluationComparisonService._get_subject_comparison(
                    left.representative_test,
                    right.representative_test,
                    left.results,
                    right.results,
                    aggregation_level=aggregation_level,
                )
                skills_comparison = {} if series_diferentes else EvaluationComparisonService._get_skills_comparison(
                    left.representative_test,
                    right.representative_test,
                    left.results,
                    right.results,
                )
            else:
                subject_comparison = EvaluationComparisonService._compare_point_subjects(
                    left,
                    right,
                    aggregation_level,
                    hierarchical_mean_from_subject_rows,
                )
                skills_comparison = {}

            comparisons.append({
                "from_evaluation": {
                    "id": left.point_id,
                    "title": left.title,
                    "order": index + 1,
                    **(left.grade_info or {}),
                },
                "to_evaluation": {
                    "id": right.point_id,
                    "title": right.title,
                    "order": index + 2,
                    **(right.grade_info or {}),
                },
                "general_comparison": EvaluationComparisonService._get_general_comparison(
                    left.results,
                    right.results,
                    left.representative_test,
                    right.representative_test,
                    aggregation_level=aggregation_level,
                    escopos=(
                        None if left.is_group else EvaluationComparisonService._escopo_resultado(
                            left.class_ids, municipio_escopo
                        ),
                        None if right.is_group else EvaluationComparisonService._escopo_resultado(
                            right.class_ids, municipio_escopo
                        ),
                    ),
                    alunos_filtro=alunos_filtro,
                ),
                "subject_comparison": subject_comparison,
                "skills_comparison": skills_comparison,
                "subjects_without_comparison": EvaluationComparisonService._subjects_without_comparison(
                    EvaluationComparisonService._point_subjects(left),
                    EvaluationComparisonService._point_subjects(right),
                    subject_comparison,
                ),
            })

        participation_data = {"general": {}, "by_school": {}}
        for index, point in enumerate(points):
            eval_key = f"evaluation_{index + 1}"
            general, by_school = EvaluationComparisonService._participation_for_point(
                point,
                alunos_filtro=alunos_filtro,
                municipio_id=(escopo_calculo or {}).get("municipio_id"),
            )
            participation_data["general"][eval_key] = general
            participation_data["by_school"][eval_key] = by_school

        return {
            "series_diferentes": series_diferentes,
            "nivel_granularidade": nivel_granularidade,
            "filtros_aplicados": filtros_aplicados,
            "evaluations": evaluations_data,
            "total_evaluations": len(points),
            "comparisons": comparisons,
            "total_comparisons": len(comparisons),
            "participation": participation_data,
            "media_geral": EvaluationComparisonService._media_geral(
                comparisons,
                [
                    EvaluationComparisonService._contexto_teste(point.ids, point.representative_test)
                    for point in points
                ],
            ),
        }

    @staticmethod
    def _escopo_resultado(class_ids: Optional[List[Any]], municipio_id: Any) -> Dict[str, Any]:
        """Recorte do ``ResultadoEscopo`` para uma avaliação; sem turmas = todas as aplicadas."""
        return {"class_ids": list(class_ids) if class_ids else None, "municipio_id": municipio_id}

    @staticmethod
    def _contexto_teste(test_ids: Any, test: Optional[Test]) -> Tuple[str, Optional[bool]]:
        """``(course_name, has_matematica)`` da avaliação (ou do grupo) pelo contexto canônico."""
        from app.services.contexto_avaliacao import resolve_contexto_avaliacao

        ids = test_ids if isinstance(test_ids, (list, tuple)) else [test_ids]
        ids = [_instrument_id(item) for item in ids]
        try:
            _course, has_matematica = resolve_contexto_avaliacao(ids)
        except Exception:
            has_matematica = None
        return EvaluationComparisonService._course_name_for_test(test), has_matematica

    @staticmethod
    def _media_geral(
        comparisons: List[Dict[str, Any]],
        contextos: List[Tuple[str, Optional[bool]]],
    ) -> Optional[Dict[str, Any]]:
        """Média GERAL entre todas as avaliações, a partir da proficiência de cada uma.

        ``contextos[i]`` é o ``(course_name, has_matematica)`` da avaliação de ordem ``i+1``.
        """
        from app.utils.school_equal_weight_means import media_entre_avaliacoes

        proficiencias: Dict[int, float] = {}
        for index, comparison in enumerate(comparisons or []):
            prof = (comparison.get("general_comparison") or {}).get("average_proficiency") or {}
            if prof.get("evaluation_1") is not None:
                proficiencias.setdefault(index, float(prof["evaluation_1"]))
            if prof.get("evaluation_2") is not None:
                proficiencias.setdefault(index + 1, float(prof["evaluation_2"]))
        pontos = [
            (proficiencias[index], contexto[0], contexto[1])
            for index, contexto in enumerate(contextos)
            if index in proficiencias
        ]
        return media_entre_avaliacoes(pontos)

    @staticmethod
    def _series_diferentes(grade_infos) -> bool:
        grade_ids = {
            str(info.get("grade_id"))
            for info in grade_infos
            if info and info.get("grade_id")
        }
        return len(grade_ids) > 1

    @staticmethod
    def _subjects_without_comparison(
        subjects_left: Dict[str, str],
        subjects_right: Dict[str, str],
        subject_comparison: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Disciplinas de um dos pontos que ficaram fora de `subject_comparison`."""
        compared = {
            str(item.get("subject_id"))
            for item in (subject_comparison or {}).values()
            if isinstance(item, dict) and item.get("subject_id") is not None
        }
        left_ids = {str(subject_id) for subject_id in subjects_left}
        right_ids = {str(subject_id) for subject_id in subjects_right}
        missing: List[Dict[str, Any]] = []
        seen = set()
        for subjects in (subjects_left, subjects_right):
            for subject_id, name in subjects.items():
                key = str(subject_id)
                if key in compared or key in seen:
                    continue
                seen.add(key)
                present_in = [
                    eval_key
                    for eval_key, ids in (("evaluation_1", left_ids), ("evaluation_2", right_ids))
                    if key in ids
                ]
                missing.append({"subject_id": key, "subject": name or key, "present_in": present_in})
        return missing

    @staticmethod
    def _point_subjects(point) -> Dict[str, str]:
        if point.is_group:
            subjects: Dict[str, str] = {}
            for info in point.tests_info or []:
                for subject in getattr(info, "subjects", None) or []:
                    subject_id = str(subject.get("id") or "")
                    name = subject.get("name") or subject_id
                    if subject_id and subject_id not in subjects:
                        subjects[subject_id] = name
            return subjects
        return EvaluationComparisonService._extract_subjects_from_test(point.representative_test)

    @staticmethod
    def _point_subject_rows(point, subject_id: str) -> List[Dict[str, Any]]:
        if not point.is_group:
            return EvaluationComparisonService._get_subject_results_for_comparison(
                point.representative_test.id,
                subject_id,
                point.results,
            )
        rows = []
        for result in point.results:
            stored = getattr(result, "subject_results", None) or {}
            data = stored.get(subject_id) or stored.get(str(subject_id))
            if not isinstance(data, dict):
                continue
            rows.append({
                "student_id": result.student_id,
                "grade": data.get("grade", 0),
                "proficiency": data.get("proficiency", 0),
                "classification": data.get("classification"),
                "score_percentage": data.get("score_percentage", 0),
                "class_id_snapshot": result.class_id_snapshot,
                "school_id_snapshot": result.school_id_snapshot,
                "grade_id_snapshot": result.grade_id_snapshot,
            })
        return rows

    @staticmethod
    def _compare_point_subjects(left, right, aggregation_level: str, hierarchical_mean_from_subject_rows) -> Dict[str, Any]:
        subjects_left = EvaluationComparisonService._point_subjects(left)
        subjects_right = EvaluationComparisonService._point_subjects(right)
        common = set(subjects_left).intersection(subjects_right)
        if not common:
            return {}
        course_left = EvaluationComparisonService._course_name_for_test(left.representative_test)
        course_right = EvaluationComparisonService._course_name_for_test(right.representative_test)
        subject_comparison: Dict[str, Any] = {}
        for subject_id in common:
            subject_name = subjects_left.get(subject_id) or subjects_right.get(subject_id) or subject_id
            rows_left = EvaluationComparisonService._point_subject_rows(left, subject_id)
            rows_right = EvaluationComparisonService._point_subject_rows(right, subject_id)
            if not rows_left or not rows_right:
                continue
            avg_grade_1, avg_prof_1, _ = hierarchical_mean_from_subject_rows(
                rows_left,
                aggregation_level,
                course_name=course_left,
                subject_name=subject_name or "GERAL",
            )
            avg_grade_2, avg_prof_2, _ = hierarchical_mean_from_subject_rows(
                rows_right,
                aggregation_level,
                course_name=course_right,
                subject_name=subjects_right.get(subject_id) or subject_name or "GERAL",
            )
            dist_1: Dict[str, int] = {}
            for row in rows_left:
                classification = row.get("classification") or "Não definido"
                dist_1[classification] = dist_1.get(classification, 0) + 1
            dist_2: Dict[str, int] = {}
            for row in rows_right:
                classification = row.get("classification") or "Não definido"
                dist_2[classification] = dist_2.get(classification, 0) + 1
            subject_comparison[subject_name] = {
                "subject_id": subject_id,
                "average_grade": {
                    "evaluation_1": round(avg_grade_1, 2),
                    "evaluation_2": round(avg_grade_2, 2),
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(avg_grade_1, avg_grade_2),
                },
                "average_proficiency": {
                    "evaluation_1": round(avg_prof_1, 2),
                    "evaluation_2": round(avg_prof_2, 2),
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(avg_prof_1, avg_prof_2),
                },
                "total_students": {
                    "evaluation_1": len(rows_left),
                    "evaluation_2": len(rows_right),
                },
                "classification_distribution": {
                    "evaluation_1": dist_1,
                    "evaluation_2": dist_2,
                },
            }
        return subject_comparison

    @staticmethod
    def _notas_do_ponto(test_id, class_ids, results, alunos_filtro, parear):
        """Mantém a nota antiga quando o recorte não foi pedido."""
        from app.services.alunos_resultado_filtro import filtro_restringe
        from app.services.resultado_universo import resultados_para_notas

        if not parear and not filtro_restringe(alunos_filtro):
            return results
        from app.models.classTest import ClassTest
        from app.models.student import Student

        turmas = list(class_ids or [])
        if not turmas:
            turmas = [
                item.class_id
                for item in ClassTest.query.filter_by(test_id=str(test_id)).all()
                if item.class_id
            ]
        students = (
            Student.query.filter(Student.class_id.in_(turmas)).all() if turmas else []
        )
        return resultados_para_notas(
            [test_id], students, results, alunos_filtro, parear=bool(parear)
        )

    def _participation_for_point(
        point,
        alunos_filtro: str = "todos",
        municipio_id: Any = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        class_ids = point.class_ids if point.class_ids is not None else []
        if not point.is_group:
            general = EvaluationComparisonService._get_general_participation(
                point.ids[0],
                class_ids=class_ids,
                alunos_filtro=alunos_filtro,
                municipio_id=municipio_id,
            )
            by_school = EvaluationComparisonService._get_participation_by_school(
                point.ids[0],
                class_ids=class_ids,
                alunos_filtro=alunos_filtro,
                municipio_id=municipio_id,
            )
            return general, by_school
        from app.models.student import Student

        censo_grupo = EvaluationComparisonService._censo_participacao(
            point.ids,
            class_ids,
            alunos_filtro,
            municipio_id,
            grupo=True,
        )
        if censo_grupo is not None:
            campos, by_school = censo_grupo
            return {
                "total_students": campos["total_alunos"],
                "participating_students": campos["alunos_participantes"],
                "participation_rate": campos["percentual_comparecimento"],
            }, by_school
        total = Student.query.filter(Student.class_id.in_(class_ids)).count() if class_ids else 0
        participating = len(point.results or [])
        rate = round((participating / total * 100), 2) if total else 0.0
        return {
            "total_students": total,
            "participating_students": participating,
            "participation_rate": rate,
        }, {}
    
    @staticmethod
    def _course_name_for_test(test: Optional[Test]) -> str:
        """Nome do curso (EducationStage) para calculate_grade / média hierárquica."""
        if not test or not getattr(test, "course", None):
            return "Anos Iniciais"
        try:
            from app.models.educationStage import EducationStage

            course_obj = EducationStage.query.get(test.course)
            if course_obj and course_obj.name:
                return course_obj.name
        except Exception:
            pass
        return "Anos Iniciais"

    @staticmethod
    def _get_general_comparison(
        results_1: List[EvaluationResult],
        results_2: List[EvaluationResult],
        test_1: Optional[Test] = None,
        test_2: Optional[Test] = None,
        aggregation_level: str = "municipio",
        *,
        escopos: Optional[Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]] = None,
        alunos_filtro: str = "todos",
    ) -> Dict[str, Any]:
        """Calcula comparação geral com agregação hierárquica (mesma regra de /avaliacoes).

        ``escopos``: recorte de cada avaliação para o ``ResultadoEscopo``
        (``class_ids``, ``municipio_id``). ``None`` na posição mantém o valor
        da agregação local (ex.: ponto mesclado de grupo).
        """
        try:
            from app.utils.school_equal_weight_means import (
                hierarchical_mean_grade_and_proficiency,
            )

            course_1 = EvaluationComparisonService._course_name_for_test(test_1)
            course_2 = EvaluationComparisonService._course_name_for_test(test_2)

            if results_1:
                avg_grade_1, avg_proficiency_1 = hierarchical_mean_grade_and_proficiency(
                    results_1,
                    aggregation_level,
                    course_name=course_1,
                )
            else:
                avg_grade_1, avg_proficiency_1 = 0.0, 0.0

            if results_2:
                avg_grade_2, avg_proficiency_2 = hierarchical_mean_grade_and_proficiency(
                    results_2,
                    aggregation_level,
                    course_name=course_2,
                )
            else:
                avg_grade_2, avg_proficiency_2 = 0.0, 0.0

            # Sombra / cutover ResultadoEscopo no comparativo GERAL.
            try:
                from app.services.resultado_escopo import indicadores_do_escopo, use_resultado_escopo

                escopo_1, escopo_2 = escopos or (None, None)
                for idx, (tid, mg, mp, escopo_teste) in enumerate(
                    (
                        (getattr(test_1, "id", None), avg_grade_1, avg_proficiency_1, escopo_1),
                        (getattr(test_2, "id", None), avg_grade_2, avg_proficiency_2, escopo_2),
                    )
                ):
                    if not tid or escopo_teste is None:
                        continue
                    payload = indicadores_do_escopo(
                        [tid],
                        escopo={**escopo_teste, "nivel": aggregation_level},
                        alunos=alunos_filtro or "todos",
                        modalidade="online",
                        target_level=aggregation_level,
                        label=f"comparativo_geral_{idx+1}",
                        legado={"nota": mg, "proficiencia_media": mp},
                    )
                    if payload is not None and (use_resultado_escopo() or True):
                        if idx == 0:
                            avg_grade_1 = float(payload.indicadores.nota or avg_grade_1)
                            avg_proficiency_1 = float(
                                payload.indicadores.proficiencia_media or avg_proficiency_1
                            )
                        else:
                            avg_grade_2 = float(payload.indicadores.nota or avg_grade_2)
                            avg_proficiency_2 = float(
                                payload.indicadores.proficiencia_media or avg_proficiency_2
                            )
            except Exception:
                pass
            
            # Distribuição de classificação avaliação 1
            classification_dist_1 = {}
            for result in results_1:
                classification = result.classification or "Não definido"
                classification_dist_1[classification] = classification_dist_1.get(classification, 0) + 1
            
            # Distribuição de classificação avaliação 2
            classification_dist_2 = {}
            for result in results_2:
                classification = result.classification or "Não definido"
                classification_dist_2[classification] = classification_dist_2.get(classification, 0) + 1
            
            return {
                "average_grade": {
                    "evaluation_1": round(avg_grade_1, 2),
                    "evaluation_2": round(avg_grade_2, 2),
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(avg_grade_1, avg_grade_2)
                },
                "average_proficiency": {
                    "evaluation_1": round(avg_proficiency_1, 2),
                    "evaluation_2": round(avg_proficiency_2, 2),
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(avg_proficiency_1, avg_proficiency_2)
                },
                "total_students": {
                    "evaluation_1": len(results_1),
                    "evaluation_2": len(results_2)
                },
                "classification_distribution": {
                    "evaluation_1": classification_dist_1,
                    "evaluation_2": classification_dist_2
                }
            }
        except Exception as e:
            logging.error(f"Erro ao calcular comparação geral: {str(e)}")
            return {}
    
    @staticmethod
    def _get_subject_comparison(
        test_1: Test,
        test_2: Test,
        results_1: List[EvaluationResult],
        results_2: List[EvaluationResult],
        aggregation_level: str = "municipio",
    ) -> Dict[str, Any]:
        """Calcula comparação por disciplina com agregação hierárquica."""
        try:
            from app.utils.school_equal_weight_means import hierarchical_mean_from_subject_rows

            subject_comparison = {}
            
            # Extrair disciplinas de ambas avaliações
            subjects_1 = EvaluationComparisonService._extract_subjects_from_test(test_1)
            subjects_2 = EvaluationComparisonService._extract_subjects_from_test(test_2)
            
            logging.info(f"Disciplinas teste 1 ({test_1.id}): {subjects_1}")
            logging.info(f"Disciplinas teste 2 ({test_2.id}): {subjects_2}")
            
            # Criar set de IDs de disciplinas comuns
            subject_ids_1 = set(subjects_1.keys())
            subject_ids_2 = set(subjects_2.keys())
            common_subjects = subject_ids_1.intersection(subject_ids_2)
            
            logging.info(f"Disciplinas comuns: {common_subjects}")
            
            if not common_subjects:
                logging.warning(f"Nenhuma disciplina comum encontrada entre os testes. Disciplinas teste 1: {list(subject_ids_1)}, Disciplinas teste 2: {list(subject_ids_2)}")
                return {}

            course_1 = EvaluationComparisonService._course_name_for_test(test_1)
            course_2 = EvaluationComparisonService._course_name_for_test(test_2)
            
            for subject_id in common_subjects:
                subject_name_1 = subjects_1[subject_id]
                subject_name_2 = subjects_2[subject_id]
                
                # Usar o nome da primeira avaliação como referência
                subject_name = subject_name_1
                
                # Buscar questões de cada disciplina em cada teste
                questions_1 = EvaluationComparisonService._get_questions_by_subject(test_1.id, subject_id)
                questions_2 = EvaluationComparisonService._get_questions_by_subject(test_2.id, subject_id)
                
                if not questions_1 or not questions_2:
                    continue
                
                # Buscar resultados específicos desta disciplina para cada avaliação
                subject_results_1 = EvaluationComparisonService._get_subject_results_for_comparison(
                    test_1.id, subject_id, results_1
                )
                subject_results_2 = EvaluationComparisonService._get_subject_results_for_comparison(
                    test_2.id, subject_id, results_2
                )
                
                if not subject_results_1 or not subject_results_2:
                    continue
                
                avg_grade_1, avg_proficiency_1, _ = hierarchical_mean_from_subject_rows(
                    subject_results_1,
                    aggregation_level,
                    course_name=course_1,
                    subject_name=subject_name or "GERAL",
                )
                avg_grade_2, avg_proficiency_2, _ = hierarchical_mean_from_subject_rows(
                    subject_results_2,
                    aggregation_level,
                    course_name=course_2,
                    subject_name=subject_name_2 or subject_name or "GERAL",
                )
                
                # Distribuição de classificação por disciplina
                classification_dist_1 = {}
                for result in subject_results_1:
                    classification = result['classification'] or "Não definido"
                    classification_dist_1[classification] = classification_dist_1.get(classification, 0) + 1
                
                classification_dist_2 = {}
                for result in subject_results_2:
                    classification = result['classification'] or "Não definido"
                    classification_dist_2[classification] = classification_dist_2.get(classification, 0) + 1
                
                subject_comparison[subject_name] = {
                    "subject_id": subject_id,
                    "average_grade": {
                        "evaluation_1": round(avg_grade_1, 2),
                        "evaluation_2": round(avg_grade_2, 2),
                        "evolution": EvaluationComparisonService._calculate_evolution_percentage(avg_grade_1, avg_grade_2)
                    },
                    "average_proficiency": {
                        "evaluation_1": round(avg_proficiency_1, 2),
                        "evaluation_2": round(avg_proficiency_2, 2),
                        "evolution": EvaluationComparisonService._calculate_evolution_percentage(avg_proficiency_1, avg_proficiency_2)
                    },
                    "total_students": {
                        "evaluation_1": len(subject_results_1),
                        "evaluation_2": len(subject_results_2)
                    },
                    "classification_distribution": {
                        "evaluation_1": classification_dist_1,
                        "evaluation_2": classification_dist_2
                    }
                }
            
            return subject_comparison
            
        except Exception as e:
            logging.error(f"Erro ao calcular comparação por disciplina: {str(e)}")
            return {}
    
    @staticmethod
    def _get_skills_comparison(test_1: Test, test_2: Test, results_1: List[EvaluationResult], results_2: List[EvaluationResult]) -> Dict[str, Any]:
        """Calcula comparação por habilidade (skill) dentro de cada disciplina"""
        try:
            skills_comparison = {}
            
            # Extrair disciplinas de ambas avaliações
            subjects_1 = EvaluationComparisonService._extract_subjects_from_test(test_1)
            subjects_2 = EvaluationComparisonService._extract_subjects_from_test(test_2)
            
            logging.info(f"Buscando skills - Disciplinas teste 1: {subjects_1}")
            logging.info(f"Buscando skills - Disciplinas teste 2: {subjects_2}")
            
            # Criar set de IDs de disciplinas comuns
            subject_ids_1 = set(subjects_1.keys())
            subject_ids_2 = set(subjects_2.keys())
            common_subjects = subject_ids_1.intersection(subject_ids_2)
            
            logging.info(f"Disciplinas comuns para skills: {common_subjects}")
            
            if not common_subjects:
                logging.warning(f"Nenhuma disciplina comum encontrada para skills. Disciplinas teste 1: {list(subject_ids_1)}, Disciplinas teste 2: {list(subject_ids_2)}")
                return {}
            
            for subject_id in common_subjects:
                subject_name = subjects_1[subject_id]
                
                # Buscar habilidades de ambas avaliações para esta disciplina
                skills_1 = EvaluationComparisonService._get_skills_by_subject_and_test(test_1.id, subject_id)
                skills_2 = EvaluationComparisonService._get_skills_by_subject_and_test(test_2.id, subject_id)
                
                logging.info(f"Skills disciplina {subject_name} ({subject_id}) - Teste 1: {skills_1}")
                logging.info(f"Skills disciplina {subject_name} ({subject_id}) - Teste 2: {skills_2}")
                
                # Encontrar habilidades comuns
                skill_codes_1 = set(skills_1.keys())
                skill_codes_2 = set(skills_2.keys())
                common_skills = skill_codes_1.intersection(skill_codes_2)
                
                logging.info(f"Skills comuns para {subject_name}: {common_skills}")
                
                subject_skills_comparison = {}
                
                for skill_code in common_skills:
                    # Obter informações da skill dos dicionários já processados
                    skill_info_1 = skills_1.get(skill_code, {})
                    skill_info_2 = skills_2.get(skill_code, {})
                    
                    # Usar informações preferencialmente do primeiro teste, com fallback
                    if isinstance(skill_info_1, dict):
                        actual_code = skill_info_1.get('code', skill_code.strip('{}'))
                        skill_description = skill_info_1.get('description', f"Skill {actual_code}")
                    elif isinstance(skill_info_2, dict):
                        actual_code = skill_info_2.get('code', skill_code.strip('{}'))
                        skill_description = skill_info_2.get('description', f"Skill {actual_code}")
                    else:
                        actual_code = skill_code.strip('{}')
                        skill_description = f"Skill {actual_code}"
                    
                    # Calcular acertos por habilidade
                    skill_results_1 = EvaluationComparisonService._get_skill_results_for_comparison(
                        test_1.id, subject_id, skill_code
                    )
                    skill_results_2 = EvaluationComparisonService._get_skill_results_for_comparison(
                        test_2.id, subject_id, skill_code
                    )
                    
                    logging.info(f"Resultados skill {skill_code} - Teste 1: {skill_results_1}, Teste 2: {skill_results_2}")
                    
                    if not skill_results_1 or not skill_results_2:
                        logging.info(f"Pulando skill {skill_code} - faltam resultados: teste1={skill_results_1}, teste2={skill_results_2}")
                        continue
                    
                    # Calcular percentuais de acerto
                    percentage_1 = skill_results_1['percentage']
                    percentage_2 = skill_results_2['percentage']
                    
                    subject_skills_comparison[skill_code] = {
                        "code": actual_code,  # Retornar o código real da skill
                        "description": skill_description,
                        "evaluation_1": {
                            "correct_answers": skill_results_1['correct_answers'],
                            "total_questions": skill_results_1['total_questions'],
                            "percentage": round(percentage_1, 2)
                        },
                        "evaluation_2": {
                            "correct_answers": skill_results_2['correct_answers'],
                            "total_questions": skill_results_2['total_questions'],
                            "percentage": round(percentage_2, 2)
                        },
                        "evolution": EvaluationComparisonService._calculate_evolution_percentage(percentage_1, percentage_2)
                    }
                
                if subject_skills_comparison:
                    skills_comparison[subject_name] = subject_skills_comparison
            
            return skills_comparison
            
        except Exception as e:
            logging.error(f"Erro ao calcular comparação por habilidade: {str(e)}")
            return {}
    
    @staticmethod
    def _extract_subjects_from_test(test: Test) -> Dict[str, str]:
        """Extrai disciplinas de um teste"""
        subjects = {}
        
        logging.info(f"Extraindo disciplinas do teste {test.id}: subjects_info = {test.subjects_info}")
        
        # Primeiro, tentar extrair de subjects_info
        if test.subjects_info and isinstance(test.subjects_info, list):
            for subject_info in test.subjects_info:
                if isinstance(subject_info, dict) and 'id' in subject_info:
                    subject_id = subject_info['id']
                    subject_name = subject_info.get('name', f'Disciplina {subject_id}')
                    
                    # Buscar nome na tabela Subject se não tiver no subjects_info
                    if not subject_info.get('name'):
                        subject_obj = Subject.query.get(subject_id)
                        if subject_obj:
                            subject_name = subject_obj.name
                    
                    subjects[subject_id] = subject_name
                    logging.info(f"Disciplina encontrada em subjects_info: {subject_id} -> {subject_name}")
        
        # Se não encontrou disciplinas em subjects_info, tentar extrair das questões
        if not subjects:
            logging.info(f"Nenhuma disciplina encontrada em subjects_info, buscando nas questões do teste {test.id}")
            
            # Buscar questões do teste
            test_question_ids = [tq.question_id for tq in TestQuestion.query.filter_by(test_id=_instrument_id(test)).all()]
            if test_question_ids:
                questions = Question.query.filter(Question.id.in_(test_question_ids)).all()
                
                for question in questions:
                    if question.subject_id:
                        if question.subject_id not in subjects:
                            # Buscar nome da disciplina
                            subject_obj = Subject.query.get(question.subject_id)
                            subject_name = subject_obj.name if subject_obj else f"Disciplina {question.subject_id}"
                            subjects[question.subject_id] = subject_name
                            logging.info(f"Disciplina encontrada nas questões: {question.subject_id} -> {subject_name}")
        
        logging.info(f"Total de disciplinas extraídas do teste {test.id}: {len(subjects)} - {subjects}")
        return subjects
    
    @staticmethod
    def _get_questions_by_subject(test_id: str, subject_id: str) -> List[Question]:
        """Busca questões de um teste por disciplina"""
        test_question_ids = [
            tq.question_id
            for tq in TestQuestion.query.filter_by(test_id=_instrument_id(test_id)).order_by(TestQuestion.order).all()
        ]
        
        if not test_question_ids:
            return []
        
        questions = Question.query.filter(
            Question.id.in_(test_question_ids),
            Question.subject_id == subject_id
        ).all()
        
        return questions
    
    @staticmethod
    def _get_subject_results_for_comparison(test_id: str, subject_id: str, results: List[EvaluationResult]) -> List[Dict[str, Any]]:
        """Busca resultados específicos de uma disciplina"""
        try:
            # Buscar questões da disciplina
            questions = EvaluationComparisonService._get_questions_by_subject(test_id, subject_id)
            question_ids = [q.id for q in questions]
            
            logging.info(f"_get_subject_results_for_comparison - test_id: {test_id}, subject_id: {subject_id}")
            logging.info(f"Questões encontradas: {len(questions)}, question_ids: {question_ids}")
            
            if not question_ids:
                logging.warning(f"Nenhuma questão encontrada para disciplina {subject_id} no teste {test_id}")
                return []
            
            # Buscar resultados dos alunos que responderam questões desta disciplina
            student_ids = [r.student_id for r in results]
            result_by_student = {r.student_id: r for r in results}
            
            # Agregar resultados por aluno para esta disciplina
            subject_results = []
            
            for student_id in student_ids:
                # Buscar respostas do aluno para questões desta disciplina
                student_answers = StudentAnswer.query.filter(
                    StudentAnswer.test_id == test_id,
                    StudentAnswer.student_id == student_id,
                    StudentAnswer.question_id.in_(question_ids)
                ).all()
                
                if not student_answers:
                    continue
                
                # Calcular acertos para esta disciplina
                correct_answers = 0
                for answer in student_answers:
                    question = next((q for q in questions if q.id == answer.question_id), None)
                    if question:
                        # Verificar se é questão de múltipla escolha (com diferentes variações)
                        from app.services.evaluation_result_service import EvaluationResultService
                        if EvaluationResultService.is_multiple_choice_question(question.question_type):
                            is_correct = EvaluationResultService.check_multiple_choice_answer(
                                answer.answer, question.correct_answer, question.alternatives
                            )
                            if is_correct:
                                correct_answers += 1
                        elif question.correct_answer:
                            if str(answer.answer).strip().lower() == str(question.correct_answer).strip().lower():
                                correct_answers += 1
                
                # Usar o serviço de cálculo para manter consistência
                total_questions = len(student_answers)
                if total_questions > 0:
                    # Buscar curso do teste
                    test = Test.query.get(test_id)
                    course_name = EvaluationComparisonService._course_name_for_test(test)
                    
                    # Buscar nome da disciplina
                    subject_obj = Subject.query.get(subject_id)
                    subject_name = subject_obj.name if subject_obj else "Outras"
                    
                    # Calcular usando EvaluationCalculator
                    result = EvaluationCalculator.calculate_complete_evaluation(
                        correct_answers=correct_answers,
                        total_questions=total_questions,
                        course_name=course_name,
                        subject_name=subject_name
                    )

                    er = result_by_student.get(student_id)
                    subject_results.append({
                        'student_id': student_id,
                        'grade': result['grade'],
                        'proficiency': result['proficiency'],
                        'classification': result['classification'],
                        'correct_answers': correct_answers,
                        'total_questions': total_questions,
                        'class_id_snapshot': getattr(er, 'class_id_snapshot', None) if er else None,
                        'school_id_snapshot': getattr(er, 'school_id_snapshot', None) if er else None,
                        'grade_id_snapshot': getattr(er, 'grade_id_snapshot', None) if er else None,
                    })
            
            return subject_results
            
        except Exception as e:
            logging.error(f"Erro ao buscar resultados da disciplina {subject_id}: {str(e)}")
            return []
    
    @staticmethod
    def _get_skills_by_subject_and_test(
        test_id: str, subject_id: str, cache: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Dict[str, str]]:
        """Busca habilidades de um teste por disciplina (usa cache se fornecido)."""
        key = (str(test_id), str(subject_id))
        if cache and cache.get("skills_by_test_subject") is not None and key in cache["skills_by_test_subject"]:
            return cache["skills_by_test_subject"][key]
        skills = {}
        questions = (cache.get("questions") or {}).get(key) if cache else None
        if questions is None:
            questions = EvaluationComparisonService._get_questions_by_subject(test_id, subject_id)
        
        for question in questions:
            if question.skill:
                # O campo skill pode conter múltiplas skills separadas por vírgula
                question_skills = [s.strip() for s in question.skill.split(',') if s.strip()]
                
                for skill_code in question_skills:
                    if skill_code not in skills:
                        # Limpar o código da skill (remover chaves se existirem)
                        skill_code_clean = skill_code.strip('{}')
                        
                        # Buscar skill por ID primeiro (UUID), depois por código
                        skill_obj = None
                        try:
                            import uuid
                            skill_uuid = uuid.UUID(skill_code_clean)
                            skill_obj = Skill.query.filter_by(id=str(skill_uuid)).first()
                        except (ValueError, AttributeError):
                            pass
                        
                        # Se não encontrou por ID, tentar por código
                        if not skill_obj:
                            skill_obj = Skill.query.filter_by(code=skill_code_clean).first()
                        
                        # Se ainda não encontrou, tentar com o código original
                        if not skill_obj:
                            skill_obj = Skill.query.filter_by(code=skill_code).first()
                        
                        # Determinar descrição e código real
                        if skill_obj:
                            skills[skill_code] = {
                                'code': skill_obj.code,
                                'description': skill_obj.description
                            }
                        else:
                            skills[skill_code] = {
                                'code': skill_code_clean,
                                'description': f"Skill {skill_code_clean}"
                            }
        if cache is not None:
            cache.setdefault("skills_by_test_subject", {})[key] = skills
        return skills
    
    @staticmethod
    def _get_skill_results_for_comparison(test_id: str, subject_id: str, skill_code: str) -> Optional[Dict[str, Any]]:
        """Busca resultados de uma habilidade específica"""
        try:
            logging.info(f"_get_skill_results_for_comparison - test_id: {test_id}, subject_id: {subject_id}, skill_code: {skill_code}")
            
            # Buscar questões que têm esta habilidade
            questions = EvaluationComparisonService._get_questions_by_subject(test_id, subject_id)
            skill_questions = []
            
            logging.info(f"Total de questões da disciplina: {len(questions)}")
            
            for question in questions:
                if question.skill:
                    question_skills = [s.strip() for s in question.skill.split(',') if s.strip()]
                    logging.info(f"Questão {question.id} tem skills: {question_skills}")
                    if skill_code in question_skills:
                        skill_questions.append(question)
                        logging.info(f"Questão {question.id} adicionada para skill {skill_code}")
            
            logging.info(f"Questões encontradas para skill {skill_code}: {len(skill_questions)}")
            
            if not skill_questions:
                logging.warning(f"Nenhuma questão encontrada para skill {skill_code} na disciplina {subject_id}")
                return None
            
            question_ids = [q.id for q in skill_questions]
            
            # Buscar todas as respostas para essas questões
            all_answers = StudentAnswer.query.filter(
                StudentAnswer.test_id == test_id,
                StudentAnswer.question_id.in_(question_ids)
            ).all()
            
            logging.info(f"Respostas encontradas para skill {skill_code}: {len(all_answers)}")
            
            if not all_answers:
                logging.warning(f"Nenhuma resposta encontrada para skill {skill_code}")
                return None
            
            # Calcular acertos
            correct_answers = 0
            total_answers = len(all_answers)
            
            for answer in all_answers:
                question = next((q for q in skill_questions if q.id == answer.question_id), None)
                if question:
                    # Verificar se é questão de múltipla escolha (com diferentes variações)
                    from app.services.evaluation_result_service import EvaluationResultService
                    if EvaluationResultService.is_multiple_choice_question(question.question_type):
                        is_correct = EvaluationResultService.check_multiple_choice_answer(
                            answer.answer, question.correct_answer, question.alternatives
                        )
                        if is_correct:
                            correct_answers += 1
                    elif question.correct_answer:
                        if str(answer.answer).strip().lower() == str(question.correct_answer).strip().lower():
                            correct_answers += 1
            
            percentage = (correct_answers / total_answers * 100) if total_answers > 0 else 0
            
            result = {
                'correct_answers': correct_answers,
                'total_questions': total_answers,
                'percentage': percentage
            }
            
            logging.info(f"Resultado final para skill {skill_code}: {result}")
            return result
            
        except Exception as e:
            logging.error(f"Erro ao buscar resultados da habilidade {skill_code}: {str(e)}")
            return None
    
    @staticmethod
    def _resolve_test_grade_info(test: Test) -> Dict[str, Any]:
        """Série(s) e turma(s) em que a avaliação foi aplicada (ClassTest → Class)."""
        from app.models.classTest import ClassTest
        from app.models.studentClass import Class
        from app.models.grades import Grade

        grade_id_by_str: Dict[str, str] = {}
        classes_list: List[Dict[str, str]] = []
        from app.services.application_cycle_service import (
            _pinned_report_cycle,
            _request_cycle_args,
            cycle_filter_from_request,
            pinned_report_cycle,
        )

        instrument_id = str(getattr(test, "instrument_id", None) or test.id)
        application_id = getattr(test, "application_id", None)
        request_application, request_year = _request_cycle_args()
        query = ClassTest.query.filter_by(test_id=instrument_id)
        if (
            application_id
            or request_application
            or request_year is not None
            or _pinned_report_cycle([instrument_id]) is not None
        ):
            with pinned_report_cycle(instrument_id, application_id):
                class_tests = cycle_filter_from_request(query, ClassTest, [instrument_id]).all()
        else:
            class_tests = query.all()
        class_ids = [ct.class_id for ct in class_tests if ct.class_id]
        if class_ids:
            for class_obj in Class.query.filter(Class.id.in_(class_ids)).all():
                classes_list.append(
                    {
                        "id": str(class_obj.id),
                        "name": class_obj.name or f"Turma {class_obj.id}",
                    }
                )
                if not class_obj.grade_id:
                    continue
                gid = str(class_obj.grade_id)
                if gid in grade_id_by_str:
                    continue
                grade_obj = Grade.query.get(class_obj.grade_id)
                grade_id_by_str[gid] = grade_obj.name if grade_obj and grade_obj.name else gid

        classes_list.sort(key=lambda item: (item.get("name") or "").lower())
        EvaluationComparisonService._anexar_professores(classes_list)

        grade_names = sorted({name for name in grade_id_by_str.values() if name})
        grade_ids = sorted(grade_id_by_str.keys())

        grade_id = None
        grade_name = None
        if getattr(test, "grade_id", None):
            grade_id = str(test.grade_id)
            if getattr(test, "grade", None) and test.grade.name:
                grade_name = test.grade.name
            else:
                grade_obj = Grade.query.get(test.grade_id)
                grade_name = grade_obj.name if grade_obj and grade_obj.name else None

        if grade_ids:
            if grade_id and grade_id in grade_ids and grade_name:
                pass
            elif grade_id and grade_id in grade_ids:
                grade_name = grade_id_by_str.get(grade_id) or grade_name
            else:
                grade_id = grade_ids[0]
                grade_name = grade_id_by_str.get(grade_id) or grade_name
        elif grade_id and not grade_name:
            grade_obj = Grade.query.get(test.grade_id)
            grade_name = grade_obj.name if grade_obj and grade_obj.name else None

        if grade_names and not grade_name:
            grade_name = grade_names[0]
        if grade_id and grade_name and grade_name not in grade_names:
            grade_names = sorted(set(grade_names) | {grade_name})

        return {
            "grade_id": grade_id,
            "grade_name": grade_name,
            "grade_names": grade_names,
            "classes": classes_list,
        }

    @staticmethod
    def _anexar_professores(classes_list: List[Dict[str, Any]]) -> None:
        """Preenche ``professores`` em cada turma de ``classes``."""
        from app.services.professores_turma import professores_por_turma

        por_turma = professores_por_turma(item.get("id") for item in classes_list)
        for item in classes_list:
            item["professores"] = por_turma.get(str(item.get("id")), [])

    @staticmethod
    def _build_test_evaluation_entry(
        test: Test,
        order: int,
        application_date,
        grade_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        info = grade_info or EvaluationComparisonService._resolve_test_grade_info(test)
        return {
            "order": order,
            "id": test.id,
            "title": test.title,
            "created_at": test.created_at.isoformat() if test.created_at else None,
            "application_date": application_date.isoformat() if application_date else None,
            **info,
        }

    @staticmethod
    def _build_test_evaluation_ref(
        test: Test,
        order: int,
        grade_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        info = grade_info or EvaluationComparisonService._resolve_test_grade_info(test)
        return {
            "id": test.id,
            "title": test.title,
            "order": order,
            **info,
        }

    @staticmethod
    def _calculate_evolution_percentage(old_value: float, new_value: float) -> Dict[str, Any]:
        """Calcula percentual de evolução entre dois valores"""
        try:
            if old_value == 0:
                return {
                    "value": new_value,
                    "percentage": 100.0 if new_value > 0 else 0.0,
                    "direction": "increase" if new_value > 0 else "stable"
                }
            
            difference = new_value - old_value
            percentage = (difference / abs(old_value)) * 100
            
            direction = "increase"
            if difference < 0:
                direction = "decrease"
            elif difference == 0:
                direction = "stable"
            
            return {
                "value": round(difference, 2),
                "percentage": round(percentage, 2),
                "direction": direction
            }
            
        except Exception as e:
            logging.error(f"Erro ao calcular evolução: {str(e)}")
            return {
                "value": 0.0,
                "percentage": 0.0,
                "direction": "stable"
            }
    
    @staticmethod
    def compare_student_evaluations_multiple(student_id: str, test_ids: List[str]) -> Optional[Dict[str, Any]]:
        """
        Compara múltiplas avaliações de um aluno específico, mostrando evolução sequencial
        
        Args:
            student_id: ID do aluno (pode ser user_id ou student_id)
            test_ids: Lista de IDs das avaliações (mínimo 2)
            
        Returns:
            Dicionário com comparação completa do aluno ou None se erro
        """
        try:
            from app.models.student import Student
            from app.models.classTest import ClassTest
            
            if len(test_ids) < 2:
                logging.error(f"Mínimo de 2 avaliações necessário. Recebido: {len(test_ids)}")
                return None
            
            # Resolver student_id - tentar como user_id primeiro, depois como student_id
            student_obj = Student.query.filter_by(user_id=student_id).first()
            if not student_obj:
                # Fallback: assumir que é um student_id direto
                student_obj = Student.query.get(student_id)
            
            if not student_obj:
                logging.error(f"Aluno não encontrado: {student_id}")
                return None
            
            actual_student_id = student_obj.id
            logging.info(f"Aluno encontrado - user_id: {student_id}, student_id: {actual_student_id}")
            
            # Buscar todas as avaliações. O id recebido pode ser a prova ou o ciclo.
            from app.services.application_cycle_service import cycle_filter_from_request, pinned_report_cycle
            from app.services.evolution_points_service import resolve_comparison_tests

            instruments, missing_ids, resolved = resolve_comparison_tests(test_ids)
            if missing_ids:
                logging.error(f"Avaliações não encontradas: {missing_ids}")
                return None
            instruments_by_id = {str(item.id): item for item in instruments}
            tests = []
            for raw_id in test_ids:
                instrument_id, application_id = resolved[str(raw_id)]
                tests.append(_ComparisonPoint(instruments_by_id[instrument_id], raw_id, application_id))

            # Verificar se todas as avaliações foram aplicadas à classe no ciclo do ponto
            class_tests_by_test = {}
            not_applied_tests = []
            for test in tests:
                with pinned_report_cycle(test.instrument_id, test.application_id):
                    rows = cycle_filter_from_request(
                        ClassTest.query.filter(
                            ClassTest.class_id == student_obj.class_id,
                            ClassTest.test_id == test.instrument_id,
                        ),
                        ClassTest,
                        [test.instrument_id],
                    ).all()
                if not rows:
                    not_applied_tests.append(test.id)
                class_tests_by_test[test.id] = rows
            if not_applied_tests:
                logging.error(f"Avaliações não aplicadas à classe do aluno: {not_applied_tests}")
                return None
            
            # Buscar datas de aplicação (uma query; agrupar por test_id e pegar menor application)
            tests_with_dates = []
            for test in tests:
                application_date = None
                for ct in class_tests_by_test.get(test.id) or []:
                    if ct.application:
                        try:
                            parsed_date = _as_naive_utc(dateutil.parser.parse(ct.application))
                            if application_date is None or parsed_date < application_date:
                                application_date = parsed_date
                        except Exception as e:
                            logging.warning(f"Erro ao parsear data de aplicação para teste {test.id}: {e}")
                if application_date is None:
                    application_date = _as_naive_utc(test.created_at) if test.created_at else datetime.min
                tests_with_dates.append({'test': test, 'application_date': application_date})
            tests_with_dates.sort(key=lambda x: _as_naive_utc(x['application_date']))
            ordered_tests = [item['test'] for item in tests_with_dates]
            
            # Resultado do aluno em cada ponto, restrito ao ciclo desse ponto
            all_results = {}
            for test in ordered_tests:
                with pinned_report_cycle(test.instrument_id, test.application_id):
                    result = cycle_filter_from_request(
                        EvaluationResult.query.filter(
                            EvaluationResult.student_id == actual_student_id,
                            EvaluationResult.test_id == test.instrument_id,
                        ),
                        EvaluationResult,
                        [test.instrument_id],
                    ).first()
                if result is not None:
                    all_results[test.id] = result
            if len(all_results) != len(test_ids):
                missing = set(test_ids) - set(all_results.keys())
                logging.warning(f"Aluno {actual_student_id} não completou avaliações: {missing}")
                return None
            
            grade_info_by_test = {
                test.id: EvaluationComparisonService._resolve_test_grade_info(test)
                for test in ordered_tests
            }

            # Preparar dados básicos das avaliações ordenadas
            evaluations_data = []
            for i, item in enumerate(tests_with_dates):
                test = item['test']
                evaluations_data.append(
                    EvaluationComparisonService._build_test_evaluation_entry(
                        test,
                        i + 1,
                        item['application_date'],
                        grade_info_by_test.get(test.id),
                    )
                )
            
            # Cache em lote para evitar N queries (questões, respostas, disciplinas); se falhar, segue sem cache
            comparison_cache = None
            try:
                comparison_cache = EvaluationComparisonService._build_student_comparison_cache(
                    ordered_tests, actual_student_id
                )
            except Exception as cache_err:
                logging.warning(
                    "Cache de comparação ignorado (comparação segue sem cache): %s",
                    cache_err,
                    exc_info=True,
                )
            
            # Fazer comparações sequenciais (1→2, 2→3, 3→4, etc.) usando cache se houver
            comparisons = []
            for i in range(len(ordered_tests) - 1):
                try:
                    test_from = ordered_tests[i]
                    test_to = ordered_tests[i + 1]
                    result_from = all_results.get(test_from.id)
                    result_to = all_results.get(test_to.id)
                    if not result_from or not result_to:
                        continue
                    general_comparison = EvaluationComparisonService._get_student_general_comparison(
                        result_from, result_to
                    )
                    subject_comparison = EvaluationComparisonService._get_student_subject_comparison(
                        actual_student_id, test_from, test_to, cache=comparison_cache
                    )
                    skills_comparison = EvaluationComparisonService._get_student_skills_comparison(
                        actual_student_id, test_from, test_to, cache=comparison_cache
                    )
                    comparisons.append({
                        "from_evaluation": EvaluationComparisonService._build_test_evaluation_ref(
                            test_from, i + 1, grade_info_by_test.get(test_from.id)
                        ),
                        "to_evaluation": EvaluationComparisonService._build_test_evaluation_ref(
                            test_to, i + 2, grade_info_by_test.get(test_to.id)
                        ),
                        "general_comparison": general_comparison,
                        "subject_comparison": subject_comparison or {},
                        "skills_comparison": skills_comparison or {}
                    })
                except Exception as pair_err:
                    logging.warning(
                        "Comparação par %s->%s ignorada: %s",
                        getattr(ordered_tests[i], "id", i),
                        getattr(ordered_tests[i + 1], "id", i + 1),
                        pair_err,
                        exc_info=True,
                    )
                    continue
            
            return {
                "student": {
                    "id": actual_student_id,
                    "user_id": student_obj.user_id,
                    "name": student_obj.name
                },
                "evaluations": evaluations_data,
                "total_evaluations": len(ordered_tests),
                "comparisons": comparisons,
                "total_comparisons": len(comparisons)
            }
            
        except Exception as e:
            logging.error(f"Erro ao comparar avaliações do aluno {student_id}: {str(e)}", exc_info=True)
            return None
    
    @staticmethod
    def compare_student_evaluations(student_id: str, test_id_1: str, test_id_2: str) -> Optional[Dict[str, Any]]:
        """
        Compara as avaliações de um aluno específico entre duas avaliações
        
        Args:
            student_id: ID do aluno (pode ser user_id ou student_id)
            test_id_1: ID da primeira avaliação
            test_id_2: ID da segunda avaliação
            
        Returns:
            Dicionário com comparação completa do aluno ou None se erro
        """
        try:
            from app.models.student import Student
            
            # Resolver student_id - tentar como user_id primeiro, depois como student_id
            student_obj = Student.query.filter_by(user_id=student_id).first()
            if not student_obj:
                # Fallback: assumir que é um student_id direto
                student_obj = Student.query.get(student_id)
            
            if not student_obj:
                logging.error(f"Aluno não encontrado: {student_id}")
                return None
            
            actual_student_id = student_obj.id
            logging.info(f"Aluno encontrado - user_id: {student_id}, student_id: {actual_student_id}")
            
            # Buscar as duas avaliações
            test_1 = Test.query.get(test_id_1)
            test_2 = Test.query.get(test_id_2)
            
            if not test_1 or not test_2:
                logging.error(f"Avaliações não encontradas: {test_id_1}, {test_id_2}")
                return None
            
            # Verificar se o aluno completou ambas avaliações
            result_1 = EvaluationResult.query.filter_by(
                test_id=test_id_1, 
                student_id=actual_student_id
            ).first()
            
            result_2 = EvaluationResult.query.filter_by(
                test_id=test_id_2, 
                student_id=actual_student_id
            ).first()
            
            if not result_1:
                logging.warning(f"Aluno {actual_student_id} não completou avaliação {test_id_1}")
                return None
                
            if not result_2:
                logging.warning(f"Aluno {actual_student_id} não completou avaliação {test_id_2}")
                return None
            
            grade_info_1 = EvaluationComparisonService._resolve_test_grade_info(test_1)
            grade_info_2 = EvaluationComparisonService._resolve_test_grade_info(test_2)

            # Preparar dados básicos das avaliações
            evaluation_1_data = {
                "id": test_1.id,
                "title": test_1.title,
                "created_at": test_1.created_at.isoformat() if test_1.created_at else None,
                "completed_at": result_1.calculated_at.isoformat() if result_1.calculated_at else None,
                **grade_info_1,
            }
            
            evaluation_2_data = {
                "id": test_2.id,
                "title": test_2.title,
                "created_at": test_2.created_at.isoformat() if test_2.created_at else None,
                "completed_at": result_2.calculated_at.isoformat() if result_2.calculated_at else None,
                **grade_info_2,
            }
            
            # Comparação geral do aluno
            general_comparison = EvaluationComparisonService._get_student_general_comparison(result_1, result_2)
            
            # Comparação por disciplina do aluno
            subject_comparison = EvaluationComparisonService._get_student_subject_comparison(
                actual_student_id, test_1, test_2
            )
            
            # Comparação por habilidade do aluno
            skills_comparison = EvaluationComparisonService._get_student_skills_comparison(
                actual_student_id, test_1, test_2
            )
            
            return {
                "student_info": {
                    "id": actual_student_id,
                    "name": student_obj.name,
                    "user_id": student_obj.user_id
                },
                "evaluation_1": evaluation_1_data,
                "evaluation_2": evaluation_2_data,
                "general_comparison": general_comparison,
                "subject_comparison": subject_comparison,
                "skills_comparison": skills_comparison
            }
            
        except Exception as e:
            logging.error(f"Erro ao comparar avaliações do aluno {student_id} ({test_id_1} vs {test_id_2}): {str(e)}", exc_info=True)
            return None
    
    @staticmethod
    def _build_student_comparison_cache(ordered_tests: List[Test], student_id: str) -> Dict[str, Any]:
        """Carrega em lote questões, respostas e disciplinas para todas as avaliações (evita N+1)."""
        from collections import defaultdict
        test_ids = [str(getattr(t, "instrument_id", None) or t.id) for t in ordered_tests]
        # Disciplinas por teste
        subject_ids = set()
        for test in ordered_tests:
            for sid in EvaluationComparisonService._extract_subjects_from_test(test).keys():
                subject_ids.add(sid)
        # Uma query: TestQuestion para todos os testes
        test_questions = TestQuestion.query.filter(TestQuestion.test_id.in_(test_ids)).order_by(
            TestQuestion.test_id, TestQuestion.order
        ).all()
        if not test_questions:
            return {
                "questions": {},
                "student_answers_by_test": {},
                "subjects": {},
                "tests": {t.id: t for t in ordered_tests},
                "subject_results": {},
                "skill_results": {},
                "skills_by_test_subject": {},
            }
        question_ids = list({tq.question_id for tq in test_questions})
        questions_list = Question.query.filter(Question.id.in_(question_ids)).all()
        questions_by_id = {q.id: q for q in questions_list}
        # Agrupar (test_id, order) -> question_id e montar (test_id, subject_id) -> [Question] em ordem
        tq_by_test = defaultdict(list)
        for tq in test_questions:
            tq_by_test[str(tq.test_id)].append((tq.order, tq.question_id))
        questions_by_key = {}
        for test in ordered_tests:
            tid = str(test.id)
            instrument_id = str(getattr(test, "instrument_id", None) or test.id)
            order_qids = sorted(tq_by_test.get(instrument_id, []), key=lambda x: (x[0] is None, x[0]))
            subjects_in_test = EvaluationComparisonService._extract_subjects_from_test(test)
            for subject_id in subjects_in_test:
                sid = str(subject_id)
                qs = []
                for _order, qid in order_qids:
                    q = questions_by_id.get(qid)
                    if q and str(getattr(q, "subject_id", None) or "") == sid:
                        qs.append(q)
                if qs:
                    questions_by_key[(tid, sid)] = qs
        # Respostas do aluno no ciclo de cada ponto
        from app.services.application_cycle_service import (
            _request_cycle_args,
            cycle_filter_from_request,
            pinned_report_cycle,
        )

        request_application, request_year = _request_cycle_args()
        student_answers_by_test = defaultdict(list)
        for test in ordered_tests:
            instrument_id = str(getattr(test, "instrument_id", None) or test.id)
            application_id = getattr(test, "application_id", None)
            query = StudentAnswer.query.filter(
                StudentAnswer.student_id == student_id,
                StudentAnswer.test_id == instrument_id,
            )
            if application_id or request_application or request_year is not None:
                with pinned_report_cycle(instrument_id, application_id):
                    rows = cycle_filter_from_request(query, StudentAnswer, [instrument_id]).all()
            else:
                rows = query.all()
            student_answers_by_test[str(test.id)].extend(rows)
        # Uma query: disciplinas
        subjects_list = Subject.query.filter(Subject.id.in_(subject_ids)).all() if subject_ids else []
        subjects = {str(s.id): s for s in subjects_list}
        tests = {str(t.id): t for t in ordered_tests}
        return {
            "questions": questions_by_key,
            "student_answers_by_test": dict(student_answers_by_test),
            "subjects": subjects,
            "tests": tests,
            "subject_results": {},
            "skill_results": {},
            "skills_by_test_subject": {},
        }

    @staticmethod
    def _student_answers_for_point(student_id: str, test_id: str, question_ids) -> List[Any]:
        from app.services.application_cycle_service import cycle_filter_from_request, pinned_report_cycle
        from app.services.evolution_points_service import _resolve_evolution_point

        from app.services.application_cycle_service import _request_cycle_args

        instrument_id, application_id = _resolve_evolution_point(str(test_id))
        request_application, request_year = _request_cycle_args()
        query = StudentAnswer.query.filter(
            StudentAnswer.test_id == instrument_id,
            StudentAnswer.student_id == student_id,
            StudentAnswer.question_id.in_(question_ids),
        )
        if not application_id and not request_application and request_year is None:
            return query.all()
        with pinned_report_cycle(instrument_id, application_id):
            return cycle_filter_from_request(
                StudentAnswer.query.filter(
                    StudentAnswer.test_id == instrument_id,
                    StudentAnswer.student_id == student_id,
                    StudentAnswer.question_id.in_(question_ids),
                ),
                StudentAnswer,
                [instrument_id],
            ).all()

    @staticmethod
    def _get_student_general_comparison(result_1: EvaluationResult, result_2: EvaluationResult) -> Dict[str, Any]:
        """Calcula comparação geral entre as duas avaliações para um aluno específico"""
        try:
            return {
                "student_grade": {
                    "evaluation_1": round(result_1.grade, 2),
                    "evaluation_2": round(result_2.grade, 2),
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(result_1.grade, result_2.grade)
                },
                "student_proficiency": {
                    "evaluation_1": round(result_1.proficiency, 2),
                    "evaluation_2": round(result_2.proficiency, 2),
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(result_1.proficiency, result_2.proficiency)
                },
                "student_classification": {
                    "evaluation_1": result_1.classification or "Não definido",
                    "evaluation_2": result_2.classification or "Não definido"
                },
                "correct_answers": {
                    "evaluation_1": result_1.correct_answers,
                    "evaluation_2": result_2.correct_answers,
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(float(result_1.correct_answers), float(result_2.correct_answers))
                },
                "total_questions": {
                    "evaluation_1": result_1.total_questions,
                    "evaluation_2": result_2.total_questions
                },
                "score_percentage": {
                    "evaluation_1": round(result_1.score_percentage, 2),
                    "evaluation_2": round(result_2.score_percentage, 2),
                    "evolution": EvaluationComparisonService._calculate_evolution_percentage(result_1.score_percentage, result_2.score_percentage)
                }
            }
        except Exception as e:
            logging.error(f"Erro ao calcular comparação geral do aluno: {str(e)}")
            return {}
    
    @staticmethod
    def _get_student_subject_comparison(
        student_id: str, test_1: Test, test_2: Test, cache: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Calcula comparação por disciplina para um aluno específico (usa cache se fornecido)."""
        try:
            subject_comparison = {}
            subjects_1 = EvaluationComparisonService._extract_subjects_from_test(test_1)
            subjects_2 = EvaluationComparisonService._extract_subjects_from_test(test_2)
            subject_ids_1 = set(subjects_1.keys())
            subject_ids_2 = set(subjects_2.keys())
            common_subjects = subject_ids_1.intersection(subject_ids_2)
            if not common_subjects:
                return {}
            for subject_id in common_subjects:
                subject_name = subjects_1[subject_id]
                subject_result_1 = EvaluationComparisonService._get_student_subject_results(
                    student_id, test_1.id, subject_id, cache=cache
                )
                subject_result_2 = EvaluationComparisonService._get_student_subject_results(
                    student_id, test_2.id, subject_id, cache=cache
                )
                
                if not subject_result_1 or not subject_result_2:
                    continue
                
                subject_comparison[subject_name] = {
                    "subject_id": subject_id,
                    "student_grade": {
                        "evaluation_1": round(subject_result_1['grade'], 2),
                        "evaluation_2": round(subject_result_2['grade'], 2),
                        "evolution": EvaluationComparisonService._calculate_evolution_percentage(subject_result_1['grade'], subject_result_2['grade'])
                    },
                    "student_proficiency": {
                        "evaluation_1": round(subject_result_1['proficiency'], 2),
                        "evaluation_2": round(subject_result_2['proficiency'], 2),
                        "evolution": EvaluationComparisonService._calculate_evolution_percentage(subject_result_1['proficiency'], subject_result_2['proficiency'])
                    },
                    "student_classification": {
                        "evaluation_1": subject_result_1['classification'] or "Não definido",
                        "evaluation_2": subject_result_2['classification'] or "Não definido"
                    },
                    "correct_answers": {
                        "evaluation_1": subject_result_1['correct_answers'],
                        "evaluation_2": subject_result_2['correct_answers'],
                        "evolution": EvaluationComparisonService._calculate_evolution_percentage(float(subject_result_1['correct_answers']), float(subject_result_2['correct_answers']))
                    },
                    "total_questions": {
                        "evaluation_1": subject_result_1['total_questions'],
                        "evaluation_2": subject_result_2['total_questions']
                    }
                }
            
            return subject_comparison
            
        except Exception as e:
            logging.error(f"Erro ao calcular comparação por disciplina do aluno: {str(e)}")
            return {}
    
    @staticmethod
    def _get_student_skills_comparison(
        student_id: str, test_1: Test, test_2: Test, cache: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Calcula comparação por habilidade para um aluno específico (usa cache se fornecido)."""
        try:
            skills_comparison = {}
            subjects_1 = EvaluationComparisonService._extract_subjects_from_test(test_1)
            subjects_2 = EvaluationComparisonService._extract_subjects_from_test(test_2)
            subject_ids_1 = set(subjects_1.keys())
            subject_ids_2 = set(subjects_2.keys())
            common_subjects = subject_ids_1.intersection(subject_ids_2)
            if not common_subjects:
                return {}
            for subject_id in common_subjects:
                subject_name = subjects_1[subject_id]
                skills_1 = EvaluationComparisonService._get_skills_by_subject_and_test(
                    test_1.id, subject_id, cache=cache
                )
                skills_2 = EvaluationComparisonService._get_skills_by_subject_and_test(
                    test_2.id, subject_id, cache=cache
                )
                skill_codes_1 = set(skills_1.keys())
                skill_codes_2 = set(skills_2.keys())
                common_skills = skill_codes_1.intersection(skill_codes_2)
                subject_skills_comparison = {}
                for skill_code in common_skills:
                    skill_info_1 = skills_1.get(skill_code, {})
                    skill_info_2 = skills_2.get(skill_code, {})
                    if isinstance(skill_info_1, dict):
                        actual_code = skill_info_1.get('code', skill_code.strip('{}'))
                        skill_description = skill_info_1.get('description', f"Skill {actual_code}")
                    elif isinstance(skill_info_2, dict):
                        actual_code = skill_info_2.get('code', skill_code.strip('{}'))
                        skill_description = skill_info_2.get('description', f"Skill {actual_code}")
                    else:
                        actual_code = skill_code.strip('{}')
                        skill_description = f"Skill {actual_code}"
                    skill_result_1 = EvaluationComparisonService._get_student_skill_results(
                        student_id, test_1.id, subject_id, skill_code, cache=cache
                    )
                    skill_result_2 = EvaluationComparisonService._get_student_skill_results(
                        student_id, test_2.id, subject_id, skill_code, cache=cache
                    )
                    
                    if not skill_result_1 or not skill_result_2:
                        continue
                    
                    # Calcular percentuais de acerto
                    percentage_1 = skill_result_1['percentage']
                    percentage_2 = skill_result_2['percentage']
                    
                    subject_skills_comparison[skill_code] = {
                        "code": actual_code,
                        "description": skill_description,
                        "correct_answers": {
                            "evaluation_1": skill_result_1['correct_answers'],
                            "evaluation_2": skill_result_2['correct_answers'],
                            "evolution": EvaluationComparisonService._calculate_evolution_percentage(float(skill_result_1['correct_answers']), float(skill_result_2['correct_answers']))
                        },
                        "total_questions": {
                            "evaluation_1": skill_result_1['total_questions'],
                            "evaluation_2": skill_result_2['total_questions']
                        },
                        "percentage": {
                            "evaluation_1": round(percentage_1, 2),
                            "evaluation_2": round(percentage_2, 2),
                            "evolution": EvaluationComparisonService._calculate_evolution_percentage(percentage_1, percentage_2)
                        }
                    }
                
                if subject_skills_comparison:
                    skills_comparison[subject_name] = subject_skills_comparison
            
            return skills_comparison
            
        except Exception as e:
            logging.error(f"Erro ao calcular comparação por habilidade do aluno: {str(e)}")
            return {}
    
    @staticmethod
    def _get_student_subject_results(
        student_id: str, test_id: str, subject_id: str, cache: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        """Busca resultados específicos de uma disciplina para um aluno (usa cache para evitar N queries)."""
        try:
            tkey = (str(test_id), str(subject_id))
            if cache is not None:
                if tkey in cache.get("subject_results", {}):
                    return cache["subject_results"][tkey]
            questions = (
                (cache.get("questions") or {}).get(tkey)
                if cache else None
            )
            if questions is None:
                questions = EvaluationComparisonService._get_questions_by_subject(test_id, subject_id)
            question_ids = [q.id for q in questions]
            if not question_ids:
                return None
            if cache and cache.get("student_answers_by_test"):
                all_answers = cache["student_answers_by_test"].get(str(test_id), [])
                student_answers = [a for a in all_answers if a.question_id in question_ids]
            else:
                student_answers = EvaluationComparisonService._student_answers_for_point(
                    student_id, test_id, question_ids
                )
            if not student_answers:
                return None
            questions_by_id = {q.id: q for q in questions}
            correct_answers = 0
            for answer in student_answers:
                question = questions_by_id.get(answer.question_id)
                if question:
                    from app.services.evaluation_result_service import EvaluationResultService
                    if EvaluationResultService.is_multiple_choice_question(question.question_type):
                        if EvaluationResultService.check_multiple_choice_answer(
                            answer.answer, question.correct_answer, question.alternatives
                        ):
                            correct_answers += 1
                    elif question.correct_answer and str(answer.answer).strip().lower() == str(question.correct_answer).strip().lower():
                        correct_answers += 1
            total_questions = len(student_answers)
            if total_questions == 0:
                return None
            course_name = "Anos Iniciais"
            if cache and cache.get("tests"):
                test = cache["tests"].get(str(test_id))
            else:
                test = Test.query.get(_instrument_id(test_id))
            if test and getattr(test, "course", None):
                try:
                    from app.models.educationStage import EducationStage
                    course_obj = EducationStage.query.get(test.course)
                    if course_obj:
                        course_name = course_obj.name
                except Exception:
                    pass
            subject_obj = (cache.get("subjects") or {}).get(str(subject_id)) if cache else None
            if subject_obj is None:
                subject_obj = Subject.query.get(subject_id)
            subject_name = subject_obj.name if subject_obj else "Outras"
            result = EvaluationCalculator.calculate_complete_evaluation(
                correct_answers=correct_answers,
                total_questions=total_questions,
                course_name=course_name,
                subject_name=subject_name,
            )
            out = {
                "grade": result["grade"],
                "proficiency": result["proficiency"],
                "classification": result["classification"],
                "correct_answers": correct_answers,
                "total_questions": total_questions,
            }
            if cache is not None:
                cache.setdefault("subject_results", {})[tkey] = out
            return out
        except Exception as e:
            logging.error(f"Erro ao buscar resultados da disciplina {subject_id} para aluno {student_id}: {str(e)}")
            return None

    @staticmethod
    def get_student_acertos_por_disciplina(test_id: str, student_id: str) -> Optional[Dict[str, Any]]:
        """
        Retorna acertos por disciplina para um aluno em uma única avaliação.
        Usado pelo gráfico "Acertos por disciplina" no painel do aluno.

        Args:
            test_id: ID da avaliação
            student_id: ID do aluno (student.id)

        Returns:
            Dict com test_id, test_title, acertos_por_disciplina (lista com subject_name, correct_answers, total_questions)
            e geral (correct_answers, total_questions). None se teste/aluno não encontrado ou sem resultado.
        """
        try:
            test = Test.query.get(test_id)
            if not test:
                return None
            from app.models.evaluationResult import EvaluationResult
            result = EvaluationResult.query.filter_by(test_id=test_id, student_id=student_id).first()
            if not result:
                return None
            subjects = EvaluationComparisonService._extract_subjects_from_test(test)
            if not subjects:
                return {
                    "test_id": test_id,
                    "test_title": test.title or "",
                    "acertos_por_disciplina": [],
                    "geral": {
                        "correct_answers": result.correct_answers,
                        "total_questions": result.total_questions,
                    },
                }
            cache = EvaluationComparisonService._build_student_comparison_cache(
                [test], student_id
            )
            items = []
            for subject_id, subject_name in subjects.items():
                sub = EvaluationComparisonService._get_student_subject_results(
                    student_id, test_id, subject_id, cache=cache
                )
                if sub:
                    items.append({
                        "subject_id": subject_id,
                        "subject_name": subject_name,
                        "correct_answers": sub["correct_answers"],
                        "total_questions": sub["total_questions"],
                    })
            return {
                "test_id": test_id,
                "test_title": test.title or "",
                "acertos_por_disciplina": items,
                "geral": {
                    "correct_answers": result.correct_answers,
                    "total_questions": result.total_questions,
                },
            }
        except Exception as e:
            logging.error(f"Erro ao obter acertos por disciplina para aluno {student_id} teste {test_id}: {str(e)}", exc_info=True)
            return None

    @staticmethod
    def _get_student_skill_results(
        student_id: str, test_id: str, subject_id: str, skill_code: str,
        cache: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Busca resultados de uma habilidade para um aluno (usa cache para evitar N queries)."""
        try:
            skey = (str(test_id), str(subject_id), str(skill_code))
            if cache and cache.get("skill_results") and skey in cache["skill_results"]:
                return cache["skill_results"][skey]
            qkey = (str(test_id), str(subject_id))
            questions = (
                (cache.get("questions") or {}).get(qkey)
                if cache else None
            )
            if questions is None:
                questions = EvaluationComparisonService._get_questions_by_subject(test_id, subject_id)
            skill_questions = []
            for question in questions:
                if question.skill:
                    question_skills = [s.strip() for s in question.skill.split(',') if s.strip()]
                    if skill_code in question_skills:
                        skill_questions.append(question)
            if not skill_questions:
                return None
            question_ids = [q.id for q in skill_questions]
            if cache and cache.get("student_answers_by_test"):
                all_answers = cache["student_answers_by_test"].get(str(test_id), [])
                student_answers = [a for a in all_answers if a.question_id in question_ids]
            else:
                student_answers = EvaluationComparisonService._student_answers_for_point(
                    student_id, test_id, question_ids
                )
            if not student_answers:
                return None
            skill_questions_by_id = {q.id: q for q in skill_questions}
            correct_answers = 0
            for answer in student_answers:
                question = skill_questions_by_id.get(answer.question_id)
                if question:
                    # Verificar se é questão de múltipla escolha
                    from app.services.evaluation_result_service import EvaluationResultService
                    if EvaluationResultService.is_multiple_choice_question(question.question_type):
                        is_correct = EvaluationResultService.check_multiple_choice_answer(
                            answer.answer, question.correct_answer, question.alternatives
                        )
                        if is_correct:
                            correct_answers += 1
                    elif question.correct_answer:
                        if str(answer.answer).strip().lower() == str(question.correct_answer).strip().lower():
                            correct_answers += 1
            
            total_questions = len(student_answers)
            percentage = (correct_answers / total_questions * 100) if total_questions > 0 else 0
            out = {
                'correct_answers': correct_answers,
                'total_questions': total_questions,
                'percentage': percentage
            }
            if cache is not None:
                cache.setdefault("skill_results", {})[skey] = out
            return out
        except Exception as e:
            logging.error(f"Erro ao buscar resultados da habilidade {skill_code} para aluno {student_id}: {str(e)}")
            return None
    
    @staticmethod
    @staticmethod
    def _censo_participacao(
        test_ids,
        class_ids,
        alunos_filtro,
        municipio_id,
        *,
        grupo: bool,
    ):
        """(campos, por_escola) do censo. None se o censo não fechar."""
        try:
            from app.models.classTest import ClassTest
            from app.models.evaluationResult import EvaluationResult
            from app.models.school import School
            from app.models.student import Student
            from app.services.participation_census import campos_participacao
            from app.services.participation_census_shadow import montar_censo_carregado

            from app.services.application_cycle_service import cycle_filter_from_request, pinned_report_cycle
            from app.services.evolution_points_service import _resolve_evolution_point

            raw_ids = [str(item) for item in test_ids if item]
            if not raw_ids:
                return None
            resolved_ids = [_resolve_evolution_point(item) for item in raw_ids]
            ids = [instrument for instrument, _application in resolved_ids]
            class_tests = []
            for instrument, application_id in resolved_ids:
                query = ClassTest.query.filter(ClassTest.test_id == instrument)
                if class_ids is not None:
                    if not class_ids:
                        continue
                    query = query.filter(ClassTest.class_id.in_(list(class_ids)))
                with pinned_report_cycle(instrument, application_id):
                    class_tests.extend(
                        cycle_filter_from_request(query, ClassTest, [instrument]).all()
                    )
            if class_ids is None:
                class_ids = [item.class_id for item in class_tests if item.class_id]
            students = (
                Student.query.filter(Student.class_id.in_(list(class_ids))).all()
                if class_ids
                else []
            )
            student_ids = [student.id for student in students]
            results = []
            if student_ids:
                for instrument, application_id in resolved_ids:
                    with pinned_report_cycle(instrument, application_id):
                        results.extend(
                            cycle_filter_from_request(
                                EvaluationResult.query.filter(
                                    EvaluationResult.test_id == instrument,
                                    EvaluationResult.student_id.in_(student_ids),
                                ),
                                EvaluationResult,
                                [instrument],
                            ).all()
                        )
            censo = montar_censo_carregado(
                municipio_id=municipio_id,
                universo=alunos_filtro or "todos",
                test_ids=ids,
                alunos=students,
                class_tests=class_tests,
                resultados=results,
            )
            if censo is None:
                return None
            campos = campos_participacao(censo, grupo=grupo)
            nomes = {}
            escola_ids = [item.escola_id for item in censo.por_escola if item.escola_id]
            if escola_ids:
                for school in School.query.filter(School.id.in_(escola_ids)).all():
                    nomes[str(school.id)] = school.name
            por_escola = {}
            for item in censo.por_escola:
                escola_id = str(item.escola_id or "")
                if not escola_id:
                    continue
                presentes = item.presentes_completos if grupo else item.presentes_pelo_menos_uma
                percentual = item.percentual_completa if grupo else item.percentual_pelo_menos_uma
                por_escola[escola_id] = {
                    "school_name": nomes.get(escola_id) or escola_id,
                    "total_students": item.matriculados,
                    "participating_students": presentes,
                    "participation_rate": percentual,
                }
            return campos, por_escola
        except Exception:
            logging.warning("Censo de participação falhou na evolução", exc_info=True)
            return None

    def _get_general_participation(
        test_id: str,
        class_ids: Optional[List[Any]] = None,
        alunos_filtro: str = "todos",
        municipio_id: Any = None,
    ) -> Dict[str, Any]:
        """
        Calcula taxa de participação geral para uma avaliação
        
        Args:
            test_id: ID da avaliação
            class_ids: turmas do escopo (se None, todas as ClassTest da avaliação)
            
        Returns:
            {
                'total_students': int,  # Total de alunos matriculados
                'participating_students': int,  # Alunos com resultados
                'participation_rate': float  # Porcentagem
            }
        """
        try:
            from app.models.classTest import ClassTest
            from app.models.student import Student
            from app.models.evaluationResult import EvaluationResult
            from app.services.evaluation_result_snapshot import (
                query_evaluation_results_for_class_group,
            )
            from app.routes.evaluation_results_routes import (
                _dedupe_evaluation_results_by_student,
            )

            censo = EvaluationComparisonService._censo_participacao(
                [test_id],
                class_ids,
                alunos_filtro,
                municipio_id,
                grupo=False,
            )
            if censo is not None:
                campos, _por_escola = censo
                return {
                    "total_students": campos["total_alunos"],
                    "participating_students": campos["alunos_participantes"],
                    "participation_rate": campos["percentual_comparecimento"],
                }

            from app.services.application_cycle_service import cycle_filter_from_request, pinned_report_cycle
            from app.services.evolution_points_service import _resolve_evolution_point

            test_id, application_id = _resolve_evolution_point(str(test_id))
            if class_ids is None:
                with pinned_report_cycle(test_id, application_id):
                    class_tests = cycle_filter_from_request(
                        ClassTest.query.filter_by(test_id=test_id),
                        ClassTest,
                        [test_id],
                    ).all()
                class_ids = [ct.class_id for ct in class_tests if ct.class_id]
            
            if not class_ids:
                return {
                    'total_students': 0,
                    'participating_students': 0,
                    'participation_rate': 0.0
                }
            
            total_students = Student.query.filter(Student.class_id.in_(class_ids)).count()
            base_ids = [
                s.id
                for s in Student.query.filter(Student.class_id.in_(class_ids))
                .with_entities(Student.id)
                .all()
            ]
            with pinned_report_cycle(test_id, application_id):
                results = query_evaluation_results_for_class_group(
                    str(test_id), class_ids, base_ids
                ).all()
            results = _dedupe_evaluation_results_by_student(results)
            participating_students = len(results)
            
            participation_rate = (participating_students / total_students * 100) if total_students > 0 else 0.0
            
            return {
                'total_students': total_students,
                'participating_students': participating_students,
                'participation_rate': round(participation_rate, 2)
            }
        except Exception as e:
            logging.error(f"Erro ao calcular participação geral para avaliação {test_id}: {str(e)}", exc_info=True)
            return {
                'total_students': 0,
                'participating_students': 0,
                'participation_rate': 0.0
            }
    
    @staticmethod
    def _get_participation_by_school(
        test_id: str,
        class_ids: Optional[List[Any]] = None,
        alunos_filtro: str = "todos",
        municipio_id: Any = None,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Calcula taxa de participação por escola para uma avaliação
        """
        try:
            from app.models.classTest import ClassTest
            from app.models.studentClass import Class
            from app.models.school import School
            from app.models.student import Student
            from app.services.evaluation_result_snapshot import (
                query_evaluation_results_for_class_group,
            )
            from app.routes.evaluation_results_routes import (
                _dedupe_evaluation_results_by_student,
            )

            censo = EvaluationComparisonService._censo_participacao(
                [test_id],
                class_ids,
                alunos_filtro,
                municipio_id,
                grupo=False,
            )
            if censo is not None:
                _campos, por_escola = censo
                return por_escola

            from app.services.application_cycle_service import cycle_filter_from_request, pinned_report_cycle
            from app.services.evolution_points_service import _resolve_evolution_point

            test_id, application_id = _resolve_evolution_point(str(test_id))
            if class_ids is None:
                with pinned_report_cycle(test_id, application_id):
                    class_tests = cycle_filter_from_request(
                        ClassTest.query.filter_by(test_id=test_id),
                        ClassTest,
                        [test_id],
                    ).all()
                class_ids = [ct.class_id for ct in class_tests if ct.class_id]
            
            if not class_ids:
                return {}
            
            classes = Class.query.filter(Class.id.in_(class_ids)).all()
            schools_data = {}
            
            for class_obj in classes:
                if not class_obj.school_id:
                    continue
                    
                school_id = str(class_obj.school_id)
                
                if school_id not in schools_data:
                    school = School.query.get(class_obj.school_id)
                    schools_data[school_id] = {
                        'school_id': school_id,
                        'school_name': school.name if school else f'Escola {school_id}',
                        'class_ids': []
                    }
                
                schools_data[school_id]['class_ids'].append(class_obj.id)
            
            participation_by_school = {}
            
            for school_id, school_info in schools_data.items():
                class_ids_school = school_info['class_ids']
                
                total_students = Student.query.filter(
                    Student.class_id.in_(class_ids_school)
                ).count()
                
                if total_students == 0:
                    continue
                
                base_ids = [
                    s.id
                    for s in Student.query.filter(Student.class_id.in_(class_ids_school))
                    .with_entities(Student.id)
                    .all()
                ]
                with pinned_report_cycle(test_id, application_id):
                    results = query_evaluation_results_for_class_group(
                        str(test_id), class_ids_school, base_ids
                    ).all()
                results = _dedupe_evaluation_results_by_student(results)
                participating_students = len(results)
                
                participation_rate = (participating_students / total_students * 100) if total_students > 0 else 0.0
                
                participation_by_school[school_id] = {
                    'school_name': school_info['school_name'],
                    'total_students': total_students,
                    'participating_students': participating_students,
                    'participation_rate': round(participation_rate, 2)
                }
            
            return participation_by_school
            
        except Exception as e:
            logging.error(f"Erro ao calcular participação por escola para avaliação {test_id}: {str(e)}", exc_info=True)
            return {}
