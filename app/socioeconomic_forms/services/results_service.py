# -*- coding: utf-8 -*-
"""
Serviço para cálculo de resultados de formulários socioeconômicos.
Contém a lógica de negócio para gerar relatórios de índices e perfis.
"""

from app import db
from app.socioeconomic_forms.models import Form, FormResponse, FormQuestion, FormRecipient
from app.models import User, Student, School, Grade, Class, City
from app.socioeconomic_forms.services.unique_response_scope import (
    answer_equals,
    extract_index_answer,
    form_has_answer_key,
    matches_index_rule,
    normalize_option_text,
)
from sqlalchemy.exc import SQLAlchemyError
from collections import defaultdict
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

# Mapeamento SAEB 2025 (templates aluno-jovem e aluno-velho — mesmos IDs).
# Legado (formsData.ts antigo) só entra se o FORMULÁRIO/TEMPLATE não tiver a chave SAEB.
INDEX_QUESTION_MAP = {
    'aluno-jovem': {
        'historicoReprovacao': {'key': 'q18', 'legacy_keys': ('q19',), 'positive_if_not': 'Não'},
        'semAcessoInternet': {'key': 'q14b', 'legacy_keys': ('q13b',), 'equals': 'Não'},
        'baixoEngajamentoFamiliar': {'key': 'q11b', 'legacy_keys': ('q10',), 'equals': 'Nunca'},
    },
    'aluno-velho': {
        'historicoReprovacao': {'key': 'q18', 'legacy_keys': ('q19',), 'positive_if_not': 'Não'},
        'semAcessoInternet': {'key': 'q14b', 'legacy_keys': ('q13b',), 'equals': 'Não'},
        'baixoEngajamentoFamiliar': {'key': 'q11b', 'legacy_keys': ('q10',), 'equals': 'Nunca'},
    },
}


