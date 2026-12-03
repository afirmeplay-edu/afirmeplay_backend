# -*- coding: utf-8 -*-
"""
REGRA OBRIGATÓRIA DO PROJETO — agregação de nota e proficiência.

**NÃO EXISTE média ponderada neste sistema.** Não implemente sum(media × n) / sum(n),
SQL AVG acima do nível turma para consolidar escola/série/município, nem qualquer peso
por quantidade de alunos entre turmas, séries ou escolas.

Única forma válida de agregar acima da turma: média hierárquica com peso igual entre
unidades do mesmo nível (implementação canônica neste módulo).

Hierarquia (sobre **proficiência** dos alunos):

- **Turma**: média aritmética das proficiências dos alunos da turma.
- **Série**: média das médias de **turma** (peso igual por turma).
- **Escola**: média das médias de **série** (peso igual por série).
- **Município**: média das médias **escolares** (peso igual por escola).

**Nota agregada (canônico):** ``calculate_grade(média_proficiência_agregada, …)``.
Não usar média das notas individuais dos alunos no nível turma/série/escola/município.

Nota do **aluno** continua sendo calculada a partir da proficiência **dele** na correção.

Referência: ``evaluation_results_routes._calcular_estatisticas_grupo`` e
``GET /evaluation-results/avaliacoes``. Documentação: ``docs/FONTE_DA_VERDADE_CALCULOS_RESULTADOS.md`` (§7).

Objetos em ``results`` devem expor ``student_id``, ``grade`` e ``proficiency`` (AnswerSheetResult,
EvaluationResult ou SimpleNamespace equivalente). Snapshots de colocação
(``class_id_snapshot`` / ``school_id_snapshot`` / ``grade_id_snapshot``) são preferidos
quando presentes.

Fallback: alunos sem turma/escola mapeável entram numa média simples global se não houver árvore.
"""
from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace

from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import joinedload

from app.models.student import Student
from app.models.studentClass import Class

Tree = Dict[str, Dict[str, Dict[str, List[Tuple[float, float]]]]]
Pair = Tuple[float, float]


def granularidade_to_hierarchical_target(nivel: Optional[str]) -> str:
    """
    Converte strings de nível de relatório/filtro (ex.: ``avaliacao``) para o
    ``target_level`` aceito por :func:`hierarchical_mean_grade_and_proficiency`.
    """
    if not nivel:
        return "municipio"
    n = str(nivel).strip().lower()
    mapping = {
        "municipio": "municipio",
        "escola": "escola",
        "serie": "serie",
        "turma": "turma",
        "avaliacao": "municipio",
        "estado": "municipio",
    }
    return mapping.get(n, "municipio")


def student_ids_to_school_id_map(student_ids: Sequence[str]) -> Dict[str, Optional[str]]:
    """Mapeia student.id -> school.id (string) ou None se não houver turma/escola."""
    if not student_ids:
        return {}
    uniq = list({str(x) for x in student_ids if x})
    if not uniq:
        return {}
    students = Student.query.filter(Student.id.in_(uniq)).all()
    class_ids = [s.class_id for s in students if s.class_id]
    if not class_ids:
        return {s.id: None for s in students}
    classes = {
        str(c.id): c for c in Class.query.filter(Class.id.in_(class_ids)).all()
    }
    out: Dict[str, Optional[str]] = {}
    for s in students:
        if not s.class_id:
            out[s.id] = None
            continue
        co = classes.get(str(s.class_id))
        out[s.id] = str(co.school_id) if co and co.school_id else None
    return out


def _mean_pair(pairs: List[Pair]) -> Pair:
    if not pairs:
        return 0.0, 0.0
    gs = [p[0] for p in pairs]
    ps = [p[1] for p in pairs]
    return sum(gs) / len(gs), sum(ps) / len(ps)


