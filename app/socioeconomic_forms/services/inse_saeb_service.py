# -*- coding: utf-8 -*-
"""
Serviço para o relatório INSE x Avaliação: cruza respostas do formulário socioeconômico
com resultados da avaliação (proficiência por disciplina e média).

Desempenho da avaliação vem de EvaluationResult + ResultadoEscopo (Regra B / ADAP),
não recalcula a partir de StudentAnswer. Mantém avaliacao=all, período e mapeamento
ADAP da seleção por aluno.
"""

from app import db
from app.socioeconomic_forms.models import Form
from app.socioeconomic_forms.services.results_service import ResultsService
from app.socioeconomic_forms.constants.inse_normalizer import normalizar_respostas
from app.socioeconomic_forms.constants.inse_scoring import (
    calcular_inse_canonico,
    pontuacao_para_nivel_inse,
    NIVEIS_INSE_DESCRICOES,
    NIVEIS_INSE_LABELS,
)
from app.models.test import Test
from app.models.subject import Subject
from app.models.student import Student
from app.models.evaluationResult import EvaluationResult
from app.services.evaluation_calculator import EvaluationCalculator
from app.services.alunos_resultado_filtro import (
    ALUNOS_FILTROS,
    filtrar_alunos_resultado,
    parse_alunos_filtro,
)
from app.services.resultado_escopo import (
    carregar as carregar_resultado_escopo,
    resultados_validos,
)
from app.services.contexto_avaliacao import resolve_contexto_avaliacao
from app.utils.school_equal_weight_means import (
    granularidade_to_hierarchical_target,
    hierarchical_mean_grade_and_proficiency,
)
from collections import defaultdict
import logging
from typing import Dict, Any, List, Optional, Tuple, Sequence
from sqlalchemy.orm import joinedload
import unicodedata

logger = logging.getLogger(__name__)


def _normalize_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None


def _race_group(value: Optional[str]) -> str:
    """
    Agrupamento racial para filtros/visões consolidadas.
    """
    v = (_normalize_str(value) or "").lower()
    if v == "branca":
        return "Branca"
    if v in ("preta", "parda"):
        return "PretaParda"
    if v in ("não quero declarar", "nao quero declarar", "não declarar", "nao declarar"):
        return "NaoDeclarada"
    if v:
        return "Outras"
    return "NaoInformada"


def _normalize_text_key(value: Any) -> str:
    s = str(value or "").strip().lower()
    if not s:
        return ""
    s = "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")
    return " ".join(s.split())


def _resolver_question_id_raca(form: Form) -> str:
    """
    Resolve dinamicamente o question_id de raça/cor no formulário.
    Fallback para q5 (templates atuais) e q4 (templates legados).
    """
    try:
        for question in getattr(form, "questions", []) or []:
            text_norm = _normalize_text_key(getattr(question, "text", ""))
            if ("cor" in text_norm and "raca" in text_norm) or ("cor ou raca" in text_norm):
                qid = getattr(question, "question_id", None)
                if qid:
                    return str(qid)
    except Exception:
        pass
    return "q5"


def _extrair_raca_resposta(responses_data: Dict[str, Any], race_question_id: str) -> Optional[str]:
    raw = _normalize_str((responses_data or {}).get(race_question_id))
    if raw:
        return raw
    # Fallback para variações conhecidas de templates.
    for k in ("q5", "q4"):
        raw_fallback = _normalize_str((responses_data or {}).get(k))
        if raw_fallback:
            return raw_fallback
    return None


def _calcular_inse_de_respostas(
    responses: Dict[str, Any],
) -> Tuple[float, bool, Optional[int], str]:
    """
    Normaliza respostas e calcula INSE (pontos e nível).
    Retorna (inse, ok, nivel_num, nivel_label).
    """
    normalized = normalizar_respostas(responses or {})
    inse, ok, _theta = calcular_inse_canonico(normalized)
    nivel_num, nivel_label = pontuacao_para_nivel_inse(inse)
    return inse, ok, nivel_num, nivel_label


def _format_decimal(val: Optional[float]) -> float:
    if val is None:
        return 0.0
    return round(float(val), 2)


def _empty_comparativos() -> Dict[str, Any]:
    return {
        "comparativo_por_raca_cor": [],
        "comparativo_por_inse": [
            {
                "inse_nivel": i,
                "label": NIVEIS_INSE_LABELS.get(i, f"Nível {i}"),
                "quantidade": 0,
                "quantidade_com_resultado": 0,
                "media_proficiencia": None,
                "media_nota": None,
            }
            for i in range(1, 9)
        ],
        "comparativo_raca_x_inse": [],
        "destaques": {
            "maior_media": None,
            "menor_media": None,
            "maior_gap": None,
        },
    }


