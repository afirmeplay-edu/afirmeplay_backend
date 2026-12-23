# -*- coding: utf-8 -*-
"""
Rotas para filtros hierárquicos de formulários socioeconômicos
Funciona sem necessidade de avaliação
"""

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required
from app.decorators.role_required import role_required, get_current_user_from_token
from app import db
from app.models.city import City
from app.models.school import School
from app.models.grades import Grade
from app.models.studentClass import Class
from app.models.educationStage import EducationStage
from app.models.teacher import Teacher
from app.models.schoolTeacher import SchoolTeacher
from app.models.manager import Manager
from app.socioeconomic_forms.models import Form
from app.socioeconomic_forms.models.form_recipient import FormRecipient
from app.socioeconomic_forms.services.aggregated_results_service import AggregatedResultsService
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import cast, String
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID
import logging
from typing import List, Dict, Any, Optional

bp = Blueprint('form_filters', __name__, url_prefix='/forms')


# ---------- Helpers para INSE x Avaliação (avaliação no filtro) ----------
def _norm_filtro_inse(val, all_values=("all", "todas", "")):
    if not val:
        return None
    s = str(val).strip()
    if not s or s.lower() in all_values:
        return None
    return s


def _obter_series_com_aplicacoes_municipio_inse_saeb(
    municipio_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """Séries do município com avaliações aplicadas (modal INSE/Avaliação e PNEERQ)."""
    try:
        from app.models.test import Test
        from app.models.classTest import ClassTest
        from app.models.grades import Grade

        city = City.query.get(municipio_id)
        if not city:
            return []
        if permissao["scope"] != "all" and user.get("city_id") != city.id:
            return []

        query_series = (
            Grade.query.with_entities(Grade.id, Grade.name)
            .join(Class, Grade.id == Class.grade_id)
            .join(ClassTest, Class.id == ClassTest.class_id)
            .join(School, School.id == cast(Class.school_id, String))
            .join(City, School.city_id == City.id)
            .filter(City.id == city.id)
        )
        from app.services.application_cycle_service import apply_class_test_year_filter

        query_series = apply_class_test_year_filter(query_series)
        if permissao["scope"] == "escola" and user.get("role") == "professor":
            teacher = Teacher.query.filter_by(user_id=user["id"]).first()
            if not teacher:
                return []
            from app.models.teacherClass import TeacherClass

            teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
            teacher_class_ids = [tc.class_id for tc in teacher_classes]
            if not teacher_class_ids:
                return []
            query_series = query_series.filter(Class.id.in_(teacher_class_ids))

        series = query_series.distinct().order_by(Grade.name.asc()).all()
        return [{"id": str(s[0]), "nome": s[1], "name": s[1]} for s in series]
    except Exception as e:
        logging.error("Erro ao obter séries por município (INSE-Avaliação): %s", str(e))
        return []


def _obter_avaliacoes_por_municipio_inse_saeb(
    municipio_id: str,
    user: dict,
    permissao: dict,
    serie_id: Optional[str] = None,
    nome: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Retorna avaliações aplicadas no município (para filtro INSE x Avaliação)."""
    try:
        from app.models.test import Test
        from app.models.classTest import ClassTest
        from app.models.grades import Grade

        city = City.query.get(municipio_id)
        if not city:
            return []
        if permissao['scope'] != 'all' and user.get('city_id') != city.id:
            return []

        serie_param = _norm_filtro_inse(serie_id)
        nome_param = str(nome).strip() if nome else None

        if permissao['scope'] == 'escola':
            from app.permissions.query_filters import filter_tests_by_user
            test_query = Test.query.with_entities(Test.id, Test.title)
            test_query = filter_tests_by_user(test_query, user, 'all', require_school=False)
            test_query = test_query.join(ClassTest, Test.id == ClassTest.test_id)
            test_query = test_query.join(Class, ClassTest.class_id == Class.id)
            test_query = test_query.join(School, School.id == cast(Class.school_id, String))
            test_query = test_query.join(City, School.city_id == City.id)
            test_query = test_query.filter(City.id == city.id)
            from app.services.application_cycle_service import apply_class_test_year_filter

            test_query = apply_class_test_year_filter(test_query)
            if serie_param:
                test_query = test_query.join(Grade, Class.grade_id == Grade.id)
                test_query = test_query.filter(cast(Grade.id, String) == serie_param)
            if nome_param:
                test_query = test_query.filter(Test.title.ilike(f"%{nome_param}%"))
            avaliacoes = test_query.distinct().all()
        else:
            query_avaliacoes = Test.query.with_entities(Test.id, Test.title).join(
                ClassTest, Test.id == ClassTest.test_id
            ).join(Class, ClassTest.class_id == Class.id).join(
                School, School.id == cast(Class.school_id, String)
            ).join(City, School.city_id == City.id).filter(City.id == city.id)
            from app.services.application_cycle_service import apply_class_test_year_filter

            query_avaliacoes = apply_class_test_year_filter(query_avaliacoes)
            if serie_param:
                query_avaliacoes = query_avaliacoes.join(Grade, Class.grade_id == Grade.id)
                query_avaliacoes = query_avaliacoes.filter(cast(Grade.id, String) == serie_param)
            if nome_param:
                query_avaliacoes = query_avaliacoes.filter(Test.title.ilike(f"%{nome_param}%"))
            avaliacoes = query_avaliacoes.distinct().all()

        return [{"id": str(a[0]), "titulo": a[1], "nome": a[1]} for a in avaliacoes]
    except Exception as e:
        logging.error("Erro ao obter avaliações por município (INSE-Avaliação): %s", str(e))
        return []


def _obter_escolas_por_avaliacao_inse_saeb(
    avaliacao_id: str, municipio_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """Retorna escolas onde a avaliação foi aplicada no município."""
    try:
        from app.models.test import Test
        from app.models.classTest import ClassTest

        city = City.query.get(municipio_id)
        if not city:
            return []
        if permissao['scope'] != 'all' and user.get('city_id') != city.id:
            return []

        query_escolas = School.query.with_entities(School.id, School.name).join(
            Class, School.id == cast(Class.school_id, String)
        ).join(ClassTest, Class.id == ClassTest.class_id).join(
            Test, ClassTest.test_id == Test.id
        ).join(City, School.city_id == City.id).filter(
            Test.id == avaliacao_id, City.id == city.id
        )
        from app.services.application_cycle_service import apply_class_test_year_filter

        query_escolas = apply_class_test_year_filter(query_escolas)
        if permissao['scope'] == 'escola':
            if user.get('role') in ['diretor', 'coordenador']:
                manager = Manager.query.filter_by(user_id=user['id']).first()
                if manager and manager.school_id:
                    query_escolas = query_escolas.filter(School.id == manager.school_id)
                else:
                    return []
            elif user.get('role') == 'professor':
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    from app.models.teacherClass import TeacherClass
                    teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                    teacher_class_ids = [tc.class_id for tc in teacher_classes]
                    if teacher_class_ids:
                        query_escolas = query_escolas.filter(Class.id.in_(teacher_class_ids))
                    else:
                        return []
                else:
                    return []
        escolas = query_escolas.distinct().all()
        return [{"id": str(e[0]), "nome": e[1], "name": e[1]} for e in escolas]
    except Exception as e:
        logging.error("Erro ao obter escolas por avaliação (INSE-Avaliação): %s", str(e))
        return []


def _obter_series_por_escola_avaliacao_inse_saeb(
    avaliacao_id: str, escola_id: str, municipio_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """Retorna séries onde a avaliação foi aplicada na escola."""
    try:
        from app.models.test import Test
        from app.models.classTest import ClassTest

        city = City.query.get(municipio_id)
        if not city:
            return []
        if permissao['scope'] != 'all' and user.get('city_id') != city.id:
            return []
        query_series = Grade.query.with_entities(Grade.id, Grade.name).join(
            Class, Grade.id == Class.grade_id
        ).join(ClassTest, Class.id == ClassTest.class_id).join(
            Test, ClassTest.test_id == Test.id
        ).join(School, School.id == cast(Class.school_id, String)).join(
            City, School.city_id == City.id
        ).filter(Test.id == avaliacao_id, School.id == escola_id, City.id == city.id)
        from app.services.application_cycle_service import apply_class_test_year_filter

        query_series = apply_class_test_year_filter(query_series)
        series = query_series.distinct().all()
        return [{"id": str(s[0]), "nome": s[1], "name": s[1]} for s in series]
    except Exception as e:
        logging.error("Erro ao obter séries por escola/avaliação (INSE-Avaliação): %s", str(e))
        return []


def _obter_turmas_por_serie_avaliacao_inse_saeb(
    avaliacao_id: str, escola_id: str, serie_id: str, municipio_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """Retorna turmas onde a avaliação foi aplicada na escola/série."""
    try:
        from app.models.test import Test
        from app.models.classTest import ClassTest

        city = City.query.get(municipio_id)
        if not city:
            return []
        if permissao['scope'] != 'all' and user.get('city_id') != city.id:
            return []
        from app.utils.class_label_helpers import class_filter_option

        query_turmas = Class.query.with_entities(Class.id, Class.name, Class.shift).join(
            ClassTest, Class.id == ClassTest.class_id
        ).join(Test, ClassTest.test_id == Test.id).join(
            School, School.id == cast(Class.school_id, String)
        ).join(City, School.city_id == City.id).join(Grade, Class.grade_id == Grade.id).filter(
            Test.id == avaliacao_id, School.id == escola_id, Grade.id == serie_id, City.id == city.id
        )
        from app.services.application_cycle_service import apply_class_test_year_filter

        query_turmas = apply_class_test_year_filter(query_turmas)
        if permissao['scope'] == 'escola' and user.get('role') == 'professor':
            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if teacher:
                from app.models.teacherClass import TeacherClass
                teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                teacher_class_ids = [tc.class_id for tc in teacher_classes]
                if teacher_class_ids:
                    query_turmas = query_turmas.filter(Class.id.in_(teacher_class_ids))
                else:
                    return []
        turmas = query_turmas.distinct().all()
        out = []
        for t in turmas:
            opt = class_filter_option(t[0], t[1], t[2] if len(t) > 2 else None)
            out.append({**opt, "nome": opt["name"]})
        return out
    except Exception as e:
        logging.error("Erro ao obter turmas por série/avaliação (INSE-Avaliação): %s", str(e))
        return []


def _verificar_permissao_filtros(user: dict) -> Dict[str, Any]:
    """
    Verifica permissões do usuário para acessar filtros baseado no seu papel
    
    Args:
        user: Dicionário com informações do usuário logado
        
    Returns:
        Dict com informações de permissão e filtros aplicáveis
    """
    from app.permissions.rules import get_user_permission_scope
    return get_user_permission_scope(user)


def _obter_estados_disponiveis(user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna estados disponíveis baseado nas permissões do usuário.
    
    Args:
        user: Dicionário com informações do usuário
        permissao: Dicionário com informações de permissão
        
    Returns:
        Lista de estados no formato [{"id": "...", "nome": "..."}]
    """
    try:
        if permissao['scope'] == 'all':
            # Admin vê todos os estados
            estados = db.session.query(City.state).distinct().filter(City.state.isnot(None)).all()
        else:
            # Outros usuários veem apenas estados das suas cidades
            estados = db.session.query(City.state).distinct().filter(
                City.state.isnot(None),
                City.id == user.get('city_id')
            ).all()
        
        return [{"id": estado[0], "nome": estado[0], "name": estado[0]} for estado in estados]
    except Exception as e:
        logging.error(f"Erro ao obter estados: {str(e)}")
        return []


def _obter_municipios_por_estado(estado: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna municípios de um estado específico baseado nas permissões do usuário.
    
    Args:
        estado: Nome do estado
        user: Dicionário com informações do usuário
        permissao: Dicionário com informações de permissão
        
    Returns:
        Lista de municípios no formato [{"id": "...", "nome": "...", "estado_id": "..."}]
    """
    try:
        if permissao['scope'] == 'all':
            # Admin vê todos os municípios do estado
            municipios = City.query.filter(City.state.ilike(f"%{estado}%")).all()
        else:
            # Outros usuários veem apenas seu município
            municipios = City.query.filter(
                City.state.ilike(f"%{estado}%"),
                City.id == user.get('city_id')
            ).all()
        
        return [{"id": str(m.id), "nome": m.name, "name": m.name, "estado_id": m.state} for m in municipios]
    except Exception as e:
        logging.error(f"Erro ao obter municípios: {str(e)}")
        return []


def _obter_escolas_por_municipio(municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna escolas de um município específico, sem necessidade de avaliação.
    
    Args:
        municipio_id: ID do município
        user: Dicionário com informações do usuário
        permissao: Dicionário com informações de permissão
        
    Returns:
        Lista de escolas no formato [{"id": "...", "nome": "...", "name": "..."}]
    """
    try:
        city = City.query.get(municipio_id)
        if not city:
            return []
        
        # Verificar se o usuário tem acesso ao município
        if permissao['scope'] != 'all' and user.get('city_id') != city.id:
            return []
        
        # Buscar escolas do município
        query_escolas = School.query.filter(School.city_id == municipio_id)
        
        # Aplicar filtros baseados no papel do usuário
        if permissao['scope'] == 'escola':
            if user.get('role') in ['diretor', 'coordenador']:
                # Diretor e Coordenador veem apenas sua escola
                manager = Manager.query.filter_by(user_id=user['id']).first()
                if manager and manager.school_id:
                    query_escolas = query_escolas.filter(School.id == manager.school_id)
                else:
                    return []
            elif user.get('role') == 'professor':
                # Professor vê apenas escolas onde está vinculado
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    teacher_schools = SchoolTeacher.query.filter_by(teacher_id=teacher.id).all()
                    school_ids = [ts.school_id for ts in teacher_schools]
                    if school_ids:
                        query_escolas = query_escolas.filter(School.id.in_(school_ids))
                    else:
                        return []
                else:
                    return []
        
        escolas = query_escolas.all()
        return [{
            "id": str(e.id),
            "nome": e.name,
            "name": e.name,
            "city_id": str(e.city_id) if e.city_id else None,
            "municipio_id": str(e.city_id) if e.city_id else None,
            "address": e.address,
            "domain": e.domain
        } for e in escolas]
    except Exception as e:
        logging.error(f"Erro ao obter escolas: {str(e)}")
        return []


def _obter_series_por_escola(escola_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna séries que têm turmas em uma escola específica, sem necessidade de avaliação.
    
    Args:
        escola_id: ID da escola
        user: Dicionário com informações do usuário
        permissao: Dicionário com informações de permissão
        
    Returns:
        Lista de séries no formato [{"id": "...", "nome": "...", "education_stage_id": "..."}]
    """
    try:
        school = School.query.get(escola_id)
        if not school:
            return []
        
        # Verificar se o usuário tem acesso à escola
        if permissao['scope'] == 'escola':
            if user.get('role') in ['diretor', 'coordenador']:
                manager = Manager.query.filter_by(user_id=user['id']).first()
                if not manager or manager.school_id != escola_id:
                    return []
            elif user.get('role') == 'professor':
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    teacher_schools = SchoolTeacher.query.filter_by(teacher_id=teacher.id).all()
                    school_ids = [ts.school_id for ts in teacher_schools]
                    if escola_id not in school_ids:
                        return []
                else:
                    return []
        elif permissao['scope'] == 'municipio':
            if user.get('city_id') != school.city_id:
                return []
        
        # Buscar séries que têm turmas na escola
        query_series = Grade.query.with_entities(Grade.id, Grade.name, Grade.education_stage_id)\
                         .join(Class, Grade.id == Class.grade_id)\
                         .filter(Class.school_id == escola_id)\
                         .distinct()
        
        series = query_series.all()
        return [{
            "id": str(s[0]),
            "nome": s[1],
            "name": s[1],
            "education_stage_id": str(s[2]) if s[2] else None,
            "educationStageId": str(s[2]) if s[2] else None
        } for s in series]
    except Exception as e:
        logging.error(f"Erro ao obter séries: {str(e)}")
        return []


def _obter_turmas_por_serie(serie_id: str, escola_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna turmas de uma série específica em uma escola, sem necessidade de avaliação.
    
    Args:
        serie_id: ID da série
        escola_id: ID da escola
        user: Dicionário com informações do usuário
        permissao: Dicionário com informações de permissão
        
    Returns:
        Lista de turmas no formato [{"id": "...", "nome": "...", "name": "..."}]
    """
    try:
        school = School.query.get(escola_id)
        if not school:
            return []
        
        grade = Grade.query.get(serie_id)
        if not grade:
            return []
        
        # Verificar se o usuário tem acesso à escola
        if permissao['scope'] == 'escola':
            if user.get('role') in ['diretor', 'coordenador']:
                manager = Manager.query.filter_by(user_id=user['id']).first()
                if not manager or manager.school_id != escola_id:
                    return []
            elif user.get('role') == 'professor':
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    teacher_schools = SchoolTeacher.query.filter_by(teacher_id=teacher.id).all()
                    school_ids = [ts.school_id for ts in teacher_schools]
                    if escola_id not in school_ids:
                        return []
                else:
                    return []
        elif permissao['scope'] == 'municipio':
            if user.get('city_id') != school.city_id:
                return []
        
        # Buscar turmas da série na escola
        query_turmas = Class.query.filter(
            Class.grade_id == serie_id,
            Class.school_id == escola_id
        )
        
        # Aplicar filtros específicos para professores
        if permissao['scope'] == 'escola' and user.get('role') == 'professor':
            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if teacher:
                from app.models.teacherClass import TeacherClass
                teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                teacher_class_ids = [tc.class_id for tc in teacher_classes]
                if teacher_class_ids:
                    query_turmas = query_turmas.filter(Class.id.in_(teacher_class_ids))
                else:
                    return []
            else:
                return []
        
        turmas = query_turmas.all()
        return [{
            "id": str(t.id),
            "nome": t.name or f"Turma {t.id}",
            "name": t.name or f"Turma {t.id}",
            "grade_id": str(t.grade_id) if t.grade_id else None,
            "school_id": str(t.school_id) if t.school_id else None
        } for t in turmas]
    except Exception as e:
        logging.error(f"Erro ao obter turmas: {str(e)}")
        return []


def _obter_formularios_por_municipio(estado: str, municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna formulários aplicados no município (com respostas no escopo).
    Usado na tela de resultados para preencher o filtro "Formulário".

    Campos adicionais (Etapa 1, backward-compatible):
    gradeNames, schoolsCount, responsesCompleted, createdAt, seriesSort.
    """
    try:
        from app.socioeconomic_forms.models import FormResponse
        from app.models import Grade

        filters = {'state': estado, 'municipio': municipio_id}
        forms = AggregatedResultsService._find_forms_for_scope(filters)

        all_grade_ids = set()
        for form in forms:
            for gid in (form.selected_grades or []):
                all_grade_ids.add(str(gid))
        grade_name_by_id = {}
        if all_grade_ids:
            for g in Grade.query.filter(Grade.id.in_(list(all_grade_ids))).all():
                grade_name_by_id[str(g.id)] = g.name

        result = []
        for form in forms:
            custom_name = (form.custom_title or '').strip() or form.title
            grade_ids = [str(g) for g in (form.selected_grades or [])]
            grade_names = [grade_name_by_id.get(gid, gid) for gid in grade_ids]
            schools_count = len(form.selected_schools or [])
            responses_completed = FormResponse.query.filter_by(
                form_id=form.id, status='completed'
            ).count()
            created_at = form.created_at.isoformat() if form.created_at else None
            result.append({
                'id': str(form.id),
                'titulo': form.title,
                'title': form.title,
                'customName': custom_name,
                'custom_name': custom_name,
                'name': custom_name,
                'nome': custom_name,
                'formType': form.form_type or '',
                'selectedGrades': form.selected_grades or [],
                'selectedClasses': form.selected_classes or [],
                'gradeNames': grade_names,
                'grade_names': grade_names,
                'schoolsCount': schools_count,
                'schools_count': schools_count,
                'responsesCompleted': responses_completed,
                'responses_completed': responses_completed,
                'createdAt': created_at,
                'created_at': created_at,
            })

        # Com respostas primeiro; depois por série (nome)
        def _sort_key(item):
            grades = item.get('gradeNames') or []
            series_sort = ', '.join(grades) if grades else 'zzz'
            return (-int(item.get('responsesCompleted') or 0), series_sort.lower(), (item.get('customName') or '').lower())

        result.sort(key=_sort_key)
        return result
    except Exception as e:
        logging.error("Erro ao obter formulários por município: %s", str(e))
        return []


def _obter_escolas_por_formulario_municipio(
    form_id: str, municipio_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """
    Retorna escolas do município onde o formulário foi aplicado.
    Considera Form.selected_schools e, se vazio, FormRecipient.school_id no município.

    Args:
        form_id: ID do formulário
        municipio_id: ID do município
        user: Usuário logado
        permissao: Retorno de get_user_permission_scope

    Returns:
        Lista no formato [{"id": "...", "nome": "...", "name": "..."}]
    """
    try:
        from app.socioeconomic_forms.services.filter_utils import form_matches_request_year

        form = Form.query.get(form_id)
        if not form or not form_matches_request_year(form):
            return []

        city = City.query.get(municipio_id)
        if not city:
            return []

        if permissao['scope'] != 'all' and user.get('city_id') != city.id:
            return []

        # Escolas do formulário no município: selected_schools ou FormRecipient
        school_ids = set()
        if form.selected_schools:
            for sid in form.selected_schools:
                school_ids.add(str(sid))
        if not school_ids:
            recipients = FormRecipient.query.filter_by(form_id=form_id).filter(
                FormRecipient.school_id.isnot(None)
            ).all()
            for r in recipients:
                if r.school_id:
                    school_ids.add(str(r.school_id))

        if not school_ids:
            return []

        query_escolas = School.query.filter(
            School.id.in_(list(school_ids)),
            School.city_id == municipio_id
        )

        if permissao['scope'] == 'escola':
            if user.get('role') in ['diretor', 'coordenador']:
                manager = Manager.query.filter_by(user_id=user['id']).first()
                if manager and manager.school_id:
                    query_escolas = query_escolas.filter(School.id == manager.school_id)
                else:
                    return []
            elif user.get('role') == 'professor':
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    teacher_schools = SchoolTeacher.query.filter_by(teacher_id=teacher.id).all()
                    ids_teacher = [ts.school_id for ts in teacher_schools]
                    if ids_teacher:
                        query_escolas = query_escolas.filter(School.id.in_(ids_teacher))
                    else:
                        return []
                else:
                    return []
        elif permissao['scope'] == 'municipio':
            query_escolas = query_escolas.filter(School.city_id == user.get('city_id'))

        escolas = query_escolas.all()
        return [{
            "id": str(e.id),
            "nome": e.name,
            "name": e.name,
            "city_id": str(e.city_id) if e.city_id else None,
            "municipio_id": str(e.city_id) if e.city_id else None,
        } for e in escolas]
    except Exception as e:
        logging.error("Erro ao obter escolas por formulário e município: %s", str(e))
        return []


# ==================== ROTA UNIFICADA ====================

@bp.route('/filter-options', methods=['GET'])
@jwt_required()
@role_required("admin", "tecadm", "diretor", "coordenador", "professor")
def obter_opcoes_filtros():
    """
    Retorna opções hierárquicas de filtros para formulários socioeconômicos.
    Funciona sem necessidade de avaliação.
    
    Hierarquia: Estado → Município → Escola → Série → Turma
    
    Query Parameters (todos opcionais, seguindo a hierarquia):
    - estado: Estado selecionado
    - municipio: Município selecionado (requer estado)
    - escola: Escola selecionada (requer municipio)
    - serie: Série selecionada (requer escola)
    - turma: Turma selecionada (requer serie)
    
    Exemplos:
    - GET /forms/filter-options → Retorna apenas estados
    - GET /forms/filter-options?estado=SP → Retorna estados + municípios de SP
    - GET /forms/filter-options?estado=SP&municipio=123 → Retorna estados + municípios + escolas
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Verificar permissões
        permissao = _verificar_permissao_filtros(user)
        if not permissao['permitted']:
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403
        
        # Extrair parâmetros (todos opcionais)
        estado = request.args.get('estado')
        municipio = request.args.get('municipio')
        escola = request.args.get('escola')
        serie = request.args.get('serie')
        turma = request.args.get('turma')
        custom_name = request.args.get('customName') or request.args.get('custom_name')
        
        response = {}
        
        # 1. SEMPRE retornar estados (nível 0)
        response["estados"] = _obter_estados_disponiveis(user, permissao)
        
        # 2. Se estado fornecido, retornar municípios (nível 1)
        if estado:
            response["municipios"] = _obter_municipios_por_estado(estado, user, permissao)
            
            # 3. Se município fornecido, retornar escolas (nível 2)
            if municipio:
                response["escolas"] = _obter_escolas_por_municipio(municipio, user, permissao)
                
                # 4. Se escola fornecido, retornar séries (nível 3)
                if escola:
                    response["series"] = _obter_series_por_escola(escola, user, permissao)
                    
                    # 5. Se série fornecido, retornar turmas (nível 4)
                    if serie:
                        response["turmas"] = _obter_turmas_por_serie(serie, escola, user, permissao)
        
        return jsonify(response), 200
        
    except Exception as e:
        logging.error(f"Erro ao obter opções de filtros: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao obter opções de filtros", "details": str(e)}), 500


# ==================== FILTROS PARA TELA DE RESULTADOS (COM FORMULÁRIO) ====================

@bp.route('/results/filter-options', methods=['GET'])
@jwt_required()
@role_required("admin", "tecadm", "diretor", "coordenador", "professor")
def obter_opcoes_filtros_resultados():
    """
    Retorna opções hierárquicas de filtros para a tela de RESULTADOS de formulários.
    Inclui "formulário" na cascata: Estado → Município → Formulário → Escola → Série → Turma.

    Query Parameters (cascata):
    - estado: Estado selecionado
    - municipio: ID do município (requer estado)
    - formulario: ID do formulário (requer estado + municipio)
    - escola: ID da escola (requer formulario)
    - serie: ID da série (requer escola)
    - turma: ID da turma (requer serie)

    Exemplos:
    - GET /forms/results/filter-options → estados
    - GET /forms/results/filter-options?estado=SP → estados + municipios
    - GET /forms/results/filter-options?estado=SP&municipio=uuid → estados + municipios + formularios
    - GET /forms/results/filter-options?estado=SP&municipio=uuid&formulario=uuid → + escolas
    - Com escola/serie → + series, turmas
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        permissao = _verificar_permissao_filtros(user)
        if not permissao['permitted']:
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403

        estado = request.args.get('estado')
        municipio = request.args.get('municipio')
        formulario = request.args.get('formulario')
        escola = request.args.get('escola')
        serie = request.args.get('serie')

        response = {}

        response["estados"] = _obter_estados_disponiveis(user, permissao)

        if estado:
            response["municipios"] = _obter_municipios_por_estado(estado, user, permissao)

            if municipio:
                response["formularios"] = _obter_formularios_por_municipio(estado, municipio, user, permissao)

                if formulario:
                    response["escolas"] = _obter_escolas_por_formulario_municipio(
                        formulario, municipio, user, permissao
                    )

                    if escola:
                        response["series"] = _obter_series_por_escola(escola, user, permissao)

                    if serie:
                        response["turmas"] = _obter_turmas_por_serie(serie, escola, user, permissao)

        return jsonify(response), 200

    except Exception as e:
        logging.error("Erro ao obter opções de filtros (resultados): %s", str(e), exc_info=True)
        return jsonify({"error": "Erro ao obter opções de filtros", "details": str(e)}), 500


# ==================== FILTROS INSE x AVALIAÇÃO (FORMULÁRIO + AVALIAÇÃO) ====================

@bp.route('/results/inse-saeb/filter-options', methods=['GET'])
@bp.route('/results/inse-avaliacao/filter-options', methods=['GET'])
@jwt_required()
@role_required("admin", "tecadm", "diretor", "coordenador", "professor")
def obter_opcoes_filtros_inse_saeb():
    """
    Retorna opções hierárquicas de filtros para o relatório INSE x Avaliação.
    Hierarquia: Estado → Município → Formulário → Avaliação → Escola → Série → Turma.

    Query Parameters (cascata):
    - estado, municipio: obrigatórios para formulários e avaliações
    - formulario: ID do formulário (requer estado + municipio)
    - avaliacao: ID da avaliação (requer estado + municipio)
    - escola: ID da escola (requer avaliacao)
    - serie: ID da série (requer escola)
    - turma: ID da turma (requer serie)
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        permissao = _verificar_permissao_filtros(user)
        if not permissao['permitted']:
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403

        estado = request.args.get('estado')
        municipio = request.args.get('municipio')
        formulario = request.args.get('formulario')
        avaliacao = request.args.get('avaliacao')
        escola = request.args.get('escola')
        serie = request.args.get('serie')
        serie_filtro = request.args.get('serie_filtro')
        nome_filtro = request.args.get('nome')

        response = {}

        response["estados"] = _obter_estados_disponiveis(user, permissao)

        if estado:
            response["municipios"] = _obter_municipios_por_estado(estado, user, permissao)

            if municipio:
                response["formularios"] = _obter_formularios_por_municipio(estado, municipio, user, permissao)
                response["avaliacoes"] = _obter_avaliacoes_por_municipio_inse_saeb(
                    municipio,
                    user,
                    permissao,
                    serie_id=serie_filtro,
                    nome=nome_filtro,
                )
                if not avaliacao:
                    response["series_disponiveis"] = _obter_series_com_aplicacoes_municipio_inse_saeb(
                        municipio, user, permissao
                    )

                avaliacao_especifica = bool(avaliacao) and str(avaliacao).strip().lower() != "all"

                if formulario or avaliacao:
                    escolas_form = (
                        _obter_escolas_por_formulario_municipio(
                            formulario, municipio, user, permissao
                        )
                        if formulario
                        else []
                    )
                    escolas_avaliacao = (
                        _obter_escolas_por_avaliacao_inse_saeb(
                            avaliacao, municipio, user, permissao
                        )
                        if avaliacao_especifica
                        else []
                    )
                    if formulario and avaliacao_especifica and escolas_form and escolas_avaliacao:
                        ids_av = {e["id"] for e in escolas_avaliacao}
                        response["escolas"] = [e for e in escolas_form if e["id"] in ids_av]
                    elif formulario:
                        # avaliacao=all (ou sem avaliação): escolas do formulário
                        response["escolas"] = escolas_form
                    else:
                        response["escolas"] = escolas_avaliacao

                if escola and (formulario or avaliacao):
                    if avaliacao_especifica:
                        response["series"] = _obter_series_por_escola_avaliacao_inse_saeb(
                            avaliacao, escola, municipio, user, permissao
                        )
                        if serie:
                            response["turmas"] = _obter_turmas_por_serie_avaliacao_inse_saeb(
                                avaliacao, escola, serie, municipio, user, permissao
                            )
                    else:
                        response["series"] = _obter_series_por_escola(escola, user, permissao)
                        if serie:
                            response["turmas"] = _obter_turmas_por_serie(
                                serie, escola, user, permissao
                            )

        return jsonify(response), 200

    except Exception as e:
        logging.error("Erro ao obter opções de filtros INSE-Avaliação: %s", str(e), exc_info=True)
        return jsonify({"error": "Erro ao obter opções de filtros", "details": str(e)}), 500


# ==================== ROTAS DIRETAS ====================

@bp.route('/schools/city/<string:city_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "tecadm", "diretor", "coordenador", "professor")
def buscar_escolas_por_cidade(city_id):
    """
    Busca escolas de um município específico.
    
    Args:
        city_id: ID do município (path parameter)
        
    Returns:
        Lista de escolas do município
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Verificar permissões
        permissao = _verificar_permissao_filtros(user)
        if not permissao['permitted']:
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403
        
        escolas = _obter_escolas_por_municipio(city_id, user, permissao)
        return jsonify(escolas), 200
        
    except Exception as e:
        logging.error(f"Erro ao buscar escolas por cidade: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao buscar escolas", "details": str(e)}), 500


@bp.route('/grades/school/<string:school_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "tecadm", "diretor", "coordenador", "professor")
def buscar_series_por_escola(school_id):
    """
    Busca séries que têm turmas em uma escola específica.
    
    Args:
        school_id: ID da escola (path parameter)
        
    Returns:
        Lista de séries da escola
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Verificar permissões
        permissao = _verificar_permissao_filtros(user)
        if not permissao['permitted']:
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403
        
        series = _obter_series_por_escola(school_id, user, permissao)
        return jsonify(series), 200
        
    except Exception as e:
        logging.error(f"Erro ao buscar séries por escola: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao buscar séries", "details": str(e)}), 500


@bp.route('/classes/grade/<string:grade_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "tecadm", "diretor", "coordenador", "professor")
def buscar_turmas_por_serie(grade_id):
    """
    Busca turmas de uma série específica.
    Opcionalmente filtra por escola via query parameter.
    
    Args:
        grade_id: ID da série (path parameter)
        
    Query Parameters:
        escola: ID da escola (opcional) - se fornecido, filtra turmas da série na escola
        
    Returns:
        Lista de turmas da série
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Verificar permissões
        permissao = _verificar_permissao_filtros(user)
        if not permissao['permitted']:
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403
        
        escola_id = request.args.get('escola')
        
        if escola_id:
            # Se escola fornecida, usar função que filtra por escola também
            turmas = _obter_turmas_por_serie(grade_id, escola_id, user, permissao)
        else:
            # Buscar todas as turmas da série (respeitando permissões)
            grade = Grade.query.get(grade_id)
            if not grade:
                return jsonify([]), 200
            
            query_turmas = Class.query.filter(Class.grade_id == grade_id)
            
            # Aplicar filtros de permissão
            if permissao['scope'] == 'escola':
                if user.get('role') in ['diretor', 'coordenador']:
                    manager = Manager.query.filter_by(user_id=user['id']).first()
                    if manager and manager.school_id:
                        query_turmas = query_turmas.filter(Class.school_id == manager.school_id)
                    else:
                        return jsonify([]), 200
                elif user.get('role') == 'professor':
                    teacher = Teacher.query.filter_by(user_id=user['id']).first()
                    if teacher:
                        from app.models.teacherClass import TeacherClass
                        teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                        teacher_class_ids = [tc.class_id for tc in teacher_classes]
                        if teacher_class_ids:
                            query_turmas = query_turmas.filter(Class.id.in_(teacher_class_ids))
                        else:
                            return jsonify([]), 200
                    else:
                        return jsonify([]), 200
            elif permissao['scope'] == 'municipio':
                city_id = user.get('city_id')
                if city_id:
                    query_turmas = query_turmas.join(School, Class.school_id == cast(School.id, PostgresUUID)).filter(School.city_id == city_id)
            
            turmas_objs = query_turmas.all()
            turmas = [{
                "id": str(t.id),
                "nome": t.name or f"Turma {t.id}",
                "name": t.name or f"Turma {t.id}",
                "grade_id": str(t.grade_id) if t.grade_id else None,
                "school_id": str(t.school_id) if t.school_id else None
            } for t in turmas_objs]
        
        return jsonify(turmas), 200
        
    except Exception as e:
        logging.error(f"Erro ao buscar turmas por série: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao buscar turmas", "details": str(e)}), 500


@bp.route('/grades/<string:grade_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "tecadm", "diretor", "coordenador", "professor")
def buscar_serie_por_id(grade_id):
    """
    Busca informações de uma série específica por ID.
    
    Args:
        grade_id: ID da série (path parameter)
        
    Returns:
        Informações da série incluindo education_stage_id
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        grade = Grade.query.get(grade_id)
        if not grade:
            return jsonify({"error": "Série não encontrada"}), 404
        
        # Buscar education stage
        education_stage = EducationStage.query.get(grade.education_stage_id) if grade.education_stage_id else None
        
        return jsonify({
            "id": str(grade.id),
            "name": grade.name,
            "nome": grade.name,
            "education_stage_id": str(grade.education_stage_id) if grade.education_stage_id else None,
            "educationStageId": str(grade.education_stage_id) if grade.education_stage_id else None,
            "education_stage": {
                "id": str(education_stage.id),
                "name": education_stage.name,
                "nome": education_stage.name
            } if education_stage else None
        }), 200
        
    except Exception as e:
        logging.error(f"Erro ao buscar série: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao buscar série", "details": str(e)}), 500