def _rollup_turma(pairs_by_class: Dict[str, List[Pair]]) -> Optional[Pair]:
    """Uma série: média das médias de turma (peso igual por turma)."""
    if not pairs_by_class:
        return None
    gms, pms = [], []
    for _cid, pairs in pairs_by_class.items():
        if not pairs:
            continue
        tg, tp = _mean_pair(pairs)
        gms.append(tg)
        pms.append(tp)
    if not gms:
        return None
    return sum(gms) / len(gms), sum(pms) / len(pms)


def _rollup_escola(grade_to_classes: Dict[str, Dict[str, List[Pair]]]) -> Optional[Pair]:
    """Uma escola: média das médias de série; cada série = média das turmas."""
    if not grade_to_classes:
        return None
    gmg, gmp = [], []
    for _gid, classes_map in grade_to_classes.items():
        rp = _rollup_turma(classes_map)
        if rp is None:
            continue
        gmg.append(rp[0])
        gmp.append(rp[1])
    if not gmg:
        return None
    return sum(gmg) / len(gmg), sum(gmp) / len(gmp)


def _rollup_municipio(tree: Tree) -> Optional[Pair]:
    """Município: média das médias escolares."""
    if not tree:
        return None
    smg, smp = [], []
    for _sch, grade_tree in tree.items():
        rp = _rollup_escola(grade_tree)
        if rp is None:
            continue
        smg.append(rp[0])
        smp.append(rp[1])
    if not smg:
        return None
    return sum(smg) / len(smg), sum(smp) / len(smp)


def _simple_mean_results(results: Sequence[Any]) -> Pair:
    if not results:
        return 0.0, 0.0
    gs = [float(getattr(r, "grade", None) or 0) for r in results]
    ps = [float(getattr(r, "proficiency", None) or 0) for r in results]
    return sum(gs) / len(gs), sum(ps) / len(ps)


def _build_school_grade_class_tree(
    results: Sequence[Any],
) -> Tree:
    """Monta árvore escola -> série -> turma -> [(nota, proficiência)].

    Prefere ``school_id_snapshot`` / ``class_id_snapshot`` / ``grade_id_snapshot``
    no próprio resultado (participação histórica); fallback para colocação atual do aluno.
    """
    tree: Tree = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    ids = [str(getattr(r, "student_id", None)) for r in results if getattr(r, "student_id", None)]
    if not ids:
        return {}

    snap_class_ids = [
        getattr(r, "class_id_snapshot", None)
        for r in results
        if getattr(r, "class_id_snapshot", None) is not None
    ]
    snapshots_completos = all(
        getattr(r, "school_id_snapshot", None)
        and getattr(r, "class_id_snapshot", None)
        and getattr(r, "grade_id_snapshot", None)
        for r in results
    )
    classes_by_snap = {}
    if snap_class_ids and not snapshots_completos:
        classes_by_snap = {
            c.id: c for c in Class.query.filter(Class.id.in_(snap_class_ids)).all()
        }

    students = []
    if not snapshots_completos:
        students = (
            Student.query.options(joinedload(Student.class_).joinedload(Class.grade))
            .filter(Student.id.in_(ids))
            .all()
        )
    by_stu = {str(s.id): s for s in students}
    for r in results:
        sid = getattr(r, "student_id", None)
        if not sid:
            continue
        # Resultado sem proficiência válida não entra na média (não vira 0).
        raw_p = getattr(r, "proficiency", None)
        if raw_p is None:
            continue
        g = float(getattr(r, "grade", None) or 0)
        p = float(raw_p)

        snap_class = getattr(r, "class_id_snapshot", None)
        snap_school = getattr(r, "school_id_snapshot", None)
        snap_grade = getattr(r, "grade_id_snapshot", None)
        if snap_class is not None or snap_school:
            co = classes_by_snap.get(snap_class) if snap_class is not None else None
            sch = str(snap_school) if snap_school else (str(co.school_id) if co and co.school_id else None)
            if not sch:
                continue
            if snap_grade is not None:
                gid = str(snap_grade)
            elif co and co.grade_id:
                gid = str(co.grade_id)
            else:
                gid = "_sem_serie"
            cid = str(snap_class) if snap_class is not None else "_sem_turma"
            tree[sch][gid][cid].append((g, p))
            continue

        st = by_stu.get(str(sid))
        if not st or not st.class_id:
            continue
        co = st.class_
        if not co:
            continue
        sch = str(co.school_id) if co.school_id else None
        if not sch:
            continue
        gid = str(co.grade_id) if co.grade_id else "_sem_serie"
        cid = str(co.id)
        tree[sch][gid][cid].append((g, p))
    return tree


