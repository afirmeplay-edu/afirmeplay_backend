# -*- coding: utf-8 -*-
"""Ranking Municipal por Turma e por Escola — orquestração somente leitura.

Não recalcula fórmulas: reutiliza ResultadoEscopo, hierarchical_mean,
EvaluationComparisonService._calculate_evolution_percentage e professores_por_turma.
Posição: competição (1º, 1º, 3º).
"""
from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.alunos_resultado_filtro import parse_alunos_filtro
from app.services.evaluation_comparison_service import EvaluationComparisonService
from app.services.professores_turma import professores_por_turma
from app.services.resultado_escopo import carregar as carregar_resultado_escopo
from app.utils.decimal_helpers import round_to_two_decimals
from app.utils.school_equal_weight_means import hierarchical_mean_grade_and_proficiency


def competition_rank(rows: List[Dict[str, Any]], score_key: str) -> List[Dict[str, Any]]:
    """Empate preservado: 1º, 1º, 3º (não dense 1º, 1º, 2º)."""
    out: List[Dict[str, Any]] = []
    prev = object()
    pos = 0
    for i, row in enumerate(rows, start=1):
        score = row.get(score_key)
        if score != prev:
            pos = i
            prev = score
        out.append({**row, "posicao": pos})
    return out


def _taxa(part: Optional[int], mat: Optional[int]) -> Optional[float]:
    """Taxa crua (sem arredondar). Tela e PDF formatam na exibição."""
    if mat is None or mat == 0:
        return None
    return 100.0 * float(part or 0) / float(mat)


def _var_pp_from_counts(
    comp1: Optional[int],
    mat1: Optional[int],
    comp2: Optional[int],
    mat2: Optional[int],
) -> Optional[float]:
    """Variação em p.p.: diferença das taxas cruas; arredonda só no final."""
    if mat1 is None or mat1 == 0 or mat2 is None or mat2 == 0:
        return None
    t1 = 100.0 * float(comp1 or 0) / float(mat1)
    t2 = 100.0 * float(comp2 or 0) / float(mat2)
    return round_to_two_decimals(t2 - t1)


def _var_nota(n1: Optional[float], n2: Optional[float]) -> Optional[float]:
    if n1 is None or n2 is None:
        return None
    return EvaluationComparisonService._calculate_evolution_percentage(float(n1), float(n2))[
        "percentage"
    ]


MSG_CARTAO_INDISPONIVEL = (
    "Origem cartão-resposta ainda não está disponível neste relatório. "
    "Use Avalia online."
)
MSG_ORDEM_AVALIACOES = "A avaliação inicial deve ser anterior à final."


def _parse_sort_datetime(value: Any) -> Optional[Any]:
    """Normaliza data de aplicação (texto ISO/datetime) ou created_at para comparação."""
    if value is None:
        return None
    if hasattr(value, "year") and hasattr(value, "month"):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        from dateutil import parser as date_parser

        return date_parser.parse(text[:32] if len(text) > 32 else text)
    except Exception:
        return None


def _instrument_sort_at(meta_row: Optional[Dict[str, Any]]) -> Optional[Any]:
    """Mesma regra da Evolução: data de aplicação; created_at só se não houver."""
    if not meta_row:
        return None
    app = _parse_sort_datetime(meta_row.get("data_aplicacao"))
    if app is not None:
        return app
    return _parse_sort_datetime(meta_row.get("created_at"))


def _max_sort_at(
    ids: Sequence[str], meta: Dict[str, Dict[str, Any]]
) -> Optional[Any]:
    """Data mais recente entre os instrumentos da edição (aplicação → created_at)."""
    best = None
    for iid in ids or []:
        ca = _instrument_sort_at(meta.get(str(iid)))
        if ca is None:
            continue
        if best is None or ca > best:
            best = ca
    return best


def _assert_ordem_avaliacoes(
    edicao_inicial_ids: Sequence[str],
    edicao_final_ids: Sequence[str],
    instrument_meta: Dict[str, Dict[str, Any]],
) -> None:
    d1 = _max_sort_at(edicao_inicial_ids, instrument_meta)
    d2 = _max_sort_at(edicao_final_ids, instrument_meta)
    if d1 is not None and d2 is not None and d1 > d2:
        raise ValueError(MSG_ORDEM_AVALIACOES)


