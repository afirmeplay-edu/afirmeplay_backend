# -*- coding: utf-8 -*-
"""
Tasks Celery para processamento assíncrono de relatórios

==============================================================
RELATÓRIOS NO FRONT × TASKS:
  - Análise das Avaliações → rebuild de /reports/dados-json
  - Relatório Escolar e outros podem reutilizar.
  - Resultados → NÃO usa estas tasks (/evaluation-results é síncrono).

TASKS:
  rebuild_report_for_scope(test_id, scope_type, scope_id, city_id, alunos)
  trigger_rebuild_if_needed(test_id, scope_type, scope_id, city_id, alunos)

``scope_id`` pode ser chave composta (compose_scope_id) com ``|a=regular``.
==============================================================
"""

import logging
from typing import Optional, Dict, Any
from celery import Task

from app.report_analysis.celery_app import celery_app
from app.report_analysis.services import ReportAggregateService
from app.report_analysis.calculations import (
    _calcular_totais_alunos_por_escopo,
    _calcular_niveis_aprendizagem_por_escopo,
    _calcular_proficiencia_por_escopo,
    _calcular_nota_geral_por_escopo,
    _calcular_acertos_habilidade_por_escopo,
    _montar_resposta_relatorio,
    _montar_resposta_relatorio_por_turmas,
    _determinar_escopo_relatorio,
    _buscar_turmas_por_escopo,
)
from app.services.ai_analysis_service import AIAnalysisService
from app.models.test import Test
from app.models.classTest import ClassTest
from app.models.teacherClass import TeacherClass
from app.models.school import School
from app.models.teacher import Teacher
from app.utils.tenant_middleware import city_id_to_schema_name, set_search_path
from app import db

logger = logging.getLogger(__name__)


def _set_tenant_schema(schema: Optional[str]) -> None:
    """Define o schema físico do tenant para ``db.session`` (schema_translate_map)."""
    try:
        if not schema or schema == "public":
            set_search_path("public")
        else:
            set_search_path(schema)
        logger.debug(f"[TENANT] bind tenant schema={schema}")
    except Exception as e:
        logger.warning(f"[TENANT] Erro ao definir bind do tenant: {e}")
        db.session.rollback()