def _normalize_hierarchical_target(target_level: str) -> str:
    tl = (target_level or "turma").strip().lower()
    aliases = {
        "municipality": "municipio",
        "city": "municipio",
        "school": "escola",
        "grade": "serie",
        "class": "turma",
        "series": "serie",
    }
    tl = aliases.get(tl, tl)
    if tl not in {"municipio", "escola", "serie", "turma"}:
        tl = "turma"
    return tl


def _hierarchical_mean_pair_raw(
    results: Sequence[Any],
    target_level: str,
) -> Tuple[float, float]:
    """Média hierárquica dos campos grade/proficiency armazenados (uso interno)."""
    if not results:
        return 0.0, 0.0
    tl = _normalize_hierarchical_target(target_level)
    tree = _build_school_grade_class_tree(results)

    if not tree:
        return _simple_mean_results(results)

    if tl == "municipio":
        out = _rollup_municipio(tree)
        if out is None:
            return _simple_mean_results(results)
        return out[0], out[1]

    if tl == "escola":
        if len(tree) == 1:
            only = next(iter(tree.values()))
            out = _rollup_escola(only)
            if out is None:
                return _simple_mean_results(results)
            return out[0], out[1]
        out = _rollup_municipio(tree)
        if out is None:
            return _simple_mean_results(results)
        return out[0], out[1]

    if tl == "serie":
        smg, smp = [], []
        for _sch, grade_tree in tree.items():
            if len(grade_tree) == 1:
                only_classes = next(iter(grade_tree.values()))
                rp = _rollup_turma(only_classes)
            else:
                rp = _rollup_escola(grade_tree)
            if rp is not None:
                smg.append(rp[0])
                smp.append(rp[1])
        if smg:
            return sum(smg) / len(smg), sum(smp) / len(smp)
        return _simple_mean_results(results)

    flat_classes: Dict[str, List[Pair]] = defaultdict(list)
    for _sch, grades in tree.items():
        for _gid, classes_map in grades.items():
            for cid, pairs in classes_map.items():
                flat_classes[cid].extend(pairs)
    if not flat_classes:
        return _simple_mean_results(results)
    gms, pms = [], []
    for _cid, pairs in flat_classes.items():
        if not pairs:
            continue
        tg, tp = _mean_pair(pairs)
        gms.append(tg)
        pms.append(tp)
    if not gms:
        return _simple_mean_results(results)
    return sum(gms) / len(gms), sum(pms) / len(pms)


def aggregated_grade_from_proficiency(
    media_proficiencia: float,
    course_name: str,
    subject_name: str = "GERAL",
    has_matematica: Optional[bool] = None,
) -> float:
    """Nota agregada canônica a partir da média de proficiência (não média das notas)."""
    from app.services.evaluation_calculator import EvaluationCalculator

    return float(
        EvaluationCalculator.calculate_grade(
            float(media_proficiencia or 0),
            course_name,
            subject_name,
            has_matematica=has_matematica,
        )
    )


