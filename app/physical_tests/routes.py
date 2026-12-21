# -*- coding: utf-8 -*-
"""
Rotas para formulários físicos
Sistema de correção: AnswerSheetCorrectionNewGrid (novo pipeline OMR robusto)
Suporta correção única (síncrona) e em lote (assíncrona com polling)
"""

from flask import Blueprint, request, jsonify, send_file
from io import BytesIO
from flask_jwt_extended import jwt_required, get_jwt_identity, get_jwt
from app.decorators.role_required import role_required, get_current_user_from_token as get_user_for_permission_check
from app.decorators import requires_city_context
from app import db
from app.models.test import Test
from app.models.student import Student
from app.models.user import User
from app.models.evaluationResult import EvaluationResult
from app.models.physicalTestForm import PhysicalTestForm
from app.models.classTest import ClassTest
from app.models.studentClass import Class
from app.models.school import School
from app.models.grades import Grade
from app.models.testQuestion import TestQuestion
from app.models.question import Question
from app.models.answerSheetGabarito import AnswerSheetGabarito
from app.physical_tests.pdf_generator import PhysicalTestPDFGenerator
from app.physical_tests.form_service import PhysicalTestFormService
from app.services.cartao_resposta.correction_new_grid import AnswerSheetCorrectionNewGrid  # NOVO SISTEMA DE CORREÇÃO
from app.config import Config
from app.services.progress_store import (
    create_job, update_item_processing, update_item_done,
    update_item_error, complete_job, get_job
)
from typing import Dict, List, Optional
import tempfile
import threading
import uuid
import logging
import base64
import os
import json

bp = Blueprint('physical_tests', __name__, url_prefix='/physical-tests')


# ============================================================================
# FUNÇÕES AUXILIARES
# ============================================================================

def _generate_complete_structure(num_questions: int, use_blocks: bool,
                                 blocks_config: Dict, questions_options: Dict = None) -> Dict:
    """
    Gera estrutura completa de questões e alternativas por bloco
    Formato (será salvo em blocks_config['topology']):
    {
        "blocks": [
            {
                "block_id": 1,
                "questions": [
                    {"q": 1, "alternatives": ["A", "B"]},
                    {"q": 2, "alternatives": ["A", "B", "C", "D"]},
                    ...
                ]
            },
            ...
        ]
    }
    """
    # Processar questions_options: garantir formato correto
    questions_map = {}
    if questions_options:
        for key, value in questions_options.items():
            try:
                q_num = int(key)
                if isinstance(value, list) and len(value) >= 2:
                    questions_map[q_num] = value
                else:
                    questions_map[q_num] = ['A', 'B', 'C', 'D']
            except (ValueError, TypeError):
                continue
    
    # Se questions_map vazio, preencher com padrão
    if not questions_map:
        for q in range(1, num_questions + 1):
            questions_map[q] = ['A', 'B', 'C', 'D']
    else:
        # Garantir que todas questões existam
        for q in range(1, num_questions + 1):
            if q not in questions_map:
                questions_map[q] = ['A', 'B', 'C', 'D']
    
    # Estrutura topology (sem use_blocks, apenas blocks)
    topology = {}
    
    if use_blocks:
        # Organizar por blocos
        num_blocks = blocks_config.get('num_blocks', 1)
        questions_per_block = blocks_config.get('questions_per_block', 12)
        
        blocks = []
        for block_num in range(1, num_blocks + 1):
            start_question = (block_num - 1) * questions_per_block + 1
            end_question = min(block_num * questions_per_block, num_questions)
            
            questions = []
            for q_num in range(start_question, end_question + 1):
                alternatives = questions_map.get(q_num, ['A', 'B', 'C', 'D'])
                questions.append({
                    "q": q_num,
                    "alternatives": alternatives
                })
            
            blocks.append({
                "block_id": block_num,
                "questions": questions
            })
        
        topology["blocks"] = blocks
    else:
        # Sem blocos: um único bloco com todas questões
        questions = []
        for q_num in range(1, num_questions + 1):
            alternatives = questions_map.get(q_num, ['A', 'B', 'C', 'D'])
            questions.append({
                "q": q_num,
                "alternatives": alternatives
            })
        
        topology["blocks"] = [{
            "block_id": 1,
            "questions": questions
        }]
    
    return topology


def _extrair_respostas_corretas(test_id: str) -> Dict[int, str]:
    """
    Extrai respostas corretas das questões da prova e converte para formato {1: "A", 2: "B", ...}
    
    Args:
        test_id: ID da prova
        
    Returns:
        Dict com número da questão (order) como chave e letra correta como valor
    """
    letters = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
    correct_answers = {}
    
    # Buscar questões da prova ordenadas por TestQuestion.order
    test_questions = TestQuestion.query.filter_by(test_id=test_id).order_by(TestQuestion.order).all()
    if not test_questions:
        logging.warning(f"Nenhuma questão encontrada para prova {test_id}")
        return correct_answers
    
    # Buscar questões completas
    question_ids = [tq.question_id for tq in test_questions]
    questions = Question.query.filter(Question.id.in_(question_ids)).all()
    questions_dict = {q.id: q for q in questions}
    
    # Para cada questão, converter correct_answer para letra
    for tq in test_questions:
        question = questions_dict.get(tq.question_id)
        if not question or not question.correct_answer:
            logging.warning(f"Questão {tq.question_id} não encontrada ou sem correct_answer")
            continue
        
        question_num = tq.order  # Número da questão na prova (baseado em order)
        correct_answer = str(question.correct_answer).strip()
        letter = None
        
        # Caso 1: Já é uma letra (A, B, C, D...)
        if correct_answer.upper() in letters:
            letter = correct_answer.upper()
        
        # Caso 2: É um ID do tipo "option-0", "option-1", etc.
        elif correct_answer.startswith('option-'):
            try:
                index = int(correct_answer.split('-')[1])
                if 0 <= index < len(letters):
                    letter = letters[index]
            except (ValueError, IndexError):
                pass
        
        # Caso 3: É um UUID ou outro ID - buscar nas alternativas
        if not letter and question.alternatives:
            alternatives = question.alternatives
            if isinstance(alternatives, str):
                try:
                    alternatives = json.loads(alternatives)
                except:
                    alternatives = []
            
            if isinstance(alternatives, list):
                for idx, alt in enumerate(alternatives):
                    if isinstance(alt, dict):
                        alt_id = alt.get('id', '')
                        if alt_id == correct_answer:
                            if idx < len(letters):
                                letter = letters[idx]
                                break
                    elif isinstance(alt, str):
                        # Se alternativa é string e correct_answer também, comparar
                        if correct_answer.lower() == alt.strip().lower():
                            if idx < len(letters):
                                letter = letters[idx]
                                break
        
        # Caso 4: É texto - buscar nas alternativas por texto
        if not letter and question.alternatives:
            alternatives = question.alternatives
            if isinstance(alternatives, str):
                try:
                    alternatives = json.loads(alternatives)
                except:
                    alternatives = []
            
            if isinstance(alternatives, list):
                for idx, alt in enumerate(alternatives):
                    alt_text = ''
                    if isinstance(alt, dict):
                        alt_text = alt.get('text', alt.get('answer', ''))
                    elif isinstance(alt, str):
                        alt_text = alt
                    
                    if alt_text and correct_answer.lower() == alt_text.strip().lower():
                        if idx < len(letters):
                            letter = letters[idx]
                            break
        
        if letter:
            correct_answers[question_num] = letter
        else:
            logging.warning(f"Questão {question_num} (ID: {question.id}): Não foi possível converter correct_answer '{correct_answer}' para letra")
    
    return correct_answers


def _extrair_questions_options(test_id: str) -> Dict[int, List[str]]:
    """
    Extrai alternativas disponíveis por questão
    Retorna: {1: ["A", "B", "C"], 2: ["A", "B", "C", "D"], ...}
    
    Args:
        test_id: ID da prova
        
    Returns:
        Dict com número da questão como chave e lista de letras como valor
    """
    letters = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
    questions_options = {}
    
    # Buscar questões da prova ordenadas por TestQuestion.order
    test_questions = TestQuestion.query.filter_by(test_id=test_id).order_by(TestQuestion.order).all()
    if not test_questions:
        return questions_options
    
    # Buscar questões completas
    question_ids = [tq.question_id for tq in test_questions]
    questions = Question.query.filter(Question.id.in_(question_ids)).all()
    questions_dict = {q.id: q for q in questions}
    
    # Para cada questão, extrair alternativas
    for tq in test_questions:
        question = questions_dict.get(tq.question_id)
        if not question:
            continue
        
        question_num = tq.order
        alternatives_list = []
        
        if question.alternatives:
            alternatives = question.alternatives
            if isinstance(alternatives, str):
                try:
                    alternatives = json.loads(alternatives)
                except:
                    alternatives = []
            
            if isinstance(alternatives, list):
                for idx, alt in enumerate(alternatives):
                    if idx < len(letters):
                        alternatives_list.append(letters[idx])
        else:
            # Se não tem alternativas definidas, usar padrão A, B, C, D
            alternatives_list = ['A', 'B', 'C', 'D']
        
        # Garantir pelo menos 2 alternativas
        if len(alternatives_list) < 2:
            alternatives_list = ['A', 'B', 'C', 'D']
        
        questions_options[question_num] = alternatives_list
    
    return questions_options


def get_current_user_from_token():
    """Extrai informações do usuário do token JWT"""
    try:
        user_id = get_jwt_identity()
        if not user_id:
            return None
        
        user = User.query.get(user_id)
        if not user:
            return None
        
        return {
            'id': user.id,
            'name': user.name,
            'email': user.email,
            'role': user.role
        }
    except Exception as e:
        print(f"❌ Erro ao extrair usuário do token: {str(e)}")
        return None

# ============================================================================
# ROTA DE ESCOPO DA AVALIAÇÃO (para montar filtros no front)
# ============================================================================