def _get_schema_for_scope(scope_type: str, scope_id: Optional[str]) -> Optional[str]:
    """
    Determina o schema do tenant baseado no scope_type e scope_id.
    
    Args:
        scope_type: Tipo de escopo ('overall', 'city', 'school', 'teacher')
        scope_id: ID do escopo
        
    Returns:
        Nome do schema ou None para 'overall'
    """
    if scope_type == 'overall' or not scope_id:
        return None
    
    if scope_type == 'city':
        return city_id_to_schema_name(scope_id)
    
    elif scope_type == 'school':
        school = School.query.get(scope_id)
        if school and school.city_id:
            return city_id_to_schema_name(school.city_id)
        return None
    
    elif scope_type == 'teacher':
        from app.models.schoolTeacher import SchoolTeacher
        school_teacher = SchoolTeacher.query.filter_by(teacher_id=scope_id).first()
        if school_teacher:
            school = School.query.get(school_teacher.school_id)
            if school and school.city_id:
                return city_id_to_schema_name(school.city_id)
        return None
    
    return None


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def rebuild_report_for_scope(
    self: Task,
    test_id: str,
    scope_type: str,
    scope_id: Optional[str] = None,
    city_id: Optional[str] = None,
    alunos: str = "todos",
) -> Dict[str, Any]:
    """
    Task Celery para rebuild de um escopo específico (Análise das Avaliações).
    
    Args:
        test_id / scope_type / scope_id: escopo (scope_id pode ser composto ``uuid|a=regular``)
        city_id: schema multi-tenant
        alunos: todos|regular|regular_adap|adap
    """
    try:
        print(f"[REBUILD] 🚀 INÍCIO - test_id={test_id}, scope_type={scope_type}, scope_id={scope_id}, alunos={alunos}")
        logger.info(
            f"Iniciando rebuild de relatório: test_id={test_id}, scope_type={scope_type}, "
            f"scope_id={scope_id}, alunos={alunos}"
        )

        base_scope_id, alunos_from_key = ReportAggregateService.parse_composed_scope_id(scope_id)
        # Preferência: arg explícito; senão o sufixo da chave composta.
        alunos_arg = (alunos or "").strip().lower()
        if alunos_arg and alunos_arg != "todos":
            alunos_filtro = alunos_arg
        elif alunos_from_key and alunos_from_key != "todos":
            alunos_filtro = alunos_from_key
        else:
            alunos_filtro = alunos_arg or alunos_from_key or "todos"

        # geo_scope_id = id geográfico/teacher sem sufixo |a=...
        # Se a chave original não tinha "|", base_scope_id já é o id puro.
        if scope_id and "|" not in str(scope_id):
            geo_scope_id = scope_id
        else:
            geo_scope_id = base_scope_id
        cache_scope_id = ReportAggregateService.compose_scope_id(
            geo_scope_id, alunos=alunos_filtro
        )
        
        # city_id cobre overall/city/school/teacher e evita lookup em schema "tenant"
        # antes do bind (ex.: school_teacher inexistente sem search_path do município).
        if city_id and scope_type in ('overall', 'city', 'school', 'teacher'):
            schema = city_id_to_schema_name(city_id)
        else:
            schema = _get_schema_for_scope(scope_type, geo_scope_id)
        _set_tenant_schema(schema)
        
        test = Test.query.get(test_id)
        if not test:
            print(f"[REBUILD] ❌ Avaliação {test_id} não encontrada")
            raise ValueError(f"Avaliação {test_id} não encontrada")
        
        scope_type, cache_scope_id = ReportAggregateService._normalize_scope(
            scope_type, cache_scope_id
        )
        scope_id = cache_scope_id

        aggregate_cached = ReportAggregateService.get(test_id, scope_type, scope_id)
        use_cached_payload = bool(
            aggregate_cached
            and not aggregate_cached.is_dirty
            and aggregate_cached.payload
        )

        if use_cached_payload:
            print(f"[REBUILD] 💾 Usando payload do cache para {scope_type}:{scope_id}")
            payload = aggregate_cached.payload or {}
            student_count = (
                payload.get('total_alunos', {})
                .get('total_geral', {})
                .get('avaliados', 0)
            )
        else:
            print(f"[REBUILD] 🔍 Buscando turmas para scope_type={scope_type}, geo_scope_id={geo_scope_id}")
            if scope_type == 'teacher':
                teacher_classes = TeacherClass.query.filter_by(teacher_id=geo_scope_id).all()
                teacher_class_ids = [tc.class_id for tc in teacher_classes]
                class_tests = ClassTest.query.filter(
                    ClassTest.test_id == test_id,
                    ClassTest.class_id.in_(teacher_class_ids)
                ).all()
            else:
                class_tests = _buscar_turmas_por_escopo(test_id, scope_type, geo_scope_id)
            
            print(f"[REBUILD] 📊 Turmas encontradas: {len(class_tests) if class_tests else 0}")
            if not class_tests:
                logger.warning(f"Nenhuma turma encontrada para test_id={test_id}, scope_type={scope_type}, scope_id={scope_id}")
                return {
                    'success': False,
                    'error': 'Nenhuma turma encontrada',
                    'test_id': test_id,
                    'scope_type': scope_type,
                    'scope_id': scope_id
                }
            
            print(f"[REBUILD] 📊 ETAPA 1: Calculando payload para {scope_type}:{scope_id} alunos={alunos_filtro}")
            logger.info(f"Calculando payload para {scope_type}:{scope_id} alunos={alunos_filtro}")
            
            if scope_type == 'teacher':
                from app.routes.report_routes import _montar_resposta_relatorio_por_turmas
                payload = _montar_resposta_relatorio_por_turmas(
                    test_id,
                    class_tests,
                    include_ai=False,
                    alunos=alunos_filtro,
                )
            else:
                school_id_geo = geo_scope_id if scope_type == 'school' else None
                city_id_geo = geo_scope_id if scope_type == 'city' else None
                payload = _montar_resposta_relatorio(
                    test_id,
                    school_id=school_id_geo,
                    city_id=city_id_geo,
                    include_ai=False,
                    alunos=alunos_filtro,
                )
            
            print(f"[REBUILD] ✅ Payload calculado com sucesso")
            student_count = (
                payload.get('total_alunos', {})
                .get('total_geral', {})
                .get('avaliados', 0)
            )
            print(f"[REBUILD] 📊 Total de alunos: {student_count}")
            
            print(f"[REBUILD] 💾 ETAPA 2: Salvando payload no cache para {scope_type}:{scope_id}")
            logger.info(f"Salvando payload no cache para {scope_type}:{scope_id}")
            ReportAggregateService.save_payload(
                test_id=test_id,
                scope_type=scope_type,
                scope_id=scope_id,
                payload=payload,
                student_count=student_count,
                commit=True
            )
            print(f"[REBUILD] ✅ Payload salvo no cache")
            db.session.expire_all()
        
        print(f"[REBUILD] 🤖 ETAPA 3: Gerando análise de IA para {scope_type}:{scope_id}")
        logger.info(f"Gerando análise de IA para {scope_type}:{scope_id}")
        try:
            ai_service = AIAnalysisService()
            ai_analysis = ai_service.analyze_report_data({
                "avaliacao": payload.get('avaliacao', {}),
                "total_alunos": payload.get('total_alunos', {}),
                "niveis_aprendizagem": payload.get('niveis_aprendizagem', {}),
                "proficiencia": payload.get('proficiencia', {}),
                "nota_geral": payload.get('nota_geral', {}),
                "acertos_por_habilidade": payload.get('acertos_por_habilidade', {}),
                "scope_type": scope_type,
                "scope_id": scope_id
            })
            print(f"[REBUILD] ✅ Análise de IA gerada com sucesso")
            print(f"[REBUILD] 💾 ETAPA 4: Salvando análise de IA no cache para {scope_type}:{scope_id}")
            logger.info(f"Salvando análise de IA no cache para {scope_type}:{scope_id}")
            ReportAggregateService.save_ai_analysis(
                test_id=test_id,
                scope_type=scope_type,
                scope_id=scope_id,
                ai_analysis=ai_analysis,
                commit=True
            )
            print(f"[REBUILD] ✅ Análise de IA salva no cache")
            db.session.expire_all()
        except Exception as e:
            print(f"[REBUILD] ❌ Erro ao gerar análise de IA: {type(e).__name__}: {str(e)}")
            logger.error(f"Erro ao gerar análise de IA para {scope_type}:{scope_id}: {str(e)}", exc_info=True)
            ReportAggregateService.mark_ai_dirty(test_id, scope_type, scope_id, commit=True)
        
        db.session.expire_all()
        final_status = ReportAggregateService.get_status(test_id, scope_type, scope_id)
        print(f"[REBUILD] ✅✅✅ REBUILD CONCLUÍDO - {scope_type}:{scope_id} - status={final_status['status']}")
        logger.info(f"Rebuild concluído com sucesso para {scope_type}:{scope_id}")
        return {
            'success': True,
            'test_id': test_id,
            'scope_type': scope_type,
            'scope_id': scope_id,
            'student_count': student_count,
            'final_status': final_status
        }
        
    except Exception as e:
        print(f"[REBUILD] ❌❌❌ ERRO CRÍTICO: {type(e).__name__}: {str(e)}")
        logger.error(f"Erro ao fazer rebuild de relatório: {str(e)}", exc_info=True)
        raise self.retry(exc=e)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=30)
