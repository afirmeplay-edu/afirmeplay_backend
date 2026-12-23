# -*- coding: utf-8 -*-
"""
Serviço para gerenciar resultados de avaliação calculados
"""
from app import db
from app.models.evaluationResult import EvaluationResult
from app.models.test import Test
from app.models.question import Question
from app.models.student import Student
from app.models.school import School
from app.models.studentClass import Class
from app.models.studentAnswer import StudentAnswer
from app.services.evaluation_calculator import EvaluationCalculator
from app.report_analysis.services import ReportAggregateService
from app.utils.decimal_helpers import round_to_two_decimals
from app.utils.school_equal_weight_means import mean_grade_and_proficiency_equal_weight_by_school_from_subject_rows
from datetime import datetime
import logging
from typing import Dict, Any, Optional, List
import json

class EvaluationResultService:
    
    @staticmethod
    def is_multiple_choice_question(question_type) -> bool:
        """multipleChoice e multiple_choice são a mesma questão objetiva."""
        from app.mapa_questoes.helpers import OBJECTIVE_TYPES, normalize_question_type

        return normalize_question_type(question_type) in OBJECTIVE_TYPES

    @staticmethod
    def check_multiple_choice_answer(student_answer, correct_answer, alternatives=None):
        """
        Acerto de múltipla escolha pela letra da alternativa correta.

        A mesma regra do mapa de questões: resposta e gabarito viram A–H
        (letra, id, texto da opção, "Gabarito: C." ou isCorrect).
        """
        from app.mapa_questoes.helpers import answer_to_letter, gabarito_letter

        if student_answer is None or str(student_answer).strip() == "":
            return False

        marked = answer_to_letter(student_answer, alternatives)
        gabarito = gabarito_letter(correct_answer, alternatives)
        if marked and gabarito:
            return marked == gabarito

        if not correct_answer:
            logging.warning(
                "Alternativa correta vazia: correct_answer=%s, student_answer=%s",
                correct_answer,
                student_answer,
            )
            return False

        is_correct = str(student_answer).strip().lower() == str(correct_answer).strip().lower()
        logging.debug(
            "Verificando resposta: '%s' vs '%s' => %s",
            student_answer,
            correct_answer,
            is_correct,
        )
        return is_correct
    
    @staticmethod
    def _calculate_subject_specific_results(
        test_id: str,
        student_id: str,
        questions: List[Question],
        answers: List[StudentAnswer],
        course_name: str,
        use_simple_calculation: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Calcula resultados específicos por disciplina quando há múltiplas disciplinas
        
        Args:
            test_id: ID do teste
            student_id: ID do aluno
            questions: Lista de questões do teste
            answers: Lista de respostas do aluno
            course_name: Nome do curso
            use_simple_calculation: Se True, nota = acertos/total × 10
            
        Returns:
            Lista de resultados por disciplina
        """
        from app.models.subject import Subject
        
        # Agrupar questões por disciplina
        questions_by_subject = {}
        for question in questions:
            if question.subject_id:
                if question.subject_id not in questions_by_subject:
                    questions_by_subject[question.subject_id] = []
                questions_by_subject[question.subject_id].append(question)
        
        subject_results = []
        
        for subject_id, subject_questions in questions_by_subject.items():
            # Buscar informações da disciplina
            subject_obj = Subject.query.get(subject_id)
            if not subject_obj:
                continue
                
            subject_name = subject_obj.name
            total_questions_subject = len(subject_questions)
            
            # Filtrar respostas para esta disciplina
            subject_question_ids = [q.id for q in subject_questions]
            subject_answers = [a for a in answers if a.question_id in subject_question_ids]
            answered_questions = len(subject_answers)
            
            # Calcular acertos para esta disciplina
            correct_answers_subject = 0
            for answer in subject_answers:
                question = next((q for q in subject_questions if q.id == answer.question_id), None)
                if question:
                    if EvaluationResultService.is_multiple_choice_question(question.question_type):
                        is_correct = EvaluationResultService.check_multiple_choice_answer(answer.answer, question.correct_answer, question.alternatives)
                        if is_correct:
                            correct_answers_subject += 1
                    elif question.correct_answer:
                        if str(answer.answer).strip().lower() == str(question.correct_answer).strip().lower():
                            correct_answers_subject += 1
            
            # Em branco conta como erro. Respeita grade_calculation_type da prova.
            result = EvaluationCalculator.calculate_complete_evaluation(
                correct_answers=correct_answers_subject,
                total_questions=total_questions_subject,
                course_name=course_name,
                subject_name=subject_name,
                use_simple_calculation=bool(use_simple_calculation),
            )
            
            score_percentage = (correct_answers_subject / total_questions_subject * 100) if total_questions_subject > 0 else 0
            
            subject_results.append({
                'subject_id': subject_id,
                'subject_name': subject_name,
                'correct_answers': correct_answers_subject,
                'total_questions': total_questions_subject,
                'answered_questions': answered_questions,
                'score_percentage': round_to_two_decimals(score_percentage),
                'grade': result['grade'],
                'proficiency': result['proficiency'],
                'classification': result['classification']
            })
        
        return subject_results
    
    @staticmethod
    def calculate_and_save_result(
        test_id: str,
        student_id: str,
        session_id: str,
        schedule_rebuild: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """
        Calcula e salva o resultado completo de uma avaliação para um aluno
        
        Args:
            test_id: ID do teste
            student_id: ID do aluno
            session_id: ID da sessão
            schedule_rebuild: se False, não agenda rebuild_reports_for_test; o chamador
                agenda uma vez por prova usando 'rebuild_city_id' do retorno.
            
        Returns:
            Dicionário com os resultados calculados ou None se erro
        """
        try:
            # Buscar o teste e suas questões
            test = Test.query.get(test_id)
            if not test:
                logging.error(f"Teste {test_id} não encontrado")
                return None
            
            # Buscar todas as questões do teste
            # Buscar questões do teste através da tabela de associação
            from app.models.testQuestion import TestQuestion
            test_question_ids = [tq.question_id for tq in TestQuestion.query.filter_by(test_id=test_id).order_by(TestQuestion.order).all()]
            questions = Question.query.filter(Question.id.in_(test_question_ids)).all() if test_question_ids else []
            total_questions = len(questions)
            
            if total_questions == 0:
                logging.warning(f"Nenhuma questão encontrada para o teste {test_id}")
                return None
            
            # Buscar respostas do aluno
            from app.models.testSession import TestSession
            from app.services.application_cycle_service import (
                answers_query,
                application_id_from_session,
                find_evaluation_result,
            )

            from app.services.application_cycle_service import (
                bind_row_cycle,
                resolve_write_application_id,
            )

            session_row = TestSession.query.get(session_id) if session_id else None
            application_id = application_id_from_session(session_row)
            if not application_id:
                stored = (
                    EvaluationResult.query.filter_by(student_id=str(student_id), test_id=str(test_id))
                    .filter(EvaluationResult.application_id.isnot(None))
                    .all()
                    if hasattr(EvaluationResult, "application_id")
                    else []
                )
                stored_cycles = {str(row.application_id) for row in stored if row.application_id}
                if len(stored_cycles) == 1:
                    application_id = next(iter(stored_cycles))
                else:
                    application_id = resolve_write_application_id(str(test_id), str(student_id))
                bind_row_cycle(session_row, application_id)
            raw_answers = answers_query(student_id, test_id, application_id).all()

            # Deduplicar por questão: manter a resposta mais recente por question_id
            answers_by_question: Dict[str, StudentAnswer] = {}
            for a in raw_answers:
                qid = str(a.question_id)
                prev = answers_by_question.get(qid)
                if not prev:
                    answers_by_question[qid] = a
                    continue
                prev_ts = getattr(prev, "answered_at", None)
                a_ts = getattr(a, "answered_at", None)
                if prev_ts is None and a_ts is not None:
                    answers_by_question[qid] = a
                elif prev_ts is not None and a_ts is not None and a_ts >= prev_ts:
                    answers_by_question[qid] = a

            answers = list(answers_by_question.values())
            
            # Calcular acertos
            correct_answers = 0
            for answer in answers:
                question = next((q for q in questions if q.id == answer.question_id), None)
                if question:
                    if EvaluationResultService.is_multiple_choice_question(question.question_type):
                        # Verificar usando correct_answer para questões de múltipla escolha
                        is_correct = EvaluationResultService.check_multiple_choice_answer(answer.answer, question.correct_answer, question.alternatives)
                        if is_correct:
                            correct_answers += 1
                    elif question.correct_answer:
                        # Para outros tipos de questão que usam correct_answer
                        if str(answer.answer).strip().lower() == str(question.correct_answer).strip().lower():
                            correct_answers += 1
            
            # Buscar nome do curso baseado no ID
            course_name = "Anos Iniciais"  # Padrão
            if test.course:
                try:
                    from app.models.educationStage import EducationStage
                    import uuid
                    course_uuid = uuid.UUID(test.course)
                    course_obj = EducationStage.query.get(course_uuid)
                    if course_obj:
                        course_name = course_obj.name
                except (ValueError, TypeError, Exception):
                    pass
            
            # Determinar se deve usar subjects_info ou subject_rel
            use_subjects_info = False
            subject_name = "Outras"
            
            if test.subjects_info and isinstance(test.subjects_info, list) and len(test.subjects_info) > 0:
                # Verificar se há questões com subject_id (múltiplas disciplinas)
                questions_with_subject = [q for q in questions if q.subject_id]
                if questions_with_subject:
                    use_subjects_info = True
                    logging.info(f"Usando subjects_info para cálculo de proficiência por disciplina")
                else:
                    # Se não há subject_id nas questões, usar subject_rel
                    subject_name = test.subject_rel.name if test.subject_rel else "Outras"
            else:
                # Usar subject_rel como fallback
                subject_name = test.subject_rel.name if test.subject_rel else "Outras"
            
            # Determinar tipo de cálculo baseado na configuração do teste
            use_simple_calculation = test.grade_calculation_type == 'simple'
            
            if use_subjects_info:
                # Calcular resultados por disciplina
                subject_results = EvaluationResultService._calculate_subject_specific_results(
                    test_id,
                    student_id,
                    questions,
                    answers,
                    course_name,
                    use_simple_calculation=use_simple_calculation,
                )
                
                # Regra B: proficiência geral = média das profs; nota = calculate_grade(média).
                if subject_results:
                    proficiencies = [sr['proficiency'] for sr in subject_results]
                    proficiency_geral = (
                        sum(proficiencies) / len(proficiencies) if proficiencies else 0.0
                    )
                    proficiency_geral = round_to_two_decimals(proficiency_geral)

                    has_matematica = any(
                        (sr.get('subject_name') and 'matem' in str(sr.get('subject_name')).lower())
                        for sr in subject_results
                    )

                    if use_simple_calculation:
                        total_acertos = sum(int(sr.get('correct_answers') or 0) for sr in subject_results)
                        total_qs = sum(int(sr.get('total_questions') or 0) for sr in subject_results)
                        grade_geral = EvaluationCalculator.calculate_grade(
                            proficiency_geral,
                            course_name,
                            "GERAL",
                            use_simple_calculation=True,
                            correct_answers=total_acertos,
                            total_questions=total_qs,
                            has_matematica=has_matematica,
                        )
                    else:
                        grade_geral = EvaluationCalculator.calculate_grade(
                            proficiency_geral,
                            course_name,
                            "GERAL",
                            has_matematica=has_matematica,
                        )

                    classification_geral = EvaluationCalculator.determine_classification(
                        proficiency_geral,
                        course_name,
                        "GERAL",
                        has_matematica=has_matematica,
                    )
                    
                    result = {
                        'proficiency': proficiency_geral,
                        'grade': round_to_two_decimals(grade_geral),
                        'classification': classification_geral,
                        'correct_answers': correct_answers,
                        'total_questions': total_questions,
                        'accuracy_rate': round_to_two_decimals((correct_answers / total_questions) * 100) if total_questions > 0 else 0.0
                    }
                else:
                    # Fallback se não conseguir calcular por disciplina
                    result = EvaluationCalculator.calculate_complete_evaluation(
                        correct_answers=correct_answers,
                        total_questions=total_questions,
                        course_name=course_name,
                        subject_name=subject_name,
                        use_simple_calculation=use_simple_calculation
                    )
            else:
                # Calcular resultado geral (método original)
                result = EvaluationCalculator.calculate_complete_evaluation(
                    correct_answers=correct_answers,
                    total_questions=total_questions,
                    course_name=course_name,
                    subject_name=subject_name,
                    use_simple_calculation=use_simple_calculation
                )
            
            # Calcular percentual de acertos
            score_percentage = (correct_answers / total_questions * 100) if total_questions > 0 else 0
            
            # Preparar resultados por disciplina para salvar em JSON
            subject_results_json = None
            if use_subjects_info and subject_results:
                subject_results_json = {}
                for sr in subject_results:
                    subject_results_json[str(sr['subject_id'])] = {
                        'subject_name': sr['subject_name'],
                        'correct_answers': sr['correct_answers'],
                        'total_questions': sr['total_questions'],
                        'answered_questions': sr['answered_questions'],
                        'score_percentage': sr['score_percentage'],
                        'grade': sr['grade'],
                        'proficiency': sr['proficiency'],
                        'classification': sr['classification']
                    }
            
            # Verificar se já existe resultado para este aluno neste teste
            existing_result = find_evaluation_result(student_id, test_id, application_id)

            student_obj = Student.query.get(student_id)
            from app.services.evaluation_result_snapshot import build_placement_snapshots_from_student

            placement = build_placement_snapshots_from_student(student_obj) if student_obj else {}

            if existing_result:
                # Atualizar resultado existente (não alterar session_id para evitar problemas de FK)
                bind_row_cycle(existing_result, application_id)
                existing_result.correct_answers = correct_answers
                existing_result.total_questions = total_questions
                existing_result.score_percentage = score_percentage
                existing_result.grade = result['grade']
                existing_result.proficiency = result['proficiency']
                existing_result.classification = result['classification']
                existing_result.subject_results = subject_results_json
                existing_result.calculated_at = datetime.utcnow()

                for snap_key in (
                    "school_id_snapshot",
                    "class_id_snapshot",
                    "grade_id_snapshot",
                    "enrollment_id_snapshot",
                ):
                    if getattr(existing_result, snap_key, None) is None and placement.get(snap_key) is not None:
                        setattr(existing_result, snap_key, placement[snap_key])
                if (
                    getattr(existing_result, "student_name_snapshot", None) is None
                    and student_obj is not None
                    and getattr(student_obj, "name", None)
                ):
                    existing_result.student_name_snapshot = student_obj.name

                evaluation_result = existing_result
            else:
                # Criar novo resultado
                evaluation_result = EvaluationResult(
                    test_id=test_id,
                    application_id=application_id,
                    student_id=student_id,
                    session_id=session_id,
                    correct_answers=correct_answers,
                    total_questions=total_questions,
                    score_percentage=score_percentage,
                    grade=result['grade'],
                    proficiency=result['proficiency'],
                    classification=result['classification'],
                )
                evaluation_result.subject_results = subject_results_json
                for snap_key, snap_val in placement.items():
                    if snap_val is not None:
                        setattr(evaluation_result, snap_key, snap_val)
                if student_obj is not None and getattr(student_obj, "name", None):
                    evaluation_result.student_name_snapshot = student_obj.name
                db.session.add(evaluation_result)

            # Marcar agregados como desatualizados antes do commit (escola/turma do snapshot)
            scope_school_id = None
            scope_city_id = None
            class_identifier = None
            if getattr(evaluation_result, "school_id_snapshot", None):
                scope_school_id = str(evaluation_result.school_id_snapshot)
            elif student_obj:
                scope_school_id = getattr(student_obj, "school_id", None)

            class_identifier = getattr(evaluation_result, "class_id_snapshot", None)
            if class_identifier is None and student_obj:
                class_identifier = getattr(student_obj, "class_id", None)

            if not scope_school_id and class_identifier:
                class_obj = Class.query.get(class_identifier)
                if class_obj and getattr(class_obj, "school_id", None):
                    scope_school_id = class_obj.school_id
            if scope_school_id:
                school_obj = School.query.get(scope_school_id)
                if school_obj and getattr(school_obj, "city_id", None):
                    scope_city_id = school_obj.city_id
                else:
                    scope_city_id = None

            # Marcar todos os escopos como dirty
            # ResultadoEscopo: invalida todos os escopos (roster/alunos na chave).
            ReportAggregateService.invalidate_for_test(test_id, commit=False)
            ReportAggregateService.mark_dirty(test_id, 'overall', None, commit=False)
            ReportAggregateService.mark_ai_dirty(test_id, 'overall', None, commit=False)
            
            if scope_school_id:
                ReportAggregateService.mark_dirty(test_id, 'school', scope_school_id, commit=False)
                ReportAggregateService.mark_ai_dirty(test_id, 'school', scope_school_id, commit=False)
            
            if scope_city_id:
                ReportAggregateService.mark_dirty(test_id, 'city', scope_city_id, commit=False)
                ReportAggregateService.mark_ai_dirty(test_id, 'city', scope_city_id, commit=False)
            
            # Marcar dirty para professores vinculados às turmas do aluno
            if class_identifier:
                from app.models.teacherClass import TeacherClass
                
                # Buscar professores vinculados à turma do aluno
                teacher_classes = TeacherClass.query.filter_by(class_id=class_identifier).all()
                teacher_ids = [tc.teacher_id for tc in teacher_classes]
                
                # Marcar dirty para cada professor
                for teacher_id in teacher_ids:
                    ReportAggregateService.mark_dirty(test_id, 'teacher', teacher_id, commit=False)
                    ReportAggregateService.mark_ai_dirty(test_id, 'teacher', teacher_id, commit=False)
            
            db.session.commit()
            
            # Disparar task Celery para rebuild (com debounce). Passar city_id para a task
            # setar o schema do tenant (multi-tenant: Celery não tem JWT/request).
            if schedule_rebuild:
                try:
                    if scope_city_id:
                        from app.report_analysis.tasks import rebuild_reports_for_test
                        rebuild_reports_for_test.delay(test_id, str(scope_city_id))
                        logging.info(f"Task de rebuild agendada para test_id={test_id}, city_id={scope_city_id}")
                    else:
                        logging.debug("Rebuild não agendado: scope_city_id ausente (sem tenant para report_aggregates)")
                except Exception as e:
                    logging.warning(f"Erro ao agendar task de rebuild: {str(e)}. Continuando sem rebuild automático.")
                    # Não falhar se Celery não estiver disponível
            
            # Preparar resposta com informações adicionais se houver múltiplas disciplinas
            response_data = {
                'id': evaluation_result.id,
                'test_id': test_id,
                'student_id': student_id,
                'session_id': session_id,
                'correct_answers': correct_answers,
                'total_questions': total_questions,
                'score_percentage': score_percentage,
                'grade': result['grade'],
                'proficiency': result['proficiency'],
                'classification': result['classification'],
                'calculated_at': evaluation_result.calculated_at.isoformat() if evaluation_result.calculated_at else None
            }
            if not schedule_rebuild:
                response_data['rebuild_city_id'] = str(scope_city_id) if scope_city_id else None
            
            # Adicionar resultados por disciplina se disponível
            if use_subjects_info and 'subject_results' in locals():
                response_data['subject_results'] = subject_results
                response_data['calculation_method'] = 'by_subject'
            else:
                response_data['calculation_method'] = 'general'
            
            return response_data
            
        except Exception as e:
            logging.error(f"Erro ao calcular resultado para aluno {student_id} no teste {test_id}: {str(e)}", exc_info=True)
            db.session.rollback()
            return None
    
    @staticmethod
    def get_evaluation_results(test_id: str) -> Dict[str, Any]:
        """
        Busca todos os resultados calculados de uma avaliação
        
        Args:
            test_id: ID do teste
            
        Returns:
            Dicionário com estatísticas agregadas
        """
        try:
            from app.models.classTest import ClassTest
            from app.models.student import Student
            from app.services.evaluation_result_snapshot import (
                query_evaluation_results_for_class_group,
                student_ids_for_class_group_with_snapshots,
            )

            from app.services.application_cycle_service import report_class_tests

            class_tests = report_class_tests(test_id)
            class_ids = [ct.class_id for ct in class_tests]
            
            if not class_ids:
                return {
                    'total_alunos': 0,
                    'alunos_participantes': 0,
                    'alunos_pendentes': 0,
                    'alunos_ausentes': 0,
                    'media_nota': 0.0,
                    'media_proficiencia': 0.0,
                    'distribuicao_classificacao': {
                        'abaixo_do_basico': 0,
                        'basico': 0,
                        'adequado': 0,
                        'avancado': 0
                    }
                }
            
            # Alunos atuais nas turmas + alunos com resultado snapshot nessas turmas (transferidos)
            base_roster = Student.query.filter(Student.class_id.in_(class_ids)).all()
            base_ids = {s.id for s in base_roster}
            merged_ids = student_ids_for_class_group_with_snapshots(test_id, class_ids, base_ids)
            todos_alunos = Student.query.filter(Student.id.in_(merged_ids)).all() if merged_ids else []
            total_alunos = len(todos_alunos)
            
            base_ids_list = list(base_ids)
            results = query_evaluation_results_for_class_group(test_id, class_ids, base_ids_list).all()
            
            if not results:
                return {
                    'total_alunos': total_alunos,
                    'alunos_participantes': 0,
                    'alunos_pendentes': total_alunos,
                    'alunos_ausentes': 0,
                    'media_nota': 0.0,
                    'media_proficiencia': 0.0,
                    'distribuicao_classificacao': {
                        'abaixo_do_basico': 0,
                        'basico': 0,
                        'adequado': 0,
                        'avancado': 0
                    }
                }
            
            # Um registro por aluno (evita duplicar médias se houver mais de uma linha)
            results_por_aluno = {}
            for r in results:
                if not r.student_id:
                    continue
                prev = results_por_aluno.get(r.student_id)
                if prev is None or (
                    getattr(r, "calculated_at", None)
                    and getattr(prev, "calculated_at", None)
                    and r.calculated_at > prev.calculated_at
                ):
                    results_por_aluno[r.student_id] = r
            unique_results = list(results_por_aluno.values())

            # Calcular estatísticas (um participante por aluno)
            alunos_participantes = len(unique_results)
            alunos_pendentes = total_alunos - alunos_participantes
            
            if alunos_participantes > 0:
                media_nota = sum(r.grade for r in unique_results) / alunos_participantes
                media_proficiencia = sum(r.proficiency for r in unique_results) / alunos_participantes
            else:
                media_nota = 0.0
                media_proficiencia = 0.0
            
            # Distribuição de classificação
            distribuicao = {
                'abaixo_do_basico': 0,
                'basico': 0,
                'adequado': 0,
                'avancado': 0
            }
            
            for result in unique_results:
                if result.classification:
                    classification_lower = result.classification.lower().replace(' ', '_')
                    if classification_lower in distribuicao:
                        distribuicao[classification_lower] += 1
            
            return {
                'total_alunos': total_alunos,
                'alunos_participantes': alunos_participantes,
                'alunos_pendentes': alunos_pendentes,
                'alunos_ausentes': 0,
                'media_nota': round(media_nota, 2),
                'media_proficiencia': round(media_proficiencia, 2),
                'distribuicao_classificacao': distribuicao
            }
            
        except Exception as e:
            logging.error(f"Erro ao buscar resultados dos alunos do teste {test_id}: {str(e)}", exc_info=True)
            return []
    
    @staticmethod
    def get_subject_detailed_statistics(test_id: str, scope_info: dict = None, nivel_granularidade: str = None) -> Dict[str, Any]:
        """
        Obtém estatísticas detalhadas por disciplina de uma avaliação
        CORRIGIDO: Agora segue o fluxo correto: evaluation_results → test → subjects_info → education_stage
        
        Args:
            test_id: ID do teste
            
        Returns:
            Dicionário com estatísticas detalhadas por disciplina
        """
        try:
            from app.models.test import Test
            from app.models.question import Question
            from app.models.subject import Subject
            from app.models.testQuestion import TestQuestion
            from app.models.evaluationResult import EvaluationResult
            from app.models.educationStage import EducationStage
            from app.services.evaluation_calculator import EvaluationCalculator
            
            # 1. Buscar o teste
            test = Test.query.get(test_id)
            if not test:
                return {"error": "Teste não encontrado"}
            
            # 2. Verificar se há subjects_info (OBRIGATÓRIO - sem fallback)
            if not test.subjects_info:
                return {"error": "Campo subjects_info é obrigatório e não foi preenchido"}
            
            # 3. Buscar o nome do curso usando o course ID
            course_name = "Anos Iniciais"  # Padrão
            if test.course:
                education_stage = EducationStage.query.get(test.course)
                if education_stage:
                    course_name = education_stage.name
                else:
                    return {"error": f"Course ID {test.course} não encontrado na education_stage"}
            
            # 4. Processar subjects_info (pode ser lista de IDs ou lista de objetos)
            subject_ids = []
            if isinstance(test.subjects_info, list):
                for subject_info in test.subjects_info:
                    if isinstance(subject_info, dict):
                        # Se é objeto com 'id'
                        if 'id' in subject_info:
                            subject_ids.append(subject_info['id'])
                    elif isinstance(subject_info, str):
                        # Se é string (ID direto)
                        subject_ids.append(subject_info)
            else:
                return {"error": "subjects_info deve ser uma lista"}
            
            if not subject_ids:
                return {"error": "Nenhuma disciplina encontrada em subjects_info"}
            
            # 5. Buscar informações das disciplinas
            subjects = Subject.query.filter(Subject.id.in_(subject_ids)).all()
            if not subjects:
                return {"error": "Disciplinas não encontradas na tabela Subject"}
            
            # 6. Buscar questões do teste agrupadas por disciplina
            test_question_ids = [tq.question_id for tq in TestQuestion.query.filter_by(test_id=test_id).order_by(TestQuestion.order).all()]
            questions = Question.query.filter(Question.id.in_(test_question_ids)).all() if test_question_ids else []
            
            if not questions:
                return {"error": "Nenhuma questão encontrada para este teste"}
            
            # 7. Agrupar questões por disciplina usando subjects_info
            questions_by_subject = {}
            for question in questions:
                if question.subject_id and str(question.subject_id) in subject_ids:
                    if question.subject_id not in questions_by_subject:
                        questions_by_subject[question.subject_id] = []
                    questions_by_subject[question.subject_id].append(question)
            
            # 8. Buscar resultados dos alunos (com filtros de granularidade se especificados)
            enrolled_students = 0
            if scope_info and nivel_granularidade:
                from app.models.classTest import ClassTest
                from app.routes.evaluation_results_routes import _determinar_escopo_calculo, _buscar_alunos_por_escopo
                from app.services.evaluation_result_snapshot import (
                    merge_participant_student_ids,
                    query_evaluation_results_for_stats,
                )

                escopo_calculo = _determinar_escopo_calculo(scope_info, nivel_granularidade)
                alunos_escopo = _buscar_alunos_por_escopo(escopo_calculo)
                from app.services.application_cycle_service import report_class_tests

                class_tests_ct = report_class_tests(test_id)
                class_ids_ct = [ct.class_id for ct in class_tests_ct]
                base_ids = [aluno.id for aluno in alunos_escopo] if alunos_escopo else []
                merged = merge_participant_student_ids(
                    [test_id], escopo_calculo, class_ids_ct, set(base_ids)
                )
                from app.services.adap_resultado_pareado import (
                    adap_students_level_12,
                    apply_pareamento_to_universe,
                    scope_wants_adap_pareamento,
                )

                if scope_wants_adap_pareamento(scope_info):
                    merged = set(merged or set()) | set(
                        adap_students_level_12(alunos_escopo).keys()
                    )
                alunos_escopo = Student.query.filter(Student.id.in_(merged)).all() if merged else []
                results = query_evaluation_results_for_stats(
                    [test_id], escopo_calculo, class_ids_ct, base_ids
                ).all()
                alunos_filtro = scope_info.get("alunos") if isinstance(scope_info, dict) else None
                from app.services.alunos_resultado_filtro import aplicar_universo_alunos

                alunos_escopo, results = aplicar_universo_alunos(
                    alunos_escopo, alunos_filtro or "todos", results
                )
                if scope_wants_adap_pareamento(scope_info):
                    alunos_escopo, results, _adap = apply_pareamento_to_universe(
                        str(test_id), alunos_escopo, results
                    )
                enrolled_students = len(alunos_escopo)
            else:
                # Sem filtros de granularidade, buscar todos os resultados
                from app.models.classTest import ClassTest

                from app.services.application_cycle_service import (
                    cycle_filter_from_request,
                    report_class_tests,
                )

                results = cycle_filter_from_request(
                    EvaluationResult.query.filter_by(test_id=test_id),
                    EvaluationResult,
                    [str(test_id)],
                ).all()
                class_ids = [
                    ct.class_id
                    for ct in report_class_tests(test_id)
                    if ct.class_id
                ]
                if class_ids:
                    enrolled_students = (
                        Student.query.filter(Student.class_id.in_(class_ids)).count()
                    )

            subject_statistics = {}
            
            # 9. Para cada disciplina em subjects_info, calcular estatísticas
            for subject in subjects:
                subject_id = subject.id
                subject_name = subject.name
                
                if subject_id not in questions_by_subject:
                    continue
                
                subject_questions = questions_by_subject[subject_id]
                total_questions_subject = len(subject_questions)
                
                # Filtrar questões desta disciplina que têm correct_answer
                questions_with_answer = [q for q in subject_questions if q.correct_answer]
                
                if not questions_with_answer:
                    continue
                
                # Buscar estatísticas dos alunos para esta disciplina (USAR DADOS SALVOS DO JSON)
                subject_results = []
                for result in results:
                    # Buscar resultado pré-calculado por disciplina do campo JSON
                    if result.subject_results and str(subject_id) in result.subject_results:
                        # Usar dados pré-calculados do JSON (FONTE DA VERDADE)
                        subject_data = result.subject_results[str(subject_id)]
                        subject_results.append({
                            'student_id': result.student_id,
                            'correct_answers': subject_data.get('correct_answers', 0),
                            'total_questions': subject_data.get('total_questions', 0),
                            'proficiency': subject_data.get('proficiency', 0.0),
                            'grade': subject_data.get('grade', 0.0),
                            'classification': subject_data.get('classification', 'Abaixo do Básico'),
                            'score_percentage': subject_data.get('score_percentage', 0.0),
                            'school_id_snapshot': result.school_id_snapshot,
                            'class_id_snapshot': result.class_id_snapshot,
                            'grade_id_snapshot': result.grade_id_snapshot,
                        })
                    elif getattr(result, "_adap_source_test_id", None):
                        # Resultado válido veio da prova ADAP: usar nota já gravada, sem recalcular.
                        subject_results.append({
                            'student_id': result.student_id,
                            'correct_answers': int(getattr(result, "correct_answers", 0) or 0),
                            'total_questions': int(getattr(result, "total_questions", 0) or 0),
                            'proficiency': float(getattr(result, "proficiency", 0) or 0),
                            'grade': float(getattr(result, "grade", 0) or 0),
                            'classification': getattr(result, "classification", None) or "Abaixo do Básico",
                            'score_percentage': float(getattr(result, "score_percentage", 0) or 0),
                            'school_id_snapshot': getattr(result, "school_id_snapshot", None),
                            'class_id_snapshot': getattr(result, "class_id_snapshot", None),
                            'grade_id_snapshot': getattr(result, "grade_id_snapshot", None),
                        })
                    else:
                        # Fallback: calcular se não houver dados salvos (não deveria acontecer)
                        logging.warning(f"Resultado por disciplina não encontrado no JSON para aluno {result.student_id}, disciplina {subject_id}. Recalculando...")
                        
                        from app.models.studentAnswer import StudentAnswer
                        subject_question_ids = [q.id for q in questions_with_answer]
                        student_answers = StudentAnswer.query.filter(
                            StudentAnswer.test_id == test_id,
                            StudentAnswer.student_id == result.student_id,
                            StudentAnswer.question_id.in_(subject_question_ids)
                        ).all()
                        
                        total_respondidas = len(student_answers)
                        
                        if total_respondidas == 0:
                            continue
                        
                        correct_answers_subject = 0
                        for answer in student_answers:
                            question = next((q for q in questions_with_answer if q.id == answer.question_id), None)
                            if question:
                                if EvaluationResultService.is_multiple_choice_question(question.question_type):
                                    is_correct = EvaluationResultService.check_multiple_choice_answer(answer.answer, question.correct_answer, question.alternatives)
                                    if is_correct:
                                        correct_answers_subject += 1
                                elif question.correct_answer:
                                    if str(answer.answer).strip().lower() == str(question.correct_answer).strip().lower():
                                        correct_answers_subject += 1
                        
                        evaluation_result = EvaluationCalculator.calculate_complete_evaluation(
                            correct_answers=correct_answers_subject,
                            total_questions=total_respondidas,
                            course_name=course_name,
                            subject_name=subject_name
                        )
                        
                        subject_results.append({
                            'student_id': result.student_id,
                            'correct_answers': correct_answers_subject,
                            'total_questions': total_respondidas,
                            'school_id_snapshot': result.school_id_snapshot,
                            'class_id_snapshot': result.class_id_snapshot,
                            'grade_id_snapshot': result.grade_id_snapshot,
                            'proficiency': evaluation_result['proficiency'],
                            'grade': evaluation_result['grade'],
                            'classification': evaluation_result['classification'],
                            'score_percentage': round_to_two_decimals((correct_answers_subject / total_respondidas) * 100) if total_respondidas > 0 else 0
                        })
                
                if subject_results:
                    # Médias por disciplina: mesmo peso por escola (média das médias escolares)
                    total_students = len(subject_results)
                    avg_grade, avg_proficiency, avg_score_percentage = (
                        mean_grade_and_proficiency_equal_weight_by_school_from_subject_rows(
                            subject_results,
                            student_id_key="student_id",
                            course_name=course_name,
                            subject_name=subject_name,
                        )
                    )
                    avg_proficiency = round_to_two_decimals(avg_proficiency)
                    avg_grade = round_to_two_decimals(avg_grade)
                    avg_score_percentage = round_to_two_decimals(avg_score_percentage)
                    
                    # Distribuição de classificação
                    classification_distribution = {
                        'abaixo_do_basico': 0,
                        'basico': 0,
                        'adequado': 0,
                        'avancado': 0
                    }
                    
                    for sr in subject_results:
                        classification = sr['classification'].lower()
                        # CORREÇÃO: Verificar 'abaixo' primeiro para evitar classificar 'Básico' como 'Abaixo do Básico'
                        if 'abaixo' in classification:
                            classification_distribution['abaixo_do_basico'] += 1
                        elif 'básico' in classification or 'basico' in classification:
                            classification_distribution['basico'] += 1
                        elif 'adequado' in classification:
                            classification_distribution['adequado'] += 1
                        elif 'avançado' in classification or 'avancado' in classification:
                            classification_distribution['avancado'] += 1
                    
                    subject_statistics[subject_name] = {
                        'subject_id': str(subject_id),
                        'subject_name': subject_name,
                        'total_questions': total_questions_subject,
                        'questions_with_answer': len(questions_with_answer),
                        'total_students': total_students,
                        'average_proficiency': avg_proficiency,  # Já arredondado para 2 casas decimais
                        'average_grade': avg_grade,  # Já arredondado para 2 casas decimais
                        'average_score_percentage': avg_score_percentage,  # Já arredondado para 2 casas decimais
                        'classification_distribution': classification_distribution,
                        'student_results': subject_results
                    }
            
            return {
                'test_id': test_id,
                'test_title': test.title,
                'course_name': course_name,
                'subjects_count': len(subject_statistics),
                'enrolled_students': enrolled_students,
                'subjects': subject_statistics
            }
            
        except Exception as e:
            logging.error(f"Erro ao obter estatísticas detalhadas por disciplina para teste {test_id}: {str(e)}", exc_info=True)
            return {"error": f"Erro ao calcular estatísticas: {str(e)}"}
    
    @staticmethod
    def get_student_result(test_id: str, student_id: str) -> Optional[Dict[str, Any]]:
        """
        Busca resultado de um aluno específico
        
        Args:
            test_id: ID do teste
            student_id: ID do aluno
            
        Returns:
            Dicionário com resultado do aluno ou None se não encontrado
        """
        try:
            from app.services.application_cycle_service import find_evaluation_result, resolve_report_application_ids

            application_ids = resolve_report_application_ids([test_id])
            application_id = application_ids[0] if application_ids else None
            result = find_evaluation_result(student_id, test_id, application_id)
            
            if not result:
                return None
            
            return result.to_dict()
            
        except Exception as e:
            logging.error(f"Erro ao buscar resultado do aluno {student_id} no teste {test_id}: {str(e)}", exc_info=True)
            return None
    
    @staticmethod
    def get_all_student_results(test_id: str) -> list:
        """
        Busca resultados de todos os alunos de uma avaliação
        
        Args:
            test_id: ID do teste
            
        Returns:
            Lista com resultados de todos os alunos
        """
        try:
            from app.services.application_cycle_service import cycle_filter_from_request

            results = cycle_filter_from_request(
                EvaluationResult.query.filter_by(test_id=test_id),
                EvaluationResult,
                [str(test_id)],
            ).all()
            return [result.to_dict() for result in results]
            
        except Exception as e:
            logging.error(f"Erro ao buscar resultados dos alunos do teste {test_id}: {str(e)}", exc_info=True)
            return [] 