def media_entre_avaliacoes(
    pontos: Sequence[Tuple[float, str, Optional[bool]]],
) -> Optional[Dict[str, Any]]:
    """
    Média GERAL entre avaliações comparadas, com peso igual por avaliação.

    ``pontos``: uma tupla ``(proficiência_agregada, course_name, has_matematica)`` por
    avaliação, já agregada pela Regra B no escopo do relatório.

    Proficiência = média simples das proficiências. Nota = ``calculate_grade`` sobre essa
    média (nunca média das notas). Com cursos diferentes não há base/divisor único:
    nota e classificação ficam ``None``.
    """
    from app.services.evaluation_calculator import EvaluationCalculator
    from app.utils.decimal_helpers import round_to_two_decimals

    validos = [p for p in (pontos or []) if p and p[0] is not None]
    if not validos:
        return None

    proficiencia = sum(float(p[0]) for p in validos) / len(validos)
    cursos = {str(p[1] or "") for p in validos}
    cursos_diferentes = len(cursos) > 1

    flags = [p[2] for p in validos]
    if any(f is True for f in flags):
        has_matematica: Optional[bool] = True
    elif all(f is False for f in flags):
        has_matematica = False
    else:
        has_matematica = None

    nota = None
    classificacao = None
    if not cursos_diferentes:
        course_name = validos[0][1]
        nota = round_to_two_decimals(
            aggregated_grade_from_proficiency(
                proficiencia,
                course_name,
                subject_name="GERAL",
                has_matematica=has_matematica,
            )
        )
        classificacao = EvaluationCalculator.determine_classification(
            round_to_two_decimals(proficiencia),
            course_name,
            "GERAL",
            has_matematica=has_matematica,
        )

    return {
        "proficiencia": round_to_two_decimals(proficiencia),
        "nota": nota,
        "classificacao": classificacao,
        "total_avaliacoes": len(validos),
        "cursos_diferentes": cursos_diferentes,
    }


def _result_has_subject_breakdown(result: Any) -> bool:
    from app.services.cartao_resposta.proficiency_by_subject import is_subject_entry_absent

    raw = getattr(result, "subject_results", None) or getattr(
        result, "proficiency_by_subject", None
    )
    return isinstance(raw, dict) and any(
        isinstance(item, dict)
        and item.get("proficiency") is not None
        and not is_subject_entry_absent(item)
        for item in raw.values()
    )


def _results_have_subject_breakdown(results: Sequence[Any]) -> bool:
    """True se **algum** resultado tem breakdown (legado / detecção frouxa)."""
    return any(_result_has_subject_breakdown(r) for r in (results or []))


def _all_results_have_subject_breakdown(results: Sequence[Any]) -> bool:
    """True só se **todos** têm breakdown utilizável.

    Misturar prova multi-disciplina com prova sem ``subject_results`` e ainda
    expandir por disciplina empurra o GERAL do segundo para um fallback
    (Outras / subject_rel) e diverge Resultados × Consolidado.
    """
    rows = list(results or [])
    if not rows:
        return False
    return all(_result_has_subject_breakdown(r) for r in rows)


def hierarchical_mean_grade_and_proficiency(
    results: Sequence[Any],
    target_level: str,
    *,
    course_name: str,
    subject_name: str = "GERAL",
    has_matematica: Optional[bool] = None,
    derive_grade_from_proficiency: bool = True,
) -> Tuple[float, float]:
    """
    Agregação hierárquica conforme ``target_level``.

    A **proficiência** agregada é a média hierárquica das proficiências dos alunos.
    A **nota** agregada canônica é ``calculate_grade(média_proficiência)``, salvo se
    ``derive_grade_from_proficiency=False`` (ex.: agregação de score_percentage).

    ``target_level``: municipio | escola | serie | turma (aliases em inglês aceitos).
    """
    if not results:
        return 0.0, 0.0
    # GERAL com breakdown: média hierárquica das proficiências por disciplina,
    # depois calculate_grade(média) — Regra B (nunca média das notas).
    if str(subject_name or "GERAL").upper() == "GERAL" and _all_results_have_subject_breakdown(results):
        return general_grade_from_subject_proficiencies(
            results,
            target_level,
            course_name=course_name,
            has_matematica=has_matematica,
        )
    _media_nota_raw, media_prof = _hierarchical_mean_pair_raw(results, target_level)
    if not derive_grade_from_proficiency:
        return float(_media_nota_raw), float(media_prof)
    media_nota = aggregated_grade_from_proficiency(
        media_prof,
        course_name,
        subject_name=subject_name,
        has_matematica=has_matematica,
    )
    return float(media_nota), float(media_prof)