def _grade_rows(
    rows: Sequence[Any],
    level: str,
    *,
    course_name: str,
    has_matematica: Optional[bool],
) -> Tuple[Optional[float], Optional[float]]:
    if not rows:
        return None, None
    nota, prof = hierarchical_mean_grade_and_proficiency(
        rows,
        level,
        course_name=course_name,
        subject_name="GERAL",
        has_matematica=has_matematica,
    )
    return round_to_two_decimals(nota), round_to_two_decimals(prof)


def _normalize_merged(results: Sequence[Any], class_meta: Dict[str, Dict[str, Any]]) -> List[Any]:
    out = []
    for r in results or []:
        cid = str(getattr(r, "class_id_snapshot", None) or "")
        if cid not in class_meta:
            continue
        sid = str(getattr(r, "school_id_snapshot", None) or "") or class_meta[cid]["school_id"]
        out.append(
            SimpleNamespace(
                student_id=getattr(r, "student_id", None),
                proficiency=getattr(r, "proficiency", None),
                grade=getattr(r, "grade", None),
                class_id_snapshot=cid,
                school_id_snapshot=sid,
                grade_id_snapshot=getattr(r, "grade_id_snapshot", None),
                subject_results=getattr(r, "subject_results", None)
                or getattr(r, "proficiency_by_subject", None),
                proficiency_by_subject=getattr(r, "proficiency_by_subject", None)
                or getattr(r, "subject_results", None),
            )
        )
    return out


def _part_from_censo(censo: Any, *, grupo: bool) -> Dict[str, Any]:
    """Participação municipal e por turma via campos_participacao / AgregadoCenso."""
    from app.services.participation_census import campos_participacao

    if censo is None:
        return {
            "matriculados": 0,
            "completos": 0,
            "percentual": 0.0,
            "por_turma": {},
        }
    campos = campos_participacao(censo, grupo=grupo)
    # O censo agrega por (escola, série, turma). O mesmo turma_id pode aparecer
    # mais de uma vez (ex.: escola_id nulo vs preenchido) — soma as fatias.
    por_turma: Dict[str, Dict[str, int]] = {}
    for item in getattr(censo, "por_turma", ()) or ():
        tid = str(getattr(item, "turma_id", None) or "")
        if not tid:
            continue
        if grupo:
            presentes = int(getattr(item, "presentes_completos", 0) or 0)
        else:
            presentes = int(getattr(item, "presentes_pelo_menos_uma", 0) or 0)
        slot = por_turma.setdefault(tid, {"matriculados": 0, "completos": 0})
        slot["matriculados"] += int(getattr(item, "matriculados", 0) or 0)
        slot["completos"] += presentes
    return {
        "matriculados": int(campos.get("total_alunos") or 0),
        "completos": int(campos.get("alunos_participantes") or 0),
        "percentual": float(campos.get("percentual_comparecimento") or 0.0),
        "por_turma": por_turma,
    }


def _payload_to_edition(payload: Any) -> Dict[str, Any]:
    meta = payload.metadados or {}
    censo = meta.get("censo")
    grupo = bool(meta.get("grupo"))
    if censo is None and getattr(payload, "contexto", None):
        # fallback: grupo pelo nº de instrumentos
        ids = getattr(payload.contexto, "test_ids", None) or []
        grupo = len(list(ids)) > 1
    part = _part_from_censo(censo, grupo=grupo)
    # Preferir totais do censo oficial; senão os do card de participação do payload
    matriculados = part["matriculados"] or int(payload.participacao.matriculados or 0)
    completos = part["completos"] or int(payload.participacao.avaliados or 0)
    return {
        "payload": payload,
        "course_name": meta.get("course_name") or "Anos Iniciais",
        "has_matematica": meta.get("has_matematica"),
        "matriculados": matriculados,
        "completos": completos,
        "percentual": part["percentual"]
        if part["matriculados"]
        else float(payload.participacao.percentual or 0),
        "por_turma": part["por_turma"],
        "nota": float(payload.indicadores.nota)
        if list(payload.resultados or [])
        else None,
        "proficiencia": float(payload.indicadores.proficiencia_media)
        if list(payload.resultados or [])
        else None,
        "resultados": list(payload.resultados or []),
    }