def rebuild_reports_for_test(
    self: Task, test_id: str, city_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Task Celery para rebuild de todos os escopos de uma avaliação.
    
    Busca todos os escopos existentes (overall, city, school, teacher) e agenda
    tasks individuais para cada um. Requer city_id para definir o schema do tenant
    (multi-tenant: search_path deve ser setado antes de qualquer query).
    
    Args:
        test_id: ID da avaliação
        city_id: ID do município (tenant). Obrigatório para acessar report_aggregates
                 no schema correto. Schema derivado: city_id_to_schema_name(city_id).
    
    Returns:
        Dict com resultado do processamento
    """
    try:
        # Multi-tenant: setar schema no início (conexão não herda contexto HTTP/JWT)
        schema = city_id_to_schema_name(city_id) if city_id else None
        _set_tenant_schema(schema)
        
        logger.info(f"Iniciando rebuild de todos os escopos para test_id={test_id}")
        
        # Buscar todos os aggregates existentes para esta avaliação
        from app.models.reportAggregate import ReportAggregate
        aggregates = ReportAggregate.query.filter_by(test_id=test_id).all()
        
        if not aggregates:
            # Se não existem aggregates, criar para escopos principais
            logger.info(f"Nenhum aggregate existente. Criando para escopos principais.")
            scopes_to_rebuild = [
                ('overall', None),
            ]
        else:
            # Rebuild apenas dos que estão dirty
            scopes_to_rebuild = []
            for agg in aggregates:
                if agg.is_dirty or agg.ai_analysis_is_dirty:
                    scopes_to_rebuild.append((agg.scope_type, agg.scope_id))
        
        if not scopes_to_rebuild:
            logger.info(f"Nenhum escopo precisa de rebuild para test_id={test_id}")
            return {
                'success': True,
                'test_id': test_id,
                'message': 'Nenhum escopo precisa de rebuild',
                'scopes_processed': 0
            }
        
        # Agendar tasks individuais para cada escopo (repassar city_id para schema)
        task_ids = []
        for scope_type, scope_id in scopes_to_rebuild:
            task = rebuild_report_for_scope.delay(test_id, scope_type, scope_id, city_id)
            task_ids.append({
                'scope_type': scope_type,
                'scope_id': scope_id,
                'task_id': task.id
            })
            logger.info(f"Task agendada para {scope_type}:{scope_id} (task_id={task.id})")
        
        logger.info(f"Total de {len(task_ids)} tasks agendadas para test_id={test_id}")
        return {
            'success': True,
            'test_id': test_id,
            'scopes_processed': len(task_ids),
            'task_ids': task_ids
        }
        
    except Exception as e:
        logger.error(f"Erro ao agendar rebuild de relatórios: {str(e)}", exc_info=True)
        raise self.retry(exc=e)


@celery_app.task(bind=True, max_retries=1, default_retry_delay=30)
def trigger_rebuild_if_needed(
    self: Task,
    test_id: str,
    scope_type: str,
    scope_id: Optional[str] = None,
    city_id: Optional[str] = None,
    alunos: str = "todos",
) -> Dict[str, Any]:
    """
    Task helper que verifica se precisa rebuild e agenda se necessário.
    Usa debounce para evitar múltiplas execuções.
    """
    print(
        f"[TRIGGER_REBUILD] 🚀 INÍCIO - test_id={test_id}, scope_type={scope_type}, "
        f"scope_id={scope_id}, city_id={city_id}, alunos={alunos}"
    )
    
    from app.report_analysis.debounce import ReportDebounceService

    base_scope_id, alunos_from_key = ReportAggregateService.parse_composed_scope_id(scope_id)
    alunos_arg = (alunos or "").strip().lower()
    if alunos_arg and alunos_arg != "todos":
        alunos_filtro = alunos_arg
    elif alunos_from_key and alunos_from_key != "todos":
        alunos_filtro = alunos_from_key
    else:
        alunos_filtro = alunos_arg or alunos_from_key or "todos"
    if scope_id and "|" not in str(scope_id):
        geo_scope_id = scope_id
    else:
        geo_scope_id = base_scope_id
    cache_scope_id = ReportAggregateService.compose_scope_id(
        geo_scope_id, alunos=alunos_filtro
    )
    
    if city_id and scope_type in ('overall', 'city', 'school', 'teacher'):
        schema = city_id_to_schema_name(city_id)
    else:
        schema = _get_schema_for_scope(scope_type, geo_scope_id)
    _set_tenant_schema(schema)
    
    should_trigger = ReportDebounceService.should_trigger_rebuild(
        test_id, scope_type=scope_type, scope_id=cache_scope_id, kind="test"
    )
    if not should_trigger:
        print(f"[TRIGGER_REBUILD] ⏸️ Rebuild em debounce para {scope_type}:{cache_scope_id}. Ignorando.")
        logger.info(f"Rebuild em debounce para test_id={test_id}. Ignorando.")
        return {
            'success': False,
            'message': 'Rebuild em debounce',
            'test_id': test_id
        }
    
    aggregate = ReportAggregateService.get(test_id, scope_type, cache_scope_id)
    needs_rebuild = (
        not aggregate or 
        aggregate.is_dirty or 
        aggregate.ai_analysis_is_dirty
    )
    print(f"[TRIGGER_REBUILD] 📊 Precisa rebuild: {needs_rebuild}")
    
    if not needs_rebuild:
        print(f"[TRIGGER_REBUILD] ✅ Relatório já está atualizado para {scope_type}:{cache_scope_id}")
        logger.info(f"Relatório já está atualizado para {scope_type}:{cache_scope_id}")
        return {
            'success': True,
            'message': 'Relatório já está atualizado',
            'test_id': test_id,
            'scope_type': scope_type,
            'scope_id': cache_scope_id
        }
    
    try:
        task = rebuild_report_for_scope.delay(
            test_id, scope_type, cache_scope_id, city_id, alunos_filtro
        )
        print(f"[TRIGGER_REBUILD] ✅ Rebuild agendado! Task ID: {task.id}")
        logger.info(f"Rebuild agendado para {scope_type}:{cache_scope_id} (task_id={task.id})")
    except Exception as e:
        print(f"[TRIGGER_REBUILD] ❌ Erro ao agendar rebuild: {type(e).__name__}: {str(e)}")
        logger.error(f"Erro ao agendar rebuild: {type(e).__name__}: {str(e)}")
        raise
    
    return {
        'success': True,
        'message': 'Rebuild agendado',
        'test_id': test_id,
        'scope_type': scope_type,
        'scope_id': cache_scope_id,
        'task_id': task.id
    }


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def rebuild_answer_sheet_report_for_scope(
    self: Task,
    gabarito_id: str,
    scope_type: str,
    scope_id: Optional[str] = None,
    city_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Rebuild do cache de relatório para cartão-resposta (gabarito)."""
    from app.models.answerSheetGabarito import AnswerSheetGabarito
    from app.report_analysis.answer_sheet_aggregate_service import AnswerSheetReportAggregateService
    from app.report_analysis.answer_sheet_report_builder import build_answer_sheet_report_payload
    from app.services.ai_analysis_service import AIAnalysisService

    try:
        if city_id and scope_type in ("overall", "all", "city", "school"):
            schema = city_id_to_schema_name(city_id)
        else:
            schema = _get_schema_for_scope(scope_type, scope_id)
        _set_tenant_schema(schema)

        gab = AnswerSheetGabarito.query.get(gabarito_id)
        if not gab:
            raise ValueError(f"Gabarito {gabarito_id} não encontrado")

        ntype, nid = AnswerSheetReportAggregateService._normalize_scope(scope_type or "overall", scope_id)

        aggregate_cached = AnswerSheetReportAggregateService.get(gabarito_id, ntype, nid)
        use_cached = bool(
            aggregate_cached and not aggregate_cached.is_dirty and aggregate_cached.payload
        )

        if use_cached:
            payload = aggregate_cached.payload or {}
            student_count = (
                (payload.get("total_alunos") or {}).get("total_geral") or {}
            ).get("avaliados", 0)
        else:
            try:
                payload = build_answer_sheet_report_payload(
                    gabarito_id, ntype, nid, include_ai=False
                )
            except LookupError as le:
                logger.warning("Answer sheet report sem dados no escopo: %s", le)
                from app.report_analysis.answer_sheet_report_builder import empty_answer_sheet_payload

                payload = empty_answer_sheet_payload(gab, ntype, nid)
            student_count = (
                (payload.get("total_alunos") or {}).get("total_geral") or {}
            ).get("avaliados", 0)
            AnswerSheetReportAggregateService.save_payload(
                gabarito_id=gabarito_id,
                scope_type=ntype,
                scope_id=nid,
                payload=payload,
                student_count=student_count,
                commit=True,
            )
            db.session.expire_all()

        try:
            ai_service = AIAnalysisService()
            ai_analysis = ai_service.analyze_report_data(
                {
                    "avaliacao": payload.get("avaliacao", {}),
                    "total_alunos": payload.get("total_alunos", {}),
                    "niveis_aprendizagem": payload.get("niveis_aprendizagem", {}),
                    "proficiencia": payload.get("proficiencia", {}),
                    "nota_geral": payload.get("nota_geral", {}),
                    "acertos_por_habilidade": payload.get("acertos_por_habilidade", {}),
                    "scope_type": ntype,
                    "scope_id": nid,
                }
            )
            AnswerSheetReportAggregateService.save_ai_analysis(
                gabarito_id=gabarito_id,
                scope_type=ntype,
                scope_id=nid,
                ai_analysis=ai_analysis,
                commit=True,
            )
            db.session.expire_all()
        except Exception as e:
            logger.error("Erro IA answer_sheet report: %s", e, exc_info=True)
            AnswerSheetReportAggregateService.mark_ai_dirty(
                gabarito_id, ntype, nid, commit=True
            )

        db.session.expire_all()
        final_status = AnswerSheetReportAggregateService.get_status(gabarito_id, ntype, nid)
        return {
            "success": True,
            "gabarito_id": gabarito_id,
            "scope_type": ntype,
            "scope_id": nid,
            "student_count": student_count,
            "final_status": final_status,
        }
    except Exception as e:
        logger.error("Erro rebuild answer_sheet report: %s", e, exc_info=True)
        raise self.retry(exc=e)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=30)