def _iter_subject_proficiency_rows(results: Sequence[Any], fallback_subject_name: str):
    """Uma linha sintética por aluno e disciplina, com a proficiência só daquela disciplina."""
    from app.services.cartao_resposta.proficiency_by_subject import is_subject_entry_absent

    by_subject: Dict[str, List[Any]] = {}
    for result in results or []:
        raw = (
            getattr(result, "subject_results", None)
            or getattr(result, "proficiency_by_subject", None)
            or {}
        )
        entries = []
        if isinstance(raw, dict) and raw:
            for data in raw.values():
                if not isinstance(data, dict):
                    continue
                if is_subject_entry_absent(data):
                    continue
                name = str(data.get("subject_name") or "").strip() or fallback_subject_name
                if data.get("proficiency") is None:
                    continue
                entries.append((name, float(data.get("proficiency") or 0)))
        if not entries:
            # Sem disciplinas feitas (todas ausentes) ou sem breakdown: usa GERAL persistido
            # só se houver ao menos uma disciplina marcada no JSON como avaliada, ou
            # se não houver PBS (legado). Se PBS só tem ausentes, não inventa linha.
            if isinstance(raw, dict) and raw and all(
                is_subject_entry_absent(d) for d in raw.values() if isinstance(d, dict)
            ):
                continue
            name = fallback_subject_name or "Outras"
            entries.append((name, float(getattr(result, "proficiency", None) or 0)))
        for name, proficiency in entries:
            by_subject.setdefault(name, []).append(
                SimpleNamespace(
                    student_id=getattr(result, "student_id", None),
                    proficiency=proficiency,
                    grade=proficiency,
                    school_id_snapshot=getattr(result, "school_id_snapshot", None),
                    class_id_snapshot=getattr(result, "class_id_snapshot", None),
                    grade_id_snapshot=getattr(result, "grade_id_snapshot", None),
                )
            )
    return by_subject


def general_grade_from_subject_proficiencies(
    results: Sequence[Any],
    target_level: str,
    *,
    course_name: str,
    fallback_subject_name: str = "Outras",
    has_matematica: Optional[bool] = None,
) -> Tuple[float, float]:
    """
    Regra B — GERAL multidisciplinar.

    1. Agrega a proficiência de cada disciplina (hierarquia no ``target_level``).
    2. Proficiência geral = média simples dessas proficiências.
    3. Nota geral = ``calculate_grade(proficiência_geral, GERAL, has_matematica)``.

    Não usa média das notas disciplinares.
    """
    from app.utils.decimal_helpers import round_to_two_decimals

    if not results:
        return 0.0, 0.0
    by_subject = _iter_subject_proficiency_rows(results, fallback_subject_name or "Outras")
    if not by_subject:
        return 0.0, 0.0

    if has_matematica is None:
        has_matematica = any(
            "matem" in str(name).lower() for name in by_subject.keys()
        )

    proficiencies: List[float] = []
    for _subject_name, rows in by_subject.items():
        _ignored_grade, subject_prof = _hierarchical_mean_pair_raw(rows, target_level)
        proficiencies.append(float(subject_prof))

    general_prof = sum(proficiencies) / len(proficiencies)
    general_grade = aggregated_grade_from_proficiency(
        general_prof,
        course_name,
        subject_name="GERAL",
        has_matematica=has_matematica,
    )
    return round_to_two_decimals(general_grade), round_to_two_decimals(general_prof)