def _load_edition_online(
    test_ids: Sequence[str],
    *,
    municipio_id: str,
    serie_id: str,
    class_ids: Sequence[str],
    alunos: str,
) -> Dict[str, Any]:
    payload = carregar_resultado_escopo(
        list(test_ids),
        escopo={
            "municipio_id": municipio_id,
            "serie_id": serie_id,
            "class_ids": list(class_ids),
        },
        alunos=alunos,
        modalidade="online",
        target_level="municipio",
    )
    return _payload_to_edition(payload)


def _load_edition_cartao(
    gabarito_ids: Sequence[str],
    *,
    municipio_id: str,
    serie_id: str,
    class_ids: Sequence[str],
    alunos: str,
) -> Dict[str, Any]:
    """Mesmo pré-carregamento das telas de Resultados cartão → ResultadoEscopo."""
    from app.routes.answer_sheet_routes import _load_cartao_roster_and_results
    from app.services.participation_census_shadow import montar_censo_cartao

    students_by_id: Dict[str, Any] = {}
    results: List[Any] = []
    links: List[Any] = []
    for gid in gabarito_ids:
        res, alunos_roster = _load_cartao_roster_and_results(
            str(gid),
            list(class_ids),
            None,
            alunos,
            somente_corrigidos=False,
        )
        for st in alunos_roster or []:
            sid = str(getattr(st, "id", "") or "")
            if sid:
                students_by_id[sid] = st
        results.extend(list(res or []))
        for cid in class_ids:
            links.append(SimpleNamespace(class_id=cid, gabarito_id=str(gid)))

    students = list(students_by_id.values())
    censo = montar_censo_cartao(
        municipio_id=municipio_id,
        universo=alunos,
        gabarito_ids=[str(g) for g in gabarito_ids],
        alunos=students,
        class_links=links,
        resultados=results,
        class_ids_permitidos=list(class_ids),
    )
    payload = carregar_resultado_escopo(
        list(gabarito_ids),
        escopo={
            "municipio_id": municipio_id,
            "serie_id": serie_id,
            "class_ids": list(class_ids),
            "_preloaded": {
                "students": students,
                "results": results,
                "censo": censo,
            },
        },
        alunos=alunos,
        modalidade="cartao",
        target_level="municipio",
    )
    return _payload_to_edition(payload)


def _load_edition(
    test_ids: Sequence[str],
    *,
    municipio_id: str,
    serie_id: str,
    class_ids: Sequence[str],
    alunos: str,
    modalidade: str,
) -> Dict[str, Any]:
    if modalidade == "online":
        return _load_edition_online(
            test_ids,
            municipio_id=municipio_id,
            serie_id=serie_id,
            class_ids=class_ids,
            alunos=alunos,
        )
    if modalidade == "cartao":
        return _load_edition_cartao(
            test_ids,
            municipio_id=municipio_id,
            serie_id=serie_id,
            class_ids=class_ids,
            alunos=alunos,
        )
    raise ValueError("origem inválida: use online ou cartao")


def _uf_from_state(state: Optional[str]) -> str:
    if not state:
        return ""
    s = str(state).strip()
    if len(s) == 2:
        return s.upper()
    # Nome completo → sigla comum
    mapa = {
        "acre": "AC",
        "alagoas": "AL",
        "amapa": "AP",
        "amapá": "AP",
        "amazonas": "AM",
        "bahia": "BA",
        "ceara": "CE",
        "ceará": "CE",
        "distrito federal": "DF",
        "espirito santo": "ES",
        "espírito santo": "ES",
        "goias": "GO",
        "goiás": "GO",
        "maranhao": "MA",
        "maranhão": "MA",
        "mato grosso": "MT",
        "mato grosso do sul": "MS",
        "minas gerais": "MG",
        "para": "PA",
        "pará": "PA",
        "paraiba": "PB",
        "paraíba": "PB",
        "parana": "PR",
        "paraná": "PR",
        "pernambuco": "PE",
        "piaui": "PI",
        "piauí": "PI",
        "rio de janeiro": "RJ",
        "rio grande do norte": "RN",
        "rio grande do sul": "RS",
        "rondonia": "RO",
        "rondônia": "RO",
        "roraima": "RR",
        "santa catarina": "SC",
        "sao paulo": "SP",
        "são paulo": "SP",
        "sergipe": "SE",
        "tocantins": "TO",
    }
    return mapa.get(s.lower(), s)