def rebuild_answer_sheet_reports_for_gabarito(
    self: Task, gabarito_id: str, city_id: Optional[str] = None
) -> Dict[str, Any]:
    """Agenda rebuild dos escopos dirty (ou overall inicial) para um gabarito."""
    from app.models.answerSheetReportAggregate import AnswerSheetReportAggregate

    schema = city_id_to_schema_name(city_id) if city_id else None
    _set_tenant_schema(schema)

    aggregates = AnswerSheetReportAggregate.query.filter_by(gabarito_id=gabarito_id).all()
    if not aggregates:
        scopes_to_rebuild = [("overall", None)]
    else:
        scopes_to_rebuild = []
        for agg in aggregates:
            if agg.is_dirty or agg.ai_analysis_is_dirty:
                scopes_to_rebuild.append((agg.scope_type, agg.scope_id))
    if not scopes_to_rebuild:
        return {
            "success": True,
            "gabarito_id": gabarito_id,
            "message": "Nenhum escopo precisa de rebuild",
            "scopes_processed": 0,
        }
    task_ids = []
    for st, sid in scopes_to_rebuild:
        t = rebuild_answer_sheet_report_for_scope.delay(gabarito_id, st, sid, city_id)
        task_ids.append({"scope_type": st, "scope_id": sid, "task_id": t.id})
    return {
        "success": True,
        "gabarito_id": gabarito_id,
        "scopes_processed": len(task_ids),
        "task_ids": task_ids,
    }


