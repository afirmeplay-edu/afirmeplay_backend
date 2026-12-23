# -*- coding: utf-8 -*-
"""
Serviço para agregação de resultados de múltiplos formulários socioeconômicos.
Consolida dados de TODOS os formulários aplicados em um escopo específico.
"""

from app.socioeconomic_forms.models import Form
from app.socioeconomic_forms.services.results_service import ResultsService
from app.socioeconomic_forms.services.results_cache_service import ResultsCacheService
from app.socioeconomic_forms.services.unique_response_scope import (
    answer_equals,
    collect_scope_rows,
    normalize_option_text,
)
from app.models import School, Grade, Class, City
from sqlalchemy.exc import SQLAlchemyError
from collections import defaultdict
import logging
from datetime import datetime

logger = logging.getLogger(__name__)


class AggregatedResultsService:
    """Serviço para agregação de resultados de múltiplos formulários"""

    @staticmethod
    def _forms_summary(forms, per_form_counts):
        summary = []
        for form in forms:
            summary.append({
                'formId': form.id,
                'formTitle': ResultsService.form_display_title(form),
                'formType': form.form_type,
                'totalRespostas': per_form_counts.get(str(form.id), 0),
                'createdAt': form.created_at.isoformat() if form.created_at else None,
            })
        return summary

    @staticmethod
    def get_aggregated_indices(filters, page=1, limit=20):
        """Índices com aluno único; totalAlunos vs totalRespostasBrutas."""
        try:
            forms = AggregatedResultsService._find_forms_for_scope(filters)
            if not forms:
                return AggregatedResultsService._empty_aggregated_response(filters, 'indices')

            logger.info("[AGGREGATED] Encontrados %d formulários para o escopo: %s", len(forms), filters)
            scope = collect_scope_rows(forms, filters)
            unique_rows = scope['rows_unique']
            forms_summary = AggregatedResultsService._forms_summary(forms, scope['per_form_counts'])

            if not unique_rows:
                empty = AggregatedResultsService._empty_aggregated_response(filters, 'indices')
                empty['formularios'] = forms_summary
                empty['totalFormularios'] = len(forms)
                empty['totalRespostasBrutas'] = scope['total_respostas']
                return empty

            form_type = forms[0].form_type or 'aluno-jovem'
            indices = ResultsService.build_indices_from_results(
                unique_rows,
                page=page,
                limit=limit,
                form_type=form_type,
                form_answer_keys_by_id=ResultsService.build_form_answer_keys_by_id(forms),
            )
            return {
                'escopo': AggregatedResultsService._format_scope_info(filters),
                'formularios': forms_summary,
                'totalFormularios': len(forms),
                'totalRespostas': scope['total_alunos'],
                'totalAlunos': scope['total_alunos'],
                'totalRespostasBrutas': scope['total_respostas'],
                'indicesConsolidados': indices,
                'geradoEm': datetime.utcnow().isoformat(),
            }
        except SQLAlchemyError as e:
            logger.error("Erro ao obter índices agregados: %s", str(e))
            raise

    @staticmethod
    def get_aggregated_profiles(filters):
        """Perfis com aluno único (resposta completed mais recente)."""
        try:
            forms = AggregatedResultsService._find_forms_for_scope(filters)
            if not forms:
                return AggregatedResultsService._empty_aggregated_response(filters, 'profiles')

            logger.info("[AGGREGATED] Encontrados %d formulários para o escopo: %s", len(forms), filters)
            scope = collect_scope_rows(forms, filters)
            unique_rows = scope['rows_unique']
            forms_summary = AggregatedResultsService._forms_summary(forms, scope['per_form_counts'])

            if not unique_rows:
                empty = AggregatedResultsService._empty_aggregated_response(filters, 'profiles')
                empty['formularios'] = forms_summary
                empty['totalFormularios'] = len(forms)
                empty['totalRespostasBrutas'] = scope['total_respostas']
                return empty

            consolidated = AggregatedResultsService._build_profiles_from_unique_rows(forms, unique_rows)
            return {
                'escopo': AggregatedResultsService._format_scope_info(filters),
                'formularios': forms_summary,
                'totalFormularios': len(forms),
                'totalRespostas': scope['total_alunos'],
                'totalAlunos': scope['total_alunos'],
                'totalRespostasBrutas': scope['total_respostas'],
                'perfisConsolidados': consolidated,
                'geradoEm': datetime.utcnow().isoformat(),
            }
        except SQLAlchemyError as e:
            logger.error("Erro ao obter perfis agregados: %s", str(e))
            raise

    @staticmethod
    def get_aggregated_respostas(filters, page=1, limit=20):
        """Respostas por pergunta no modo Todos (agregado), aluno único."""
        try:
            forms = AggregatedResultsService._find_forms_for_scope(filters)
            if not forms:
                return {
                    'escopo': AggregatedResultsService._format_scope_info(filters),
                    'formularios': [],
                    'totalFormularios': 0,
                    'totalRespostas': 0,
                    'totalAlunos': 0,
                    'totalRespostasBrutas': 0,
                    'formTitle': 'Todos (agregado)',
                    'formId': 'all',
                    'filtros': AggregatedResultsService._format_scope_info(filters),
                    'questoes': [],
                    'geradoEm': datetime.utcnow().isoformat(),
                    'message': 'Nenhum formulário encontrado para o escopo especificado',
                }

            scope = collect_scope_rows(forms, filters)
            unique_rows = scope['rows_unique']
            forms_summary = AggregatedResultsService._forms_summary(forms, scope['per_form_counts'])
            total_alunos = scope['total_alunos']
            question_catalog = AggregatedResultsService._build_question_catalog(forms)
            questoes = []
            for entry in question_catalog:
                block = AggregatedResultsService._build_aggregated_question_block(
                    unique_rows, total_alunos, entry, page, limit
                )
                if block:
                    questoes.append(block)

            return {
                'escopo': AggregatedResultsService._format_scope_info(filters),
                'formularios': forms_summary,
                'totalFormularios': len(forms),
                'totalRespostas': total_alunos,
                'totalAlunos': total_alunos,
                'totalRespostasBrutas': scope['total_respostas'],
                'formId': 'all',
                'formTitle': 'Todos (agregado)',
                'filtros': AggregatedResultsService._format_scope_info(filters),
                'questoes': questoes,
                'geradoEm': datetime.utcnow().isoformat(),
            }
        except SQLAlchemyError as e:
            logger.error("Erro ao obter respostas agregadas: %s", str(e))
            raise

    @staticmethod
    def list_aggregated_alunos_for_option(filters, answer_key=None, opcao=None, page=1, limit=20):
        if not answer_key:
            raise ValueError("answerKey é obrigatório")
        forms = AggregatedResultsService._find_forms_for_scope(filters)
        scope = collect_scope_rows(forms, filters)
        alunos_list = []
        for response, user, student, school, grade, class_, city in scope['rows_unique']:
            responses_data = response.responses or {}
            answer = responses_data.get(answer_key)
            if answer is None or answer == '':
                continue
            if opcao is not None and str(opcao) != '' and not answer_equals(answer, opcao):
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
        data = []
        for a in alunos_list[start:end]:
            info = ResultsService._format_aluno_info(a)
            info['formId'] = getattr(a.get('response'), 'form_id', None)
            data.append(info)
        return {
            'formId': 'all',
            'formTitle': 'Todos (agregado)',
            'answerKey': answer_key,
            'opcao': opcao,
            'totalAlunos': scope['total_alunos'],
            'totalRespostasBrutas': scope['total_respostas'],
            'alunos': {
                'data': data,
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': total,
                    'totalPages': (total + limit - 1) // limit if limit > 0 else 0,
                },
            },
        }

    @staticmethod
    def _build_question_catalog(forms):
        catalog = []
        seen = set()
        for form in forms:
            for question in (form.questions or []):
                if question.sub_questions:
                    for sub_q in question.sub_questions:
                        sub_id = sub_q.get('id')
                        if not sub_id:
                            continue
                        texto_sub = (sub_q.get('text') or '').strip()
                        key = (sub_id, normalize_option_text(texto_sub))
                        if key in seen:
                            continue
                        seen.add(key)
                        catalog.append({
                            'questionId': question.question_id,
                            'subQuestionId': sub_id,
                            'answerKey': sub_id,
                            'textoPergunta': question.text,
                            'textoSubpergunta': texto_sub,
                            'options': question.options,
                        })
                else:
                    qid = question.question_id
                    texto = (question.text or '').strip()
                    key = (qid, normalize_option_text(texto))
                    if key in seen:
                        continue
                    seen.add(key)
                    catalog.append({
                        'questionId': qid,
                        'subQuestionId': None,
                        'answerKey': qid,
                        'textoPergunta': texto,
                        'textoSubpergunta': None,
                        'options': question.options,
                    })
        return catalog

    @staticmethod
    def _build_aggregated_question_block(unique_rows, total_alunos, entry, page, limit):
        answer_key = entry['answerKey']
        contador = defaultdict(int)
        alunos_list = []
        for response, user, student, school, grade, class_, city in unique_rows:
            responses_data = response.responses or {}
            if answer_key not in responses_data:
                continue
            answer = responses_data.get(answer_key)
            if answer is None or answer == '':
                continue
            contador[str(answer)] += 1
            alunos_list.append({
                'response': response,
                'user': user,
                'student': student,
                'school': school,
                'grade': grade,
                'class_': class_,
                'resposta': answer,
            })

        options = entry.get('options')
        if isinstance(options, list):
            for opt in options:
                if isinstance(opt, dict):
                    opt_key = opt.get('value') or opt.get('id') or opt.get('label') or opt.get('text')
                    if opt_key is None:
                        continue
                else:
                    opt_key = opt
                contador[str(opt_key)] = contador.get(str(opt_key), 0)

        total_questao = len(alunos_list)
        if total_questao == 0 and not any(contador.values()):
            return None
        porcentagem = (total_questao / total_alunos * 100) if total_alunos > 0 else 0
        start = (page - 1) * limit
        end = start + limit
        block = {
            'questionId': entry['questionId'],
            'textoPergunta': entry['textoPergunta'],
            'totalRespostasQuestao': total_questao,
            'porcentagemSobreTotal': round(porcentagem, 2),
            'contagem': dict(contador),
            'alunos': {
                'data': [ResultsService._format_aluno_info(a) for a in alunos_list[start:end]],
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': total_questao,
                    'totalPages': (total_questao + limit - 1) // limit if limit > 0 else 0,
                },
            },
        }
        if entry.get('subQuestionId'):
            block['subQuestionId'] = entry['subQuestionId']
            block['textoSubpergunta'] = entry.get('textoSubpergunta') or ''
        return block

    @staticmethod
    def _build_profiles_from_unique_rows(forms, unique_rows):
        education_stages = [r[4].education_stage_id for r in unique_rows if r[4]]
        perfil_ambiente_questoes = ResultsService._determine_ambiente_escolar_questions(education_stages)
        profile_mapping = {
            'perfilDemografico': {
                'questoes': ['q1', 'q2', 'q3', 'q4', 'q5'],
                'nome': 'Perfil Demográfico do Estudante',
            },
            'contextoFamiliar': {
                'questoes': ['q6', 'q7', 'q8', 'q9', 'q10', 'q11', 'q12', 'q13', 'q14'],
                'nome': 'Contexto Familiar e Socioeconômico',
            },
            'trajetoriaEscolar': {
                'questoes': ['q15', 'q16', 'q17', 'q18', 'q19', 'q20', 'q26'],
                'nome': 'Trajetória e Contexto Escolar',
            },
            'ambienteEscolar': {
                'questoes': perfil_ambiente_questoes,
                'nome': 'Percepções sobre o Ambiente Escolar',
            },
        }
        question_by_id = {}
        for form in forms:
            for q in (form.questions or []):
                if q.question_id not in question_by_id:
                    question_by_id[q.question_id] = q

        class _FormProxy:
            questions = list(question_by_id.values())

        form_proxy = _FormProxy()
        perfis = {}
        for perfil_key, perfil_config in profile_mapping.items():
            perfis[perfil_key] = ResultsService._calculate_profile(
                form_proxy, perfil_config, unique_rows
            )
        return perfis

    @staticmethod
    def _find_forms_for_scope(filters):
        """
        Encontra todos os formulários que foram aplicados no escopo especificado.
        
        Args:
            filters: Filtros hierárquicos {state, municipio, escola, serie, turma}
            
        Returns:
            list: Lista de objetos Form
        """
        # Buscar formulários ativos de alunos
        from app.socioeconomic_forms.services.filter_utils import apply_form_year_filter

        query = Form.query.filter(
            Form.is_active == True,
            Form.form_type.in_(['aluno-jovem', 'aluno-velho'])
        )
        query = apply_form_year_filter(query)
        
        # Agora precisamos filtrar formulários que foram aplicados no escopo
        # Um formulário se aplica ao escopo se:
        # 1. Form.filters inclui o escopo OU
        # 2. Form.selected_* inclui o escopo
        
        matching_forms = []
        
        for form in query.all():
            if AggregatedResultsService._form_matches_scope(form, filters):
                matching_forms.append(form)
        
        return matching_forms
    
    @staticmethod
    def _form_matches_scope(form, filters):
        """
        Verifica se um formulário foi aplicado no escopo especificado.
        
        Args:
            form: Objeto Form
            filters: Filtros do escopo
            
        Returns:
            bool: True se o formulário se aplica ao escopo
        """
        # Se filtros não especificados, incluir todos
        if not filters:
            return True
        
        # ESTRATÉGIA:
        # 1. Se form tem 'filters', verificar compatibilidade com escopo solicitado
        # 2. Se form não tem 'filters', usar 'selected_*' e verificar via relacionamentos
        
        # ============================================================
        # CASO 1: Formulário tem campo 'filters'
        # ============================================================
        if form.filters:
            form_filters = form.filters
            
            # Estado
            if filters.get('state'):
                if form_filters.get('estado'):
                    if form_filters['estado'] != filters['state']:
                        return False
            
            # Município
            if filters.get('municipio'):
                if form_filters.get('municipio'):
                    if form_filters['municipio'] != filters['municipio']:
                        return False
            
            # Escola (pode estar em 'filters.escola' ou em 'selected_schools')
            if filters.get('escola'):
                from app.socioeconomic_forms.services.filter_utils import (
                    id_lists_intersect,
                    normalize_id_list,
                )

                escola_match = False
                filter_escolas = normalize_id_list(filters['escola'])
                
                # Verificar em form.filters.escola
                if form_filters.get('escola'):
                    if id_lists_intersect(form_filters['escola'], filters['escola']):
                        escola_match = True
                
                # Se não tem em filters.escola, verificar em selected_schools
                if not escola_match and form.selected_schools:
                    selected = {str(s) for s in form.selected_schools}
                    if any(eid in selected for eid in filter_escolas):
                        escola_match = True
                
                if not escola_match:
                    return False
            
            # Série (pode estar em 'filters.serie' ou em 'selected_grades')
            if filters.get('serie'):
                from app.socioeconomic_forms.services.filter_utils import (
                    id_lists_intersect,
                    normalize_id_list,
                )

                serie_match = False
                
                if form_filters.get('serie'):
                    if id_lists_intersect(form_filters['serie'], filters['serie']):
                        serie_match = True
                
                if not serie_match and form.selected_grades:
                    selected = {str(g) for g in form.selected_grades}
                    if any(sid in selected for sid in normalize_id_list(filters['serie'])):
                        serie_match = True
                
                if not serie_match:
                    return False
            
            # Turma (pode estar em 'filters.turma' ou em 'selected_classes')
            if filters.get('turma'):
                from app.socioeconomic_forms.services.filter_utils import (
                    id_lists_intersect,
                    normalize_id_list,
                )

                turma_match = False
                
                if form_filters.get('turma'):
                    if id_lists_intersect(form_filters['turma'], filters['turma']):
                        turma_match = True
                
                if not turma_match and form.selected_classes:
                    selected = {str(c) for c in form.selected_classes}
                    if any(tid in selected for tid in normalize_id_list(filters['turma'])):
                        turma_match = True
                
                if not turma_match:
                    return False
            
            return True
        
        # ============================================================
        # CASO 2: Formulário NÃO tem campo 'filters' (usa selected_*)
        # ============================================================
        else:
            # Escola
            if filters.get('escola'):
                from app.socioeconomic_forms.services.filter_utils import normalize_id_list

                if not form.selected_schools:
                    return False
                selected = {str(s) for s in form.selected_schools}
                if not any(eid in selected for eid in normalize_id_list(filters['escola'])):
                    return False
            
            # Série
            if filters.get('serie'):
                from app.socioeconomic_forms.services.filter_utils import normalize_id_list

                if not form.selected_grades:
                    return False
                selected = {str(g) for g in form.selected_grades}
                if not any(sid in selected for sid in normalize_id_list(filters['serie'])):
                    return False
            
            # Turma
            if filters.get('turma'):
                from app.socioeconomic_forms.services.filter_utils import normalize_id_list

                if not form.selected_classes:
                    return False
                selected = {str(c) for c in form.selected_classes}
                if not any(tid in selected for tid in normalize_id_list(filters['turma'])):
                    return False
            
            # Município e/ou Estado: verificar via escolas selecionadas
            if filters.get('municipio') or filters.get('state'):
                if not form.selected_schools or len(form.selected_schools) == 0:
                    return False
                
                # Verificar se QUALQUER escola do formulário pertence ao município/estado
                any_school_matches = False
                
                for school_id in form.selected_schools:
                    school = School.query.get(school_id)
                    if not school or not school.city_id:
                        continue
                    
                    city = City.query.get(school.city_id)
                    if not city:
                        continue
                    
                    # Verificar município
                    if filters.get('municipio'):
                        if city.id != filters['municipio']:
                            continue
                    
                    # Verificar estado
                    if filters.get('state'):
                        if city.state != filters['state']:
                            continue
                    
                    # Se chegou aqui, esta escola corresponde aos filtros
                    any_school_matches = True
                    break
                
                if not any_school_matches:
                    return False
            
            return True
    
    @staticmethod
    def _consolidate_indices(all_results, page, limit):
        """
        Consolida índices de múltiplos formulários.
        
        Args:
            all_results: Lista de resultados de cada formulário
            page: Página atual
            limit: Limite de registros
            
        Returns:
            dict: Índices consolidados
        """
        # Estrutura para consolidação
        consolidated = {
            'distorcaoIdadeSerie': {'total': 0, 'porcentagem': 0, 'alunos': [], 'porFormulario': {}},
            'historicoReprovacao': {'total': 0, 'porcentagem': 0, 'alunos': [], 'porFormulario': {}},
            'semAcessoInternet': {'total': 0, 'porcentagem': 0, 'alunos': [], 'porFormulario': {}},
            'baixoEngajamentoFamiliar': {'total': 0, 'porcentagem': 0, 'alunos': [], 'porFormulario': {}}
        }
        
        total_respostas_geral = 0
        alunos_por_indice = defaultdict(list)
        
        # Agregar dados de cada formulário
        for item in all_results:
            form_id = item['form_id']
            form_title = item['form_title']
            result = item['result']
            
            indices = result.get('indices', {})
            total_respostas = result.get('totalRespostas', 0)
            total_respostas_geral += total_respostas
            
            # Processar cada índice
            for indice_key in consolidated.keys():
                if indice_key in indices:
                    indice_data = indices[indice_key]
                    
                    # Somar totais
                    consolidated[indice_key]['total'] += indice_data.get('total', 0)
                    
                    # Agregar alunos (remover duplicatas por alunoId)
                    if 'alunos' in indice_data and 'data' in indice_data['alunos']:
                        for aluno in indice_data['alunos']['data']:
                            # Adicionar referência ao formulário
                            aluno_with_form = aluno.copy()
                            aluno_with_form['formId'] = form_id
                            aluno_with_form['formTitle'] = form_title
                            alunos_por_indice[indice_key].append(aluno_with_form)
                    
                    # Guardar estatísticas por formulário
                    consolidated[indice_key]['porFormulario'][form_id] = {
                        'formTitle': form_title,
                        'total': indice_data.get('total', 0),
                        'porcentagem': indice_data.get('porcentagem', 0),
                        'totalRespostas': total_respostas
                    }
        
        # Calcular porcentagens consolidadas e paginar alunos
        for indice_key in consolidated.keys():
            total = consolidated[indice_key]['total']
            porcentagem = (total / total_respostas_geral * 100) if total_respostas_geral > 0 else 0
            consolidated[indice_key]['porcentagem'] = round(porcentagem, 2)
            
            # Remover duplicatas de alunos (mesmo aluno pode ter respondido múltiplos formulários)
            unique_alunos = {}
            for aluno in alunos_por_indice[indice_key]:
                aluno_id = aluno['alunoId']
                # Manter o primeiro registro de cada aluno (ou combinar?)
                if aluno_id not in unique_alunos:
                    unique_alunos[aluno_id] = aluno
            
            all_alunos = list(unique_alunos.values())
            
            # Paginar
            start = (page - 1) * limit
            end = start + limit
            alunos_paginated = all_alunos[start:end]
            
            consolidated[indice_key]['alunos'] = {
                'data': alunos_paginated,
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': len(all_alunos),
                    'totalPages': (len(all_alunos) + limit - 1) // limit if limit > 0 else 0
                }
            }
        
        return consolidated
    
    @staticmethod
    def _consolidate_profiles(all_results):
        """
        Consolida perfis de múltiplos formulários.
        
        Args:
            all_results: Lista de resultados de cada formulário
            
        Returns:
            dict: Perfis consolidados
        """
        # Estrutura para consolidação
        consolidated = {
            'perfilDemografico': {'nome': 'Perfil Demográfico do Estudante', 'questoes': ['q1', 'q2', 'q3', 'q4', 'q5'], 'dados': {}},
            'contextoFamiliar': {'nome': 'Contexto Familiar e Socioeconômico', 'questoes': ['q6', 'q7', 'q8', 'q9', 'q10', 'q11', 'q12', 'q13', 'q14'], 'dados': {}},
            'trajetoriaEscolar': {'nome': 'Trajetória e Contexto Escolar', 'questoes': ['q15', 'q16', 'q17', 'q18', 'q19', 'q20', 'q26'], 'dados': {}},
            'ambienteEscolar': {'nome': 'Percepções sobre o Ambiente Escolar', 'questoes': ['q21', 'q22', 'q23', 'q24', 'q25'], 'dados': {}}
        }
        
        # Agregar dados de cada formulário
        for item in all_results:
            form_id = item['form_id']
            form_title = item['form_title']
            result = item['result']
            
            perfis = result.get('perfis', {})
            
            # Processar cada perfil
            for perfil_key in consolidated.keys():
                if perfil_key in perfis:
                    perfil_data = perfis[perfil_key]
                    dados = perfil_data.get('dados', {})
                    
                    # Processar cada questão
                    for question_id, question_data in dados.items():
                        if question_id not in consolidated[perfil_key]['dados']:
                            # Primeira vez vendo esta questão
                            consolidated[perfil_key]['dados'][question_id] = {
                                'textoPergunta': question_data.get('textoPergunta', ''),
                                'tipo': question_data.get('tipo', ''),
                                'contagem': defaultdict(int),
                                'totalRespostas': 0,
                                'porFormulario': {}
                            }
                            
                            # Se tem subperguntas, inicializar
                            if 'subperguntas' in question_data:
                                consolidated[perfil_key]['dados'][question_id]['subperguntas'] = {}
                        
                        # Agregar contagens
                        if 'subperguntas' in question_data:
                            # Questão com subperguntas
                            for sub_id, sub_data in question_data['subperguntas'].items():
                                if sub_id not in consolidated[perfil_key]['dados'][question_id]['subperguntas']:
                                    consolidated[perfil_key]['dados'][question_id]['subperguntas'][sub_id] = {
                                        'texto': sub_data.get('texto', ''),
                                        'contagem': defaultdict(int)
                                    }
                                
                                # Somar contagens
                                for opcao, count in sub_data.get('contagem', {}).items():
                                    consolidated[perfil_key]['dados'][question_id]['subperguntas'][sub_id]['contagem'][opcao] += count
                        else:
                            # Questão simples - somar contagens
                            for opcao, count in question_data.get('contagem', {}).items():
                                consolidated[perfil_key]['dados'][question_id]['contagem'][opcao] += count
                        
                        # Somar total de respostas
                        consolidated[perfil_key]['dados'][question_id]['totalRespostas'] += question_data.get('totalRespostas', 0)
                        
                        # Guardar estatísticas por formulário
                        consolidated[perfil_key]['dados'][question_id]['porFormulario'][form_id] = {
                            'formTitle': form_title,
                            'contagem': question_data.get('contagem', {}),
                            'totalRespostas': question_data.get('totalRespostas', 0)
                        }
        
        # Converter defaultdict para dict
        for perfil_key in consolidated.keys():
            for question_id in consolidated[perfil_key]['dados'].keys():
                if 'contagem' in consolidated[perfil_key]['dados'][question_id]:
                    consolidated[perfil_key]['dados'][question_id]['contagem'] = dict(
                        consolidated[perfil_key]['dados'][question_id]['contagem']
                    )
                
                if 'subperguntas' in consolidated[perfil_key]['dados'][question_id]:
                    for sub_id in consolidated[perfil_key]['dados'][question_id]['subperguntas'].keys():
                        consolidated[perfil_key]['dados'][question_id]['subperguntas'][sub_id]['contagem'] = dict(
                            consolidated[perfil_key]['dados'][question_id]['subperguntas'][sub_id]['contagem']
                        )
        
        return consolidated
    
    @staticmethod
    def _format_scope_info(filters):
        """
        Formata informações do escopo com nomes legíveis.
        
        Args:
            filters: Filtros aplicados
            
        Returns:
            dict: Informações formatadas do escopo
        """
        scope_info = {}
        
        if filters.get('state'):
            scope_info['estado'] = filters['state']
        
        if filters.get('municipio'):
            city = City.query.get(filters['municipio'])
            scope_info['municipio'] = filters['municipio']
            scope_info['municipioNome'] = city.name if city else None
        
        if filters.get('escola'):
            from app.socioeconomic_forms.services.filter_utils import normalize_id_list

            escola_ids = normalize_id_list(filters['escola'])
            scope_info['escola'] = escola_ids if len(escola_ids) != 1 else escola_ids[0]
            if len(escola_ids) == 1:
                school = School.query.get(escola_ids[0])
                scope_info['escolaNome'] = school.name if school else None
            else:
                schools = School.query.filter(School.id.in_(escola_ids)).all() if escola_ids else []
                by_id = {str(s.id): s.name for s in schools}
                scope_info['escolaNomes'] = [by_id.get(eid) for eid in escola_ids]
        
        if filters.get('serie'):
            from app.socioeconomic_forms.services.filter_utils import normalize_id_list
            serie_ids = normalize_id_list(filters['serie'])
            scope_info['serie'] = serie_ids if len(serie_ids) != 1 else (serie_ids[0] if serie_ids else None)
            if len(serie_ids) == 1:
                grade = Grade.query.get(serie_ids[0])
                scope_info['serieName'] = grade.name if grade else None
            elif serie_ids:
                grades = Grade.query.filter(Grade.id.in_(serie_ids)).all()
                by_id = {str(g.id): g.name for g in grades}
                scope_info['serieNomes'] = [by_id.get(sid) for sid in serie_ids]
                scope_info['serieName'] = ', '.join([n for n in scope_info['serieNomes'] if n]) or None
        
        if filters.get('turma'):
            from app.socioeconomic_forms.services.filter_utils import normalize_id_list
            turma_ids = normalize_id_list(filters['turma'])
            scope_info['turma'] = turma_ids if len(turma_ids) != 1 else (turma_ids[0] if turma_ids else None)
            if len(turma_ids) == 1:
                turma = Class.query.get(turma_ids[0])
                scope_info['turmaName'] = turma.name if turma else None
            elif turma_ids:
                turmas = Class.query.filter(Class.id.in_(turma_ids)).all()
                by_id = {str(t.id): t.name for t in turmas}
                scope_info['turmaNomes'] = [by_id.get(tid) for tid in turma_ids]
                scope_info['turmaName'] = ', '.join([n for n in scope_info['turmaNomes'] if n]) or None
        
        return scope_info
    
    @staticmethod
    def _empty_aggregated_response(filters, report_type):
        """Resposta vazia quando não há formulários no escopo"""
        return {
            'escopo': AggregatedResultsService._format_scope_info(filters),
            'formularios': [],
            'totalFormularios': 0,
            'totalRespostas': 0,
            'totalAlunos': 0,
            'totalRespostasBrutas': 0,
            'indicesConsolidados': {} if report_type == 'indices' else None,
            'perfisConsolidados': {} if report_type == 'profiles' else None,
            'geradoEm': datetime.utcnow().isoformat(),
            'message': 'Nenhum formulário encontrado para o escopo especificado'
        }

    @staticmethod
    def get_aggregated_pneerq(filters):
        """
        Indicadores PNEERQ de todos os formulários de aluno do município.

        Conta aluno único (resposta completed mais recente), no mesmo critério de
        Resultados "Todos (agregado)". Escola, série e turma recortam as respostas.
        """
        try:
            filters = filters or {}
            # Série/escola/turma do formulário ADAP usam Suporte 1/2/3; o recorte
            # do aluno (grade/escola/turma) é aplicado em collect_scope_rows.
            form_scope = {}
            if filters.get('state'):
                form_scope['state'] = filters['state']
            if filters.get('municipio'):
                form_scope['municipio'] = filters['municipio']
            forms = AggregatedResultsService._find_forms_for_scope(form_scope or filters)
            if not forms:
                return {
                    'escopo': AggregatedResultsService._format_scope_info(filters),
                    'formularios': [],
                    'totalFormularios': 0,
                    'totalRespostas': 0,
                    'totalAlunos': 0,
                    'totalRespostasBrutas': 0,
                    'pneerqConsolidado': {},
                    'geradoEm': datetime.utcnow().isoformat(),
                    'message': 'Nenhum formulário encontrado para o escopo especificado'
                }

            from app.socioeconomic_forms.services.pneerq_service import PneerqService

            scope = collect_scope_rows(forms, filters)
            unique_rows = scope['rows_unique']
            report = PneerqService.calculate_pneerq_report(
                form_id='all',
                filters=filters,
                results=unique_rows,
            )

            forms_summary = []
            for form in forms:
                tr = scope['per_form_counts'].get(str(form.id), 0) or 0
                if tr <= 0:
                    continue
                forms_summary.append({
                    'formId': form.id,
                    'formTitle': ResultsService.form_display_title(form),
                    'formType': form.form_type,
                    'totalRespostas': tr,
                    'createdAt': form.created_at.isoformat() if form.created_at else None,
                })

            return {
                'escopo': AggregatedResultsService._format_scope_info(filters),
                'formularios': forms_summary,
                'totalFormularios': len(forms_summary),
                'totalRespostas': scope['total_alunos'],
                'totalAlunos': scope['total_alunos'],
                'totalRespostasBrutas': scope['total_respostas'],
                'pneerqConsolidado': {
                    'gruposRaciais': report.get('gruposRaciais'),
                    'dashboard': report.get('dashboard'),
                    'metadados': report.get('metadados'),
                    'eixos': report.get('eixos'),
                },
                'geradoEm': datetime.utcnow().isoformat(),
            }

        except SQLAlchemyError as e:
            logger.error("Erro ao obter PNEERQ agregado: %s", str(e))
            raise

    @staticmethod
    def _consolidate_pneerq(all_results):
        """
        Consolida múltiplos relatórios PNEERQ somando numeradores/denominadores.
        Mantém a mesma estrutura de eixos/indicadores.
        """
        consolidated = {
            'gruposRaciais': {'disponiveis': [], 'definicao': {}},
            'eixos': {},
            'metadados': {'fonte': 'forms'},
        }

        # Basear estrutura no primeiro resultado válido
        base = None
        for item in all_results:
            r = item.get('result') or {}
            if r.get('eixos'):
                base = r
                break
        if not base:
            consolidated['eixos'] = {}
            return consolidated

        consolidated['gruposRaciais'] = base.get('gruposRaciais', consolidated['gruposRaciais'])
        consolidated['metadados'] = base.get('metadados', consolidated['metadados'])

        # Inicializar eixos/indicadores com zeros
        for eixo_key, eixo in base.get('eixos', {}).items():
            consolidated['eixos'][eixo_key] = {
                'nome': eixo.get('nome'),
                'indicadores': []
            }
            for ind in eixo.get('indicadores', []):
                consolidated['eixos'][eixo_key]['indicadores'].append({
                    'id': ind.get('id'),
                    'nome': ind.get('nome'),
                    'descricao': ind.get('descricao'),
                    'unidade': ind.get('unidade', 'percent'),
                    'metricas': {'numerador': 0, 'denominador': 0, 'valor': 0},
                    'porGrupoRacial': {}
                })
                # init groups from base
                for g in (ind.get('porGrupoRacial') or {}).keys():
                    consolidated['eixos'][eixo_key]['indicadores'][-1]['porGrupoRacial'][g] = {
                        'numerador': 0, 'denominador': 0, 'valor': 0
                    }

        # Helper lookup (eixo_key, indicator_id) -> dict ref
        index = {}
        for eixo_key, eixo in consolidated['eixos'].items():
            for ind in eixo['indicadores']:
                index[(eixo_key, ind['id'])] = ind

        # Sum numerators/denominators
        for item in all_results:
            r = item.get('result') or {}
            for eixo_key, eixo in (r.get('eixos') or {}).items():
                for ind in (eixo.get('indicadores') or []):
                    ref = index.get((eixo_key, ind.get('id')))
                    if not ref:
                        continue
                    m = ind.get('metricas') or {}
                    ref['metricas']['numerador'] += int(m.get('numerador', 0) or 0)
                    ref['metricas']['denominador'] += int(m.get('denominador', 0) or 0)
                    for g, gm in (ind.get('porGrupoRacial') or {}).items():
                        if g not in ref['porGrupoRacial']:
                            ref['porGrupoRacial'][g] = {'numerador': 0, 'denominador': 0, 'valor': 0}
                        ref['porGrupoRacial'][g]['numerador'] += int(gm.get('numerador', 0) or 0)
                        ref['porGrupoRacial'][g]['denominador'] += int(gm.get('denominador', 0) or 0)

        # Recalcular percentuais
        for eixo in consolidated['eixos'].values():
            for ind in eixo['indicadores']:
                den = ind['metricas']['denominador']
                num = ind['metricas']['numerador']
                ind['metricas']['valor'] = round((num / den * 100.0), 2) if den else 0
                for g, gm in ind['porGrupoRacial'].items():
                    gden = gm.get('denominador') or 0
                    gnum = gm.get('numerador') or 0
                    gm['valor'] = round((gnum / gden * 100.0), 2) if gden else 0

        return consolidated