def _instrument_labels(ids: Sequence[str], origem: str) -> List[str]:
    """Uma consulta em lote — preserva a ordem dos ids."""
    id_list = [str(i) for i in ids if i]
    if not id_list:
        return []
    by_id: Dict[str, str] = {}
    if origem == "cartao":
        from app.models.answerSheetGabarito import AnswerSheetGabarito

        for g in AnswerSheetGabarito.query.filter(
            AnswerSheetGabarito.id.in_(id_list)
        ).all():
            by_id[str(g.id)] = (g.title or "").strip()
    else:
        from app.models.test import Test

        for t in Test.query.filter(Test.id.in_(id_list)).all():
            by_id[str(t.id)] = (t.title or "").strip()
    return [by_id.get(i, i) for i in id_list]


def _edition_display_name(labels: Sequence[str]) -> str:
    """Agrupa LP/MAT no mesmo nome de edição quando compartilham o prefixo."""
    clean = [x for x in labels if x]
    if not clean:
        return ""
    if len(clean) == 1:
        return clean[0]
    # Ex.: "1º ANO LP — Diagnóstico" / "1º ANO MAT — Diagnóstico" → um rótulo
    parts = []
    for lab in clean:
        for sep in (" — ", " - ", " – "):
            if sep in lab:
                parts.append(lab.split(sep, 1)[-1].strip())
                break
        else:
            parts.append(lab)
    if len(set(parts)) == 1:
        # Extrai prefixo comum antes de LP/MAT
        base = clean[0]
        for token in (" LP", " MAT", " Língua", " Matem"):
            idx = base.upper().find(token.upper())
            if idx > 0:
                prefix = base[:idx].strip(" -—–/")
                suf = parts[0]
                return f"{prefix} LP/MAT — {suf}" if prefix else f"LP/MAT — {suf}"
        return f"{clean[0]} / {clean[1]}"
    return " / ".join(clean)


def _disciplinas_label(course_name: str, has_matematica: Optional[bool]) -> str:
    if has_matematica is False:
        return "Língua Portuguesa"
    # Anos iniciais / padrão do relatório
    return "Língua Portuguesa e Matemática"


def _load_instrument_meta(
    ids: Sequence[str], origem: str
) -> Dict[str, Dict[str, Any]]:
    """id → {title, created_at, data_aplicacao} — data_aplicacao = min(ClassTest.application), como na Evolução."""
    id_list = [str(i) for i in ids if i]
    out: Dict[str, Dict[str, Any]] = {}
    if not id_list:
        return out
    if origem == "cartao":
        from app.models.answerSheetGabarito import AnswerSheetGabarito

        for g in AnswerSheetGabarito.query.filter(
            AnswerSheetGabarito.id.in_(id_list)
        ).all():
            out[str(g.id)] = {
                "title": (g.title or "").strip(),
                "created_at": getattr(g, "created_at", None),
                "data_aplicacao": getattr(g, "created_at", None),
            }
    else:
        from sqlalchemy import func

        from app.models.classTest import ClassTest
        from app.models.test import Test

        for t in Test.query.filter(Test.id.in_(id_list)).all():
            out[str(t.id)] = {
                "title": (t.title or "").strip(),
                "created_at": getattr(t, "created_at", None),
                "data_aplicacao": None,
            }
        # Mesma fonte da Evolução: min(ClassTest.application) por prova.
        rows = (
            ClassTest.query.with_entities(
                ClassTest.test_id,
                func.min(ClassTest.application).label("data_aplicacao"),
            )
            .filter(ClassTest.test_id.in_(id_list))
            .group_by(ClassTest.test_id)
            .all()
        )
        for test_id, data_app in rows:
            slot = out.setdefault(
                str(test_id),
                {"title": "", "created_at": None, "data_aplicacao": None},
            )
            slot["data_aplicacao"] = data_app
    return out