def hierarchical_means_course_aware_by_serie(
    results: Sequence[Any],
    target_level: str,
    *,
    grade_id_to_course: Dict[str, str],
    fallback_course_name: str,
    fallback_subject_name: str = "Outras",
    has_matematica: Optional[bool] = None,
) -> Tuple[float, float]:
    """
    Médias com ``course_name`` por série (como o relatório consolidado).

    Quando há um único curso no mapa (ou o mapa está vazio), delega para
    ``hierarchical_mean_grade_and_proficiency``.

    Com cursos mistos (ex.: Anos Iniciais + Finais) e alvo escola/município:
    1. célula escola×série → média em nível turma com o course_name da série;
    2. escola → média das séries;
    3. município → média das escolas (§7).
    """
    from app.utils.decimal_helpers import round_to_two_decimals

    unique_courses = {c for c in (grade_id_to_course or {}).values() if c}
    tl = _normalize_hierarchical_target(target_level)
    course = next(iter(unique_courses), None) or fallback_course_name or "Anos Iniciais"

    if len(unique_courses) <= 1 or tl in {"turma", "serie"}:
        # hierarchical_mean só expande disciplinas se TODOS tiverem subject_results
        return hierarchical_mean_grade_and_proficiency(
            results,
            target_level,
            course_name=course,
            subject_name="GERAL",
            has_matematica=has_matematica,
        )

    # sch -> gid -> [results] (snapshot primeiro; fallback via matrícula atual)
    cells: Dict[str, Dict[str, List[Any]]] = defaultdict(lambda: defaultdict(list))
    missing: List[Any] = []
    for r in results or []:
        if not getattr(r, "student_id", None):
            continue
        snap_school = getattr(r, "school_id_snapshot", None)
        snap_grade = getattr(r, "grade_id_snapshot", None)
        sch = str(snap_school) if snap_school else None
        gid = str(snap_grade) if snap_grade is not None else None
        if sch and gid:
            cells[sch][gid].append(r)
        else:
            missing.append(r)
    if missing:
        student_ids = list(
            {
                str(getattr(r, "student_id", ""))
                for r in missing
                if getattr(r, "student_id", None)
            }
        )
        stu_to_cell: Dict[str, Tuple[str, str]] = {}
        if student_ids:
            students = Student.query.filter(Student.id.in_(student_ids)).all()
            class_ids = [s.class_id for s in students if s.class_id]
            classes = {
                str(c.id): c
                for c in (Class.query.filter(Class.id.in_(class_ids)).all() if class_ids else [])
            }
            for s in students:
                if not s.class_id:
                    continue
                co = classes.get(str(s.class_id))
                if not co or not co.school_id or not co.grade_id:
                    continue
                stu_to_cell[str(s.id)] = (str(co.school_id), str(co.grade_id))
        for r in missing:
            cell = stu_to_cell.get(str(getattr(r, "student_id", "") or ""))
            if not cell:
                continue
            cells[cell[0]][cell[1]].append(r)

    if not cells:
        return hierarchical_mean_grade_and_proficiency(
            results,
            target_level,
            course_name=fallback_course_name or "Anos Iniciais",
            subject_name="GERAL",
            has_matematica=has_matematica,
        )

    # Regra B: sobe a hierarquia só com proficiência; nota = calculate_grade no final.
    # Avaliação tem um único course_name oficial; usa fallback da avaliação.
    course = fallback_course_name or "Anos Iniciais"
    school_profs: List[float] = []
    for _sch, by_grade in cells.items():
        serie_profs: List[float] = []
        for gid, cell_results in by_grade.items():
            if not cell_results:
                continue
            cell_course = (
                (grade_id_to_course or {}).get(str(gid)) or course
            )
            _mg, mp = hierarchical_mean_grade_and_proficiency(
                cell_results,
                "turma",
                course_name=cell_course,
                subject_name="GERAL",
                has_matematica=has_matematica,
            )
            serie_profs.append(float(mp))
        if not serie_profs:
            continue
        school_profs.append(sum(serie_profs) / len(serie_profs))

    if not school_profs:
        return hierarchical_mean_grade_and_proficiency(
            results,
            target_level,
            course_name=course,
            subject_name="GERAL",
            has_matematica=has_matematica,
        )

    if tl == "escola" and len(school_profs) == 1:
        media_prof = school_profs[0]
    else:
        media_prof = sum(school_profs) / len(school_profs)

    media_nota = aggregated_grade_from_proficiency(
        media_prof,
        course,
        subject_name="GERAL",
        has_matematica=has_matematica,
    )
    return round_to_two_decimals(media_nota), round_to_two_decimals(media_prof)