@bp.route('/test/<string:test_id>/scope', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def get_physical_test_scope(test_id):
    """
    Retorna em quais escolas, séries e turmas a avaliação foi aplicada (ClassTest).
    Usado pelo front para montar filtros e o usuário escolher para o quê gerar formulários.

    Returns:
        200 com:
        - test_id, test_title
        - schools: [{ id, name, grades: [{ id, name, classes: [{ id, name }] }] }]
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401

        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada"}), 404

        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você só pode ver escopo de suas próprias provas"}), 403

        class_tests = ClassTest.query.filter_by(test_id=test_id).all()
        if not class_tests:
            return jsonify({
                "test_id": test_id,
                "test_title": test.title,
                "schools": []
            }), 200

        class_ids = [ct.class_id for ct in class_tests]
        classes = Class.query.filter(Class.id.in_(class_ids)).all()

        # Montar árvore: escola -> série -> turmas (apenas turmas com ClassTest para este test_id)
        schools_map = {}
        for c in classes:
            school_id = str(c.school_id) if c.school_id else None
            grade_id = str(c.grade_id) if c.grade_id else None
            if not school_id:
                continue
            school = School.query.get(school_id)
            school_name = school.name if school else str(school_id)
            if school_id not in schools_map:
                schools_map[school_id] = {"id": school_id, "name": school_name, "grades": {}}
            grades_map = schools_map[school_id]["grades"]
            if grade_id not in grades_map:
                grade = Grade.query.get(grade_id) if grade_id else None
                grade_name = grade.name if grade else str(grade_id)
                grades_map[grade_id] = {"id": grade_id, "name": grade_name, "classes": []}
            grades_map[grade_id]["classes"].append({"id": str(c.id), "name": c.name or str(c.id)})

        schools = []
        for s in schools_map.values():
            grades_list = [{"id": g["id"], "name": g["name"], "classes": g["classes"]} for g in s["grades"].values()]
            schools.append({"id": s["id"], "name": s["name"], "grades": grades_list})

        return jsonify({
            "test_id": test_id,
            "test_title": test.title,
            "schools": schools
        }), 200
    except Exception as e:
        logging.error(f"Erro ao obter escopo da prova física: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


# ============================================================================
# ROTAS DE GERAÇÃO DE FORMULÁRIOS
# ============================================================================

@bp.route('/test/<string:test_id>/generate-forms', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def generate_physical_forms(test_id):
    """
    Dispara geração ASSÍNCRONA de formulários físicos usando Celery.

    Fluxo atual: Arch4 + PDF Overlay — 1× WeasyPrint (prova base) + 1× WeasyPrint (template OMR)
    + por aluno apenas overlay ReportLab (nome, escola, turma, QR) aplicado sobre o template.
    A geração é feita em background para evitar timeout em turmas grandes.
    O frontend deve fazer polling na rota /task/<task_id>/status para acompanhar o progresso.
    
    Body:
        - force_regenerate (opcional): Forçar regeneração mesmo se já existirem formulários (padrão: false)
        - school_ids (opcional): Lista de IDs de escolas para gerar apenas para essas escolas
        - grade_ids (opcional): Lista de IDs de séries para gerar apenas para essas séries
        - class_ids (opcional): Lista de IDs de turmas para gerar apenas para essas turmas
        Filtros são aplicados em cascata (escola -> série -> turma). Se não enviar nenhum, gera para todas as turmas aplicadas.
    
    Returns:
        202 Accepted com:
        - status: "processing"
        - task_id: ID da task Celery para polling
        - polling_url: URL para verificar status
        - test_id: ID da prova
        - test_title: Título da prova
    
    Example Response:
        {
            "status": "processing",
            "message": "Formulários sendo gerados em background",
            "task_id": "abc-123-def-456",
            "test_id": "test-uuid",
            "test_title": "Avaliação de Matemática",
            "polling_url": "/physical-tests/task/abc-123-def-456/status"
        }
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Verificar se a prova existe
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada"}), 404
        
        # Verificar permissões do professor
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você só pode gerar formulários para suas próprias provas"}), 403
        
        # Obter dados da requisição
        try:
            data = request.get_json() or {}
        except:
            data = {}
        force_regenerate = data.get('force_regenerate', False)
        school_ids = data.get('school_ids')  # opcional: list
        grade_ids = data.get('grade_ids')  # opcional: list
        class_ids = data.get('class_ids')  # opcional: list
        if school_ids is not None and not isinstance(school_ids, list):
            school_ids = [school_ids] if school_ids else []
        if grade_ids is not None and not isinstance(grade_ids, list):
            grade_ids = [grade_ids] if grade_ids else []
        if class_ids is not None and not isinstance(class_ids, list):
            class_ids = [class_ids] if class_ids else []

        # Extrair blocks_config do payload
        blocks_config = data.get('blocks_config')
        print(f"[ROTA] ========== INÍCIO GERAÇÃO FORMULÁRIOS ==========")
        print(f"[ROTA] test_id: {test_id}")
        print(f"[ROTA] Payload recebido: {data}")
        print(f"[ROTA] blocks_config recebido: {blocks_config}")
        
        if not blocks_config:
            # Se não vier como objeto, montar a partir dos parâmetros individuais
            blocks_config = {
                'use_blocks': data.get('use_blocks', False),
                'num_blocks': data.get('num_blocks', 1),
                'questions_per_block': data.get('questions_per_block', 12),
                'separate_by_subject': data.get('separate_by_subject', False)
            }
            print(f"[ROTA] blocks_config montado a partir de parâmetros: {blocks_config}")
        
        # ✅ OBTER CONTEXTO DA CIDADE
        from app.decorators.tenant_required import get_current_tenant_context
        context = get_current_tenant_context()
        city_id = context.city_id if context else None
        
        if not city_id:
            logging.error("❌ Contexto de cidade não encontrado")
            return jsonify({"error": "City context not found"}), 500
        
        # ✅ DISPARAR TASK CELERY (assíncrono)
        from app.physical_tests.tasks import generate_physical_forms_async
        
        print(f"[ROTA] 🚀 Disparando task Celery com blocks_config: {blocks_config}, city_id: {city_id}")
        logging.info(f"🚀 Disparando task Celery para geração de formulários: test_id={test_id}, city_id={city_id}, blocks_config={blocks_config}")
        
        task = generate_physical_forms_async.delay(
            test_id=test_id,
            city_id=city_id,
            force_regenerate=force_regenerate,
            blocks_config=blocks_config,
            school_ids=school_ids,
            grade_ids=grade_ids,
            class_ids=class_ids
        )
        
        print(f"[ROTA] ✅ Task disparada: task_id={task.id}")
        
        # ✅ RETORNA IMEDIATAMENTE (não espera a geração)
        logging.info(f"✅ Task disparada com sucesso: task_id={task.id}")
        
        return jsonify({
            "status": "processing",
            "message": "Formulários sendo gerados em background. Use o task_id para verificar o status.",
            "task_id": task.id,
            "test_id": test_id,
            "test_title": test.title,
            "polling_url": f"/physical-tests/task/{task.id}/status"
        }), 202  # 202 Accepted
        
        # OBS: Todo código abaixo foi movido para a task Celery e não é mais executado aqui
        # Mantido comentado para referência
        
        """
        # Extrair blocks_config do body
        blocks_config = data.get('blocks_config')
        if not blocks_config:
            # Se não vier como objeto, montar a partir dos parâmetros individuais
            blocks_config = {
                'use_blocks': data.get('use_blocks', False),
                'num_blocks': data.get('num_blocks', 1),
                'questions_per_block': data.get('questions_per_block', 12),
                'separate_by_subject': data.get('separate_by_subject', False)
            }
        
        # Buscar questões da prova
        from app.models.subject import Subject
        
        test_question_ids = [tq.question_id for tq in TestQuestion.query.filter_by(test_id=test_id).order_by(TestQuestion.order).all()]
        questions = Question.query.filter(Question.id.in_(test_question_ids)).all() if test_question_ids else []
        
        if not questions:
            return jsonify({"error": "Nenhuma questão encontrada para esta prova"}), 400
        
        num_questions = len(questions)
        
        # Extrair respostas corretas automaticamente das questões
        correct_answers = _extrair_respostas_corretas(test_id)
        if not correct_answers:
            return jsonify({"error": "Não foi possível extrair respostas corretas das questões. Verifique se todas as questões têm correct_answer definido."}), 400
        
        # Extrair alternativas por questão automaticamente
        questions_options = _extrair_questions_options(test_id)
        
        # Validar blocks_config
        use_blocks = blocks_config.get('use_blocks', False)
        if use_blocks:
            if 'num_blocks' not in blocks_config:
                blocks_config['num_blocks'] = 1
            if 'questions_per_block' not in blocks_config:
                blocks_config['questions_per_block'] = 12
        
        # Gerar estrutura completa (topology)
        complete_structure = _generate_complete_structure(
            num_questions=num_questions,
            use_blocks=use_blocks,
            blocks_config=blocks_config,
            questions_options=questions_options
        )
        
        # Adicionar topology ao blocks_config
        blocks_config['topology'] = complete_structure
        
        # Buscar alunos das turmas que aplicaram a prova
        from app.models.studentClass import Class
        from app.models.school import School
        
        class_tests = ClassTest.query.filter_by(test_id=test_id).all()
        if not class_tests:
            return jsonify({"error": "A prova não foi aplicada em nenhuma turma"}), 400
        
        # Usar primeira turma para metadados (escola, município, etc.)
        first_class_test = class_tests[0]
        class_id = first_class_test.class_id
        
        # Buscar informações da turma e escola
        class_obj = Class.query.get(class_id)
        school_id = None
        school_name = ''
        municipality = ''
        state = ''
        
        if class_obj:
            if class_obj.school_id:
                school = School.query.get(class_obj.school_id)
                if school:
                    school_id = school.id
                    school_name = school.name or ''
                    # Buscar município e estado através da cidade
                    if school.city_id:
                        from app.models.city import City
                        city = City.query.get(school.city_id)
                        if city:
                            municipality = city.name or ''
                            # City tem campo 'state' como string
                            if city.state:
                                state = city.state
        
        class_ids = [ct.class_id for ct in class_tests]
        students = Student.query.filter(Student.class_id.in_(class_ids)).all()
        
        if not students:
            return jsonify({"error": "Nenhum aluno encontrado nas turmas que aplicaram a prova"}), 400
        
        # Buscar dados dinâmicos das tabelas
        education_stage_name = None
        course_name = None
        
        # Buscar education_stage através do grade
        if test.grade and test.grade.education_stage_id:
            from app.models.educationStage import EducationStage
            education_stage = EducationStage.query.get(test.grade.education_stage_id)
            if education_stage:
                education_stage_name = education_stage.name
        
        # Buscar course (se for um ID de education_stage)
        if test.course:
            from app.models.educationStage import EducationStage
            course = EducationStage.query.get(test.course)
            if course:
                course_name = course.name
        
        # Preparar dados para o gerador
        test_data = {
            'id': test.id,
            'title': test.title,
            'description': test.description,
            'course': test.course,
            'course_name': course_name,
            'education_stage_id': test.grade.education_stage_id if test.grade else None,
            'education_stage_name': education_stage_name,
            'grade_name': test.grade.name if test.grade else '9° ANO',
            'blocks_config': blocks_config  # Incluir blocks_config do body
        }
        
        students_data = []
        for student in students:
            students_data.append({
                'id': student.id,
                'nome': student.name
            })
        
        questions_data = []
        for question in questions:
            # Buscar disciplina da questão
            subject = Subject.query.get(question.subject_id) if question.subject_id else None
            
            # Buscar código da habilidade
            skill_code = None
            if question.skill:
                from app.models.skill import Skill
                skill = Skill.query.get(question.skill)
                if skill:
                    skill_code = skill.code
            
            # Extrair IDs das alternativas
            alternative_ids = []
            if question.alternatives:
                try:
                    import json
                    alternatives_json = json.loads(question.alternatives) if isinstance(question.alternatives, str) else question.alternatives
                    alternative_ids = [alt.get('id', '') for alt in alternatives_json if alt.get('id')]
                except:
                    alternative_ids = []
            
            question_data = {
                'id': question.id,
                'title': question.title,
                'text': question.text,
                'formatted_text': question.formatted_text,
                'secondstatement': question.secondstatement,
                'alternatives': question.alternatives or [],
                'alternative_ids': alternative_ids,  # IDs das alternativas para o formulário
                'skills': [skill_code] if skill_code else [],
                'subject': {
                    'id': subject.id,
                    'name': subject.name
                } if subject else None
            }
            questions_data.append(question_data)
        
        # Criar ou atualizar AnswerSheetGabarito para esta prova
        # Verificar se já existe gabarito para esta prova
        existing_gabarito = AnswerSheetGabarito.query.filter_by(test_id=test_id).first()
        
        if existing_gabarito:
            # Atualizar gabarito existente
            existing_gabarito.num_questions = num_questions
            existing_gabarito.use_blocks = use_blocks
            existing_gabarito.blocks_config = blocks_config
            existing_gabarito.correct_answers = correct_answers
            existing_gabarito.class_id = class_id
            existing_gabarito.school_id = str(school_id) if school_id else None
            existing_gabarito.school_name = school_name
            existing_gabarito.municipality = municipality
            existing_gabarito.state = state
            existing_gabarito.grade_name = test.grade.name if test.grade else ''
            existing_gabarito.title = test.title
            gabarito = existing_gabarito
            logging.info(f"✅ Gabarito atualizado para prova {test_id}")
        else:
            # Criar novo gabarito
            gabarito = AnswerSheetGabarito(
                test_id=test_id,
                class_id=class_id,
                num_questions=num_questions,
                use_blocks=use_blocks,
                blocks_config=blocks_config,
                correct_answers=correct_answers,
                title=test.title,
                created_by=str(user['id']) if user.get('id') else None,
                school_id=str(school_id) if school_id else None,
                school_name=school_name,
                municipality=municipality,
                state=state,
                grade_name=test.grade.name if test.grade else ''
            )
            db.session.add(gabarito)
            logging.info(f"✅ Novo gabarito criado para prova {test_id}")
        
        db.session.commit()
        logging.info(f"✅ Gabarito salvo: {len(correct_answers)} respostas corretas, {num_questions} questões")
        
        # Usar PhysicalTestFormService para gerar formulários
        logging.info(f"GERANDO FORMULARIOS PARA {len(students_data)} ALUNOS...")
        
        form_service = PhysicalTestFormService()
        
        # Gerar formulários usando o serviço
        with tempfile.TemporaryDirectory() as temp_dir:
            result = form_service.generate_physical_forms(
                test_id=test_id,
                output_dir=temp_dir,
                test_data=test_data  # Passar test_data com blocks_config
            )
            
            if result.get('success'):
                logging.info(f"SUCESSO: {result.get('generated_forms', 0)} formularios gerados")
                
                # Buscar formulários gerados para retornar
                forms = form_service.get_physical_forms_by_test(test_id)
                formularios_gerados = []
                
                for form in forms:
                    formularios_gerados.append({
                        'student_id': form['student_id'],
                        'student_name': form['student_name'],
                        'form_id': form['id'],
                        'form_type': form['form_type'],
                        'created_at': form['generated_at']
                    })
                
                return jsonify({
                    "message": f"Formulários gerados com sucesso para {len(formularios_gerados)} alunos",
                    "test_id": test_id,
                    "test_title": test.title,
                    "total_questions": num_questions,
                    "total_students": len(students_data),
                    "generated_forms": len(formularios_gerados),
                    "gabarito_id": str(gabarito.id),
                    "forms": formularios_gerados
                }), 200
            else:
                print(f"ERRO: {result.get('error')}")
                return jsonify({"error": result.get('error', 'Erro ao gerar formulários')}), 500
        """
        
    except Exception as e:
        logging.error(f"❌ Erro ao disparar geração de formulários: {str(e)}")
        import traceback
        logging.error(traceback.format_exc())
        return jsonify({"error": str(e)}), 500

# ============================================================================
# ROTA DE POLLING - STATUS DA TASK CELERY
# ============================================================================

@bp.route('/task/<string:task_id>/status', methods=['GET'])
@jwt_required()
def get_task_status(task_id):
    """
    Verifica o status de uma task Celery de geração de formulários físicos.
    Retorna progresso em tempo real por turma e por aluno, além de erros detalhados.

    Resposta inclui:
    - status, progress (current/total/percentage)
    - summary (total_classes, completed_classes, successful_classes, failed_classes, total_students, zip_minio_url)
    - classes[] (por turma: class_id, class_name, school_name, status, total_students, completed, errors)
    - errors[] (por item com falha: class_id, class_name, student_id, student_name, error)
    """
    try:
        from celery.result import AsyncResult
        from app.physical_tests.tasks import generate_physical_forms_async

        task = AsyncResult(task_id, app=generate_physical_forms_async.app)
        job = get_job(task_id)

        # Status geral a partir do estado Celery
        if task.state == 'PENDING':
            status_key = 'pending'
            message = 'Aguardando processamento...'
        elif task.state == 'STARTED':
            status_key = 'processing'
            message = 'Gerando formulários PDF (isso pode levar alguns minutos)...'
        elif task.state == 'SUCCESS':
            result_data = task.result
            if isinstance(result_data, dict) and result_data.get('success') is False:
                status_key = 'failed'
                message = (
                    result_data.get('error')
                    or result_data.get('message')
                    or 'Erro ao gerar formulários'
                )
            else:
                status_key = 'completed'
                message = (
                    result_data.get('message', 'Formulários gerados com sucesso')
                    if isinstance(result_data, dict)
                    else 'Formulários gerados com sucesso'
                )
        elif task.state == 'FAILURE':
            status_key = 'failed'
            message = 'Erro ao gerar formulários'
        elif task.state == 'RETRY':
            status_key = 'retrying'
            message = 'Tentando novamente após erro temporário...'
        else:
            status_key = task.state.lower() if task.state else 'unknown'
            message = f'Estado: {task.state}'

        response = {
            'task_id': task_id,
            'status': status_key,
            'message': message,
        }

        if task.state == 'FAILURE':
            info = task.info
            if isinstance(info, dict):
                response['error'] = str(info.get('error') or info.get('message') or info)
            else:
                response['error'] = str(info) if info else 'Erro desconhecido'
        elif status_key == 'failed' and isinstance(task.result, dict) and task.result.get('error'):
            response['error'] = str(task.result.get('error'))
        if task.state == 'RETRY' and task.info is not None:
            info = task.info
            if isinstance(info, dict):
                response['retries'] = info.get('retries', 0)
                if info.get('error'):
                    response['error'] = str(info.get('error'))
            else:
                # Celery coloca a exceção em task.info no RETRY (não um dict)
                response['error'] = str(info)
                retries = getattr(task, 'retries', None)
                if retries is not None:
                    response['retries'] = retries

        # Progresso detalhado (job de progresso)
        if job:
            total = job.get('total', 0)
            completed = job.get('completed', 0)
            successful = job.get('successful', 0)
            failed = job.get('failed', 0)
            pct = int(round((completed / total * 100))) if total > 0 else 0

            response['progress'] = {
                'current': completed,
                'total': total,
                'percentage': min(100, pct),
            }

            items = job.get('items') or {}
            classes_map = {}
            errors_list = []

            for idx_str, item in items.items():
                st = item.get('status', 'pending')
                class_id = item.get('class_id') or ''
                class_name = item.get('class_name') or 'Turma não informada'
                school_name = item.get('school_name') or ''
                student_id = item.get('student_id')
                student_name = item.get('student_name') or ''

                key = (class_id, class_name, school_name)
                if key not in classes_map:
                    classes_map[key] = {
                        'class_id': class_id,
                        'class_name': class_name,
                        'school_name': school_name,
                        'status': 'pending',
                        'total_students': 0,
                        'completed': 0,
                        'successful': 0,
                        'failed': 0,
                        'errors': [],
                    }
                classes_map[key]['total_students'] += 1
                if st == 'done':
                    classes_map[key]['completed'] += 1
                    classes_map[key]['successful'] += 1
                elif st == 'error':
                    classes_map[key]['completed'] += 1
                    classes_map[key]['failed'] += 1
                    err_msg = item.get('error', 'Erro desconhecido')
                    classes_map[key]['errors'].append({
                        'student_id': student_id,
                        'student_name': student_name,
                        'error': err_msg,
                    })
                    errors_list.append({
                        'class_id': class_id,
                        'class_name': class_name,
                        'school_name': school_name,
                        'student_id': student_id,
                        'student_name': student_name,
                        'error': err_msg,
                    })
                elif st == 'processing':
                    classes_map[key]['status'] = 'processing'

                if classes_map[key]['status'] == 'pending' and st in ('processing', 'done', 'error'):
                    classes_map[key]['status'] = 'processing' if st == 'processing' else 'completed'

            classes_list = list(classes_map.values())
            for c in classes_list:
                if c['failed'] > 0:
                    c['status'] = 'completed_with_errors'
                elif c['completed'] == c['total_students'] and c['total_students'] > 0:
                    c['status'] = 'completed'

            response['summary'] = {
                'total_classes': len(classes_list),
                'completed_classes': sum(1 for c in classes_list if c['status'] in ('completed', 'completed_with_errors')),
                'successful_classes': sum(1 for c in classes_list if c['failed'] == 0 and c['completed'] == c['total_students']),
                'failed_classes': sum(1 for c in classes_list if c['failed'] > 0),
                'total_students': total,
                'completed_students': completed,
                'successful_students': successful,
                'failed_students': failed,
                'zip_minio_url': None,
                'can_download': False,
            }

            response['classes'] = classes_list
            response['errors'] = errors_list if errors_list else None

            # Mensagem e fase atuais (feedback por etapa: gerando, salvando, zip, upload, concluído)
            if job.get('stage_message'):
                response['message'] = job['stage_message']
            response['phase'] = job.get('phase')

            if task.state == 'SUCCESS' and task.result:
                res = task.result
                if isinstance(res, dict):
                    response['summary']['zip_minio_url'] = res.get('minio_url')
                    response['summary']['can_download'] = bool(res.get('minio_url'))
            if status_key in ('completed', 'failed') and task.result and isinstance(task.result, dict):
                response['result'] = task.result
        else:
            response['progress'] = {
                'current': 0,
                'total': 0,
                'percentage': 0,
            }
            response['summary'] = None
            response['classes'] = []
            response['errors'] = None
            if task.state == 'SUCCESS' and task.result:
                response['result'] = task.result

        return jsonify(response), 200

    except Exception as e:
        logging.error(f"Erro ao verificar status da task {task_id}: {str(e)}", exc_info=True)
        return jsonify({
            "status": "error",
            "message": "Erro ao verificar status da task",
            "error": str(e)
        }), 500


# ============================================================================
# ROTA DE GERAÇÃO INDIVIDUAL
# ============================================================================

@bp.route('/test/<string:test_id>/student/<string:student_id>/generate', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def generate_individual_physical_form(test_id, student_id):
    """
    Gera formulário físico individual para um aluno específico
    
    Body:
        - output_dir (opcional): Diretório para salvar o PDF
    
    Returns:
        - Formulário físico individual gerado
        - URL do PDF
        - Informações do aluno
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Verificar se a prova existe
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada"}), 404
        
        # Verificar se o aluno existe
        student = Student.query.get(student_id)
        if not student:
            return jsonify({"error": "Aluno não encontrado"}), 404
        
        # Verificar permissões do professor
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você só pode gerar formulários para suas próprias provas"}), 403
        
        # Verificar se o aluno pertence a uma turma que aplicou a prova
        class_tests = ClassTest.query.filter_by(test_id=test_id).all()
        if not class_tests:
            return jsonify({"error": "A prova não foi aplicada em nenhuma turma"}), 400
        
        class_ids = [ct.class_id for ct in class_tests]
        if student.class_id not in class_ids:
            return jsonify({"error": "O aluno não pertence a uma turma que aplicou esta prova"}), 400
        
        # Buscar questões da prova
        from app.models.testQuestion import TestQuestion
        from app.models.question import Question
        from app.models.subject import Subject
        
        test_question_ids = [tq.question_id for tq in TestQuestion.query.filter_by(test_id=test_id).order_by(TestQuestion.order).all()]
        questions = Question.query.filter(Question.id.in_(test_question_ids)).all() if test_question_ids else []
        
        if not questions:
            return jsonify({"error": "Nenhuma questão encontrada para esta prova"}), 400
        
        # Preparar dados para o gerador
        test_data = {
            'id': test.id,
            'title': test.title,
            'description': test.description,
            'grade_name': test.grade.name if test.grade else '9° ANO'
        }
        
        student_data = {
            'id': student.id,
            'nome': student.name
        }
        
        questions_data = []
        for question in questions:
            # Buscar disciplina da questão
            subject = Subject.query.get(question.subject_id) if question.subject_id else None
            
            question_data = {
                'id': question.id,
                'title': question.title,
                'text': question.text,
                'formatted_text': question.formatted_text,
                'alternatives': question.alternatives or [],
                'subject': {
                    'id': subject.id,
                    'name': subject.name
                } if subject else None
            }
            questions_data.append(question_data)
        
        # Obter class_test_id (usar o primeiro se houver múltiplos)
        class_test_id = class_tests[0].id if class_tests else None
        
        # Usar PhysicalTestFormService para gerar formulário individual
        form_service = PhysicalTestFormService()
        
        # Preparar dados
        students_data = [{'id': student.id, 'nome': student.name}]
        
        with tempfile.TemporaryDirectory() as temp_dir:
            result = form_service.generate_individual_physical_form(
                test_id=test_id,
                student_id=student_id,
                output_dir=temp_dir
            )
            
            if result.get('success'):
                return jsonify({
                    "message": "Formulário individual gerado com sucesso",
                "test_id": test_id,
                    "student_id": student_id,
                    "student_name": student.name,
                    "form_id": result.get('form_id'),
                    "total_questions": len(questions_data),
                    "form_type": "formularios_style"
            }), 200
            else:
                return jsonify({"error": result.get('error', 'Erro ao gerar formulário individual')}), 500
        
    except Exception as e:
        print(f"❌ Erro ao gerar formulário individual: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

# ============================================================================
# FUNÇÃO DE PROCESSAMENTO EM BACKGROUND
# ============================================================================

def process_batch_in_background(job_id: str, test_id: str, images: list):
    """
    Processa correção em lote em background thread usando AnswerSheetCorrectionNewGrid
    
    Args:
        job_id: ID do job para tracking
        test_id: ID da prova
        images: Lista de imagens em base64
    """
    from app import create_app
    
    # Criar contexto da aplicação para a thread
    app = create_app()
    
    with app.app_context():
        try:
            correction_service = AnswerSheetCorrectionNewGrid(debug=Config.OMR_DEBUG)
            
            for i, image_base64 in enumerate(images):
                try:
                    # Marcar como processando
                    update_item_processing(job_id, i)
                    
                    # Decodificar imagem
                    if image_base64.startswith('data:image'):
                        image_base64_clean = image_base64.split(',')[1]
                    else:
                        image_base64_clean = image_base64
                    image_data = base64.b64decode(image_base64_clean)
                    
                    # Processar correção com AnswerSheetCorrectionNewGrid
                    # O test_id e student_id são extraídos automaticamente do QR code
                    result = correction_service.corrigir_cartao_resposta(
                        image_data=image_data,
                        auto_detect_qr=True
                    )
                    
                    if result.get('success'):
                        # Buscar nome do aluno se não veio no resultado
                        student_name = None
                        if result.get('student_id'):
                            student = Student.query.get(result['student_id'])
                            if student:
                                student_name = student.name
                        
                        # Adaptar formato do resultado para compatibilidade com novo pipeline
                        adapted_result = {
                            'student_id': result.get('student_id'),
                            'student_name': student_name,
                            'test_id': result.get('test_id') or test_id,
                            'correct': result.get('correct_answers', 0),
                            'total': result.get('total_questions', 0),
                            'percentage': result.get('score', 0),
                            'score_percentage': result.get('score', 0),
                            'detailed_answers': result.get('detailed_answers', []),
                            'student_answers': result.get('student_answers', {}),
                            'evaluation_result_id': result.get('evaluation_result_id'),
                            'aluno_ausente': bool(result.get('aluno_ausente')),
                            'motivo_ausencia': result.get('motivo_ausencia'),
                            'saved': bool(result.get('saved')),
                            'status': result.get('status', 'corrigido'),
                            'mark_confidence': result.get('mark_confidence', {}),
                            'confidence_summary': result.get('confidence_summary', {}),
                            'needs_review': result.get('needs_review', []),
                            'needs_review_reason': result.get('needs_review_reason'),
                            'identity_source': result.get('identity_source'),
                            'identity_confidence': result.get('identity_confidence'),
                            'idgrid_checksum_ok': result.get('idgrid_checksum_ok'),
                            'identity_mismatch': result.get('identity_mismatch'),
                        }
                        
                        update_item_done(job_id, i, adapted_result)
                        logging.info(f"✅ Job {job_id}: Imagem {i+1} processada com sucesso")
                    else:
                        student_name = None
                        if result.get("student_id"):
                            student = Student.query.get(result["student_id"])
                            if student:
                                student_name = student.name
                        update_item_error(
                            job_id,
                            i,
                            result.get("error", "Erro desconhecido"),
                            extra={
                                "student_id": result.get("student_id"),
                                "student_name": student_name,
                            },
                        )
                        logging.warning(f"❌ Job {job_id}: Imagem {i+1} falhou: {result.get('error')}")
                        
                except Exception as e:
                    update_item_error(job_id, i, str(e))
                    logging.error(f"❌ Job {job_id}: Erro na imagem {i+1}: {str(e)}", exc_info=True)
            
            # Marcar job como concluído
            complete_job(job_id)
            logging.info(f"✅ Job {job_id} concluído")
            
        except Exception as e:
            logging.error(f"❌ Erro crítico no job {job_id}: {str(e)}", exc_info=True)
            complete_job(job_id)


# ============================================================================
# ROTAS DE CORREÇÃO
# ============================================================================

@bp.route('/test/<string:test_id>/process-correction', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def process_physical_correction(test_id):
    """
    Processa correção de formulário(s) físico(s) usando CorrecaoHybrid
    
    Aceita:
    - Uma única imagem (campo 'image') - processamento SÍNCRONO
    - Múltiplas imagens (campo 'images') - processamento ASSÍNCRONO com job_id
    
    Body (JSON) - Modo Único:
    {
        "image": "data:image/jpeg;base64,..."
    }
    
    Body (JSON) - Modo Lote:
    {
        "images": [
            "data:image/jpeg;base64,...",
            "data:image/jpeg;base64,...",
            ...
        ]
    }
    
    Returns (síncrono - 1 imagem):
        Resultado completo da correção
        
    Returns (assíncrono - múltiplas imagens):
        {"job_id": "uuid", "message": "Processamento iniciado", "total": N}
        Use GET /correction-progress/<job_id> para acompanhar o progresso
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Buscar a prova
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": f"Prova não encontrada: {test_id}"}), 404
        
        # Verificar permissões do professor
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você só pode processar correções de suas próprias provas"}), 403
        
        # Obter dados da requisição
        data = None
        images = []
        single_image = None
        
        # Tentar obter de JSON
        try:
            data = request.get_json() or {}
            
            # Verificar se é lote (campo 'images') ou única (campo 'image')
            if 'images' in data and isinstance(data['images'], list):
                images = data['images']
            elif 'image' in data:
                single_image = data['image']
        except:
            pass
        
        # Tentar obter de form-data (arquivo)
        if not images and not single_image and 'image' in request.files:
            file = request.files['image']
            if file and file.filename:
                image_bytes = file.read()
                single_image = f"data:image/jpeg;base64,{base64.b64encode(image_bytes).decode('utf-8')}"
        
        # Tentar obter de form-data (base64)
        if not images and not single_image:
            image_base64 = request.form.get('image')
            if image_base64:
                single_image = image_base64
        
        # ==================================================================
        # MODO ÚNICO (1 imagem) - Processamento SÍNCRONO
        # ==================================================================
        if single_image and not images:
            logging.info(f"🔧 Processando correção única para prova física")
            
            # Decodificar imagem
            if single_image.startswith('data:image'):
                single_image_clean = single_image.split(',')[1]
            else:
                single_image_clean = single_image
            image_data = base64.b64decode(single_image_clean)
            
            # Processar com AnswerSheetCorrectionNewGrid
            # O test_id e student_id são extraídos automaticamente do QR code
            correction_service = AnswerSheetCorrectionNewGrid(debug=Config.OMR_DEBUG)
            result = correction_service.corrigir_cartao_resposta(
                image_data=image_data,
                auto_detect_qr=True
            )
            
            if result.get('success'):
                # Adaptar formato do resultado para compatibilidade com novo pipeline
                return jsonify({
                    "message": (
                        "Aluno marcado como ausente. O cartão não gerou nota."
                        if result.get("aluno_ausente")
                        else "Correção processada com sucesso"
                    ),
                    "system": "new_grid_pipeline",
                    "student_id": result.get('student_id'),
                    "test_id": result.get('test_id') or test_id,
                    "aluno_ausente": bool(result.get("aluno_ausente")),
                    "aluno_ausente_fill_ratio": result.get("aluno_ausente_fill_ratio"),
                    "motivo_ausencia": result.get("motivo_ausencia"),
                    "saved": bool(result.get("saved")),
                    "status": result.get("status", "corrigido"),
                    "correct": result.get('correct_answers', 0),
                    "wrong": result.get('wrong_answers', 0),
                    "blank": result.get('blank_answers', 0),
                    "invalid": result.get('invalid_answers', 0),
                    "total": result.get('total_questions', 0),
                    "score": result.get('score', 0),
                    "percentage": result.get('score', 0),
                    "detailed_answers": result.get('detailed_answers', []),
                    "student_answers": result.get('student_answers', {}),
                    "answer_key": result.get('answer_key', {}),
                    "evaluation_result_id": result.get('evaluation_result_id'),
                    "mark_confidence": result.get('mark_confidence', {}),
                    "confidence_summary": result.get('confidence_summary', {}),
                    "needs_review": result.get('needs_review', []),
                    "needs_review_reason": result.get('needs_review_reason'),
                    "identity_source": result.get("identity_source"),
                    "identity_confidence": result.get("identity_confidence"),
                    "idgrid_checksum_ok": result.get("idgrid_checksum_ok"),
                    "identity_mismatch": result.get("identity_mismatch"),
                }), 200
            else:
                student_name = None
                if result.get("student_id"):
                    student = Student.query.get(result["student_id"])
                    if student:
                        student_name = student.name
                return jsonify({
                    "student_name": student_name,
                    "error": result.get("error", "Erro desconhecido na correção"),
                }), 500
        
        # ==================================================================
        # MODO LOTE (múltiplas imagens) - Processamento ASSÍNCRONO
        # ==================================================================
        if images:
            # Validar quantidade
            if len(images) > 50:
                return jsonify({"error": "Máximo de 50 imagens por lote"}), 400
            
            if len(images) == 0:
                return jsonify({"error": "Nenhuma imagem fornecida"}), 400
            
            logging.info(f"🔧 Iniciando correção em lote: {len(images)} imagens para prova {test_id}")
            
            # Criar job ID
            job_id = str(uuid.uuid4())
            
            # Criar job no store
            create_job(job_id, len(images), test_id)
            
            # Iniciar thread de processamento
            thread = threading.Thread(
                target=process_batch_in_background,
                args=(job_id, test_id, images),
                daemon=True
            )
            thread.start()
            
            return jsonify({
                "job_id": job_id,
                "message": "Processamento em lote iniciado",
                "total": len(images),
                "status": "processing"
            }), 202  # 202 Accepted
        
        # Nenhuma imagem fornecida
        return jsonify({"error": "Imagem não fornecida. Use 'image' para única ou 'images' para lote."}), 400
        
    except Exception as e:
        logging.error(f"❌ Erro ao processar correção: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500


# ============================================================================
# ROTA DE PROGRESSO DA CORREÇÃO EM LOTE
# ============================================================================

@bp.route('/correction-progress/<string:job_id>', methods=['GET'])
@jwt_required()
def get_correction_progress(job_id):
    """
    Consulta progresso de uma correção em lote
    
    Returns:
    {
        "job_id": "uuid",
        "total": 5,
        "completed": 2,
        "successful": 2,
        "failed": 0,
        "status": "processing",  // "processing" | "completed"
        "percentage": 40.0,
        "items": {
            "0": {"status": "done", "student_id": "xxx", "student_name": "João", ...},
            "1": {"status": "done", "student_id": "yyy", "student_name": "Maria", ...},
            "2": {"status": "processing"},
            "3": {"status": "pending"},
            "4": {"status": "pending"}
        },
        "results": [...]  // Resultados completos quando status = "completed"
    }
    """
    job = get_job(job_id)
    
    if not job:
        return jsonify({"error": "Job não encontrado"}), 404
    
    # Calcular porcentagem
    percentage = (job["completed"] / job["total"] * 100) if job["total"] > 0 else 0
    
    response = {
        "job_id": job_id,
        "total": job["total"],
        "completed": job["completed"],
        "successful": job["successful"],
        "failed": job["failed"],
        "status": job["status"],
        "percentage": round(percentage, 1),
        "items": job["items"]
    }
    
    # Incluir resultados completos apenas quando finalizado
    if job["status"] == "completed":
        response["results"] = job["results"]
    
    return jsonify(response), 200

# ============================================================================
# ROTAS DE LISTAGEM E CONSULTA
# ============================================================================

@bp.route('/forms', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor")
def list_physical_forms():
    """
    Lista formulários físicos com filtros opcionais
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Obter parâmetros de filtro
        test_id = request.args.get('test_id')
        student_id = request.args.get('student_id')
        status = request.args.get('status')
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 20))
        
        # Buscar formulários
        forms = PhysicalTestFormService.get_physical_forms(
            test_id=test_id,
            student_id=student_id,
            status=status,
            page=page,
            per_page=per_page,
            user=user
        )
        
        return jsonify({
            "message": "Formulários listados com sucesso",
            "forms": forms['forms'],
            "total": forms['total'],
            "page": page,
            "per_page": per_page,
            "pages": forms['pages']
        }), 200
        
    except Exception as e:
        print(f"❌ Erro ao listar formulários: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

@bp.route('/forms/<string:form_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor")
def get_physical_form(form_id):
    """
    Obtém detalhes de um formulário físico específico
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Buscar formulário
        form = PhysicalTestFormService.get_physical_form_by_id(form_id, user)
        
        if not form:
            return jsonify({"error": "Formulário não encontrado"}), 404
        
        return jsonify({
            "message": "Formulário obtido com sucesso",
            "form": form
        }), 200
        
    except Exception as e:
        print(f"❌ Erro ao obter formulário: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

@bp.route('/test/<string:test_id>/status', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def get_physical_test_status(test_id):
    """
    Verifica status de aplicação da prova para formulários físicos
    
    Returns:
        - Status da aplicação
        - Informações sobre turmas aplicadas
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Verificar se a prova existe
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada"}), 404
        
        # Verificar permissões do professor
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você só pode ver status de suas próprias provas"}), 403
        
        # Buscar aplicações da prova
        class_tests = ClassTest.query.filter_by(test_id=test_id).all()
        
        if not class_tests:
            return jsonify({
                "can_generate_forms": False,
                "reason": "A prova não foi aplicada em nenhuma turma",
                "class_tests": []
            }), 200
        
        # Para formulários físicos, consideramos aplicada se existe class_test
        # O status 'agendada' indica que a prova foi aplicada e está disponível
        applied_tests = class_tests
        
        can_generate = len(applied_tests) > 0
        
        class_tests_info = []
        for ct in class_tests:
            class_tests_info.append({
                "id": ct.id,
                "class_id": ct.class_id,
                "status": ct.status,
                "application": ct.application,
                "expiration": ct.expiration
            })
        
        return jsonify({
            "can_generate_forms": can_generate,
            "reason": "A prova foi aplicada" if can_generate else "A prova precisa ser aplicada primeiro",
            "class_tests": class_tests_info,
            "total_applications": len(class_tests),
            "applied_applications": len(applied_tests)
        }), 200
        
    except Exception as e:
        print(f"❌ Erro ao verificar status da prova: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

@bp.route('/test/<string:test_id>/forms', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def get_physical_forms(test_id):
    """
    Lista formulários físicos de uma prova
    
    Por padrão, retorna TODOS os formulários físicos da prova, incluindo:
    - Formulários combinados (PDF único com todas as provas)
    - Formulários individuais (um PDF por aluno)
    
    Query params:
        - student_id (opcional): Filtrar por aluno específico
    
    Returns:
        - Lista de formulários físicos (todos ou filtrados por aluno)
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Verificar se a prova existe
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada"}), 404
        
        # Verificar permissões do professor
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você só pode ver formulários de suas próprias provas"}), 403
        
        # Filtrar por aluno se especificado
        student_id = request.args.get('student_id')
        
        if student_id:
            # Buscar formulário específico do aluno
            form = PhysicalTestForm.query.filter_by(
                test_id=test_id,
                student_id=student_id
            ).first()
            
            if form:
                return jsonify({
                    "form": form.to_dict()
                }), 200
            else:
                return jsonify({"error": "Formulário não encontrado para este aluno"}), 404
        else:
            # Usar PhysicalTestFormService para buscar formulários
            form_service = PhysicalTestFormService()
            forms = form_service.get_physical_forms_by_test(test_id)
            
            # forms já é uma lista de dicionários, não precisa chamar .to_dict()
            return jsonify({
                "forms": forms,
                "total": len(forms)
            }), 200
            
    except Exception as e:
        print(f"❌ Erro ao buscar formulários físicos: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

@bp.route('/test/<string:test_id>/download/<string:form_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def download_physical_form(test_id, form_id):
    """
    Download do PDF do formulário físico via backend (MinIO local da VPS).
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Buscar formulário
        form = PhysicalTestForm.query.filter_by(
            id=form_id,
            test_id=test_id
        ).first()
        
        if not form:
            return jsonify({"error": "Formulário não encontrado"}), 404
        
        # Verificar permissões
        test = Test.query.get(test_id)
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você não tem permissão para baixar este formulário"}), 403

        # ============================================================
        # NOVO FLUXO: usar MinIO como fonte única (sem legado Postgres)
        # ============================================================
        # Verificar se temos URL do PDF salva no formulário
        if not form.form_pdf_url:
            return jsonify({"error": "URL do PDF não encontrada para este formulário"}), 404

        from app.services.storage.minio_service import MinIOService

        minio = MinIOService()
        bucket_name = minio.BUCKETS['PHYSICAL_TESTS']
        file_url = form.form_pdf_url

        # Extrair object_name da URL:
        # Exemplo: http://minio-server:9000/physical-tests/<object_name>
        #          https://files.afirmeplay.com.br/physical-tests/<object_name>
        marker = f"/{bucket_name}/"
        idx = file_url.find(marker)
        if idx == -1:
            # URL em formato inesperado - não conseguimos derivar o object_name
            return jsonify({
                "error": "Formato de URL do arquivo inválido para download",
                "details": "URL não contém o caminho do bucket esperado",
                "form_id": form_id,
                "test_id": test_id
            }), 400

        object_name = file_url[idx + len(marker):]
        if not object_name:
            return jsonify({
                "error": "Nome do objeto MinIO não encontrado na URL",
                "form_id": form_id,
                "test_id": test_id
            }), 400

        # Download via backend (MinIO local da VPS)
        try:
            pdf_bytes = minio.download_file(bucket_name=bucket_name, object_name=object_name)
            fname = os.path.basename(object_name) or "formulario.pdf"
            if not fname.lower().endswith(".pdf"):
                fname = f"{fname}.pdf"
            return send_file(
                BytesIO(pdf_bytes),
                mimetype="application/pdf",
                as_attachment=True,
                download_name=fname,
                max_age=0,
            )

        except Exception as minio_error:
            logging.error(
                "Erro ao baixar PDF de formulário físico: %s", minio_error, exc_info=True
            )
            return jsonify({
                "error": "Erro ao baixar o arquivo",
                "details": str(minio_error)
            }), 500
        
    except Exception as e:
        print(f"❌ Erro ao baixar formulário físico: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

@bp.route('/test/<string:test_id>/download-all', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def download_all_physical_forms(test_id):
    """
    Download do ZIP de provas físicas via backend (MinIO local da VPS).

    Se o ZIP ainda não foi gerado, retorna erro pedindo para gerar primeiro.
    O ZIP é gerado automaticamente pela task Celery após POST /physical-tests/test/{test_id}/generate-forms.
    """
    try:
        from app.services.storage.minio_service import MinIOService
        
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Verificar se a prova existe
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada"}), 404
        
        # Verificar permissões do professor
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você não tem permissão para baixar formulários desta prova"}), 403
        
        # Buscar gabarito associado à prova
        gabarito = AnswerSheetGabarito.query.filter_by(test_id=test_id).first()
        
        if not gabarito or not gabarito.minio_object_name:
            return jsonify({
                "error": "ZIP de provas físicas ainda não foi gerado",
                "message": "Use a rota POST /physical-tests/test/{test_id}/generate-forms para gerar as provas primeiro. Após a geração (verifique status via polling), o ZIP estará disponível para download.",
                "test_id": test_id,
                "status": "not_generated"
            }), 400
        
        minio = MinIOService()
        bucket_name = gabarito.minio_bucket or minio.BUCKETS['PHYSICAL_TESTS']
        object_name = gabarito.minio_object_name

        try:
            zip_bytes = minio.download_file(bucket_name=bucket_name, object_name=object_name)
            fname = os.path.basename(object_name) or "provas_fisicas.zip"
            if not fname.lower().endswith(".zip"):
                fname = f"{fname}.zip"
            return send_file(
                BytesIO(zip_bytes),
                mimetype="application/zip",
                as_attachment=True,
                download_name=fname,
                max_age=0,
            )

        except Exception as minio_error:
            logging.error(
                "Erro ao baixar ZIP de provas físicas: %s", minio_error, exc_info=True
            )
            return jsonify({
                "error": "Erro ao baixar o arquivo",
                "details": str(minio_error)
            }), 500
            
    except Exception as e:
        print(f"❌ Erro ao baixar formulários físicos: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

# ============================================================================
# ROTAS DE EXCLUSÃO
# ============================================================================

@bp.route('/form/<string:form_id>', methods=['DELETE'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor")
def delete_physical_form(form_id):
    """
    Exclui um formulário físico específico
    
    Returns:
        - Confirmação de exclusão
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Buscar formulário
        form = PhysicalTestForm.query.get(form_id)
        if not form:
            return jsonify({"error": "Formulário não encontrado"}), 404
        
        # Verificar permissões
        test = Test.query.get(form.test_id)
        if user['role'] == 'professor' and test.created_by != user['id']:
            return jsonify({"error": "Você não tem permissão para excluir este formulário"}), 403
        
        # Usar PhysicalTestFormService para excluir formulário
        form_service = PhysicalTestFormService()
        result = form_service.delete_physical_form(form_id)
        
        if result.get('success'):
            return jsonify({
                "message": "Formulário excluído com sucesso",
                "form_id": form_id
            }), 200
        else:
            return jsonify({"error": result.get('error', 'Erro ao excluir formulário')}), 500
        
    except Exception as e:
        print(f"❌ Erro ao excluir formulário: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500

@bp.route('/test/<string:test_id>/forms', methods=['DELETE'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def delete_all_physical_forms_by_test(test_id):
    """
    Exclui todos os formulários físicos de uma prova
    
    Returns:
        - Confirmação de exclusão
        - Número de formulários excluídos
    """
    try:
        # Usar get_user_for_permission_check (role como string) para a checagem admin/criador/município
        user = get_user_for_permission_check()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        
        # Verificar se a prova existe
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada"}), 404
        
        # Verificar permissões (user.role já é string, ex.: 'admin')
        user_role = user.get('role')
        user_id = user.get('id')
        user_city_id = user.get('tenant_id') or user.get('city_id')
        
        can_delete = False
        
        # Admin pode excluir qualquer formulário (usar role do JWT para evitar 403 quando user do DB não reflete admin)
        if get_jwt().get('role') == 'admin':
            can_delete = True
        elif user_role == 'admin':
            can_delete = True
        elif test.created_by == user_id:
            # Criador pode excluir seus próprios formulários
            can_delete = True
        elif user_city_id and test.creator and test.creator.city_id == user_city_id:
            # Usuários do mesmo município podem excluir
            can_delete = True
        
        if not can_delete:
            return jsonify({"error": "Você não tem permissão para excluir formulários desta prova"}), 403
        
        # Buscar todos os formulários da prova
        forms = PhysicalTestForm.query.filter_by(test_id=test_id).all()
        
        if not forms:
            return jsonify({
                "message": "Nenhum formulário encontrado para esta prova",
                "deleted_count": 0
            }), 200
        
        # Usar PhysicalTestFormService para excluir todos os formulários
        form_service = PhysicalTestFormService()
        result = form_service.delete_all_physical_forms_by_test(test_id)
        
        if result.get('success'):
            return jsonify({
                "message": f"{result.get('deleted_count', 0)} formulários excluídos com sucesso",
                "test_id": test_id,
                "deleted_count": result.get('deleted_count', 0)
            }), 200
        else:
            return jsonify({"error": result.get('error', 'Erro ao excluir formulários')}), 500
        
    except Exception as e:
        print(f"❌ Erro ao excluir formulários: {str(e)}")
        return jsonify({"error": "Erro interno do servidor"}), 500


# ============================================================================
# ESCANEAR RESPOSTAS POR FOTO (aluno já selecionado)
# ============================================================================

def _extract_image_from_request():
    """Extrai bytes da imagem de multipart, form base64 ou JSON base64."""
    content_type = None

    if 'image' in request.files:
        file = request.files['image']
        if file and file.filename:
            content_type = file.mimetype or file.content_type
            return file.read(), content_type

    # form-data base64
    image_b64 = request.form.get('image')
    if image_b64:
        if image_b64.startswith('data:image'):
            header, image_b64 = image_b64.split(',', 1)
            content_type = header.split(';')[0].replace('data:', '')
        return base64.b64decode(image_b64), content_type

    # JSON
    try:
        data = request.get_json(silent=True) or {}
    except Exception:
        data = {}
    image_b64 = data.get('image')
    if image_b64:
        if isinstance(image_b64, str) and image_b64.startswith('data:image'):
            header, image_b64 = image_b64.split(',', 1)
            content_type = header.split(';')[0].replace('data:', '')
        return base64.b64decode(image_b64), content_type

    return None, None


def _optional_student_id_from_request(path_student_id=None):
    """
    Aluno opcional: path (filtro clássico) > query > form > JSON.
    Retorna None se não informado.
    """
    if path_student_id:
        return str(path_student_id).strip() or None
    q = (request.args.get("student_id") or "").strip()
    if q:
        return q
    f = (request.form.get("student_id") or "").strip()
    if f:
        return f
    data = request.get_json(silent=True) or {}
    body = data.get("student_id")
    if body:
        return str(body).strip() or None
    return None


def _assert_can_manage_test(user, test):
    if not user:
        return jsonify({"error": "User not found or token invalid"}), 401
    if user['role'] == 'aluno':
        return jsonify({"error": "Alunos não podem escanear respostas"}), 403
    if user['role'] == 'professor' and test.created_by != user['id']:
        return jsonify({"error": "Você só pode processar correções de suas próprias provas"}), 403
    return None


def _build_photo_detect_response(
    *,
    doc_id,
    doc_title,
    questions_meta,
    topology,
    detection,
    identity,
    existing,
    student_name=None,
):
    student_id = identity.get("student_id")
    if student_name is None and student_id:
        try:
            student = Student.query.get(student_id)
            student_name = getattr(student, "name", None) if student else None
        except Exception:
            student_name = None

    return {
        "success": True,
        "test_id": doc_id,
        "test_title": doc_title,
        "student_id": student_id,
        "student_name": student_name,
        "identity": {
            "student_id": student_id,
            "student_name": student_name,
            "gabarito_id": identity.get("gabarito_id"),
            "test_id": identity.get("test_id"),
            "source": identity.get("identity_source"),
            "confidence": identity.get("identity_confidence"),
            "idgrid_checksum_ok": identity.get("idgrid_checksum_ok"),
            # mismatch agregado (aluno ou documento). Preferir flags abaixo na UI.
            "mismatch": bool(identity.get("identity_mismatch")),
            "student_mismatch": bool(identity.get("student_mismatch")),
            "document_mismatch": bool(identity.get("document_mismatch")),
            "document_mismatch_reason": identity.get("document_mismatch_reason"),
            # True quando a foto é desta prova/cartão (gabarito da prova ≠ “outra prova”)
            "matches_selected_document": bool(
                identity.get("matches_selected_document", True)
            ),
            "detected_gabarito_id": identity.get("detected_gabarito_id"),
            "detected_test_id": identity.get("detected_test_id"),
            "detected": bool(identity.get("detected")),
            "filter_applied": bool(identity.get("filter_applied")),
            "filter_student_id": identity.get("filter_student_id"),
            "detected_student_id": identity.get("detected_student_id"),
            # ID da rota (prova ou cartão selecionado na UI) — comparar com este,
            # NÃO com gabarito_id||test_id às cegas.
            "route_document_id": doc_id,
        },
        "answers": detection.get("answers", []),
        "summary": detection.get("summary", {}),
        "blocks_detected": detection.get("blocks_detected"),
        "blocks_expected": detection.get("blocks_expected"),
        "questions": [
            {
                "order": q.get("order"),
                "question_id": q.get("question_id"),
                "alternatives": q.get("alternatives"),
                "correct_answer": q.get("correct_answer"),
                "subject_id": q.get("subject_id"),
                "subject_name": q.get("subject_name"),
            }
            for q in questions_meta
        ],
        "existing_answers": existing,
        "has_existing_answers": bool(existing),
        "topology_source": topology.get("source"),
        "method": detection.get("method"),
        "overlay_image": detection.get("overlay_image"),
        "calibration": detection.get("calibration"),
    }


def _detect_answers_for_test(test_id, filter_student_id=None):
    """Núcleo detect prova: bolhas + identidade (imagem e/ou filtro opcional)."""
    from app.services.cartao_resposta.photo_answers_detector import (
        PhotoAnswersDetector,
        PhotoAnswersDetectionError,
    )
    from app.services.cartao_resposta.photo_answers_service import (
        PhotoAnswersService,
        PhotoAnswersIncompatibleError,
    )
    from app.services.cartao_resposta.photo_identity import (
        detect_sheet_identity,
        resolve_identity_with_filter,
    )

    user = get_current_user_from_token()
    test = Test.query.get(test_id)
    if not test:
        return jsonify({"error": "Prova não encontrada", "code": "test_not_found"}), 404

    denied = _assert_can_manage_test(user, test)
    if denied:
        return denied

    if filter_student_id:
        student = Student.query.get(filter_student_id)
        if not student:
            return jsonify({"error": "Aluno não encontrado", "code": "student_not_found"}), 404

    image_data, content_type = _extract_image_from_request()
    if not image_data:
        return jsonify({
            "error": "Imagem não fornecida. Envie o arquivo no campo 'image'.",
            "code": "missing_image",
        }), 400

    try:
        PhotoAnswersService.validate_image_bytes(image_data, content_type)
    except ValueError as ve:
        return jsonify({"error": str(ve), "code": "invalid_image"}), 400

    try:
        topology = PhotoAnswersService.resolve_topology(test_id)
    except PhotoAnswersIncompatibleError as ie:
        return jsonify({
            "error": ie.message,
            "code": ie.code,
            "details": ie.details,
        }), 422

    if not (topology.get("topology") or {}).get("blocks"):
        return jsonify({
            "error": "Não foi possível determinar a topologia (blocos) desta prova.",
            "code": "missing_topology",
        }), 422

    detected_id = detect_sheet_identity(image_data)
    identity = resolve_identity_with_filter(
        filter_student_id=filter_student_id,
        expected_test_id=test_id,
        detected=detected_id,
    )

    resolved_student = identity.get("student_id")
    existing = {}
    if resolved_student:
        existing = PhotoAnswersService.get_existing_answers(test_id, resolved_student)
        try:
            PhotoAnswersService.assert_existing_answers_omr_compatible(existing)
        except PhotoAnswersIncompatibleError as ie:
            return jsonify({
                "error": ie.message,
                "code": ie.code,
                "details": ie.details,
            }), 422

    questions_meta = PhotoAnswersService.get_questions_meta(test_id)
    detector = PhotoAnswersDetector(debug=Config.OMR_DEBUG)
    try:
        detection = detector.detect(image_data, topology)
    except PhotoAnswersDetectionError as de:
        status = 422 if de.code in (
            "blocks_mismatch",
            "missing_topology",
            "topology_image_mismatch",
            "bubbles_not_found",
        ) else 400
        return jsonify(de.to_dict()), status

    student_name = None
    if filter_student_id:
        student_name = getattr(Student.query.get(filter_student_id), "name", None)

    return jsonify(_build_photo_detect_response(
        doc_id=test_id,
        doc_title=getattr(test, "title", None),
        questions_meta=questions_meta,
        topology=topology,
        detection=detection,
        identity=identity,
        existing=existing,
        student_name=student_name,
    )), 200


def _save_answers_for_test(test_id, student_id):
    from app.services.cartao_resposta.photo_answers_service import (
        PhotoAnswersService,
        PhotoAnswersIncompatibleError,
    )

    user = get_current_user_from_token()
    test = Test.query.get(test_id)
    if not test:
        return jsonify({"error": "Prova não encontrada", "code": "test_not_found"}), 404

    denied = _assert_can_manage_test(user, test)
    if denied:
        return denied

    if not student_id:
        return jsonify({
            "error": (
                "student_id obrigatório para salvar. Informe no path, query ou body "
                "(filtro) ou use o student_id devolvido na detecção."
            ),
            "code": "missing_student",
        }), 400

    student = Student.query.get(student_id)
    if not student:
        return jsonify({"error": "Aluno não encontrado", "code": "student_not_found"}), 404

    data = request.get_json(silent=True) or {}
    answers = data.get("answers")
    overwrite = bool(data.get("overwrite", False))

    if not isinstance(answers, dict):
        return jsonify({
            "error": "Campo 'answers' deve ser um objeto {questão: alternativa}",
            "code": "invalid_payload",
        }), 400

    try:
        PhotoAnswersService.assert_scan_compatible(test_id)
        result = PhotoAnswersService.save_answers(
            test_id=test_id,
            student_id=student_id,
            answers=answers,
            overwrite=overwrite,
            corrected_by=user["id"] if user else None,
        )
    except PhotoAnswersIncompatibleError as ie:
        return jsonify({
            "error": ie.message,
            "code": ie.code,
            "details": ie.details,
        }), 422
    except FileExistsError as fe:
        return jsonify({
            "error": str(fe),
            "code": "answers_exist",
            "has_existing_answers": True,
        }), 409
    except LookupError as le:
        return jsonify({"error": str(le), "code": "not_found"}), 404
    except ValueError as ve:
        return jsonify({"error": str(ve), "code": "validation_error"}), 400

    eval_result = result.get("evaluation_result") or {}
    return jsonify({
        "success": True,
        "message": (
            "Respostas atualizadas com sucesso"
            if result.get("overwritten")
            else "Respostas salvas com sucesso"
        ),
        "test_id": test_id,
        "student_id": student_id,
        "student_name": getattr(student, "name", None),
        "overwritten": result.get("overwritten"),
        "answers_count": result.get("answers_count"),
        "session_id": result.get("session_id"),
        "evaluation_result_id": eval_result.get("id") if isinstance(eval_result, dict) else None,
        "score_percentage": eval_result.get("score_percentage") if isinstance(eval_result, dict) else None,
        "grade": eval_result.get("grade") if isinstance(eval_result, dict) else None,
        "saved_answers": result.get("saved_answers"),
    }), 200


@bp.route('/test/<string:test_id>/detect-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def detect_test_answers_from_photo(test_id):
    """
    Detecta respostas por foto. Aluno opcional (query/form/JSON student_id).

    Identidade: tenta QR/ID-Grid na imagem; filtro de aluno é fallback adicional.
    """
    try:
        return _detect_answers_for_test(
            test_id, filter_student_id=_optional_student_id_from_request()
        )
    except Exception as e:
        logging.error(f"Erro em detect-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao detectar respostas", "code": "internal_error"}), 500


@bp.route('/test/<string:test_id>/student/<string:student_id>/detect-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def detect_student_answers_from_photo(test_id, student_id):
    """
    Detecta respostas por foto com filtro de aluno no path (compatível).

    Body: multipart file 'image' OU JSON/form {image: base64}
    """
    try:
        return _detect_answers_for_test(test_id, filter_student_id=student_id)
    except Exception as e:
        logging.error(f"Erro em detect-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao detectar respostas", "code": "internal_error"}), 500


@bp.route('/test/<string:test_id>/save-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def save_test_answers_from_photo(test_id):
    """
    Grava respostas. student_id obrigatório no body/query (filtro ou valor do detect).
    Body: { answers, overwrite?, student_id? }
    """
    try:
        return _save_answers_for_test(
            test_id, student_id=_optional_student_id_from_request()
        )
    except Exception as e:
        logging.error(f"Erro em save-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao salvar respostas", "code": "internal_error"}), 500


@bp.route('/test/<string:test_id>/student/<string:student_id>/save-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def save_student_answers_from_photo(test_id, student_id):
    """Grava respostas com aluno no path (compatível)."""
    try:
        return _save_answers_for_test(test_id, student_id=student_id)
    except Exception as e:
        logging.error(f"Erro em save-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao salvar respostas", "code": "internal_error"}), 500


# ---------------------------------------------------------------------------
# Correção por foto: listagens para a tela única (prova -> turma/aluno)
# ---------------------------------------------------------------------------

def _gabarito_photo_subtitle(gabarito):
    """Complemento curto para diferenciar cartões com títulos parecidos."""
    grade_names = []
    if getattr(gabarito, "grade_name", None):
        grade_names.append(str(gabarito.grade_name).strip())
    else:
        grades = getattr(gabarito, "grades", None) or []
        if isinstance(grades, str):
            try:
                grades = json.loads(grades)
            except (TypeError, ValueError):
                grades = []
        for grade in grades if isinstance(grades, list) else []:
            name = (grade or {}).get("name") if isinstance(grade, dict) else None
            if name:
                grade_names.append(str(name).strip())

    parts = []
    for name in grade_names:
        if name and name not in parts:
            parts.append(name)
    school_name = (getattr(gabarito, "school_name", None) or "").strip()
    if school_name:
        parts.append(school_name)
    return " - ".join(parts)


def _get_gabarito_for_photo(gabarito_id):
    return AnswerSheetGabarito.query.get(gabarito_id)


def _get_student_for_photo(student_id):
    return Student.query.get(student_id)


def _get_existing_gabarito_answer_result(gabarito_id, student_id):
    from app.models.answerSheetResult import AnswerSheetResult

    from app.services.application_cycle_service import (
        find_answer_sheet_result,
        resolve_answer_sheet_application,
    )

    sheet_app = resolve_answer_sheet_application(str(gabarito_id))
    return find_answer_sheet_result(
        gabarito_id, student_id, getattr(sheet_app, "id", None)
    )


@bp.route('/photo-scan/tests', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def list_photo_scan_tests():
    """
    Lista avaliações elegíveis ao escaneamento por foto (objetivas, com turmas aplicadas).

    Query: search (título), limit (default 50, máx. 100).
    """
    from app.services.cartao_resposta.photo_answers_service import (
        PhotoAnswersService,
        PhotoAnswersIncompatibleError,
    )

    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        if user['role'] == 'aluno':
            return jsonify({"error": "Alunos não podem escanear respostas"}), 403

        search = (request.args.get('search') or '').strip()
        limit = min(max(int(request.args.get('limit', 100) or 100), 1), 200)
        offset = max(int(request.args.get('offset', 0) or 0), 0)

        # EXISTS em vez de JOIN+DISTINCT: Test tem colunas JSON, que o Postgres não consegue deduplicar
        query = Test.query.filter(
            db.session.query(ClassTest.id).filter(ClassTest.test_id == Test.id).exists()
        ).filter(
            db.or_(Test.evaluation_mode.is_(None), Test.evaluation_mode != 'subjective')
        )
        if user['role'] == 'professor':
            query = query.filter(Test.created_by == user['id'])
        if search:
            query = query.filter(Test.title.ilike(f"%{search}%"))
        tests = query.order_by(Test.created_at.desc()).offset(offset).limit(limit).all()

        items = []
        for t in tests:
            try:
                PhotoAnswersService.assert_scan_compatible(t.id)
            except PhotoAnswersIncompatibleError:
                continue
            except Exception as exc:
                # evita transação abortada contaminando as próximas consultas
                db.session.rollback()
                logging.warning(f"photo-scan/tests: prova {t.id} ignorada: {exc}")
                continue
            total_students = (
                db.session.query(db.func.count(Student.id))
                .filter(
                    Student.class_id.in_(
                        db.session.query(ClassTest.class_id).filter(ClassTest.test_id == t.id)
                    )
                )
                .scalar()
            ) or 0
            items.append({
                "id": t.id,
                "title": t.title,
                "kind": "physical" if getattr(t, "evaluation_mode", None) == "physical" else "virtual",
                "evaluation_mode": getattr(t, "evaluation_mode", None),
                "created_at": t.created_at.isoformat() if getattr(t, "created_at", None) else None,
                "students_total": int(total_students),
            })

        # Cartões-resposta avulsos (gabarito sem prova vinculada)
        try:
            from app.routes.answer_sheet_routes import _user_sees_all_city_gabaritos
            from app.utils.municipality_availability import apply_municipality_availability_filter

            g_query = AnswerSheetGabarito.query.filter(AnswerSheetGabarito.test_id.is_(None))
            if not _user_sees_all_city_gabaritos(user):
                if user['role'] == 'professor':
                    # Professor só corrige o que criou (regra de assert_user_can_manual_correct)
                    g_query = g_query.filter(AnswerSheetGabarito.created_by == str(user['id']))
                else:
                    # Cartões importados/seed têm created_by nulo e são legíveis a todo o tenant
                    g_query = g_query.filter(
                        db.or_(
                            AnswerSheetGabarito.created_by == str(user['id']),
                            AnswerSheetGabarito.created_by.is_(None),
                        )
                    )
            g_query = apply_municipality_availability_filter(g_query, AnswerSheetGabarito, user)
            if search:
                g_query = g_query.filter(AnswerSheetGabarito.title.ilike(f"%{search}%"))
            gabaritos = (
                g_query.order_by(AnswerSheetGabarito.created_at.desc())
                .offset(offset)
                .limit(limit)
                .all()
            )
            for g in gabaritos:
                if not PhotoAnswersService.is_gabarito_scan_compatible(g):
                    continue
                items.append({
                    "id": g.id,
                    "title": g.title or "Cartão resposta",
                    "subtitle": _gabarito_photo_subtitle(g),
                    "kind": "cartao",
                    "evaluation_mode": None,
                    "created_at": g.created_at.isoformat() if getattr(g, "created_at", None) else None,
                    "students_total": None,
                })
        except Exception as exc:
            db.session.rollback()
            logging.warning(f"photo-scan/tests: falha ao listar cartões: {exc}", exc_info=True)

        counts = {"virtual": 0, "physical": 0, "cartao": 0}
        for it in items:
            counts[it["kind"]] = counts.get(it["kind"], 0) + 1

        return jsonify({"tests": items, "total": len(items), "counts": counts}), 200
    except Exception as e:
        logging.error(f"Erro em photo-scan/tests: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao listar avaliações", "code": "internal_error"}), 500


@bp.route('/photo-scan/tests/<string:test_id>/students', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def list_photo_scan_students(test_id):
    """
    Turmas e alunos de uma avaliação, com estado de correção.

    Retorna classes[] (id, name, school_name, grade_name) e students[]
    (id, name, registration, class_id, status: pendente|corrigido, score_percentage, corrected_at).
    """
    from app.models.testSession import TestSession

    try:
        user = get_current_user_from_token()
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Prova não encontrada", "code": "test_not_found"}), 404
        denied = _assert_can_manage_test(user, test)
        if denied:
            return denied

        class_ids = [ct.class_id for ct in ClassTest.query.filter_by(test_id=test_id).all() if ct.class_id]
        if not class_ids:
            return jsonify({"classes": [], "students": [], "summary": {"total": 0, "corrected": 0, "pending": 0}}), 200

        classes = Class.query.filter(Class.id.in_(class_ids)).all()
        grade_names = {}
        for g in Grade.query.filter(Grade.id.in_([c.grade_id for c in classes if c.grade_id])).all():
            grade_names[str(g.id)] = getattr(g, "name", None)

        classes_out = []
        for c in classes:
            school = None
            try:
                school = c.school
            except Exception:
                school = None
            classes_out.append({
                "id": str(c.id),
                "name": c.name,
                "school_id": str(getattr(school, "id", "") or c.school_id or ""),
                "school_name": getattr(school, "name", None),
                "grade_name": grade_names.get(str(c.grade_id)),
            })
        classes_out.sort(key=lambda x: ((x["school_name"] or ""), (x["name"] or "")))

        students = (
            Student.query.filter(Student.class_id.in_(class_ids))
            .order_by(Student.name)
            .all()
        )
        sessions = {
            s.student_id: s
            for s in TestSession.query.filter(
                TestSession.test_id == test_id,
                TestSession.student_id.in_([s.id for s in students] or [""]),
            ).all()
        }
        results = {
            r.student_id: r
            for r in EvaluationResult.query.filter(
                EvaluationResult.test_id == test_id,
                EvaluationResult.student_id.in_([s.id for s in students] or [""]),
            ).all()
        }

        out = []
        for s in students:
            sess = sessions.get(s.id)
            res = results.get(s.id)
            corrected = bool(
                (sess and sess.status in ("corrigida", "revisada", "finalizada") and sess.submitted_at)
                or res
            )
            out.append({
                "id": s.id,
                "name": s.name,
                "registration": s.registration,
                "class_id": str(s.class_id) if s.class_id else None,
                "status": "corrigido" if corrected else "pendente",
                "score_percentage": getattr(res, "score_percentage", None) if res else None,
                "corrected_at": (
                    sess.corrected_at.isoformat() if sess and sess.corrected_at else None
                ),
            })

        corrected_n = sum(1 for o in out if o["status"] == "corrigido")
        return jsonify({
            "test": {"id": test.id, "title": test.title},
            "classes": classes_out,
            "students": out,
            "summary": {"total": len(out), "corrected": corrected_n, "pending": len(out) - corrected_n},
        }), 200
    except Exception as e:
        logging.error(f"Erro em photo-scan students: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao listar alunos", "code": "internal_error"}), 500


# ---------------------------------------------------------------------------
# Correção por foto: cartão-resposta avulso (AnswerSheetGabarito sem Test)
# ---------------------------------------------------------------------------

def _load_gabarito_for_photo(gabarito_id):
    """Retorna (gabarito, erro_response). Cartão com Test vinculado usa as rotas de prova."""
    gabarito = _get_gabarito_for_photo(gabarito_id)
    if not gabarito:
        return None, (jsonify({"error": "Cartão não encontrado", "code": "gabarito_not_found"}), 404)
    if gabarito.test_id:
        return None, (jsonify({
            "error": "Este gabarito está vinculado a uma prova. Use as rotas de prova para correção por foto.",
            "code": "use_test_routes",
            "test_id": str(gabarito.test_id),
        }), 422)
    return gabarito, None


@bp.route('/photo-scan/gabaritos/<string:gabarito_id>/students', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def list_photo_scan_gabarito_students(gabarito_id):
    """Turmas e alunos de um cartão-resposta, com estado de correção (mesmo contrato da prova)."""
    from app.models.answerSheetResult import AnswerSheetResult
    from app.services.application_cycle_service import scope_answer_sheet_query
    from app.services.cartao_resposta.manual_answer_sheet_service import (
        ManualAnswerSheetError,
        list_students_for_gabarito,
    )
    from app.utils.tenant_middleware import get_current_tenant_context

    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "User not found or token invalid"}), 401
        context = get_current_tenant_context()
        if not context or not context.city_id:
            return jsonify({"error": "Contexto de município é obrigatório"}), 400

        gabarito, err = _load_gabarito_for_photo(gabarito_id)
        if err:
            return err

        try:
            payload = list_students_for_gabarito(
                gabarito_id=gabarito_id,
                user=user,
                city_id=str(context.city_id),
                flat=True,
            )
        except ManualAnswerSheetError as me:
            if me.status_code == 404 and "Nenhuma turma" in me.message:
                return jsonify({
                    "test": {"id": gabarito.id, "title": gabarito.title},
                    "classes": [], "students": [],
                    "empty_reason": "no_target_classes",
                    "summary": {"total": 0, "corrected": 0, "pending": 0},
                }), 200
            return jsonify({"error": me.message, "code": "gabarito_students_error"}), me.status_code

        scores = {
            str(r.student_id): r.score_percentage
            for r in scope_answer_sheet_query(
                AnswerSheetResult.query.filter_by(gabarito_id=gabarito_id),
                AnswerSheetResult,
                gabarito_id,
            ).all()
        }

        classes_map = {}
        students_out = []
        for s in payload.get("students", []):
            cid = s.get("class_id")
            if cid and cid not in classes_map:
                classes_map[cid] = {
                    "id": cid,
                    "name": s.get("class_name"),
                    "school_id": s.get("school_id"),
                    "school_name": s.get("school_name"),
                    "grade_name": s.get("grade_name"),
                }
            corrected = bool(s.get("has_result"))
            students_out.append({
                "id": s["student_id"],
                "name": s.get("name") or "",
                "registration": s.get("registration"),
                "class_id": cid,
                "status": "corrigido" if corrected else "pendente",
                "score_percentage": scores.get(s["student_id"]) if corrected else None,
                "corrected_at": s.get("corrected_at"),
            })

        classes_out = sorted(
            classes_map.values(), key=lambda x: ((x["school_name"] or ""), (x["name"] or ""))
        )
        corrected_n = sum(1 for o in students_out if o["status"] == "corrigido")
        return jsonify({
            "test": {"id": gabarito.id, "title": gabarito.title},
            "classes": classes_out,
            "students": students_out,
            "summary": {
                "total": len(students_out),
                "corrected": corrected_n,
                "pending": len(students_out) - corrected_n,
            },
        }), 200
    except Exception as e:
        logging.error(f"Erro em photo-scan gabarito students: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao listar alunos", "code": "internal_error"}), 500


def _detect_answers_for_gabarito(gabarito_id, filter_student_id=None):
    from app.services.cartao_resposta.photo_answers_detector import (
        PhotoAnswersDetector,
        PhotoAnswersDetectionError,
    )
    from app.services.cartao_resposta.photo_answers_service import PhotoAnswersService
    from app.services.cartao_resposta.photo_identity import (
        detect_sheet_identity,
        resolve_identity_with_filter,
    )
    from app.services.cartao_resposta.manual_answer_sheet_service import (
        ManualAnswerSheetError,
        assert_user_can_manual_correct,
    )

    user = get_current_user_from_token()
    if not user:
        return jsonify({"error": "User not found or token invalid"}), 401
    if user['role'] == 'aluno':
        return jsonify({"error": "Alunos não podem escanear respostas"}), 403

    gabarito, err = _load_gabarito_for_photo(gabarito_id)
    if err:
        return err

    if filter_student_id:
        student = _get_student_for_photo(filter_student_id)
        if not student:
            return jsonify({"error": "Aluno não encontrado", "code": "student_not_found"}), 404
        try:
            assert_user_can_manual_correct(user, gabarito, student)
        except ManualAnswerSheetError as me:
            return jsonify({"error": me.message, "code": "forbidden"}), me.status_code

    image_data, content_type = _extract_image_from_request()
    if not image_data:
        return jsonify({
            "error": "Imagem não fornecida. Envie o arquivo no campo 'image'.",
            "code": "missing_image",
        }), 400
    try:
        PhotoAnswersService.validate_image_bytes(image_data, content_type)
    except ValueError as ve:
        return jsonify({"error": str(ve), "code": "invalid_image"}), 400

    if not PhotoAnswersService.is_gabarito_scan_compatible(gabarito):
        return jsonify({
            "error": "Este cartão não possui topologia ou gabarito configurados para leitura por foto.",
            "code": "missing_topology",
        }), 422

    topology = PhotoAnswersService.resolve_gabarito_topology(gabarito)
    questions_meta = PhotoAnswersService.get_gabarito_questions_meta(gabarito)

    detected_id = detect_sheet_identity(image_data)
    identity = resolve_identity_with_filter(
        filter_student_id=filter_student_id,
        expected_gabarito_id=gabarito_id,
        detected=detected_id,
    )
    resolved_student = identity.get("student_id")
    if resolved_student and not filter_student_id:
        student = _get_student_for_photo(resolved_student)
        if student:
            try:
                assert_user_can_manual_correct(user, gabarito, student)
            except ManualAnswerSheetError as me:
                return jsonify({"error": me.message, "code": "forbidden"}), me.status_code

    existing = {}
    if resolved_student:
        existing = PhotoAnswersService.get_gabarito_existing_answers(
            gabarito_id, resolved_student
        )

    detector = PhotoAnswersDetector(debug=Config.OMR_DEBUG)
    try:
        detection = detector.detect(image_data, topology)
    except PhotoAnswersDetectionError as de:
        status = 422 if de.code in (
            "blocks_mismatch", "missing_topology", "topology_image_mismatch", "bubbles_not_found",
        ) else 400
        return jsonify(de.to_dict()), status

    student_name = None
    if filter_student_id:
        st = _get_student_for_photo(filter_student_id)
        student_name = getattr(st, "name", None) if st else None

    return jsonify(_build_photo_detect_response(
        doc_id=gabarito_id,
        doc_title=gabarito.title,
        questions_meta=questions_meta,
        topology=topology,
        detection=detection,
        identity=identity,
        existing=existing,
        student_name=student_name,
    )), 200


def _save_answers_for_gabarito(gabarito_id, student_id):
    from app.services.cartao_resposta.manual_answer_sheet_service import (
        ManualAnswerSheetError,
        submit_manual_correction,
    )

    user = get_current_user_from_token()
    if not user:
        return jsonify({"error": "User not found or token invalid"}), 401

    gabarito, err = _load_gabarito_for_photo(gabarito_id)
    if err:
        return err

    if not student_id:
        return jsonify({
            "error": (
                "student_id obrigatório para salvar. Informe no path, query ou body "
                "(filtro) ou use o student_id devolvido na detecção."
            ),
            "code": "missing_student",
        }), 400

    data = request.get_json(silent=True) or {}
    answers = data.get("answers")
    overwrite = bool(data.get("overwrite", False))
    if not isinstance(answers, dict):
        return jsonify({
            "error": "Campo 'answers' deve ser um objeto {questão: alternativa}",
            "code": "invalid_payload",
        }), 400

    existing = _get_existing_gabarito_answer_result(gabarito_id, student_id)
    if existing and not overwrite:
        return jsonify({
            "error": "Já existem respostas para este aluno neste cartão",
            "code": "answers_exist",
            "has_existing_answers": True,
        }), 409

    try:
        result = submit_manual_correction(
            gabarito_id=gabarito_id,
            test_id=None,
            student_id=student_id,
            raw_answers=answers,
            user=user,
            detection_method="photo",
        )
    except ManualAnswerSheetError as me:
        return jsonify({"error": me.message, "code": "validation_error"}), me.status_code

    return jsonify({
        "success": True,
        "message": "Respostas atualizadas com sucesso" if existing else "Respostas salvas com sucesso",
        "test_id": gabarito_id,
        "student_id": student_id,
        "student_name": result.get("student_name"),
        "overwritten": bool(existing),
        "answers_count": len(answers),
        "evaluation_result_id": result.get("answer_sheet_result_id"),
        "score_percentage": result.get("percentage"),
        "grade": (result.get("saved") or {}).get("grade") if isinstance(result.get("saved"), dict) else None,
    }), 200


@bp.route('/gabarito/<string:gabarito_id>/detect-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def detect_gabarito_answers_from_photo_optional(gabarito_id):
    """Detect cartão com aluno opcional (query/form/JSON)."""
    try:
        return _detect_answers_for_gabarito(
            gabarito_id, filter_student_id=_optional_student_id_from_request()
        )
    except Exception as e:
        logging.error(f"Erro em gabarito detect-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao detectar respostas", "code": "internal_error"}), 500


@bp.route('/gabarito/<string:gabarito_id>/student/<string:student_id>/detect-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def detect_gabarito_answers_from_photo(gabarito_id, student_id):
    """Detecta respostas por foto para cartão-resposta (filtro de aluno no path)."""
    try:
        return _detect_answers_for_gabarito(gabarito_id, filter_student_id=student_id)
    except Exception as e:
        logging.error(f"Erro em gabarito detect-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao detectar respostas", "code": "internal_error"}), 500


@bp.route('/gabarito/<string:gabarito_id>/save-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def save_gabarito_answers_from_photo_optional(gabarito_id):
    """Save cartão; student_id no body/query se não estiver no path."""
    try:
        return _save_answers_for_gabarito(
            gabarito_id, student_id=_optional_student_id_from_request()
        )
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro em gabarito save-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao salvar respostas", "code": "internal_error"}), 500


@bp.route('/gabarito/<string:gabarito_id>/student/<string:student_id>/save-answers', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def save_gabarito_answers_from_photo(gabarito_id, student_id):
    """
    Grava respostas revisadas de um cartão-resposta (AnswerSheetResult).

    Body: {"answers": {"1": "A", ...}, "overwrite": bool}. 409 se já existe resultado e overwrite falso.
    """
    try:
        return _save_answers_for_gabarito(gabarito_id, student_id=student_id)
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro em gabarito save-answers: {e}", exc_info=True)
        return jsonify({"error": "Erro interno ao salvar respostas", "code": "internal_error"}), 500