def _build_comparativos(
    metricas: List[Dict[str, Any]],
    *,
    course_name: str = "Anos Iniciais",
    has_matematica: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Agrega médias de desempenho por raça/cor, por nível INSE e no cruzamento.
    Proficiência = média dos alunos com resultado; nota = calculate_grade(média)
    (nunca média das notas). Alunos sem resultado entram só em `quantidade`.
    """
    by_raca: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "quantidade": 0,
            "quantidade_com_resultado": 0,
            "soma_prof": 0.0,
        }
    )
    by_inse: Dict[int, Dict[str, Any]] = {
        i: {
            "quantidade": 0,
            "quantidade_com_resultado": 0,
            "soma_prof": 0.0,
        }
        for i in range(1, 9)
    }
    by_cruz: Dict[Tuple[str, int], Dict[str, Any]] = defaultdict(
        lambda: {
            "quantidade": 0,
            "quantidade_com_resultado": 0,
            "soma_prof": 0.0,
        }
    )

    for m in metricas:
        raca = m.get("raca_cor") or "NaoInformada"
        inse_nivel = m.get("inse_nivel")
        media_prof = m.get("media_proficiencia")
        tem_resultado = media_prof is not None

        by_raca[raca]["quantidade"] += 1
        if tem_resultado:
            by_raca[raca]["quantidade_com_resultado"] += 1
            by_raca[raca]["soma_prof"] += float(media_prof)

        if inse_nivel is not None and 1 <= int(inse_nivel) <= 8:
            nivel = int(inse_nivel)
            by_inse[nivel]["quantidade"] += 1
            if tem_resultado:
                by_inse[nivel]["quantidade_com_resultado"] += 1
                by_inse[nivel]["soma_prof"] += float(media_prof)

            cruz_key = (raca, nivel)
            by_cruz[cruz_key]["quantidade"] += 1
            if tem_resultado:
                by_cruz[cruz_key]["quantidade_com_resultado"] += 1
                by_cruz[cruz_key]["soma_prof"] += float(media_prof)

    def _medias(bucket: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
        n = bucket["quantidade_com_resultado"]
        if n <= 0:
            return None, None
        media_p = _format_decimal(bucket["soma_prof"] / n)
        media_n = _format_decimal(
            EvaluationCalculator.calculate_grade(
                float(media_p),
                course_name or "Anos Iniciais",
                "GERAL",
                has_matematica=has_matematica,
            )
        )
        return media_p, media_n

    comparativo_por_raca_cor = []
    for raca, bucket in sorted(by_raca.items(), key=lambda x: x[0].lower()):
        media_p, media_n = _medias(bucket)
        comparativo_por_raca_cor.append({
            "raca_cor": raca,
            "raca_cor_grupo": _race_group(None if raca == "NaoInformada" else raca),
            "quantidade": bucket["quantidade"],
            "quantidade_com_resultado": bucket["quantidade_com_resultado"],
            "media_proficiencia": media_p,
            "media_nota": media_n,
        })

    comparativo_por_inse = []
    for i in range(1, 9):
        bucket = by_inse[i]
        media_p, media_n = _medias(bucket)
        comparativo_por_inse.append({
            "inse_nivel": i,
            "label": NIVEIS_INSE_LABELS.get(i, f"Nível {i}"),
            "quantidade": bucket["quantidade"],
            "quantidade_com_resultado": bucket["quantidade_com_resultado"],
            "media_proficiencia": media_p,
            "media_nota": media_n,
        })

    comparativo_raca_x_inse = []
    for (raca, nivel), bucket in sorted(by_cruz.items(), key=lambda x: (x[0][0].lower(), x[0][1])):
        media_p, media_n = _medias(bucket)
        comparativo_raca_x_inse.append({
            "raca_cor": raca,
            "raca_cor_grupo": _race_group(None if raca == "NaoInformada" else raca),
            "inse_nivel": nivel,
            "inse_nivel_label": NIVEIS_INSE_LABELS.get(nivel, f"Nível {nivel}"),
            "quantidade": bucket["quantidade"],
            "quantidade_com_resultado": bucket["quantidade_com_resultado"],
            "media_proficiencia": media_p,
            "media_nota": media_n,
        })

    # Destaques: grupos de raça/cor com ao menos 1 resultado
    candidatos = [
        item for item in comparativo_por_raca_cor
        if item["media_proficiencia"] is not None and item["quantidade_com_resultado"] > 0
    ]
    maior = max(candidatos, key=lambda x: x["media_proficiencia"]) if candidatos else None
    menor = min(candidatos, key=lambda x: x["media_proficiencia"]) if candidatos else None
    maior_gap = None
    if maior and menor and maior is not menor:
        maior_gap = _format_decimal(maior["media_proficiencia"] - menor["media_proficiencia"])

    destaques = {
        "maior_media": (
            {
                "dimensao": "raca_cor",
                "grupo": maior["raca_cor"],
                "valor": maior["media_proficiencia"],
                "quantidade_com_resultado": maior["quantidade_com_resultado"],
            }
            if maior else None
        ),
        "menor_media": (
            {
                "dimensao": "raca_cor",
                "grupo": menor["raca_cor"],
                "valor": menor["media_proficiencia"],
                "quantidade_com_resultado": menor["quantidade_com_resultado"],
            }
            if menor else None
        ),
        "maior_gap": maior_gap,
    }

    return {
        "comparativo_por_raca_cor": comparativo_por_raca_cor,
        "comparativo_por_inse": comparativo_por_inse,
        "comparativo_raca_x_inse": comparativo_raca_x_inse,
        "destaques": destaques,
    }


def _course_name_for_test(test: Test) -> str:
    """Retorna o nome do curso (ex.: Anos Iniciais) a partir de test.course."""
    if not getattr(test, "course", None):
        return "Anos Iniciais"
    try:
        from app.models.educationStage import EducationStage
        import uuid as _uuid
        course_uuid = _uuid.UUID(test.course)
        stage = EducationStage.query.get(course_uuid)
        return stage.name if stage else "Anos Iniciais"
    except (ValueError, TypeError, Exception):
        return "Anos Iniciais"


def _target_level_from_filters(filters: Optional[Dict[str, Any]]) -> str:
    f = filters or {}
    if f.get("turma"):
        return granularidade_to_hierarchical_target("turma")
    if f.get("serie"):
        return granularidade_to_hierarchical_target("serie")
    if f.get("escola"):
        return granularidade_to_hierarchical_target("escola")
    return granularidade_to_hierarchical_target("municipio")


def _disciplinas_da_avaliacao(test: Test) -> List[Dict[str, Any]]:
    subjects_list: List[Any] = []
    subject_ids: List[str] = []
    if test.subjects_info and isinstance(test.subjects_info, list) and len(test.subjects_info) > 0:
        for item in test.subjects_info:
            if isinstance(item, dict) and "id" in item:
                subject_ids.append(str(item["id"]))
            elif isinstance(item, str):
                subject_ids.append(str(item))
        if subject_ids:
            subjects_list = Subject.query.filter(Subject.id.in_(subject_ids)).all()
    if not subjects_list and test.subject_rel:
        subjects_list = [test.subject_rel]
    return [{"id": str(s.id), "nome": s.name} for s in subjects_list]


def _carregar_desempenho_avaliacao(
    avaliacao_id: str,
    test: Test,
    students: Sequence[Any],
    *,
    alunos: str = "todos",
) -> Tuple[
    List[Dict[str, Any]],
    Dict[str, Dict[str, Any]],
    List[Any],
    str,
    Optional[bool],
]:
    """
    Desempenho via EvaluationResult + resultados_validos (pareamento ADAP).

    Returns:
        disciplinas_info,
        por_aluno: student_id -> {
            disciplinas: {subject_id: {proficiency, grade, classification}},
            geral: {proficiency, grade, classification},
            result: EvaluationResult,
        },
        results_validos,
        course_name,
        has_matematica,
    """
    disciplinas_info = _disciplinas_da_avaliacao(test)
    roster = list(filtrar_alunos_resultado(students or [], alunos or "todos"))
    if not roster:
        course_name, has_mat = resolve_contexto_avaliacao([avaliacao_id], results=[])
        if not course_name:
            course_name = _course_name_for_test(test)
        return disciplinas_info, {}, [], course_name, has_mat

    from app.services.application_cycle_service import scope_query_to_request_cycle

    sid_list = [str(getattr(s, "id", "")) for s in roster if getattr(s, "id", None)]
    raw_results = scope_query_to_request_cycle(
        EvaluationResult.query.options(joinedload(EvaluationResult.student))
        .filter(
            EvaluationResult.test_id == str(avaliacao_id),
            EvaluationResult.student_id.in_(sid_list),
        ),
        EvaluationResult,
        [str(avaliacao_id)],
    ).all()
    validos = resultados_validos(
        [avaliacao_id],
        roster,
        raw_results,
        alunos=alunos or "todos",
    )
    course_name, has_mat = resolve_contexto_avaliacao([avaliacao_id], results=validos)
    if not course_name:
        course_name = _course_name_for_test(test)

    por_aluno: Dict[str, Dict[str, Any]] = {}
    disc_ids = [d["id"] for d in disciplinas_info]
    for row in validos:
        sid = str(getattr(row, "student_id", "") or "")
        if not sid:
            continue
        disc_map: Dict[str, Dict[str, Any]] = {}
        raw_sr = getattr(row, "subject_results", None) or {}
        if isinstance(raw_sr, dict):
            for disc_id in disc_ids:
                data = raw_sr.get(disc_id)
                if not isinstance(data, dict) or data.get("proficiency") is None:
                    continue
                try:
                    disc_map[disc_id] = {
                        "proficiency": float(data.get("proficiency")),
                        "grade": float(data.get("grade") or 0),
                        "classification": data.get("classification"),
                    }
                except (TypeError, ValueError):
                    continue
        if not disc_map and disc_ids and getattr(row, "proficiency", None) is not None:
            try:
                disc_map[disc_ids[0]] = {
                    "proficiency": float(row.proficiency),
                    "grade": float(getattr(row, "grade", 0) or 0),
                    "classification": getattr(row, "classification", None),
                }
            except (TypeError, ValueError):
                pass

        geral_prof = getattr(row, "proficiency", None)
        geral_grade = getattr(row, "grade", None)
        geral_class = getattr(row, "classification", None)
        try:
            geral_prof_f = float(geral_prof) if geral_prof is not None else None
        except (TypeError, ValueError):
            geral_prof_f = None
        try:
            geral_grade_f = float(geral_grade) if geral_grade is not None else None
        except (TypeError, ValueError):
            geral_grade_f = None

        por_aluno[sid] = {
            "disciplinas": disc_map,
            "geral": {
                "proficiency": geral_prof_f,
                "grade": geral_grade_f,
                "classification": geral_class,
            },
            "result": row,
        }

    return disciplinas_info, por_aluno, list(validos), course_name, has_mat


def _carregar_proficiencia_por_mapeamento(
    mapeamento: Dict[str, Optional[Dict[str, Any]]],
    students_by_id: Dict[str, Any],
    *,
    alunos: str = "todos",
) -> Tuple[
    List[Dict[str, Any]],
    Dict[str, Dict[str, Any]],
    Dict[str, str],
    List[Any],
    Optional[bool],
]:
    """
    Agrupa alunos por result_test_id e carrega EvaluationResult.
    Retorna (disciplinas, desempenho_por_aluno, course_name_por_aluno, results_validos, has_mat).
    """
    by_test: Dict[str, List[str]] = defaultdict(list)
    for sid, info in mapeamento.items():
        if not info or not info.get("result_test_id"):
            continue
        by_test[str(info["result_test_id"])].append(str(sid))

    desempenho_por_aluno: Dict[str, Dict[str, Any]] = {}
    course_name_por_aluno: Dict[str, str] = {}
    disciplinas_by_id: Dict[str, Dict[str, Any]] = {}
    results_all: List[Any] = []
    has_mat_flags: List[Optional[bool]] = []

    for test_id, sids in by_test.items():
        test = Test.query.get(test_id)
        if not test:
            continue
        students = [students_by_id[s] for s in sids if s in students_by_id]
        disciplinas_info, por_aluno, validos, course_name, has_mat = _carregar_desempenho_avaliacao(
            test_id, test, students, alunos=alunos
        )
        has_mat_flags.append(has_mat)
        for d in disciplinas_info:
            disciplinas_by_id[str(d["id"])] = d
        for sid in sids:
            course_name_por_aluno[sid] = course_name
            if sid in por_aluno:
                desempenho_por_aluno[sid] = por_aluno[sid]
        results_all.extend(validos)

    has_mat = True if any(x is True for x in has_mat_flags) else (
        False if any(x is False for x in has_mat_flags) else None
    )
    return list(disciplinas_by_id.values()), desempenho_por_aluno, course_name_por_aluno, results_all, has_mat


def _classification_bucket_key(label: Optional[str]) -> Optional[str]:
    if not label:
        return None
    low = str(label).lower()
    if "abaixo" in low:
        return "abaixo_do_basico"
    if "básico" in low or "basico" in low:
        return "basico"
    if "adequado" in low:
        return "adequado"
    if "avançado" in low or "avancado" in low:
        return "avancado"
    return None


def _calcular_proficiencia_e_classificacao_card(
    *,
    mode_all: bool,
    avaliacao_key: str,
    filters: Dict[str, Any],
    alunos_filtro: str,
    target_raca: Optional[str],
    target_raca_grupo: Optional[str],
    bounds: Optional[Any],
    results_filtrados: Sequence[Any],
    course_name_por_aluno: Dict[str, str],
    default_course: str,
    has_mat: Optional[bool],
    target_level: str,
) -> Tuple[float, Optional[str]]:
    """
    Calcula a proficiência média e a classificação oficial do card "Proficiência Média".

    - Avaliação específica sem filtro de raça/cor e sem período: delega para a fachada
      central ``ResultadoEscopo.carregar(...)`` (mesmo caminho da tela Resultados).
    - Fallback (avaliação "all", filtro de raça/cor ou período preenchido): mantém a
      agregação hierárquica (Regra B) sobre ``results_filtrados`` e classifica essa
      média via ``EvaluationCalculator.determine_classification`` (ou ``None`` quando
      não houver resultados ou houver cursos misturados).
    """
    if not mode_all and not target_raca and not target_raca_grupo and bounds is None:
        from app.socioeconomic_forms.services.inse_avaliacao_selection import (
            _applications_by_class,
            _split_ids,
        )

        apps = _applications_by_class(
            filters,
            bounds=None,
            test_ids=[avaliacao_key],
        )
        applied_class_ids = list(
            dict.fromkeys(str(a["class_id"]) for a in apps if a.get("class_id"))
        )
        school_ids = _split_ids(filters.get("escola"))
        serie_ids = _split_ids(filters.get("serie"))
        turma_ids = _split_ids(filters.get("turma"))

        escopo = {
            "municipio_id": filters.get("municipio"),
            "school_ids": school_ids or None,
            "school_id": school_ids[0] if len(school_ids) == 1 else None,
            "serie_id": serie_ids[0] if len(serie_ids) == 1 else None,
            "class_id": turma_ids[0] if len(turma_ids) == 1 else None,
            "class_ids": applied_class_ids,
            "nivel": target_level,
        }
        payload = carregar_resultado_escopo(
            [avaliacao_key],
            escopo=escopo,
            alunos=alunos_filtro,
            modalidade="online",
            target_level=target_level,
        )
        return (
            float(payload.indicadores.proficiencia_media or 0.0),
            payload.indicadores.classificacao,
        )

    validos_com_prof = [
        r for r in (results_filtrados or [])
        if getattr(r, "proficiency", None) is not None
    ]
    if not validos_com_prof:
        return 0.0, None

    if mode_all:
        cursos = {
            (course_name_por_aluno.get(str(getattr(r, "student_id", ""))) or "").strip()
            for r in validos_com_prof
        }
        cursos.discard("")
        course_para_calculo = (
            next(iter(cursos)) if len(cursos) == 1 else (default_course or "Anos Iniciais")
        )
        _nota_escopo, media_proficiencia_escopo = hierarchical_mean_grade_and_proficiency(
            validos_com_prof,
            target_level,
            course_name=course_para_calculo,
            subject_name="GERAL",
            has_matematica=has_mat,
        )
        if len(cursos) != 1:
            return float(media_proficiencia_escopo), None
        nivel_classificacao = EvaluationCalculator.determine_classification(
            float(media_proficiencia_escopo),
            course_para_calculo,
            "GERAL",
            has_matematica=has_mat,
        )
        return float(media_proficiencia_escopo), nivel_classificacao

    course_para_calculo = default_course or "Anos Iniciais"
    _nota_escopo, media_proficiencia_escopo = hierarchical_mean_grade_and_proficiency(
        validos_com_prof,
        target_level,
        course_name=course_para_calculo,
        subject_name="GERAL",
        has_matematica=has_mat,
    )
    nivel_classificacao = EvaluationCalculator.determine_classification(
        float(media_proficiencia_escopo),
        course_para_calculo,
        "GERAL",
        has_matematica=has_mat,
    )
    return float(media_proficiencia_escopo), nivel_classificacao


class InseAvaliacaoService:
    """Serviço do relatório INSE x Avaliação."""

    @staticmethod
    def gerar_relatorio(
        form_id: str,
        filters: Dict[str, Any],
        avaliacao_id: str,
        page: int = 1,
        limit: int = 50,
        raca_cor: Optional[str] = None,
        raca_cor_grupo: Optional[str] = None,
        periodo_inicio: Optional[str] = None,
        periodo_fim: Optional[str] = None,
        alunos: str = "todos",
    ) -> Dict[str, Any]:
        """
        Gera o relatório completo INSE x Avaliação.

        ``alunos``: mesmo contrato de Resultados (todos|regular|regular_adap|adap).
        Desempenho via EvaluationResult / ResultadoEscopo. Mantém avaliacao=all e período.
        """
        from app.socioeconomic_forms.services.inse_avaliacao_selection import (
            avaliacao_titulo_relatorio,
            format_periodo_label,
            periodo_bounds,
            resolve_avaliacao_por_aluno,
        )
        from app.socioeconomic_forms.services.unique_response_scope import (
            pick_latest_unique_by_student,
        )

        alunos_filtro = parse_alunos_filtro(alunos)

        form = Form.query.get(form_id)
        if not form:
            raise ValueError("Formulário não encontrado")
        race_question_id = _resolver_question_id_raca(form)

        mode_all = not avaliacao_id or str(avaliacao_id).strip().lower() == "all"
        avaliacao_key = "all" if mode_all else str(avaliacao_id).strip()
        test = None if mode_all else Test.query.get(avaliacao_key)
        if not mode_all and not test:
            raise ValueError("Avaliação não encontrada")

        bounds = periodo_bounds(periodo_inicio, periodo_fim)
        periodo_label = format_periodo_label(periodo_inicio, periodo_fim)

        # 0) Destinatários no escopo territorial, já recortados por alunos.
        total_receberam_formulario = ResultsService.count_recipients_in_scope(
            form_id, filters, alunos=alunos_filtro
        )

        # 1) Respondentes do socioeconômico (período NÃO filtra data de resposta).
        query = ResultsService._build_base_query(form_id, filters)
        results_raw_all = pick_latest_unique_by_student(query.all())

        students_all = [row[2] for row in results_raw_all]
        allowed_ids = {
            str(getattr(s, "id", ""))
            for s in filtrar_alunos_resultado(students_all, alunos_filtro)
            if getattr(s, "id", None)
        }
        results_raw = [
            row for row in results_raw_all
            if str(getattr(row[2], "id", "")) in allowed_ids
        ]

        opcoes_raca_cor = defaultdict(int)
        opcoes_raca_cor_grupo = defaultdict(int)
        raca_por_student = {}
        for row in results_raw:
            response, user, student, school, grade, class_, city = row
            responses_data = response.responses or {}
            race_raw = _extrair_raca_resposta(responses_data, race_question_id)
            raca_por_student[student.id] = race_raw
            opcoes_raca_cor[race_raw or "NaoInformada"] += 1
            opcoes_raca_cor_grupo[_race_group(race_raw)] += 1

        target_raca = _normalize_str(raca_cor)
        target_raca_grupo = _normalize_str(raca_cor_grupo)
        if target_raca or target_raca_grupo:
            results = []
            for row in results_raw:
                response, user, student, school, grade, class_, city = row
                race_raw = raca_por_student.get(student.id)
                group = _race_group(race_raw)
                if target_raca and (race_raw or "") != target_raca:
                    continue
                if target_raca_grupo and group != target_raca_grupo:
                    continue
                results.append(row)
        else:
            results = list(results_raw)

        total_alunos_questionario = len(results)

        total_nao_responderam = max(0, total_receberam_formulario - total_alunos_questionario)
        porcentagem_participacao = round(
            (total_alunos_questionario / total_receberam_formulario * 100), 2
        ) if total_receberam_formulario else 0
        porcentagem_nao_responderam = round(
            (total_nao_responderam / total_receberam_formulario * 100), 2
        ) if total_receberam_formulario else 0

        filtros_out = {
            **filters,
            "alunos": alunos_filtro,
            **({"raca_cor": target_raca} if target_raca else {}),
            **({"raca_cor_grupo": target_raca_grupo} if target_raca_grupo else {}),
            **({"periodo_inicio": periodo_inicio} if periodo_inicio else {}),
            **({"periodo_fim": periodo_fim} if periodo_fim else {}),
            **({"periodo_label": periodo_label} if periodo_label else {}),
            **(
                {"periodo_escopo": "avaliacoes"}
                if (periodo_inicio or periodo_fim)
                else {}
            ),
        }
        avaliacao_titulo = avaliacao_titulo_relatorio(
            avaliacao_key, getattr(test, "title", None) if test else None
        )

        if total_alunos_questionario == 0 and not results_raw:
            empty = InseAvaliacaoService._empty_report(
                form,
                test,
                avaliacao_key,
                filtros_out,
                total_receberam_formulario=total_receberam_formulario,
                total_nao_responderam=total_nao_responderam,
                porcentagem_participacao=porcentagem_participacao,
                porcentagem_nao_responderam=porcentagem_nao_responderam,
                raca_cor=target_raca,
                raca_cor_grupo=target_raca_grupo,
                avaliacao_titulo=avaliacao_titulo,
                alunos=alunos_filtro,
            )
            return empty

        # 2) INSE + mapeamento de prova + EvaluationResult (escopo antes do filtro de raça)
        students_full = [row[2] for row in results_raw]
        students_by_id = {str(s.id): s for s in students_full}
        mapeamento_full = resolve_avaliacao_por_aluno(
            students_full,
            filters,
            avaliacao_id=avaliacao_key,
            bounds=bounds,
        )
        (
            disciplinas_info,
            desempenho_por_aluno,
            course_name_por_aluno,
            results_validos_full,
            has_mat,
        ) = _carregar_proficiencia_por_mapeamento(
            mapeamento_full, students_by_id, alunos=alunos_filtro
        )
        default_course = _course_name_for_test(test) if test else "Anos Iniciais"

        inse_por_aluno = {}
        for row in results_raw:
            response, _user, student, *_rest = row
            sid = str(student.id)
            inse, ok, nivel_num, nivel_label = _calcular_inse_de_respostas(response.responses or {})
            inse_por_aluno[sid] = {
                "valor": inse,
                "nivel": nivel_num,
                "nivel_label": nivel_label,
                "ok": ok,
            }

        metricas_full = []
        for row in results_raw:
            _response, _user, student, *_rest = row
            sid = str(student.id)
            geral = (desempenho_por_aluno.get(sid) or {}).get("geral") or {}
            race_raw = raca_por_student.get(student.id)
            inse_data = inse_por_aluno.get(sid, {})
            metricas_full.append({
                "raca_cor": race_raw or "NaoInformada",
                "inse_nivel": inse_data.get("nivel"),
                "media_proficiencia": geral.get("proficiency"),
                "media_nota": geral.get("grade"),
            })

        comparativos = _build_comparativos(
            metricas_full,
            course_name=default_course,
            has_matematica=has_mat,
        )

        if total_alunos_questionario == 0:
            empty = InseAvaliacaoService._empty_report(
                form,
                test,
                avaliacao_key,
                filtros_out,
                total_receberam_formulario=total_receberam_formulario,
                total_nao_responderam=total_nao_responderam,
                porcentagem_participacao=porcentagem_participacao,
                porcentagem_nao_responderam=porcentagem_nao_responderam,
                raca_cor=target_raca,
                raca_cor_grupo=target_raca_grupo,
                avaliacao_titulo=avaliacao_titulo,
                alunos=alunos_filtro,
            )
            empty["disciplinas_avaliacao"] = disciplinas_info
            empty.update(comparativos)
            return empty

        # 3) Agregados do escopo FILTRADO (raça/cor)
        student_ids = [str(row[2].id) for row in results]
        student_ids_set = set(student_ids)
        distribuicao_inse = {i: {"quantidade": 0, "porcentagem": 0.0} for i in range(1, 9)}
        soma_inse = 0.0
        count_inse_valido = 0

        for sid in student_ids:
            inse_data = inse_por_aluno.get(sid, {})
            nivel_num = inse_data.get("nivel")
            if nivel_num is not None:
                distribuicao_inse[nivel_num]["quantidade"] += 1
            if inse_data.get("ok") and nivel_num is not None:
                soma_inse += float(inse_data.get("valor") or 0)
                count_inse_valido += 1

        for i in range(1, 9):
            qtd = distribuicao_inse[i]["quantidade"]
            distribuicao_inse[i]["porcentagem"] = round(
                (qtd / total_alunos_questionario * 100), 2
            ) if total_alunos_questionario else 0

        inse_medio = (soma_inse / count_inse_valido) if count_inse_valido else 0.0

        results_filtrados = [
            r for r in results_validos_full
            if str(getattr(r, "student_id", "")) in student_ids_set
        ]
        target_level = _target_level_from_filters(filters)
        media_proficiencia_escopo, nivel_classificacao_escopo = (
            _calcular_proficiencia_e_classificacao_card(
                mode_all=mode_all,
                avaliacao_key=avaliacao_key,
                filters=filters,
                alunos_filtro=alunos_filtro,
                target_raca=target_raca,
                target_raca_grupo=target_raca_grupo,
                bounds=bounds,
                results_filtrados=results_filtrados,
                course_name_por_aluno=course_name_por_aluno,
                default_course=default_course,
                has_mat=has_mat,
                target_level=target_level,
            )
        )

        total_com_prova = 0
        total_questionario_e_prova = 0
        classificacoes = defaultdict(int)
        for student_id in student_ids:
            if mapeamento_full.get(student_id) is not None:
                total_com_prova += 1
            desempenho = desempenho_por_aluno.get(student_id) or {}
            geral = desempenho.get("geral") or {}
            if geral.get("proficiency") is not None or (desempenho.get("disciplinas") or {}):
                total_questionario_e_prova += 1
            bucket = _classification_bucket_key(geral.get("classification"))
            if bucket:
                classificacoes[bucket] += 1

        total_class = sum(classificacoes.values())
        distribuicao_proficiencia = {
            "abaixo_do_basico": classificacoes["abaixo_do_basico"],
            "basico": classificacoes["basico"],
            "adequado": classificacoes["adequado"],
            "avancado": classificacoes["avancado"],
            "abaixo_do_basico_porcentagem": round(
                (classificacoes["abaixo_do_basico"] / total_class * 100), 2
            ) if total_class else 0,
            "basico_porcentagem": round(
                (classificacoes["basico"] / total_class * 100), 2
            ) if total_class else 0,
            "adequado_porcentagem": round(
                (classificacoes["adequado"] / total_class * 100), 2
            ) if total_class else 0,
            "avancado_porcentagem": round(
                (classificacoes["avancado"] / total_class * 100), 2
            ) if total_class else 0,
        }

        # 4) Lista de alunos (paginada)
        start = (page - 1) * limit
        end = start + limit
        rows_paginados = results[start:end]
        alunos_lista = []

        for row in rows_paginados:
            response, user, student, school, grade, class_, city = row
            sid = str(student.id)
            desempenho = desempenho_por_aluno.get(sid) or {}
            disc_map = desempenho.get("disciplinas") or {}
            geral = desempenho.get("geral") or {}
            inse_data = inse_por_aluno.get(sid, {})
            mapa = mapeamento_full.get(sid)
            course_name = course_name_por_aluno.get(sid, default_course)

            disciplinas_aluno = []
            for disc in disciplinas_info:
                disc_id = disc["id"]
                d = disc_map.get(disc_id) or {}
                if d and d.get("proficiency") is not None:
                    proficiencia_val = _format_decimal(d.get("proficiency"))
                    nota_val = _format_decimal(d.get("grade")) if d.get("grade") is not None else None
                    classificacao_val = d.get("classification")
                else:
                    proficiencia_val = None
                    nota_val = None
                    classificacao_val = None
                disciplinas_aluno.append({
                    "id": disc_id,
                    "nome": disc["nome"],
                    "proficiencia": proficiencia_val,
                    "nota": nota_val,
                    "nivel_proficiencia": classificacao_val,
                })

            media_prof = geral.get("proficiency")
            media_nota = geral.get("grade")
            classificacao_principal = geral.get("classification")
            if media_prof is None and disciplinas_aluno:
                profs = [d["proficiencia"] for d in disciplinas_aluno if d.get("proficiencia") is not None]
                if profs:
                    media_prof = sum(profs) / len(profs)
                    media_nota = EvaluationCalculator.calculate_grade(
                        float(media_prof),
                        course_name or "Anos Iniciais",
                        "GERAL",
                        has_matematica=has_mat,
                    )
                    classificacao_principal = EvaluationCalculator.determine_classification(
                        float(media_prof),
                        course_name or "Anos Iniciais",
                        "GERAL",
                        has_matematica=has_mat,
                    )

            alunos_lista.append({
                "id": str(user.id),
                "student_id": sid,
                "nome_completo": (user.name or student.name or "").strip() or "—",
                "disciplinas": disciplinas_aluno,
                "proficiencia_media": _format_decimal(media_prof) if media_prof is not None else None,
                "nota": _format_decimal(media_nota) if media_nota is not None else None,
                "nivel_proficiencia": classificacao_principal,
                "inse_valor": _format_decimal(inse_data.get("valor", 0)),
                "inse_nivel": inse_data.get("nivel"),
                "inse_nivel_label": inse_data.get("nivel_label", ""),
                "raca_cor": raca_por_student.get(student.id),
                "raca_cor_grupo": _race_group(raca_por_student.get(student.id)),
                "avaliacao_usada": (
                    {
                        "id": mapa.get("display_test_id"),
                        "titulo": mapa.get("display_title"),
                        "data_aplicacao": mapa.get("data_aplicacao"),
                    }
                    if mapa
                    else None
                ),
            })

        return {
            "formId": form.id,
            "formTitle": form.title,
            "avaliacaoId": avaliacao_key,
            "avaliacaoTitulo": avaliacao_titulo,
            "filtros": filtros_out,
            "filtros_aplicados": {"alunos": alunos_filtro},
            "filtros_alunos_opcoes": list(ALUNOS_FILTROS),
            "resumo": {
                "total_receberam_formulario": total_receberam_formulario,
                "total_alunos_questionario": total_alunos_questionario,
                "total_nao_responderam": total_nao_responderam,
                "porcentagem_participacao": porcentagem_participacao,
                "porcentagem_nao_responderam": porcentagem_nao_responderam,
                "total_com_prova": total_com_prova,
                "total_questionario_e_prova": total_questionario_e_prova,
                "media_proficiencia_escopo": _format_decimal(media_proficiencia_escopo),
                "nivel_classificacao": nivel_classificacao_escopo,
                "inse_medio": _format_decimal(inse_medio),
                "participacao_numerador_label": "Responderam o questionário",
                "participacao_denominador_label": "Receberam o formulário",
                "prova_escopo_label": "Têm prova no recorte (regular + ADAP 1/2)",
            },
            "distribuicao_inse": {
                str(i): {
                    "nivel": i,
                    "label": NIVEIS_INSE_LABELS.get(i, ""),
                    "descricao": NIVEIS_INSE_DESCRICOES.get(i, ""),
                    "quantidade": distribuicao_inse[i]["quantidade"],
                    "porcentagem": distribuicao_inse[i]["porcentagem"],
                }
                for i in range(1, 9)
            },
            "distribuicao_proficiencia": distribuicao_proficiencia,
            "opcoes_raca_cor": {
                "categorias": [{"valor": k, "quantidade": v} for k, v in sorted(opcoes_raca_cor.items(), key=lambda x: x[0])],
                "grupos": [{"valor": k, "quantidade": v} for k, v in sorted(opcoes_raca_cor_grupo.items(), key=lambda x: x[0])],
            },
            "disciplinas_avaliacao": disciplinas_info,
            "alunos": {
                "data": alunos_lista,
                "pagination": {
                    "page": page,
                    "limit": limit,
                    "total": total_alunos_questionario,
                    "totalPages": (total_alunos_questionario + limit - 1) // limit if limit > 0 else 0,
                },
            },
            **comparativos,
        }

    @staticmethod
    def _empty_report(
        form: Form,
        test: Optional[Test],
        avaliacao_id: str,
        filters: Dict[str, Any],
        total_receberam_formulario: int = 0,
        total_nao_responderam: int = 0,
        porcentagem_participacao: float = 0.0,
        porcentagem_nao_responderam: float = 0.0,
        raca_cor: Optional[str] = None,
        raca_cor_grupo: Optional[str] = None,
        avaliacao_titulo: Optional[str] = None,
        alunos: str = "todos",
    ) -> Dict[str, Any]:
        from app.socioeconomic_forms.services.inse_avaliacao_selection import (
            avaliacao_titulo_relatorio,
        )

        alunos_filtro = parse_alunos_filtro(alunos)
        if test is not None and avaliacao_id and str(avaliacao_id).lower() != "all":
            disciplinas_info = _disciplinas_da_avaliacao(test)
        else:
            disciplinas_info = []
        titulo = avaliacao_titulo or avaliacao_titulo_relatorio(
            avaliacao_id, getattr(test, "title", None) if test else None
        )
        return {
            "formId": form.id,
            "formTitle": form.title,
            "avaliacaoId": avaliacao_id,
            "avaliacaoTitulo": titulo,
            "filtros": {
                **(filters or {}),
                "alunos": alunos_filtro,
                **({"raca_cor": raca_cor} if raca_cor else {}),
                **({"raca_cor_grupo": raca_cor_grupo} if raca_cor_grupo else {}),
            },
            "filtros_aplicados": {"alunos": alunos_filtro},
            "filtros_alunos_opcoes": list(ALUNOS_FILTROS),
            "resumo": {
                "total_receberam_formulario": total_receberam_formulario,
                "total_alunos_questionario": 0,
                "total_nao_responderam": total_nao_responderam,
                "porcentagem_participacao": porcentagem_participacao,
                "porcentagem_nao_responderam": porcentagem_nao_responderam,
                "total_com_prova": 0,
                "total_questionario_e_prova": 0,
                "media_proficiencia_escopo": 0.0,
                "nivel_classificacao": None,
                "inse_medio": 0.0,
                "participacao_numerador_label": "Responderam o questionário",
                "participacao_denominador_label": "Receberam o formulário",
                "prova_escopo_label": "Têm prova no recorte (regular + ADAP 1/2)",
            },
            "distribuicao_inse": {
                str(i): {
                    "nivel": i,
                    "label": NIVEIS_INSE_LABELS.get(i, ""),
                    "descricao": NIVEIS_INSE_DESCRICOES.get(i, ""),
                    "quantidade": 0,
                    "porcentagem": 0.0,
                }
                for i in range(1, 9)
            },
            "distribuicao_proficiencia": {
                "abaixo_do_basico": 0, "basico": 0, "adequado": 0, "avancado": 0,
                "abaixo_do_basico_porcentagem": 0, "basico_porcentagem": 0,
                "adequado_porcentagem": 0, "avancado_porcentagem": 0,
            },
            "opcoes_raca_cor": {"categorias": [], "grupos": []},
            "disciplinas_avaliacao": disciplinas_info,
            "alunos": {"data": [], "pagination": {"page": 1, "limit": 50, "total": 0, "totalPages": 0}},
            **_empty_comparativos(),
        }


# Compatibilidade com imports antigos
InseSaebService = InseAvaliacaoService