def _build_cabecalho(
    *,
    municipio_id: str,
    serie_nome: str,
    origem: str,
    alunos: str,
    edicao_inicial_ids: Sequence[str],
    edicao_final_ids: Sequence[str],
    course_name: str,
    has_matematica: Optional[bool],
    city: Any = None,
    instrument_meta: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    from app.models.city import City

    if city is None:
        city = City.query.get(municipio_id)
    municipio_nome = (city.name if city else "") or ""
    uf = _uf_from_state(city.state if city else None)

    all_ids = list(edicao_inicial_ids) + list(edicao_final_ids)
    meta = instrument_meta if instrument_meta is not None else _load_instrument_meta(
        all_ids, origem
    )
    labels_1 = [
        (meta.get(str(i), {}).get("title") or str(i)).strip()
        for i in edicao_inicial_ids
        if i
    ]
    labels_2 = [
        (meta.get(str(i), {}).get("title") or str(i)).strip()
        for i in edicao_final_ids
        if i
    ]
    nome_1 = _edition_display_name(labels_1)
    nome_2 = _edition_display_name(labels_2)

    ano = None
    for iid in list(edicao_final_ids) + list(edicao_inicial_ids):
        ca = _instrument_sort_at(meta.get(str(iid)))
        if ca is not None:
            try:
                ano = int(ca.year)
                break
            except Exception:
                pass
    if ano is None:
        from datetime import datetime

        ano = datetime.utcnow().year

    origem_label = "Avalia online" if origem == "online" else "Cartão-resposta"
    alunos_label = {
        "regular_adap": "Regular + ADAP",
        "regular": "Regular",
        "adap": "ADAP",
        "todos": "Todos (exceto ADAP 3)",
    }.get(alunos, alunos)

    return {
        "municipio": municipio_nome,
        "municipio_id": municipio_id,
        "uf": uf,
        "serie": serie_nome,
        "ano": ano,
        "disciplinas": _disciplinas_label(course_name or "", has_matematica),
        "avaliacao_inicial": nome_1,
        "avaliacao_final": nome_2,
        "avaliacao_inicial_itens": labels_1,
        "avaliacao_final_itens": labels_2,
        "origem": origem,
        "origem_label": origem_label,
        "alunos": alunos,
        "alunos_label": alunos_label,
    }


class MunicipalTurmaEscolaRankingService:
    """Junta dados das funções oficiais; ordena; define posição."""

    @staticmethod
    def build(
        *,
        municipio_id: str,
        serie_id: str,
        origem: str,
        edicao_inicial_ids: Sequence[str],
        edicao_final_ids: Sequence[str],
        alunos: str = "regular_adap",
    ) -> Dict[str, Any]:
        from app.models.studentClass import Class
        from app.models.school import School
        from app.models.grades import Grade

        origem_norm = (origem or "online").strip().lower()
        if origem_norm == "cartao":
            raise ValueError(MSG_CARTAO_INDISPONIVEL)
        if origem_norm != "online":
            raise ValueError("origem inválida: use online")
        if not edicao_inicial_ids or not edicao_final_ids:
            raise ValueError("edicao_inicial e edicao_final são obrigatórias")
        if set(edicao_inicial_ids) & set(edicao_final_ids):
            raise ValueError("edições inicial e final não podem compartilhar instrumentos")

        alunos_filtro = parse_alunos_filtro(alunos)

        from app.models.city import City

        grade = Grade.query.get(serie_id)
        if not grade:
            raise ValueError("série não encontrada")
        city = City.query.get(municipio_id)
        instrument_meta = _load_instrument_meta(
            list(edicao_inicial_ids) + list(edicao_final_ids), origem_norm
        )
        _assert_ordem_avaliacoes(
            edicao_inicial_ids, edicao_final_ids, instrument_meta
        )

        # Turmas + escolas numa ida (School só para filtro/ordem; nomes no mapa).
        rows = (
            Class.query.filter(Class.grade_id == serie_id)
            .join(School, School.id == Class.school_id)
            .filter(School.city_id == municipio_id)
            .order_by(School.name, Class.name, Class.shift)
            .all()
        )
        school_ids = list({str(c.school_id) for c in rows})
        schools = {
            str(s.id): s.name
            for s in (
                School.query.filter(School.id.in_(school_ids)).all() if school_ids else []
            )
        }
        classes = [
            {
                "class_id": str(c.id),
                "turma": c.name,
                "turno": getattr(c, "shift", None),
                "school_id": str(c.school_id),
                "escola": schools.get(str(c.school_id), "") or "",
            }
            for c in rows
        ]

        class_ids = [c["class_id"] for c in classes]
        class_meta = {c["class_id"]: c for c in classes}
        by_school: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for c in classes:
            by_school[c["school_id"]].append(c)

        # Professores: uma consulta em lote (antes das cargas pesadas).
        profs = professores_por_turma(class_ids)

        ed1 = _load_edition(
            edicao_inicial_ids,
            municipio_id=municipio_id,
            serie_id=serie_id,
            class_ids=class_ids,
            alunos=alunos_filtro,
            modalidade=origem_norm,
        )
        ed2 = _load_edition(
            edicao_final_ids,
            municipio_id=municipio_id,
            serie_id=serie_id,
            class_ids=class_ids,
            alunos=alunos_filtro,
            modalidade=origem_norm,
        )

        merged1 = _normalize_merged(ed1["resultados"], class_meta)
        merged2 = _normalize_merged(ed2["resultados"], class_meta)

        # Participação: censo já montado no ResultadoEscopo.carregar + campos_participacao
        part_turma_1 = dict(ed1.get("por_turma") or {})
        part_turma_2 = dict(ed2.get("por_turma") or {})
        for c in classes:
            part_turma_1.setdefault(c["class_id"], {"matriculados": 0, "completos": 0})
            part_turma_2.setdefault(c["class_id"], {"matriculados": 0, "completos": 0})

        by_c1: Dict[str, List[Any]] = defaultdict(list)
        by_c2: Dict[str, List[Any]] = defaultdict(list)
        by_s1: Dict[str, List[Any]] = defaultdict(list)
        by_s2: Dict[str, List[Any]] = defaultdict(list)
        for r in merged1:
            by_c1[r.class_id_snapshot].append(r)
            by_s1[r.school_id_snapshot].append(r)
        for r in merged2:
            by_c2[r.class_id_snapshot].append(r)
            by_s2[r.school_id_snapshot].append(r)

        course1, has1 = ed1["course_name"], ed1["has_matematica"]
        course2, has2 = ed2["course_name"], ed2["has_matematica"]
        if has1 is None:
            has1 = True
        if has2 is None:
            has2 = True

        turmas_rows = []
        excecoes = []
        for c in classes:
            cid = c["class_id"]
            n1, pr1 = _grade_rows(by_c1.get(cid, []), "turma", course_name=course1, has_matematica=has1)
            n2, pr2 = _grade_rows(by_c2.get(cid, []), "turma", course_name=course2, has_matematica=has2)
            m1 = part_turma_1[cid]["matriculados"]
            c1 = part_turma_1[cid]["completos"]
            m2 = part_turma_2[cid]["matriculados"]
            c2 = part_turma_2[cid]["completos"]
            t1, t2 = _taxa(c1, m1), _taxa(c2, m2)
            if n1 is None and n2 is not None:
                excecoes.append(
                    {
                        "tipo": "sem_nota_inicial",
                        "class_id": cid,
                        "escola": c["escola"],
                        "turma": c["turma"],
                    }
                )
            if n2 is None and (n1 is not None or m1 or m2):
                excecoes.append(
                    {
                        "tipo": "sem_nota_final",
                        "class_id": cid,
                        "escola": c["escola"],
                        "turma": c["turma"],
                    }
                )
            turmas_rows.append(
                {
                    "class_id": cid,
                    "school_id": c["school_id"],
                    "escola": c["escola"],
                    "serie": grade.name,
                    "turma": c["turma"],
                    "turno": c.get("turno"),
                    "serie_turma": f"{grade.name} / {c['turma']}",
                    "professores": [p["name"] for p in profs.get(cid, [])],
                    "matriculados_1": m1,
                    "matriculados_2": m2,
                    "completos_1": c1,
                    "completos_2": c2,
                    "taxa_1": t1,
                    "taxa_2": t2,
                    "var_participacao_pp": _var_pp_from_counts(c1, m1, c2, m2),
                    "nota_1": n1,
                    "nota_2": n2,
                    "proficiencia_1": pr1,
                    "proficiencia_2": pr2,
                    "var_nota_pct": _var_nota(n1, n2),
                }
            )

        com_final = [r for r in turmas_rows if r["nota_2"] is not None]
        sem_final = [r for r in turmas_rows if r["nota_2"] is None]
        com_final = sorted(
            com_final,
            key=lambda r: (-float(r["nota_2"]), r["escola"] or "", r["turma"] or ""),
        )
        ranking_turmas = competition_rank(com_final, "nota_2") + [
            {**r, "posicao": None} for r in sem_final
        ]

        escolas_rows = []
        for sid, clist in by_school.items():
            n1, pr1 = _grade_rows(by_s1.get(sid, []), "serie", course_name=course1, has_matematica=has1)
            n2, pr2 = _grade_rows(by_s2.get(sid, []), "serie", course_name=course2, has_matematica=has2)
            m1 = sum(part_turma_1[c["class_id"]]["matriculados"] for c in clist)
            c1 = sum(part_turma_1[c["class_id"]]["completos"] for c in clist)
            m2 = sum(part_turma_2[c["class_id"]]["matriculados"] for c in clist)
            c2 = sum(part_turma_2[c["class_id"]]["completos"] for c in clist)
            t1, t2 = _taxa(c1, m1), _taxa(c2, m2)
            letras = sorted({c["turma"] for c in clist if c.get("turma")})
            escolas_rows.append(
                {
                    "school_id": sid,
                    "escola": clist[0]["escola"],
                    "turmas_letras": letras,
                    "n_turmas": len(clist),
                    "matriculados_1": m1,
                    "matriculados_2": m2,
                    "completos_1": c1,
                    "completos_2": c2,
                    "taxa_1": t1,
                    "taxa_2": t2,
                    "var_participacao_pp": _var_pp_from_counts(c1, m1, c2, m2),
                    "nota_1": n1,
                    "nota_2": n2,
                    "proficiencia_1": pr1,
                    "proficiencia_2": pr2,
                    "var_nota_pct": _var_nota(n1, n2),
                }
            )
        com_esc = [e for e in escolas_rows if e["nota_2"] is not None]
        sem_esc = [e for e in escolas_rows if e["nota_2"] is None]
        com_esc = sorted(com_esc, key=lambda e: (-float(e["nota_2"]), e["escola"] or ""))
        ranking_escolas = competition_rank(com_esc, "nota_2") + [
            {**e, "posicao": None} for e in sem_esc
        ]

        t1m = _taxa(ed1["completos"], ed1["matriculados"])
        t2m = _taxa(ed2["completos"], ed2["matriculados"])
        saldo = int(ed2["completos"] or 0) - int(ed1["completos"] or 0)
        consolidado = {
            "n_escolas": len(by_school),
            "n_turmas": len(classes),
            "n_turmas_com_nota_1": sum(1 for r in turmas_rows if r["nota_1"] is not None),
            "n_turmas_com_nota_2": sum(1 for r in turmas_rows if r["nota_2"] is not None),
            "matriculados_1": ed1["matriculados"],
            "matriculados_2": ed2["matriculados"],
            "completos_1": ed1["completos"],
            "completos_2": ed2["completos"],
            "saldo_completos": saldo,
            "taxa_1": t1m,
            "taxa_2": t2m,
            "var_participacao_pp": _var_pp_from_counts(
                ed1["completos"], ed1["matriculados"], ed2["completos"], ed2["matriculados"]
            ),
            "nota_municipio_1": ed1["nota"],
            "nota_municipio_2": ed2["nota"],
            "proficiencia_municipio_1": ed1["proficiencia"],
            "proficiencia_municipio_2": ed2["proficiencia"],
            "var_nota_pct": _var_nota(ed1["nota"], ed2["nota"]),
            "turmas_sem_nota_inicial": [
                {"class_id": e["class_id"], "escola": e["escola"], "turma": e["turma"]}
                for e in excecoes
                if e["tipo"] == "sem_nota_inicial"
            ],
            "turmas_sem_nota_final": [
                {"class_id": e["class_id"], "escola": e["escola"], "turma": e["turma"]}
                for e in excecoes
                if e["tipo"] == "sem_nota_final"
            ],
        }

        for row in ranking_escolas:
            row["serie"] = grade.name

        cabecalho = _build_cabecalho(
            municipio_id=municipio_id,
            serie_nome=grade.name,
            origem=origem_norm,
            alunos=alunos_filtro,
            edicao_inicial_ids=list(edicao_inicial_ids),
            edicao_final_ids=list(edicao_final_ids),
            course_name=course2 or course1,
            has_matematica=has2 if has2 is not None else has1,
            city=city,
            instrument_meta=instrument_meta,
        )

        return {
            "municipio_id": municipio_id,
            "serie_id": serie_id,
            "serie_nome": grade.name,
            "origem": origem_norm,
            "alunos": alunos_filtro,
            "edicao_inicial_ids": list(edicao_inicial_ids),
            "edicao_final_ids": list(edicao_final_ids),
            "cabecalho": cabecalho,
            "ranking_turmas": ranking_turmas,
            "ranking_escolas": ranking_escolas,
            "consolidado": consolidado,
            "excecoes": excecoes,
        }