class ResultsService:
    """Serviço para cálculo de resultados de formulários socioeconômicos"""

    @staticmethod
    def form_display_title(form):
        """Título exibido na UI: custom_title se houver, senão title."""
        custom = (getattr(form, 'custom_title', None) or '').strip()
        return custom or (form.title if form else '')

    @staticmethod
    def _index_map_for_form_type(form_type):
        return INDEX_QUESTION_MAP.get(form_type) or INDEX_QUESTION_MAP['aluno-jovem']

    @staticmethod
    def collect_form_answer_keys(form):
        """IDs de pergunta/subpergunta presentes no formulário (template aplicado)."""
        keys = set()
        for question in (getattr(form, 'questions', None) or []):
            qid = getattr(question, 'question_id', None)
            if qid:
                keys.add(str(qid))
            for sub in (getattr(question, 'sub_questions', None) or []):
                if isinstance(sub, dict) and sub.get('id'):
                    keys.add(str(sub['id']))
        return keys

    @staticmethod
    def build_form_answer_keys_by_id(forms):
        """Mapa form_id -> set de answer keys do template."""
        out = {}
        for form in forms or []:
            out[str(form.id)] = ResultsService.collect_form_answer_keys(form)
        return out

    @staticmethod
    def _extract_index_answer(responses_data, mapping, use_legacy=False):
        """Delegado puro: fallback legado só por formulário/template (use_legacy)."""
        return extract_index_answer(responses_data, mapping, use_legacy=use_legacy)

    @staticmethod
    def _matches_index_rule(answer, mapping):
        return matches_index_rule(answer, mapping)
    

    @staticmethod
    def calculate_general_indices(form_id, filters=None, page=1, limit=20):
        """
        Calcula os 4 índices gerais com porcentagens.
        
        Args:
            form_id: ID do formulário
            filters: Filtros hierárquicos {state, municipio, escola, serie, turma}
            page: Página para paginação dos alunos
            limit: Limite de alunos por página
            
        Returns:
            dict: Relatório com os 4 índices
        """
        try:
            form = Form.query.get(form_id)
            if not form:
                raise ValueError("Formulário não encontrado")
            
            # Buscar todas as respostas completas com JOINs
            query = ResultsService._build_base_query(form_id, filters)
            results = query.all()
            
            total_respostas = len(results)
            
            if total_respostas == 0:
                return ResultsService._empty_indices_response(form, filters)
            
            indices = ResultsService.build_indices_from_results(
                results,
                page=page,
                limit=limit,
                form_type=form.form_type,
                form_answer_keys_by_id=ResultsService.build_form_answer_keys_by_id([form]),
            )
            
            # Preparar resposta
            return {
                'formId': form.id,
                'formTitle': ResultsService.form_display_title(form),
                'totalRespostas': total_respostas,
                'totalAlunos': total_respostas,
                'filtros': ResultsService._format_filters_info(filters, results),
                'indices': indices,
                'geradoEm': datetime.utcnow().isoformat()
            }
            
        except SQLAlchemyError as e:
            logger.error(f"Erro ao calcular índices: {str(e)}")
            raise

    @staticmethod
    def build_indices_from_results(
        results,
        page=1,
        limit=20,
        form_type='aluno-jovem',
        form_answer_keys_by_id=None,
    ):
        """Calcula os 4 índices a partir de linhas já materializadas (uso agregado)."""
        return {
            'distorcaoIdadeSerie': ResultsService._calculate_distorcao_idade_serie(results, page, limit),
            'historicoReprovacao': ResultsService._calculate_historico_reprovacao(
                results,
                page,
                limit,
                form_type=form_type,
                form_answer_keys_by_id=form_answer_keys_by_id,
            ),
            'semAcessoInternet': ResultsService._calculate_sem_acesso_internet(
                results,
                page,
                limit,
                form_type=form_type,
                form_answer_keys_by_id=form_answer_keys_by_id,
            ),
            'baixoEngajamentoFamiliar': ResultsService._calculate_baixo_engajamento(
                results,
                page,
                limit,
                form_type=form_type,
                form_answer_keys_by_id=form_answer_keys_by_id,
            ),
        }
    
    @staticmethod
    def calculate_profiles_report(form_id, filters=None):
        """
        Calcula os 4 perfis com contagens (não porcentagens).
        
        Args:
            form_id: ID do formulário
            filters: Filtros hierárquicos
            
        Returns:
            dict: Relatório com os 4 perfis
        """
        try:
            form = Form.query.get(form_id)
            if not form:
                raise ValueError("Formulário não encontrado")
            
            # Buscar todas as respostas completas
            query = ResultsService._build_base_query(form_id, filters)
            results = query.all()
            
            total_respostas = len(results)
            
            if total_respostas == 0:
                return ResultsService._empty_profiles_response(form, filters)
            
            # Detectar education_stage predominante para determinar questões do perfil 4
            education_stages = [r.Grade.education_stage_id for r in results if r.Grade]
            perfil_ambiente_questoes = ResultsService._determine_ambiente_escolar_questions(education_stages)
            
            # Definir mapeamento de perfis
            profile_mapping = {
                'perfilDemografico': {
                    'questoes': ['q1', 'q2', 'q3', 'q4', 'q5'],
                    'nome': 'Perfil Demográfico do Estudante'
                },
                'contextoFamiliar': {
                    'questoes': ['q6', 'q7', 'q8', 'q9', 'q10', 'q11', 'q12', 'q13', 'q14'],
                    'nome': 'Contexto Familiar e Socioeconômico'
                },
                'trajetoriaEscolar': {
                    'questoes': ['q15', 'q16', 'q17', 'q18', 'q19', 'q20', 'q26'],
                    'nome': 'Trajetória e Contexto Escolar'
                },
                'ambienteEscolar': {
                    'questoes': perfil_ambiente_questoes,
                    'nome': 'Percepções sobre o Ambiente Escolar'
                }
            }
            
            # Calcular perfis
            perfis = {}
            for perfil_key, perfil_config in profile_mapping.items():
                perfis[perfil_key] = ResultsService._calculate_profile(
                    form,
                    perfil_config,
                    results
                )
            
            return {
                'formId': form.id,
                'formTitle': ResultsService.form_display_title(form),
                'totalRespostas': total_respostas,
                'totalAlunos': total_respostas,
                'filtros': ResultsService._format_filters_info(filters, results),
                'perfis': perfis,
                'geradoEm': datetime.utcnow().isoformat()
            }
            
        except SQLAlchemyError as e:
            logger.error(f"Erro ao calcular perfis: {str(e)}")
            raise
    
    @staticmethod
    def calculate_responses_report(form_id, filters=None, page=1, limit=20):
        """
        Calcula o relatório "Respostas do socioeconômico": por questão,
        quantidade de respostas, porcentagem sobre o total, contagem por opção
        e lista paginada de quem respondeu e o que respondeu (mesmo formato dos índices).
        
        Args:
            form_id: ID do formulário
            filters: Filtros hierárquicos {state, municipio, escola, serie, turma}
            page: Página para paginação das listas de alunos (por questão)
            limit: Limite de alunos por página
            
        Returns:
            dict: Relatório com questões, totais, porcentagens e alunos
        """
        try:
            form = Form.query.get(form_id)
            if not form:
                raise ValueError("Formulário não encontrado")
            
            query = ResultsService._build_base_query(form_id, filters)
            results = query.all()
            total_respostas = len(results)
            
            if total_respostas == 0:
                return ResultsService._empty_responses_response(form, filters)
            
            questoes = []
            for question in form.questions:
                if question.sub_questions:
                    for sub_q in question.sub_questions:
                        sub_id = sub_q.get('id')
                        if not sub_id:
                            continue
                        block = ResultsService._build_question_response_block(
                            results, total_respostas, question, sub_id, page, limit
                        )
                        if block:
                            block['questionId'] = question.question_id
                            block['subQuestionId'] = sub_id
                            block['textoPergunta'] = question.text
                            block['textoSubpergunta'] = sub_q.get('text', '')
                            questoes.append(block)
                else:
                    block = ResultsService._build_question_response_block(
                        results, total_respostas, question, question.question_id, page, limit
                    )
                    if block:
                        block['questionId'] = question.question_id
                        block['textoPergunta'] = question.text
                        questoes.append(block)
            
            return {
                'formId': form.id,
                'formTitle': ResultsService.form_display_title(form),
                'totalRespostas': total_respostas,
                'totalAlunos': total_respostas,
                'filtros': ResultsService._format_filters_info(filters, results),
                'questoes': questoes,
                'geradoEm': datetime.utcnow().isoformat()
            }
            
        except SQLAlchemyError as e:
            logger.error(f"Erro ao calcular relatório de respostas: {str(e)}")
            raise

    @staticmethod
    def list_alunos_for_answer_option(
        form_id, filters=None, answer_key=None, opcao=None, page=1, limit=20
    ):
        """Lista paginada de alunos que responderam `opcao` na chave `answer_key`."""
        form = Form.query.get(form_id)
        if not form:
            raise ValueError("Formulário não encontrado")
        if not answer_key:
            raise ValueError("answerKey é obrigatório")

        results = ResultsService._build_base_query(form_id, filters).all()
        alunos_list = []
        target = normalize_option_text(opcao)
        for response, user, student, school, grade, class_, city in results:
            responses_data = response.responses or {}
            answer = responses_data.get(answer_key)
            if answer is None or answer == '':
                continue
            if target and not answer_equals(answer, opcao):
                continue
            alunos_list.append({
                'response': response,
                'user': user,
                'student': student,
                'school': school,
                'grade': grade,
                'class_': class_,
                'resposta': answer,
            })

        total = len(alunos_list)
        start = (page - 1) * limit
        end = start + limit
        return {
            'formId': form.id,
            'formTitle': ResultsService.form_display_title(form),
            'answerKey': answer_key,
            'opcao': opcao,
            'alunos': {
                'data': [ResultsService._format_aluno_info(a) for a in alunos_list[start:end]],
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': total,
                    'totalPages': (total + limit - 1) // limit if limit > 0 else 0,
                },
            },
        }
    
    @staticmethod
    def _build_question_response_block(results, total_respostas, question, answer_key, page, limit):
        """
        Monta um bloco por questão (ou subpergunta): totalRespostasQuestao,
        porcentagemSobreTotal, contagem por opção, alunos (quem respondeu e o que respondeu).
        """
        contador = defaultdict(int)
        alunos_list = []
        
        for response, user, student, school, grade, class_, city in results:
            responses_data = response.responses or {}
            answer = responses_data.get(answer_key)
            if answer is not None and answer != '':
                contador[str(answer)] += 1
                alunos_list.append({
                    'response': response,
                    'user': user,
                    'student': student,
                    'school': school,
                    'grade': grade,
                    'class_': class_,
                    'resposta': answer
                })
        
        # Garantir que todas as opções configuradas apareçam, mesmo com 0 respostas
        # Para perguntas simples e matriz_selecao, as opções vêm em question.options
        options = getattr(question, 'options', None)
        if isinstance(options, list):
            for opt in options:
                # Suportar tanto lista simples de strings quanto lista de dicts
                if isinstance(opt, dict):
                    opt_key = opt.get('value') or opt.get('id') or opt.get('label') or opt.get('text')
                    if opt_key is None:
                        continue
                else:
                    opt_key = opt
                contador[str(opt_key)] = contador.get(str(opt_key), 0)
        
        total_questao = len(alunos_list)
        porcentagem = (total_questao / total_respostas * 100) if total_respostas > 0 else 0
        
        start = (page - 1) * limit
        end = start + limit
        alunos_paginated = alunos_list[start:end]
        
        return {
            'totalRespostasQuestao': total_questao,
            'porcentagemSobreTotal': round(porcentagem, 2),
            'contagem': dict(contador),
            'alunos': {
                'data': [ResultsService._format_aluno_info(a) for a in alunos_paginated],
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': total_questao,
                    'totalPages': (total_questao + limit - 1) // limit if limit > 0 else 0
                }
            }
        }
    
    @staticmethod
    def _build_base_query(form_id, filters=None):
        """
        Constrói query base com todos os JOINs necessários.
        
        Args:
            form_id: ID do formulário
            filters: Filtros a aplicar
            
        Returns:
            Query: Query configurada
        """
        query = db.session.query(
            FormResponse,
            User,
            Student,
            School,
            Grade,
            Class,
            City
        ).join(
            User, FormResponse.user_id == User.id
        ).join(
            Student, User.id == Student.user_id
        ).join(
            School, Student.school_id == School.id
        ).outerjoin(
            Grade, Student.grade_id == Grade.id
        ).outerjoin(
            Class, Student.class_id == Class.id
        ).join(
            City, School.city_id == City.id
        ).filter(
            FormResponse.form_id == form_id,
            FormResponse.status == 'completed'
        )
        
        # Aplicar filtros (escola/série/turma aceitam UUID único, lista ou CSV)
        if filters:
            from app.socioeconomic_forms.services.filter_utils import apply_id_filter

            if filters.get('state'):
                query = query.filter(City.state == filters['state'])
            
            if filters.get('municipio'):
                query = query.filter(City.id == filters['municipio'])
            
            if filters.get('escola'):
                query = apply_id_filter(query, School.id, filters['escola'])
            
            if filters.get('serie'):
                query = apply_id_filter(query, Student.grade_id, filters['serie'])
            
            if filters.get('turma'):
                query = apply_id_filter(query, Student.class_id, filters['turma'])
        
        return query

    @staticmethod
    def list_recipients_students_in_scope(form_id: str, filters: dict = None):
        """
        Destinatários do formulário (FormRecipient) no escopo territorial,
        como Student (mesmos joins/filtros de _build_base_query).
        """
        from app.socioeconomic_forms.services.filter_utils import apply_id_filter

        query = db.session.query(Student).join(
            User, Student.user_id == User.id
        ).join(
            FormRecipient, FormRecipient.user_id == User.id
        ).join(
            School, Student.school_id == School.id
        ).join(
            City, School.city_id == City.id
        ).filter(FormRecipient.form_id == form_id)
        if filters:
            if filters.get('state'):
                query = query.filter(City.state == filters['state'])
            if filters.get('municipio'):
                query = query.filter(City.id == filters['municipio'])
            if filters.get('escola'):
                query = apply_id_filter(query, School.id, filters['escola'])
            if filters.get('serie'):
                query = apply_id_filter(query, Student.grade_id, filters['serie'])
            if filters.get('turma'):
                query = apply_id_filter(query, Student.class_id, filters['turma'])
        return query.distinct().all()

    @staticmethod
    def count_recipients_in_scope(form_id: str, filters: dict = None, alunos=None) -> int:
        """
        Conta destinatários do formulário no escopo territorial.

        ``alunos`` (todos|regular|regular_adap|adap): mesmo recorte de Resultados.
        Se omitido, conta todos os recipients do escopo (legado).
        """
        students = ResultsService.list_recipients_students_in_scope(form_id, filters)
        if alunos is None:
            return len(students)
        from app.services.alunos_resultado_filtro import (
            filtrar_alunos_resultado,
            parse_alunos_filtro,
        )
        return len(list(filtrar_alunos_resultado(students, parse_alunos_filtro(alunos))))
    
    @staticmethod
    def _calculate_distorcao_idade_serie(results, page, limit):
        """Calcula índice de distorção idade-série a partir de q1 (série) + q2 (idade)."""
        from app.socioeconomic_forms.services.pneerq_service import (
            _distorcao_threshold_from_template,
            _normalize_str,
            _parse_age,
        )

        alunos_distorcao = []

        for response, user, student, school, grade, class_, city in results:
            responses_data = response.responses or {}
            age = _parse_age(_normalize_str(responses_data.get('q2')))
            q1 = _normalize_str(responses_data.get('q1'))
            threshold = _distorcao_threshold_from_template(q1) if age is not None else None

            if age is not None and threshold is not None and age >= threshold:
                alunos_distorcao.append({
                    'response': response,
                    'user': user,
                    'student': student,
                    'school': school,
                    'grade': grade,
                    'class_': class_,
                    'resposta': responses_data.get('q2')
                })

        total = len(alunos_distorcao)
        porcentagem = (total / len(results) * 100) if len(results) > 0 else 0

        # Paginar alunos
        start = (page - 1) * limit
        end = start + limit
        alunos_paginated = alunos_distorcao[start:end]

        return {
            'total': total,
            'porcentagem': round(porcentagem, 2),
            'alunos': {
                'data': [ResultsService._format_aluno_info(a) for a in alunos_paginated],
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': total,
                    'totalPages': (total + limit - 1) // limit if limit > 0 else 0
                }
            }
        }
    
    @staticmethod
    def _calculate_index_by_mapping(
        results,
        page,
        limit,
        form_type,
        index_key,
        form_answer_keys_by_id=None,
    ):
        """
        Calcula um índice SAEB 2025.
        Denominador: todos os alunos/respostas do escopo (len(results)), igual nos 3 cards.
        Numerador: só quem tem resposta não vazia na chave aplicável e casa com a regra.
        Fallback legado: apenas se o formulário NÃO tiver a chave primária no template.
        """
        mapping = ResultsService._index_map_for_form_type(form_type)[index_key]
        primary_key = mapping['key']
        keys_by_form = form_answer_keys_by_id or {}
        # Sem mapa de perguntas: assume template SAEB (sem fallback por resposta vazia).
        default_use_legacy = False
        alunos = []
        for response, user, student, school, grade, class_, city in results:
            responses_data = response.responses or {}
            form_id = str(getattr(response, 'form_id', '') or '')
            if form_id and form_id in keys_by_form:
                use_legacy = not form_has_answer_key(keys_by_form[form_id], primary_key)
            elif keys_by_form:
                # Form sem catálogo explícito no mapa agregado: sem legacy.
                use_legacy = False
            else:
                use_legacy = default_use_legacy
            answer = ResultsService._extract_index_answer(
                responses_data, mapping, use_legacy=use_legacy
            )
            if ResultsService._matches_index_rule(answer, mapping):
                alunos.append({
                    'response': response,
                    'user': user,
                    'student': student,
                    'school': school,
                    'grade': grade,
                    'class_': class_,
                    'resposta': answer,
                })

        total = len(alunos)
        porcentagem = (total / len(results) * 100) if len(results) > 0 else 0
        start = (page - 1) * limit
        end = start + limit
        return {
            'total': total,
            'porcentagem': round(porcentagem, 2),
            'answerKey': mapping.get('key'),
            'alunos': {
                'data': [ResultsService._format_aluno_info(a) for a in alunos[start:end]],
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': total,
                    'totalPages': (total + limit - 1) // limit if limit > 0 else 0
                }
            }
        }

    @staticmethod
    def _calculate_historico_reprovacao(
        results, page, limit, form_type='aluno-jovem', form_answer_keys_by_id=None
    ):
        """Histórico de reprovação: q18 != 'Não' (templates SAEB 2025)."""
        return ResultsService._calculate_index_by_mapping(
            results,
            page,
            limit,
            form_type,
            'historicoReprovacao',
            form_answer_keys_by_id=form_answer_keys_by_id,
        )
    
    @staticmethod
    def _calculate_sem_acesso_internet(
        results, page, limit, form_type='aluno-jovem', form_answer_keys_by_id=None
    ):
        """Sem acesso à internet: q14b == 'Não' (Rede Wi-Fi)."""
        return ResultsService._calculate_index_by_mapping(
            results,
            page,
            limit,
            form_type,
            'semAcessoInternet',
            form_answer_keys_by_id=form_answer_keys_by_id,
        )
    
    @staticmethod
    def _calculate_baixo_engajamento(
        results, page, limit, form_type='aluno-jovem', form_answer_keys_by_id=None
    ):
        """Baixo engajamento familiar: q11b == 'Nunca' (conversar sobre a escola)."""
        return ResultsService._calculate_index_by_mapping(
            results,
            page,
            limit,
            form_type,
            'baixoEngajamentoFamiliar',
            form_answer_keys_by_id=form_answer_keys_by_id,
        )
    
    @staticmethod
    def _format_aluno_info(aluno_data):
        """Formata informações do aluno para resposta"""
        return {
            'alunoId': aluno_data['student'].id,
            'alunoNome': aluno_data['user'].name,
            'userId': aluno_data['user'].id,
            'dataNascimento': aluno_data['student'].birth_date.isoformat() if aluno_data['student'].birth_date else None,
            'escolaId': aluno_data['school'].id,
            'escolaNome': aluno_data['school'].name,
            'gradeId': str(aluno_data['grade'].id) if aluno_data['grade'] else None,
            'gradeName': aluno_data['grade'].name if aluno_data['grade'] else None,
            'classId': str(aluno_data['class_'].id) if aluno_data['class_'] else None,
            'className': aluno_data['class_'].name if aluno_data['class_'] else None,
            'resposta': aluno_data['resposta']
        }
    
    @staticmethod
    def _calculate_profile(form, perfil_config, results):
        """Calcula dados de um perfil específico"""
        perfil_data = {
            'nome': perfil_config['nome'],
            'questoes': perfil_config['questoes'],
            'dados': {}
        }
        
        # Para cada questão do perfil
        for question_id in perfil_config['questoes']:
            # Buscar a questão no formulário
            question = next((q for q in form.questions if q.question_id == question_id), None)
            if not question:
                continue
            
            question_data = {
                'textoPergunta': question.text,
                'tipo': question.type
            }
            
            # Se tem subperguntas
            if question.sub_questions:
                question_data['subperguntas'] = {}
                for sub_q in question.sub_questions:
                    sub_id = sub_q.get('id')
                    if not sub_id:
                        continue
                    
                    # Contar respostas para esta subpergunta
                    contador = defaultdict(int)
                    for response, user, student, school, grade, class_, city in results:
                        responses_data = response.responses or {}
                        answer = responses_data.get(sub_id)
                        if answer is not None and answer != '':
                            contador[str(answer)] += 1
                    
                    question_data['subperguntas'][sub_id] = {
                        'texto': sub_q.get('text', ''),
                        'contagem': dict(contador)
                    }
                
                question_data['totalRespostas'] = len(results)
            else:
                # Questão simples - contar respostas
                contador = defaultdict(int)
                for response, user, student, school, grade, class_, city in results:
                    responses_data = response.responses or {}
                    answer = responses_data.get(question_id)
                    if answer is not None and answer != '':
                        contador[str(answer)] += 1
                
                question_data['contagem'] = dict(contador)
                question_data['totalRespostas'] = len(results)
            
            perfil_data['dados'][question_id] = question_data
        
        return perfil_data
    
    @staticmethod
    def _determine_ambiente_escolar_questions(education_stages):
        """
        Questões do perfil Ambiente Escolar.
        Inclui IDs do SAEB 2025 (q21–q25) e do template legado (q22–q24);
        IDs ausentes no formulário são ignorados em _calculate_profile.
        """
        return ['q21', 'q22', 'q23', 'q24', 'q25']
    
    @staticmethod
    def _format_filters_info(filters, results):
        """Formata informações dos filtros aplicados"""
        if not filters or not results:
            return {}
        
        # Pegar primeiro resultado para obter nomes
        first_result = results[0]
        _, _, _, school, grade, class_, city = first_result
        
        filter_info = {}
        
        if filters.get('state'):
            filter_info['estado'] = filters['state']
        
        if filters.get('municipio'):
            filter_info['municipio'] = filters['municipio']
            filter_info['municipioNome'] = city.name if city else None
        
        if filters.get('escola'):
            from app.socioeconomic_forms.services.filter_utils import normalize_id_list

            escola_ids = normalize_id_list(filters['escola'])
            filter_info['escola'] = escola_ids if len(escola_ids) != 1 else (escola_ids[0] if escola_ids else None)
            filter_info['escolaNome'] = school.name if school else None
        
        if filters.get('serie'):
            from app.socioeconomic_forms.services.filter_utils import normalize_id_list

            serie_ids = normalize_id_list(filters['serie'])
            filter_info['serie'] = serie_ids if len(serie_ids) != 1 else (serie_ids[0] if serie_ids else None)
            if len(serie_ids) == 1:
                filter_info['serieName'] = grade.name if grade else None
            elif serie_ids:
                grades = Grade.query.filter(Grade.id.in_(serie_ids)).all()
                by_id = {str(g.id): g.name for g in grades}
                nomes = [by_id.get(sid) for sid in serie_ids]
                filter_info['serieNomes'] = nomes
                filter_info['serieName'] = ', '.join([n for n in nomes if n]) or None
        
        if filters.get('turma'):
            from app.socioeconomic_forms.services.filter_utils import normalize_id_list

            turma_ids = normalize_id_list(filters['turma'])
            filter_info['turma'] = turma_ids if len(turma_ids) != 1 else (turma_ids[0] if turma_ids else None)
            if len(turma_ids) == 1:
                filter_info['turmaName'] = class_.name if class_ else None
            elif turma_ids:
                turmas = Class.query.filter(Class.id.in_(turma_ids)).all()
                by_id = {str(t.id): t.name for t in turmas}
                nomes = [by_id.get(tid) for tid in turma_ids]
                filter_info['turmaNomes'] = nomes
                filter_info['turmaName'] = ', '.join([n for n in nomes if n]) or None
        
        return filter_info
    
    @staticmethod
    def _empty_indices_response(form, filters):
        """Resposta vazia para índices quando não há dados"""
        return {
            'formId': form.id,
            'formTitle': form.title,
            'totalRespostas': 0,
            'filtros': filters or {},
            'indices': {
                'distorcaoIdadeSerie': {'total': 0, 'porcentagem': 0, 'alunos': {'data': [], 'pagination': {'page': 1, 'limit': 20, 'total': 0, 'totalPages': 0}}},
                'historicoReprovacao': {'total': 0, 'porcentagem': 0, 'alunos': {'data': [], 'pagination': {'page': 1, 'limit': 20, 'total': 0, 'totalPages': 0}}},
                'semAcessoInternet': {'total': 0, 'porcentagem': 0, 'alunos': {'data': [], 'pagination': {'page': 1, 'limit': 20, 'total': 0, 'totalPages': 0}}},
                'baixoEngajamentoFamiliar': {'total': 0, 'porcentagem': 0, 'alunos': {'data': [], 'pagination': {'page': 1, 'limit': 20, 'total': 0, 'totalPages': 0}}}
            },
            'geradoEm': datetime.utcnow().isoformat()
        }
    
    @staticmethod
    def _empty_profiles_response(form, filters):
        """Resposta vazia para perfis quando não há dados"""
        return {
            'formId': form.id,
            'formTitle': form.title,
            'totalRespostas': 0,
            'filtros': filters or {},
            'perfis': {},
            'geradoEm': datetime.utcnow().isoformat()
        }
    
    @staticmethod
    def _empty_responses_response(form, filters):
        """Resposta vazia para relatório de respostas quando não há dados"""
        return {
            'formId': form.id,
            'formTitle': form.title,
            'totalRespostas': 0,
            'filtros': filters or {},
            'questoes': [],
            'geradoEm': datetime.utcnow().isoformat()
        }