def mean_grade_and_proficiency_equal_weight_by_school(
    results: Sequence[Any],
    *,
    course_name: str,
    subject_name: str = "GERAL",
    has_matematica: Optional[bool] = None,
) -> Tuple[float, float]:
    """
    Compatibilidade: delega para agregação hierárquica em nível município
    (média das escolas, cada escola com série/turma/alunos conforme regra global).
    """
    return hierarchical_mean_grade_and_proficiency(
        results,
        "municipio",
        course_name=course_name,
        subject_name=subject_name,
        has_matematica=has_matematica,
    )


def hierarchical_mean_from_subject_rows(
    subject_rows: List[Dict[str, Any]],
    target_level: str,
    student_id_key: str = "student_id",
    *,
    course_name: str,
    subject_name: str = "GERAL",
    has_matematica: Optional[bool] = None,
) -> Tuple[float, float, float]:
    """
    Mesma hierarquia que ``hierarchical_mean_grade_and_proficiency``, a partir de dicts
    com grade, proficiency e score_percentage. Nota agregada = calculate_grade(média_prof).
    """
    if not subject_rows:
        return 0.0, 0.0, 0.0
    ns_gp: List[Any] = []
    ns_sp: List[Any] = []
    for row in subject_rows:
        sid = row.get(student_id_key)
        if not sid:
            continue
        g = float(row.get("grade") or 0)
        p = float(row.get("proficiency") or 0)
        sp = float(row.get("score_percentage") or 0)
        ns_gp.append(
            SimpleNamespace(
                student_id=sid,
                grade=g,
                proficiency=p,
                class_id_snapshot=row.get("class_id_snapshot"),
                school_id_snapshot=row.get("school_id_snapshot"),
                grade_id_snapshot=row.get("grade_id_snapshot"),
            )
        )
        ns_sp.append(
            SimpleNamespace(
                student_id=sid,
                grade=sp,
                proficiency=sp,
                class_id_snapshot=row.get("class_id_snapshot"),
                school_id_snapshot=row.get("school_id_snapshot"),
                grade_id_snapshot=row.get("grade_id_snapshot"),
            )
        )
    if not ns_gp:
        return 0.0, 0.0, 0.0
    mg, mp = hierarchical_mean_grade_and_proficiency(
        ns_gp,
        target_level,
        course_name=course_name,
        subject_name=subject_name,
        has_matematica=has_matematica,
    )
    # score %: média hierárquica do campo, sem converter como proficiência SAEB
    msp, _ = hierarchical_mean_grade_and_proficiency(
        ns_sp,
        target_level,
        course_name=course_name,
        subject_name=subject_name,
        has_matematica=has_matematica,
        derive_grade_from_proficiency=False,
    )
    return mg, mp, msp


def mean_grade_and_proficiency_equal_weight_by_school_from_subject_rows(
    subject_rows: List[Dict[str, Any]],
    student_id_key: str = "student_id",
    *,
    course_name: str,
    subject_name: str = "GERAL",
    has_matematica: Optional[bool] = None,
) -> Tuple[float, float, float]:
    """
    subject_rows: lista de dicts com student_id, grade, proficiency (e opcionalmente score_percentage).
    Retorna (avg_grade, avg_proficiency, avg_score_pct) com agregação hierárquica municipal.
    """
    return hierarchical_mean_from_subject_rows(
        subject_rows,
        "municipio",
        student_id_key=student_id_key,
        course_name=course_name,
        subject_name=subject_name,
        has_matematica=has_matematica,
    )