@celery_app.task(bind=True, max_retries=1, default_retry_delay=30)
def trigger_rebuild_answer_sheet_if_needed(
    self: Task,
    gabarito_id: str,
    scope_type: str,
    scope_id: Optional[str] = None,
    city_id: Optional[str] = None,
) -> Dict[str, Any]:
    from app.report_analysis.answer_sheet_aggregate_service import AnswerSheetReportAggregateService
    from app.report_analysis.debounce import ReportDebounceService

    if city_id and scope_type in ("overall", "all", "city", "school"):
        schema = city_id_to_schema_name(city_id)
    else:
        schema = _get_schema_for_scope(scope_type, scope_id)
    _set_tenant_schema(schema)

    should_trigger = ReportDebounceService.should_trigger_rebuild(
        gabarito_id, scope_type=scope_type, scope_id=scope_id, kind="answer_sheet"
    )
    if not should_trigger:
        return {
            "success": False,
            "message": "Rebuild em debounce",
            "gabarito_id": gabarito_id,
        }

    ntype, nid = AnswerSheetReportAggregateService._normalize_scope(scope_type or "overall", scope_id)
    aggregate = AnswerSheetReportAggregateService.get(gabarito_id, ntype, nid)
    needs_rebuild = not aggregate or aggregate.is_dirty or aggregate.ai_analysis_is_dirty
    if not needs_rebuild:
        return {
            "success": True,
            "message": "Relatório já está atualizado",
            "gabarito_id": gabarito_id,
            "scope_type": ntype,
            "scope_id": nid,
        }

    task = rebuild_answer_sheet_report_for_scope.delay(gabarito_id, scope_type, scope_id, city_id)
    return {
        "success": True,
        "message": "Rebuild agendado",
        "gabarito_id": gabarito_id,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "task_id": task.id,
    }

