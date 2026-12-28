# -*- coding: utf-8 -*-
"""
Rotas para geração e correção de cartões resposta
"""

from flask import Blueprint, request, jsonify, send_file, url_for
from flask_jwt_extended import jwt_required, get_jwt_identity
from app.decorators.role_required import role_required, get_current_user_from_token
from app.decorators import requires_city_context
from app.utils.tenant_middleware import get_current_tenant_context, set_search_path, city_id_to_schema_name
from app import db
from app.models.answerSheetGabarito import AnswerSheetGabarito
from app.models.answerSheetGenerationJob import AnswerSheetGenerationJob
from app.models.answerSheetResult import AnswerSheetResult
from app.models.studentClass import Class
from app.models.student import Student
from app.models.user import User
from app.services.cartao_resposta.answer_sheet_generator import AnswerSheetGenerator
from app.services.cartao_resposta.answer_sheet_correction_service import AnswerSheetCorrectionService
from app.services.cartao_resposta.correction_new_grid import AnswerSheetCorrectionNewGrid
from app.services.cartao_resposta.manual_answer_sheet_service import (
    ManualAnswerSheetError,
    get_manual_entry_form,
    list_students_for_gabarito,
    submit_manual_correction,
)
from app.config import Config
from app.utils.class_label_helpers import class_filter_option
from app.utils.school_area_type import (
    apply_area_type_to_query,
    apply_area_type_to_scope,
    narrow_escola_options,
    parse_area_type_filter,
    school_allowed,
)
from app.services.progress_store import (
    create_job, update_item_processing, update_item_done,
    update_item_error, complete_job, get_job, purge_answer_sheet_job_keys,
)
from app.report_analysis.answer_sheet_aggregate_service import (
    any_configured_redis_tcp_unreachable,
)
from app.services.answer_sheet_job_store import (
    create_answer_sheet_job,
    get_answer_sheet_job,
    update_answer_sheet_job,
    seed_answer_sheet_progress_job,
)
from app.models.school import School
from app.models.grades import Grade
from app.models.city import City
from app.models.test import Test
from app.models.skill import Skill
from app.utils.decimal_helpers import round_to_two_decimals
from app.utils.municipality_availability import (
    apply_availability_fields,
    apply_municipality_availability_filter,
    municipality_availability_payload,
    resolve_availability_for_create,
    unavailable_to_municipality_response,
    user_bypasses_municipality_availability,
    user_can_access_municipality_content,
)
from typing import Dict, Optional, List, Any, Tuple, Set
from collections import defaultdict
from sqlalchemy import cast, String, desc, func, or_, and_
from app.services.special_education import (
    ADAP_EDUCATION_STAGE_ID,
    is_adap_education_stage,
    support_level_from_exact_grade_name,
)
from sqlalchemy.orm.attributes import flag_modified
import dateutil.parser
from sqlalchemy.orm import joinedload
from app.services.cartao_resposta.answer_sheet_gabarito_generation import (
    AnswerSheetGabaritoGeneration,
    enrich_scope_snapshot,
    reapply_gabarito_minio_from_generations,
)
import logging
import re
import base64
import io
import os
import zipfile
import tempfile
import threading
import uuid
from io import BytesIO
from datetime import datetime, timedelta
from urllib.parse import urlencode
from calendar import monthrange
from app.services.ai_analysis_service import AIAnalysisService
from app.services.ai_redis_cache import (
    get_redis_client as _get_ai_redis_client,
    get_status as _ai_cache_get_status,
    make_cache_key as _ai_make_cache_key,
    set_processing as _ai_cache_set_processing,
)
from app.services.celery_tasks.ai_analysis_cache_tasks import generate_ai_analysis_json_to_redis

bp = Blueprint('answer_sheets', __name__, url_prefix='/answer-sheets')

# Admin, aplicador e tecadm: leitura e listagem de todos os cartões do tenant (sem filtro created_by).
_CARTAO_FULL_GABARITO_ACCESS_ROLES = frozenset({"admin", "aplicador", "tecadm"})


def _answer_sheets_tmp_base() -> str:
    """
    Diretório base dos PDFs de cartão.
    Em Docker: /app/tmp/answer_sheets. Em dev/WSL: /tmp/answer_sheets
    (evita PermissionError em /app quando ANSWER_SHEETS_TMP_BASE não está setado).
    """
    env = (os.environ.get("ANSWER_SHEETS_TMP_BASE") or "").strip()
    if env:
        return env
    docker_default = "/app/tmp/answer_sheets"
    try:
        os.makedirs(docker_default, exist_ok=True)
        return docker_default
    except OSError:
        fallback = os.path.join(tempfile.gettempdir(), "answer_sheets")
        os.makedirs(fallback, exist_ok=True)
        return fallback


# Cache curto do ping de workers (inspect remoto pode demorar segundos).
_celery_workers_cache: Dict[str, Any] = {"ts": 0.0, "ok": False}


def _celery_workers_available(timeout: float = 0.5) -> bool:
    """True se houver pelo menos um worker Celery respondendo ao ping."""
    import time as _time

    # Força thread local (dev sem worker / testes manuais).
    force = (os.environ.get("ANSWER_SHEETS_FORCE_LOCAL") or "").strip().lower()
    if force in ("1", "true", "yes", "on"):
        return False

    now = _time.time()
    if now - float(_celery_workers_cache.get("ts") or 0) < 15.0:
        return bool(_celery_workers_cache.get("ok"))

    ok = False
    try:
        if any_configured_redis_tcp_unreachable(timeout_sec=0.35):
            ok = False
        else:
            from app.report_analysis.celery_app import celery_app

            # Timeout curto: broker remoto sem worker pode travar o inspect.
            insp = celery_app.control.inspect(timeout=timeout)
            ping = insp.ping() if insp else None
            ok = bool(ping)
    except Exception as exc:
        logging.debug("Celery inspect falhou (%s) — assumindo sem workers", exc)
        ok = False

    _celery_workers_cache["ts"] = now
    _celery_workers_cache["ok"] = ok
    return ok


def _run_answer_sheet_batch_in_background(app, job_id: str, task_kwargs: Dict[str, Any]) -> None:
    """
    Executa a mesma task de geração no processo da API (thread daemon).
    Usado quando não há worker Celery — a HTTP já retornou 202; o usuário pode sair.
    """
    from app.services.celery_tasks.answer_sheet_tasks import generate_answer_sheets_batch_async
    from app.services.answer_sheet_job_store import update_answer_sheet_job
    from app.services.progress_store import complete_job, update_job

    with app.app_context():
        try:
            update_answer_sheet_job(
                job_id,
                {
                    "status": "processing",
                    "stage_message": "Gerando cartões em background (sem worker Celery)...",
                },
            )
            try:
                update_job(
                    job_id,
                    {
                        "status": "processing",
                        "stage_message": "Gerando cartões em background (sem worker Celery)...",
                        "phase": "generating",
                    },
                )
            except Exception:
                pass

            async_result = generate_answer_sheets_batch_async.apply(kwargs=task_kwargs)
            result = async_result.result if async_result.successful() else None

            if async_result.successful() and isinstance(result, dict) and result.get("success"):
                update_answer_sheet_job(
                    job_id,
                    {
                        "status": "completed",
                        "completed": 1,
                        "successful": 1,
                        "failed": 0,
                        "progress_current": int(result.get("total_classes") or 0),
                        "progress_percentage": 100,
                        "total_students_generated": int(result.get("total_students") or 0),
                        "classes_generated": int(result.get("total_classes") or 0),
                        "stage_message": result.get("message") or "Cartões gerados com sucesso",
                    },
                )
                try:
                    complete_job(job_id)
                except Exception:
                    pass
                logging.info(
                    "[ROTA] ✅ Geração local concluída job=%s turmas=%s alunos=%s",
                    job_id,
                    result.get("total_classes"),
                    result.get("total_students"),
                )
                return

            err = None
            if isinstance(result, dict):
                err = result.get("error") or result.get("message")
            if not err and async_result.failed():
                err = str(async_result.result)
            err = err or "Falha na geração local de cartões"
            update_answer_sheet_job(
                job_id,
                {
                    "status": "failed",
                    "completed": 1,
                    "successful": 0,
                    "failed": 1,
                    "progress_percentage": 100,
                    "error": err,
                    "stage_message": err,
                },
            )
            try:
                update_job(job_id, {"status": "failed", "stage_message": err, "phase": "done"})
            except Exception:
                pass
            logging.error("[ROTA] ❌ Geração local falhou job=%s: %s", job_id, err)

        except Exception as exc:
            logging.error(
                "[ROTA] ❌ Exceção na geração local job=%s: %s",
                job_id,
                exc,
                exc_info=True,
            )
            try:
                update_answer_sheet_job(
                    job_id,
                    {
                        "status": "failed",
                        "completed": 1,
                        "failed": 1,
                        "error": str(exc),
                        "stage_message": str(exc),
                    },
                )
            except Exception:
                pass
            try:
                update_job(
                    job_id,
                    {"status": "failed", "stage_message": str(exc), "phase": "done"},
                )
            except Exception:
                pass


def _dispatch_answer_sheet_batch(
    *,
    job_id: str,
    task_kwargs: Dict[str, Any],
) -> Tuple[str, str]:
    """
    Dispara geração assíncrona sem bloquear a request.

    Returns:
        (task_id, mode) com mode in {'celery', 'local_thread'}
    """
    from flask import current_app
    from app.services.celery_tasks.answer_sheet_tasks import generate_answer_sheets_batch_async

    # Garante batch_id = job_id para o progress store / DB
    task_kwargs = dict(task_kwargs)
    task_kwargs["batch_id"] = job_id

    if _celery_workers_available():
        task = generate_answer_sheets_batch_async.delay(**task_kwargs)
        logging.info(
            "[ROTA] 🚀 Batch via Celery task=%s job=%s",
            task.id,
            job_id,
        )
        return str(task.id), "celery"

    task_id = f"local-{job_id}"
    app = current_app._get_current_object()
    thread = threading.Thread(
        target=_run_answer_sheet_batch_in_background,
        args=(app, job_id, task_kwargs),
        daemon=True,
        name=f"answer-sheet-batch-{job_id[:8]}",
    )
    thread.start()
    logging.warning(
        "[ROTA] ⚠️ Sem worker Celery — geração em thread local task=%s job=%s "
        "(HTTP 202; usuário pode sair da página)",
        task_id,
        job_id,
    )
    return task_id, "local_thread"


def _user_sees_all_city_gabaritos(user: dict) -> bool:
    return str(user.get("role") or "").lower() in _CARTAO_FULL_GABARITO_ACCESS_ROLES


def _user_can_read_gabarito(user: dict, gabarito: AnswerSheetGabarito) -> bool:
    """Leitura de gabarito: admin/aplicador/tecadm = qualquer; demais = criador.
    Papéis municipais (inclui aplicador) só leem se estiver liberado para o município.
    """
    if not user_can_access_municipality_content(user, gabarito):
        return False
    if _user_sees_all_city_gabaritos(user):
        return True
    if not gabarito.created_by:
        return True
    return str(gabarito.created_by) == str(user.get("id"))


def _user_can_edit_gabarito(user: dict, gabarito: AnswerSheetGabarito) -> bool:
    """
    Verifica se o usuário pode editar o gabarito.
    
    Regras:
    - Admin: pode editar QUALQUER gabarito
    - Tecadm: pode editar gabaritos do SEU city_id
    - Outros roles (professor, coordenador, diretor, aplicador): apenas gabaritos que criaram
    - Aluno: não pode editar (já bloqueado no @role_required)
    
    Args:
        user: dict com dados do usuário (id, role, etc.)
        gabarito: instância do AnswerSheetGabarito
    
    Returns:
        bool: True se pode editar, False caso contrário
    """
    user_role = str(user.get("role") or "").lower()
    
    # Admin pode editar qualquer gabarito
    if user_role == "admin":
        return True
    
    # Tecadm pode editar gabaritos do seu city_id
    if user_role == "tecadm":
        # Gabarito está no schema do tenant (city_xxx), se conseguiu buscar, está no contexto correto
        # O middleware de tenant já garantiu que estamos no schema certo via X-City-Context
        return True

    if not user_can_access_municipality_content(user, gabarito):
        return False
    
    # Outros roles: apenas gabaritos que criaram
    if not gabarito.created_by:
        # Gabarito sem criador: por segurança, não permite edição
        return False
    
    return str(gabarito.created_by) == str(user.get("id"))


def _validate_blocks_config(
    blocks: List,
    total_questions: int,
    max_per_block: int = 26,
    max_total: int = 104,
) -> Optional[str]:
    """
    Valida configuração de blocos personalizados.

    O padrão (26 por bloco, 104 no total) permanece na edição de cartão já salvo.
    A criação (POST /create-gabaritos) chama com 22 e 88, que é o que cabe na folha.
    """
    # 1. Máximo 4 blocos
    if len(blocks) > 4:
        return f"Máximo de 4 blocos permitidos. Você enviou {len(blocks)} blocos."
    
    if len(blocks) == 0:
        return "Nenhum bloco foi definido."
    
    # 2. Validar cada bloco
    total_from_blocks = 0
    expected_start = 1
    
    for i, block in enumerate(sorted(blocks, key=lambda x: x.get('start_question', 0)), start=1):
        block_id = block.get('block_id', i)
        subject_id = block.get('subject_id') or ''
        subject_name = block.get('subject_name', '')
        questions_count = block.get('questions_count', 0)
        start_question = block.get('start_question', 0)
        end_question = block.get('end_question', 0)
        
        # Identificador do bloco para mensagens (nome ou id)
        block_label = subject_name or str(subject_id) or f"bloco {block_id}"
        
        # Validar campos obrigatórios: subject_id é obrigatório por bloco
        if not subject_id or not str(subject_id).strip():
            return f"Bloco {block_id}: 'subject_id' é obrigatório (disciplina do bloco)."
        
        if questions_count < 1:
            return f"Bloco {block_id} ({block_label}): deve ter pelo menos 1 questão."
        
        if questions_count > max_per_block:
            return f"Bloco {block_id} ({block_label}): máximo de {max_per_block} questões por bloco. Você definiu {questions_count}."
        
        # Validar sequência
        if start_question != expected_start:
            return f"Bloco {block_id} ({block_label}): deveria começar na questão {expected_start}, mas começa em {start_question}."
        
        if end_question - start_question + 1 != questions_count:
            return f"Bloco {block_id} ({block_label}): contagem inconsistente (start={start_question}, end={end_question}, count={questions_count})."
        
        total_from_blocks += questions_count
        expected_start = end_question + 1
    
    # 3. Total de questões
    if total_from_blocks != total_questions:
        return f"Soma das questões dos blocos ({total_from_blocks}) difere do total informado ({total_questions})."
    
    if total_questions > max_total:
        return (
            f"Total de {total_questions} questões excede o máximo de {max_total} "
            f"(4 blocos × {max_per_block} questões)."
        )
    
    return None


def _resolve_question_skills_to_ids(question_skills_raw: Dict) -> Dict[int, List[str]]:
    """
    Converte question_skills do payload (códigos ou IDs em string) para um mapa
    número da questão -> lista de IDs (UUID string) de Skill.
    Aceita no payload: {"1": ["EF01LP01", "uuid-aqui"], "2": ["code2"]}.
    Questões com lista vazia ou códigos inválidos não entram no mapa.
    """
    if not question_skills_raw or not isinstance(question_skills_raw, dict):
        return {}
    uuid_pattern = re.compile(
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )
    result = {}
    for q_key, values in question_skills_raw.items():
        try:
            q_num = int(q_key)
        except (ValueError, TypeError):
            continue
        if not isinstance(values, list):
            values = [values] if values is not None else []
        resolved_ids = []
        for v in values:
            if not v or not isinstance(v, str):
                continue
            v = v.strip()
            if not v:
                continue
            if uuid_pattern.match(v):
                skill = Skill.query.filter(Skill.id == v).first()
                if skill:
                    resolved_ids.append(str(skill.id))
            else:
                skill = Skill.query.filter(Skill.code == v).first()
                if skill:
                    resolved_ids.append(str(skill.id))
        if resolved_ids:
            result[q_num] = resolved_ids
    return result


_STRUCTURE_EDIT_STRUCTURAL_KEYS = (
    "num_questions",
    "blocks_config",
    "questions_options",
    "use_blocks",
)

_GABARITO_TITLE_MAX_LEN = 200


def _validate_gabarito_title(raw: Any) -> Tuple[Optional[str], Optional[str]]:
    """
    Valida title do gabarito para PATCH de estrutura/metadados.
    Retorna (title_limpo, None) ou (None, mensagem_de_erro).
    """
    if raw is None or not isinstance(raw, str):
        return None, "title deve ser uma string não vazia"
    title = raw.strip()
    if not title:
        return None, "title não pode ser vazio"
    if len(title) > _GABARITO_TITLE_MAX_LEN:
        return None, f"title deve ter no máximo {_GABARITO_TITLE_MAX_LEN} caracteres"
    return title, None


def _has_structural_structure_changes(
    data: Dict,
    gabarito: "AnswerSheetGabarito",
) -> bool:
    """
    True se o payload altera efetivamente a estrutura
    (questões, blocos, alternativas ou use_blocks).
    title, question_skills e correct_answers não contam como estruturais.
    """
    if not isinstance(data, dict):
        return False
    if "blocks_config" in data:
        return True
    if data.get("questions_options"):
        return True
    if "num_questions" in data:
        try:
            if int(data["num_questions"]) != int(gabarito.num_questions or 0):
                return True
        except (TypeError, ValueError):
            return True
    if "use_blocks" in data:
        if bool(data["use_blocks"]) != bool(gabarito.use_blocks):
            return True
    return False


def _normalize_correct_answers_for_compare(raw: Any) -> Dict[int, Optional[str]]:
    """Normaliza mapas de gabarito para comparação estável {1: 'A', ...}."""
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            import json

            raw = json.loads(raw)
        except Exception:
            return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[int, Optional[str]] = {}
    for k, v in raw.items():
        try:
            q = int(k)
        except (TypeError, ValueError):
            continue
        if v is None:
            out[q] = None
            continue
        s = str(v).strip().upper()
        out[q] = s if s else None
    return out


def _correct_answers_storage_equal(current: Any, new_storage: Dict[str, Any]) -> bool:
    return _normalize_correct_answers_for_compare(current) == _normalize_correct_answers_for_compare(
        new_storage
    )


def _start_gabarito_recalculation(
    gabarito_id: str,
    user_id: Optional[str],
    *,
    extra: Optional[Dict[str, Any]] = None,
) -> Tuple[Any, int]:
    """
    Cria job e dispara recálculo dos AnswerSheetResult do gabarito.
    O gabarito (correct_answers) já deve estar commitado.

    Returns:
        (flask_response, status_code) — 202 em sucesso; 400/500 em erro.
    """
    results = (
        AnswerSheetResult.query.options(joinedload(AnswerSheetResult.student))
        .filter_by(gabarito_id=gabarito_id)
        .all()
    )

    job_id = str(uuid.uuid4())
    items_meta = []
    for r in results:
        st = getattr(r, "student", None)
        items_meta.append(
            {
                "student_id": str(r.student_id) if r.student_id else None,
                "student_name": getattr(st, "name", "") if st else "",
            }
        )

    create_job(
        job_id,
        len(items_meta),
        gabarito_id=str(gabarito_id),
        user_id=str(user_id) if user_id else None,
        task_ids=[],
        items_meta=items_meta if items_meta else None,
        stage_message="Recalculando resultados...",
    )

    context = get_current_tenant_context()
    city_id = str(context.city_id) if context else None
    if not city_id:
        return jsonify({"error": "Contexto de município não encontrado"}), 400

    try:
        from app.services.answer_sheet_job_store import create_answer_sheet_job
        from sqlalchemy.exc import IntegrityError

        create_answer_sheet_job(
            job_id,
            len(items_meta),
            str(gabarito_id),
            str(user_id) if user_id else None,
            [],
            city_id,
            scope_type="recalculate_gabarito",
        )
    except IntegrityError:
        db.session.rollback()
        logging.debug("Job de recálculo %s já existia na tabela (reuso)", job_id)
    except Exception as db_job_err:
        db.session.rollback()
        logging.warning(
            "Espelho DB do job de recálculo não criado (GET status pode falhar entre workers): %s",
            db_job_err,
        )

    from app.services.celery_tasks.answer_sheet_tasks import (
        recalculate_answer_sheet_results_for_gabarito,
        run_recalculate_answer_sheet_results_for_gabarito,
    )
    from app.services.progress_store import update_job
    from app.services.answer_sheet_job_store import update_answer_sheet_job

    task_id = None
    recalculated_sync = False

    def _run_sync_recalc() -> None:
        run_recalculate_answer_sheet_results_for_gabarito(
            str(gabarito_id), job_id, city_id
        )

    if any_configured_redis_tcp_unreachable():
        logging.warning(
            "Redis inacessível (pré-check TCP); recálculo síncrono para gabarito %s",
            gabarito_id,
        )
        try:
            _run_sync_recalc()
            recalculated_sync = True
        except Exception as sync_err:
            logging.error(
                "Recálculo síncrono falhou para gabarito %s: %s",
                gabarito_id,
                sync_err,
                exc_info=True,
            )
            return jsonify(
                {
                    "error": "Recálculo falhou (Redis inacessível e execução síncrona falhou).",
                    "details": str(sync_err),
                    "job_id": job_id,
                }
            ), 500
    else:
        try:
            task = recalculate_answer_sheet_results_for_gabarito.apply_async(
                args=[str(gabarito_id), job_id, city_id],
                ignore_result=True,
            )
            task_id = task.id
            update_job(job_id, {"task_ids": [task.id]})
            try:
                update_answer_sheet_job(job_id, {"task_ids": [task.id]})
            except Exception as upd_db_err:
                logging.debug(
                    "Não foi possível gravar task_ids no job DB %s: %s",
                    job_id,
                    upd_db_err,
                )
        except Exception as enqueue_err:
            logging.warning(
                "Fila Celery indisponível (%s); executando recálculo síncrono",
                enqueue_err,
            )
            try:
                _run_sync_recalc()
                recalculated_sync = True
            except Exception as sync_err:
                logging.error(
                    "Recálculo síncrono falhou para gabarito %s: %s",
                    gabarito_id,
                    sync_err,
                    exc_info=True,
                )
                return jsonify(
                    {
                        "error": "Recálculo falhou (Celery indisponível e execução síncrona falhou).",
                        "details": str(sync_err),
                        "job_id": job_id,
                    }
                ), 500

    payload: Dict[str, Any] = {
        "status": "completed" if recalculated_sync else "processing",
        "job_id": job_id,
        "task_id": task_id,
        "gabarito_id": str(gabarito_id),
        "polling_url": f"/answer-sheets/recalculate-jobs/{job_id}/status",
        "recalculated_sync": recalculated_sync,
    }
    if extra:
        payload.update(extra)
    return jsonify(payload), 202


def _is_skills_only_structure_payload(
    data: Dict,
    gabarito: Optional["AnswerSheetGabarito"] = None,
) -> bool:
    """
    True se o body altera efetivamente apenas question_skills
    (title e correct_answers opcionais podem coexistir; não são estruturais).
    Campos estruturais iguais aos valores atuais do gabarito são ignorados
    (ex.: form que reenvia num_questions sem mudar).
    """
    if not isinstance(data, dict) or "question_skills" not in data:
        return False

    if gabarito is not None:
        return not _has_structural_structure_changes(data, gabarito)

    if "blocks_config" in data:
        return False
    if data.get("questions_options"):
        return False
    return not any(k in data for k in _STRUCTURE_EDIT_STRUCTURAL_KEYS)


def _parse_question_skills_updates(question_skills_raw: Dict) -> Dict[int, List[str]]:
    """
    Mapa de atualizações explícitas de skills por questão.
    Inclui questões com lista vazia (limpa skills). Códigos/UUIDs inválidos viram [].
    """
    if not isinstance(question_skills_raw, dict):
        return {}
    updates: Dict[int, List[str]] = {}
    for q_key, values in question_skills_raw.items():
        try:
            q_num = int(q_key)
        except (ValueError, TypeError):
            continue
        if not isinstance(values, list):
            values = [values] if values is not None else []
        resolved = _resolve_question_skills_to_ids({str(q_num): values})
        updates[q_num] = list(resolved.get(q_num, []))
    return updates


def _apply_skills_patch_to_blocks_config(
    blocks_config: Optional[Dict],
    question_skills_raw: Dict,
) -> Tuple[Dict, bool]:
    """
    Atualiza apenas a chave skills nas questões da topology existente (merge parcial).
    Questões omitidas no payload mantêm as skills atuais.
    Retorna (novo_blocks_config, houve_alteracao).
    """
    import copy

    new_bc = copy.deepcopy(blocks_config) if blocks_config else {}
    topology = new_bc.get("topology") or {}
    blocks = topology.get("blocks") or []
    if not blocks:
        raise ValueError("Gabarito sem topology; não é possível atualizar habilidades")

    updates = _parse_question_skills_updates(question_skills_raw)
    if not updates:
        return new_bc, False

    changed = False
    for block in blocks:
        for q in block.get("questions") or []:
            try:
                q_num = int(q.get("q"))
            except (TypeError, ValueError):
                continue
            if q_num not in updates:
                continue
            new_skills = updates[q_num]
            old_skills = [str(s) for s in (q.get("skills") or []) if s]
            if old_skills != new_skills:
                q["skills"] = new_skills
                changed = True
            elif "skills" not in q:
                q["skills"] = new_skills
                changed = True

    new_bc["topology"] = topology
    return new_bc, changed


def _generate_complete_structure(num_questions: int, use_blocks: bool,
                                 blocks_config: Dict, questions_options: Dict = None,
                                 question_skills: Optional[Dict[int, List[str]]] = None) -> Dict:
    """
    Gera estrutura completa de questões e alternativas por bloco.
    question_skills: opcional, mapa número da questão -> lista de IDs (UUID) de Skill;
    cada questão na topology recebe a chave "skills" com essa lista.
    Formato (será salvo em blocks_config['topology']):
    {
        "blocks": [
            {
                "block_id": 1,
                "questions": [
                    {"q": 1, "alternatives": ["A", "B"], "skills": ["uuid1", "uuid2"]},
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
    
    # Estrutura topology (apenas blocks)
    topology = {}
    
    # ✅ SEMPRE verificar blocos personalizados primeiro (independente de use_blocks)
    custom_blocks = blocks_config.get('blocks', [])
    
    if custom_blocks:
        # ✅ Blocos personalizados: subject_id obrigatório, subject_name opcional (resolvido do Subject se faltar)
        from app.models.subject import Subject
        blocks = []
        for block_def in custom_blocks:
            block_id = block_def.get('block_id')
            subject_id = block_def.get('subject_id')
            subject_name = block_def.get('subject_name')
            if not subject_name and subject_id:
                subject_obj = Subject.query.get(str(subject_id))
                if subject_obj and getattr(subject_obj, 'name', None):
                    subject_name = subject_obj.name
            start_q = block_def.get('start_question')
            end_q = block_def.get('end_question')
            
            questions = []
            for q_num in range(start_q, end_q + 1):
                alternatives = questions_map.get(q_num, ['A', 'B', 'C', 'D'])
                q_dict = {"q": q_num, "alternatives": alternatives}
                if question_skills is not None:
                    q_dict["skills"] = list(question_skills.get(q_num, []))
                questions.append(q_dict)
            
            blocks.append({
                "block_id": block_id,
                "subject_id": str(subject_id) if subject_id else None,
                "subject_name": subject_name,
                "questions": questions
            })
        
        topology["blocks"] = blocks
    elif use_blocks:
        # ✅ Distribuição automática por blocos numerados
        num_blocks = blocks_config.get('num_blocks', 1)
        questions_per_block = blocks_config.get('questions_per_block', 12)
        
        blocks = []
        for block_num in range(1, num_blocks + 1):
            start_question = (block_num - 1) * questions_per_block + 1
            end_question = min(block_num * questions_per_block, num_questions)
            
            questions = []
            for q_num in range(start_question, end_question + 1):
                alternatives = questions_map.get(q_num, ['A', 'B', 'C', 'D'])
                q_dict = {"q": q_num, "alternatives": alternatives}
                if question_skills is not None:
                    q_dict["skills"] = list(question_skills.get(q_num, []))
                questions.append(q_dict)
            
            blocks.append({
                "block_id": block_num,
                "questions": questions
            })
        
        topology["blocks"] = blocks
    else:
        # ✅ Sem blocos: um único bloco com todas questões
        questions = []
        for q_num in range(1, num_questions + 1):
            alternatives = questions_map.get(q_num, ['A', 'B', 'C', 'D'])
            q_dict = {"q": q_num, "alternatives": alternatives}
            if question_skills is not None:
                q_dict["skills"] = list(question_skills.get(q_num, []))
            questions.append(q_dict)
        
        topology["blocks"] = [{
            "block_id": 1,
            "questions": questions
        }]
    
    return topology


@bp.route('/create-gabaritos', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def create_gabarito_only():
    """
    Cria e salva apenas a definição do cartão resposta (template) na tabela answer_sheet_gabaritos.
    Não gera PDFs; o escopo (estado, município, escolas, séries, turmas) é definido na hora de gerar (POST /generate).

    Body:
        title, num_questions, correct_answers, use_blocks, blocks_config,
        questions_options (opcional), question_skills (opcional), test_id (opcional), test_data (opcional, ex: institution),
        grade_ids (opcional) ou grades (opcional): séries aplicáveis ao cartão (1..N).

    O registro é salvo no schema da cidade do tenant (city_xxx.answer_sheet_gabaritos).
    Campos MinIO (minio_url, etc.) permanecem NULL até uma geração via POST /generate.
    Se grade_ids/grades não vierem aqui, serão gravados no POST /generate.

    Returns:
        201: { "gabarito_id": "uuid", "title": "...", "num_questions": N }
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json()
        if not data:
            return jsonify({"error": "Dados não fornecidos"}), 400

        num_questions = data.get('num_questions')
        correct_answers = data.get('correct_answers')
        test_data = data.get('test_data', {})
        title = data.get('title', test_data.get('title', 'Cartão Resposta'))

        if not num_questions or num_questions <= 0:
            return jsonify({"error": "num_questions deve ser maior que 0"}), 400
        if num_questions > 88:
            return jsonify({
                "error": (
                    f"Total de {num_questions} questões excede o máximo de 88 "
                    "(4 blocos × 22 questões)."
                )
            }), 400
        if not correct_answers:
            return jsonify({"error": "correct_answers é obrigatório"}), 400

        use_blocks = data.get('use_blocks', False)
        blocks_config = data.get('blocks_config', {}).copy() if data.get('blocks_config') else {}

        custom_blocks = blocks_config.get('blocks', [])
        if custom_blocks:
            validation_error = _validate_blocks_config(
                custom_blocks, num_questions, max_per_block=22, max_total=88
            )
            if validation_error:
                return jsonify({"error": validation_error}), 400
            blocks_config['num_blocks'] = len(custom_blocks)
            blocks_config['questions_per_block'] = custom_blocks[0].get('questions_count', 12) if custom_blocks else 12
            blocks_config['use_blocks'] = use_blocks
            blocks_config['separate_by_subject'] = not use_blocks
        elif use_blocks:
            blocks_config.setdefault('num_blocks', 1)
            blocks_config.setdefault('questions_per_block', 12)
            if int(blocks_config.get('num_blocks') or 0) > 4 or int(blocks_config.get('questions_per_block') or 0) > 22:
                return jsonify({
                    "error": "Cada bloco cabe no máximo 22 questões, em até 4 blocos (88 no total)."
                }), 400
            blocks_config['use_blocks'] = True
            blocks_config['separate_by_subject'] = False
        else:
            if num_questions > 22:
                return jsonify({
                    "error": (
                        "Um bloco único cabe 22 questões. Divida em blocos de até 22 "
                        "(máximo 4 blocos, 88 questões)."
                    )
                }), 400
            blocks_config['use_blocks'] = False
            blocks_config['num_blocks'] = 1
            blocks_config['questions_per_block'] = num_questions
            blocks_config['separate_by_subject'] = False

        questions_options = data.get('questions_options', {})
        question_skills_raw = data.get('question_skills', {})
        question_skills_ids = _resolve_question_skills_to_ids(question_skills_raw)
        complete_structure = _generate_complete_structure(
            num_questions=num_questions,
            use_blocks=use_blocks,
            blocks_config=blocks_config,
            questions_options=questions_options,
            question_skills=question_skills_ids if question_skills_ids else None
        )
        blocks_config['topology'] = complete_structure

        from app.services.cartao_resposta.gabarito_grades import (
            apply_grades_to_gabarito,
            merge_grade_sources,
            get_gabarito_grades,
        )

        available_to_municipality, available_from, availability_err = resolve_availability_for_create(
            data, user
        )
        if availability_err:
            return jsonify({"error": availability_err}), 400

        gabarito = AnswerSheetGabarito(
            test_id=str(data.get('test_id')) if data.get('test_id') else None,
            class_id=None,
            grade_id=None,
            num_questions=num_questions,
            use_blocks=use_blocks,
            blocks_config=blocks_config,
            correct_answers=correct_answers,
            title=title,
            created_by=str(user['id']) if user.get('id') else None,
            scope_type=None,
            school_id=None,
            school_name=None,
            municipality=None,
            state=None,
            grade_name=None,
            grades=None,
            institution=test_data.get('institution', '') or '',
            available_to_municipality=available_to_municipality,
            available_from=available_from,
        )
        grades_payload = merge_grade_sources(
            payload_grade_ids=data.get("grade_ids") or data.get("grade_id"),
            payload_grades=data.get("grades") or test_data.get("grades"),
        )
        from app.services.cartao_resposta.answer_sheet_audience import (
            GenerationAudienceError,
            validate_gabarito_grades,
        )

        try:
            validate_gabarito_grades(grades_payload)
        except GenerationAudienceError as err:
            return jsonify({"error": err.message, "error_code": err.code}), 400
        if grades_payload:
            apply_grades_to_gabarito(gabarito, grades_payload)
        db.session.add(gabarito)
        db.session.commit()
        gabarito_id = str(gabarito.id)

        try:
            from app.services.cartao_resposta.coordinate_generator import CoordinateGenerator
            coord_generator = CoordinateGenerator()
            coordinates = coord_generator.generate_coordinates(
                num_questions=num_questions,
                use_blocks=use_blocks,
                blocks_config=blocks_config,
                questions_options=questions_options
            )
            gabarito.coordinates = coordinates
            db.session.commit()
        except Exception as e:
            logging.warning(f"[create-gabaritos] Erro ao gerar coordenadas: {str(e)}")

        return jsonify({
            'gabarito_id': gabarito_id,
            'title': title,
            'num_questions': num_questions,
            'grades': get_gabarito_grades(gabarito),
            'grade_id': str(gabarito.grade_id) if gabarito.grade_id else None,
            'grade_name': gabarito.grade_name,
            **municipality_availability_payload(gabarito),
        }), 201

    except Exception as e:
        db.session.rollback()
        logging.error(f"[create-gabaritos] Erro: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@bp.route('/generate', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def generate_answer_sheets():
    """
    Gera cartões resposta de forma INTELIGENTE e HIERÁRQUICA.

    Dois modos:
    - Com gabarito_id: gera PDFs a partir de um cartão já criado (POST /create-gabaritos).
      Body deve ter gabarito_id + filtros de escopo (school_ids, grade_ids, class_ids). Permite regerar (sobrescreve MinIO).
    - Sem gabarito_id: cria um novo gabarito e gera PDFs (fluxo legado). Body completo como abaixo.

    Escopo em cascata (município vem do tenant). Filtros opcionais restringem o conjunto:
    - Nenhum filtro → todas as escolas, séries e turmas do município.
    - school_ids → todas as séries e turmas dessas escolas.
    - school_ids + grade_ids → turmas dessas séries nessas escolas.
    - school_ids + grade_ids + class_ids → apenas essas turmas (ou só class_ids = essas turmas no município).
    Aceita também no singular (retrocompat): class_id, grade_id, school_id.
    
    Body (sem gabarito_id):
        {
            "title": "Avaliação de Português",
            "num_questions": 48,
            "use_blocks": true,
            "blocks_config": {...},
            "correct_answers": {...},
            "questions_options": {...},
            "question_skills": {"1": ["EF01LP01", "uuid-opcional"], "2": ["code2"]},  // opcional; códigos ou IDs de Skill por questão
            "test_data": {...},
            "test_id": "uuid" (opcional),
            
            "school_ids": ["uuid-escola1", "uuid-escola2"],  // opcional; vazio = todas do município
            "grade_ids": ["uuid-serie1", "uuid-serie2"],     // opcional; vazio = todas as séries
            "class_ids": ["uuid-turma1", "uuid-turma2"]     // opcional; vazio = todas as turmas
            // Retrocompat: class_id, grade_id, school_id (singular) também aceitos
        }
    
    Returns (202 Accepted):
        {
            "status": "processing",
            "job_id": "uuid",
            "gabarito_id": "uuid",
            "scope_type": "class|grade|school",
            "total_classes": N,
            "total_students": M,
            "tasks": [
                {"class_id": "...", "class_name": "A", "task_id": "..."},
                ...
            ],
            "polling_url": "/answer-sheets/jobs/{job_id}/status"
        }
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        data = request.get_json()
        if not data:
            return jsonify({"error": "Dados não fornecidos"}), 400

        allowed_pdf_modes = ('per_student', 'per_class', 'both')
        if 'pdf_mode' not in data or data.get('pdf_mode') is None:
            pdf_mode = 'per_student'
        else:
            pdf_mode = data.get('pdf_mode')
            if not isinstance(pdf_mode, str) or pdf_mode.strip() not in allowed_pdf_modes:
                return jsonify({
                    "error": "pdf_mode inválido. Use per_student, per_class ou both.",
                }), 400
            pdf_mode = pdf_mode.strip()

        from app.decorators.tenant_required import get_current_tenant_context
        context_scope = get_current_tenant_context()
        city_id_scope = context_scope.city_id if context_scope else None
        if not city_id_scope:
            return jsonify({"error": "Contexto de município não encontrado"}), 400

        def _norm_list(key_plural, key_singular):
            raw = data.get(key_plural)
            if raw is not None and isinstance(raw, list):
                return [str(x).strip() for x in raw if x]
            single = (data.get(key_singular) or '').strip() or None
            return [single] if single else []

        school_ids = _norm_list('school_ids', 'school_id')
        grade_ids = _norm_list('grade_ids', 'grade_id')
        class_ids_param = _norm_list('class_ids', 'class_id')
        subturma_ids_param = _norm_list('subturma_ids', 'subturma_id')

        from app.services.cartao_resposta.answer_sheet_audience import (
            GenerationAudienceError,
            adap_series_label,
            check_generation_request,
            gabarito_adap_level,
            resolve_generation_subturmas,
            slice_students_query,
        )
        from app.services.special_education import (
            is_adap_education_stage,
            support_level_from_exact_grade_name,
        )

        def _without_special_classes(classes):
            """Tira turmas de série Suporte N / etapa Educação Especial (modelo antigo)."""
            grade_ids_set = {c.grade_id for c in classes if c.grade_id}
            special = {
                g.id for g in (Grade.query.filter(Grade.id.in_(list(grade_ids_set))).all() if grade_ids_set else [])
                if is_adap_education_stage(g.education_stage_id)
                or support_level_from_exact_grade_name(g.name) is not None
            }
            return [c for c in classes if c.grade_id not in special]

        def _audience_error(err):
            return jsonify({"error": err.message, "error_code": err.code, "details": err.details}), 400

        def _adap_seed_kwargs(slices):
            students_by_class = {
                s.class_id: slice_students_query(s.class_obj.id, s.subturma_id)
                .order_by(Student.name.asc(), Student.id.asc())
                .all()
                for s in slices
            }
            return {
                'students_by_class': students_by_class,
                'class_labels': {s.class_id: s.label for s in slices},
            }

        # ========== MODO: Gerar a partir de gabarito já criado (POST /create-gabaritos) ==========
        existing_gabarito_id = (data.get('gabarito_id') or '').strip() or None
        if existing_gabarito_id:
            gabarito = AnswerSheetGabarito.query.get(existing_gabarito_id)
            if not gabarito:
                return jsonify({"error": "Gabarito não encontrado"}), 404
            if not user_can_access_municipality_content(user, gabarito):
                return unavailable_to_municipality_response()
            if not _user_can_read_gabarito(user, gabarito):
                return jsonify({"error": "Você não tem permissão para usar este gabarito"}), 403

            # Série Suporte N do gabarito = ADAP N: só subturmas desse nível.
            adap_level = gabarito_adap_level(gabarito)
            adap_slices = []
            try:
                check_generation_request(
                    adap_level, subturma_ids=subturma_ids_param, class_ids=class_ids_param
                )
                if adap_level is not None:
                    adap_slices = resolve_generation_subturmas(
                        subturma_ids_param,
                        city_id=city_id_scope,
                        school_ids=school_ids,
                        grade_ids=grade_ids,
                        expected_level=adap_level,
                    )
            except GenerationAudienceError as err:
                return _audience_error(err)

            school_ids_scope = school_ids
            grade_ids_scope = grade_ids
            class_ids_scope = class_ids_param

            if adap_slices:
                classes_to_generate = [s.class_obj for s in adap_slices]
            else:
                school_ids_city_subq = db.session.query(School.id).filter(
                    School.city_id == city_id_scope
                ).subquery()
                q = Class.query.filter(Class.school_id.in_(school_ids_city_subq))
                if school_ids_scope:
                    schools_in_city = db.session.query(School.id).filter(
                        School.id.in_(school_ids_scope),
                        School.city_id == city_id_scope
                    ).all()
                    valid_school_ids = [s[0] for s in schools_in_city]
                    if len(valid_school_ids) != len(school_ids_scope):
                        return jsonify({"error": "Uma ou mais escolas não pertencem ao município ou não existem"}), 400
                    q = q.filter(Class.school_id.in_(valid_school_ids))
                if grade_ids_scope:
                    q = q.filter(Class.grade_id.in_(grade_ids_scope))
                if class_ids_scope:
                    q = q.filter(Class.id.in_(class_ids_scope))
                # Turmas antigas de série Suporte N não entram no cartão.
                classes_to_generate = _without_special_classes(q.all())
            if not classes_to_generate:
                return jsonify({"error": "Nenhuma turma encontrada com os filtros informados"}), 400

            if adap_slices:
                scope_type = 'class' if len(adap_slices) == 1 else 'city'
            elif len(classes_to_generate) == 1 and class_ids_scope:
                scope_type = 'class'
            elif grade_ids_scope and not class_ids_scope and len(school_ids_scope) <= 1:
                scope_type = 'grade'
            elif school_ids_scope and len(school_ids_scope) == 1 and not grade_ids_scope and not class_ids_scope:
                scope_type = 'school'
            else:
                scope_type = 'city'

            if user['role'] == 'professor':
                from app.models.teacher import Teacher
                from app.models.teacherClass import TeacherClass
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    allowed = set(
                        tc.class_id for tc in
                        TeacherClass.query.filter_by(teacher_id=teacher.id).filter(
                            TeacherClass.class_id.in_([c.id for c in classes_to_generate])
                        ).all()
                    )
                    if len(allowed) != len(classes_to_generate):
                        return jsonify({"error": "Você não tem acesso a uma ou mais turmas selecionadas"}), 403

            # Bloquear geração se nenhuma turma tiver alunos (evita job Celery em loop de retry)
            if adap_slices:
                total_students_check = sum(s.students_count for s in adap_slices)
            else:
                for cls in classes_to_generate:
                    db.session.refresh(cls)
                total_students_check = sum(
                    len(cls.students) if cls.students else 0 for cls in classes_to_generate
                )
            if total_students_check == 0:
                return jsonify({
                    "error": "Não há alunos na(s) turma(s) selecionada(s)",
                    "error_code": "no_students",
                    "classes": [
                        {"class_id": str(c.id), "class_name": c.name}
                        for c in classes_to_generate
                    ],
                }), 400

            from app.services.cartao_resposta.gabarito_grades import (
                apply_grades_to_gabarito,
                merge_grade_sources,
                get_gabarito_grades,
            )

            municipality_for_pdf = gabarito.municipality or ''
            state_for_pdf = gabarito.state or ''
            if not municipality_for_pdf or not state_for_pdf:
                city_obj = City.query.get(city_id_scope)
                if city_obj:
                    if not municipality_for_pdf:
                        municipality_for_pdf = city_obj.name or ''
                    if not state_for_pdf:
                        state_for_pdf = city_obj.state or ''

            # Persistir séries aplicáveis (payload e/ou turmas da geração). Nunca usar title.
            # Gabarito ADAP mantém a série Suporte N do cadastro.
            grades_resolved = None if adap_level is not None else merge_grade_sources(
                payload_grade_ids=grade_ids_scope or data.get("grade_ids") or data.get("grade_id"),
                payload_grades=data.get("grades") or (data.get("test_data") or {}).get("grades"),
                classes=classes_to_generate,
            )
            if grades_resolved or adap_level is not None:
                if grades_resolved:
                    apply_grades_to_gabarito(gabarito, grades_resolved)
                gabarito.scope_type = scope_type
                if not gabarito.municipality:
                    gabarito.municipality = municipality_for_pdf or None
                if not gabarito.state:
                    gabarito.state = state_for_pdf or None
                db.session.commit()

            grades_now = get_gabarito_grades(gabarito)
            if adap_level is not None:
                grade_name_for_pdf = adap_series_label(adap_level)
            else:
                grade_name_for_pdf = (
                    grades_now[0]["name"] if len(grades_now) == 1 else ""
                ) or (gabarito.grade_name or "")

            test_data_complete = {
                'id': gabarito.test_id,
                'title': gabarito.title or 'Cartão Resposta',
                'municipality': municipality_for_pdf,
                'state': state_for_pdf,
                'grade_name': grade_name_for_pdf,
                'grades': grades_now,
                'department': data.get('test_data', {}).get('department', ''),
                'institution': gabarito.institution or '',
            }
            # Extrair questions_options do blocks_config do gabarito (topology.blocks[].questions[].q + alternatives)
            questions_options_from_gabarito = {}
            for b in (gabarito.blocks_config or {}).get('topology', {}).get('blocks', []):
                for qq in b.get('questions', []):
                    q = qq.get('q')
                    a = qq.get('alternatives', ['A', 'B', 'C', 'D'])
                    if q is not None:
                        questions_options_from_gabarito[q] = a
            class_ids = [str(c.id) for c in classes_to_generate]
            job_id = str(uuid.uuid4())
            # Diretório compartilhado entre workers: /app/tmp/... (Docker) ou /tmp/... (dev)
            answer_sheets_base = _answer_sheets_tmp_base()
            base_output_dir = os.path.join(answer_sheets_base, job_id)
            os.makedirs(base_output_dir, exist_ok=True)

            # ========================================================================
            # OTIMIZADO: 1 Task Batch Única (Celery se houver worker; senão thread local)
            # HTTP 202 imediato — usuário pode sair da página e voltar pelo job_id
            # ========================================================================
            batch_kwargs = {
                "gabarito_ids": [existing_gabarito_id],
                "city_id": city_id_scope,
                "num_questions": gabarito.num_questions,
                "correct_answers": gabarito.correct_answers,
                "test_data": test_data_complete,
                "use_blocks": gabarito.use_blocks,
                "blocks_config": gabarito.blocks_config or {},
                "questions_options": questions_options_from_gabarito,
                "scope": scope_type,
                "class_ids": class_ids,
                "pdf_mode": pdf_mode,
            }
            if adap_slices:
                batch_kwargs["subturma_ids"] = [s.subturma_id for s in adap_slices]

            # Placeholder de task_id até o dispatch (job/DB precisam existir antes da thread).
            pending_task_id = f"pending-{job_id}"
            create_answer_sheet_job(
                job_id=job_id,
                total=len(classes_to_generate),
                gabarito_id=existing_gabarito_id,
                user_id=str(user['id']),
                task_ids=[pending_task_id],
                city_id=city_id_scope,
                scope_type=scope_type,
            )
            if not adap_slices:
                for cls in classes_to_generate:
                    db.session.refresh(cls)
            seed_answer_sheet_progress_job(
                job_id=job_id,
                classes_to_generate=classes_to_generate,
                gabarito_id=existing_gabarito_id,
                user_id=str(user['id']),
                task_ids=[pending_task_id],
                **(_adap_seed_kwargs(adap_slices) if adap_slices else {}),
            )
            gabarito.last_generation_job_id = job_id
            db.session.commit()

            task_id, exec_mode = _dispatch_answer_sheet_batch(
                job_id=job_id, task_kwargs=batch_kwargs
            )
            try:
                update_answer_sheet_job(job_id, {"task_ids": [task_id]})
            except Exception:
                pass
            try:
                from app.services.progress_store import update_job as _upd_prog
                _upd_prog(job_id, {"task_ids": [task_id]})
            except Exception:
                pass

            if adap_slices:
                total_students = sum(s.students_count for s in adap_slices)
                labels = {s.class_id: s.label for s in adap_slices}
            else:
                total_students = 0
                for cls in classes_to_generate:
                    db.session.refresh(cls)
                    total_students += len(cls.students) if cls.students else 0
                labels = {}

            return jsonify({
                'status': 'processing',
                'job_id': job_id,
                'task_id': task_id,
                'execution_mode': exec_mode,
                'gabarito_id': existing_gabarito_id,
                'scope_type': scope_type,
                'publico': 'adap' if adap_slices else 'regular',
                'total_classes': len(classes_to_generate),
                'total_students': total_students,
                'note': (
                    'Geração em background. Pode sair da página e acompanhar depois '
                    'via polling_url / listagem de jobs do gabarito. '
                    'Números de alunos e turmas são estimativas até o status completar.'
                ),
                'tasks': [
                    {'class_id': str(c.id), 'class_name': labels.get(str(c.id)) or c.name, 'status': 'pending'}
                    for c in classes_to_generate
                ],
                'polling_url': f"/answer-sheets/jobs/{job_id}/status"
            }), 202
        # ========== FIM MODO gabarito_id ==========

        # ✅ 1. VALIDAR CAMPOS OBRIGATÓRIOS (fluxo: criar novo gabarito + gerar)
        num_questions = data.get('num_questions')
        correct_answers = data.get('correct_answers')
        test_data = data.get('test_data', {})
        title = data.get('title', test_data.get('title', 'Cartão Resposta'))

        if not num_questions or num_questions <= 0:
            return jsonify({"error": "num_questions deve ser maior que 0"}), 400
        if not correct_answers:
            return jsonify({"error": "correct_answers é obrigatório"}), 400

        # Cartão de Educação Especial (ADAP) só pelo cadastro + geração com gabarito_id.
        from app.services.cartao_resposta.gabarito_grades import merge_grade_sources as _merge_grades

        legacy_grades = _merge_grades(
            payload_grade_ids=grade_ids or data.get("grade_ids") or data.get("grade_id"),
            payload_grades=data.get("grades") or test_data.get("grades"),
        )
        from app.services.cartao_resposta.answer_sheet_audience import validate_gabarito_grades

        try:
            legacy_adap = validate_gabarito_grades(legacy_grades) is not None
        except GenerationAudienceError:
            legacy_adap = True
        if subturma_ids_param or legacy_adap:
            return jsonify({
                "error": "Cartão de Educação Especial (ADAP): cadastre o gabarito com a série ADAP e gere pela tela Gerar.",
                "error_code": "adap_requer_cadastro",
            }), 400

        # ✅ 2. DETERMINAR ESCOPO (cascata: município → escolas → séries → turmas)
        class_ids = class_ids_param

        # Base: turmas do município (escolas da cidade)
        school_ids_city_subq = db.session.query(School.id).filter(
            School.city_id == city_id_scope
        ).subquery()
        q = Class.query.filter(Class.school_id.in_(school_ids_city_subq))

        # Filtro por escolas: só turmas dessas escolas (e validar que escolas são do município)
        if school_ids:
            schools_in_city = db.session.query(School.id).filter(
                School.id.in_(school_ids),
                School.city_id == city_id_scope
            ).all()
            valid_school_ids = [s[0] for s in schools_in_city]
            if len(valid_school_ids) != len(school_ids):
                return jsonify({"error": "Uma ou mais escolas não pertencem ao município ou não existem"}), 400
            q = q.filter(Class.school_id.in_(valid_school_ids))

        # Filtro por séries
        if grade_ids:
            q = q.filter(Class.grade_id.in_(grade_ids))

        # Filtro por turmas (restringe às turmas enviadas)
        if class_ids:
            q = q.filter(Class.id.in_(class_ids))

        # Turmas antigas de série Suporte N não entram no cartão.
        classes_to_generate = _without_special_classes(q.all())

        if not classes_to_generate:
            return jsonify({"error": "Nenhuma turma encontrada com os filtros informados"}), 400

        # Bloquear geração se nenhuma turma tiver alunos (evita job Celery em loop de retry)
        for cls in classes_to_generate:
            db.session.refresh(cls)
        total_students_check = sum(
            len(cls.students) if cls.students else 0 for cls in classes_to_generate
        )
        if total_students_check == 0:
            return jsonify({
                "error": "Não há alunos na(s) turma(s) selecionada(s)",
                "error_code": "no_students",
                "classes": [
                    {"class_id": str(c.id), "class_name": c.name}
                    for c in classes_to_generate
                ],
            }), 400

        # Derivar scope_type para resposta/listagem
        if len(classes_to_generate) == 1 and class_ids:
            scope_type = 'class'
        elif grade_ids and not class_ids and len(school_ids) <= 1:
            scope_type = 'grade'
        elif school_ids and len(school_ids) == 1 and not grade_ids and not class_ids:
            scope_type = 'school'
        else:
            scope_type = 'city'

        # Permissão professor: deve ter acesso a todas as turmas selecionadas
        if user['role'] == 'professor':
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass
            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if teacher:
                allowed = set(
                    tc.class_id for tc in
                    TeacherClass.query.filter_by(teacher_id=teacher.id).filter(
                        TeacherClass.class_id.in_([c.id for c in classes_to_generate])
                    ).all()
                )
                if len(allowed) != len(classes_to_generate):
                    return jsonify({"error": "Você não tem acesso a uma ou mais turmas selecionadas"}), 403

        logging.info(f"[ROTA] ✅ Escopo determinado: {scope_type}, {len(classes_to_generate)} turma(s)")
        
        # ✅ 3. PREPARAR CONFIGURAÇÃO DE BLOCOS
        use_blocks = data.get('use_blocks', False)
        blocks_config = data.get('blocks_config', {})
        
        # ✅ SEMPRE verificar se há blocos personalizados (independente de use_blocks)
        custom_blocks = blocks_config.get('blocks', [])
        
        if custom_blocks:
            # Validar blocos personalizados (disciplinas)
            validation_error = _validate_blocks_config(custom_blocks, num_questions)
            if validation_error:
                return jsonify({"error": validation_error}), 400
            
            # Adicionar campos necessários no nível raiz
            blocks_config['num_blocks'] = len(custom_blocks)
            blocks_config['questions_per_block'] = custom_blocks[0].get('questions_count', 12) if custom_blocks else 12
            blocks_config['use_blocks'] = use_blocks
            blocks_config['separate_by_subject'] = not use_blocks  # true quando usa disciplinas
            
            logging.info(f"[ROTA] ✅ Blocos personalizados: {len(custom_blocks)} blocos, use_blocks={use_blocks}")
        elif use_blocks:
            # Distribuição automática por blocos numerados
            if 'num_blocks' not in blocks_config:
                blocks_config['num_blocks'] = 1
            if 'questions_per_block' not in blocks_config:
                blocks_config['questions_per_block'] = 12
            blocks_config['use_blocks'] = True
            blocks_config['separate_by_subject'] = False
            
            logging.info(f"[ROTA] ✅ Distribuição automática: {blocks_config['num_blocks']} blocos")
        else:
            # Sem blocos - um único bloco com todas as questões
            blocks_config['use_blocks'] = False
            blocks_config['num_blocks'] = 1
            blocks_config['questions_per_block'] = num_questions
            blocks_config['separate_by_subject'] = False
        
        # ✅ 4. GERAR ESTRUTURA COMPLETA (topology) + skills por questão
        questions_options = data.get('questions_options', {})
        question_skills_raw = data.get('question_skills', {})
        question_skills_ids = _resolve_question_skills_to_ids(question_skills_raw)
        complete_structure = _generate_complete_structure(
            num_questions=num_questions,
            use_blocks=use_blocks,
            blocks_config=blocks_config,
            questions_options=questions_options,
            question_skills=question_skills_ids if question_skills_ids else None
        )
        blocks_config['topology'] = complete_structure
        
        logging.info(f"[ROTA] ✅ Estrutura de blocos preparada")
        
        # ✅ 5. CRIAR 1 ÚNICO GABARITO PARA TODAS AS TURMAS
        from app.services.cartao_resposta.gabarito_grades import (
            apply_grades_to_gabarito,
            merge_grade_sources,
            get_gabarito_grades,
        )

        school_id_for_gabarito = None
        school_name = ''

        municipality_for_gabarito = test_data.get('municipality', '') or ''
        state_for_gabarito = test_data.get('state', '') or ''

        if scope_type == 'city':
            # Município inteiro: série(s) vêm de grade_ids/turmas (não do title)
            if not municipality_for_gabarito or not state_for_gabarito:
                from app.decorators.tenant_required import get_current_tenant_context
                ctx = get_current_tenant_context()
                if ctx and ctx.city_id:
                    city_obj = City.query.get(ctx.city_id)
                    if city_obj:
                        if not municipality_for_gabarito:
                            municipality_for_gabarito = city_obj.name or ''
                        if not state_for_gabarito:
                            state_for_gabarito = city_obj.state or ''
        elif classes_to_generate:
            first_class = classes_to_generate[0]
            if first_class.school_id:
                school_id_for_gabarito = first_class.school_id
                if first_class.school:
                    school_name = first_class.school.name or ''
                    if (not municipality_for_gabarito or not state_for_gabarito) and first_class.school.city:
                        if not municipality_for_gabarito:
                            municipality_for_gabarito = first_class.school.city.name or ''
                        if not state_for_gabarito:
                            state_for_gabarito = first_class.school.city.state or ''

        grades_for_gabarito = merge_grade_sources(
            payload_grade_ids=grade_ids or data.get("grade_ids") or data.get("grade_id"),
            payload_grades=data.get("grades") or test_data.get("grades"),
            classes=classes_to_generate,
        )

        available_to_municipality, available_from, availability_err = resolve_availability_for_create(
            data, user
        )
        if availability_err:
            return jsonify({"error": availability_err}), 400

        gabarito = AnswerSheetGabarito(
            test_id=str(data.get('test_id')) if data.get('test_id') else None,
            class_id=str(classes_to_generate[0].id) if scope_type == 'class' and len(classes_to_generate) == 1 else None,
            grade_id=None,
            num_questions=num_questions,
            use_blocks=use_blocks,
            blocks_config=blocks_config,
            correct_answers=correct_answers,
            title=title,
            created_by=str(user['id']) if user.get('id') else None,
            scope_type=scope_type,
            school_id=str(school_id_for_gabarito) if school_id_for_gabarito else None,
            school_name=school_name,
            municipality=municipality_for_gabarito,
            state=state_for_gabarito,
            grade_name=None,
            grades=None,
            institution=test_data.get('institution', ''),
            available_to_municipality=available_to_municipality,
            available_from=available_from,
        )
        if grades_for_gabarito:
            apply_grades_to_gabarito(gabarito, grades_for_gabarito)
        db.session.add(gabarito)
        db.session.commit()
        gabarito_id = str(gabarito.id)
        grades_now = get_gabarito_grades(gabarito)
        grade_name_for_gabarito = grades_now[0]["name"] if len(grades_now) == 1 else ""
        
        logging.info(f"[ROTA] ✅ Gabarito criado: {gabarito_id} (scope: {scope_type})")
        
        # ✅ 6. GERAR COORDENADAS
        try:
            from app.services.cartao_resposta.coordinate_generator import CoordinateGenerator
            
            coord_generator = CoordinateGenerator()
            coordinates = coord_generator.generate_coordinates(
                num_questions=num_questions,
                use_blocks=use_blocks,
                blocks_config=blocks_config,
                questions_options=questions_options
            )
            
            gabarito.coordinates = coordinates
            db.session.commit()
            logging.info(f"[ROTA] ✅ Coordenadas geradas para gabarito {gabarito_id}")
        except Exception as e:
            logging.error(f"[ROTA] ⚠️ Erro ao gerar coordenadas (não crítico): {str(e)}")
        
        # ✅ 7. PREPARAR test_data (usar município/estado já preenchidos do contexto para o PDF)
        test_data_complete = {
            'id': data.get('test_id'),
            'title': title,
            'municipality': municipality_for_gabarito,
            'state': state_for_gabarito,
            'grade_name': grade_name_for_gabarito or test_data.get('grade_name', ''),
            'grades': grades_now,
            'department': test_data.get('department', ''),
            'institution': test_data.get('institution', ''),
        }
        
        # ✅ 8. DISPARAR geração assíncrona (Celery ou thread local) — HTTP 202 imediato
        if not city_id_scope:
            logging.error("[ROTA] ❌ Contexto de cidade não encontrado")
            return jsonify({"error": "City context not found"}), 500

        class_ids_for_batch = [str(cls.id) for cls in classes_to_generate]
        job_id = str(uuid.uuid4())

        answer_sheets_base = _answer_sheets_tmp_base()
        _base_output_dir = os.path.join(answer_sheets_base, job_id)
        os.makedirs(_base_output_dir, exist_ok=True)

        pending_task_id = f"pending-{job_id}"
        create_answer_sheet_job(
            job_id=job_id,
            total=len(classes_to_generate),
            gabarito_id=gabarito_id,
            user_id=str(user['id']),
            task_ids=[pending_task_id],
            city_id=city_id_scope,
            scope_type=scope_type,
        )
        for cls in classes_to_generate:
            db.session.refresh(cls)
        seed_answer_sheet_progress_job(
            job_id=job_id,
            classes_to_generate=classes_to_generate,
            gabarito_id=gabarito_id,
            user_id=str(user['id']),
            task_ids=[pending_task_id],
        )
        gabarito.last_generation_job_id = job_id
        db.session.commit()

        task_id, exec_mode = _dispatch_answer_sheet_batch(
            job_id=job_id,
            task_kwargs={
                "gabarito_ids": [gabarito_id],
                "city_id": city_id_scope,
                "num_questions": num_questions,
                "correct_answers": correct_answers,
                "test_data": test_data_complete,
                "use_blocks": use_blocks,
                "blocks_config": blocks_config or {},
                "questions_options": questions_options,
                "scope": scope_type,
                "class_ids": class_ids_for_batch,
                "pdf_mode": pdf_mode,
            },
        )
        try:
            update_answer_sheet_job(job_id, {"task_ids": [task_id]})
        except Exception:
            pass
        try:
            from app.services.progress_store import update_job as _upd_prog
            _upd_prog(job_id, {"task_ids": [task_id]})
        except Exception:
            pass

        logging.info(
            "[ROTA] ✅ Batch async disparado (mode=%s): task=%s job=%s gabarito=%s turmas=%s",
            exec_mode,
            task_id,
            job_id,
            gabarito_id,
            len(class_ids_for_batch),
        )

        total_students = 0
        for cls in classes_to_generate:
            db.session.refresh(cls)
            total_students += len(cls.students) if cls.students else 0

        response_tasks = [
            {
                'class_id': str(class_obj.id),
                'class_name': class_obj.name,
                'status': 'pending',
            }
            for class_obj in classes_to_generate
        ]

        return jsonify({
            'status': 'processing',
            'job_id': job_id,
            'task_id': task_id,
            'execution_mode': exec_mode,
            'gabarito_id': gabarito_id,
            'scope_type': scope_type,
            'total_classes': len(classes_to_generate),
            'total_students': total_students,
            'note': (
                'Geração em background. Pode sair da página e acompanhar depois '
                'via polling_url / listagem de jobs do gabarito. '
                'Números de alunos e turmas são estimativas até o status completar.'
            ),
            'tasks': response_tasks,
            'polling_url': f"/answer-sheets/jobs/{job_id}/status",
        }), 202
    
    except Exception as e:
        db.session.rollback()
        logging.error(f"[ROTA] ❌ Erro ao gerar cartões resposta: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao gerar cartões resposta: {str(e)}"}), 500


@bp.route('/task/<string:task_id>/status', methods=['GET'])
@jwt_required()
def get_answer_sheet_task_status(task_id):
    """
    Consulta o status de uma task Celery de geração de cartões de resposta
    
    Args:
        task_id: ID da task Celery
    
    Returns:
        JSON com status da task:
        - PENDING: Aguardando processamento
        - STARTED: Em execução
        - SUCCESS: Concluída com sucesso
        - FAILURE: Falhou
        - RETRY: Tentando novamente
    """
    try:
        from app.services.celery_tasks.answer_sheet_tasks import generate_answer_sheets_async
        from celery.result import AsyncResult
        
        # Buscar resultado da task
        task_result = AsyncResult(task_id, app=generate_answer_sheets_async.app)
        
        if task_result.state == 'PENDING':
            response = {
                'status': 'pending',
                'message': 'Task aguardando processamento',
                'task_id': task_id
            }
        elif task_result.state == 'STARTED':
            response = {
                'status': 'processing',
                'message': 'Cartões sendo gerados...',
                'task_id': task_id
            }
        elif task_result.state == 'SUCCESS':
            result = task_result.result
            
            # Mostrar avisos se houver
            warnings = []
            if result.get('warning'):
                warnings.append(result['warning'])
            elif result.get('students_count') == 0:
                warnings.append("Nenhum aluno registrado na turma - cartões não foram gerados")
            
            response = {
                'status': 'completed',
                'message': 'Cartões gerados com sucesso',
                'task_id': task_id,
                'warnings': warnings if warnings else None,
                'result': result
            }
        elif task_result.state == 'FAILURE':
            response = {
                'status': 'failed',
                'message': 'Erro ao gerar cartões',
                'task_id': task_id,
                'error': str(task_result.info)
            }
        elif task_result.state == 'RETRY':
            response = {
                'status': 'retrying',
                'message': 'Tentando novamente após erro...',
                'task_id': task_id
            }
        else:
            response = {
                'status': task_result.state.lower(),
                'message': f'Status: {task_result.state}',
                'task_id': task_id
            }
        
        return jsonify(response), 200
        
    except Exception as e:
        logging.error(f"Erro ao consultar status da task {task_id}: {str(e)}")
        return jsonify({"error": f"Erro ao consultar status: {str(e)}"}), 500


# ============================================================================
# FUNÇÃO DE PROCESSAMENTO EM BACKGROUND
# ============================================================================

def process_answer_sheet_batch_in_background(job_id: str, images: list = None, tenant_schema: str = None):
    """
    Processa correção em lote de cartões resposta em background thread.
    Multitenant: usa tenant_schema (ex: city_xxx) via bind ORM (schema_translate_map).
    Multitenant: usa tenant_schema (ex: city_xxx) via bind ORM (schema_translate_map).

    Args:
        job_id: ID do job para tracking
        images: Lista de imagens em base64
        tenant_schema: Nome do schema PostgreSQL do tenant (ex: city_9a2f95ed_9f70_4863_a5f1_1b6c6c262b0d)
    """
    from app import create_app

    app = create_app()

    with app.app_context():
        try:
            # Multitenant: definir schema da cidade para que AnswerSheetGabarito e demais tabelas sejam encontradas
            if tenant_schema:
                set_search_path(tenant_schema)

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
                    
                    # Processar correção com novo pipeline (gabarito_id e student_id vêm do QR code)
                    result = correction_service.corrigir_cartao_resposta(
                        image_data=image_data,
                        auto_detect_qr=True
                    )
                    
                    if result.get('success'):
                        # Buscar nome do aluno se não veio no resultado
                        student_name = result.get('student_name')
                        if not student_name and result.get('student_id'):
                            student = Student.query.get(result['student_id'])
                            if student:
                                student_name = student.name
                        # Adaptar resultado para o progress_store (correct/total/percentage)
                        adapted = {
                            "student_id": result.get("student_id"),
                            "student_name": student_name,
                            "correct": result.get("correct_answers"),
                            "total": result.get("total_questions"),
                            "percentage": result.get("score"),
                            "aluno_ausente": bool(result.get("aluno_ausente")),
                            "motivo_ausencia": result.get("motivo_ausencia"),
                            "saved": bool(result.get("saved")),
                            "status": result.get("status", "corrigido"),
                            "identity_source": result.get("identity_source"),
                            "identity_confidence": result.get("identity_confidence"),
                            "idgrid_checksum_ok": result.get("idgrid_checksum_ok"),
                            "identity_mismatch": result.get("identity_mismatch"),
                            "needs_review_reason": result.get("needs_review_reason"),
                        }
                        update_item_done(job_id, i, adapted)
                        logging.info(f"✅ Job {job_id}: Cartão resposta {i+1} processado com sucesso")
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
                        logging.warning(f"❌ Job {job_id}: Cartão resposta {i+1} falhou: {result.get('error')}")
                        
                except Exception as e:
                    update_item_error(job_id, i, str(e))
                    logging.error(f"❌ Job {job_id}: Erro no cartão resposta {i+1}: {str(e)}")
            
            # Marcar job como concluído
            complete_job(job_id)
            logging.info(f"✅ Job {job_id} concluído")
            
        except Exception as e:
            logging.error(f"❌ Erro crítico no job {job_id}: {str(e)}")
            complete_job(job_id)


# ============================================================================
# ROTAS DE CORREÇÃO
# ============================================================================

# ROTA ANTIGA REMOVIDA - Usar /correct-new
# @bp.route('/correct', methods=['POST'])
# def correct_answer_sheet():
#     ... (removida - frontend usa /correct-new)


@bp.route('/process-correction', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def process_answer_sheet_correction_batch():
    """
    Processa correção em lote de vários cartões resposta (assíncrono).
    Cartão e aluno são identificados pelo QR code em cada imagem.

    Body (JSON):
    {
        "images": [
            "data:image/jpeg;base64,...",
            "data:image/jpeg;base64,...",
            ...
        ]
    }

    Returns (202 Accepted):
        {"job_id": "uuid", "message": "Processamento em lote iniciado", "total": N, "status": "processing"}
        Use GET /answer-sheets/correction-progress/<job_id> para acompanhar o progresso.
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json() or {}
        images = data.get("images")
        if not isinstance(images, list):
            return jsonify({"error": "Campo 'images' (array de imagens em base64) é obrigatório"}), 400
        if len(images) == 0:
            return jsonify({"error": "Nenhuma imagem fornecida"}), 400
        if len(images) > 50:
            return jsonify({"error": "Máximo de 50 imagens por lote"}), 400

        # Multitenant: correção em lote deve rodar no mesmo schema de quem chamou (cidade do usuário ou admin com contexto)
        tenant_ctx = get_current_tenant_context()
        if not tenant_ctx or not getattr(tenant_ctx, "has_tenant_context", False):
            return jsonify({
                "error": "Correção em lote requer contexto de município. Use o subdomínio da cidade (ex: jaru.afirmeplay.com.br) ou envie o header X-City-ID ou X-City-Slug."
            }), 400
        tenant_schema = tenant_ctx.schema

        job_id = str(uuid.uuid4())
        create_job(job_id, len(images), test_id=None, user_id=str(user.get("id")))

        thread = threading.Thread(
            target=process_answer_sheet_batch_in_background,
            args=(job_id, images, tenant_schema),
            daemon=True,
        )
        thread.start()

        return jsonify({
            "job_id": job_id,
            "message": "Processamento em lote iniciado",
            "total": len(images),
            "status": "processing",
            "polling_url": f"/answer-sheets/correction-progress/{job_id}",
        }), 202
    except Exception as e:
        logging.error(f"Erro ao iniciar correção em lote: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro interno do servidor"}), 500


@bp.route('/correction-progress/<string:job_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
def get_answer_sheet_correction_progress(job_id):
    """
    Consulta progresso de uma correção em lote de cartões resposta
    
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


@bp.route('/gabaritos', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def list_gabaritos():
    """
    Lista **todos** os cartões (gabaritos) do usuário no **tenant atual** (schema city_xxx via contexto).

    Em **uma única resposta**, cada item inclui:
    - Dados resumidos do cartão (último download em minio_url / can_download, etc.)
    - **generations**: histórico **completo** de todas as gerações (cada job tem ZIP próprio: `minio_url`,
      `download_url` da API com `?job_id=`). O `minio_url` / `download_url` no **nível do cartão** espelham só a
      **última** geração gravada no registro do gabarito — para baixar uma geração antiga use o item em
      `generations[]` (GET autenticado que devolve o ZIP).

    Query Parameters:
        page: Número da página (padrão: 1)
        per_page: Itens por página (padrão: 20)
        class_id: Filtrar por turma (opcional)
        test_id: Filtrar por prova (opcional)
        school_id: Filtrar por escola (opcional)
        title: Filtrar por título (busca parcial, opcional)
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Obter parâmetros de paginação e filtros
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 20))
        class_id = request.args.get('class_id')
        test_id = request.args.get('test_id')
        school_id = request.args.get('school_id')
        title = request.args.get('title')
        
        # Admin/aplicador/tecadm: todos do tenant; demais: apenas os que criaram
        query = AnswerSheetGabarito.query
        if not _user_sees_all_city_gabaritos(user):
            query = query.filter(AnswerSheetGabarito.created_by == str(user['id']))
        query = apply_municipality_availability_filter(query, AnswerSheetGabarito, user)
        from app.services.application_cycle_service import apply_gabarito_year_filter

        query = apply_gabarito_year_filter(query)
        
        # Aplicar filtros adicionais
        if class_id:
            query = query.filter(AnswerSheetGabarito.class_id == class_id)
        if test_id:
            query = query.filter(AnswerSheetGabarito.test_id == test_id)
        if school_id:
            query = query.filter(AnswerSheetGabarito.school_id == school_id)
        if title:
            query = query.filter(AnswerSheetGabarito.title.ilike(f'%{title}%'))
        
        # Ordenar por data de criação (mais recentes primeiro)
        query = query.order_by(AnswerSheetGabarito.created_at.desc())
        
        # Paginação
        pagination = query.paginate(page=page, per_page=per_page, error_out=False)

        # Histórico de gerações por gabarito (todos os escopos / jobs)
        page_ids = [str(g.id) for g in pagination.items]
        generations_by_gabarito: Dict[str, List[dict]] = defaultdict(list)
        if page_ids:
            try:
                gen_rows = (
                    AnswerSheetGabaritoGeneration.query.filter(
                        AnswerSheetGabaritoGeneration.gabarito_id.in_(page_ids)
                    )
                    .order_by(
                        AnswerSheetGabaritoGeneration.gabarito_id,
                        desc(AnswerSheetGabaritoGeneration.created_at),
                    )
                    .all()
                )
                for gr in gen_rows:
                    row_dict = gr.to_dict()
                    row_dict["scope_snapshot"] = enrich_scope_snapshot(
                        row_dict.get("scope_snapshot")
                    )
                    _dl = url_for(
                        "answer_sheets.download_gabarito",
                        gabarito_id=str(gr.gabarito_id),
                        _external=True,
                    )
                    row_dict["download_url"] = (
                        f"{_dl}?{urlencode({'job_id': row_dict['job_id']})}"
                    )
                    generations_by_gabarito[str(gr.gabarito_id)].append(row_dict)
            except Exception as gen_err:
                logging.warning(
                    'Listagem generations (tabela ausente ou erro): %s',
                    gen_err,
                    exc_info=True,
                )
        
        # Formatar resultados
        gabaritos = []
        for gabarito in pagination.items:
            # Buscar informações da turma
            class_name = None
            class_students_count = 0
            if gabarito.class_id:
                class_obj = Class.query.get(gabarito.class_id)
                if class_obj:
                    class_name = class_obj.name
                    class_students_count = len(class_obj.students) if class_obj.students else 0
            
            # Buscar informações da série (grade)
            grade_name = None
            total_classes_in_grade = 0
            total_students_in_grade = 0
            if gabarito.grade_id:
                grade_obj = Grade.query.get(gabarito.grade_id)
                if grade_obj:
                    grade_name = grade_obj.name
                    classes_in_grade = Class.query.filter_by(grade_id=gabarito.grade_id).all()
                    total_classes_in_grade = len(classes_in_grade)
                    total_students_in_grade = sum(
                        len(cls.students) if cls.students else 0 
                        for cls in classes_in_grade
                    )
            
            # Buscar informações da escola (school) se necessário
            total_classes_in_school = 0
            total_students_in_school = 0
            if gabarito.scope_type == "school" and gabarito.school_id:
                classes_in_school = Class.query.filter_by(school_id=gabarito.school_id).all()
                total_classes_in_school = len(classes_in_school)
                total_students_in_school = sum(
                    len(cls.students) if cls.students else 0 
                    for cls in classes_in_school
                )

            # Buscar informações do município se necessário (e resumo por escola)
            total_classes_in_city = 0
            total_students_in_city = 0
            schools_summary = []  # [{ school_id, school_name, classes_count, students_count }]
            response_municipality = gabarito.municipality or ''
            response_state = gabarito.state or ''

            if gabarito.scope_type == "city":
                city_obj_resolved = None
                if gabarito.municipality:
                    city_obj_resolved = City.query.filter(
                        City.name.ilike(f"%{gabarito.municipality}%")
                    ).first()
                if not city_obj_resolved:
                    from app.decorators.tenant_required import get_current_tenant_context
                    ctx = get_current_tenant_context()
                    if ctx and ctx.city_id:
                        city_obj_resolved = City.query.get(ctx.city_id)
                        if city_obj_resolved:
                            response_municipality = city_obj_resolved.name or ''
                            response_state = city_obj_resolved.state or ''

                if city_obj_resolved:
                    school_ids_city = db.session.query(School.id).filter(
                        School.city_id == city_obj_resolved.id
                    ).subquery()
                    classes_in_city = Class.query.filter(
                        Class.school_id.in_(school_ids_city)
                    ).all()
                    total_classes_in_city = len(classes_in_city)
                    total_students_in_city = sum(
                        len(cls.students) if cls.students else 0
                        for cls in classes_in_city
                    )
                    # Resumo por escola: escolas x quantidades
                    schools_in_city = School.query.filter(
                        School.city_id == city_obj_resolved.id
                    ).all()
                    for school in schools_in_city:
                        classes_school = [c for c in classes_in_city if c.school_id == school.id]
                        students_school = sum(
                            len(c.students) if c.students else 0 for c in classes_school
                        )
                        schools_summary.append({
                            "school_id": str(school.id),
                            "school_name": school.name or "",
                            "classes_count": len(classes_school),
                            "students_count": students_school,
                        })

            # Determinar contagem baseada no scope_type correto (ou totais da última geração se persistidos)
            final_students_count = 0
            final_classes_count = 0
            if getattr(gabarito, 'last_generation_classes_count', None) is not None or getattr(gabarito, 'last_generation_students_count', None) is not None:
                final_classes_count = getattr(gabarito, 'last_generation_classes_count', None) or 0
                final_students_count = getattr(gabarito, 'last_generation_students_count', None) or 0
            elif gabarito.scope_type == "class":
                final_students_count = class_students_count
                final_classes_count = 1
            elif gabarito.scope_type == "grade":
                final_students_count = total_students_in_grade
                final_classes_count = total_classes_in_grade
            elif gabarito.scope_type == "school":
                final_students_count = total_students_in_school
                final_classes_count = total_classes_in_school
            elif gabarito.scope_type == "city":
                final_students_count = total_students_in_city
                final_classes_count = total_classes_in_city
            else:
                # Fallback para scope desconhecido
                final_students_count = total_students_in_grade if total_students_in_grade > 0 else class_students_count
                final_classes_count = total_classes_in_grade if total_classes_in_grade > 0 else 1
            
            # Buscar informações do criador
            creator_name = None
            if gabarito.created_by:
                creator = User.query.get(gabarito.created_by)
                if creator:
                    creator_name = creator.name
            
            # Determinar status (se foi gerado ou não)
            generation_status = "pending"
            if gabarito.minio_url or gabarito.minio_object_name:
                generation_status = "completed"
            
            from app.services.cartao_resposta.gabarito_grades import get_gabarito_grades

            grades_list = get_gabarito_grades(gabarito)
            grade_name_display = (
                grade_name
                or gabarito.grade_name
                or (grades_list[0]["name"] if len(grades_list) == 1 else "")
                or (
                    ", ".join(g["name"] for g in grades_list if g.get("name"))
                    if grades_list
                    else ""
                )
            )
            item = {
                "id": str(gabarito.id),
                "test_id": str(gabarito.test_id) if gabarito.test_id else None,
                "class_id": str(gabarito.class_id) if gabarito.class_id else None,
                "class_name": class_name,
                "grade_id": str(gabarito.grade_id) if gabarito.grade_id else None,
                "grade_name": grade_name_display,
                "grades": grades_list,
                "num_questions": gabarito.num_questions,
                "use_blocks": gabarito.use_blocks,
                "title": gabarito.title,
                "school_id": str(gabarito.school_id) if gabarito.school_id else None,
                "school_name": gabarito.school_name or "",
                "municipality": response_municipality if gabarito.scope_type == "city" else (gabarito.municipality or ""),
                "state": response_state if gabarito.scope_type == "city" else (gabarito.state or ""),
                "institution": gabarito.institution or "",
                "scope_type": gabarito.scope_type or "class",
                "generation_status": generation_status,
                "students_count": final_students_count,
                "classes_count": final_classes_count,
                "minio_url": gabarito.minio_url,
                "can_download": bool(gabarito.minio_url or gabarito.minio_object_name),
                "download_url": (
                    request.url_root.rstrip("/")
                    + url_for("answer_sheets.download_gabarito", gabarito_id=gabarito.id)
                    if gabarito.minio_object_name else None
                ),
                "latest_generation_job_id": gabarito.last_generation_job_id,
                "created_at": gabarito.created_at.isoformat() if gabarito.created_at else None,
                "created_by": str(gabarito.created_by) if gabarito.created_by else None,
                "creator_name": creator_name,
            }
            item.update(municipality_availability_payload(gabarito))
            if gabarito.scope_type == "city":
                item["schools_summary"] = schools_summary
            gens = generations_by_gabarito.get(str(gabarito.id), [])
            item["generations"] = gens
            item["generations_count"] = len(gens)
            gabaritos.append(item)

        tenant_city_id = None
        try:
            from app.decorators.tenant_required import get_current_tenant_context as _ctx
            _c = _ctx()
            if _c and getattr(_c, 'city_id', None):
                tenant_city_id = str(_c.city_id)
        except Exception:
            pass
        
        return jsonify({
            "gabaritos": gabaritos,
            "total": pagination.total,
            "page": page,
            "per_page": per_page,
            "pages": pagination.pages,
            "city_id": tenant_city_id,
        }), 200
        
    except Exception as e:
        logging.error(f"Erro ao listar gabaritos: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao listar gabaritos: {str(e)}"}), 500


@bp.route('/gabarito/<string:gabarito_id>/download', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def download_gabarito(gabarito_id):
    """
    Download do ZIP de cartões pelo backend (MinIO local da VPS).

    - Sem **job_id**: objeto no gabarito (em geral a última geração).
    - Com **?job_id=&lt;uuid&gt;**: ZIP daquela linha em ``answer_sheet_generations``.
    """
    try:
        from app.services.storage.minio_service import MinIOService
        
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404
        
        if not _user_can_read_gabarito(user, gabarito):
            return jsonify({"error": "Você não tem permissão para acessar este gabarito"}), 403
        
        minio = MinIOService()
        job_id_param = (request.args.get("job_id") or "").strip() or None
        bucket_name = gabarito.minio_bucket or minio.BUCKETS['ANSWER_SHEETS']
        object_name = None

        if job_id_param:
            gen_row = AnswerSheetGabaritoGeneration.query.filter_by(
                gabarito_id=gabarito_id,
                job_id=job_id_param,
            ).first()
            if not gen_row:
                return jsonify({
                    "error": "Geração não encontrada para este cartão",
                    "gabarito_id": gabarito_id,
                    "job_id": job_id_param,
                }), 404
            if not gen_row.minio_object_name:
                return jsonify({
                    "error": "ZIP desta geração não está disponível",
                    "job_id": job_id_param,
                }), 400
            object_name = gen_row.minio_object_name
            bucket_name = gen_row.minio_bucket or minio.BUCKETS['ANSWER_SHEETS']
        else:
            from app.services.application_cycle_service import resolve_answer_sheet_application

            sheet = resolve_answer_sheet_application(gabarito_id)
            cycle_object = getattr(sheet, "minio_object_name", None) if sheet is not None else None
            if cycle_object:
                object_name = cycle_object
                bucket_name = sheet.minio_bucket or bucket_name
            elif not gabarito.minio_object_name:
                return jsonify({
                    "error": "ZIP de cartões ainda não foi gerado",
                    "message": "Use a rota POST /answer-sheets/generate para gerar os cartões primeiro. Após a geração (verifique status via polling), o ZIP estará disponível para download.",
                    "gabarito_id": gabarito_id,
                    "status": "not_generated"
                }), 400
            else:
                object_name = gabarito.minio_object_name
        
        try:
            zip_data = minio.download_file(bucket_name=bucket_name, object_name=object_name)
            fname = os.path.basename(object_name) or "cartoes.zip"
            if not fname.lower().endswith(".zip"):
                fname = f"{fname}.zip"
            return send_file(
                BytesIO(zip_data),
                mimetype="application/zip",
                as_attachment=True,
                download_name=fname,
                max_age=0,
            )

        except Exception as minio_error:
            logging.error(f"Erro no download do gabarito: {str(minio_error)}", exc_info=True)
            return jsonify({
                "error": "Erro ao baixar o arquivo",
                "details": str(minio_error)
            }), 500
        
    except Exception as e:
        logging.error(f"Erro ao baixar gabarito: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao baixar gabarito: {str(e)}"}), 500


@bp.route('/gabarito/<string:gabarito_id>/generations/<string:job_id>', methods=['DELETE'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def delete_answer_sheet_generation(gabarito_id, job_id):
    """
    Remove **uma** geração (histórico + ZIP no MinIO + job em public + cache Redis).
    O cartão (gabarito) permanece; campos minio/last_generation no gabarito são realinhados
    com a geração mais recente que sobrar.
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404
        if user["role"] != "admin" and str(gabarito.created_by) != str(user.get("id")):
            return jsonify({"error": "Você não tem permissão"}), 403

        gen = AnswerSheetGabaritoGeneration.query.filter_by(
            gabarito_id=gabarito_id, job_id=job_id
        ).first()
        if not gen:
            return jsonify({"error": "Geração não encontrada", "job_id": job_id}), 404

        from app.services.storage.minio_service import MinIOService

        minio = MinIOService()
        if gen.minio_object_name:
            bucket = gen.minio_bucket or minio.BUCKETS["ANSWER_SHEETS"]
            try:
                minio.delete_file(bucket, gen.minio_object_name)
            except Exception as ex:
                logging.warning(
                    "MinIO ao excluir geração %s: %s", job_id, ex, exc_info=True
                )

        db.session.delete(gen)
        pub = AnswerSheetGenerationJob.query.filter_by(job_id=job_id).first()
        if pub:
            db.session.delete(pub)

        reapply_gabarito_minio_from_generations(gabarito_id)
        db.session.commit()
        purge_answer_sheet_job_keys(job_id)

        return (
            jsonify(
                {
                    "message": "Geração removida",
                    "gabarito_id": gabarito_id,
                    "job_id": job_id,
                }
            ),
            200,
        )
    except Exception as e:
        db.session.rollback()
        logging.error("Erro ao excluir geração: %s", e, exc_info=True)
        return jsonify({"error": "Erro ao excluir geração"}), 500


@bp.route('/gabarito/<string:gabarito_id>/generations', methods=['DELETE'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def delete_all_answer_sheet_generations(gabarito_id):
    """
    Remove **todas** as gerações do cartão (cada ZIP + registros + jobs + Redis), sem apagar o gabarito.
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404
        if user["role"] != "admin" and str(gabarito.created_by) != str(user.get("id")):
            return jsonify({"error": "Você não tem permissão"}), 403

        rows = AnswerSheetGabaritoGeneration.query.filter_by(
            gabarito_id=gabarito_id
        ).all()
        if not rows:
            return jsonify(
                {"message": "Nenhuma geração para remover", "gabarito_id": gabarito_id, "removed": 0}
            ), 200

        from app.services.storage.minio_service import MinIOService

        minio = MinIOService()
        job_ids_removed = []
        for gen in rows:
            jid = gen.job_id
            job_ids_removed.append(jid)
            if gen.minio_object_name:
                bucket = gen.minio_bucket or minio.BUCKETS["ANSWER_SHEETS"]
                try:
                    minio.delete_file(bucket, gen.minio_object_name)
                except Exception as ex:
                    logging.warning(
                        "MinIO ao excluir geração %s: %s", jid, ex, exc_info=True
                    )
            db.session.delete(gen)
            pub = AnswerSheetGenerationJob.query.filter_by(job_id=jid).first()
            if pub:
                db.session.delete(pub)

        reapply_gabarito_minio_from_generations(gabarito_id)
        db.session.commit()
        for jid in job_ids_removed:
            purge_answer_sheet_job_keys(jid)

        return (
            jsonify(
                {
                    "message": "Gerações removidas",
                    "gabarito_id": gabarito_id,
                    "removed": len(job_ids_removed),
                    "job_ids": job_ids_removed,
                }
            ),
            200,
        )
    except Exception as e:
        db.session.rollback()
        logging.error("Erro ao excluir gerações: %s", e, exc_info=True)
        return jsonify({"error": "Erro ao excluir gerações"}), 500


@bp.route('/gabarito/<string:gabarito_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def get_gabarito(gabarito_id):
    """
    Busca um gabarito com o mesmo histórico **generations** da listagem (todas as gerações / ZIPs).
    
    Retorna também mapas achatados para facilitar edição no frontend:
    - question_skills: mapa questão → UUIDs de habilidades
    - questions_options: mapa questão → alternativas
    - skill_codes: mapa UUID → código BNCC da habilidade
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404

        if not _user_can_read_gabarito(user, gabarito):
            return jsonify({"error": "Você não tem permissão para acessar este gabarito"}), 403

        generations_list = []
        try:
            gen_rows = (
                AnswerSheetGabaritoGeneration.query.filter_by(gabarito_id=gabarito_id)
                .order_by(desc(AnswerSheetGabaritoGeneration.created_at))
                .all()
            )
            for gr in gen_rows:
                row_dict = gr.to_dict()
                row_dict["scope_snapshot"] = enrich_scope_snapshot(row_dict.get("scope_snapshot"))
                _dl = url_for(
                    "answer_sheets.download_gabarito",
                    gabarito_id=str(gr.gabarito_id),
                    _external=True,
                )
                row_dict["download_url"] = (
                    f"{_dl}?{urlencode({'job_id': row_dict['job_id']})}"
                )
                generations_list.append(row_dict)
        except Exception as gen_err:
            logging.warning("get_gabarito generations: %s", gen_err, exc_info=True)
        
        # Extrair question_skills e questions_options de blocks_config.topology
        question_skills_map = {}
        questions_options_map = {}
        all_skill_uuids = set()
        
        blocks_config = gabarito.blocks_config or {}
        topology = blocks_config.get('topology', {})
        topology_blocks = topology.get('blocks', [])
        
        for block in topology_blocks:
            questions = block.get('questions', [])
            for q_data in questions:
                q_num = q_data.get('q')
                if q_num is None:
                    continue
                
                # Habilidades da questão
                skills = q_data.get('skills', [])
                question_skills_map[str(q_num)] = skills
                all_skill_uuids.update(skills)
                
                # Alternativas da questão
                alternatives = q_data.get('alternatives', ['A', 'B', 'C', 'D'])
                questions_options_map[str(q_num)] = alternatives
        
        # Garantir que todas as questões estejam no mapa (mesmo sem habilidades)
        for q_num in range(1, (gabarito.num_questions or 0) + 1):
            q_str = str(q_num)
            if q_str not in question_skills_map:
                question_skills_map[q_str] = []
            if q_str not in questions_options_map:
                questions_options_map[q_str] = ['A', 'B', 'C', 'D']
        
        # Buscar códigos BNCC das habilidades
        skill_codes_map = {}
        if all_skill_uuids:
            try:
                skills_in_db = Skill.query.filter(Skill.id.in_(all_skill_uuids)).all()
                for skill in skills_in_db:
                    skill_codes_map[str(skill.id)] = skill.code
            except Exception as skill_err:
                logging.warning(f"Erro ao buscar códigos de habilidades: {skill_err}")
        
        return jsonify({
            "id": gabarito.id,
            "test_id": gabarito.test_id,
            "class_id": gabarito.class_id,
            "num_questions": gabarito.num_questions,
            "use_blocks": gabarito.use_blocks,
            "blocks_config": gabarito.blocks_config,
            "correct_answers": gabarito.correct_answers,
            "title": gabarito.title,
            "created_at": gabarito.created_at.isoformat() if gabarito.created_at else None,
            "latest_generation_job_id": gabarito.last_generation_job_id,
            "generations": generations_list,
            "generations_count": len(generations_list),
            "publico_gabarito": _publico_gabarito_payload(gabarito.id),
            # Novos campos para facilitar edição no frontend
            "question_skills": question_skills_map,
            "questions_options": questions_options_map,
            "skill_codes": skill_codes_map,
            **municipality_availability_payload(gabarito),
        }), 200
        
    except Exception as e:
        logging.error(f"Erro ao buscar gabarito: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao buscar gabarito: {str(e)}"}), 500


@bp.route('/gabarito/<string:gabarito_id>/structure', methods=['PATCH'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def patch_gabarito_structure(gabarito_id: str):
    """
    Edita a ESTRUTURA/metadados do cartão resposta: title, correct_answers,
    num_questions, blocks_config, question_skills.
    
    ⚠️ REGRAS DE NEGÓCIO:
    - ❌ BLOQUEADO se já existem correções (AnswerSheetResult) E o payload
      altera estrutura (num_questions, blocks_config, questions_options, use_blocks)
    - ✅ PERMITIDO editar title, correct_answers e/ou question_skills mesmo com correções
    - ✅ Se correct_answers mudar: dispara recálculo e retorna 202 (mesmo fluxo de
      PATCH /gabaritos/{id})
    - ✅ title/skills sem mudança de gabarito: 200
    - ✅ PERMITIDO estrutura completa se gerado mas não corrigido (com aviso de regeneração)
    
    Body (todos os campos são opcionais, envie apenas o que deseja alterar):
        {
            "title": "Novo nome do gabarito",
            "correct_answers": {"1": "A", "2": "C", ...},
            "num_questions": 30,
            "blocks_config": { "blocks": [...] },
            "question_skills": {"1": ["EF05MA01"], "2": ["EF05LP02"]},
            "questions_options": {"1": ["A", "B", "C", "D"]}
        }
    
    Returns (200): title/skills/estrutura sem mudança efetiva de correct_answers
    Returns (202): correct_answers alterado → job de recálculo
        { status, job_id, gabarito_id, polling_url, task_id?, recalculated_sync,
          success?, message?, changes? }
    Returns (422): correções existentes + alteração estrutural
    """
    try:
        from app.services.cartao_resposta.answer_sheet_recalculation_service import (
            validate_correct_answers_payload,
        )

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        # 1. Buscar gabarito
        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404

        # 2. Verificar permissão (admin = qualquer; tecadm = seu city; outros = apenas criador)
        if not _user_can_edit_gabarito(user, gabarito):
            return jsonify({"error": "Você não tem permissão para editar este gabarito"}), 403

        # 3. Processar payload
        data = request.get_json() or {}
        if not data:
            return jsonify({"error": "Nenhum dado fornecido para edição"}), 400

        availability_keys = ("available_to_municipality", "available_from")
        availability_payload = {k: data[k] for k in availability_keys if k in data}
        if availability_payload:
            if not user_bypasses_municipality_availability(user) and set(data.keys()) <= set(availability_keys):
                return jsonify({
                    "error": "Apenas admin e tecadm podem alterar a disponibilidade para o município"
                }), 403
            _, availability_err = apply_availability_fields(gabarito, availability_payload, user)
            if availability_err:
                return jsonify({"error": availability_err}), 400
            for k in availability_payload:
                data.pop(k, None)
            if not data:
                db.session.commit()
                return jsonify({
                    "message": "Disponibilidade atualizada",
                    "gabarito_id": str(gabarito.id),
                    **municipality_availability_payload(gabarito),
                }), 200

        new_title = None
        if "title" in data:
            new_title, title_err = _validate_gabarito_title(data.get("title"))
            if title_err:
                return jsonify({"error": title_err}), 400

        new_correct_answers_storage = None
        if "correct_answers" in data:
            ok, err, normalized = validate_correct_answers_payload(
                data.get("correct_answers"),
                int(gabarito.num_questions or 0),
            )
            if not ok:
                return jsonify({"error": err}), 400
            new_correct_answers_storage = {str(k): v for k, v in normalized.items()}

        corrections_count = AnswerSheetResult.query.filter_by(gabarito_id=gabarito_id).count()
        has_structural_changes = _has_structural_structure_changes(data, gabarito)
        skills_only = _is_skills_only_structure_payload(data, gabarito)
        answers_meta_only = (
            new_correct_answers_storage is not None
            and not has_structural_changes
            and "question_skills" not in data
        )
        title_only = (
            new_title is not None
            and not has_structural_changes
            and "question_skills" not in data
            and "correct_answers" not in data
        )

        # Com correções: só title, correct_answers e/ou question_skills
        if corrections_count > 0 and not (title_only or skills_only or answers_meta_only):
            return jsonify({
                "error": (
                    "Este cartão resposta já possui correções registradas. "
                    "Não é possível alterar a estrutura (quantidade de questões, blocos ou alternativas). "
                    "É permitido editar o nome (title), o gabarito (correct_answers) "
                    "e/ou as habilidades (question_skills)."
                ),
                "reason": "has_corrections",
                "corrections_count": corrections_count,
                "hint": (
                    "Envie apenas title, correct_answers e/ou question_skills "
                    "no body do PATCH."
                ),
            }), 422

        has_generations = bool(
            gabarito.minio_url
            or gabarito.last_generation_job_id
            or AnswerSheetGenerationJob.query.filter_by(gabarito_id=gabarito_id).first()
        )

        def _apply_title_change(changes_dict: Dict) -> bool:
            if new_title is None:
                return False
            old_title = gabarito.title
            if (old_title or "") == new_title:
                return False
            gabarito.title = new_title
            changes_dict["title"] = {"old": old_title, "new": new_title}
            return True

        def _apply_correct_answers_change(changes_dict: Dict) -> bool:
            if new_correct_answers_storage is None:
                return False
            if _correct_answers_storage_equal(
                gabarito.correct_answers, new_correct_answers_storage
            ):
                return False
            gabarito.correct_answers = new_correct_answers_storage
            flag_modified(gabarito, "correct_answers")
            changes_dict["correct_answers_updated"] = True
            return True

        def _maybe_recalc_or_ok(
            *,
            changes: Dict,
            message: str,
            flags: Optional[Dict[str, Any]] = None,
            answers_changed: bool,
            warn_pdf: bool = False,
        ):
            if answers_changed:
                return _start_gabarito_recalculation(
                    str(gabarito_id),
                    user.get("id"),
                    extra={
                        "success": True,
                        "message": message,
                        "changes": changes if changes else None,
                        **(flags or {}),
                    },
                )
            response_data = {
                "success": True,
                "gabarito_id": str(gabarito_id),
                "message": message,
                "changes": changes if changes else None,
                **(flags or {}),
            }
            if warn_pdf and has_generations:
                response_data["warning"] = (
                    "Atenção: os cartões em PDF já gerados não refletem as alterações. "
                    "É necessário gerar os cartões novamente para que as mudanças "
                    "apareçam nos documentos impressos."
                )
            return jsonify(response_data), 200

        # --- Caminho: apenas title (com ou sem correções) ---
        if title_only:
            changes = {}
            title_changed = _apply_title_change(changes)
            if title_changed:
                db.session.commit()
            return _maybe_recalc_or_ok(
                changes=changes,
                message=(
                    "Nome do gabarito atualizado com sucesso"
                    if title_changed
                    else "Nenhuma alteração no nome do gabarito"
                ),
                flags={"title_only": True},
                answers_changed=False,
                warn_pdf=title_changed,
            )

        # --- Caminho: correct_answers (+ title opcional; sem skills/estrutura) ---
        if answers_meta_only:
            changes = {}
            title_changed = _apply_title_change(changes)
            answers_changed = _apply_correct_answers_change(changes)
            if title_changed or answers_changed:
                db.session.commit()

            if answers_changed and title_changed:
                message = "Gabarito e nome atualizados; recálculo iniciado"
            elif answers_changed:
                message = "Gabarito atualizado; recálculo iniciado"
            elif title_changed:
                message = "Nome do gabarito atualizado com sucesso"
            else:
                message = "Nenhuma alteração no gabarito"

            return _maybe_recalc_or_ok(
                changes=changes,
                message=message,
                flags={"answers_only": True},
                answers_changed=answers_changed,
                warn_pdf=title_changed and not answers_changed,
            )

        # --- Caminho: habilidades (+ title/correct_answers opcionais) ---
        if skills_only:
            question_skills_raw = data.get("question_skills")
            if not isinstance(question_skills_raw, dict) or not question_skills_raw:
                return jsonify({
                    "error": "question_skills deve ser um objeto com ao menos uma questão"
                }), 400

            try:
                new_blocks_config, skills_changed = _apply_skills_patch_to_blocks_config(
                    gabarito.blocks_config,
                    question_skills_raw,
                )
            except ValueError as ve:
                return jsonify({"error": str(ve)}), 400

            gabarito.blocks_config = new_blocks_config
            flag_modified(gabarito, "blocks_config")
            changes = {"skills_updated": bool(skills_changed)}
            title_changed = _apply_title_change(changes)
            answers_changed = _apply_correct_answers_change(changes)
            db.session.commit()

            if answers_changed:
                message = "Alterações salvas; recálculo iniciado"
            elif skills_changed or title_changed:
                message = "Alterações salvas com sucesso"
            else:
                message = "Nenhuma alteração nas habilidades"

            return _maybe_recalc_or_ok(
                changes=changes,
                message=message,
                flags={"skills_only": True},
                answers_changed=answers_changed,
                warn_pdf=title_changed and not answers_changed,
            )

        # 4. Edição estrutural completa (+ title/correct_answers opcionais)
        changes = {}
        
        # Valores atuais
        old_num_questions = gabarito.num_questions
        old_blocks_count = len(gabarito.blocks_config.get('blocks', [])) if gabarito.blocks_config else 0
        
        # Nova quantidade de questões
        new_num_questions = data.get('num_questions', old_num_questions)
        if new_num_questions <= 0:
            return jsonify({"error": "num_questions deve ser maior que 0"}), 400
        if new_num_questions > 104:
            return jsonify({"error": "Máximo de 104 questões permitidas"}), 400
        
        if new_num_questions != old_num_questions:
            changes['num_questions'] = {'old': old_num_questions, 'new': new_num_questions}
        
        # Nova configuração de blocos
        new_blocks_config = gabarito.blocks_config.copy() if gabarito.blocks_config else {}
        
        if 'blocks_config' in data:
            blocks_config_payload = data['blocks_config']
            custom_blocks = blocks_config_payload.get('blocks', [])
            
            if custom_blocks:
                # Validar blocos personalizados
                validation_error = _validate_blocks_config(custom_blocks, new_num_questions)
                if validation_error:
                    return jsonify({"error": validation_error}), 400
                
                new_blocks_config['blocks'] = custom_blocks
                new_blocks_config['num_blocks'] = len(custom_blocks)
                new_blocks_config['questions_per_block'] = custom_blocks[0].get('questions_count', 12) if custom_blocks else 12
                new_blocks_config['use_blocks'] = data.get('use_blocks', gabarito.use_blocks)
                new_blocks_config['separate_by_subject'] = not new_blocks_config['use_blocks']
                
                new_blocks_count = len(custom_blocks)
                if new_blocks_count != old_blocks_count:
                    changes['blocks_count'] = {'old': old_blocks_count, 'new': new_blocks_count}
        
        # Habilidades das questões
        question_skills_raw = data.get('question_skills', {})
        question_skills_ids = _resolve_question_skills_to_ids(question_skills_raw) if question_skills_raw else None
        
        if question_skills_ids:
            changes['skills_updated'] = True
        
        # Alternativas customizadas (opcional)
        questions_options = data.get('questions_options', {})
        
        # 6. Regenerar estrutura completa
        use_blocks = new_blocks_config.get('use_blocks', gabarito.use_blocks)
        complete_structure = _generate_complete_structure(
            num_questions=new_num_questions,
            use_blocks=use_blocks,
            blocks_config=new_blocks_config,
            questions_options=questions_options if questions_options else {},
            question_skills=question_skills_ids
        )
        new_blocks_config['topology'] = complete_structure
        
        # 7. Regenerar coordenadas
        try:
            from app.services.cartao_resposta.coordinate_generator import CoordinateGenerator
            coord_generator = CoordinateGenerator()
            new_coordinates = coord_generator.generate_coordinates(
                num_questions=new_num_questions,
                use_blocks=use_blocks,
                blocks_config=new_blocks_config,
                questions_options=questions_options if questions_options else {}
            )
        except Exception as coord_err:
            logging.error(f"Erro ao regenerar coordenadas: {str(coord_err)}", exc_info=True)
            return jsonify({"error": f"Erro ao regenerar coordenadas: {str(coord_err)}"}), 500
        
        # 8. Atualizar gabarito
        gabarito.num_questions = new_num_questions
        gabarito.use_blocks = use_blocks
        gabarito.blocks_config = new_blocks_config
        gabarito.coordinates = new_coordinates
        _apply_title_change(changes)
        
        # 9. Invalidar templates de blocos (forçar regeneração)
        gabarito.template_block_1 = None
        gabarito.template_block_2 = None
        gabarito.template_block_3 = None
        gabarito.template_block_4 = None
        gabarito.template_generated_at = None
        
        # 10. Atualizar correct_answers (resize por num_questions e/ou payload explícito)
        if new_num_questions != old_num_questions:
            current_answers = gabarito.correct_answers or {}
            resized_answers = {}
            
            for q in range(1, new_num_questions + 1):
                q_str = str(q)
                if q <= old_num_questions and q_str in current_answers:
                    resized_answers[q_str] = current_answers[q_str]
                else:
                    resized_answers[q_str] = "A"
            
            gabarito.correct_answers = resized_answers

        answers_changed = _apply_correct_answers_change(changes)
        # Resize implícito também exige recálculo se já houver resultados
        if (
            not answers_changed
            and new_num_questions != old_num_questions
            and corrections_count > 0
        ):
            # Com correções o gate estrutural já bloqueia; mantido por segurança.
            answers_changed = True
            changes["correct_answers_updated"] = True
        
        db.session.commit()

        if answers_changed:
            return _start_gabarito_recalculation(
                str(gabarito_id),
                user.get("id"),
                extra={
                    "success": True,
                    "message": "Estrutura e gabarito atualizados; recálculo iniciado",
                    "changes": changes if changes else None,
                },
            )
        
        # 11. Preparar resposta
        response_data = {
            "success": True,
            "gabarito_id": str(gabarito_id),
            "message": "Estrutura do cartão resposta atualizada com sucesso",
            "changes": changes if changes else None
        }
        
        # Adicionar aviso se já foi gerado
        if has_generations:
            response_data["warning"] = "Atenção: os cartões em PDF já gerados não refletem as alterações. É necessário gerar os cartões novamente para que as mudanças apareçam nos documentos impressos."
        
        return jsonify(response_data), 200
        
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao editar estrutura do gabarito {gabarito_id}: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao editar estrutura do gabarito"}), 500


@bp.route('/gabaritos/<string:gabarito_id>', methods=['PATCH', 'POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def patch_gabarito_correct_answers(gabarito_id: str):
    """
    Edita APENAS o gabarito (correct_answers) e dispara recálculo dos resultados.

    Body:
        { "correct_answers": { "1": "A", "2": "B", ... } }

    Métodos:
        - PATCH: semântica REST de edição parcial.
        - POST: mesmo corpo e comportamento; use no browser se o preflight CORS
          do ambiente não listar PATCH em Access-Control-Allow-Methods.

    Returns (202 em sucesso):
        { status, job_id, gabarito_id, polling_url, task_id?, recalculated_sync }

        Sempre **202 Accepted** quando o recálculo foi aceito/concluído com sucesso
        (incluindo execução síncrona). O cliente usa `status` e `recalculated_sync`
        para saber se precisa do polling; não use só o código HTTP para isso.
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404

        # Permissão: admin = qualquer; tecadm = seu city; outros = apenas criador
        if not _user_can_edit_gabarito(user, gabarito):
            return jsonify({"error": "Você não tem permissão para editar este gabarito"}), 403

        data = request.get_json() or {}
        if "correct_answers" not in data:
            return jsonify({"error": "Campo 'correct_answers' é obrigatório"}), 400

        from app.services.cartao_resposta.answer_sheet_recalculation_service import (
            validate_correct_answers_payload,
        )

        ok, err, normalized = validate_correct_answers_payload(
            data.get("correct_answers"),
            int(gabarito.num_questions or 0),
        )
        if not ok:
            return jsonify({"error": err}), 400

        gabarito.correct_answers = {str(k): v for k, v in normalized.items()}
        flag_modified(gabarito, "correct_answers")
        db.session.commit()

        return _start_gabarito_recalculation(
            str(gabarito_id),
            user.get("id"),
        )
    except Exception as e:
        db.session.rollback()
        logging.error("Erro ao editar gabarito %s: %s", gabarito_id, e, exc_info=True)
        return jsonify({"error": "Erro ao editar gabarito"}), 500


@bp.route('/gabaritos/<string:gabarito_id>/applications/<string:application_id>', methods=['DELETE'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def delete_gabarito_application(gabarito_id, application_id):
    """Exclui somente um ciclo do gabarito. Preserva o instrumento e os demais anos."""
    from app.models.answerSheetApplication import AnswerSheetApplication
    from app.models.answerSheetIdentityCode import AnswerSheetIdentityCode
    from app.models.answerSheetReportAggregate import AnswerSheetReportAggregate

    gabarito = AnswerSheetGabarito.query.get(gabarito_id)
    if not gabarito:
        return jsonify({"error": "Gabarito não encontrado"}), 404
    user = get_current_user_from_token()
    if not user or not _user_can_edit_gabarito(user, gabarito):
        return jsonify({"error": "Você não tem permissão para excluir esta aplicação"}), 403
    application = AnswerSheetApplication.query.get(application_id)
    if not application or str(application.gabarito_id) != str(gabarito_id):
        return jsonify({"error": "Aplicação não encontrada"}), 404
    try:
        deleted_results = AnswerSheetResult.query.filter_by(application_id=application.id).delete(
            synchronize_session=False
        )
        AnswerSheetReportAggregate.query.filter_by(application_id=application.id).delete(
            synchronize_session=False
        )
        if hasattr(AnswerSheetIdentityCode, "answer_sheet_application_id"):
            AnswerSheetIdentityCode.query.filter_by(
                answer_sheet_application_id=application.id
            ).delete(synchronize_session=False)
        db.session.delete(application)
        db.session.commit()
        return jsonify({
            "message": "Aplicação do gabarito excluída",
            "gabarito_id": gabarito_id,
            "application_id": application_id,
            "deleted_results": deleted_results,
        }), 200
    except Exception as exc:
        db.session.rollback()
        logging.error("Erro ao excluir aplicação do gabarito: %s", exc, exc_info=True)
        return jsonify({"error": "Erro ao excluir aplicação do gabarito"}), 500


@bp.route('/<string:gabarito_id>', methods=['DELETE'])  # Rota alternativa para compatibilidade
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def delete_gabarito(gabarito_id):
    """
    Exclui um gabarito individual
    
    Returns:
        Confirmação de exclusão
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Buscar gabarito
        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404
        
        # Verificar permissão (admin = qualquer; tecadm = seu city; outros = apenas criador)
        if not _user_can_edit_gabarito(user, gabarito):
            return jsonify({"error": "Você não tem permissão para excluir este gabarito"}), 403
        
        confirm = (request.args.get("confirm") or "").strip().lower()
        body = request.get_json(silent=True) or {}
        if confirm not in {"true", "1", "yes"} and str(body.get("confirm", "")).lower() not in {"true", "1", "yes"}:
            return jsonify({
                "error": "Exclusão completa do gabarito exige confirmação explícita (confirm=true).",
                "requires_confirmation": True,
            }), 400

        # Excluir resultados de todos os ciclos do instrumento
        results_deleted = AnswerSheetResult.query.filter_by(gabarito_id=gabarito_id).delete()
        if results_deleted > 0:
            logging.info(f"Excluídos {results_deleted} resultados relacionados ao gabarito {gabarito_id}")
        
        # Excluir gabarito
        db.session.delete(gabarito)
        db.session.commit()
        
        from app.models.answerSheetApplication import AnswerSheetApplication

        AnswerSheetApplication.query.filter_by(gabarito_id=str(gabarito_id)).delete(
            synchronize_session=False
        )

        logging.info(f"Gabarito {gabarito_id} excluído por usuário {user['id']}")
        
        return jsonify({
            "message": "Gabarito excluído com sucesso",
            "gabarito_id": gabarito_id
        }), 200
        
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao excluir gabarito: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao excluir gabarito: {str(e)}"}), 500


@bp.route('/manual-entry', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def get_manual_answer_sheet_entry():
    """
    Dados para a tela de entrada manual (cartão resposta ou prova física com gabarito).

    Query: gabarito_id OU test_id (pelo menos um), student_id (obrigatório).
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        student_id = (request.args.get("student_id") or "").strip()
        if not student_id:
            return jsonify({"error": "student_id é obrigatório"}), 400

        payload = get_manual_entry_form(
            gabarito_id=request.args.get("gabarito_id"),
            test_id=request.args.get("test_id"),
            student_id=student_id,
            user=user,
        )
        return jsonify(payload), 200
    except ManualAnswerSheetError as e:
        return jsonify({"error": e.message}), e.status_code
    except Exception as e:
        logging.error(f"Erro em manual-entry GET: {e}", exc_info=True)
        return jsonify({"error": "Erro ao carregar formulário de entrada manual"}), 500


@bp.route('/manual-correction', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def post_manual_answer_sheet_correction():
    """
    Registra respostas marcadas no cartão sem usar imagem/OMR.
    Escopo: cartão resposta (gabarito) e prova física (gabarito ligado ao test_id).

    Body:
        gabarito_id (opcional), test_id (opcional) — pelo menos um
        student_id (obrigatório)
        answers: { "1": "A", "2": null, ... } — vazio/null = em branco
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json() or {}
        student_id = (data.get("student_id") or "").strip()
        if not student_id:
            return jsonify({"error": "student_id é obrigatório"}), 400

        raw_answers = data.get("answers")
        if raw_answers is None:
            return jsonify({"error": "Campo 'answers' é obrigatório"}), 400

        result = submit_manual_correction(
            gabarito_id=data.get("gabarito_id"),
            test_id=data.get("test_id"),
            student_id=student_id,
            raw_answers=raw_answers,
            user=user,
        )
        return jsonify(result), 200
    except ManualAnswerSheetError as e:
        return jsonify({"error": e.message}), e.status_code
    except Exception as e:
        logging.error(f"Erro em manual-correction POST: {e}", exc_info=True)
        return jsonify({"error": "Erro ao registrar respostas manuais"}), 500


@bp.route('/gabarito/<string:gabarito_id>/students', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def get_gabarito_students(gabarito_id):
    """
    Lista alunos das turmas-alvo do gabarito (escopo de geração/relatório).

    Query opcional: class_id, grade_id, school_id, flat (true/1 para lista plana).
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        context = get_current_tenant_context()
        if not context or not context.city_id:
            return jsonify({"error": "Contexto de município é obrigatório"}), 400

        flat_raw = (request.args.get("flat") or "").strip().lower()
        flat = flat_raw in ("1", "true", "yes")

        payload = list_students_for_gabarito(
            gabarito_id=gabarito_id,
            user=user,
            city_id=str(context.city_id),
            class_id=request.args.get("class_id"),
            grade_id=request.args.get("grade_id"),
            school_id=request.args.get("school_id"),
            flat=flat,
        )
        return jsonify(payload), 200
    except ManualAnswerSheetError as e:
        return jsonify({"error": e.message}), e.status_code
    except Exception as e:
        logging.error(f"Erro em gabarito students GET: {e}", exc_info=True)
        return jsonify({"error": "Erro ao listar alunos do gabarito"}), 500


@bp.route('/correct-new', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
@requires_city_context
def correct_answer_sheet_new_pipeline():
    """
    🆕 ROTA DE TESTE - Novo Pipeline OMR Robusto
    
    Corrige cartão resposta usando o NOVO pipeline determinístico
    baseado em JSON de topologia.
    
    DIFERENÇAS do pipeline antigo:
    - ✅ Suporta alternativas variáveis (2, 3, 4, 5 opções)
    - ✅ Grid matemático baseado no JSON
    - ✅ Validação rigorosa (rejeita imagens inválidas)
    - ✅ Determinístico (mesma entrada = mesma saída)
    
    Body (JSON):
    {
        "image": "data:image/jpeg;base64,..."
    }
    
    OU upload de arquivo (form-data):
    - Campo: image (arquivo)
    
    Returns:
        Resultado completo da correção com o novo sistema
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        logging.info("🆕 Usando NOVO pipeline OMR robusto (correction_new_grid)")
        
        # Obter imagem
        image_data = None
        
        # Tentar obter de JSON
        try:
            data = request.get_json() or {}
            if 'image' in data:
                single_image = data['image']
                if single_image.startswith('data:image'):
                    single_image_clean = single_image.split(',')[1]
                else:
                    single_image_clean = single_image
                image_data = base64.b64decode(single_image_clean)
        except:
            pass
        
        # Tentar obter de form-data (arquivo)
        if not image_data and 'image' in request.files:
            file = request.files['image']
            if file and file.filename:
                image_data = file.read()
        
        # Tentar obter de form-data (base64)
        if not image_data:
            image_base64 = request.form.get('image')
            if image_base64:
                if image_base64.startswith('data:image'):
                    image_base64_clean = image_base64.split(',')[1]
                else:
                    image_base64_clean = image_base64
                image_data = base64.b64decode(image_base64_clean)
        
        if not image_data:
            return jsonify({"error": "Imagem não fornecida"}), 400
        
        # Processar com NOVO pipeline (detecção automática de QR code)
        corrector = AnswerSheetCorrectionNewGrid(debug=Config.OMR_DEBUG)
        
        result = corrector.corrigir_cartao_resposta(
            image_data=image_data,
            auto_detect_qr=True  # Detecta QR code automaticamente
        )
        
        if result.get('success'):
            # Buscar nome do aluno se tiver student_id
            student_name = None
            if result.get('student_id'):
                student = Student.query.get(result['student_id'])
                if student:
                    student_name = student.name
            
            logging.info(
                f"✅ NOVO PIPELINE: Correção processada com sucesso - "
                f"{result['correct_answers']}/{result['total_questions']} corretas "
                f"({result['score']:.1f}%)"
                f"{' [ALUNO AUSENTE — não salvo]' if result.get('aluno_ausente') else ''}"
            )

            message = (
                "Aluno marcado como ausente. O cartão não gerou nota."
                if result.get("aluno_ausente")
                else "Correção processada com sucesso (NOVO PIPELINE)"
            )
            
            return jsonify({
                "message": message,
                "system": "new_grid_pipeline",
                "student_id": result.get('student_id'),
                "student_name": student_name,
                "gabarito_id": result.get('gabarito_id'),
                "test_id": result.get('test_id'),
                "aluno_ausente": bool(result.get("aluno_ausente")),
                "aluno_ausente_fill_ratio": result.get("aluno_ausente_fill_ratio"),
                "motivo_ausencia": result.get("motivo_ausencia"),
                "saved": bool(result.get("saved")),
                "status": result.get("status", "corrigido"),
                "needs_review_reason": result.get("needs_review_reason"),
                "identity_source": result.get("identity_source"),
                "identity_confidence": result.get("identity_confidence"),
                "idgrid_checksum_ok": result.get("idgrid_checksum_ok"),
                "identity_mismatch": result.get("identity_mismatch"),
                "correct": result['correct_answers'],
                "wrong": result['wrong_answers'],
                "blank": result['blank_answers'],
                "invalid": result['invalid_answers'],
                "total": result['total_questions'],
                "score": result['score'],
                "percentage": result['score'],  # Alias para compatibilidade
                # Respostas em múltiplos formatos:
                "detailed_answers": result['detailed_answers'],  # Lista: [{question, marked, correct, is_correct}]
                "student_answers": result['student_answers'],    # Dict: {1: "A", 2: "B"}
                "answer_key": result['answer_key']               # Dict: {1: "C", 2: "D"}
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
        
    except Exception as e:
        logging.error(f"Erro ao corrigir com novo pipeline: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao corrigir: {str(e)}"}), 500


@bp.route('/gabaritos', methods=['DELETE'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def bulk_delete_gabaritos():
    """
    Exclui múltiplos gabaritos em massa
    
    Body (JSON):
        {
            "ids": ["gabarito_id_1", "gabarito_id_2", ...]
        }
    
    Returns:
        Confirmação de exclusão com estatísticas
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Obter dados da requisição
        data = request.get_json()
        if not data or 'ids' not in data:
            return jsonify({"error": "Lista de 'ids' é obrigatória no corpo da requisição"}), 400
        
        gabarito_ids = data.get('ids', [])
        if not isinstance(gabarito_ids, list):
            return jsonify({"error": "O campo 'ids' deve ser uma lista"}), 400
        
        if not gabarito_ids:
            return jsonify({"message": "Nenhum ID de gabarito fornecido para exclusão"}), 200
        
        # Buscar gabaritos
        gabaritos = AnswerSheetGabarito.query.filter(
            AnswerSheetGabarito.id.in_(gabarito_ids)
        ).all()
        
        # Filtrar apenas os gabaritos que o usuário pode editar (admin = todos; tecadm = seu city; outros = criador)
        gabaritos_to_delete = [g for g in gabaritos if _user_can_edit_gabarito(user, g)]
        
        if not gabaritos_to_delete:
            return jsonify({
                "message": "Nenhum gabarito encontrado ou você não tem permissão para excluir os gabaritos fornecidos",
                "deleted_count": 0,
                "requested_count": len(gabarito_ids)
            }), 200
        
        # Contar quantos foram encontrados vs solicitados
        deleted_ids = [str(g.id) for g in gabaritos_to_delete]
        not_found_ids = [gid for gid in gabarito_ids if gid not in deleted_ids]
        
        confirm = str((data or {}).get("confirm", "")).lower()
        if confirm not in {"true", "1", "yes"}:
            return jsonify({
                "error": "Exclusão completa de gabaritos exige confirmação explícita (confirm=true).",
                "requires_confirmation": True,
            }), 400

        # Excluir resultados relacionados primeiro
        total_results_deleted = 0
        for gabarito in gabaritos_to_delete:
            results_deleted = AnswerSheetResult.query.filter_by(gabarito_id=str(gabarito.id)).delete()
            total_results_deleted += results_deleted
        
        # Excluir gabaritos
        for gabarito in gabaritos_to_delete:
            db.session.delete(gabarito)
        
        db.session.commit()
        
        if total_results_deleted > 0:
            logging.info(f"Excluídos {total_results_deleted} resultados relacionados aos gabaritos")
        
        logging.info(f"{len(gabaritos_to_delete)} gabaritos excluídos por usuário {user['id']}")
        
        response = {
            "message": f"{len(gabaritos_to_delete)} gabarito(s) excluído(s) com sucesso",
            "deleted_count": len(gabaritos_to_delete),
            "requested_count": len(gabarito_ids),
            "deleted_ids": deleted_ids,
            "results_deleted": total_results_deleted
        }
        
        if not_found_ids:
            response["not_found_or_unauthorized_ids"] = not_found_ids
            response["message"] += f". {len(not_found_ids)} gabarito(s) não encontrado(s) ou sem permissão"
        
        return jsonify(response), 200
        
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao excluir gabaritos em massa: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao excluir gabaritos: {str(e)}"}), 500


@bp.route('/results', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
def list_answer_sheet_results():
    """
    Lista resultados de correção de cartões resposta (AnswerSheetResult)
    
    Query params:
        - gabarito_id (opcional): Filtrar por gabarito específico
        - student_id (opcional): Filtrar por aluno específico
        - page (opcional): Número da página (padrão: 1)
        - per_page (opcional): Resultados por página (padrão: 20, máximo: 100)
    
    Returns:
        Lista de resultados com paginação
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Obter parâmetros de query
        gabarito_id = request.args.get('gabarito_id')
        student_id = request.args.get('student_id')
        page = int(request.args.get('page', 1))
        per_page = min(int(request.args.get('per_page', 20)), 100)
        
        # Construir query base
        query = AnswerSheetResult.query
        
        # Aplicar filtros
        if gabarito_id:
            query = query.filter_by(gabarito_id=gabarito_id)
        
        if student_id:
            query = query.filter_by(student_id=student_id)
        
        # Filtrar por permissões do usuário
        if str(user.get('role') or '').lower() == 'professor':
            # Professor vê apenas resultados de seus gabaritos; admin/aplicador/tecadm veem todos do tenant
            from app.models.answerSheetGabarito import AnswerSheetGabarito
            gabaritos_ids = [g.id for g in AnswerSheetGabarito.query.filter_by(created_by=user['id']).all()]
            query = query.filter(AnswerSheetResult.gabarito_id.in_(gabaritos_ids))
        
        # Ordenar por data de correção (mais recentes primeiro)
        query = query.order_by(AnswerSheetResult.corrected_at.desc())
        
        # Paginar
        pagination = query.paginate(page=page, per_page=per_page, error_out=False)
        
        # Formatar resultados
        results = []
        for result in pagination.items:
            # Buscar informações do aluno
            student = Student.query.get(result.student_id)
            student_name = student.name if student else "Desconhecido"
            
            # Buscar informações do gabarito
            from app.models.answerSheetGabarito import AnswerSheetGabarito
            gabarito = AnswerSheetGabarito.query.get(result.gabarito_id)
            gabarito_title = gabarito.title if gabarito else "Gabarito não encontrado"
            
            results.append({
                'id': result.id,
                'gabarito_id': result.gabarito_id,
                'gabarito_title': gabarito_title,
                'student_id': result.student_id,
                'student_name': student_name,
                'correct_answers': result.correct_answers,
                'total_questions': result.total_questions,
                'incorrect_answers': result.incorrect_answers,
                'unanswered_questions': result.unanswered_questions,
                'answered_questions': result.answered_questions,
                'score_percentage': result.score_percentage,
                'grade': result.grade,
                'proficiency': result.proficiency,
                'classification': result.classification,
                'corrected_at': result.corrected_at.isoformat() if result.corrected_at else None,
                'detection_method': result.detection_method
            })
        
        return jsonify({
            'results': results,
            'page': page,
            'per_page': per_page,
            'total': pagination.total,
            'pages': pagination.pages,
            'has_next': pagination.has_next,
            'has_prev': pagination.has_prev
        }), 200
        
    except Exception as e:
        logging.error(f"❌ Erro ao listar resultados: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro interno do servidor"}), 500


@bp.route('/result/<string:result_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
def get_answer_sheet_result(result_id):
    """
    Busca detalhes de um resultado específico de correção de cartão resposta
    
    Returns:
        Detalhes completos do resultado incluindo respostas detectadas
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        
        # Buscar resultado
        result = AnswerSheetResult.query.get(result_id)
        if not result:
            return jsonify({"error": "Resultado não encontrado"}), 404
        
        # Verificar permissões
        if user['role'] == 'professor':
            from app.models.answerSheetGabarito import AnswerSheetGabarito
            gabarito = AnswerSheetGabarito.query.get(result.gabarito_id)
            if not gabarito or gabarito.created_by != user['id']:
                return jsonify({"error": "Você não tem permissão para ver este resultado"}), 403
        
        # Buscar informações do aluno
        student = Student.query.get(result.student_id)
        student_name = student.name if student else "Desconhecido"
        
        # Buscar informações do gabarito
        from app.models.answerSheetGabarito import AnswerSheetGabarito
        gabarito = AnswerSheetGabarito.query.get(result.gabarito_id)
        gabarito_title = gabarito.title if gabarito else "Gabarito não encontrado"
        gabarito_correct_answers = gabarito.correct_answers if gabarito else {}
        
        # Buscar topologia para saber quantas alternativas cada questão tem
        blocks_config = gabarito.blocks_config if gabarito else {}
        topology = blocks_config.get('topology', {}) if isinstance(blocks_config, dict) else {}
        blocks = topology.get('blocks', [])
        
        # Mapear alternativas e skills por questão (topology em blocks_config)
        alternatives_map = {}
        skills_map = {}
        for block in blocks:
            for question in block.get('questions', []):
                q_num = question.get('q')
                alternatives = question.get('alternatives', [])
                alternatives_map[q_num] = alternatives
                skills_map[q_num] = question.get('skills', [])
        
        # Carregar Skills para enriquecer detailed_questions
        all_skill_ids = set()
        for ids in skills_map.values():
            all_skill_ids.update(str(sid) for sid in ids if sid)
        skills_by_id = {}
        if all_skill_ids:
            skills_list = Skill.query.filter(Skill.id.in_(all_skill_ids)).all()
            skills_by_id = {str(s.id): s for s in skills_list}
        
        # Construir lista detalhada de questões ordenada
        detailed_questions = []
        detected_answers_dict = result.detected_answers if isinstance(result.detected_answers, dict) else {}
        
        # Obter todas as questões e ordenar numericamente
        all_questions = set(detected_answers_dict.keys()) | set(gabarito_correct_answers.keys())
        sorted_questions = sorted([int(q) for q in all_questions if str(q).isdigit()])
        
        for q_num in sorted_questions:
            q_str = str(q_num)
            student_answer = detected_answers_dict.get(q_str)
            correct_answer = gabarito_correct_answers.get(q_str) or gabarito_correct_answers.get(q_num)
            
            # Determinar número de alternativas
            alternatives = alternatives_map.get(q_num, ['A', 'B', 'C', 'D'])
            num_alternatives = len(alternatives)
            
            # Determinar se acertou
            if student_answer is None:
                status = "blank"
                is_correct = False
            elif student_answer == correct_answer:
                status = "correct"
                is_correct = True
            else:
                status = "incorrect"
                is_correct = False
            
            # Skills da questão (da topology)
            skill_ids = skills_map.get(q_num, [])
            skills_payload = [
                {"id": str(skills_by_id[sid].id), "code": skills_by_id[sid].code, "description": skills_by_id[sid].description}
                for sid in skill_ids
                if sid and str(sid) in skills_by_id
            ]
            
            detailed_questions.append({
                "question": q_num,
                "alternatives": alternatives,
                "num_alternatives": num_alternatives,
                "student_answer": student_answer,
                "correct_answer": correct_answer,
                "is_correct": is_correct,
                "status": status,
                "skills": skills_payload
            })
        
        return jsonify({
            'id': result.id,
            'gabarito_id': result.gabarito_id,
            'gabarito_title': gabarito_title,
            'student_id': result.student_id,
            'student_name': student_name,
            
            # Estatísticas
            'correct_answers': result.correct_answers,
            'total_questions': result.total_questions,
            'incorrect_answers': result.incorrect_answers,
            'unanswered_questions': result.unanswered_questions,
            'answered_questions': result.answered_questions,
            'score_percentage': result.score_percentage,
            'grade': result.grade,
            'proficiency': result.proficiency,
            'classification': result.classification,
            
            # Metadados
            'corrected_at': result.corrected_at.isoformat() if result.corrected_at else None,
            'detection_method': result.detection_method,
            
            # Questões detalhadas (NOVO - formato simplificado)
            'detailed_questions': detailed_questions
        }), 200
        
    except Exception as e:
        logging.error(f"❌ Erro ao buscar resultado: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro interno do servidor"}), 500


# ============================================================================
# RESULTADOS AGREGADOS (cartões resposta) — semelhante a evaluation_results
# ============================================================================

def _is_valid_filter(value):
    return value and str(value).strip().lower() != 'all'


def _parse_cartao_periodo_bounds(periodo: str) -> Tuple[datetime, datetime]:
    """periodo no formato YYYY-MM → primeiro e último dia do mês (datetime 00:00)."""
    s = str(periodo).strip()
    m = re.match(r"^(\d{4})-(\d{2})$", s)
    if not m:
        raise ValueError("Use o formato YYYY-MM (ex.: 2026-04).")
    year, month = int(m.group(1)), int(m.group(2))
    if month < 1 or month > 12:
        raise ValueError("Mês deve estar entre 01 e 12.")
    last = monthrange(year, month)[1]
    return datetime(year, month, 1), datetime(year, month, last)


def _periodo_bounds_dados_cartao() -> None:
    """
    Período (YYYY-MM) só facilita achar o gabarito em opcoes-filtros.
    Resultados do instrumento selecionado ignoram o mês de correção.
    """
    return None


def _validar_periodo_query_cartao(periodo_raw) -> Optional[str]:
    """Valida YYYY-MM e devolve o valor limpo (ou None)."""
    if not periodo_raw or not str(periodo_raw).strip():
        return None
    valor = str(periodo_raw).strip()
    _parse_cartao_periodo_bounds(valor)
    return valor


def _apply_answer_sheet_result_period_filter(
    query,
    periodo_bounds: Optional[Tuple[datetime, datetime]],
    *,
    apenas_busca_gabarito: bool = False,
):
    """Restringe por corrected_at no mês somente quando `apenas_busca_gabarito=True`."""
    if not apenas_busca_gabarito or periodo_bounds is None:
        return query
    dt_inicio, dt_fim = periodo_bounds
    end_exclusive = dt_fim + timedelta(days=1)
    return query.filter(
        AnswerSheetResult.corrected_at.isnot(None),
        AnswerSheetResult.corrected_at >= dt_inicio,
        AnswerSheetResult.corrected_at < end_exclusive,
    )


def _dedupe_answer_sheet_results_latest_per_student(
    results: List[AnswerSheetResult],
) -> List[AnswerSheetResult]:
    """
    Um aluno conta uma vez por gabarito nas agregações. Se houver vários AnswerSheetResult
    para o mesmo student_id, mantém o mais recente (corrected_at maior; desempate por id).
    Registros sem corrected_at perdem para qualquer um com data.
    """
    if not results:
        return []

    def _prefer_newer(a: AnswerSheetResult, b: AnswerSheetResult) -> AnswerSheetResult:
        ta, tb = a.corrected_at, b.corrected_at
        if ta is not None and tb is None:
            return a
        if ta is None and tb is not None:
            return b
        if ta is not None and tb is not None and ta != tb:
            return a if ta > tb else b
        return a if str(a.id) >= str(b.id) else b

    by_student: Dict[str, AnswerSheetResult] = {}
    for r in results:
        sid = str(r.student_id)
        if sid not in by_student:
            by_student[sid] = r
        else:
            by_student[sid] = _prefer_newer(r, by_student[sid])
    return list(by_student.values())


def _questoes_do_gabarito_cartao(gabarito) -> List[int]:
    """Números das questões do gabarito (para gabarito sem blocos por disciplina)."""
    import json

    correct = getattr(gabarito, "correct_answers", None)
    if isinstance(correct, str):
        try:
            correct = json.loads(correct)
        except Exception:
            correct = None
    nums: List[int] = []
    for key in (correct or {}).keys():
        try:
            nums.append(int(key))
        except (TypeError, ValueError):
            continue
    return sorted(nums)


def _load_cartao_roster_and_results(
    gabarito_id: str,
    class_ids: List[Any],
    periodo_bounds=None,
    alunos_filtro=None,
    *,
    somente_corrigidos: bool = False,
) -> Tuple[List[AnswerSheetResult], List[Student]]:
    """
    Roster (alunos atuais ∪ snapshots na turma) + resultados do gabarito no escopo.
    Alinhado a evaluation_results com class_id_snapshot.

    ``somente_corrigidos=True``: só quem tem AnswerSheetResult (ranking).
    Estatísticas e tabela detalhada usam o default False: matrícula completa
    (faltosos com status pendente) e corrigidos no numerador das métricas.
    """
    from app.services.answer_sheet_result_snapshot import (
        query_answer_sheet_results_for_class_group,
        student_ids_for_answer_sheet_class_group,
    )

    from app.services.cartao_resposta.answer_sheet_audience import (
        apply_gabarito_audience,
        filter_students_for_gabarito,
    )

    if not gabarito_id or not class_ids:
        return [], []

    base_students = apply_gabarito_audience(
        Student.query.filter(Student.class_id.in_(class_ids)), gabarito_id
    ).all()
    base_ids = {s.id for s in base_students}
    merged_ids = student_ids_for_answer_sheet_class_group(
        str(gabarito_id), class_ids, base_ids
    )
    students = (
        Student.query.filter(Student.id.in_(list(merged_ids))).all() if merged_ids else []
    )
    # Snapshot da turma traz quem já teve resultado nela. No ADAP isso não pode
    # repor o aluno regular: previstos e participação ficam só com quem está marcado.
    students = filter_students_for_gabarito(students, gabarito_id)
    allowed_ids = {str(student.id) for student in students}
    _rq = query_answer_sheet_results_for_class_group(
        str(gabarito_id), class_ids, list(base_ids)
    )
    _rq = _apply_answer_sheet_result_period_filter(_rq, periodo_bounds)
    results = [
        row for row in _dedupe_answer_sheet_results_latest_per_student(_rq.all())
        if str(row.student_id) in allowed_ids
    ]
    # Resultados/participação de prova regular: ADAP 3 fora.
    # Gabarito dedicado ADAP 3: mantém o nível 3 (geração continua permitida).
    from app.services.alunos_resultado_filtro import aplicar_universo_alunos
    from app.services.cartao_resposta.answer_sheet_audience import gabarito_adap_level
    from app.models.answerSheetGabarito import AnswerSheetGabarito

    gab = AnswerSheetGabarito.query.get(str(gabarito_id))
    incluir_adap3 = gabarito_adap_level(gab) == 3
    students, results = aplicar_universo_alunos(
        students,
        alunos_filtro or "todos",
        results,
        incluir_adap3=incluir_adap3,
    )

    # Resultado de aluno ausente em todas as disciplinas (marcado ou tudo em branco)
    # não é participação: o aluno continua na matrícula, mas sem resultado.
    if gab is not None and results:
        from app.services.cartao_resposta.proficiency_by_subject import (
            result_absent_in_all_subjects,
        )

        fallback_questoes = _questoes_do_gabarito_cartao(gab)
        results = [
            row
            for row in results
            if not result_absent_in_all_subjects(
                row.proficiency_by_subject,
                row.detected_answers,
                getattr(gab, "blocks_config", None),
                fallback_questoes,
            )
        ]

    if somente_corrigidos:
        by_id = {s.id: s for s in students}
        # Preserva ordem dos resultados; só alunos com correção entram no universo.
        students = [by_id[r.student_id] for r in results if r.student_id in by_id]
        results = [r for r in results if r.student_id in by_id]

    return results, students


def _school_ids_com_correcao_cartao_no_periodo(
    gabarito_id: str, school_ids: List[str], periodo_bounds: Tuple[datetime, datetime]
) -> set:
    """IDs de escolas (como string) com pelo menos uma correção do gabarito no período."""
    if not school_ids:
        return set()
    class_ids = [c.id for c in Class.query.filter(Class.school_id.in_(school_ids)).all()]
    if not class_ids:
        return set()
    stu = [s.id for s in Student.query.filter(Student.class_id.in_(class_ids)).all()]
    if not stu:
        return set()
    from app.services.application_cycle_service import scope_answer_sheet_query

    _rq = scope_answer_sheet_query(
        AnswerSheetResult.query.filter(
            AnswerSheetResult.gabarito_id == gabarito_id,
            AnswerSheetResult.student_id.in_(stu),
        ),
        AnswerSheetResult,
        gabarito_id,
    )
    _rq = _apply_answer_sheet_result_period_filter(
        _rq, periodo_bounds, apenas_busca_gabarito=True
    )
    hit_students = {row[0] for row in _rq.with_entities(AnswerSheetResult.student_id).distinct().all()}
    if not hit_students:
        return set()
    classes_hit = Student.query.filter(Student.id.in_(hit_students)).with_entities(Student.class_id).distinct().all()
    cids = [c[0] for c in classes_hit if c[0]]
    if not cids:
        return set()
    return {str(c.school_id) for c in Class.query.filter(Class.id.in_(cids)).all() if c.school_id}


def _determinar_escopo_busca_cartao(
    estado, municipio, escola, serie, turma, gabarito, user=None, periodo_bounds=None
):
    """
    Determina o escopo de busca para resultados agregados de cartões resposta.
    Escolas = escolas do município que têm pelo menos um resultado do gabarito (quando gabarito selecionado).
    """
    try:
        from app.permissions import get_user_permission_scope
        permissao = get_user_permission_scope(user) if user else {'permitted': True, 'scope': 'all'}
        if not permissao.get('permitted'):
            return None

        municipio_id = None
        city_data = None
        if _is_valid_filter(municipio):
            city = City.query.get(municipio) or City.query.filter(City.name.ilike(f"%{municipio}%")).first()
            if city:
                municipio_id = city.id
                city_data = city
        elif _is_valid_filter(estado):
            city = City.query.filter(City.state.ilike(f"%{estado}%")).first()
            if city:
                municipio_id = city.id
                city_data = city
        if not municipio_id:
            return None

        if user and permissao.get('scope') == 'municipio' and str(user.get('city_id')) != str(municipio_id):
            return None

        escolas = []
        gabarito_id = str(gabarito).strip() if _is_valid_filter(gabarito) else None

        if gabarito_id:
            # Validar acesso ao gabarito:
            # - Admin/tecadm/diretor/coordenador: basta existir
            # - Professor: pode acessar se (a) criou OU (b) o gabarito está vinculado a turma/escola em que ele está vinculado
            g = AnswerSheetGabarito.query.get(gabarito_id)
            if not g:
                return None
            if user and str(user.get('role') or '').lower() == 'professor':
                created_by_ok = str(getattr(g, "created_by", None) or "") == str(user.get("id"))
                vinculado_ok = False
                try:
                    from app.models.teacher import Teacher
                    from app.models.teacherClass import TeacherClass

                    teacher = Teacher.query.filter_by(user_id=user["id"]).first()
                    if teacher:
                        tc = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                        teacher_class_ids = [t.class_id for t in tc if t.class_id]
                        if teacher_class_ids:
                            teacher_school_ids = list(
                                {
                                    c.school_id
                                    for c in Class.query.filter(Class.id.in_(teacher_class_ids)).all()
                                    if c.school_id
                                }
                            )
                            vinculado_ok = (
                                (getattr(g, "class_id", None) in teacher_class_ids)
                                or (getattr(g, "school_id", None) in teacher_school_ids)
                            )
                except Exception:
                    vinculado_ok = False
                # Caso city/escopos múltiplos: school_id/class_id podem ser nulos; validar pelo escopo real
                # (union de gerações/batch/resultados) intersectando com as turmas do professor.
                if not vinculado_ok:
                    try:
                        from app.report_analysis.answer_sheet_report_builder import (
                            union_target_class_ids_for_gabarito,
                        )

                        allowed = set()
                        try:
                            from app.permissions.utils import get_teacher_classes

                            allowed = {str(x) for x in (get_teacher_classes(user["id"]) or []) if x}
                        except Exception:
                            allowed = set()
                        if allowed:
                            tgt = {str(x) for x in (union_target_class_ids_for_gabarito(g) or set()) if x}
                            vinculado_ok = bool(tgt & allowed)
                    except Exception:
                        pass
                if not (created_by_ok or vinculado_ok):
                    return None
            # Turmas que têm pelo menos um resultado deste gabarito (todos os meses de correção)
            from app.models.answerSheetResult import AnswerSheetResult as _ASR
            from app.services.application_cycle_service import scope_answer_sheet_query

            _rq = scope_answer_sheet_query(
                _ASR.query.filter_by(gabarito_id=gabarito_id),
                _ASR,
                gabarito_id,
            )
            results = _rq.all()
            student_ids = list({r.student_id for r in results})
            if not student_ids:
                return {'municipio_id': municipio_id, 'city_data': city_data, 'escolas': [], 'estado': estado, 'municipio': municipio, 'escola': escola, 'serie': serie, 'turma': turma, 'gabarito': gabarito}
            students = Student.query.filter(Student.id.in_(student_ids)).filter(Student.class_id.isnot(None)).all()
            class_ids = list({s.class_id for s in students})
            if not class_ids:
                return {'municipio_id': municipio_id, 'city_data': city_data, 'escolas': [], 'estado': estado, 'municipio': municipio, 'escola': escola, 'serie': serie, 'turma': turma, 'gabarito': gabarito}
            classes = Class.query.filter(Class.id.in_(class_ids)).all()
            school_ids = list({c.school_id for c in classes if c.school_id})
            if not school_ids:
                return {'municipio_id': municipio_id, 'city_data': city_data, 'escolas': [], 'estado': estado, 'municipio': municipio, 'escola': escola, 'serie': serie, 'turma': turma, 'gabarito': gabarito}
            escolas = School.query.filter(School.id.in_(school_ids), School.city_id == municipio_id).all()
            if _is_valid_filter(escola):
                escolas = [e for e in escolas if str(e.id) == str(escola)]
        else:
            if _is_valid_filter(escola):
                school = School.query.filter(School.id == escola).first() or School.query.filter(School.name.ilike(f"%{escola}%")).first()
                if school and (not municipio_id or school.city_id == municipio_id):
                    escolas = [school]
            else:
                escolas = School.query.filter_by(city_id=municipio_id).all()

        if user and permissao.get('scope') == 'escola':
            if user.get('role') in ['diretor', 'coordenador']:
                from app.models.manager import Manager
                manager = Manager.query.filter_by(user_id=user['id']).first()
                escolas = [e for e in escolas if manager and str(e.id) == str(manager.school_id)] if manager else []
            elif user.get('role') == 'professor':
                from app.models.teacher import Teacher
                from app.models.teacherClass import TeacherClass
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    tc = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                    teacher_class_ids = [t.class_id for t in tc]
                    if teacher_class_ids:
                        teacher_school_ids = list({c.school_id for c in Class.query.filter(Class.id.in_(teacher_class_ids)).all() if c.school_id})
                        escolas = [e for e in escolas if e.id in teacher_school_ids]
                    else:
                        escolas = []

        return {
            'municipio_id': municipio_id,
            'city_data': city_data,
            'escolas': escolas,
            'estado': estado,
            'municipio': municipio,
            'escola': escola,
            'serie': serie,
            'turma': turma,
            'gabarito': gabarito,
        }
    except Exception as e:
        logging.error(f"Erro ao determinar escopo cartão: {str(e)}", exc_info=True)
        return None


def _determinar_nivel_granularidade_cartao(estado, municipio, escola, serie, turma, gabarito):
    if not _is_valid_filter(gabarito):
        return "municipio" if _is_valid_filter(municipio) else "estado"
    if _is_valid_filter(turma):
        return "turma"
    if _is_valid_filter(serie):
        return "serie"
    if _is_valid_filter(escola):
        return "escola"
    return "municipio"


def _get_nome_granularidade_cartao(nivel, scope_info, escola_nome, serie_nome):
    if nivel == "turma":
        return f"Turma - {serie_nome}" if serie_nome else "Turma"
    if nivel == "serie":
        return serie_nome or "Série"
    if nivel == "escola":
        return escola_nome or "Escola"
    if nivel == "municipio":
        city = scope_info.get('city_data')
        return city.name if city else "Município"
    return "Geral"


def _get_empty_statistics_gerais_cartao(scope_info, nivel_granularidade):
    city_data = scope_info.get('city_data')
    escola_nome = None
    serie_nome = None

    # Mesmo sem alunos/turmas no recorte, devolver o "contexto" selecionado (UX)
    try:
        if scope_info.get('escola') and _is_valid_filter(scope_info.get('escola')):
            s = School.query.get(scope_info['escola'])
            escola_nome = s.name if s else None
    except Exception:
        escola_nome = None

    try:
        if scope_info.get('serie') and _is_valid_filter(scope_info.get('serie')):
            g = Grade.query.get(scope_info['serie'])
            serie_nome = g.name if g else None
    except Exception:
        serie_nome = None

    # Se houver gabarito, tentar inferir a série a partir dele (ex.: gabarito por série)
    try:
        if serie_nome is None and scope_info.get('gabarito') and _is_valid_filter(scope_info.get('gabarito')):
            gab = AnswerSheetGabarito.query.get(str(scope_info.get('gabarito')).strip())
            if gab:
                if gab.grade_name and str(gab.grade_name).strip():
                    serie_nome = gab.grade_name.strip()
                elif gab.grade_id:
                    g = Grade.query.get(gab.grade_id)
                    serie_nome = g.name if g else None
    except Exception:
        pass

    return {
        "tipo": nivel_granularidade,
        "nome": _get_nome_granularidade_cartao(nivel_granularidade, scope_info, escola_nome, serie_nome),
        "estado": scope_info.get('estado', 'Todos os estados'),
        "municipio": city_data.name if city_data else "Todos os municípios",
        "escola": escola_nome,
        "serie": serie_nome,
        "total_escolas": 0,
        "total_series": 0,
        "total_turmas": 0,
        "total_gabaritos": 0,
        "total_alunos": 0,
        "alunos_participantes": 0,
        "alunos_pendentes": 0,
        "alunos_ausentes": 0,
        "percentual_comparecimento": 0.0,
        "nivel_classificacao": None,
        "media_nota_geral": 0.0,
        "media_proficiencia_geral": 0.0,
        "distribuicao_classificacao_geral": {
            "abaixo_do_basico": 0,
            "basico": 0,
            "adequado": 0,
            "avancado": 0
        }
    }


def _determinar_escopo_calculo_cartao(scope_info, nivel_granularidade):
    escopo = {}
    if nivel_granularidade == "municipio":
        escopo['tipo'] = "municipio"
        escopo['municipio_id'] = scope_info.get('municipio_id')
        escopo['gabarito_id'] = scope_info.get('gabarito')
    elif nivel_granularidade == "escola":
        escopo['tipo'] = "escola"
        escopo['escola_id'] = scope_info.get('escola')
        escopo['gabarito_id'] = scope_info.get('gabarito')
        escopo['municipio_id'] = scope_info.get('municipio_id')
    elif nivel_granularidade == "serie":
        escopo['tipo'] = "serie"
        escopo['serie_id'] = scope_info.get('serie')
        escopo['escola_id'] = scope_info.get('escola')
        escopo['gabarito_id'] = scope_info.get('gabarito')
        escopo['municipio_id'] = scope_info.get('municipio_id')
    elif nivel_granularidade == "turma":
        escopo['tipo'] = "turma"
        escopo['turma_id'] = scope_info.get('turma')
        escopo['serie_id'] = scope_info.get('serie')
        escopo['escola_id'] = scope_info.get('escola')
        escopo['gabarito_id'] = scope_info.get('gabarito')
        escopo['municipio_id'] = scope_info.get('municipio_id')
    return escopo


def _obter_class_ids_com_resultado_cartao(gabarito_id, escopo, periodo_bounds=None):
    """Retorna class_ids no escopo que têm pelo menos um resultado do gabarito."""
    if not gabarito_id:
        return []
    from app.services.application_cycle_service import scope_answer_sheet_query

    _rq = scope_answer_sheet_query(
        AnswerSheetResult.query.filter_by(gabarito_id=gabarito_id),
        AnswerSheetResult,
        gabarito_id,
    )
    _rq = _apply_answer_sheet_result_period_filter(_rq, periodo_bounds)
    results = _rq.all()
    student_ids = list({r.student_id for r in results})
    if not student_ids:
        return []
    students = Student.query.filter(Student.id.in_(student_ids)).filter(Student.class_id.isnot(None)).all()
    class_ids = list({s.class_id for s in students})
    if not class_ids:
        return []
    q = Class.query.filter(Class.id.in_(class_ids))
    if escopo.get('tipo') == 'municipio' and escopo.get('municipio_id'):
        q = q.join(School, School.id == cast(Class.school_id, String)).filter(School.city_id == escopo['municipio_id'])
    elif escopo.get('tipo') == 'escola' and escopo.get('escola_id'):
        q = q.filter(Class.school_id == escopo['escola_id'])
    elif escopo.get('tipo') == 'serie':
        q = q.filter(Class.grade_id == escopo.get('serie_id'))
        if escopo.get('escola_id'):
            q = q.filter(Class.school_id == escopo['escola_id'])
    elif escopo.get('tipo') == 'turma' and escopo.get('turma_id'):
        q = q.filter(Class.id == escopo['turma_id'])
    return [c.id for c in q.all()]


def _class_ids_alunos_previstos_cartao(
    gabarito_id: Optional[str],
    scope_info: dict,
    nivel_granularidade: str,
    user: Optional[dict] = None,
) -> List[Any]:
    """
    Turmas-alvo do cartão conforme criação do gabarito (scope_snapshot, batch, escopo legado),
    recortadas pelo filtro da URL (município / escola / série / turma) e pela permissão.
    Usado para total de alunos previstos em resultados agregados.
    """
    if not gabarito_id or not scope_info:
        return []
    gid = str(gabarito_id).strip()
    gab = AnswerSheetGabarito.query.get(gid)
    if not gab:
        return []

    from uuid import UUID

    from app.report_analysis.answer_sheet_report_builder import _resolve_target_class_ids

    municipio_id = scope_info.get('municipio_id')
    escola_param = scope_info.get('escola')
    serie_param = scope_info.get('serie')
    turma_param = scope_info.get('turma')

    if _is_valid_filter(escola_param):
        rtype = 'school'
        ref = str(escola_param).strip()
    else:
        rtype = 'city'
        ref = str(municipio_id) if municipio_id else None

    if not ref:
        return []

    raw_ids = _resolve_target_class_ids(gab, rtype, ref)
    if not raw_ids:
        return []

    restrict_school_id = None
    if user:
        from app.permissions import get_user_permission_scope

        perm = get_user_permission_scope(user)
        if perm.get('scope') == 'escola' and user.get('role') in ('diretor', 'coordenador'):
            from app.models.manager import Manager

            mgr = Manager.query.filter_by(user_id=user['id']).first()
            if mgr and mgr.school_id:
                restrict_school_id = str(mgr.school_id)

    out: List[Any] = []
    for cid_str in raw_ids:
        try:
            uid = UUID(str(cid_str))
        except ValueError:
            continue
        c = Class.query.get(uid)
        if not c:
            continue
        if restrict_school_id and str(c.school_id) != restrict_school_id:
            continue
        if not school_allowed(c.school_id, scope_info.get("_restrict_school_ids")):
            continue
        if _is_valid_filter(turma_param):
            if str(c.id) != str(turma_param).strip():
                continue
        elif _is_valid_filter(serie_param):
            if not c.grade_id or str(c.grade_id) != str(serie_param).strip():
                continue
        out.append(c.id)

    if user and user.get('role') == 'professor':
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass

        teacher = Teacher.query.filter_by(user_id=user['id']).first()
        if not teacher:
            return []
        allowed = {tc.class_id for tc in TeacherClass.query.filter_by(teacher_id=teacher.id).all()}
        out = [x for x in out if x in allowed]

    return out


def _participacao_matricula_cartao(participantes: int, matriculados: int) -> Dict[str, Any]:
    """Quem fez, quem não fez e o percentual sobre a matrícula do recorte.

    Denominador = matriculados (sem ``max`` que escondia anomalia).
    """
    feitos = max(0, int(participantes or 0))
    total = max(0, int(matriculados or 0))
    faltantes = max(0, total - feitos)
    percentual = round(100.0 * feitos / total, 2) if total else 0.0
    return {
        "total_alunos": total,
        "alunos_participantes": feitos,
        "alunos_pendentes": faltantes,
        "alunos_ausentes": faltantes,
        "percentual_comparecimento": percentual,
    }


def _calcular_estatisticas_consolidadas_cartao(scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds=None):
    try:
        class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)
        if not class_ids:
            return _get_empty_statistics_gerais_cartao(scope_info, nivel_granularidade)

        if not gabarito_id:
            todos_alunos = Student.query_ativos().filter(Student.class_id.in_(class_ids)).all()
            alunos_filtro = scope_info.get("alunos") if isinstance(scope_info, dict) else None
            from app.services.alunos_resultado_filtro import filtrar_alunos_resultado

            todos_alunos = filtrar_alunos_resultado(
                todos_alunos, alunos_filtro or "todos"
            )
            total_alunos = len(todos_alunos)
            resultados = []
            alunos_participantes = 0
        else:
            alunos_filtro = scope_info.get("alunos") if isinstance(scope_info, dict) else None
            # Matrícula completa no denominador; médias continuam só com os corrigidos.
            resultados, todos_alunos = _load_cartao_roster_and_results(
                str(gabarito_id),
                class_ids,
                periodo_bounds,
                alunos_filtro,
                somente_corrigidos=False,
            )
            total_alunos = len(todos_alunos)
            alunos_participantes = len(resultados)

        # Censo de participação cartão (mesmo contrato do online).
        try:
            from app.services.participation_census_shadow import montar_censo_cartao
            from types import SimpleNamespace

            links = [
                SimpleNamespace(class_id=cid, gabarito_id=str(gabarito_id))
                for cid in (class_ids or [])
            ]
            censo_cartao = montar_censo_cartao(
                municipio_id=scope_info.get("municipio") if isinstance(scope_info, dict) else None,
                universo=alunos_filtro or "todos",
                gabarito_ids=[gabarito_id] if gabarito_id else [],
                alunos=todos_alunos,
                class_links=links,
                resultados=resultados,
                class_ids_permitidos=class_ids,
            )
        except Exception:
            censo_cartao = None

        # Agregação hierárquica; nota = calculate_grade(média_proficiência)
        from app.utils.school_equal_weight_means import (
            granularidade_to_hierarchical_target,
            hierarchical_mean_grade_and_proficiency,
        )
        from app.services.cartao_resposta.proficiency_by_subject import (
            course_name_and_has_matematica_for_gabarito,
        )

        serie_filtro = scope_info.get("serie") if scope_info else None
        course_name, has_matematica = course_name_and_has_matematica_for_gabarito(
            str(gabarito_id) if gabarito_id else None,
            serie_id=serie_filtro if _is_valid_filter(serie_filtro) else None,
        )
        # Sem course_name resolvível (ex.: multi-série sem ?serie=) não deriva nota agregada.
        if resultados and course_name:
            media_nota, media_prof = hierarchical_mean_grade_and_proficiency(
                resultados,
                granularidade_to_hierarchical_target(nivel_granularidade),
                course_name=course_name,
                has_matematica=has_matematica,
            )
        else:
            media_nota = 0.0
            media_prof = 0.0

        # ResultadoEscopo (cartão): sombra + cutover dos indicadores do card.
        try:
            from app.services.resultado_escopo import indicadores_do_escopo, use_resultado_escopo

            percentual_tmp = (
                round(100.0 * alunos_participantes / total_alunos, 2) if total_alunos else 0.0
            )
            payload_cartao = indicadores_do_escopo(
                [gabarito_id] if gabarito_id else [],
                escopo={
                    "municipio_id": scope_info.get("municipio") if isinstance(scope_info, dict) else None,
                    "class_ids": class_ids,
                    "nivel": nivel_granularidade,
                    "_preloaded": {
                        "students": todos_alunos,
                        "results": resultados,
                        "censo": censo_cartao,
                    },
                },
                alunos=alunos_filtro or "todos",
                modalidade="cartao",
                target_level=nivel_granularidade,
                label="cartao_resultados_agregados",
                legado={
                    "nota": media_nota,
                    "proficiencia_media": media_prof,
                    "matriculados": total_alunos,
                    "avaliados": alunos_participantes,
                    "percentual": percentual_tmp,
                },
            )
            if payload_cartao is not None and (use_resultado_escopo() or True):
                media_nota = float(payload_cartao.indicadores.nota or media_nota)
                media_prof = float(
                    payload_cartao.indicadores.proficiencia_media or media_prof
                )
                total_alunos = int(payload_cartao.participacao.matriculados or total_alunos)
                alunos_participantes = int(
                    payload_cartao.participacao.avaliados or alunos_participantes
                )
        except Exception:
            logging.warning(
                "ResultadoEscopo falhou no card cartão; mantendo cálculo legado",
                exc_info=True,
            )
        dist = {'abaixo_do_basico': 0, 'basico': 0, 'adequado': 0, 'avancado': 0}
        for r in resultados:
            c = r.classification
            if not c:
                continue
            cl = c.lower()
            # "Básico" contém "básico": testar "abaixo" antes para não confundir com "Abaixo do Básico"
            if 'abaixo' in cl:
                dist['abaixo_do_basico'] += 1
            elif 'básico' in cl or 'basico' in cl:
                dist['basico'] += 1
            elif 'adequado' in cl:
                dist['adequado'] += 1
            elif 'avançado' in cl or 'avancado' in cl:
                dist['avancado'] += 1

        # Turmas da matrícula do recorte + snapshots de quem já foi corrigido.
        turmas_no_recorte = set()
        for s in todos_alunos:
            if s.class_id:
                turmas_no_recorte.add(s.class_id)
        for r in resultados:
            snap = getattr(r, "class_id_snapshot", None)
            if snap:
                turmas_no_recorte.add(snap)
        escolas_unicas = set()
        series_unicas = set()
        turmas_unicas = set(turmas_no_recorte)
        if turmas_no_recorte:
            for c in Class.query.filter(Class.id.in_(list(turmas_no_recorte))).all():
                if c.school_id:
                    escolas_unicas.add(c.school_id)
                if c.grade_id:
                    series_unicas.add(c.grade_id)

        escola_nome = None
        serie_nome = None
        if scope_info.get('escola') and _is_valid_filter(scope_info.get('escola')):
            s = School.query.get(scope_info['escola'])
            escola_nome = s.name if s else None
        if scope_info.get('serie') and _is_valid_filter(scope_info.get('serie')):
            g = Grade.query.get(scope_info['serie'])
            serie_nome = g.name if g else None

        # Com gabarito na consulta, a série do cartão deve aparecer mesmo sem filtro ?serie=
        if serie_nome is None and gabarito_id:
            from app.services.cartao_resposta.gabarito_grades import get_gabarito_grades

            gab = AnswerSheetGabarito.query.get(str(gabarito_id).strip())
            if gab:
                g_list = get_gabarito_grades(gab)
                if len(g_list) == 1:
                    serie_nome = g_list[0].get("name") or None
                elif gab.grade_name and str(gab.grade_name).strip():
                    serie_nome = gab.grade_name.strip()
                elif gab.grade_id:
                    g = Grade.query.get(gab.grade_id)
                    serie_nome = g.name if g else None
        if serie_nome is None and len(series_unicas) == 1:
            only_gid = next(iter(series_unicas))
            g = Grade.query.get(only_gid)
            serie_nome = g.name if g else None

        participacao = _participacao_matricula_cartao(alunos_participantes, total_alunos)
        nivel_classificacao_geral = None
        if gabarito_id and alunos_participantes and course_name:
            gab_stat = AnswerSheetGabarito.query.get(str(gabarito_id).strip())
            if gab_stat:
                nivel_classificacao_geral = _nivel_escola_por_media_proficiencia_cartao(
                    media_prof, gab_stat, serie_id=serie_filtro if _is_valid_filter(serie_filtro) else None
                )

        return {
            "tipo": nivel_granularidade,
            "nome": _get_nome_granularidade_cartao(nivel_granularidade, scope_info, escola_nome, serie_nome),
            "estado": scope_info.get('estado', 'Todos os estados'),
            "municipio": scope_info.get('city_data').name if scope_info.get('city_data') else "Todos os municípios",
            "escola": escola_nome,
            "serie": serie_nome,
            "total_escolas": len(escolas_unicas),
            "total_series": len(series_unicas),
            "total_turmas": len(turmas_unicas),
            "total_gabaritos": 1 if gabarito_id else 0,
            **participacao,
            "nivel_classificacao": nivel_classificacao_geral,
            "media_nota_geral": round(media_nota, 2),
            "media_proficiencia_geral": round(media_prof, 2),
            "distribuicao_classificacao_geral": dist
        }
    except Exception as e:
        logging.error(f"Erro ao calcular estatísticas consolidadas cartão: {str(e)}", exc_info=True)
        return _get_empty_statistics_gerais_cartao(scope_info, nivel_granularidade)


def _calcular_estatisticas_grupo_cartao(
    class_ids,
    gabarito_id,
    periodo_bounds=None,
    aggregation_level: str = "escola",
    alunos_filtro=None,
    *,
    serie_id_curso: Optional[str] = None,
    filtro_resultados=None,
):
    """Estatísticas para um grupo de turmas (usado em resultados_detalhados).

    ``aggregation_level``: ``escola`` (média séries→turmas→alunos), ``serie``, ``turma`` —
    conforme o que o grupo representa (ex.: uma escola inteira vs uma série vs uma turma).

    ``serie_id_curso``: série que define a escala (course_name). Sem ela, vale a série
    única das turmas do grupo. ``filtro_resultados``: predicado extra por resultado.
    """
    if not class_ids or not gabarito_id:
        return {
            'total_alunos': 0,
            'alunos_participantes': 0,
            'alunos_pendentes': 0,
            'alunos_ausentes': 0,
            'percentual_comparecimento': 0.0,
            'media_nota': 0.0,
            'media_proficiencia': 0.0,
            'distribuicao_classificacao': {
                'abaixo_do_basico': 0,
                'basico': 0,
                'adequado': 0,
                'avancado': 0,
            },
        }
    resultados, alunos = _load_cartao_roster_and_results(
        str(gabarito_id),
        class_ids,
        periodo_bounds,
        alunos_filtro,
        somente_corrigidos=False,
    )
    if filtro_resultados is not None:
        resultados = [r for r in resultados if filtro_resultados(r)]
    participantes = len(resultados)
    participacao = _participacao_matricula_cartao(participantes, len(alunos))
    from app.utils.school_equal_weight_means import hierarchical_mean_grade_and_proficiency
    from app.services.cartao_resposta.proficiency_by_subject import (
        course_name_and_has_matematica_for_gabarito,
    )

    if serie_id_curso:
        serie_id_grp = str(serie_id_curso)
    else:
        from app.services.cartao_resposta.gabarito_grades import grades_from_classes

        classes_grp = Class.query.filter(Class.id.in_(class_ids)).all() if class_ids else []
        grades_grp = grades_from_classes(classes_grp)
        serie_id_grp = grades_grp[0]["id"] if len(grades_grp) == 1 else None
    course_name, has_matematica = course_name_and_has_matematica_for_gabarito(
        str(gabarito_id), serie_id=serie_id_grp
    )
    if resultados and course_name:
        media_nota, media_prof = hierarchical_mean_grade_and_proficiency(
            resultados,
            aggregation_level,
            course_name=course_name,
            has_matematica=has_matematica,
        )
    else:
        media_nota = 0.0
        media_prof = 0.0
    dist = {'abaixo_do_basico': 0, 'basico': 0, 'adequado': 0, 'avancado': 0}
    for r in resultados:
        c = r.classification
        cl = (c or '').lower()
        if 'abaixo' in cl:
            dist['abaixo_do_basico'] += 1
        elif 'básico' in cl or 'basico' in cl:
            dist['basico'] += 1
        elif 'adequado' in cl:
            dist['adequado'] += 1
        elif 'avançado' in cl or 'avancado' in cl:
            dist['avancado'] += 1
    return {
        **participacao,
        'media_nota': round(media_nota, 2),
        'media_proficiencia': round(media_prof, 2),
        'distribuicao_classificacao': dist,
    }


def _subject_name_is_lingua_portuguesa(name: str) -> bool:
    n = (name or "").lower()
    return "portug" in n or "lingua" in n or "língua" in n or "lp " in n


def _subject_name_is_matematica(name: str) -> bool:
    return "matem" in (name or "").lower()


def _medias_por_disciplina_de_resultados_cartao(
    results: List[AnswerSheetResult],
    gabarito: Optional[AnswerSheetGabarito],
    aggregation_level: str = "municipio",
    serie_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Agrega nota/proficiência por disciplina a partir de proficiency_by_subject (mesma lógica
    de _calcular_resultados_por_disciplina_cartao, recorte = lista de resultados já filtrada).
    """
    import json

    if not results or not gabarito:
        return {"lista": [], "media_nota_lp": None, "media_nota_mat": None}
    from app.services.cartao_resposta.gabarito_grades import course_meta_for_gabarito_serie
    from app.services.evaluation_calculator import EvaluationCalculator

    course_name, _gname, _gid = course_meta_for_gabarito_serie(gabarito, serie_id)
    if not course_name:
        return {"lista": [], "media_nota_lp": None, "media_nota_mat": None}
    from app.utils.school_equal_weight_means import hierarchical_mean_from_subject_rows
    from app.services.cartao_resposta.proficiency_by_subject import (
        is_subject_entry_absent,
        legacy_subject_blank_from_answers,
    )

    by_subject: Dict[str, Dict[str, Any]] = {}
    subject_rows: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    blocks_config = getattr(gabarito, "blocks_config", None)
    for r in results:
        pbs = r.proficiency_by_subject or {}
        if isinstance(pbs, str):
            try:
                pbs = json.loads(pbs)
            except Exception:
                pbs = {}
        for sid, data in (pbs or {}).items():
            sidk = str(sid)
            if not isinstance(data, dict):
                continue
            if is_subject_entry_absent(data) or legacy_subject_blank_from_answers(
                data,
                subject_id=sidk,
                blocks_config=blocks_config,
                detected_answers=getattr(r, "detected_answers", None),
            ):
                if sidk not in by_subject:
                    by_subject[sidk] = {
                        "disciplina": data.get("subject_name") or sidk,
                        "n": 0,
                    }
                continue
            if sidk not in by_subject:
                by_subject[sidk] = {
                    "disciplina": data.get("subject_name") or sidk,
                    "n": 0,
                }
            by_subject[sidk]["n"] += 1
            nota_disc = data.get("grade")
            if nota_disc is None and data.get("proficiency") is not None:
                subject_name = data.get("subject_name") or "Outras"
                nota_disc = EvaluationCalculator.calculate_grade(
                    data.get("proficiency"), course_name, subject_name
                )
            if nota_disc is None or data.get("proficiency") is None:
                continue
            nf = float(nota_disc)
            pf = float(data.get("proficiency"))
            subject_rows[sidk].append(
                {
                    "student_id": r.student_id,
                    "grade": nf,
                    "proficiency": pf,
                    "class_id_snapshot": getattr(r, "class_id_snapshot", None),
                    "school_id_snapshot": getattr(r, "school_id_snapshot", None),
                    "grade_id_snapshot": getattr(r, "grade_id_snapshot", None),
                }
            )
            if data.get("subject_name"):
                by_subject[sidk]["disciplina"] = data.get("subject_name")

    lista = []
    notas_lp: List[float] = []
    notas_mat: List[float] = []
    for _sidk, agg in by_subject.items():
        n = agg["n"]
        if not n:
            continue
        nom = agg["disciplina"]
        rows = subject_rows.get(_sidk) or []
        mn, mp, _ = hierarchical_mean_from_subject_rows(
            rows,
            aggregation_level,
            course_name=course_name,
            subject_name=nom or "GERAL",
        )
        mn = round(mn, 2)
        mp = round(mp, 2)
        lista.append({"disciplina": nom, "media_nota": mn, "media_proficiencia": mp})
        if _subject_name_is_lingua_portuguesa(nom):
            notas_lp.append(mn)
        if _subject_name_is_matematica(nom):
            notas_mat.append(mn)

    media_lp = round(sum(notas_lp) / len(notas_lp), 2) if notas_lp else None
    media_mat = round(sum(notas_mat) / len(notas_mat), 2) if notas_mat else None
    return {"lista": lista, "media_nota_lp": media_lp, "media_nota_mat": media_mat}


def _complementar_metricas_escola_municipio_cartao(
    stats: Dict[str, Any],
    class_ids: List[Any],
    gabarito_id: str,
    periodo_bounds: Optional[Tuple[datetime, datetime]],
    gabarito: AnswerSheetGabarito,
    aggregation_level: str = "municipio",
    alunos_filtro=None,
) -> Dict[str, Any]:
    """Campos extras para escopo município (comparecimento, nível, médias LP/MAT, ausentes)."""
    total = int(stats.get("total_alunos") or 0)
    part = int(stats.get("alunos_participantes") or 0)
    pct = round(100.0 * part / total, 2) if total else 0.0
    from app.services.cartao_resposta.gabarito_grades import grades_from_classes

    grades_scope = grades_from_classes(
        Class.query.filter(Class.id.in_(class_ids)).all() if class_ids else []
    )
    serie_id_scope = grades_scope[0]["id"] if len(grades_scope) == 1 else None
    nivel = None
    if part:
        nivel = _nivel_escola_por_media_proficiencia_cartao(
            float(stats.get("media_proficiencia") or 0),
            gabarito,
            serie_id=serie_id_scope,
        )
    from app.services.cartao_resposta.answer_sheet_audience import apply_gabarito_audience

    alunos = apply_gabarito_audience(
        Student.query.filter(Student.class_id.in_(class_ids)), gabarito_id
    ).all() if class_ids else []
    from app.services.alunos_resultado_filtro import filtrar_alunos_resultado
    from app.services.cartao_resposta.answer_sheet_audience import gabarito_adap_level

    alunos = filtrar_alunos_resultado(
        alunos,
        alunos_filtro or "todos",
        incluir_adap3=gabarito_adap_level(gabarito) == 3,
    )
    sid_list = [a.id for a in alunos]
    results: List[AnswerSheetResult] = []
    if sid_list and gabarito_id:
        from app.services.application_cycle_service import scope_answer_sheet_query

        _rq = scope_answer_sheet_query(
            AnswerSheetResult.query.filter(
                AnswerSheetResult.gabarito_id == gabarito_id,
                AnswerSheetResult.student_id.in_(sid_list),
            ),
            AnswerSheetResult,
            gabarito_id,
        )
        _rq = _apply_answer_sheet_result_period_filter(_rq, periodo_bounds)
        results = _dedupe_answer_sheet_results_latest_per_student(_rq.all())
    md = _medias_por_disciplina_de_resultados_cartao(
        results, gabarito, aggregation_level, serie_id=serie_id_scope
    )
    return {
        "percentual_comparecimento": pct,
        "nivel_classificacao": nivel,
        "media_nota_lingua_portuguesa": md["media_nota_lp"],
        "media_nota_matematica": md["media_nota_mat"],
        "medias_por_disciplina": md["lista"],
        "alunos_ausentes": max(0, total - part),
        "alunos_pendentes": max(0, total - part),
    }


def _complementar_linha_resultado_detalhado_cartao(
    stats: Dict[str, Any],
    class_ids: List[Any],
    gabarito_id: str,
    periodo_bounds: Optional[Tuple[datetime, datetime]],
    gab: Optional[AnswerSheetGabarito],
    aggregation_level: str = "escola",
    alunos_filtro=None,
) -> Dict[str, Any]:
    """Campos extras (comparecimento, LP/MAT, disciplinas, ausentes) para cada linha de resultados_detalhados."""
    if gab:
        return _complementar_metricas_escola_municipio_cartao(
            stats, class_ids, gabarito_id, periodo_bounds, gab, aggregation_level, alunos_filtro
        )
    total = int(stats.get("total_alunos") or 0)
    part = int(stats.get("alunos_participantes") or 0)
    faltantes = max(0, total - part)
    return {
        "percentual_comparecimento": round(100.0 * part / total, 2) if total else 0.0,
        "nivel_classificacao": None,
        "media_nota_lingua_portuguesa": None,
        "media_nota_matematica": None,
        "medias_por_disciplina": [],
        "alunos_ausentes": faltantes,
        "alunos_pendentes": faltantes,
    }


def _gerar_resultados_detalhados_por_granularidade_cartao(
    scope_info, nivel_granularidade, gabarito_id, periodo_bounds=None, user=None
):
    """Gera lista agregada por escola / série / turma."""
    gabarito_id = str(gabarito_id).strip() if gabarito_id else None
    if not gabarito_id:
        return []
    class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)
    if not class_ids:
        return []
    classes = Class.query.filter(Class.id.in_(class_ids)).all()
    gabarito = AnswerSheetGabarito.query.get(gabarito_id)
    titulo_gabarito = gabarito.title if gabarito else "Gabarito"
    city_data = scope_info.get('city_data')
    municipio_nome = city_data.name if city_data else "N/A"
    estado_nome = scope_info.get('estado', 'N/A')
    resultados_detalhados = []
    alunos_filtro = scope_info.get("alunos") if isinstance(scope_info, dict) else None

    if nivel_granularidade == "municipio":
        by_school = {}
        for c in classes:
            sid = c.school_id
            if sid not in by_school:
                by_school[sid] = []
            by_school[sid].append(c.id)
        for sid, cids in by_school.items():
            school = School.query.get(sid)
            stats = _calcular_estatisticas_grupo_cartao(
                cids, gabarito_id, periodo_bounds, aggregation_level="escola", alunos_filtro=alunos_filtro
            )
            if not stats.get("alunos_participantes"):
                continue
            comp = _complementar_linha_resultado_detalhado_cartao(
                stats, cids, gabarito_id, periodo_bounds, gabarito, aggregation_level="escola", alunos_filtro=alunos_filtro
            )
            row = {
                "id": f"escola_{sid}",
                "escola_id": str(sid),
                "titulo": f"{titulo_gabarito} - {school.name if school else sid}",
                "serie": "Todas as séries",
                "turma": "Todas as turmas",
                "escola": school.name if school else "N/A",
                "municipio": municipio_nome,
                "estado": estado_nome,
                "total_alunos": stats['total_alunos'],
                "alunos_participantes": stats['alunos_participantes'],
                "alunos_pendentes": stats['alunos_pendentes'],
                "media_nota": stats['media_nota'],
                "media_proficiencia": stats['media_proficiencia'],
                "distribuicao_classificacao": stats['distribuicao_classificacao'],
            }
            row.update(comp)
            resultados_detalhados.append(row)

    elif nivel_granularidade == "escola":
        by_grade = {}
        for c in classes:
            gid = c.grade_id
            if gid not in by_grade:
                by_grade[gid] = []
            by_grade[gid].append(c.id)
        school = School.query.get(scope_info.get('escola')) if scope_info.get('escola') else None
        escola_nome = school.name if school else "N/A"
        escola_id_scope = (
            str(scope_info.get("escola")).strip() if scope_info and _is_valid_filter(scope_info.get("escola")) else None
        )
        for gid, cids in by_grade.items():
            grade = Grade.query.get(gid)
            stats = _calcular_estatisticas_grupo_cartao(
                cids, gabarito_id, periodo_bounds, aggregation_level="serie", alunos_filtro=alunos_filtro
            )
            if not stats.get("alunos_participantes"):
                continue
            comp = _complementar_linha_resultado_detalhado_cartao(
                stats, cids, gabarito_id, periodo_bounds, gabarito, aggregation_level="serie", alunos_filtro=alunos_filtro
            )
            row = {
                "id": f"serie_{gid}",
                "escola_id": escola_id_scope,
                "serie_id": str(gid) if gid else None,
                "titulo": f"{titulo_gabarito} - {grade.name if grade else gid}",
                "serie": grade.name if grade else "N/A",
                "turma": "Todas as turmas",
                "escola": escola_nome,
                "municipio": municipio_nome,
                "estado": estado_nome,
                "total_alunos": stats['total_alunos'],
                "alunos_participantes": stats['alunos_participantes'],
                "alunos_pendentes": stats['alunos_pendentes'],
                "media_nota": stats['media_nota'],
                "media_proficiencia": stats['media_proficiencia'],
                "distribuicao_classificacao": stats['distribuicao_classificacao'],
            }
            row.update(comp)
            resultados_detalhados.append(row)

    else:
        for c in classes:
            grade = Grade.query.get(c.grade_id) if c.grade_id else None
            school = School.query.get(c.school_id) if c.school_id else None
            cids_one = [c.id]
            stats = _calcular_estatisticas_grupo_cartao(
                cids_one, gabarito_id, periodo_bounds, aggregation_level="turma", alunos_filtro=alunos_filtro
            )
            if not stats.get("alunos_participantes"):
                continue
            comp = _complementar_linha_resultado_detalhado_cartao(
                stats, cids_one, gabarito_id, periodo_bounds, gabarito, aggregation_level="turma", alunos_filtro=alunos_filtro
            )
            row = {
                "id": f"turma_{c.id}",
                "escola_id": str(c.school_id) if c.school_id else None,
                "serie_id": str(c.grade_id) if c.grade_id else None,
                "turma_id": str(c.id),
                "titulo": f"{titulo_gabarito} - {c.name or f'Turma {c.id}'}",
                "serie": grade.name if grade else "N/A",
                "turma": c.name or f"Turma {c.id}",
                "escola": school.name if school else "N/A",
                "municipio": municipio_nome,
                "estado": estado_nome,
                "total_alunos": stats['total_alunos'],
                "alunos_participantes": stats['alunos_participantes'],
                "alunos_pendentes": stats['alunos_pendentes'],
                "media_nota": stats['media_nota'],
                "media_proficiencia": stats['media_proficiencia'],
                "distribuicao_classificacao": stats['distribuicao_classificacao'],
            }
            row.update(comp)
            resultados_detalhados.append(row)

    return resultados_detalhados


def _extrair_blocos_por_disciplina_cartao(blocks_config):
    """Agrupa blocos por subject_id (uma disciplina pode ter vários blocos). Retorna list de { id, nome, question_numbers }."""
    from app.services.cartao_resposta.proficiency_by_subject import _extract_blocks_with_questions
    blocks = _extract_blocks_with_questions(blocks_config)
    by_subject = {}
    for b in blocks:
        sid = b.get('subject_id') or f"block_{b.get('block_id', 0)}"
        sid = str(sid)
        name = b.get('subject_name') or 'Outras'
        if sid not in by_subject:
            by_subject[sid] = {'id': sid, 'nome': name, 'question_numbers': []}
        by_subject[sid]['question_numbers'].extend(b.get('question_numbers', []))
    return list(by_subject.values())


def _build_disciplina_rows_from_cartao_results(
    results: List[AnswerSheetResult],
    total_alunos: int,
    gabarito: AnswerSheetGabarito,
    aggregation_level: str,
    serie_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Linhas de estatística por disciplina (contrato alinhado a evaluation-results/avaliacoes)."""
    import json

    if not results or not gabarito:
        return []

    from app.services.cartao_resposta.gabarito_grades import course_meta_for_gabarito_serie
    from app.services.evaluation_calculator import EvaluationCalculator
    from app.utils.school_equal_weight_means import hierarchical_mean_from_subject_rows

    course_name, _gname, _gid = course_meta_for_gabarito_serie(gabarito, serie_id)
    if not course_name:
        return []
    from app.services.cartao_resposta.proficiency_by_subject import (
        is_subject_entry_absent,
        legacy_subject_blank_from_answers,
    )

    subject_rows: Dict[Any, List[Dict[str, Any]]] = defaultdict(list)
    by_subject: Dict[Any, Dict[str, Any]] = {}
    blocks_config = getattr(gabarito, "blocks_config", None)

    for r in results:
        pbs = r.proficiency_by_subject or {}
        if isinstance(pbs, str):
            try:
                pbs = json.loads(pbs)
            except Exception:
                pbs = {}
        for sid, data in (pbs or {}).items():
            if not isinstance(data, dict):
                continue
            if sid not in by_subject:
                by_subject[sid] = {
                    "disciplina": data.get("subject_name") or sid,
                    "alunos_participantes": 0,
                    "dist": {"abaixo_do_basico": 0, "basico": 0, "adequado": 0, "avancado": 0},
                }
            if is_subject_entry_absent(data) or legacy_subject_blank_from_answers(
                data,
                subject_id=str(sid),
                blocks_config=blocks_config,
                detected_answers=getattr(r, "detected_answers", None),
            ):
                if data.get("subject_name"):
                    by_subject[sid]["disciplina"] = data.get("subject_name")
                continue
            by_subject[sid]["alunos_participantes"] += 1
            if data.get("subject_name"):
                by_subject[sid]["disciplina"] = data.get("subject_name")
            nota_disc = data.get("grade")
            if nota_disc is None and data.get("proficiency") is not None:
                subject_name = data.get("subject_name") or "Outras"
                nota_disc = EvaluationCalculator.calculate_grade(
                    data.get("proficiency"), course_name, subject_name
                )
            if nota_disc is None or data.get("proficiency") is None:
                continue
            nf = float(nota_disc)
            pf = float(data.get("proficiency"))
            subject_rows[sid].append(
                {
                    "student_id": r.student_id,
                    "grade": nf,
                    "proficiency": pf,
                    "class_id_snapshot": getattr(r, "class_id_snapshot", None),
                    "school_id_snapshot": getattr(r, "school_id_snapshot", None),
                    "grade_id_snapshot": getattr(r, "grade_id_snapshot", None),
                }
            )
            cl = (data.get("classification") or "").lower()
            if "abaixo" in cl:
                by_subject[sid]["dist"]["abaixo_do_basico"] += 1
            elif "básico" in cl or "basico" in cl:
                by_subject[sid]["dist"]["basico"] += 1
            elif "adequado" in cl:
                by_subject[sid]["dist"]["adequado"] += 1
            elif "avançado" in cl or "avancado" in cl:
                by_subject[sid]["dist"]["avancado"] += 1

    out: List[Dict[str, Any]] = []
    for sid, agg in by_subject.items():
        n = agg["alunos_participantes"]
        rows = subject_rows.get(sid) or []
        disc_name = agg["disciplina"]
        media_nota, media_prof, _ = hierarchical_mean_from_subject_rows(
            rows,
            aggregation_level,
            course_name=course_name,
            subject_name=disc_name or "GERAL",
        )
        participacao = _participacao_matricula_cartao(n, total_alunos)
        out.append({
            "disciplina": disc_name,
            "total_avaliacoes": 1,
            **participacao,
            "media_nota": round(media_nota, 2),
            "media_proficiencia": round(media_prof, 2),
            "distribuicao_classificacao": agg["dist"],
        })
    return out


def _load_cartao_results_and_students_for_disciplina(
    gabarito_id: str,
    class_ids: List[Any],
    periodo_bounds=None,
    alunos_filtro=None,
) -> Tuple[List[AnswerSheetResult], List[Student], Dict[Any, Class]]:
    """Resultados corrigidos + matrícula completa do recorte (para participação)."""
    results, students = _load_cartao_roster_and_results(
        gabarito_id,
        class_ids,
        periodo_bounds,
        alunos_filtro,
        somente_corrigidos=False,
    )
    classes = {
        c.id: c
        for c in Class.query.filter(Class.id.in_(class_ids)).all()
    }
    # Inclui turmas só presentes via snapshot (aluno removido)
    snap_cids = {
        r.class_id_snapshot
        for r in results
        if getattr(r, "class_id_snapshot", None) is not None
        and r.class_id_snapshot not in classes
    }
    if snap_cids:
        for c in Class.query.filter(Class.id.in_(list(snap_cids))).all():
            classes[c.id] = c
    return results, students, classes


def _calcular_estatisticas_gerais_por_disciplina_escopo_cartao(
    scope_info,
    nivel_granularidade: str,
    gabarito_id: str,
    periodo_bounds=None,
    user=None,
) -> List[Dict[str, Any]]:
    """
    Consolidado por disciplina do escopo inteiro (estatisticas_gerais.por_disciplina),
    espelhando evaluation-results/avaliacoes.
    """
    from app.utils.school_equal_weight_means import granularidade_to_hierarchical_target

    class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)
    if not class_ids:
        return []
    results, students, _classes = _load_cartao_results_and_students_for_disciplina(
        gabarito_id,
        class_ids,
        periodo_bounds,
        scope_info.get("alunos") if isinstance(scope_info, dict) else None,
    )
    gabarito = AnswerSheetGabarito.query.get(gabarito_id)
    if not gabarito:
        return []
    tgt = granularidade_to_hierarchical_target(nivel_granularidade)
    serie_filtro = scope_info.get("serie") if scope_info else None
    return _build_disciplina_rows_from_cartao_results(
        results,
        len(students),
        gabarito,
        tgt,
        serie_id=serie_filtro if _is_valid_filter(serie_filtro) else None,
    )


def _calcular_resultados_por_disciplina_cartao(
    scope_info, nivel_granularidade, gabarito_id, periodo_bounds=None, user=None
):
    """
    Retorna lista no mesmo formato de evaluation_results: resultados_por_disciplina.
    No nível município quebra por escola; em escola/série quebra por turma.
    """
    if not gabarito_id:
        return []
    class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)
    if not class_ids:
        return []
    results, students, classes_by_id = _load_cartao_results_and_students_for_disciplina(
        str(gabarito_id).strip(),
        class_ids,
        periodo_bounds,
        scope_info.get("alunos") if isinstance(scope_info, dict) else None,
    )
    gabarito = AnswerSheetGabarito.query.get(gabarito_id)
    if not gabarito:
        return []

    serie_filtro = scope_info.get("serie") if scope_info else None
    serie_filtro = serie_filtro if _is_valid_filter(serie_filtro) else None

    student_ids_in_scope = {s.id for s in students}
    student_class_id: Dict[Any, Any] = {}
    for s in students:
        if s.class_id:
            student_class_id[s.id] = s.class_id
    for r in results:
        snap = getattr(r, "class_id_snapshot", None)
        if snap is not None:
            student_class_id[r.student_id] = snap

    def _results_for_student_ids(sids: Set[Any]) -> List[AnswerSheetResult]:
        return [r for r in results if r.student_id in sids]

    resultados_disciplina: List[Dict[str, Any]] = []

    if nivel_granularidade == "municipio":
        escolas = scope_info.get("escolas") if isinstance(scope_info, dict) else None
        if not escolas:
            school_ids = {
                classes_by_id[cid].school_id
                for cid in class_ids
                if cid in classes_by_id and classes_by_id[cid].school_id
            }
            escolas = (
                School.query.filter(School.id.in_(list(school_ids))).all()
                if school_ids
                else []
            )
        for sc in escolas or []:
            sids = {
                sid
                for sid in student_ids_in_scope
                if student_class_id.get(sid)
                and classes_by_id.get(student_class_id[sid])
                and str(classes_by_id[student_class_id[sid]].school_id) == str(sc.id)
            }
            if not sids:
                continue
            subset = _results_for_student_ids(sids)
            rows = _build_disciplina_rows_from_cartao_results(
                subset, len(sids), gabarito, "escola", serie_id=serie_filtro
            )
            for row in rows:
                row["escola_id"] = str(sc.id)
                row["escola"] = getattr(sc, "name", None)
                resultados_disciplina.append(row)
        return resultados_disciplina

    if nivel_granularidade in ("escola", "serie"):
        seen_turmas: Set[Any] = set()
        turmas = []
        for cid in class_ids:
            if cid in seen_turmas:
                continue
            turma_obj = classes_by_id.get(cid)
            if not turma_obj:
                continue
            seen_turmas.add(cid)
            turmas.append(turma_obj)

        for turma_obj in turmas:
            sids = {sid for sid in student_ids_in_scope if student_class_id.get(sid) == turma_obj.id}
            if not sids:
                continue
            subset = _results_for_student_ids(sids)
            serie_turma = (
                str(turma_obj.grade_id) if getattr(turma_obj, "grade_id", None) else serie_filtro
            )
            rows = _build_disciplina_rows_from_cartao_results(
                subset, len(sids), gabarito, "turma", serie_id=serie_turma
            )
            grade = Grade.query.get(turma_obj.grade_id) if turma_obj.grade_id else None
            school = (
                School.query.get(turma_obj.school_id) if turma_obj.school_id else None
            )
            for row in rows:
                row["turma_id"] = str(turma_obj.id)
                row["turma"] = getattr(turma_obj, "name", None)
                if grade is not None:
                    row["serie_id"] = str(getattr(grade, "id", "") or "")
                    row["serie"] = getattr(grade, "name", None)
                if school is not None:
                    row["escola_id"] = str(getattr(school, "id", "") or "")
                    row["escola"] = getattr(school, "name", None)
                resultados_disciplina.append(row)
        return resultados_disciplina

    from app.utils.school_equal_weight_means import granularidade_to_hierarchical_target

    tgt = granularidade_to_hierarchical_target(nivel_granularidade)
    return _build_disciplina_rows_from_cartao_results(
        results, len(students), gabarito, tgt, serie_id=serie_filtro
    )


def _aplicar_contrato_disciplina_cartao(
    estatisticas_gerais: Optional[Dict[str, Any]],
    resultados_por_disciplina: Optional[List[Dict[str, Any]]],
    scope_info,
    nivel_granularidade: str,
    gabarito_id: Optional[str],
    periodo_bounds=None,
    user=None,
) -> None:
    """Alinha campos por_disciplina e participantes_distribuicao com evaluation-results/avaliacoes."""
    if isinstance(estatisticas_gerais, dict):
        estatisticas_gerais["participantes_distribuicao"] = estatisticas_gerais.get(
            "alunos_participantes", 0
        )
        if gabarito_id:
            estatisticas_gerais["por_disciplina"] = _calcular_estatisticas_gerais_por_disciplina_escopo_cartao(
                scope_info,
                nivel_granularidade,
                str(gabarito_id).strip(),
                periodo_bounds,
                user,
            )
    for disciplina in resultados_por_disciplina or []:
        if isinstance(disciplina, dict):
            disciplina["participantes_distribuicao"] = disciplina.get(
                "alunos_participantes", 0
            )


def _build_question_skill_lookup_for_detailed_table(
    gabarito: AnswerSheetGabarito,
) -> Tuple[Dict[int, List[str]], Dict[str, Dict[str, str]]]:
    """
    Mapa questão -> lista de UUIDs (topology + fallback test_id) e
    UUID normalizado -> {id, code} para a tabela detalhada de resultados agregados.
    """
    from app.report_analysis.answer_sheet_report_builder import question_skills_map_for_answer_sheet

    q_map = question_skills_map_for_answer_sheet(gabarito)
    uuids_ordered = []
    seen = set()
    for lst in q_map.values():
        for sid in lst or []:
            t = str(sid).strip()
            if not t:
                continue
            try:
                u = uuid.UUID(t)
            except ValueError:
                continue
            us = str(u)
            if us not in seen:
                seen.add(us)
                uuids_ordered.append(u)
    skill_by_uuid: Dict[str, Dict[str, str]] = {}
    if uuids_ordered:
        rows = Skill.query.filter(Skill.id.in_(uuids_ordered)).all()
        for sk in rows:
            skill_by_uuid[str(sk.id)] = {
                "id": str(sk.id),
                "code": (sk.code or "").strip() or "N/A",
            }
    return q_map, skill_by_uuid


def _skills_payload_for_question_number(
    q_num: int,
    q_map: Dict[int, List[str]],
    skill_by_uuid: Dict[str, Dict[str, str]],
) -> List[Dict[str, str]]:
    """Lista de {id, code} por questão; preserva token não-UUID como código de habilidade."""
    na = {"id": "N/A", "code": "N/A"}
    out: List[Dict[str, str]] = []
    for raw in q_map.get(q_num) or []:
        t = str(raw).strip()
        if not t:
            continue
        try:
            uid = str(uuid.UUID(t))
        except ValueError:
            # Token já pode ser código (ex.: EF15_D2). Não colapsar para N/A.
            out.append({"id": t, "code": t})
            continue
        row = skill_by_uuid.get(uid)
        out.append(dict(row) if row else na.copy())
    return out


def _aluno_ausente_cartao(tem_resultado: bool, ausente_por_disciplina: List[bool]) -> bool:
    """Ausente = sem correção, ou ausente (marcado ou 100% em branco) em todas as disciplinas.

    No cartão-resposta, ausente marcado e bloco em branco são a mesma coisa.
    """
    if not tem_resultado:
        return True
    return bool(ausente_por_disciplina) and all(ausente_por_disciplina)


def _montar_lista_ausentes_cartao(ausentes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Ordena a lista de ausentes por escola, turma e nome."""
    return sorted(
        ausentes,
        key=lambda a: (
            str(a.get("escola") or "").lower(),
            str(a.get("turma") or "").lower(),
            str(a.get("nome") or "").lower(),
        ),
    )


def _gerar_tabela_detalhada_cartao(scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds=None):
    """Tabela detalhada no mesmo formato de evaluation_results.

    Só entram em ``disciplinas[].alunos`` e ``geral.alunos`` quem fez a prova.
    Quem não tem correção ou está ausente em todas as disciplinas sai da tabela
    e vai para ``alunos_ausentes`` (id, nome, turma, escola, serie).
    """
    import json
    class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)
    if not class_ids or not gabarito_id:
        return {"disciplinas": [], "geral": {"alunos": []}, "alunos_ausentes": []}
    gabarito = AnswerSheetGabarito.query.get(gabarito_id)
    if not gabarito:
        return {"disciplinas": [], "geral": {"alunos": []}, "alunos_ausentes": []}
    correct_answers = gabarito.correct_answers
    if isinstance(correct_answers, str):
        correct_answers = json.loads(correct_answers)
    gabarito_dict = {}
    for k, v in (correct_answers or {}).items():
        try:
            gabarito_dict[int(k)] = str(v).upper() if v else ''
        except (ValueError, TypeError):
            pass
    blocks_config = getattr(gabarito, 'blocks_config', None) or {}
    disciplinas_config = _extrair_blocos_por_disciplina_cartao(blocks_config)
    if not disciplinas_config:
        disciplinas_config = [{'id': 'geral', 'nome': 'Geral', 'question_numbers': list(gabarito_dict.keys())}]
    # Matrícula completa para listar faltosos; médias/ranking continuam só com corrigidos.
    results, students = _load_cartao_roster_and_results(
        str(gabarito_id),
        class_ids,
        periodo_bounds,
        scope_info.get("alunos") if isinstance(scope_info, dict) else None,
        somente_corrigidos=False,
    )
    student_ids = [s.id for s in students]
    result_by_student = {r.student_id: r for r in results}
    classes_by_id = {c.id: c for c in Class.query.filter(Class.id.in_(class_ids)).all()}
    for r in results:
        snap_cid = getattr(r, "class_id_snapshot", None)
        if snap_cid and snap_cid not in classes_by_id:
            co = Class.query.get(snap_cid)
            if co:
                classes_by_id[co.id] = co
    schools_by_id = {}
    for c in classes_by_id.values():
        if c.school_id and c.school_id not in schools_by_id:
            schools_by_id[c.school_id] = School.query.get(c.school_id)
    from app.services.cartao_resposta.course_name_resolver import (
        infer_course_name_from_grade,
        resolve_grade_name_for_proficiency,
    )
    from app.services.cartao_resposta.gabarito_grades import course_meta_for_gabarito_serie
    from app.services.evaluation_calculator import EvaluationCalculator

    serie_filtro = scope_info.get("serie") if scope_info else None
    course_name_escopo, grade_name, _ = course_meta_for_gabarito_serie(
        gabarito, serie_filtro if _is_valid_filter(serie_filtro) else None
    )
    q_skills_map, skill_by_uuid = _build_question_skill_lookup_for_detailed_table(gabarito)
    from app.services.skills_map_service import compute_question_percentuals_answer_sheet
    # Mesma base de participantes do mapa de habilidades (GET /mapa-habilidades), para a
    # coluna "% da turma" nunca mais divergir entre as duas telas.
    percentuais_por_questao = compute_question_percentuals_answer_sheet(
        gabarito_id,
        class_ids,
        alunos=scope_info.get("alunos") if isinstance(scope_info, dict) else None,
    )

    def build_respostas_por_questao(question_numbers, detected_answers):
        respostas = []
        for q_num in sorted(question_numbers):
            resp = detected_answers.get(q_num) if detected_answers else None
            correct = gabarito_dict.get(q_num)
            acertou = (resp is not None and correct is not None and str(resp).upper().strip() == str(correct).upper().strip())
            respostas.append({
                "questao": q_num,
                "acertou": acertou,
                "respondeu": resp is not None,
                "resposta": str(resp) if resp is not None else None,
                "skills": _skills_payload_for_question_number(q_num, q_skills_map, skill_by_uuid),
            })
        return respostas

    disciplinas_out = []
    ausencia_por_aluno: Dict[Any, List[bool]] = {}
    contexto_por_aluno: Dict[Any, Dict[str, Any]] = {}
    for disc_cfg in disciplinas_config:
        subject_id = disc_cfg.get('id', '')
        subject_name = disc_cfg.get('nome', 'Outras')
        q_numbers = disc_cfg.get('question_numbers', [])
        questoes = [
            {
                "numero": q,
                "skills": _skills_payload_for_question_number(q, q_skills_map, skill_by_uuid),
                "percentual_acertos": percentuais_por_questao.get(int(q), 0.0),
            }
            for q in sorted(q_numbers)
        ]
        alunos_disciplina = []
        for s in students:
            r = result_by_student.get(s.id)
            class_key = (
                (getattr(r, "class_id_snapshot", None) if r else None)
                or s.class_id
            )
            class_obj = classes_by_id.get(class_key) if class_key else None
            school_obj = schools_by_id.get(class_obj.school_id) if class_obj else None
            if school_obj is None and r and getattr(r, "school_id_snapshot", None):
                school_obj = schools_by_id.get(r.school_id_snapshot) or School.query.get(
                    r.school_id_snapshot
                )
            escola_nome = school_obj.name if school_obj else "N/A"
            serie_nome = (Grade.query.get(class_obj.grade_id).name if (class_obj and class_obj.grade_id) else None) or "N/A"
            turma_nome = class_obj.name if class_obj else "N/A"
            detected = (r.detected_answers if r else None) or {}
            if isinstance(detected, str):
                try:
                    detected = json.loads(detected)
                except Exception:
                    detected = {}
            detected = {int(k): v for k, v in detected.items() if k is not None}
            respostas_por_questao = build_respostas_por_questao(q_numbers, detected)
            total_acertos = sum(1 for x in respostas_por_questao if x.get('acertou'))
            total_respondidas = sum(1 for x in respostas_por_questao if x.get('respondeu'))
            total_questoes_disciplina = len(q_numbers)
            # Erros incluem: marcadas erradas, inválidas e em branco (não respondidas)
            total_erros = max(0, total_questoes_disciplina - total_acertos)
            pbs = (r.proficiency_by_subject or {}) if r else {}
            if isinstance(pbs, str):
                try:
                    pbs = json.loads(pbs)
                except Exception:
                    pbs = {}
            from app.services.cartao_resposta.proficiency_by_subject import (
                subject_is_absent,
                SUBJECT_ABSENT_CLASSIFICATION,
            )
            disc_data = (pbs or {}).get(str(subject_id), pbs.get(subject_id, {}))
            disciplina_ausente = bool(r) and subject_is_absent(disc_data, q_numbers, detected)
            ausencia_por_aluno.setdefault(s.id, []).append(bool(disciplina_ausente))
            contexto_por_aluno[s.id] = {
                "id": str(s.id),
                "nome": s.name or "N/A",
                "turma": turma_nome,
                "escola": escola_nome,
                "serie": serie_nome,
            }
            disciplina_proficiencia = (
                None
                if disciplina_ausente
                else (
                    disc_data.get("proficiency")
                    if isinstance(disc_data, dict)
                    else (r.proficiency if r else 0)
                )
            )
            disciplina_classificacao = (
                SUBJECT_ABSENT_CLASSIFICATION
                if disciplina_ausente
                else (
                    disc_data.get("classification")
                    if isinstance(disc_data, dict)
                    else (r.classification if r else None)
                )
            )
            # Escala pela série do aluno (nunca pelo title do gabarito)
            grade_label_aluno = resolve_grade_name_for_proficiency(
                gabarito_obj=gabarito,
                student=s,
                result_obj=r,
            )
            course_name_aluno = (
                infer_course_name_from_grade(grade_label_aluno)
                if grade_label_aluno
                else course_name_escopo
            )
            if disciplina_ausente:
                disciplina_nota = None
            elif isinstance(disc_data, dict) and disc_data.get('proficiency') is not None and course_name_aluno:
                disciplina_nota = EvaluationCalculator.calculate_grade(
                    proficiency=float(disc_data['proficiency']),
                    course_name=course_name_aluno,
                    subject_name=subject_name,
                    use_simple_calculation=False,
                )
            elif isinstance(disc_data, dict) and disc_data.get('grade') is not None:
                disciplina_nota = float(disc_data['grade'])
            else:
                disciplina_nota = 0.0 if r else None
            alunos_disciplina.append({
                "id": str(s.id),
                "nome": s.name or "N/A",
                "escola": escola_nome,
                "serie": serie_nome,
                "turma": turma_nome,
                "respostas_por_questao": respostas_por_questao,
                "total_acertos": total_acertos,
                "total_erros": 0 if disciplina_ausente else total_erros,
                "total_respondidas": total_respondidas,
                "total_questoes_disciplina": total_questoes_disciplina,
                "total_em_branco": total_questoes_disciplina - total_respondidas,
                "nivel_proficiencia": disciplina_classificacao,
                "nota": None if disciplina_nota is None else round(disciplina_nota, 2),
                "proficiencia": (
                    None
                    if disciplina_ausente or disciplina_proficiencia is None
                    else round(float(disciplina_proficiencia), 2)
                ),
                "status": (
                    "ausente"
                    if disciplina_ausente
                    else ("concluida" if r else "pendente")
                ),
                # Percentual: ausente não conta como 0% de acerto na disciplina
                "percentual_acertos": (
                    None
                    if disciplina_ausente
                    else (
                        round((total_acertos / total_questoes_disciplina * 100), 2)
                        if total_questoes_disciplina > 0
                        else 0.0
                    )
                ),
            })
        disciplinas_out.append({
            "id": subject_id,
            "nome": subject_name,
            "questoes": questoes,
            "alunos": alunos_disciplina
        })

    # Ausente (sem correção, bolinha de ausente ou tudo em branco) não entra na tabela;
    # vai para a lista própria, para o front mostrar quem não realizou a avaliação.
    ids_ausentes = {
        sid
        for sid, flags in ausencia_por_aluno.items()
        if _aluno_ausente_cartao(sid in result_by_student, flags)
    }
    alunos_ausentes = _montar_lista_ausentes_cartao(
        [contexto_por_aluno[sid] for sid in ids_ausentes if sid in contexto_por_aluno]
    )
    ids_ausentes_str = {str(sid) for sid in ids_ausentes}
    for disc in disciplinas_out:
        disc["alunos"] = [a for a in disc["alunos"] if a["id"] not in ids_ausentes_str]

    student_ids_com_resultado = {
        str(sid) for sid in result_by_student.keys() if str(sid) not in ids_ausentes_str
    }
    dados_gerais = _calcular_dados_gerais_alunos_cartao(disciplinas_out, grade_name, student_ids_com_resultado)
    return {
        "disciplinas": disciplinas_out,
        "geral": dados_gerais,
        "alunos_ausentes": alunos_ausentes,
    }


def _calcular_dados_gerais_alunos_cartao(disciplinas_out, grade_name, student_ids_com_resultado: Set[str]):
    """Consolida por aluno: nota_geral, proficiencia_geral, total_acertos_geral, respostas_por_questao (todas as questões).

    status_geral: concluida se existe AnswerSheetResult para o aluno (mesmo sem respostas detectadas); caso contrário pendente.
    Disciplina ausente não entra na média geral do aluno.
    """
    dados_alunos = {}
    for disc in disciplinas_out:
        disc_nome = disc.get("nome") or ""
        for aluno_data in disc.get("alunos", []):
            aluno_id = aluno_data["id"]
            if aluno_id not in dados_alunos:
                dados_alunos[aluno_id] = {
                    "id": aluno_id,
                    "nome": aluno_data["nome"],
                    "escola": aluno_data["escola"],
                    "serie": aluno_data["serie"],
                    "turma": aluno_data["turma"],
                    "notas_disciplinas": [],
                    "proficiencias_disciplinas": [],
                    "disciplinas_feitas_nomes": [],
                    "total_acertos_geral": 0,
                    "total_questoes_geral": 0,
                    "total_respondidas_geral": 0,
                    "respostas_por_questao_geral": []
                }
                dados_alunos[aluno_id]["respostas_por_questao_geral"] = list(aluno_data.get("respostas_por_questao", []))
            else:
                existing = {x["questao"]: x for x in dados_alunos[aluno_id]["respostas_por_questao_geral"]}
                for x in aluno_data.get("respostas_por_questao", []):
                    existing[x["questao"]] = x
                dados_alunos[aluno_id]["respostas_por_questao_geral"] = sorted(existing.values(), key=lambda t: t["questao"])
            ausente = (aluno_data.get("status") == "ausente") or (
                aluno_data.get("nota") is None and aluno_data.get("proficiencia") is None
            )
            if not ausente and aluno_data.get("nota") is not None and aluno_data.get("proficiencia") is not None:
                dados_alunos[aluno_id]["notas_disciplinas"].append(float(aluno_data["nota"]))
                dados_alunos[aluno_id]["proficiencias_disciplinas"].append(float(aluno_data["proficiencia"]))
                dados_alunos[aluno_id]["disciplinas_feitas_nomes"].append(disc_nome)
                dados_alunos[aluno_id]["total_acertos_geral"] += aluno_data.get("total_acertos") or 0
                dados_alunos[aluno_id]["total_questoes_geral"] += aluno_data.get("total_questoes_disciplina") or 0
                dados_alunos[aluno_id]["total_respondidas_geral"] += aluno_data.get("total_respondidas") or 0
    from app.services.cartao_resposta.proficiency_by_subject import _get_course_name_from_grade
    from app.services.evaluation_calculator import EvaluationCalculator
    course_name_geral = _get_course_name_from_grade(grade_name)
    alunos_gerais = []
    for aluno_id, dados in dados_alunos.items():
        nota_geral = sum(dados["notas_disciplinas"]) / len(dados["notas_disciplinas"]) if dados["notas_disciplinas"] else 0.0
        proficiencia_geral = sum(dados["proficiencias_disciplinas"]) / len(dados["proficiencias_disciplinas"]) if dados["proficiencias_disciplinas"] else 0.0
        percentual = (dados["total_acertos_geral"] / dados["total_questoes_geral"] * 100) if dados["total_questoes_geral"] > 0 else 0.0
        has_matematica = any(
            "matem" in (n or "").lower() for n in dados.get("disciplinas_feitas_nomes") or []
        )
        cl = None
        if dados["proficiencias_disciplinas"]:
            cl = EvaluationCalculator.determine_classification(
                proficiencia_geral,
                course_name_geral,
                "GERAL",
                has_matematica=has_matematica,
            )
        alunos_gerais.append({
            "id": dados["id"],
            "nome": dados["nome"],
            "escola": dados["escola"],
            "serie": dados["serie"],
            "turma": dados["turma"],
            "nota_geral": round(nota_geral, 2),
            "proficiencia_geral": round(proficiencia_geral, 2),
            "nivel_proficiencia_geral": cl,
            "total_acertos_geral": dados["total_acertos_geral"],
            "total_questoes_geral": dados["total_questoes_geral"],
            "total_respondidas_geral": dados["total_respondidas_geral"],
            "total_em_branco_geral": dados["total_questoes_geral"] - dados["total_respondidas_geral"],
            "percentual_acertos_geral": round(percentual, 2),
            "status_geral": "concluida" if dados["id"] in student_ids_com_resultado else "pendente",
            "respostas_por_questao": dados["respostas_por_questao_geral"]
        })
    alunos_gerais.sort(key=lambda x: x["nome"])
    return {"alunos": alunos_gerais}


def _calcular_ranking_cartao(scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds=None):
    """Ranking de alunos por nota no gabarito.

    Itens incluem contexto do aluno (escola_id/escola/serie/turma) e contagens
    de acertos/respondidas, alinhado ao contrato do ranking da rota online.
    """
    class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)
    if not class_ids or not gabarito_id:
        return []

    results, students = _load_cartao_roster_and_results(
        str(gabarito_id),
        class_ids,
        periodo_bounds,
        scope_info.get("alunos") if isinstance(scope_info, dict) else None,
        somente_corrigidos=True,
    )
    if not students and not results:
        return []
    students_by_id = {s.id: s for s in students}

    all_class_ids = set(class_ids)
    for r in results:
        if getattr(r, "class_id_snapshot", None) is not None:
            all_class_ids.add(r.class_id_snapshot)

    classes_with_grade = (
        Class.query.options(joinedload(Class.grade))
        .filter(Class.id.in_(list(all_class_ids)))
        .all()
    )
    class_info_by_id: Dict[Any, Tuple[str, str, Any]] = {
        c.id: (
            c.name or "N/A",
            c.grade.name if c.grade else "N/A",
            c.school_id,
        )
        for c in classes_with_grade
    }
    school_ids = list({c.school_id for c in classes_with_grade if c.school_id})
    schools_by_id = (
        {str(s.id): s for s in School.query.filter(School.id.in_(school_ids)).all()}
        if school_ids
        else {}
    )

    sorted_results = sorted(
        results,
        key=lambda r: (float(r.grade or 0), float(r.proficiency or 0)),
        reverse=True,
    )

    ranking: List[Dict[str, Any]] = []
    for pos, r in enumerate(sorted_results, 1):
        student = students_by_id.get(r.student_id)
        class_key = getattr(r, "class_id_snapshot", None) or getattr(student, "class_id", None)
        turma_nome, serie_nome, school_id = class_info_by_id.get(
            class_key, ("N/A", "N/A", None)
        )
        if school_id is None and getattr(r, "school_id_snapshot", None):
            school_id = r.school_id_snapshot
        school_obj = schools_by_id.get(str(school_id)) if school_id else None
        if school_obj is None and school_id:
            school_obj = School.query.get(str(school_id))
            if school_obj:
                schools_by_id[str(school_obj.id)] = school_obj
        escola_id = str(getattr(school_obj, "id", "") or "") or None
        escola_nome = (getattr(school_obj, "name", None) or "N/A")
        ranking.append({
            "posicao": pos,
            "student_id": str(r.student_id),
            "nome": student.name if student else "N/A",
            "escola_id": escola_id,
            "escola": escola_nome,
            "serie": serie_nome,
            "turma": turma_nome,
            "grade": float(r.grade or 0),
            "proficiency": r.proficiency,
            "classification": r.classification,
            "score_percentage": r.score_percentage,
            "total_acertos": int(r.correct_answers or 0),
            "total_respondidas": int(r.answered_questions or 0),
            "total_questoes": int(r.total_questions or 0),
        })
    return ranking


def _gerar_opcoes_proximos_filtros_cartao(scope_info, nivel_granularidade, user, periodo_bounds=None):
    """Opções para próximos filtros (gabaritos, escolas, séries, turmas)."""
    from app.permissions import get_user_permission_scope
    opcoes = {"gabaritos": [], "escolas": [], "series": [], "turmas": []}
    municipio_id = scope_info.get('municipio_id')
    gabarito_id = scope_info.get('gabarito') if _is_valid_filter(scope_info.get('gabarito')) else None
    permissao = get_user_permission_scope(user) if user else {'scope': 'all'}

    if nivel_granularidade in ["estado", "municipio", "escola"] and municipio_id:
        q = (
            AnswerSheetGabarito.query.with_entities(AnswerSheetGabarito.id, AnswerSheetGabarito.title)
            .filter(AnswerSheetGabarito.created_by == str(user['id']))
            if user and str(user.get('role') or '').lower() == 'professor'
            else AnswerSheetGabarito.query.with_entities(AnswerSheetGabarito.id, AnswerSheetGabarito.title)
        )
        gabaritos = q.distinct().all()
        _rq = AnswerSheetResult.query.join(Student).join(Class).join(School, School.id == cast(Class.school_id, String)).filter(School.city_id == municipio_id)
        _rq = _apply_answer_sheet_result_period_filter(
            _rq, periodo_bounds, apenas_busca_gabarito=True
        )
        results_for_city = _rq.with_entities(AnswerSheetResult.gabarito_id).distinct().all()
        gabarito_ids_city = list({r[0] for r in results_for_city})
        if periodo_bounds is not None:
            opcoes["gabaritos"] = [{"id": str(g[0]), "titulo": g[1]} for g in gabaritos if g[0] in gabarito_ids_city]
        else:
            opcoes["gabaritos"] = [{"id": str(g[0]), "titulo": g[1]} for g in gabaritos if g[0] in gabarito_ids_city or not gabarito_ids_city]

    if gabarito_id and municipio_id and nivel_granularidade in ["estado", "municipio", "escola"]:
        from app.services.application_cycle_service import scope_answer_sheet_query

        _rq = scope_answer_sheet_query(
            AnswerSheetResult.query.filter_by(gabarito_id=gabarito_id),
            AnswerSheetResult,
            gabarito_id,
        )
        results = _rq.all()
        student_ids = list({r.student_id for r in results})
        students = Student.query.filter(Student.id.in_(student_ids)).filter(Student.class_id.isnot(None)).all()
        class_ids = list({s.class_id for s in students})
        classes = Class.query.filter(Class.id.in_(class_ids)).all()
        school_ids = list({c.school_id for c in classes if c.school_id})
        schools = School.query.filter(School.id.in_(school_ids), School.city_id == municipio_id)
        if permissao.get('scope') == 'escola' and user:
            if user.get('role') in ['diretor', 'coordenador']:
                from app.models.manager import Manager
                manager = Manager.query.filter_by(user_id=user['id']).first()
                if manager and manager.school_id:
                    schools = schools.filter(School.id == manager.school_id)
            elif user.get('role') == 'professor':
                from app.models.teacher import Teacher
                from app.models.teacherClass import TeacherClass
                teacher = Teacher.query.filter_by(user_id=user['id']).first()
                if teacher:
                    tc = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                    teacher_cids = [t.class_id for t in tc]
                    if teacher_cids:
                        teacher_sids = list({c.school_id for c in Class.query.filter(Class.id.in_(teacher_cids)).all() if c.school_id})
                        schools = schools.filter(School.id.in_(teacher_sids))
                    else:
                        schools = schools.filter(False)
        for s in schools.distinct().all():
            opcoes["escolas"].append({"id": str(s.id), "name": s.name})
    if gabarito_id and scope_info.get('escola') and _is_valid_filter(scope_info.get('escola')):
        from app.services.application_cycle_service import scope_answer_sheet_query

        _rq = scope_answer_sheet_query(
            AnswerSheetResult.query.filter_by(gabarito_id=gabarito_id),
            AnswerSheetResult,
            gabarito_id,
        )
        results = _rq.all()
        student_ids = list({r.student_id for r in results})
        students = Student.query.filter(Student.id.in_(student_ids)).filter(Student.class_id.isnot(None)).all()
        class_ids = list({s.class_id for s in students})
        grades = Grade.query.join(Class, Class.grade_id == Grade.id).filter(Class.id.in_(class_ids), Class.school_id == scope_info['escola']).with_entities(Grade.id, Grade.name).distinct().all()
        opcoes["series"] = [{"id": str(g[0]), "name": g[1]} for g in grades]
    if gabarito_id and scope_info.get('serie') and _is_valid_filter(scope_info.get('serie')):
        from app.services.application_cycle_service import scope_answer_sheet_query

        _rq = scope_answer_sheet_query(
            AnswerSheetResult.query.filter_by(gabarito_id=gabarito_id),
            AnswerSheetResult,
            gabarito_id,
        )
        results = _rq.all()
        student_ids = list({r.student_id for r in results})
        students = Student.query.filter(Student.id.in_(student_ids)).filter(Student.class_id.isnot(None)).all()
        class_ids = list({s.class_id for s in students})
        turmas = Class.query.filter(Class.id.in_(class_ids), Class.grade_id == scope_info['serie']).with_entities(Class.id, Class.name, Class.shift).all()
        opcoes["turmas"] = [class_filter_option(t[0], t[1], t[2] if len(t) > 2 else None) for t in turmas]
    return opcoes


# ==================== OPÇÕES DE FILTROS HIERÁRQUICOS (para GET /opcoes-filtros-results) ====================

def _obter_estados_disponiveis_cartao(user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """Estados disponíveis conforme permissão (admin = todos; tecadm = só seu município)."""
    if permissao.get('scope') == 'all':
        estados = db.session.query(City.state).distinct().filter(City.state.isnot(None)).all()
    else:
        estados = db.session.query(City.state).distinct().filter(
            City.state.isnot(None),
            City.id == user.get('city_id')
        ).all()
    return [{"id": e[0], "nome": e[0]} for e in estados]


def _obter_municipios_por_estado_cartao(estado: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """Municípios do estado conforme permissão."""
    if permissao.get('scope') == 'all':
        municipios = City.query.filter(City.state.ilike(f"%{estado}%")).all()
    else:
        municipios = City.query.filter(
            City.state.ilike(f"%{estado}%"),
            City.id == user.get('city_id')
        ).all()
    return [{"id": str(m.id), "nome": m.name} for m in municipios]


def _obter_gabaritos_por_municipio_cartao(
    municipio_id: str,
    user: dict,
    permissao: dict,
    periodo_bounds: Optional[Tuple[datetime, datetime]] = None,
    serie_id: Optional[str] = None,
    nome: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Gabaritos criados para o município (por school_id, class_id ou municipality/state), mesmo sem correções."""
    from sqlalchemy import or_, and_
    city = City.query.get(municipio_id)
    if not city:
        return []
    if permissao.get('scope') != 'all' and str(user.get('city_id')) != str(city.id):
        return []
    school_ids_city = [s.id for s in School.query.filter(School.city_id == municipio_id).all()]
    class_ids_city = [c.id for c in Class.query.filter(Class.school_id.in_(school_ids_city)).all()] if school_ids_city else []
    city_name = (city.name or "").strip()
    city_state = (city.state or "").strip()
    # Usamos o modelo completo porque o pós-filtro (professor) precisa ler created_by/class_id/school_id
    # e resolver escopo real via gerações/batch/resultados.
    from app.services.application_cycle_service import apply_gabarito_year_filter

    q = apply_gabarito_year_filter(AnswerSheetGabarito.query)
    conditions = []
    if school_ids_city:
        conditions.append(AnswerSheetGabarito.school_id.in_(school_ids_city))
    if class_ids_city:
        conditions.append(AnswerSheetGabarito.class_id.in_(class_ids_city))
    if city_name or city_state:
        if city_name and city_state:
            conditions.append(
                and_(
                    AnswerSheetGabarito.municipality.ilike(f"%{city_name}%"),
                    AnswerSheetGabarito.state.ilike(f"%{city_state}%")
                )
            )
        elif city_name:
            conditions.append(AnswerSheetGabarito.municipality.ilike(f"%{city_name}%"))
        elif city_state:
            conditions.append(AnswerSheetGabarito.state.ilike(f"%{city_state}%"))
    if not conditions:
        return []
    q = q.filter(or_(*conditions))
    nome_param = str(nome).strip() if nome else None
    if nome_param:
        q = q.filter(AnswerSheetGabarito.title.ilike(f"%{nome_param}%"))
    # Só cartão-resposta: não listar gabaritos vinculados a prova online (avaliação virtual)
    q = q.outerjoin(Test, AnswerSheetGabarito.test_id == Test.id).filter(
        or_(
            AnswerSheetGabarito.test_id.is_(None),
            Test.evaluation_mode == 'physical',
        )
    )
    # Admin/aplicador (scope 'all') vê todos os gabaritos do município.
    # Tecadm vê todos do seu município (sem restringir por created_by).
    # Diretor/Coordenador com scope escola: filtro por escola abaixo; aqui não restringir por created_by.
    # Professor: regra específica abaixo (o que criou OU escopo turmas/escolas).
    # Demais perfis: apenas o que criaram.
    user_role = str(user.get("role") or "").lower()
    if permissao.get('scope') != 'all' and user_role not in (
        'tecadm',
        'diretor',
        'coordenador',
        'professor',
        'aplicador',
    ):
        q = q.filter(AnswerSheetGabarito.created_by == str(user['id']))
    if permissao.get('scope') == 'escola' and user.get('role') in ['diretor', 'coordenador']:
        from app.models.manager import Manager
        manager = Manager.query.filter_by(user_id=user['id']).first()
        if manager and manager.school_id:
            # Não filtrar somente por school_id aqui: gabaritos scope_type="city" podem ter school_id/class_id nulos.
            # O filtro correto para diretor/coordenador será aplicado via pós-filtro abaixo, usando o escopo real.
            pass
        else:
            return []
    elif permissao.get('scope') == 'escola' and user.get('role') == 'professor':
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass
        from sqlalchemy import or_
        teacher = Teacher.query.filter_by(user_id=user['id']).first()
        if not teacher:
            return []
        tc = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
        teacher_class_ids = [t.class_id for t in tc]
        if not teacher_class_ids:
            return []
        teacher_school_ids = list({c.school_id for c in Class.query.filter(Class.id.in_(teacher_class_ids)).all() if c.school_id})
        # Observação importante:
        # Para professor, não restringimos o SQL apenas por created_by/class_id/school_id, porque gabaritos
        # com scope_type="city" (ou múltiplas gerações) podem ter school_id/class_id nulos. O filtro correto
        # precisa considerar answer_sheet_generations (+ batch + resultados). Isso é aplicado logo abaixo
        # como pós-filtro em Python, usando union_target_class_ids_for_gabarito ∩ turmas do professor.
        pass
    gabaritos = q.order_by(AnswerSheetGabarito.created_at.desc()).all()

    # ✅ Importante: gabaritos com scope_type="city" (ou gerados por escopos múltiplos) podem ter
    # school_id/class_id nulos. Nesses casos, o escopo real vem de answer_sheet_generations (+ batch + resultados).
    # Para manter consistente com as rotas de detalhe/relatório, aplicamos um pós-filtro para professor
    # baseado na interseção entre as turmas-alvo do gabarito e as turmas do professor.
    user_role = str(user.get("role") or "").lower()
    if user_role == "professor" and user:
        # Pós-filtro robusto: nunca "zera tudo" por falha em um gabarito.
        from app.permissions.utils import get_teacher_classes, get_teacher_schools
        from app.report_analysis.answer_sheet_report_builder import (
            union_target_class_ids_for_gabarito,
        )

        allowed_class_ids = {str(x) for x in (get_teacher_classes(user["id"]) or []) if x}
        allowed_school_ids = {str(x) for x in (get_teacher_schools(user["id"]) or []) if x}

        if not allowed_class_ids and not allowed_school_ids:
            gabaritos = [
                g for g in gabaritos if str(getattr(g, "created_by", "") or "") == str(user["id"])
            ]
        else:
            filtered_gabs = []
            for g in gabaritos:
                # (a) Criado pelo professor
                if str(getattr(g, "created_by", "") or "") == str(user["id"]):
                    filtered_gabs.append(g)
                    continue
                # (b) Vínculo direto por turma/escola no registro do gabarito
                if getattr(g, "class_id", None) and str(getattr(g, "class_id")) in allowed_class_ids:
                    filtered_gabs.append(g)
                    continue
                if getattr(g, "school_id", None) and str(getattr(g, "school_id")) in allowed_school_ids:
                    filtered_gabs.append(g)
                    continue
                # (c) Vínculo por escopo real (geraçōes/batch/resultados)
                try:
                    tgt = {str(x) for x in (union_target_class_ids_for_gabarito(g) or set()) if x}
                except Exception:
                    tgt = set()
                if tgt and (tgt & allowed_class_ids):
                    filtered_gabs.append(g)
            gabaritos = filtered_gabs

    # Pós-filtro para diretor/coordenador (escopo escola):
    # - Gabaritos explícitos da escola (school_id) continuam
    # - Gabaritos city/escopos múltiplos entram se o escopo real (geraçōes/batch/resultados) tiver
    #   ao menos uma turma na escola do manager.
    if user_role in ("diretor", "coordenador") and user and permissao.get("scope") == "escola":
        try:
            from app.models.manager import Manager
            from app.report_analysis.answer_sheet_report_builder import (
                get_answer_sheet_target_classes_for_report,
            )

            manager = Manager.query.filter_by(user_id=user["id"]).first()
            mid = str(getattr(manager, "school_id", None) or "")
            if not mid:
                gabaritos = []
            else:
                keep = []
                for g in gabaritos:
                    if getattr(g, "school_id", None) and str(getattr(g, "school_id")) == mid:
                        keep.append(g)
                        continue
                    try:
                        classes = get_answer_sheet_target_classes_for_report(
                            g, "city", str(municipio_id)
                        )
                    except Exception:
                        classes = []
                    if any(str(getattr(c, "school_id", "")) == mid for c in (classes or [])):
                        keep.append(g)
                gabaritos = keep
        except Exception:
            # Em erro, manter comportamento mais restritivo: apenas school_id explícito.
            try:
                from app.models.manager import Manager

                manager = Manager.query.filter_by(user_id=user["id"]).first()
                mid = str(getattr(manager, "school_id", None) or "")
            except Exception:
                mid = ""
            if mid:
                gabaritos = [g for g in gabaritos if str(getattr(g, "school_id", "") or "") == mid]
            else:
                gabaritos = []
    seen = set()
    out = []
    for g in gabaritos:
        gid = str(getattr(g, "id", "") or "")
        if not gid or gid in seen:
            continue
        seen.add(gid)
        disciplina = ""
        blocks = (((getattr(g, "blocks_config", None) or {}).get("topology") or {}).get("blocks")) or []
        if blocks:
            first_block = blocks[0] if isinstance(blocks[0], dict) else {}
            disciplina = str(first_block.get("subject_name") or "").strip()
        titulo = (getattr(g, "title", None) or "Gabarito")
        grade_id = str(g.grade_id) if getattr(g, "grade_id", None) else None
        grade_nome = (getattr(g, "grade_name", None) or "").strip() or None
        grades_json = getattr(g, "grades", None)
        if (
            not grade_id
            and isinstance(grades_json, list)
            and len(grades_json) == 1
            and isinstance(grades_json[0], dict)
        ):
            only = grades_json[0]
            grade_id = str(only.get("id") or "").strip() or None
            grade_nome = (
                str(only.get("name") or only.get("nome") or "").strip() or grade_nome
            )
        if grade_id and not grade_nome:
            try:
                from app.models.grades import Grade

                grade_obj = Grade.query.get(grade_id)
                if grade_obj and getattr(grade_obj, "name", None):
                    grade_nome = grade_obj.name
            except Exception:
                pass
        item = {
            "id": gid,
            "titulo": titulo,
            "nome": titulo,
            "disciplina": disciplina or None,
            "grade_id": grade_id,
            "grade_nome": grade_nome,
        }
        out.append(item)
    serie_param = str(serie_id).strip() if serie_id and str(serie_id).strip().lower() not in ("all", "") else None
    if serie_param and out:
        from app.routes.answer_sheet_evaluation_listing import _gabarito_aplica_serie

        filtered_out = []
        for item in out:
            g = AnswerSheetGabarito.query.get(item["id"])
            if g and _gabarito_aplica_serie(g, serie_param, municipio_id):
                filtered_out.append(item)
        out = filtered_out
    if not periodo_bounds or not out:
        return out
    school_ids_city = [s.id for s in School.query.filter(School.city_id == municipio_id).all()]
    if not school_ids_city:
        return []
    class_ids_city = [c.id for c in Class.query.filter(Class.school_id.in_(school_ids_city)).all()]
    if not class_ids_city:
        return []
    student_ids_city = [s.id for s in Student.query.filter(Student.class_id.in_(class_ids_city)).all()]
    if not student_ids_city:
        return []
    kept_ids = set()
    for item in out:
        gid = item["id"]
        _rq = AnswerSheetResult.query.filter(
            AnswerSheetResult.gabarito_id == gid,
            AnswerSheetResult.student_id.in_(student_ids_city),
        )
        _rq = _apply_answer_sheet_result_period_filter(
            _rq, periodo_bounds, apenas_busca_gabarito=True
        )
        if _rq.first():
            kept_ids.add(gid)
    return [g for g in out if g["id"] in kept_ids]


def _gabarito_eh_somente_cartao_resposta(gabarito_id: str) -> bool:
    """Gabarito elegível para fluxo cartão-resposta (não ligado a teste online/virtual)."""
    g = AnswerSheetGabarito.query.get(gabarito_id)
    if not g:
        return False
    if not g.test_id:
        return True
    t = Test.query.get(g.test_id)
    if not t:
        return True
    mode = (getattr(t, 'evaluation_mode', None) or 'virtual')
    return mode == 'physical'


def _nivel_escola_por_media_proficiencia_cartao(
    media_prof: float,
    gabarito: AnswerSheetGabarito,
    serie_id: Optional[str] = None,
) -> Optional[str]:
    """Um rótulo único: classificação pela média de proficiência (EvaluationCalculator, GERAL)."""
    from app.services.cartao_resposta.gabarito_grades import course_meta_for_gabarito_serie
    from app.services.evaluation_calculator import EvaluationCalculator

    course_name, _gname, _gid = course_meta_for_gabarito_serie(gabarito, serie_id)
    if not course_name:
        return None
    has_matematica = False
    try:
        blocos = _extrair_blocos_por_disciplina_cartao(getattr(gabarito, "blocks_config", None) or {})
        has_matematica = any("matem" in (b.get("nome") or "").lower() for b in blocos)
    except Exception:
        has_matematica = False
    return EvaluationCalculator.determine_classification(
        float(media_prof or 0),
        course_name,
        "GERAL",
        has_matematica=has_matematica,
    )


def _enriquecer_escolas_estatisticas_municipio_cartao(
    escolas: List[Dict[str, Any]],
    gabarito_id: str,
    gabarito: AnswerSheetGabarito,
    municipio_id: str,
    city: City,
    estado_param: Optional[str],
    user: dict,
    periodo_bounds: Optional[Tuple[datetime, datetime]],
) -> None:
    """Preenche métricas por escola (mesma base que resultados-agregados com escola selecionada)."""
    gid = str(gabarito_id).strip()
    estado_ef = (estado_param or "").strip() or (getattr(city, "state", None) or "")
    scope_municipio = {
        "municipio_id": str(municipio_id),
        "city_data": city,
        "estado": estado_ef,
        "municipio": str(municipio_id),
        "escola": None,
        "serie": None,
        "turma": None,
        "gabarito": gid,
        "escolas": [],
    }
    mcids = _class_ids_alunos_previstos_cartao(gid, scope_municipio, "municipio", user)
    by_school: Dict[str, List[Any]] = defaultdict(list)
    if mcids:
        for row in Class.query.filter(Class.id.in_(mcids)).all():
            if row.school_id:
                by_school[str(row.school_id)].append(row.id)
    for item in escolas:
        cids = by_school.get(item["id"], [])
        st = _calcular_estatisticas_grupo_cartao(
            cids, gid, periodo_bounds, aggregation_level="escola"
        )
        dist = st.get("distribuicao_classificacao") or {}
        item["total_alunos"] = st.get("total_alunos", 0)
        item["alunos_participantes"] = st.get("alunos_participantes", 0)
        item["alunos_pendentes"] = st.get("alunos_pendentes", 0)
        item["media_nota"] = st.get("media_nota", 0.0)
        item["media_proficiencia"] = st.get("media_proficiencia", 0.0)
        item["distribuicao_classificacao"] = {
            "abaixo_do_basico": dist.get("abaixo_do_basico", 0),
            "basico": dist.get("basico", 0),
            "adequado": dist.get("adequado", 0),
            "avancado": dist.get("avancado", 0),
        }
        if st.get("alunos_participantes", 0):
            item["nivel_classificacao"] = _nivel_escola_por_media_proficiencia_cartao(
                float(st.get("media_proficiencia") or 0), gabarito
            )
        else:
            item["nivel_classificacao"] = None


def _obter_escolas_por_gabarito_cartao(
    gabarito_id: str,
    municipio_id: str,
    user: dict,
    permissao: dict,
    periodo_bounds: Optional[Tuple[datetime, datetime]] = None,
    estado: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Escolas do município ligadas ao gabarito: união das escolas das turmas em **todas** as
    gerações (answer_sheet_generations) + batch + correções, não só o school_id denormalizado
    no gabarito (que reflete a última geração).
    Se não houver turma/resultado identificável, cai no fallback de todas as escolas do município.
    """
    from uuid import UUID

    from app.report_analysis.answer_sheet_report_builder import union_target_class_ids_for_gabarito

    city = City.query.get(municipio_id)
    if not city:
        return []
    if permissao.get('scope') != 'all' and str(user.get('city_id')) != str(city.id):
        return []
    gabarito = AnswerSheetGabarito.query.get(gabarito_id)
    if not gabarito:
        return []
    from app.services.application_cycle_service import gabarito_matches_request_year

    if not gabarito_matches_request_year(str(gabarito.id)):
        return []
    school_ids_set: Set[str] = set()
    for cid in union_target_class_ids_for_gabarito(gabarito):
        try:
            uid = UUID(str(cid))
        except ValueError:
            continue
        co = Class.query.get(uid)
        if not co or not co.school_id:
            continue
        school = School.query.filter(School.id == co.school_id, School.city_id == municipio_id).first()
        if school:
            school_ids_set.add(str(school.id))
    school_ids = list(school_ids_set)
    if not school_ids:
        schools_in_city = School.query.filter(School.city_id == municipio_id).with_entities(School.id, School.name).all()
        school_ids = [s[0] for s in schools_in_city]
    if not school_ids:
        return []
    query = School.query.with_entities(School.id, School.name).filter(School.id.in_(school_ids))
    if permissao.get('scope') == 'escola':
        if user.get('role') in ['diretor', 'coordenador']:
            from app.models.manager import Manager
            manager = Manager.query.filter_by(user_id=user['id']).first()
            if manager and manager.school_id:
                query = query.filter(School.id == manager.school_id)
            else:
                return []
        elif user.get('role') == 'professor':
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass
            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if teacher:
                tc = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
                teacher_class_ids = [t.class_id for t in tc]
                if teacher_class_ids:
                    teacher_school_ids = list({c.school_id for c in Class.query.filter(Class.id.in_(teacher_class_ids)).all() if c.school_id})
                    query = query.filter(School.id.in_(teacher_school_ids))
                else:
                    return []
            else:
                return []
    escolas = query.order_by(School.name).all()
    out = [{"id": str(e[0]), "nome": e[1]} for e in escolas]
    _enriquecer_escolas_estatisticas_municipio_cartao(
        out, gabarito_id, gabarito, municipio_id, city, estado, user, _periodo_bounds_dados_cartao()
    )
    return out


def _obter_series_por_escola_cartao(
    gabarito_id: str,
    escola_id: str,
    municipio_id: str,
    user: dict,
    permissao: dict,
    periodo_bounds: Optional[Tuple[datetime, datetime]] = None,
) -> List[Dict[str, Any]]:
    """Séries (grades) que existem na escola selecionada (onde o gabarito pode ter sido gerado)."""
    city = City.query.get(municipio_id)
    if not city:
        return []
    if permissao.get('scope') != 'all' and str(user.get('city_id')) != str(city.id):
        return []
    from app.services.application_cycle_service import gabarito_matches_request_year

    if not gabarito_matches_request_year(str(gabarito_id)):
        return []
    query = Grade.query.with_entities(Grade.id, Grade.name).join(
        Class, Grade.id == Class.grade_id
    ).filter(Class.school_id == escola_id)
    if permissao.get('scope') == 'escola' and user.get('role') == 'professor':
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass
        teacher = Teacher.query.filter_by(user_id=user['id']).first()
        if teacher:
            tc = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
            teacher_class_ids = [t.class_id for t in tc]
            if teacher_class_ids:
                query = query.filter(Class.id.in_(teacher_class_ids))
            else:
                return []
        else:
            return []
    series = query.distinct().order_by(Grade.name).all()
    return [{"id": str(s[0]), "nome": s[1]} for s in series]


def _obter_turmas_por_serie_cartao(
    gabarito_id: str,
    escola_id: str,
    serie_id: str,
    municipio_id: str,
    user: dict,
    permissao: dict,
    periodo_bounds: Optional[Tuple[datetime, datetime]] = None,
) -> List[Dict[str, Any]]:
    """Turmas (classes) da escola e série selecionadas (onde o gabarito pode ter sido gerado)."""
    city = City.query.get(municipio_id)
    if not city:
        return []
    if permissao.get('scope') != 'all' and str(user.get('city_id')) != str(city.id):
        return []
    from app.services.application_cycle_service import gabarito_matches_request_year

    if not gabarito_matches_request_year(str(gabarito_id)):
        return []
    query = Class.query.with_entities(Class.id, Class.name, Class.shift).filter(
        Class.school_id == escola_id, Class.grade_id == serie_id
    )
    if permissao.get('scope') == 'escola' and user.get('role') == 'professor':
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass
        teacher = Teacher.query.filter_by(user_id=user['id']).first()
        if teacher:
            tc = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
            teacher_class_ids = [t.class_id for t in tc]
            if teacher_class_ids:
                query = query.filter(Class.id.in_(teacher_class_ids))
            else:
                return []
        else:
            return []
    turmas = query.order_by(Class.name).all()
    return [class_filter_option(t[0], t[1], t[2] if len(t) > 2 else None) for t in turmas]


@bp.route('/opcoes-filtros-results', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
def obter_opcoes_filtros_cartao():
    """
    Retorna opções hierárquicas de filtros para resultados de cartões resposta.
    Hierarquia: Estado → Município → Cartão resposta (gabarito) → Escola → Série → Turma.
    Query params (todos opcionais): estado, municipio, gabarito, escola, serie, turma, periodo (YYYY-MM).

    Este endpoint é exclusivo de cartão-resposta: não usa report_entity_type e não
    devolve avaliações de prova online. Com estado+municipio, ``gabaritos`` é array
    de {id, titulo|nome, disciplina?, grade_id?, grade_nome?}; ``series_disponiveis``
    segue o mesmo formato das demais telas de cartão ({id, nome, name}).
    """
    try:
        from app.permissions import get_user_permission_scope
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        permissao = get_user_permission_scope(user)
        if not permissao.get('permitted'):
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        estado = request.args.get('estado')
        municipio = request.args.get('municipio')
        gabarito = request.args.get('gabarito')
        escola = request.args.get('escola')
        serie = request.args.get('serie')
        turma = request.args.get('turma')
        serie_filtro = request.args.get('serie_filtro')
        nome_filtro = request.args.get('nome')
        periodo_raw = request.args.get('periodo')
        periodo_bounds = None
        if periodo_raw and str(periodo_raw).strip():
            try:
                periodo_bounds = _parse_cartao_periodo_bounds(str(periodo_raw).strip())
            except ValueError:
                return jsonify({"error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-04)."}), 400

        response = {}
        response["estados"] = _obter_estados_disponiveis_cartao(user, permissao)

        if estado:
            response["municipios"] = _obter_municipios_por_estado_cartao(estado, user, permissao)
            if municipio:
                municipio_str = str(municipio).strip()
                # Gabaritos, escolas, turmas e classes ficam no schema do tenant do município
                set_search_path(city_id_to_schema_name(municipio_str))
                from app.routes.answer_sheet_evaluation_listing import obter_series_com_gabaritos_municipio

                response["gabaritos"] = _obter_gabaritos_por_municipio_cartao(
                    municipio_str,
                    user,
                    permissao,
                    periodo_bounds,
                    serie_id=serie_filtro,
                    nome=nome_filtro,
                )
                if not gabarito:
                    response["series_disponiveis"] = obter_series_com_gabaritos_municipio(
                        municipio_str, user, permissao
                    )
                if gabarito:
                    response["escolas"] = narrow_escola_options(
                        _obter_escolas_por_gabarito_cartao(
                            gabarito, municipio, user, permissao, _periodo_bounds_dados_cartao(), estado
                        ),
                        area_type,
                    )
                    if escola:
                        response["series"] = _obter_series_por_escola_cartao(
                            gabarito, escola, municipio, user, permissao, _periodo_bounds_dados_cartao()
                        )
                        if serie:
                            response["turmas"] = _obter_turmas_por_serie_cartao(
                                gabarito, escola, serie, municipio, user, permissao, _periodo_bounds_dados_cartao()
                            )

        return jsonify(response), 200
    except Exception as e:
        from app.services.application_cycle_service import CycleResolutionError

        if isinstance(e, CycleResolutionError):
            raise
        logging.error(f"Erro ao obter opções de filtros (cartão resposta): {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao obter opções de filtros", "details": str(e)}), 500


# ==================== EVOLUÇÃO: OPÇÕES DE FILTRO (Estado → Município → Escola → Série → Turma) ====================

def _user_city_id_cartao(user: dict) -> str:
    return str((user.get("city_id") or user.get("tenant_id")) or "").strip()


def _cartao_resposta_only_gabarito_filter(query):
    """Exclui gabaritos vinculados a prova online virtual."""
    return query.outerjoin(Test, AnswerSheetGabarito.test_id == Test.id).filter(
        or_(
            AnswerSheetGabarito.test_id.is_(None),
            Test.evaluation_mode == "physical",
        )
    )


def _obter_escolas_por_municipio_evolucao_cartao(
    municipio_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """Escolas do município com ao menos um cartão resposta corrigido (AnswerSheetResult)."""
    city = City.query.get(municipio_id)
    if not city:
        return []
    city_id_str = str(city.id) if city.id else ""
    if permissao["scope"] != "all" and _user_city_id_cartao(user) != city_id_str:
        return []

    school_rows = (
        db.session.query(School.id, School.name)
        .join(Class, School.id == Class.school_id)
        .join(Student, Student.class_id == Class.id)
        .join(AnswerSheetResult, AnswerSheetResult.student_id == Student.id)
        .join(AnswerSheetGabarito, AnswerSheetGabarito.id == AnswerSheetResult.gabarito_id)
        .filter(School.city_id == city.id)
    )
    from app.services.application_cycle_service import apply_gabarito_year_filter

    school_rows = apply_gabarito_year_filter(
        _cartao_resposta_only_gabarito_filter(school_rows),
        AnswerSheetGabarito.id,
    ).distinct().all()

    if permissao["scope"] == "escola":
        user_role = str(user.get("role") or "").lower()
        if user_role in ("diretor", "coordenador"):
            from app.models.manager import Manager

            manager = Manager.query.filter_by(user_id=user["id"]).first()
            if manager and manager.school_id:
                school_rows = [
                    (s[0], s[1])
                    for s in school_rows
                    if str(s[0]) == str(manager.school_id)
                ]
            else:
                return []
        elif user_role == "professor":
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass

            teacher = Teacher.query.filter_by(user_id=user["id"]).first()
            if not teacher:
                return []
            teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
            teacher_class_ids = [tc.class_id for tc in teacher_classes]
            if not teacher_class_ids:
                return []
            sid_set = {
                str(s[0])
                for s in db.session.query(Class.school_id)
                .filter(Class.id.in_(teacher_class_ids))
                .distinct()
                .all()
                if s[0]
            }
            school_rows = [(s[0], s[1]) for s in school_rows if str(s[0]) in sid_set]

    return [{"id": str(e[0]), "nome": e[1] or ""} for e in school_rows]


def _obter_series_por_escola_evolucao_cartao(
    municipio_id: str, escola_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """Séries da escola com ao menos um cartão resposta corrigido."""
    city = City.query.get(municipio_id)
    if not city:
        return []
    city_id_str = str(city.id) if city.id else ""
    if permissao["scope"] != "all" and _user_city_id_cartao(user) != city_id_str:
        return []

    escola_id_str = str(escola_id).strip()
    query_series = (
        Grade.query.with_entities(Grade.id, Grade.name)
        .join(Class, Grade.id == Class.grade_id)
        .join(Student, Student.class_id == Class.id)
        .join(AnswerSheetResult, AnswerSheetResult.student_id == Student.id)
        .join(AnswerSheetGabarito, AnswerSheetGabarito.id == AnswerSheetResult.gabarito_id)
        .join(School, School.id == Class.school_id)
        .filter(School.city_id == city.id)
        .filter(School.id == escola_id_str)
    )
    from app.services.application_cycle_service import apply_gabarito_year_filter

    query_series = apply_gabarito_year_filter(
        _cartao_resposta_only_gabarito_filter(query_series),
        AnswerSheetGabarito.id,
    )

    if permissao["scope"] == "escola" and str(user.get("role") or "").lower() == "professor":
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass

        teacher = Teacher.query.filter_by(user_id=user["id"]).first()
        if not teacher:
            return []
        teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
        teacher_class_ids = [tc.class_id for tc in teacher_classes]
        if not teacher_class_ids:
            return []
        query_series = query_series.filter(Class.id.in_(teacher_class_ids))

    series = query_series.distinct().all()
    return [{"id": str(s[0]), "nome": s[1]} for s in series]


def _obter_turmas_por_serie_evolucao_cartao(
    municipio_id: str, escola_id: str, serie_id: str, user: dict, permissao: dict
) -> List[Dict[str, Any]]:
    """Turmas da escola/série com ao menos um cartão resposta corrigido."""
    from app.utils.class_label_helpers import normalize_shift

    city = City.query.get(municipio_id)
    if not city:
        return []
    city_id_str = str(city.id) if city.id else ""
    if permissao["scope"] != "all" and _user_city_id_cartao(user) != city_id_str:
        return []

    escola_id_str = str(escola_id).strip()
    serie_id_str = str(serie_id).strip()
    query_turmas = (
        Class.query.with_entities(Class.id, Class.name, Class.shift)
        .join(Student, Student.class_id == Class.id)
        .join(AnswerSheetResult, AnswerSheetResult.student_id == Student.id)
        .join(AnswerSheetGabarito, AnswerSheetGabarito.id == AnswerSheetResult.gabarito_id)
        .join(School, School.id == Class.school_id)
        .join(Grade, Class.grade_id == Grade.id)
        .filter(School.city_id == city.id)
        .filter(School.id == escola_id_str)
        .filter(cast(Grade.id, String) == serie_id_str)
    )
    from app.services.application_cycle_service import apply_gabarito_year_filter

    query_turmas = apply_gabarito_year_filter(
        _cartao_resposta_only_gabarito_filter(query_turmas),
        AnswerSheetGabarito.id,
    )

    if permissao["scope"] == "escola" and str(user.get("role") or "").lower() == "professor":
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass

        teacher = Teacher.query.filter_by(user_id=user["id"]).first()
        if not teacher:
            return []
        teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
        teacher_class_ids = [tc.class_id for tc in teacher_classes]
        if not teacher_class_ids:
            return []
        query_turmas = query_turmas.filter(Class.id.in_(teacher_class_ids))

    turmas = query_turmas.distinct().all()
    return [
        {
            "id": str(t[0]),
            "nome": t[1] or f"Turma {t[0]}",
            "shift": normalize_shift(t[2]) or "",
        }
        for t in turmas
    ]


def _parse_data_filtro_evolucao_cartao(value: Optional[str]):
    if not value or not str(value).strip():
        return None
    value = str(value).strip()
    try:
        if re.match(r"\d{1,2}/\d{1,2}/\d{4}", value):
            return datetime.strptime(value, "%d/%m/%Y")
        return dateutil.parser.parse(value)
    except (ValueError, TypeError):
        return None


def _formatar_data_evolucao_cartao(val) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, str) and not val.strip():
        return None
    try:
        if isinstance(val, str):
            if re.match(r"^\d{4}-\d{2}-\d{2}", val):
                dt = dateutil.parser.parse(val[:10])
                return dt.strftime("%d/%m/%Y")
            return dateutil.parser.parse(val).strftime("%d/%m/%Y")
        if hasattr(val, "strftime"):
            return val.strftime("%d/%m/%Y")
        return str(val)[:10] if len(str(val)) >= 10 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _obter_gabaritos_evolucao_cartao(
    municipio_id: str,
    user: dict,
    permissao: dict,
    escola_id: Optional[str] = None,
    serie_id: Optional[str] = None,
    turma_id: Optional[str] = None,
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    nome: Optional[str] = None,
    area_type: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Gabaritos com resultados no recorte geo/filtros — espelha _obter_avaliacoes_evolucao."""
    from app.routes.answer_sheet_evaluation_listing import user_can_access_gabarito

    municipio_str = str(municipio_id).strip() if municipio_id else ""
    city = City.query.get(municipio_str) if municipio_str else None
    if not city:
        return []

    city_id_str = str(city.id) if city.id else ""
    if permissao["scope"] != "all" and _user_city_id_cartao(user) != city_id_str:
        return []

    escola_param = (escola_id or "all").strip() if escola_id else "all"
    if escola_param.lower() == "all":
        escola_param = "all"

    def _norm_filtro(val, all_values):
        if not val:
            return None
        s = str(val).strip()
        if not s or s.lower() in all_values:
            return None
        return s

    serie_param = _norm_filtro(serie_id, ("all",))
    turma_param = _norm_filtro(turma_id, ("all", "todas"))

    query = (
        AnswerSheetGabarito.query.with_entities(
            AnswerSheetGabarito.id,
            AnswerSheetGabarito.title,
            func.min(AnswerSheetResult.corrected_at).label("data_correcao"),
            AnswerSheetGabarito.created_at,
            func.array_agg(func.distinct(Class.id)).label("turma_ids"),
        )
        .join(AnswerSheetResult, AnswerSheetResult.gabarito_id == AnswerSheetGabarito.id)
        .join(Student, AnswerSheetResult.student_id == Student.id)
        .join(Class, Student.class_id == Class.id)
        .join(School, Class.school_id == School.id)
        .filter(School.city_id == city_id_str)
    )
    query = _cartao_resposta_only_gabarito_filter(query)
    from app.services.application_cycle_service import apply_gabarito_year_filter

    query = apply_gabarito_year_filter(query, AnswerSheetGabarito.id)

    if escola_param.lower() != "all":
        query = query.filter(School.id == str(escola_param))
    query = apply_area_type_to_query(query, area_type)

    if serie_param:
        query = query.join(Grade, Class.grade_id == Grade.id)
        query = query.filter(cast(Grade.id, String) == serie_param)

    if turma_param:
        query = query.filter(cast(Class.id, String) == turma_param)

    dt_inicio = _parse_data_filtro_evolucao_cartao(data_inicio)
    dt_fim = _parse_data_filtro_evolucao_cartao(data_fim)
    if dt_inicio is not None:
        query = query.filter(AnswerSheetResult.corrected_at >= dt_inicio)
    if dt_fim is not None:
        query = query.filter(
            AnswerSheetResult.corrected_at
            <= datetime(dt_fim.year, dt_fim.month, dt_fim.day, 23, 59, 59)
        )

    if nome and str(nome).strip():
        query = query.filter(AnswerSheetGabarito.title.ilike(f"%{nome.strip()}%"))

    if permissao["scope"] == "escola":
        user_role = str(user.get("role") or "").lower()
        if user_role in ("diretor", "coordenador"):
            from app.models.manager import Manager

            manager = Manager.query.filter_by(user_id=user["id"]).first()
            if manager and manager.school_id:
                query = query.filter(School.id == manager.school_id)
            else:
                return []
        elif user_role == "professor":
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass

            teacher = Teacher.query.filter_by(user_id=user["id"]).first()
            if not teacher:
                return []
            teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
            teacher_class_ids = [tc.class_id for tc in teacher_classes]
            if not teacher_class_ids:
                return []
            query = query.filter(Class.id.in_(teacher_class_ids))

    query = query.group_by(
        AnswerSheetGabarito.id,
        AnswerSheetGabarito.title,
        AnswerSheetGabarito.created_at,
    )
    rows = query.all()

    turmas_info = _turmas_info_evolucao_cartao(
        {cid for row in rows for cid in (row[4] or []) if cid}
    )
    city_id = str(user.get("city_id") or "") or None
    result: List[Dict[str, Any]] = []
    for row in rows:
        gab_id, title, data_corr, created_at, turma_ids = row[0], row[1], row[2], row[3], row[4]
        gab = AnswerSheetGabarito.query.get(gab_id)
        if not gab or not user_can_access_gabarito(user, permissao, gab, city_id):
            continue
        data_exibir = _formatar_data_evolucao_cartao(data_corr)
        if data_exibir is None:
            data_exibir = _formatar_data_evolucao_cartao(created_at)
        item = {
            "id": str(gab_id),
            "titulo": title or "",
            "data": data_exibir,
        }
        item.update(
            _detalhes_gabarito_evolucao_cartao(gab, turma_ids or [], turmas_info, data_corr or created_at)
        )
        result.append(item)
    return result


def _turmas_info_evolucao_cartao(class_ids: Set[Any]) -> Dict[str, Dict[str, Any]]:
    """id da turma → {id, nome, serie_id, serie, escola_id, escola} (uma ida ao banco por tabela)."""
    if not class_ids:
        return {}
    classes = Class.query.filter(Class.id.in_(list(class_ids))).all()
    grade_ids = list({c.grade_id for c in classes if c.grade_id})
    school_ids = list({str(c.school_id) for c in classes if c.school_id})
    grades = (
        {str(g.id): g.name for g in Grade.query.filter(Grade.id.in_(grade_ids)).all()}
        if grade_ids
        else {}
    )
    schools = (
        {str(s.id): s.name for s in School.query.filter(School.id.in_(school_ids)).all()}
        if school_ids
        else {}
    )
    out: Dict[str, Dict[str, Any]] = {}
    for c in classes:
        gid = str(c.grade_id) if c.grade_id else None
        sid = str(c.school_id) if c.school_id else None
        out[str(c.id)] = {
            "id": str(c.id),
            "nome": c.name or "",
            "serie_id": gid,
            "serie": grades.get(gid) if gid else None,
            "escola_id": sid,
            "escola": schools.get(sid) if sid else None,
        }
    return out


def _detalhes_gabarito_evolucao_cartao(
    gab: AnswerSheetGabarito,
    turma_ids: List[Any],
    turmas_info: Dict[str, Dict[str, Any]],
    data_ref: Optional[datetime],
) -> Dict[str, Any]:
    """Campos extras do seletor de Evolução (aba Escola · Série · Turma)."""
    from app.services.cartao_resposta.gabarito_grades import (
        course_name_for_grade_label,
        get_gabarito_grades,
    )

    try:
        disciplinas = [
            {"id": b["id"], "nome": b["nome"]}
            for b in _extrair_blocos_por_disciplina_cartao(gab.blocks_config or {})
        ]
    except Exception:
        disciplinas = []
    series = get_gabarito_grades(gab)
    turmas = sorted(
        (turmas_info[str(cid)] for cid in turma_ids if str(cid) in turmas_info),
        key=lambda t: ((t.get("escola") or "").lower(), (t.get("serie") or "").lower(), t["nome"].lower()),
    )
    etapas = sorted({course_name_for_grade_label(s.get("name") or "") for s in series} - {""})
    return {
        "origem": "cartao_resposta",
        "data_iso": data_ref.isoformat() if isinstance(data_ref, datetime) else None,
        "disciplinas": disciplinas,
        "series": series,
        "multi_serie": len(series) > 1,
        "etapas": etapas,
        "turmas": turmas,
        "total_turmas": len(turmas),
    }


@bp.route("/evolucao/opcoes-filtros", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def obter_opcoes_filtros_evolucao_cartao():
    """
    Opções de filtro para a tela de Evolução (cartão resposta).
    Hierarquia: Estado → Município → Escola → Série → Turma.
    Gabaritos vêm depois via GET /answer-sheets/evolucao/gabaritos.
    """
    try:
        from app.permissions import get_user_permission_scope

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        permissao = get_user_permission_scope(user)
        if not permissao.get("permitted"):
            return jsonify({"error": permissao.get("error", "Acesso negado")}), 403

        estado = request.args.get("estado")
        municipio = request.args.get("municipio")
        escola = request.args.get("escola")
        serie = request.args.get("serie")

        user_city = _user_city_id_cartao(user)
        if permissao["scope"] != "all" and municipio and str(municipio).strip() != user_city:
            return jsonify({
                "error": "Você só pode visualizar dados de evolução do seu município."
            }), 403

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        response: Dict[str, Any] = {}
        response["estados"] = _obter_estados_disponiveis_cartao(user, permissao)

        if estado:
            response["municipios"] = _obter_municipios_por_estado_cartao(estado, user, permissao)
            if municipio:
                municipio_str = str(municipio).strip()
                set_search_path(city_id_to_schema_name(municipio_str))
                response["escolas"] = narrow_escola_options(
                    _obter_escolas_por_municipio_evolucao_cartao(
                        municipio_str, user, permissao
                    ),
                    area_type,
                )
                if escola and str(escola).strip().lower() != "all":
                    response["series"] = _obter_series_por_escola_evolucao_cartao(
                        municipio_str, escola, user, permissao
                    )
                    if serie and str(serie).strip().lower() != "all":
                        response["turmas"] = _obter_turmas_por_serie_evolucao_cartao(
                            municipio_str, escola, serie, user, permissao
                        )

        return jsonify(response), 200
    except Exception as e:
        logging.error(
            "Erro ao obter opções de filtros Evolução (cartão resposta): %s",
            e,
            exc_info=True,
        )
        return jsonify({"error": "Erro ao obter opções de filtros", "details": str(e)}), 500


@bp.route("/evolucao/gabaritos", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def listar_gabaritos_evolucao_cartao():
    """
    Lista gabaritos disponíveis para comparação na tela de Evolução (cartão resposta).
    Espelha GET /evaluation-results/evolucao/avaliacoes.

    Query params:
    - estado (obrigatório)
    - municipio (obrigatório)
    - escola, serie, turma (opcionais; 'all' para todas)
    - data_inicio, data_fim (opcionais; dd/mm/aaaa ou ISO)
    - nome (opcional): busca no título do gabarito
    """
    try:
        from app.permissions import get_user_permission_scope

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        permissao = get_user_permission_scope(user)
        if not permissao.get("permitted"):
            return jsonify({"error": permissao.get("error", "Acesso negado")}), 403

        estado = request.args.get("estado") or ""
        municipio = request.args.get("municipio") or ""
        escola = request.args.get("escola")
        serie = request.args.get("serie")
        turma = request.args.get("turma")
        data_inicio = request.args.get("data_inicio")
        data_fim = request.args.get("data_fim")
        nome = request.args.get("nome")

        if not estado.strip() or not municipio.strip():
            return jsonify({
                "error": "Os parâmetros 'estado' e 'municipio' são obrigatórios para Evolução."
            }), 400

        municipio_id = str(municipio).strip()
        user_city = _user_city_id_cartao(user)
        if permissao["scope"] != "all" and user_city != municipio_id:
            return jsonify({
                "error": "Você só pode listar gabaritos de evolução do seu município."
            }), 403

        city = City.query.get(municipio_id)
        if not city:
            return jsonify({"error": "Município não encontrado"}), 404
        if estado and city.state and str(city.state).strip().upper() != str(estado).strip().upper():
            return jsonify({"error": "Município não pertence ao estado informado"}), 400

        set_search_path(city_id_to_schema_name(municipio_id))

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        gabaritos = _obter_gabaritos_evolucao_cartao(
            municipio_id=municipio_id,
            user=user,
            permissao=permissao,
            escola_id=escola,
            serie_id=serie,
            turma_id=turma,
            data_inicio=data_inicio,
            data_fim=data_fim,
            nome=nome,
            area_type=area_type,
        )

        return jsonify({
            "source_type": "cartao_resposta",
            "gabaritos": gabaritos,
            "total": len(gabaritos),
        }), 200
    except Exception as e:
        logging.error(
            "Erro ao listar gabaritos para Evolução (cartão resposta): %s",
            e,
            exc_info=True,
        )
        return jsonify({"error": "Erro ao listar gabaritos", "details": str(e)}), 500


@bp.route("/evolucao/alunos", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def listar_alunos_evolucao_cartao():
    """
    Lista alunos do escopo com evolução completa em todos os gabaritos que fizeram.
    Espelha GET /evaluation-results/evolucao/alunos.

    Query params:
    - estado, municipio (obrigatórios)
    - escola, serie, turma (opcionais; 'all' = sem recorte)
    - data_inicio, data_fim (opcionais)
    - nome_aluno (opcional)
    - page, per_page (opcionais; default 1 / 50, máx. 100)
    """
    try:
        from app.permissions import get_user_permission_scope
        from app.routes.evaluation_results_routes import (
            _aplicar_restricoes_escopo_evolucao_alunos,
            _buscar_alunos_por_escopo,
            _determinar_escopo_busca,
            _determinar_escopo_calculo,
            _nivel_granularidade_evolucao_alunos,
        )
        from app.services.student_evolution_service import StudentEvolutionService

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        permissao = get_user_permission_scope(user)
        if not permissao.get("permitted"):
            return jsonify({"error": permissao.get("error", "Acesso negado")}), 403

        estado = request.args.get("estado") or ""
        municipio = request.args.get("municipio") or ""
        escola = request.args.get("escola")
        serie = request.args.get("serie")
        turma = request.args.get("turma")
        data_inicio = request.args.get("data_inicio")
        data_fim = request.args.get("data_fim")
        nome_aluno = (request.args.get("nome_aluno") or "").strip()
        page = request.args.get("page", 1, type=int)
        per_page = request.args.get("per_page", 50, type=int)

        if not estado.strip() or not municipio.strip():
            return jsonify({
                "error": "Os parâmetros 'estado' e 'municipio' são obrigatórios para Evolução."
            }), 400

        municipio_id = str(municipio).strip()
        user_city = _user_city_id_cartao(user)
        if permissao["scope"] != "all" and user_city != municipio_id:
            return jsonify({
                "error": "Você só pode listar evolução de alunos do seu município."
            }), 403

        city = City.query.get(municipio_id)
        if not city:
            return jsonify({"error": "Município não encontrado"}), 404
        if estado and city.state and str(city.state).strip().upper() != str(estado).strip().upper():
            return jsonify({"error": "Município não pertence ao estado informado"}), 400

        set_search_path(city_id_to_schema_name(municipio_id))

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        scope_info = _determinar_escopo_busca(
            estado, municipio_id, escola, serie, turma, None, user
        )
        scope_info = apply_area_type_to_scope(scope_info, area_type)
        if not scope_info:
            return jsonify({"error": "Não foi possível determinar o escopo de busca"}), 400

        scope_info = _aplicar_restricoes_escopo_evolucao_alunos(scope_info, user)
        if scope_info.get("escola") and (not escola or str(escola).lower() == "all"):
            escola = scope_info.get("escola")

        nivel = _nivel_granularidade_evolucao_alunos(escola, serie, turma)
        if nivel in ("serie", "turma") and (
            not escola or str(escola).strip().lower() in ("all", "")
        ):
            return jsonify({
                "error": "Para filtrar por série ou turma, selecione também a escola."
            }), 400

        escopo_calculo = _determinar_escopo_calculo(scope_info, nivel)
        alunos = _buscar_alunos_por_escopo(escopo_calculo)

        if nome_aluno:
            nome_lower = nome_aluno.lower()
            alunos = [a for a in alunos if a.name and nome_lower in a.name.lower()]

        dt_inicio = _parse_data_filtro_evolucao_cartao(data_inicio)
        dt_fim = _parse_data_filtro_evolucao_cartao(data_fim)

        evolution = StudentEvolutionService.build_answer_sheet_evolution_for_students(
            alunos,
            data_inicio=dt_inicio,
            data_fim=dt_fim,
            page=page,
            per_page=per_page,
        )

        return jsonify({
            "source_type": "cartao_resposta",
            "filters": {
                "estado": estado,
                "municipio": municipio_id,
                "escola": escola,
                "serie": serie,
                "turma": turma,
                "data_inicio": data_inicio,
                "data_fim": data_fim,
                "nome_aluno": nome_aluno or None,
            },
            "pagination": evolution["pagination"],
            "students": evolution["students"],
        }), 200
    except Exception as e:
        from app.services.application_cycle_service import CycleResolutionError

        if isinstance(e, CycleResolutionError):
            return jsonify(e.payload), e.status
        logging.error(
            "Erro ao listar alunos para Evolução (cartão resposta): %s",
            e,
            exc_info=True,
        )
        return jsonify({"error": "Erro ao listar evolução dos alunos", "details": str(e)}), 500


def _parse_gabarito_ids_from_body(data: dict, field: str = "gabarito_ids") -> Tuple[Optional[List[str]], Optional[tuple]]:
    """Valida lista de gabarito_ids no body JSON. Retorna (ids, None) ou (None, (response, status))."""
    if field not in data:
        return None, (jsonify({"error": f"Campo '{field}' é obrigatório no body JSON"}), 400)
    raw = data[field]
    if not isinstance(raw, list):
        return None, (jsonify({"error": f"Campo '{field}' deve ser uma lista de strings"}), 400)
    gabarito_ids = [
        gid.strip()
        for gid in raw
        if gid and isinstance(gid, str) and gid.strip()
    ]
    if len(gabarito_ids) < 2:
        return None, (jsonify({"error": "Mínimo de 2 gabaritos necessário para comparação"}), 400)
    if len(gabarito_ids) != len(set(gabarito_ids)):
        return None, (jsonify({"error": "IDs de gabaritos duplicados encontrados"}), 400)
    return gabarito_ids, None


def _build_compare_scope_cartao(data: dict, user: dict) -> Tuple[Optional[dict], str, Optional[tuple]]:
    """
    Monta scope_info + nivel_granularidade a partir do body do /compare (cartão).
    Filtros opcionais: estado, municipio, escola, serie, turma (mesmos nomes de resultados-agregados).
    Sem municipio no body, usa city_id do tenant/usuário.
    Retorna (scope_info, nivel, None) ou (None, "", (response, status)).
    """
    from app.utils.tenant_middleware import get_current_tenant_context

    estado = data.get("estado")
    municipio = data.get("municipio")
    escola = data.get("escola")
    serie = data.get("serie")
    turma = data.get("turma")

    municipio_id = None
    city_data = None
    if _is_valid_filter(municipio):
        city_data = City.query.get(str(municipio).strip()) or City.query.filter(
            City.name.ilike(f"%{str(municipio).strip()}%")
        ).first()
        if not city_data:
            return None, "", (jsonify({"error": "Município não encontrado"}), 404)
        municipio_id = city_data.id
    else:
        ctx = get_current_tenant_context()
        municipio_id = (ctx.city_id if ctx and getattr(ctx, "city_id", None) else None) or user.get(
            "city_id"
        )
        if municipio_id:
            city_data = City.query.get(municipio_id)
        if not municipio_id or not city_data:
            return None, "", (
                jsonify({"error": "Município é obrigatório (body.municipio ou contexto do tenant)"}),
                400,
            )

    estado_ef = None
    if _is_valid_filter(estado):
        estado_ef = str(estado).strip()
    elif city_data and getattr(city_data, "state", None):
        estado_ef = city_data.state

    scope_info = {
        "municipio_id": municipio_id,
        "city_data": city_data,
        "estado": estado_ef,
        "municipio": str(municipio_id),
        "escola": str(escola).strip() if _is_valid_filter(escola) else None,
        "serie": str(serie).strip() if _is_valid_filter(serie) else None,
        "turma": str(turma).strip() if _is_valid_filter(turma) else None,
        "gabarito": None,
        "escolas": [],
    }
    try:
        area_type = parse_area_type_filter(data.get("tipo_area"))
    except ValueError as ve:
        return None, "", (jsonify({"error": str(ve)}), 400)
    apply_area_type_to_scope(scope_info, area_type, fill_from_catalog=True)
    nivel = _determinar_nivel_granularidade_cartao(
        estado_ef,
        municipio_id,
        scope_info.get("escola"),
        scope_info.get("serie"),
        scope_info.get("turma"),
        "dummy",  # força recorte por turma/série/escola/município (não estado)
    )
    return scope_info, nivel, None


def _validate_gabaritos_compare_access(user: dict, gabarito_ids: List[str]):
    """
    Verifica existência, resultados e permissão de acesso aos gabaritos.
    Retorna (gabaritos, None) ou (None, (response, status)).
    """
    from app.permissions import get_user_permission_scope
    from app.routes.answer_sheet_evaluation_listing import user_can_access_gabarito

    gabaritos = AnswerSheetGabarito.query.filter(
        AnswerSheetGabarito.id.in_(gabarito_ids)
    ).all()
    found = {g.id for g in gabaritos}
    missing = set(gabarito_ids) - found
    if missing:
        return None, (
            jsonify({"error": f"Gabaritos não encontrados: {list(missing)}"}),
            404,
        )

    permissao = get_user_permission_scope(user) if user else {"permitted": True, "scope": "all"}
    if not permissao.get("permitted"):
        return None, (jsonify({"error": "Acesso negado"}), 403)

    city_id = str(user.get("city_id") or "") or None
    unauthorized = []
    for gab in gabaritos:
        if not user_can_access_gabarito(user, permissao, gab, city_id):
            unauthorized.append(gab.id)

    if unauthorized:
        return None, (
            jsonify(
                {
                    "error": "Você não tem permissão para comparar um ou mais gabaritos",
                    "unauthorized_ids": unauthorized,
                }
            ),
            403,
        )

    for gid in gabarito_ids:
        from app.services.application_cycle_service import scope_answer_sheet_query

        has_results = scope_answer_sheet_query(
            AnswerSheetResult.query.filter_by(gabarito_id=gid),
            AnswerSheetResult,
            gid,
        ).first()
        if not has_results:
            return None, (
                jsonify({"error": f"Gabarito {gid} não possui resultados calculados"}),
                400,
            )

    return gabaritos, None


@bp.route('/compare', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def comparar_gabaritos_cartao():
    """
    Compara múltiplos gabaritos (cartões resposta) e mostra evolução sequencial.
    Body JSON:
      - gabarito_ids (obrigatório): ["id1", "id2", ...] — mínimo 2
      - estado, municipio, escola, serie, turma (opcionais): mesmos filtros de
        GET /answer-sheets/resultados-agregados
    Sem escola/série/turma → agregação municipal; com escola → mesma base do
    resultados-agregados filtrado por escola.
    """
    try:
        from app.services.answer_sheet_comparison_service import AnswerSheetComparisonService

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json()
        if not data:
            return jsonify({"error": "Body JSON é obrigatório"}), 400

        gabarito_ids, err = _parse_gabarito_ids_from_body(data)
        if err:
            return err

        _, err = _validate_gabaritos_compare_access(user, gabarito_ids)
        if err:
            return err

        scope_info, nivel, err = _build_compare_scope_cartao(data, user)
        if err:
            return err

        comparison_result = AnswerSheetComparisonService.compare_gabaritos(
            gabarito_ids,
            scope_info=scope_info,
            nivel_granularidade=nivel,
            user=user,
        )
        if not comparison_result:
            return jsonify({"error": "Erro ao realizar comparação dos gabaritos"}), 500

        return jsonify(comparison_result), 200
    except Exception as e:
        ids_log = gabarito_ids if "gabarito_ids" in locals() else "N/A"
        logging.error("Erro ao comparar gabaritos %s: %s", ids_log, e, exc_info=True)
        return jsonify({"error": "Erro ao comparar gabaritos", "details": str(e)}), 500


def _calcular_compare_groups_cartao(data: dict, user: dict):
    """
    Body de /compare-groups (cartão) → payload de evolução por grupos.
    Retorna (payload, None) ou (None, (response, status)).
    """
    from app.services.alunos_resultado_filtro import AlunosFiltroInvalido, parse_alunos_filtro
    from app.services.answer_sheet_evolution_groups_service import (
        PermissaoGruposCartaoError,
        compare_gabaritos_by_groups,
        restricao_por_perfil,
        validar_filtros_do_perfil,
    )

    gabarito_ids, err = _parse_gabarito_ids_from_body(data)
    if err:
        return None, err

    gabaritos, err = _validate_gabaritos_compare_access(user, gabarito_ids)
    if err:
        return None, err

    scope_info, nivel, err = _build_compare_scope_cartao(data, user)
    if err:
        return None, err

    try:
        alunos_filtro = parse_alunos_filtro(data.get("alunos"))
    except AlunosFiltroInvalido as exc:
        return None, (jsonify({"error": str(exc)}), 400)

    try:
        restricao = restricao_por_perfil(user)
        validar_filtros_do_perfil(restricao, scope_info)
    except PermissaoGruposCartaoError as exc:
        return None, (jsonify({"error": str(exc)}), exc.status)

    if alunos_filtro != "todos":
        scope_info["alunos"] = alunos_filtro

    por_id = {str(g.id): g for g in gabaritos}
    ordenados = [por_id[gid] for gid in gabarito_ids]
    filtros_aplicados = {
        "estado": scope_info.get("estado"),
        "municipio": str(scope_info.get("municipio_id")),
        "escola": scope_info.get("escola"),
        "serie": scope_info.get("serie"),
        "turma": scope_info.get("turma"),
        "tipo_area": parse_area_type_filter(data.get("tipo_area")),
        "alunos": alunos_filtro if "alunos" in data else None,
    }
    payload = compare_gabaritos_by_groups(
        ordenados,
        view_by=str(data.get("visualizar_por") or data.get("view_by") or "turma"),
        scope_info=scope_info,
        nivel_granularidade=nivel,
        user=user,
        alunos_filtro=alunos_filtro,
        filtros_aplicados=filtros_aplicados,
        restricao=restricao,
    )
    return payload, None


@bp.route('/compare-groups', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def comparar_gabaritos_por_grupos_cartao():
    """
    Evolução por grupos (turma / série / escola) entre cartões-resposta.
    Mesmo contrato de POST /test/compare-groups.
    Body JSON:
      - gabarito_ids (obrigatório, mín. 2): a ordem é a da linha do tempo
      - visualizar_por: turma | serie | escola (padrão turma)
      - estado, municipio, escola, serie, turma, tipo_area (opcionais)
      - alunos: todos | regular | regular_adap | adap (padrão todos)
    Números de cada grupo = GET /answer-sheets/resultados-agregados no mesmo recorte.
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json()
        if not data:
            return jsonify({"error": "Body JSON é obrigatório"}), 400

        payload, err = _calcular_compare_groups_cartao(data, user)
        if err:
            return err
        return jsonify(payload), 200
    except Exception as e:
        logging.error("Erro em /answer-sheets/compare-groups: %s", e, exc_info=True)
        return jsonify({"error": "Erro ao comparar por grupos", "details": str(e)}), 500


@bp.route('/compare-groups/export-excel', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def export_compare_groups_excel_cartao():
    """
    Excel da evolução por grupos (cartão-resposta). Mesmo body de POST /compare-groups,
    mais municipality / state / department (opcionais, capa).
    """
    try:
        from flask import Response
        from app.excel_export.groups_exporter import ExcelEvolutionGroupsExporter

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json()
        if not data:
            return jsonify({"error": "Body JSON é obrigatório"}), 400

        payload, err = _calcular_compare_groups_cartao(data, user)
        if err:
            return err

        city = (payload.get("filtros_aplicados") or {}).get("municipio")
        city_data = City.query.get(city) if city else None
        excel_file = ExcelEvolutionGroupsExporter().export(
            payload,
            municipality=data.get("municipality") or (city_data.name if city_data else None),
            state=data.get("state") or getattr(city_data, "state", None),
            department=data.get("department"),
        )

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"relatorio_evolucao_grupos_cartoes_{timestamp}.xlsx"
        return Response(
            excel_file.getvalue(),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            },
        )
    except Exception as e:
        logging.error("Erro ao exportar Excel por grupos (cartão): %s", e, exc_info=True)
        return jsonify({"error": "Erro ao exportar relatório Excel", "details": str(e)}), 500


@bp.route('/evolution/export-excel', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
@requires_city_context
def export_evolution_excel_cartao():
    """
    Exporta relatório de evolução de cartões resposta para Excel.
    Body JSON: {"gabarito_ids": ["id1", "id2", "id3"]} — mínimo 2.
    """
    try:
        from app.excel_export import ExcelEvolutionExporter
        from flask import Response

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json()
        if not data:
            return jsonify({"error": "Body JSON é obrigatório"}), 400

        gabarito_ids, err = _parse_gabarito_ids_from_body(data)
        if err:
            return err

        _, err = _validate_gabaritos_compare_access(user, gabarito_ids)
        if err:
            return err

        municipality = data.get("municipality") or data.get("municipio")
        state = data.get("state") or data.get("estado")
        department = data.get("department")

        scope_info, nivel, err = _build_compare_scope_cartao(data, user)
        if err:
            return err

        exporter = ExcelEvolutionExporter()
        excel_file = exporter.export_answer_sheets(
            gabarito_ids,
            municipality,
            state,
            department,
            scope_info=scope_info,
            nivel_granularidade=nivel,
            user=user,
        )

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"relatorio_evolucao_cartoes_{timestamp}.xlsx"

        return Response(
            excel_file.getvalue(),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            },
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        ids_log = gabarito_ids if "gabarito_ids" in locals() else "N/A"
        logging.error("Erro ao exportar Excel cartões %s: %s", ids_log, e, exc_info=True)
        return jsonify({"error": "Erro ao exportar relatório Excel", "details": str(e)}), 500


@bp.route('/student/compare', methods=['POST'])
@jwt_required()
@role_required("aluno")
@requires_city_context
def comparar_gabaritos_aluno_proprio():
    """
    Compara evolução do aluno entre múltiplos gabaritos (cartões resposta).
    Body JSON: {"student_id": "user_id", "gabarito_ids": ["id1", "id2"]}
    """
    try:
        from app.services.answer_sheet_comparison_service import AnswerSheetComparisonService
        from app.services.skills_map_service import _participating_answer_sheet_result

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json()
        if not data:
            return jsonify({"error": "Body JSON é obrigatório"}), 400

        if "student_id" not in data:
            return jsonify({"error": "Campo 'student_id' é obrigatório no body JSON"}), 400

        student_id = data["student_id"]
        gabarito_ids, err = _parse_gabarito_ids_from_body(data)
        if err:
            return err

        if user["id"] != student_id:
            return jsonify({"error": "Você só pode comparar seus próprios resultados"}), 403

        student = Student.query.filter_by(user_id=student_id).first()
        if not student:
            return jsonify({"error": "Aluno não encontrado"}), 404

        gabaritos = AnswerSheetGabarito.query.filter(
            AnswerSheetGabarito.id.in_(gabarito_ids)
        ).all()
        found = {g.id for g in gabaritos}
        missing = set(gabarito_ids) - found
        if missing:
            return jsonify({"error": f"Gabaritos não encontrados: {list(missing)}"}), 404

        from app.services.application_cycle_service import scope_answer_sheet_results_for_request

        results_exist = scope_answer_sheet_results_for_request(
            AnswerSheetResult.query.filter(
                AnswerSheetResult.student_id == student.id,
                AnswerSheetResult.gabarito_id.in_(gabarito_ids),
            )
        ).all()
        completed = {
            r.gabarito_id
            for r in results_exist
            if _participating_answer_sheet_result(r)
        }
        missing_completed = set(gabarito_ids) - completed
        if missing_completed:
            return jsonify(
                {
                    "error": f"Você não possui resultado corrigido no gabarito {next(iter(missing_completed))}"
                }
            ), 400

        comparison_result = AnswerSheetComparisonService.compare_student_gabaritos_multiple(
            student_id, gabarito_ids
        )
        if not comparison_result:
            return jsonify({"error": "Erro ao realizar comparação dos seus gabaritos"}), 500

        return jsonify(comparison_result), 200
    except Exception as e:
        logging.error(
            "Erro ao comparar gabaritos do aluno %s: %s",
            student_id if "student_id" in locals() else "N/A",
            e,
            exc_info=True,
        )
        return jsonify({"error": "Erro ao comparar seus gabaritos", "details": str(e)}), 500


@bp.route('/student/<string:student_id>/compare', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aluno")
@requires_city_context
def comparar_gabaritos_aluno(student_id):
    """
    Compara evolução de um aluno entre múltiplos gabaritos (cartões resposta).
    Body JSON: {"gabarito_ids": ["id1", "id2", "id3"]}
    """
    try:
        from app.services.answer_sheet_comparison_service import AnswerSheetComparisonService
        from app.services.skills_map_service import _participating_answer_sheet_result
        from app.models.teacher import Teacher
        from app.models.schoolTeacher import SchoolTeacher
        from app.models.manager import Manager

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        student_obj = Student.query.filter_by(user_id=student_id).first()
        if not student_obj:
            student_obj = Student.query.get(student_id)
        if not student_obj:
            return jsonify({"error": f"Aluno não encontrado: {student_id}"}), 404

        data = request.get_json()
        if not data:
            return jsonify({"error": "Body JSON é obrigatório"}), 400

        gabarito_ids, err = _parse_gabarito_ids_from_body(data)
        if err:
            return err

        role = str(user.get("role") or "").lower()
        if role == "aluno":
            if student_obj.user_id != user["id"]:
                return jsonify({"error": "Você só pode comparar seus próprios resultados"}), 403
        elif role == "professor":
            teacher = Teacher.query.filter_by(user_id=user["id"]).first()
            if not teacher:
                return jsonify({"error": "Professor não encontrado"}), 404
            teacher_school = SchoolTeacher.query.filter_by(
                teacher_id=teacher.id,
                school_id=student_obj.school_id,
            ).first()
            if not teacher_school:
                return jsonify({"error": "Você só pode comparar alunos da sua escola"}), 403
        elif role in ("diretor", "coordenador"):
            manager = Manager.query.filter_by(user_id=user["id"]).first()
            if not manager or str(manager.school_id) != str(student_obj.school_id):
                return jsonify({"error": "Você só pode comparar alunos da sua escola"}), 403

        _, err = _validate_gabaritos_compare_access(user, gabarito_ids)
        if err:
            return err

        from app.services.application_cycle_service import scope_answer_sheet_results_for_request

        results_exist = scope_answer_sheet_results_for_request(
            AnswerSheetResult.query.filter(
                AnswerSheetResult.student_id == student_obj.id,
                AnswerSheetResult.gabarito_id.in_(gabarito_ids),
            )
        ).all()
        completed = {
            r.gabarito_id
            for r in results_exist
            if _participating_answer_sheet_result(r)
        }
        missing_completed = set(gabarito_ids) - completed
        if missing_completed:
            return jsonify(
                {
                    "error": f"Aluno não possui resultado corrigido no gabarito {next(iter(missing_completed))}"
                }
            ), 400

        lookup_id = student_obj.user_id or student_obj.id
        comparison_result = AnswerSheetComparisonService.compare_student_gabaritos_multiple(
            lookup_id, gabarito_ids
        )
        if not comparison_result:
            return jsonify({"error": "Erro ao realizar comparação do aluno"}), 500

        return jsonify(comparison_result), 200
    except Exception as e:
        logging.error(
            "Erro ao comparar gabaritos do aluno %s: %s", student_id, e, exc_info=True
        )
        return jsonify({"error": "Erro ao comparar gabaritos do aluno", "details": str(e)}), 500


def _build_por_serie_resultados_agregados_cartao(
    scope_info,
    nivel_granularidade: str,
    gabarito_id: str,
    periodo_bounds,
    user,
    grades: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    """Uma visão agregada por série (escala correta de cada série)."""
    from app.services.cartao_resposta.gabarito_grades import course_name_for_grade_label

    out: List[Dict[str, Any]] = []
    for g in grades or []:
        sid = str(g.get("id") or "").strip()
        if not sid:
            continue
        scope_serie = dict(scope_info or {})
        scope_serie["serie"] = sid
        # Granularidade: se o cliente não filtrou série, desce para nível série no bloco
        nivel_serie = (
            "serie"
            if nivel_granularidade in ("municipio", "escola")
            else nivel_granularidade
        )
        stats = _calcular_estatisticas_consolidadas_cartao(
            scope_serie, nivel_serie, gabarito_id, user, periodo_bounds
        )
        disc = _calcular_resultados_por_disciplina_cartao(
            scope_serie, nivel_serie, gabarito_id, periodo_bounds, user
        )
        _aplicar_contrato_disciplina_cartao(
            stats, disc, scope_serie, nivel_serie, gabarito_id, periodo_bounds, user
        )
        out.append(
            {
                "serie_id": sid,
                "serie": g.get("name") or stats.get("serie"),
                "course_name": course_name_for_grade_label(g.get("name") or ""),
                "estatisticas_gerais": stats,
                "resultados_por_disciplina": disc,
            }
        )
    return out


@bp.route('/resultados-agregados', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def get_resultados_agregados():
    """
    Resultados agregados de cartões resposta (semelhante a GET /evaluation-results/avaliacoes).
    Filtros hierárquicos: estado, municipio, escola, serie, turma, gabarito.
    Query opcional: periodo=YYYY-MM (eco no payload; não restringe resultados após gabarito selecionado).
    Retorna estatísticas gerais, resultados por escola/série/turma, tabela de alunos e ranking.

    Gabarito multi-série: sem filtro ``serie``, inclui ``por_serie`` com agregados
    na escala correta de cada série (não mistura Anos Iniciais × Finais).
    """
    try:
        from app.services.cartao_resposta.gabarito_grades import get_gabarito_grades

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401
        estado = request.args.get('estado')
        municipio = request.args.get('municipio')
        escola = request.args.get('escola')
        serie = request.args.get('serie')
        turma = request.args.get('turma')
        gabarito = request.args.get('gabarito')
        ai_analises = (request.args.get("ai_analises") or "").strip().lower() in {"1", "true", "yes"}
        periodo_raw = request.args.get('periodo')
        from app.services.alunos_resultado_filtro import AlunosFiltroInvalido, parse_alunos_filtro

        try:
            alunos_filtro = parse_alunos_filtro(request.args.get("alunos"))
        except AlunosFiltroInvalido as exc:
            return jsonify({"error": str(exc)}), 400
        if periodo_raw and str(periodo_raw).strip():
            try:
                _parse_cartao_periodo_bounds(str(periodo_raw).strip())
            except ValueError:
                return jsonify({"error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-04)."}), 400
        periodo_bounds_dados = _periodo_bounds_dados_cartao()

        if not _is_valid_filter(estado):
            return jsonify({"error": "Estado é obrigatório e não pode ser 'all'"}), 400
        if not _is_valid_filter(municipio):
            return jsonify({"error": "Município é obrigatório"}), 400

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        scope_info = _determinar_escopo_busca_cartao(
            estado, municipio, escola, serie, turma, gabarito, user, periodo_bounds_dados
        )
        scope_info = apply_area_type_to_scope(scope_info, area_type)
        if isinstance(scope_info, dict) and alunos_filtro != "todos":
            scope_info["alunos"] = alunos_filtro
        if not scope_info:
            return jsonify({"error": "Não foi possível determinar o escopo de busca"}), 400

        nivel_granularidade = _determinar_nivel_granularidade_cartao(estado, municipio, escola, serie, turma, gabarito)
        gabarito_id = str(gabarito).strip() if _is_valid_filter(gabarito) else None
        gabarito_obj = AnswerSheetGabarito.query.get(gabarito_id) if gabarito_id else None
        series_do_gabarito = get_gabarito_grades(gabarito_obj) if gabarito_obj else []
        multi_serie_sem_filtro = (
            bool(gabarito_id)
            and len(series_do_gabarito) > 1
            and not _is_valid_filter(serie)
        )

        estatisticas_gerais = _calcular_estatisticas_consolidadas_cartao(
            scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds_dados
        )
        resultados_por_disciplina = (
            _calcular_resultados_por_disciplina_cartao(
                scope_info, nivel_granularidade, gabarito_id, periodo_bounds_dados, user
            )
            if gabarito_id and not multi_serie_sem_filtro
            else []
        )
        if gabarito_id and not multi_serie_sem_filtro:
            _aplicar_contrato_disciplina_cartao(
                estatisticas_gerais,
                resultados_por_disciplina,
                scope_info,
                nivel_granularidade,
                gabarito_id,
                periodo_bounds_dados,
                user,
            )
        elif isinstance(estatisticas_gerais, dict) and multi_serie_sem_filtro:
            # Evita nota/proficiência única misturando escalas
            estatisticas_gerais["media_nota_geral"] = None
            estatisticas_gerais["media_proficiencia_geral"] = None
            estatisticas_gerais["nivel_classificacao"] = None
            estatisticas_gerais["por_disciplina"] = []
            estatisticas_gerais["requer_filtro_serie"] = True
        resultados_detalhados = (
            _gerar_resultados_detalhados_por_granularidade_cartao(
                scope_info, nivel_granularidade, gabarito_id, periodo_bounds_dados, user
            )
            if gabarito_id
            else []
        )
        tabela_detalhada = (
            _gerar_tabela_detalhada_cartao(scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds_dados)
            if gabarito_id
            else {"disciplinas": [], "geral": {"alunos": []}, "alunos_ausentes": []}
        )
        # Lista de quem não realizou a avaliação (nome, turma, escola, série), fora da tabela.
        alunos_ausentes_lista = (
            tabela_detalhada.pop("alunos_ausentes", []) if isinstance(tabela_detalhada, dict) else []
        )
        ranking = (
            _calcular_ranking_cartao(scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds_dados)
            if gabarito_id and not multi_serie_sem_filtro
            else []
        )
        opcoes_proximos_filtros = _gerar_opcoes_proximos_filtros_cartao(
            scope_info, nivel_granularidade, user, periodo_bounds_dados
        )

        por_serie = []
        if multi_serie_sem_filtro:
            por_serie = _build_por_serie_resultados_agregados_cartao(
                scope_info,
                nivel_granularidade,
                gabarito_id,
                periodo_bounds_dados,
                user,
                series_do_gabarito,
            )

        response_payload = {
            "nivel_granularidade": nivel_granularidade,
            "filtros_aplicados": {
                "estado": estado,
                "municipio": municipio,
                "escola": escola,
                "serie": serie,
                "turma": turma,
                "gabarito": gabarito,
                "periodo": (str(periodo_raw).strip() if periodo_raw and str(periodo_raw).strip() else None),
            },
            "series_do_gabarito": series_do_gabarito,
            "publico_gabarito": _publico_gabarito_payload(gabarito_id),
            "requer_filtro_serie": multi_serie_sem_filtro,
            "por_serie": por_serie,
            "estatisticas_gerais": estatisticas_gerais,
            "resultados_por_disciplina": resultados_por_disciplina,
            "resultados_detalhados": {
                "gabaritos": resultados_detalhados,
                "paginacao": {"page": 1, "per_page": len(resultados_detalhados), "total": len(resultados_detalhados), "total_pages": 1}
            },
            "tabela_detalhada": tabela_detalhada,
            "alunos_ausentes_lista": alunos_ausentes_lista,
            "ranking": ranking,
            "opcoes_proximos_filtros": opcoes_proximos_filtros
        }

        if ai_analises:
            try:
                ttl_sec = int(os.getenv("AI_ANALYSIS_CACHE_TTL_SEC", "3600"))
                prompt_version = str(os.getenv("AI_ANALYSIS_PROMPT_VERSION", "v1"))
                user_id = str(user.get("id") or "")

                # Série/Ano (prioriza filtro)
                serie_ano = (str(serie).strip() if serie and str(serie).strip() and str(serie).strip().lower() != "all" else "")
                if not serie_ano:
                    # fallback: tenta do primeiro aluno
                    alunos_geral = (((tabela_detalhada or {}).get("geral") or {}).get("alunos") or [])
                    if alunos_geral:
                        serie_ano = str(alunos_geral[0].get("serie") or "").strip()

                # Componente curricular: lista de disciplinas presentes
                componentes = []
                for row in (resultados_por_disciplina or []):
                    dn = (row.get("disciplina") if isinstance(row, dict) else None) or ""
                    dn = str(dn).strip()
                    if dn:
                        componentes.append(dn)
                componentes = list(dict.fromkeys(componentes))
                componente_curricular = componentes[0] if len(componentes) == 1 else "all"

                # Níveis de proficiência alcançados (distribuição + médias)
                distrib = (estatisticas_gerais or {}).get("distribuicao_classificacao_geral") or {}
                media_prof = (estatisticas_gerais or {}).get("media_proficiencia_geral")
                media_nota = (estatisticas_gerais or {}).get("media_nota_geral") or (estatisticas_gerais or {}).get("media_nota")
                niveis_proficiencia_alcancados = {
                    "media_proficiencia_geral": media_prof,
                    "media_nota_geral": media_nota,
                    "distribuicao_classificacao_geral": distrib,
                }

                # Habilidades foco: coletar códigos (skills.code) da tabela detalhada
                habilidades_codes = []
                for disc in ((tabela_detalhada or {}).get("disciplinas") or []):
                    for q in (disc.get("questoes") or []):
                        for sk in (q.get("skills") or []):
                            code = (sk.get("code") if isinstance(sk, dict) else "") or ""
                            code = str(code).strip()
                            if code and code.upper() != "N/A":
                                habilidades_codes.append(code)
                habilidades_codes = list(dict.fromkeys(habilidades_codes))

                # Referência da avaliação (gabarito)
                gabarito_title = ""
                try:
                    gab = AnswerSheetGabarito.query.get(str(gabarito_id)) if gabarito_id else None
                    gabarito_title = (getattr(gab, "title", None) or "").strip() if gab else ""
                except Exception:
                    gabarito_title = ""

                prompt = (
                    "Aja como um Especialista em Avaliação Educacional e Gestor Pedagógico Orientado a Dados.\n"
                    "Sua tarefa é gerar um Relatório Escolar Analítico e Reflexivo com base nos resultados de uma avaliação aplicada.\n\n"
                    "[DADOS DE ENTRADA NECESSÁRIOS]\n"
                    f"• Série/Ano Avaliado: {serie_ano}\n"
                    f"• Componente Curricular: {componente_curricular}\n"
                    f"• Níveis de Proficiência Alcançados: {niveis_proficiencia_alcancados}\n"
                    f"• Habilidades Foco da Avaliação: {habilidades_codes}\n\n"
                    "[REGRAS E DIRETRIZES ESTRITAS DE GERAÇÃO]\n"
                    "1. Adaptação de Nomenclatura de Etapa: se Anos Iniciais (1º ao 4º), use matriz de final de ciclo dos Anos Iniciais; "
                    "NUNCA mencione \"5º ano\". Se Anos Finais (6º ao 8º), use matriz de final de ciclo dos Anos Finais; NUNCA mencione \"9º ano\".\n"
                    "2. Restrição de Vocabulário: sob nenhuma circunstância utilize a sigla \"SAEB\" ou faça referência ao \"Sistema de Avaliação da Educação Básica\". "
                    "Use termos como \"avaliação aplicada\", \"instrumento avaliativo\", \"diagnóstico da rede\" ou \"a presente prova\".\n"
                    "3. Princípio da Cumulatividade: deixe claro que a escala está organizada em níveis da menor para a maior proficiência e que cada nível acumula saberes dos níveis anteriores.\n"
                    "4. Alerta para Níveis Críticos: para estudantes no Nível 0 (desempenho menor que 125), emitir alerta de \"atenção especial\".\n\n"
                    "[ESTRUTURA OBRIGATÓRIA DO RELATÓRIO]\n"
                    "I. Panorama Geral da Avaliação Aplicada\n"
                    "II. Reflexão sobre os Níveis Alcançados e Habilidades (para cada nível identificado)\n"
                    "III. Encaminhamentos e Cultura Digital (Opcional, se aplicável)\n\n"
                    "IMPORTANTE: Responda APENAS com um JSON válido (objeto) e nada além do JSON. "
                    "O JSON deve conter as chaves: panorama_geral, reflexao_niveis (lista), encaminhamentos_cultura_digital (opcional), metadados_entrada.\n"
                    f"Metadados adicionais: titulo_avaliacao={gabarito_title or 'Cartão-resposta'}.\n"
                )

                cache_key = _ai_make_cache_key(
                    "answer_sheets_resultados_agregados",
                    user_id=user_id,
                    prompt_version=prompt_version,
                    key_parts={
                        "estado": estado,
                        "municipio": municipio,
                        "escola": escola,
                        "serie": serie,
                        "turma": turma,
                        "gabarito": gabarito,
                        "periodo": (str(periodo_raw).strip() if periodo_raw and str(periodo_raw).strip() else None),
                    },
                )

                cached = _ai_cache_get_status(cache_key)
                if cached and cached.get("status") == "ready":
                    response_payload["analise_ia"] = cached.get("result") or {}
                    response_payload["analise_ia_status"] = "ready"
                    response_payload["analise_ia_cache_key"] = cache_key
                else:
                    # Se Redis indisponível, faz fallback síncrono para não quebrar fluxo
                    r = _get_ai_redis_client()
                    if not r:
                        ai_service = AIAnalysisService()
                        response_payload["analise_ia"] = ai_service.analyze_intervention_plan_json(prompt)
                        response_payload["analise_ia_status"] = "ready"
                    else:
                        # Marcar processing com NX (evita duplicar em paralelo)
                        should_enqueue = _ai_cache_set_processing(cache_key, ttl_sec=ttl_sec)
                        if should_enqueue:
                            generate_ai_analysis_json_to_redis.delay(
                                cache_key=cache_key,
                                prompt=prompt,
                                ttl_sec=ttl_sec,
                            )
                        response_payload["analise_ia_status"] = (cached or {}).get("status") or "processing"
                        response_payload["analise_ia_cache_key"] = cache_key
            except Exception as _exc:
                response_payload["analise_ia"] = {"error": "Falha ao gerar análise de IA", "details": str(_exc)}
                response_payload["analise_ia_status"] = "error"

        return jsonify(response_payload), 200
    except Exception as e:
        logging.error(f"Erro ao obter resultados agregados: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao obter resultados agregados", "details": str(e)}), 500


@bp.route("/resultados-agregados/analise-ia", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def get_resultados_agregados_analise_ia():
    """
    Retorna apenas o status/resultado da análise de IA (JSON) para resultados agregados de cartão-resposta.
    - Consulta Redis primeiro (sem recalcular agregados).
    - Se não houver cache, calcula 1x, dispara Celery e devolve processing.
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        estado = request.args.get("estado")
        municipio = request.args.get("municipio")
        escola = request.args.get("escola")
        serie = request.args.get("serie")
        turma = request.args.get("turma")
        gabarito = request.args.get("gabarito")
        periodo_raw = request.args.get("periodo")

        if not _is_valid_filter(estado):
            return jsonify({"error": "Estado é obrigatório e não pode ser 'all'"}), 400
        if not _is_valid_filter(municipio):
            return jsonify({"error": "Município é obrigatório"}), 400

        ttl_sec = int(os.getenv("AI_ANALYSIS_CACHE_TTL_SEC", "3600"))
        prompt_version = str(os.getenv("AI_ANALYSIS_PROMPT_VERSION", "v1"))
        user_id = str(user.get("id") or "")
        cache_key = _ai_make_cache_key(
            "answer_sheets_resultados_agregados",
            user_id=user_id,
            prompt_version=prompt_version,
            key_parts={
                "estado": estado,
                "municipio": municipio,
                "escola": escola,
                "serie": serie,
                "turma": turma,
                "gabarito": gabarito,
                "periodo": (str(periodo_raw).strip() if periodo_raw and str(periodo_raw).strip() else None),
                "tipo_area": request.args.get("tipo_area"),
            },
        )

        cached = _ai_cache_get_status(cache_key)
        if cached:
            st = cached.get("status")
            if st == "ready":
                return jsonify(
                    {
                        "analise_ia_status": "ready",
                        "analise_ia_cache_key": cache_key,
                        "analise_ia": cached.get("result") or {},
                    }
                ), 200
            if st == "error":
                return jsonify(
                    {
                        "analise_ia_status": "error",
                        "analise_ia_cache_key": cache_key,
                        "error": cached.get("error") or "Falha ao gerar análise de IA",
                        "details": cached.get("details") or "",
                    }
                ), 200
            return jsonify(
                {
                    "analise_ia_status": "processing",
                    "analise_ia_cache_key": cache_key,
                }
            ), 200

        # Cache não existe: calcular dados 1x e disparar task
        if periodo_raw and str(periodo_raw).strip():
            try:
                _parse_cartao_periodo_bounds(str(periodo_raw).strip())
            except ValueError:
                return jsonify({"error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-04)."}), 400
        periodo_bounds_dados = _periodo_bounds_dados_cartao()

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        scope_info = _determinar_escopo_busca_cartao(
            estado, municipio, escola, serie, turma, gabarito, user, periodo_bounds_dados
        )
        scope_info = apply_area_type_to_scope(scope_info, area_type)
        if not scope_info:
            return jsonify({"error": "Não foi possível determinar o escopo de busca"}), 400

        nivel_granularidade = _determinar_nivel_granularidade_cartao(
            estado, municipio, escola, serie, turma, gabarito
        )
        gabarito_id = str(gabarito).strip() if _is_valid_filter(gabarito) else None

        estatisticas_gerais = _calcular_estatisticas_consolidadas_cartao(
            scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds_dados
        )
        resultados_por_disciplina = (
            _calcular_resultados_por_disciplina_cartao(
                scope_info, nivel_granularidade, gabarito_id, periodo_bounds_dados, user
            )
            if gabarito_id
            else []
        )
        _aplicar_contrato_disciplina_cartao(
            estatisticas_gerais,
            resultados_por_disciplina,
            scope_info,
            nivel_granularidade,
            gabarito_id,
            periodo_bounds_dados,
            user,
        )
        tabela_detalhada = (
            _gerar_tabela_detalhada_cartao(
                scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds_dados
            )
            if gabarito_id
            else {"disciplinas": [], "geral": {"alunos": []}}
        )

        # Série/Ano (prioriza filtro)
        serie_ano = (
            str(serie).strip()
            if serie and str(serie).strip() and str(serie).strip().lower() != "all"
            else ""
        )
        if not serie_ano:
            alunos_geral = (((tabela_detalhada or {}).get("geral") or {}).get("alunos") or [])
            if alunos_geral:
                serie_ano = str(alunos_geral[0].get("serie") or "").strip()

        # Disciplinas presentes no payload (para análise por disciplina quando aplicável)
        componentes = []
        by_disc_row = {}
        for row in (resultados_por_disciplina or []):
            if not isinstance(row, dict):
                continue
            dn = str((row.get("disciplina") or "")).strip()
            if not dn:
                continue
            componentes.append(dn)
            by_disc_row[dn] = row
        componentes = list(dict.fromkeys(componentes))
        componente_curricular = componentes[0] if len(componentes) == 1 else "all"

        distrib = (estatisticas_gerais or {}).get("distribuicao_classificacao_geral") or {}
        media_prof = (estatisticas_gerais or {}).get("media_proficiencia_geral")
        media_nota = (estatisticas_gerais or {}).get("media_nota_geral") or (estatisticas_gerais or {}).get("media_nota")
        niveis_proficiencia_alcancados = {
            "media_proficiencia_geral": media_prof,
            "media_nota_geral": media_nota,
            "distribuicao_classificacao_geral": distrib,
        }

        # Habilidades foco: coletar {codigo, descricao} (não apenas código)
        def _safe_uuid(s: str) -> Optional[str]:
            try:
                return str(uuid.UUID(str(s).strip()))
            except Exception:
                return None

        habilidades_foco_geral: List[Dict[str, str]] = []
        # também gerar por disciplina para análise por disciplina
        habilidades_por_disciplina: Dict[str, List[Dict[str, str]]] = {}

        skills_to_fetch_by_id: Set[str] = set()
        skills_to_fetch_by_code: Set[str] = set()
        for disc in ((tabela_detalhada or {}).get("disciplinas") or []):
            dn = str(disc.get("nome") or disc.get("id") or "").strip() or "Outras"
            for q in (disc.get("questoes") or []):
                for sk in (q.get("skills") or []):
                    if not isinstance(sk, dict):
                        continue
                    sid = str(sk.get("id") or "").strip()
                    scode = str(sk.get("code") or "").strip()
                    if sid and _safe_uuid(sid):
                        skills_to_fetch_by_id.add(_safe_uuid(sid))
                    elif sid:
                        skills_to_fetch_by_code.add(sid)
                    if scode and scode.upper() != "N/A":
                        skills_to_fetch_by_code.add(scode)
            if dn not in habilidades_por_disciplina:
                habilidades_por_disciplina[dn] = []

        skills_db_by_id: Dict[str, Skill] = {}
        if skills_to_fetch_by_id:
            try:
                skills_db_by_id = {str(s.id): s for s in Skill.query.filter(Skill.id.in_(list(skills_to_fetch_by_id))).all()}
            except Exception:
                skills_db_by_id = {}
        skills_db_by_code: Dict[str, Skill] = {}
        if skills_to_fetch_by_code:
            try:
                skills_db_by_code = {str(s.code): s for s in Skill.query.filter(Skill.code.in_(list(skills_to_fetch_by_code))).all()}
            except Exception:
                skills_db_by_code = {}

        def _resolve_skill(sid: str, code: str) -> Tuple[str, str]:
            # retorna (codigo, descricao)
            uid = _safe_uuid(sid) if sid else None
            if uid and uid in skills_db_by_id:
                s = skills_db_by_id[uid]
                return (str(s.code or "").strip() or uid, str(s.description or "").strip() or "")
            if code and code in skills_db_by_code:
                s = skills_db_by_code[code]
                return (str(s.code or "").strip() or code, str(s.description or "").strip() or "")
            if sid and sid in skills_db_by_code:
                s = skills_db_by_code[sid]
                return (str(s.code or "").strip() or sid, str(s.description or "").strip() or "")
            # fallback
            c = (code or sid or "").strip()
            return (c, "")

        # popular listas
        for disc in ((tabela_detalhada or {}).get("disciplinas") or []):
            dn = str(disc.get("nome") or disc.get("id") or "").strip() or "Outras"
            for q in (disc.get("questoes") or []):
                for sk in (q.get("skills") or []):
                    if not isinstance(sk, dict):
                        continue
                    codigo, descricao = _resolve_skill(str(sk.get("id") or "").strip(), str(sk.get("code") or "").strip())
                    if not codigo or codigo.upper() == "N/A":
                        continue
                    item = {"codigo": codigo, "descricao": descricao}
                    habilidades_foco_geral.append(item)
                    habilidades_por_disciplina.setdefault(dn, []).append(item)

        # dedupe preservando ordem
        def _dedupe(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
            seen = set()
            out = []
            for it in items:
                k = (it.get("codigo") or "") + "||" + (it.get("descricao") or "")
                if k in seen:
                    continue
                seen.add(k)
                out.append(it)
            return out

        habilidades_foco_geral = _dedupe(habilidades_foco_geral)
        for dn in list(habilidades_por_disciplina.keys()):
            habilidades_por_disciplina[dn] = _dedupe(habilidades_por_disciplina.get(dn) or [])

        gabarito_title = ""
        try:
            gab = AnswerSheetGabarito.query.get(str(gabarito_id)) if gabarito_id else None
            gabarito_title = (getattr(gab, "title", None) or "").strip() if gab else ""
        except Exception:
            gabarito_title = ""

        def _component_from_disciplina_name(name: str) -> str:
            n = (name or "").lower()
            return "MATEMÁTICA" if "matem" in n else "LÍNGUA PORTUGUESA"

        # Sempre pedir análise por disciplina (mesmo quando só houver 1 disciplina),
        # para o frontend ter explícito "qual análise é de qual disciplina".
        if not componentes:
            componentes = ["Outras"]
        entrada_por_disciplina = {}
        for dn in componentes:
            comp = _component_from_disciplina_name(dn)
            row = by_disc_row.get(dn) or {}
            entrada_por_disciplina[dn] = {
                "serie_ano_avaliado": serie_ano,
                "componente_curricular": comp,
                "niveis_proficiencia_alcancados": {
                    "media_proficiencia": row.get("media_proficiencia"),
                    "media_nota": row.get("media_nota"),
                    "distribuicao_classificacao": row.get("distribuicao_classificacao") or {},
                },
                "habilidades_foco": habilidades_por_disciplina.get(dn) or habilidades_foco_geral,
            }
        dados_entrada = entrada_por_disciplina
        formato_saida = (
            "IMPORTANTE: Responda APENAS com um JSON válido (objeto) e nada além do JSON. "
            "Retorne um JSON no formato: "
            "{ \"analises_por_disciplina\": { \"<disciplina>\": <relatorio_json> }, \"metadados_gerais\": {...} }."
        )

        prompt = (
            "Aja como um Especialista em Avaliação Educacional e Gestor Pedagógico Orientado a Dados.\n"
            "Sua tarefa é gerar um Relatório Escolar Analítico e Reflexivo com base nos resultados de uma avaliação aplicada a uma turma ou aluno específico.\n"
            "O objetivo é traduzir escalas de proficiência em intervenções pedagógicas claras, analisando as habilidades cobradas, o que cada nível significa e os efeitos práticos.\n\n"
            "[DADOS DE ENTRADA NECESSÁRIOS]\n"
            f"{dados_entrada}\n\n"
            "[REGRAS E DIRETRIZES ESTRITAS DE GERAÇÃO]\n"
            "1. Adaptação de Nomenclatura de Etapa: se Anos Iniciais (1º ao 4º), use matriz de final de ciclo dos Anos Iniciais; "
            "NUNCA mencione \"5º ano\". Se Anos Finais (6º ao 8º), use matriz de final de ciclo dos Anos Finais; NUNCA mencione \"9º ano\".\n"
            "2. Restrição de Vocabulário: sob nenhuma circunstância utilize a sigla \"SAEB\" ou faça referência ao \"Sistema de Avaliação da Educação Básica\". "
            "Use termos como \"avaliação aplicada\", \"instrumento avaliativo\", \"diagnóstico da rede\" ou \"a presente prova\".\n"
            "3. Princípio da Cumulatividade: deixe claro que a escala está organizada em níveis da menor para a maior proficiência e que cada nível acumula saberes dos níveis anteriores.\n"
            "4. Alerta para Níveis Críticos: para estudantes no Nível 0 (desempenho menor que 125), emitir alerta de \"atenção especial\".\n\n"
            "[ESTRUTURA OBRIGATÓRIA DO RELATÓRIO]\n"
            "I. Panorama Geral da Avaliação Aplicada\n"
            "II. Reflexão sobre os Níveis Alcançados e Habilidades (para cada nível identificado)\n"
            "III. Encaminhamentos e Cultura Digital (Opcional, se aplicável)\n\n"
            f"{formato_saida}\n"
            f"Metadados adicionais: titulo_avaliacao={gabarito_title or 'Cartão-resposta'}.\n"
        )

        r = _get_ai_redis_client()
        if not r:
            ai_service = AIAnalysisService()
            return jsonify(
                {
                    "analise_ia_status": "ready",
                    "analise_ia_cache_key": cache_key,
                    "analise_ia": ai_service.analyze_intervention_plan_json(prompt),
                }
            ), 200

        should_enqueue = _ai_cache_set_processing(cache_key, ttl_sec=ttl_sec)
        if should_enqueue:
            generate_ai_analysis_json_to_redis.delay(
                cache_key=cache_key,
                prompt=prompt,
                ttl_sec=ttl_sec,
            )

        return jsonify(
            {
                "analise_ia_status": "processing",
                "analise_ia_cache_key": cache_key,
            }
        ), 200

    except Exception as e:
        logging.error("Erro analise IA resultados-agregados: %s", e, exc_info=True)
        return jsonify({"error": "Erro ao gerar análise de IA", "details": str(e)}), 500


@bp.route("/mapa-habilidades/analise-ia", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def mapa_habilidades_cartao_analise_ia():
    """
    Retorna apenas o status/resultado da análise de IA (JSON) para o mapa de habilidades (cartão-resposta).
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        estado = request.args.get("estado")
        municipio = request.args.get("municipio")
        escola = request.args.get("escola")
        serie = request.args.get("serie")
        turma = request.args.get("turma")
        gabarito = request.args.get("gabarito")
        disciplina = request.args.get("disciplina") or "all"
        periodo_raw = request.args.get("periodo")

        if not _is_valid_filter(estado):
            return jsonify({"error": "Estado é obrigatório e não pode ser 'all'"}), 400
        if not _is_valid_filter(municipio):
            return jsonify({"error": "Município é obrigatório"}), 400
        if not _is_valid_filter(gabarito):
            return jsonify({"error": "Gabarito é obrigatório"}), 400

        ttl_sec = int(os.getenv("AI_ANALYSIS_CACHE_TTL_SEC", "3600"))
        prompt_version = str(os.getenv("AI_ANALYSIS_PROMPT_VERSION", "v1"))
        user_id = str(user.get("id") or "")
        cache_key = _ai_make_cache_key(
            "answer_sheets_mapa_habilidades",
            user_id=user_id,
            prompt_version=prompt_version,
            key_parts={
                "estado": estado,
                "municipio": municipio,
                "escola": escola,
                "serie": serie,
                "turma": turma,
                "gabarito": gabarito,
                "disciplina": disciplina,
                "periodo": (str(periodo_raw).strip() if periodo_raw and str(periodo_raw).strip() else None),
            },
        )

        cached = _ai_cache_get_status(cache_key)
        if cached:
            st = cached.get("status")
            if st == "ready":
                return jsonify(
                    {
                        "analise_ia_status": "ready",
                        "analise_ia_cache_key": cache_key,
                        "analise_ia": cached.get("result") or {},
                    }
                ), 200
            if st == "error":
                return jsonify(
                    {
                        "analise_ia_status": "error",
                        "analise_ia_cache_key": cache_key,
                        "error": cached.get("error") or "Falha ao gerar análise de IA",
                        "details": cached.get("details") or "",
                    }
                ), 200
            return jsonify(
                {"analise_ia_status": "processing", "analise_ia_cache_key": cache_key}
            ), 200

        # Cache não existe: calcular mapa 1x, montar prompt e disparar task
        periodo_bounds = None
        if periodo_raw and str(periodo_raw).strip():
            try:
                periodo_bounds = _parse_cartao_periodo_bounds(str(periodo_raw).strip())
            except ValueError:
                return jsonify({"error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-04)."}), 400

        municipio_str = str(municipio).strip()
        set_search_path(city_id_to_schema_name(municipio_str))

        gabarito_id = str(gabarito).strip()
        if not _gabarito_eh_somente_cartao_resposta(gabarito_id):
            return jsonify(
                {
                    "error": "Gabarito inválido",
                    "details": "Use apenas gabaritos de cartão-resposta. Avaliações online aparecem na outra aba.",
                }
            ), 400

        scope_info = _determinar_escopo_busca_cartao(
            estado, municipio, escola, serie, turma, gabarito, user
        )
        if not scope_info:
            return jsonify({"error": "Não foi possível determinar o escopo de busca"}), 400

        nivel_granularidade = _determinar_nivel_granularidade_cartao(
            estado, municipio, escola, serie, turma, gabarito
        )
        class_ids = _class_ids_alunos_previstos_cartao(
            gabarito_id, scope_info, nivel_granularidade, user
        )
        if not class_ids:
            # Sem dados: devolve pronto com warning
            return jsonify(
                {
                    "analise_ia_status": "ready",
                    "analise_ia_cache_key": cache_key,
                    "analise_ia": {
                        "document_title": "ESTRATÉGIAS DE INTERVENÇÃO",
                        "warning": "Nenhum aluno/resultado encontrado para o escopo informado.",
                    },
                }
            ), 200

        disc_filt = None if str(disciplina).strip().lower() == "all" else str(disciplina).strip()
        from app.services.skills_map_service import build_skills_map_answer_sheet

        raw = build_skills_map_answer_sheet(gabarito_id, [str(c) for c in class_ids], disc_filt)
        por_faixa = raw.get("por_faixa", {}) or {}
        habilidades_abaixo = por_faixa.get("abaixo_do_basico", []) or []
        habilidades_basico = por_faixa.get("basico", []) or []
        habilidades_criticas = list(habilidades_abaixo) + list(habilidades_basico)

        # Sempre pedir/retornar análise por disciplina (mesmo quando disciplina=all)
        # Agrupa habilidades críticas por disciplina_nome do próprio mapa.
        habilidades_por_disciplina: Dict[str, List[Dict[str, str]]] = {}
        for h in habilidades_criticas:
            dn = str(h.get("disciplina_nome") or "Outras").strip() or "Outras"
            codigo = str(h.get("codigo") or "").strip()
            desc = str(h.get("descricao") or "").strip()
            if not codigo and not desc:
                continue
            habilidades_por_disciplina.setdefault(dn, []).append(
                {"codigo": codigo or (h.get("skill_id") or ""), "descricao": desc}
            )

        # De-duplicar mantendo ordem por disciplina
        for dn in list(habilidades_por_disciplina.keys()):
            seen = set()
            out = []
            for it in habilidades_por_disciplina[dn]:
                k = (it.get("codigo") or "") + "||" + (it.get("descricao") or "")
                if k in seen:
                    continue
                seen.add(k)
                out.append(it)
            habilidades_por_disciplina[dn] = out

        gab = AnswerSheetGabarito.query.get(gabarito_id)
        avaliacao_referencia = (getattr(gab, "title", None) or "Cartão-resposta").strip() if gab else "Cartão-resposta"

        if serie and str(serie).strip():
            ano_serie = str(serie).strip()
        elif gab and getattr(gab, "grade_name", None):
            ano_serie = str(gab.grade_name).strip()
        else:
            ano_serie = ""

        dados_entrada = {}
        for dn, habs in habilidades_por_disciplina.items():
            dados_entrada[dn] = {
                "ano_serie": ano_serie,
                "disciplina": dn,
                "avaliacao_referencia": avaliacao_referencia,
                "habilidades_criticas": habs,
            }

        prompt = (
            "Atue como um Especialista em Avaliação Educacional e Recomposição de Aprendizagem, com profundo conhecimento nas matrizes de referência do SAEB, SPAECE e SAVEAL.\n\n"
            "Abaixo, fornecerei os dados de uma avaliação (Mensal ou Larga Escala) referentes a uma turma.\n\n"
            "Sua tarefa é gerar um plano de ação estritamente focado em alunos que se encontram nos níveis de proficiência \"ABAIXO DO BÁSICO\" e \"BÁSICO\". "
            "O plano deve ser realista, aplicável na rede pública ou privada, utilizando recursos acessíveis de sala de aula.\n\n"
            "Nomeie o documento final obrigatoriamente como: **ESTRATÉGIAS DE INTERVENÇÃO**.\n\n"
            "IMPORTANTE: Responda APENAS com JSON válido.\n"
            "Como há possivelmente mais de uma disciplina, devolva SEMPRE no formato:\n"
            "{ \"analises_por_disciplina\": { \"<disciplina>\": <estrategias_de_intervencao_json> } }\n\n"
            "DADOS PARA A ANÁLISE (por disciplina):\n"
            f"{dados_entrada}\n\n"
            "O JSON <estrategias_de_intervencao_json> deve conter obrigatoriamente os campos equivalentes a:\n"
            "1) foco_analitico\n"
            "2) matriz_acao_por_habilidade (lista)\n"
            "3) dinamica_sala_recomposicao\n"
        )

        r = _get_ai_redis_client()
        if not r:
            ai_service = AIAnalysisService()
            return jsonify(
                {
                    "analise_ia_status": "ready",
                    "analise_ia_cache_key": cache_key,
                    "analise_ia": ai_service.analyze_intervention_plan_json(prompt),
                }
            ), 200

        should_enqueue = _ai_cache_set_processing(cache_key, ttl_sec=ttl_sec)
        if should_enqueue:
            generate_ai_analysis_json_to_redis.delay(
                cache_key=cache_key,
                prompt=prompt,
                ttl_sec=ttl_sec,
            )

        return jsonify(
            {"analise_ia_status": "processing", "analise_ia_cache_key": cache_key}
        ), 200

    except Exception as e:
        logging.error("Erro analise IA mapa-habilidades (cartão): %s", e, exc_info=True)
        return jsonify({"error": "Erro ao gerar análise de IA", "details": str(e)}), 500


@bp.route("/mapa-habilidades", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def mapa_habilidades_cartao():
    """
    Mapa de habilidades para cartão-resposta (gabarito). Não chama IA; use /mapa-habilidades/analise-ia.
    Query: estado, municipio, gabarito (obrigatório), escola, serie, turma, disciplina (id do bloco ou all).
    Query opcional: periodo=YYYY-MM (eco no payload; não restringe resultados após gabarito selecionado).
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        estado = request.args.get("estado")
        municipio = request.args.get("municipio")
        escola = request.args.get("escola")
        serie = request.args.get("serie")
        turma = request.args.get("turma")
        gabarito = request.args.get("gabarito")
        disciplina = request.args.get("disciplina") or "all"
        periodo_raw = request.args.get("periodo")
        periodo_bounds = None
        if periodo_raw and str(periodo_raw).strip():
            try:
                periodo_bounds = _parse_cartao_periodo_bounds(str(periodo_raw).strip())
            except ValueError:
                return jsonify({"error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-04)."}), 400

        if not _is_valid_filter(estado):
            return jsonify({"error": "Estado é obrigatório e não pode ser 'all'"}), 400
        if not _is_valid_filter(municipio):
            return jsonify({"error": "Município é obrigatório"}), 400
        if not _is_valid_filter(gabarito):
            return jsonify({"error": "Gabarito é obrigatório para o mapa de habilidades"}), 400

        municipio_str = str(municipio).strip()
        set_search_path(city_id_to_schema_name(municipio_str))

        gabarito_id = str(gabarito).strip()
        if not _gabarito_eh_somente_cartao_resposta(gabarito_id):
            return jsonify(
                {
                    "error": "Gabarito inválido",
                    "details": "Use apenas gabaritos de cartão-resposta. Avaliações online aparecem na outra aba.",
                }
            ), 400

        scope_info = _determinar_escopo_busca_cartao(
            estado, municipio, escola, serie, turma, gabarito, user
        )
        if not scope_info:
            return jsonify({"error": "Não foi possível determinar o escopo de busca"}), 400

        nivel_granularidade = _determinar_nivel_granularidade_cartao(
            estado, municipio, escola, serie, turma, gabarito
        )

        class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)
        if not class_ids:
            return jsonify(
                {
                    "nivel_granularidade": nivel_granularidade,
                    "disciplinas_disponiveis": [],
                    "habilidades": [],
                    "por_faixa": {
                        "abaixo_do_basico": [],
                        "basico": [],
                        "adequado": [],
                        "avancado": [],
                    },
                    "filtros_aplicados": {
                        "estado": estado,
                        "municipio": municipio,
                        "escola": escola,
                        "serie": serie,
                        "turma": turma,
                        "gabarito": gabarito,
                        "disciplina": disciplina,
                        "periodo": str(periodo_raw).strip() if periodo_raw and str(periodo_raw).strip() else None,
                    },
                    "total_alunos_escopo_turma": 0,
                    "total_alunos_participantes": 0,
                    "total_alunos_escopo": 0,
                }
            ), 200

        disc_filt = None if str(disciplina).strip().lower() == "all" else str(disciplina).strip()

        from app.services.skills_map_service import build_skills_map_answer_sheet

        raw = build_skills_map_answer_sheet(gabarito_id, [str(c) for c in class_ids], disc_filt)
        students = raw.pop("_students_snapshot", []) or []
        raw.pop("_failed_by_skill", None)
        n_turma = int(raw.pop("_students_all_count", len(students)) or 0)
        n_part = len(students)

        return jsonify(
            {
                "nivel_granularidade": nivel_granularidade,
                "disciplinas_disponiveis": raw.get("disciplinas_disponiveis", []),
                "habilidades": raw.get("habilidades", []),
                "por_faixa": raw.get("por_faixa", {}),
                "filtros_aplicados": {
                    "estado": estado,
                    "municipio": municipio,
                    "escola": escola,
                    "serie": serie,
                    "turma": turma,
                    "gabarito": gabarito,
                    "disciplina": disciplina,
                    "periodo": str(periodo_raw).strip() if periodo_raw and str(periodo_raw).strip() else None,
                },
                "total_alunos_escopo_turma": n_turma,
                "total_alunos_participantes": n_part,
                "total_alunos_escopo": n_part,
            }
        ), 200
    except Exception as e:
        logging.error("Erro mapa habilidades (cartão): %s", e, exc_info=True)
        return jsonify({"error": "Erro ao obter mapa de habilidades", "details": str(e)}), 500


@bp.route("/niveis-proficiencia", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def niveis_proficiencia_cartao():
    """
    Relatório de Níveis de Proficiência (cartão-resposta).

    Classificação do aluno: AnswerSheetResult.classification / nivel_proficiencia_geral
    (fonte da verdade via EvaluationCalculator).
    Habilidades: faixas por % de acertos (mapa de habilidades).

    Query: estado, municipio, gabarito (obrigatórios), escola, serie, turma,
    periodo (YYYY-MM), turno, nivel, disciplina (opcional p/ habilidades).
    """
    try:
        from app.services.proficiency_levels_report_service import (
            build_report_payload,
            resolve_turno_map_from_students,
        )
        from app.services.skills_map_service import build_skills_map_answer_sheet

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        estado = request.args.get("estado")
        municipio = request.args.get("municipio")
        escola = request.args.get("escola")
        serie = request.args.get("serie")
        turma = request.args.get("turma")
        gabarito = request.args.get("gabarito")
        disciplina = request.args.get("disciplina") or "all"
        turno = request.args.get("turno")
        nivel = request.args.get("nivel")
        periodo_raw = request.args.get("periodo")
        if periodo_raw and str(periodo_raw).strip():
            try:
                _parse_cartao_periodo_bounds(str(periodo_raw).strip())
            except ValueError:
                return jsonify({"error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-04)."}), 400
        periodo_bounds_dados = _periodo_bounds_dados_cartao()

        if not _is_valid_filter(estado):
            return jsonify({"error": "Estado é obrigatório e não pode ser 'all'"}), 400
        if not _is_valid_filter(municipio):
            return jsonify({"error": "Município é obrigatório"}), 400
        if not _is_valid_filter(gabarito):
            return jsonify({"error": "Gabarito é obrigatório para o relatório de níveis"}), 400

        municipio_str = str(municipio).strip()
        set_search_path(city_id_to_schema_name(municipio_str))

        gabarito_id = str(gabarito).strip()
        if not _gabarito_eh_somente_cartao_resposta(gabarito_id):
            return jsonify(
                {
                    "error": "Gabarito inválido",
                    "details": "Use apenas gabaritos de cartão-resposta. Avaliações online aparecem na outra aba.",
                }
            ), 400

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        scope_info = _determinar_escopo_busca_cartao(
            estado, municipio, escola, serie, turma, gabarito, user, periodo_bounds_dados
        )
        scope_info = apply_area_type_to_scope(scope_info, area_type)
        if not scope_info:
            return jsonify({"error": "Não foi possível determinar o escopo de busca"}), 400

        nivel_granularidade = _determinar_nivel_granularidade_cartao(
            estado, municipio, escola, serie, turma, gabarito
        )

        tabela = _gerar_tabela_detalhada_cartao(
            scope_info, nivel_granularidade, gabarito_id, user, periodo_bounds_dados
        )
        alunos_raw = (((tabela or {}).get("geral") or {}).get("alunos") or [])

        class_ids = _class_ids_alunos_previstos_cartao(
            gabarito_id, scope_info, nivel_granularidade, user
        )
        results, _students = _load_cartao_roster_and_results(
            gabarito_id, class_ids, periodo_bounds_dados, somente_corrigidos=True
        )
        class_id_by_student = {}
        for r in results:
            sid = str(r.student_id)
            snap = getattr(r, "class_id_snapshot", None)
            if snap:
                class_id_by_student[sid] = snap
        turno_map = resolve_turno_map_from_students(
            [str(a.get("id")) for a in alunos_raw if a.get("id")],
            class_id_by_student=class_id_by_student,
        )

        disc_filt = None if str(disciplina).strip().lower() == "all" else str(disciplina).strip()
        skills_raw = build_skills_map_answer_sheet(
            gabarito_id, [str(c) for c in class_ids], disc_filt
        )
        habilidades = skills_raw.get("habilidades") or []

        gabarito_obj = AnswerSheetGabarito.query.get(gabarito_id)
        city = City.query.get(municipio_str)
        school_obj = None
        if escola and _is_valid_filter(escola):
            school_obj = School.query.get(escola)

        serie_label = None
        if serie and _is_valid_filter(serie):
            g = Grade.query.get(serie)
            serie_label = g.name if g else None

        total_itens = int(getattr(gabarito_obj, "num_questions", 0) or 0) if gabarito_obj else 0
        data_aplicacao = None
        if gabarito_obj and getattr(gabarito_obj, "created_at", None):
            ca = gabarito_obj.created_at
            data_aplicacao = ca.isoformat() if hasattr(ca, "isoformat") else str(ca)

        periodo_clean = str(periodo_raw).strip() if periodo_raw and str(periodo_raw).strip() else None
        payload = build_report_payload(
            fonte="cartao",
            meta={
                "titulo": (gabarito_obj.title if gabarito_obj else None) or "Cartão-resposta",
                "avaliacao_id": None,
                "gabarito_id": gabarito_id,
                "estado": (city.state if city else estado),
                "municipio": (city.name if city else None),
                "municipio_id": municipio_str,
                "escola": (school_obj.name if school_obj else None),
                "escola_id": str(escola) if escola and _is_valid_filter(escola) else None,
                "serie": serie_label,
                "periodo": periodo_clean,
                "data_aplicacao": data_aplicacao,
                "total_itens": total_itens,
                "rede": (
                    f"Secretaria Municipal de Educação de {city.name}"
                    if city and city.name
                    else None
                ),
            },
            filtros_aplicados={
                "estado": estado,
                "municipio": municipio,
                "escola": escola,
                "serie": serie,
                "turma": turma,
                "gabarito": gabarito,
                "periodo": periodo_clean,
                "turno": (
                    turno
                    if turno and str(turno).strip().lower() not in {"", "all", "todos"}
                    else None
                ),
                "nivel": (
                    nivel
                    if nivel and str(nivel).strip().lower() not in {"", "all", "todos"}
                    else None
                ),
                "disciplina": disciplina,
            },
            alunos_raw=alunos_raw,
            habilidades_raw=habilidades,
            turno_por_aluno_id=turno_map,
            turno_filtro=turno,
            nivel_filtro=nivel,
            serie_label=serie_label,
            nivel_granularidade=nivel_granularidade,
        )
        return jsonify(payload), 200
    except Exception as e:
        logging.error("Erro relatório níveis de proficiência (cartão): %s", e, exc_info=True)
        return jsonify(
            {"error": "Erro ao gerar relatório de níveis de proficiência", "details": str(e)}
        ), 500


@bp.route("/mapa-habilidades/erros", methods=["GET"])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def mapa_habilidades_cartao_erros():
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        skill_id = request.args.get("skill_id")
        if not skill_id or not str(skill_id).strip():
            return jsonify({"error": "skill_id é obrigatório"}), 400

        estado = request.args.get("estado")
        municipio = request.args.get("municipio")
        escola = request.args.get("escola")
        serie = request.args.get("serie")
        turma = request.args.get("turma")
        gabarito = request.args.get("gabarito")
        disciplina = request.args.get("disciplina") or "all"
        periodo_raw_erros = request.args.get("periodo")
        periodo_bounds_erros = None
        if periodo_raw_erros and str(periodo_raw_erros).strip():
            try:
                periodo_bounds_erros = _parse_cartao_periodo_bounds(str(periodo_raw_erros).strip())
            except ValueError:
                return jsonify({"error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-04)."}), 400

        if not _is_valid_filter(estado):
            return jsonify({"error": "Estado é obrigatório e não pode ser 'all'"}), 400
        if not _is_valid_filter(municipio):
            return jsonify({"error": "Município é obrigatório"}), 400
        if not _is_valid_filter(gabarito):
            return jsonify({"error": "Gabarito é obrigatório"}), 400

        municipio_str = str(municipio).strip()
        set_search_path(city_id_to_schema_name(municipio_str))

        gabarito_id = str(gabarito).strip()
        if not _gabarito_eh_somente_cartao_resposta(gabarito_id):
            return jsonify(
                {
                    "error": "Gabarito inválido",
                    "details": "Use apenas gabaritos de cartão-resposta. Avaliações online aparecem na outra aba.",
                }
            ), 400

        scope_info = _determinar_escopo_busca_cartao(
            estado, municipio, escola, serie, turma, gabarito, user
        )
        if not scope_info:
            return jsonify({"error": "Não foi possível determinar o escopo de busca"}), 400

        nivel_granularidade = _determinar_nivel_granularidade_cartao(
            estado, municipio, escola, serie, turma, gabarito
        )

        class_ids = _class_ids_alunos_previstos_cartao(gabarito_id, scope_info, nivel_granularidade, user)

        disc_filt = None if str(disciplina).strip().lower() == "all" else str(disciplina).strip()

        from app.services.skills_map_service import (
            answer_sheet_students_passed_vs_failed,
            build_skills_map_answer_sheet,
        )

        if not class_ids:
            return jsonify(
                {
                    "percentual_erros": 0.0,
                    "percentual_acertos": 0.0,
                    "total_alunos_escopo": 0,
                    "total_alunos_que_erraram": 0,
                    "total_alunos_que_acertaram": 0,
                    "alunos_que_erraram": [],
                    "alunos_que_acertaram": [],
                    "alunos": [],
                    "filtros_aplicados": {
                        "estado": estado,
                        "municipio": municipio,
                        "escola": escola,
                        "serie": serie,
                        "turma": turma,
                        "gabarito": gabarito,
                        "disciplina": disciplina,
                        "skill_id": str(skill_id).strip(),
                        "bloco_disciplina": str(
                            request.args.get("bloco_disciplina") or request.args.get("subject_id") or ""
                        ).strip()
                        or None,
                        "question_ref": str(request.args.get("question_ref") or "").strip() or None,
                        "periodo": (
                            str(periodo_raw_erros).strip()
                            if periodo_raw_erros and str(periodo_raw_erros).strip()
                            else None
                        ),
                    },
                }
            ), 200

        raw = build_skills_map_answer_sheet(gabarito_id, [str(c) for c in class_ids], disc_filt)
        students = raw.get("_students_snapshot") or []
        failed_by_skill = raw.get("_failed_by_skill") or {}

        school_ids = list(
            {s.class_.school_id for s in students if s.class_ and getattr(s.class_, "school_id", None)}
        )
        school_by_id = (
            {s.id: s for s in School.query.filter(School.id.in_(school_ids)).all()}
            if school_ids
            else {}
        )

        bloco_disciplina = request.args.get("bloco_disciplina") or request.args.get("subject_id")
        question_ref = request.args.get("question_ref")

        alunos_err, alunos_ok, n_err, n_ok, n_tot = answer_sheet_students_passed_vs_failed(
            students,
            str(skill_id).strip(),
            failed_by_skill,
            school_by_id,
            bloco_disciplina=str(bloco_disciplina).strip() if bloco_disciplina else None,
            question_ref=str(question_ref).strip() if question_ref else None,
        )
        pct_err = round_to_two_decimals((n_err / n_tot * 100.0) if n_tot else 0.0)
        pct_ok = round_to_two_decimals((n_ok / n_tot * 100.0) if n_tot else 0.0)

        return jsonify(
            {
                "percentual_erros": pct_err,
                "percentual_acertos": pct_ok,
                "total_alunos_escopo": n_tot,
                "total_alunos_que_erraram": n_err,
                "total_alunos_que_acertaram": n_ok,
                "alunos_que_erraram": alunos_err,
                "alunos_que_acertaram": alunos_ok,
                "alunos": alunos_err,
                "filtros_aplicados": {
                    "estado": estado,
                    "municipio": municipio,
                    "escola": escola,
                    "serie": serie,
                    "turma": turma,
                    "gabarito": gabarito,
                    "disciplina": disciplina,
                    "skill_id": str(skill_id).strip(),
                    "bloco_disciplina": str(bloco_disciplina).strip() if bloco_disciplina else None,
                    "question_ref": str(question_ref).strip() if question_ref else None,
                    "periodo": (
                        str(periodo_raw_erros).strip()
                        if periodo_raw_erros and str(periodo_raw_erros).strip()
                        else None
                    ),
                },
            }
        ), 200
    except Exception as e:
        logging.error("Erro mapa habilidades erros (cartão): %s", e, exc_info=True)
        return jsonify({"error": "Erro ao obter alunos que erraram", "details": str(e)}), 500


# ============================================================================
# NOVOS ENDPOINTS HIERÁRQUICOS (Escolas → Séries → Turmas)
# ============================================================================

@bp.route('/generate-hierarchical', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def generate_hierarchical_answer_sheets():
    """
    ✅ ENDPOINT DESCONTINUADO
    
    Use POST /answer-sheets/generate com os parâmetros inteligentes:
    - class_id: para gerar para 1 turma
    - grade_id: para gerar para uma série inteira
    - school_id: para gerar para uma escola inteira
    
    A rota /generate agora detecta automaticamente o escopo!
    """
    return jsonify({
        "error": "Endpoint descontinuado",
        "message": "Use POST /answer-sheets/generate com class_id, grade_id ou school_id",
        "example": {
            "school_id": "uuid-escola",
            "num_questions": 48,
            "correct_answers": {"1": "A", "2": "B"},
            "test_data": {"title": "Avaliação"}
        }
    }), 410


@bp.route('/gabaritos/<string:gabarito_id>/generation-jobs', methods=['GET'])
@jwt_required()
@requires_city_context
def list_generation_jobs_for_gabarito(gabarito_id):
    """
    Lista todos os jobs de geração associados a um cartão resposta (gabarito), em qualquer status
    (processing, completed, failed, etc.), para o front retomar o polling ou saber que pode gerar de novo.

    GET /answer-sheets/gabaritos/<gabarito_id>/generation-jobs
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        if not gabarito:
            return jsonify({"error": "Gabarito não encontrado"}), 404

        if not _user_can_read_gabarito(user, gabarito):
            return jsonify({"error": "Você não tem permissão para acessar este gabarito"}), 403

        current_user_id = str(user.get('id'))
        rows = (
            AnswerSheetGenerationJob.query.filter_by(
                gabarito_id=gabarito_id,
                user_id=current_user_id,
            )
            .order_by(AnswerSheetGenerationJob.created_at.desc())
            .all()
        )

        jobs = []
        for row in rows:
            jid = row.job_id
            jobs.append(
                {
                    "job_id": jid,
                    "gabarito_id": row.gabarito_id,
                    "status": row.status,
                    "scope_type": row.scope_type,
                    "total": row.total,
                    "completed": row.completed,
                    "successful": row.successful,
                    "failed": row.failed,
                    "progress_current": row.progress_current,
                    "progress_percentage": row.progress_percentage,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "completed_at": row.completed_at.isoformat() if row.completed_at else None,
                    "total_students_generated": row.total_students_generated,
                    "classes_generated": row.classes_generated,
                    "polling_url": f"/answer-sheets/jobs/{jid}/status",
                }
            )

        return (
            jsonify(
                {
                    "gabarito_id": gabarito_id,
                    "last_generation_job_id": gabarito.last_generation_job_id,
                    "jobs": jobs,
                }
            ),
            200,
        )
    except Exception as e:
        logging.error(
            "Erro ao listar jobs de geração do gabarito %s: %s",
            gabarito_id,
            str(e),
            exc_info=True,
        )
        return jsonify({"error": "Erro ao listar jobs de geração"}), 500


@bp.route('/jobs/<job_id>/status', methods=['GET'])
@jwt_required()
def get_job_status(job_id):
    """
    Retorna status REAL da geração com contagem de alunos/turmas REALMENTE gerados
    
    GET /answer-sheets/jobs/uuid/status
    
    ✅ VALIDA NÚMEROS REAIS:
    - Consulta cada AsyncResult para status e resultado
    - Calcula alunos/turmas GERADOS com sucesso (não promessas iniciais)
    - Lista erros específicos de cada turma
    - Marca job "completed" quando todos os tasks finalizarem
    
    Response:
    {
        "job_id": "uuid",
        "gabarito_id": "uuid",
        "status": "processing|completed|failed",
        "progress": {
            "current": 5,
            "total": 10,
            "percentage": 50
        },
        "result": {
            "classes_generated": 4,
            "total_students": 95,
            "successful_classes": 4,
            "failed_classes": 1,
            "scope_type": "grade",
            "minio_url": "https://..."
        },
        "errors": [
            {"class_name": "A", "error": "Turma não tem alunos registrados"}
        ]
    }
    """
    try:
        from celery.result import AsyncResult
        from app.services.celery_tasks.answer_sheet_tasks import generate_answer_sheets_async

        current_user_id = get_jwt_identity()
        job_from_db = get_answer_sheet_job(job_id)
        job_redis = get_job(job_id)
        # DB não guarda items (to_dict devolve items={}); Celery grava progresso detalhado no Redis — mesclar.
        if job_from_db:
            job = dict(job_from_db)
            if job_redis:
                if 'items' in job_redis and job_redis['items'] is not None:
                    job['items'] = job_redis['items']
                for k in ('phase', 'stage_message', 'completed', 'successful', 'failed', 'results', 'warnings'):
                    if k in job_redis and job_redis[k] is not None:
                        job[k] = job_redis[k]
        else:
            job = job_redis
        
        if not job:
            return jsonify({"error": "Job não encontrado"}), 404

        # Validar que o job pertence ao usuário
        if job.get('user_id') != str(current_user_id):
            return jsonify({"error": "Acesso negado"}), 403

        # ✅ CONSULTAR STATUS DA TASK BATCH (UMA ÚNICA TASK)
        task_ids = job.get('task_ids', [])
        gabarito_id = job.get('gabarito_id')
        completed = 0
        successful = 0
        failed = 0
        classes_generated = 0
        total_students_generated = 0
        errors = []
        message = 'Processando...'
        stored_status = str(job.get('status') or '').lower()
        is_local_task = bool(
            task_ids
            and (
                str(task_ids[0]).startswith('local-')
                or str(task_ids[0]).startswith('pending-')
            )
        )

        # Thread local / job já finalizado no store: não depende de AsyncResult
        if stored_status in ('completed', 'failed') or is_local_task:
            message = (
                job.get('stage_message')
                or ('Cartões gerados com sucesso' if stored_status == 'completed' else 'Processando...')
            )
            if stored_status == 'completed':
                completed = 1
                successful = 1
                classes_generated = int(
                    job.get('classes_generated')
                    or job.get('progress_current')
                    or 0
                )
                total_students_generated = int(job.get('total_students_generated') or 0)
            elif stored_status == 'failed':
                completed = 1
                failed = 1
                err_msg = job.get('error') or job.get('stage_message') or 'Erro ao gerar cartões'
                message = err_msg
                errors.append({'class_name': 'Batch', 'error': err_msg})
            elif is_local_task:
                message = job.get('stage_message') or 'Gerando cartões em background...'

        elif task_ids:
            # Agora temos apenas 1 task batch (Celery)
            task_id = task_ids[0]
            try:
                from app.services.celery_tasks.answer_sheet_tasks import generate_answer_sheets_batch_async
                task_result = AsyncResult(task_id, app=generate_answer_sheets_batch_async.app)
                
                # Determinar mensagem baseada no estado da task
                if task_result.state == 'PENDING':
                    message = 'Aguardando worker Celery...'
                elif task_result.state == 'STARTED':
                    message = 'Gerando cartões resposta PDF (isso pode levar alguns minutos)...'
                elif task_result.state == 'SUCCESS':
                    result_data_task = task_result.result
                    message = result_data_task.get('message', 'Cartões gerados com sucesso') if result_data_task else 'Cartões gerados com sucesso'
                elif task_result.state == 'FAILURE':
                    message = 'Erro ao gerar cartões'
                elif task_result.state == 'RETRY':
                    message = 'Tentando novamente após erro temporário...'
                else:
                    message = f'Estado: {task_result.state}'
                
                if task_result.state == 'SUCCESS':
                    completed = 1
                    result = task_result.result
                    
                    if result and result.get('success'):
                        # Task batch retorna informações consolidadas
                        successful = 1
                        classes_generated = result.get('total_classes', 0)
                        total_students_generated = result.get('total_students', 0)
                        
                        # Extrair turmas puladas para erros
                        skipped = result.get('skipped_classes', [])
                        for skipped_class in skipped:
                            errors.append({
                                'class_name': skipped_class.get('class_name', 'Unknown'),
                                'error': 'Turma sem alunos registrados'
                            })
                        
                        logging.info(f"✅ Task batch {task_id}: {classes_generated} turma(s), "
                                    f"{total_students_generated} aluno(s) gerados")
                    else:
                        # Task retornou sucesso na execução, mas falhou na geração
                        failed = 1
                        error_msg = result.get('error') if result else 'Erro desconhecido'
                        message = error_msg or message
                        errors.append({
                            'class_name': 'Batch',
                            'error': error_msg
                        })
                        # Turmas vazias também vêm em skipped_classes no retorno de falha
                        skipped = (result or {}).get('skipped_classes', []) or []
                        for skipped_class in skipped:
                            errors.append({
                                'class_name': skipped_class.get('class_name', 'Unknown'),
                                'error': 'Turma sem alunos registrados'
                            })
                        logging.warning(f"❌ Task batch {task_id}: {error_msg}")
                            
                elif task_result.state == 'FAILURE':
                    completed = 1
                    failed = 1
                    error_msg = str(task_result.info) if task_result.info else 'Erro desconhecido'
                    errors.append({
                        'class_name': 'Batch',
                        'error': error_msg
                    })
                    logging.error(f"❌ Task batch {task_id} FAILURE: {error_msg}")
                    
                elif task_result.state in ['PENDING', 'STARTED', 'RETRY']:
                    # Task ainda processando — progresso progressivo vem do job
                    pass
                    
            except Exception as e:
                logging.debug(f"Erro ao consultar task batch {task_id}: {str(e)}")

        # ✅ DETERMINAR STATUS DO JOB
        job_status = "processing"
        if stored_status in ('completed', 'failed'):
            job_status = stored_status
        elif completed == len(task_ids) and task_ids:
            if failed > 0 and successful == 0:
                job_status = "failed"
            else:
                job_status = "completed"
        
        # ✅ BUSCAR INFORMAÇÕES DO GABARITO
        gabarito = None
        if gabarito_id:
            gabarito = AnswerSheetGabarito.query.get(gabarito_id)
        
        # ✅ PREPARAR PROGRESSO: progressivo durante execução, 100% ao concluir
        # job.get('total') = número de TURMAS (não alunos!)
        total_classes = job.get('total', 1)
        if job_status == "processing" and total_classes > 0:
            progress_current = job.get('progress_current', 0)
            progress_pct = job.get('progress_percentage', 0)
            progress = {
                'current': progress_current,
                'total': total_classes,
                'percentage': min(100, progress_pct),
                'message': f'Processando turma {progress_current}/{total_classes}'
            }
        else:
            progress = {
                'current': total_classes if job_status in ("completed", "failed") else 0,
                'total': total_classes,
                'percentage': 100 if job_status in ("completed", "failed") else 0,
                'message': (
                    'Concluído' if job_status == "completed"
                    else (message if job_status == "failed" else 'Aguardando...')
                )
            }
        
        # ✅ INFORMAÇÕES DETALHADAS POR TURMA (igual provas físicas)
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

        api_download = None
        if gabarito and getattr(gabarito, "minio_object_name", None):
            api_download = (
                request.url_root.rstrip("/")
                + url_for(
                    "answer_sheets.download_gabarito",
                    gabarito_id=str(gabarito.id),
                )
            )

        result_data = {
            'classes_generated': classes_generated,
            'total_students': total_students_generated,
            'successful_classes': successful,
            'failed_classes': failed,
            'scope_type': job.get('scope_type', 'unknown'),
            'minio_url': gabarito.minio_url if gabarito else None,
            'download_url': api_download,
            'can_download': bool(gabarito and gabarito.minio_object_name),
            'zip_generated_at': gabarito.zip_generated_at.isoformat() if (gabarito and gabarito.zip_generated_at) else None
        }
        
        response = {
            'job_id': job_id,
            'gabarito_id': gabarito_id,
            'task_id': task_ids[0] if task_ids else None,
            'status': job_status,
            'message': message,
            'progress': progress,
            'result': result_data,
            'summary': {
                'total_classes': len(classes_list) if classes_list else total_classes,
                'completed_classes': sum(1 for c in classes_list if c['status'] in ('completed', 'completed_with_errors')),
                'successful_classes': sum(1 for c in classes_list if c['failed'] == 0 and c['completed'] == c['total_students']),
                'failed_classes': sum(1 for c in classes_list if c['failed'] > 0),
                'total_students': total_students_generated if job_status == 'completed' else sum(c['total_students'] for c in classes_list),
                'completed_students': sum(c['completed'] for c in classes_list),
                'successful_students': sum(c['successful'] for c in classes_list),
                'failed_students': sum(c['failed'] for c in classes_list),
                'zip_minio_url': gabarito.minio_url if gabarito else None,
                'can_download': bool(gabarito and gabarito.minio_object_name),
            },
            'classes': classes_list,
            'errors': errors_list if errors_list else errors
        }
        
        # Mensagem e fase atuais
        if job.get('stage_message'):
            response['message'] = job['stage_message']
        response['phase'] = job.get('phase')
        
        # ✅ ATUALIZAR JOB NO STORE
        updates = {
            'completed': completed,
            'successful': successful,
            'failed': failed,
            'status': job_status,
            'total_students_generated': total_students_generated,
            'classes_generated': classes_generated
        }
        
        if job_status in ("completed", "failed") and "completed_at" not in job:
            from datetime import datetime
            updates['completed_at'] = datetime.utcnow().isoformat()
        
        if job_from_db is not None:
            update_answer_sheet_job(job_id, updates)
        else:
            from app.services.progress_store import update_job
            update_job(job_id, updates)
        
        logging.info(f"📊 Job {job_id}: {completed}/{len(task_ids)} tasks, "
                    f"{classes_generated} turmas, {total_students_generated} alunos")
        
        return jsonify(response), 200

    except Exception as e:
        logging.error(f"Erro ao buscar status: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao buscar status"}), 500


@bp.route('/recalculate-jobs/<job_id>/status', methods=['GET'])
@jwt_required()
def get_recalculate_job_status(job_id: str):
    """
    Status de recálculo após edição do gabarito.
    Usa progress_store (memória/Redis) e, se necessário, espelho em
    public.answer_sheet_generation_jobs (scope_type=recalculate_gabarito)
    para outro worker ou quando Redis não guarda o job.
    """
    try:
        from app.services.answer_sheet_job_store import get_answer_sheet_job

        current_user_id = get_jwt_identity()
        job = get_job(job_id)
        if not job:
            job_db = get_answer_sheet_job(job_id)
            if job_db and job_db.get("scope_type") == "recalculate_gabarito":
                job = dict(job_db)
        if not job:
            return jsonify({"error": "Job não encontrado"}), 404

        uid_job = str(job.get("user_id") or "")
        uid_req = str(current_user_id) if current_user_id is not None else ""
        if uid_job != uid_req:
            return jsonify({"error": "Acesso negado"}), 403

        total = int(job.get("total") or 0)
        completed = int(job.get("completed") or 0)
        pct = int(round((completed / total * 100))) if total > 0 else 0
        st = job.get("status") or "processing"
        msg = job.get("stage_message") or (
            "Concluído" if st == "completed" else "Processando..."
        )
        phase = job.get("phase")
        if phase is None and st == "completed":
            phase = "done"

        return (
            jsonify(
                {
                    "job_id": job_id,
                    "gabarito_id": job.get("gabarito_id"),
                    "task_id": (job.get("task_ids") or [None])[0],
                    "status": st,
                    "message": msg,
                    "phase": phase,
                    "progress": {
                        "current": completed,
                        "total": total,
                        "percentage": min(100, pct),
                    },
                    "items": job.get("items") or {},
                    "summary": {
                        "total_items": total,
                        "completed_items": completed,
                        "successful_items": int(job.get("successful") or 0),
                        "failed_items": int(job.get("failed") or 0),
                    },
                    "error": job.get("error"),
                }
            ),
            200,
        )
    except Exception as e:
        logging.error(
            "Erro ao buscar status do recálculo %s: %s", job_id, e, exc_info=True
        )
        return jsonify({"error": "Erro ao buscar status do recálculo"}), 500


@bp.route('/jobs/<job_id>/download', methods=['GET'])
@jwt_required()
def download_job_zip(job_id):
    """
    Faz download de todos os PDFs gerados em um job como ZIP
    
    GET /answer-sheets/jobs/uuid/download
    
    Response:
    - application/zip com todos os PDFs do job
    """
    try:
        current_user_id = get_jwt_identity()
        job = get_answer_sheet_job(job_id) or get_job(job_id)
        
        if not job:
            return jsonify({"error": "Job não encontrado"}), 404

        # Validar que o job pertence ao usuário
        if job.get('user_id') != str(current_user_id):
            return jsonify({"error": "Acesso negado"}), 403

        # Status deve ser "completed"
        if job.get('status') != 'completed':
            return jsonify({
                "error": "Job ainda não foi concluído",
                "status": job.get('status')
            }), 400

        from app.services.storage.minio_service import MinIOService
        import shutil
        
        minio = MinIOService()
        
        # Criar diretório temporário para os PDFs
        temp_dir = tempfile.mkdtemp(prefix='job_download_')
        
        try:
            # Buscar todas as tasks do job
            tasks = job.get('tasks', [])
            
            if not tasks:
                return jsonify({"error": "Nenhuma tarefa encontrada para este job"}), 400
            
            # Baixar cada PDF do MinIO
            pdf_count = 0
            for i, task in enumerate(tasks):
                if task.get('status') != 'completed':
                    continue
                
                result = task.get('result', {})
                minio_url = result.get('minio_url')
                
                if not minio_url:
                    logging.warning(f"[DOWNLOAD] Task {i} não tem URL do MinIO")
                    continue
                
                # Extrair object_name da URL
                # Formato: https://files.afirmeplay.com.br/answer-sheets/job_id/filename.pdf
                # object_name esperado: answer-sheets/job_id/filename.pdf
                try:
                    from urllib.parse import urlparse
                    from app.services.storage.minio_service import MinIOService
                    
                    parsed = urlparse(minio_url)
                    
                    # path = /answer-sheets/job_id/filename.pdf
                    # object_name = answer-sheets/job_id/filename.pdf
                    object_name = parsed.path.lstrip('/')
                    
                    # Extrair nome do arquivo para usar como nome local
                    filename = object_name.split('/')[-1]
                    file_path = os.path.join(temp_dir, filename)
                    
                    logging.info(f"[DOWNLOAD] Baixando {filename} do MinIO ({object_name})...")
                    
                    # Baixar arquivo do MinIO
                    pdf_data = minio.download_file(
                        bucket_name=MinIOService.BUCKETS['ANSWER_SHEETS'],
                        object_name=object_name
                    )
                    
                    with open(file_path, 'wb') as f:
                        f.write(pdf_data)
                    
                    pdf_count += 1
                    logging.info(f"[DOWNLOAD] ✅ Baixado: {filename}")
                    
                except Exception as e:
                    logging.error(f"[DOWNLOAD] Erro ao baixar {object_name}: {str(e)}")
                    continue
            
            if pdf_count == 0:
                shutil.rmtree(temp_dir)
                return jsonify({
                    "error": "Nenhum PDF foi encontrado para download"
                }), 400
            
            # Criar ZIP com os PDFs
            zip_filename = f"cartoes-resposta-{job_id}.zip"
            zip_path = os.path.join(tempfile.gettempdir(), zip_filename)
            
            logging.info(f"[DOWNLOAD] Criando ZIP com {pdf_count} PDFs...")
            
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for filename in os.listdir(temp_dir):
                    file_path = os.path.join(temp_dir, filename)
                    if os.path.isfile(file_path):
                        zipf.write(file_path, arcname=filename)
            
            logging.info(f"[DOWNLOAD] ✅ ZIP criado: {zip_path}")
            
            # Enviar arquivo para download
            return send_file(
                zip_path,
                as_attachment=True,
                download_name=zip_filename,
                mimetype='application/zip'
            )
            
        finally:
            # Limpar diretório temporário
            try:
                shutil.rmtree(temp_dir)
                if os.path.exists(zip_path):
                    os.remove(zip_path)
            except Exception as e:
                logging.warning(f"[DOWNLOAD] Erro ao limpar arquivos temporários: {str(e)}")

    except Exception as e:
        logging.error(f"Erro ao fazer download do job: {str(e)}", exc_info=True)
        return jsonify({"error": f"Erro ao fazer download: {str(e)}"}), 500


# ==================== FUNÇÕES AUXILIARES PARA FILTROS CASCATA ====================

def _obter_estados_disponiveis(user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna estados disponíveis baseado nas permissões do usuário.
    Para CARTÃO RESPOSTA (sem dependência de avaliação).
    """
    if permissao['scope'] == 'all':
        # Admin vê todos os estados
        estados = db.session.query(City.state).distinct().filter(City.state.isnot(None)).all()
    else:
        # Outros usuários veem apenas estados das suas cidades
        estados = db.session.query(City.state).distinct().filter(
            City.state.isnot(None),
            City.id == user.get('city_id')
        ).all()
    
    return [{"id": estado[0], "nome": estado[0]} for estado in estados]


def _obter_municipios_por_estado(estado: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna municípios de um estado específico baseado nas permissões do usuário.
    Para CARTÃO RESPOSTA (sem dependência de avaliação).
    """
    if permissao['scope'] == 'all':
        # Admin vê todos os municípios do estado
        municipios = City.query.filter(City.state.ilike(f"%{estado}%")).all()
    else:
        # Outros usuários veem apenas seu município
        municipios = City.query.filter(
            City.state.ilike(f"%{estado}%"),
            City.id == user.get('city_id')
        ).all()
    
    return [{"id": str(m.id), "nome": m.name} for m in municipios]


def _obter_escolas_por_municipio(municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna escolas de um município específico baseado nas permissões do usuário.
    Para CARTÃO RESPOSTA (sem dependência de avaliação).
    """
    city = City.query.get(municipio_id)
    if not city:
        return []
    
    # Verificar se o usuário tem acesso ao município
    if permissao['scope'] != 'all' and user.get('city_id') != city.id:
        return []
    
    # Aplicar filtros baseados no papel do usuário
    query_escolas = School.query.with_entities(School.id, School.name)\
                           .filter(School.city_id == city.id)
    
    if permissao['scope'] == 'escola':
        if user.get('role') in ['diretor', 'coordenador']:
            # Diretor e Coordenador veem apenas sua escola
            from app.models.manager import Manager
            manager = Manager.query.filter_by(user_id=user['id']).first()
            if manager and manager.school_id:
                query_escolas = query_escolas.filter(School.id == manager.school_id)
            else:
                return []
        elif user.get('role') == 'professor':
            # Professor: ver apenas escolas onde possui TURMA vinculada (TeacherClass → Class → School)
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass

            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if not teacher:
                return []

            teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
            teacher_class_ids = [tc.class_id for tc in teacher_classes]
            if not teacher_class_ids:
                return []

            # Buscar escolas distintas das turmas do professor neste município
            school_ids = [
                s[0] for s in Class.query.with_entities(Class.school_id).distinct().filter(
                    Class.id.in_(teacher_class_ids),
                    Class.school_id.isnot(None),
                ).all()
            ]
            if not school_ids:
                return []

            query_escolas = query_escolas.filter(School.id.in_(school_ids))
    
    escolas = query_escolas.distinct().all()
    return [{"id": str(e[0]), "nome": e[1]} for e in escolas]


def _obter_series_por_escola(escola_id: str, municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna séries (grades) de uma escola específica.
    Para CARTÃO RESPOSTA (sem dependência de avaliação).
    """
    city = City.query.get(municipio_id)
    school = School.query.get(escola_id)
    
    if not city or not school:
        return []
    
    # Verificar se o usuário tem acesso
    if permissao['scope'] != 'all' and user.get('city_id') != city.id:
        return []
    
    if permissao['scope'] == 'escola':
        if user.get('role') in ['diretor', 'coordenador']:
            from app.models.manager import Manager
            manager = Manager.query.filter_by(user_id=user['id']).first()
            if not manager or manager.school_id != school.id:
                return []
        elif user.get('role') == 'professor':
            # Professor: retornar apenas séries onde possui TURMA vinculada nesta escola
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass

            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if not teacher:
                return []

            teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
            teacher_class_ids = [tc.class_id for tc in teacher_classes]
            if not teacher_class_ids:
                return []

    # Buscar séries da escola (séries Suporte N do modelo antigo ficam de fora)
    query_series = db.session.query(Grade.id, Grade.name)\
                             .join(Class, Grade.id == Class.grade_id)\
                             .filter(Class.school_id == school.id)\
                             .filter(Grade.education_stage_id != uuid.UUID(ADAP_EDUCATION_STAGE_ID))\
                             .distinct()\
                             .order_by(Grade.name)

    # Se professor, filtrar apenas séries derivadas das turmas vinculadas
    if permissao['scope'] == 'escola' and user.get('role') == 'professor':
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass

        teacher = Teacher.query.filter_by(user_id=user['id']).first()
        if not teacher:
            return []

        teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
        teacher_class_ids = [tc.class_id for tc in teacher_classes]
        if teacher_class_ids:
            query_series = query_series.filter(Class.id.in_(teacher_class_ids))
        else:
            return []

    series = query_series.all()
    return [
        {"id": str(s[0]), "nome": s[1]}
        for s in series
        if support_level_from_exact_grade_name(s[1]) is None
    ]


def _obter_turmas_por_serie(escola_id: str, serie_id: str, municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Retorna turmas de uma série específica em uma escola.
    Para CARTÃO RESPOSTA (sem dependência de avaliação).
    Série Suporte N (modelo antigo) não lista turmas: o ADAP sai das subturmas.
    """
    city = City.query.get(municipio_id)
    school = School.query.get(escola_id)
    grade = Grade.query.get(serie_id)
    
    if not city or not school or not grade:
        return []
    if is_adap_education_stage(grade.education_stage_id) or support_level_from_exact_grade_name(grade.name) is not None:
        return []
    
    # Verificar permissões
    if permissao['scope'] != 'all' and user.get('city_id') != city.id:
        return []
    
    if permissao['scope'] == 'escola':
        if user.get('role') in ['diretor', 'coordenador']:
            from app.models.manager import Manager
            manager = Manager.query.filter_by(user_id=user['id']).first()
            if not manager or manager.school_id != school.id:
                return []
        elif user.get('role') == 'professor':
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass
            
            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if not teacher:
                return []
    
    # Buscar turmas
    query_turmas = Class.query.with_entities(Class.id, Class.name, Class.shift)\
                              .filter(
                                  Class.school_id == school.id,
                                  Class.grade_id == grade.id
                              )
    
    # Se professor, filtrar apenas turmas onde está vinculado
    if permissao['scope'] == 'escola' and user.get('role') == 'professor':
        from app.models.teacher import Teacher
        from app.models.teacherClass import TeacherClass
        
        teacher = Teacher.query.filter_by(user_id=user['id']).first()
        teacher_classes = TeacherClass.query.filter_by(teacher_id=teacher.id).all()
        teacher_class_ids = [tc.class_id for tc in teacher_classes]
        
        if teacher_class_ids:
            query_turmas = query_turmas.filter(Class.id.in_(teacher_class_ids))
        else:
            return []
    
    turmas = query_turmas.order_by(Class.name).all()
    return [class_filter_option(t[0], t[1], t[2] if len(t) > 2 else None) for t in turmas]


def _publico_gabarito_payload(gabarito_id) -> Dict[str, Any]:
    """{publico: regular|adap|misto, adap_niveis: [...], subturma_ids: [...]} das gerações."""
    from app.services.cartao_resposta.answer_sheet_audience import gabarito_audience_cached

    if not gabarito_id:
        return {"publico": "regular", "adap_niveis": [], "subturma_ids": []}
    return gabarito_audience_cached(str(gabarito_id)).to_dict()


def _split_multi_param(values: List[str]) -> List[str]:
    """Aceita ?serie=a&serie=b e ?serie=a,b."""
    out: List[str] = []
    for raw in values or []:
        for item in str(raw or '').split(','):
            item = item.strip()
            if item and item not in out:
                out.append(item)
    return out


def _turmas_varias_series(escola_id: str, serie_ids: List[str], municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """Turmas regulares de várias séries da escola, com a série em cada linha."""
    out: List[Dict[str, Any]] = []
    for serie_id in serie_ids:
        grade = Grade.query.get(serie_id)
        for turma in _obter_turmas_por_serie(escola_id, serie_id, municipio_id, user, permissao):
            item = dict(turma)
            item['serie_id'] = str(serie_id)
            item['serie_nome'] = grade.name if grade else ''
            out.append(item)
    return out


def _escopo_adap_escola(escola_id: str, municipio_id: str, user: dict, permissao: dict):
    """
    Mesmas regras de acesso das séries/turmas regulares do cartão.
    Devolve (permitido, turmas do professor ou None).
    """
    city = City.query.get(municipio_id)
    school = School.query.get(escola_id)
    if not city or not school or str(school.city_id) != str(city.id):
        return False, None
    if permissao['scope'] != 'all' and user.get('city_id') != city.id:
        return False, None
    if permissao['scope'] == 'escola':
        if user.get('role') in ['diretor', 'coordenador']:
            from app.models.manager import Manager
            manager = Manager.query.filter_by(user_id=user['id']).first()
            if not manager or manager.school_id != school.id:
                return False, None
        elif user.get('role') == 'professor':
            from app.models.teacher import Teacher
            from app.models.teacherClass import TeacherClass
            teacher = Teacher.query.filter_by(user_id=user['id']).first()
            if not teacher:
                return False, None
            teacher_class_ids = [tc.class_id for tc in TeacherClass.query.filter_by(teacher_id=teacher.id).all()]
            if not teacher_class_ids:
                return False, None
            return True, teacher_class_ids
    return True, None


def _adap_series_by_level() -> Dict[int, Any]:
    """Séries Suporte 1/2/3 da etapa Educação Especial, por nível."""
    out: Dict[int, Any] = {}
    for grade in Grade.query.filter(Grade.education_stage_id == uuid.UUID(ADAP_EDUCATION_STAGE_ID)).all():
        level = support_level_from_exact_grade_name(grade.name)
        if level is not None and level not in out:
            out[level] = grade
    return out


def _split_adap_series(serie_ids: List[str]):
    """Separa os ids recebidos em níveis ADAP (séries Suporte N) e séries regulares."""
    by_id = {str(g.id): level for level, g in _adap_series_by_level().items()}
    levels = sorted({by_id[s] for s in serie_ids if s in by_id})
    regulares = [s for s in serie_ids if s not in by_id]
    return levels, regulares


def _series_adap_catalogo() -> List[Dict[str, Any]]:
    """ADAP 1, 2 e 3 da etapa Educação Especial, tenham ou não aluno marcado."""
    from app.services.cartao_resposta.answer_sheet_audience import adap_series_catalog

    return adap_series_catalog(_adap_series_by_level())


def _obter_series_adap_por_escola(escola_id: str, municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Séries ADAP 1, 2 e 3 (id real da série Suporte N).
    Não depende de já existir aluno marcado na escola.
    """
    permitido, _turmas_professor = _escopo_adap_escola(escola_id, municipio_id, user, permissao)
    if not permitido:
        return []
    return _series_adap_catalogo()


def _obter_turmas_adap(escola_id: str, serie_ids: List[str], municipio_id: str, user: dict, permissao: dict) -> List[Dict[str, Any]]:
    """
    Subturmas ADAP com aluno, de todas as séries regulares. id = subturma_id; rótulo "5º Ano A – ADAP 1".
    serie: séries Suporte N escolhem o nível; séries regulares, se vierem, restringem as turmas-mãe.
    """
    from app.services.cartao_resposta.answer_sheet_audience import list_cartao_adap_options

    permitido, turmas_professor = _escopo_adap_escola(escola_id, municipio_id, user, permissao)
    if not permitido:
        return []
    levels, regulares = _split_adap_series(serie_ids)
    return list_cartao_adap_options(
        school_ids=[escola_id],
        grade_ids=regulares or None,
        levels=levels or None,
        allowed_class_ids=turmas_professor,
    )


# ==================== ENDPOINT: GET /opcoes-filtros ====================

@bp.route('/opcoes-filtros', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
def obter_opcoes_filtros():
    """
    Retorna opções hierárquicas de filtros para CARTÃO RESPOSTA.
    Retorna apenas os níveis necessários baseado nos parâmetros fornecidos.
    
    Hierarquia: Estado → Município → Escola → Série → Turma
    
    Query Parameters (todos opcionais, seguindo a hierarquia):
    - estado: Estado selecionado
    - municipio: Município selecionado (requer estado)
    - escola: Escola selecionada (requer municipio)
    - serie: Série selecionada (requer escola). Aceita várias: ?serie=a&serie=b ou ?serie=a,b
      (com mais de uma, cada turma traz serie_id e serie_nome).
      No modo regular, séries Suporte N (modelo antigo) e suas turmas não aparecem.
    - publico: regular (padrão) ou adap. Com adap, a resposta traz curso Educação Especial
      e as séries ADAP 1, 2 e 3 (tenham ou não aluno). Turmas são as subturmas
      (id = subturma_id) com aluno, de todas as séries regulares. serie=<id Suporte N>
      escolhe o nível; vazio = 1, 2 e 3.
    
    Exemplos:
    - GET /opcoes-filtros → Retorna apenas estados
    - GET /opcoes-filtros?estado=SP → Retorna estados + municípios de SP
    - GET /opcoes-filtros?estado=SP&municipio=uuid → Retorna estados + municípios + escolas
    - GET /opcoes-filtros?estado=SP&municipio=uuid&escola=uuid → Retorna estados + municípios + escolas + séries
    - GET /opcoes-filtros?estado=SP&municipio=uuid&escola=uuid&serie=uuid → Retorna estados + municípios + escolas + séries + turmas
    """
    try:
        current_user_id = get_jwt_identity()
        current_user = User.query.get(current_user_id)
        
        if not current_user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        # Verificar permissões
        from app.permissions import get_user_permission_scope
        role_value = (
            current_user.role.value
            if hasattr(current_user.role, "value")
            else str(current_user.role)
        )
        role_value = (
            current_user.role.value
            if hasattr(current_user.role, "value")
            else str(current_user.role)
        )
        permissao = get_user_permission_scope({
            'id': current_user.id,
            'role': role_value,
            'role': role_value,
            'city_id': getattr(current_user, 'city_id', None),
            'tenant_id': getattr(current_user, 'tenant_id', None)
        })
        
        if not permissao['permitted']:
            return jsonify({"error": permissao.get('error', 'Acesso negado')}), 403

        user_dict = {
            'id': current_user.id,
            'role': role_value,
            'role': role_value,
            'city_id': getattr(current_user, 'city_id', None)
        }

        # Extrair parâmetros (todos opcionais)
        estado = request.args.get('estado')
        municipio = request.args.get('municipio')
        escola = request.args.get('escola')
        serie_ids = _split_multi_param(request.args.getlist('serie'))
        publico = (request.args.get('publico') or 'regular').strip().lower()
        if publico not in ('regular', 'adap'):
            return jsonify({"error": "Parâmetro publico inválido. Use regular ou adap."}), 400
        
        response = {}
        
        # 1. SEMPRE retornar estados (nível 0)
        response["estados"] = _obter_estados_disponiveis(user_dict, permissao)
        
        # 2. Se estado fornecido, retornar municípios (nível 1)
        if estado:
            response["municipios"] = _obter_municipios_por_estado(estado, user_dict, permissao)
            
            # 3. Se município fornecido, retornar escolas (nível 2)
            if municipio:
                response["escolas"] = _obter_escolas_por_municipio(municipio, user_dict, permissao)
                
                # 4. ADAP: curso Educação Especial e séries ADAP 1/2/3, com ou sem escola.
                #    Turmas (só as que têm aluno marcado) exigem escola.
                if publico == 'adap':
                    response["curso"] = {
                        "id": ADAP_EDUCATION_STAGE_ID,
                        "nome": "Educação Especial",
                    }
                    if escola:
                        response["series"] = _obter_series_adap_por_escola(
                            escola, municipio, user_dict, permissao
                        )
                        response["turmas"] = _obter_turmas_adap(
                            escola, serie_ids, municipio, user_dict, permissao
                        )
                    else:
                        response["series"] = _series_adap_catalogo()
                elif escola:
                    response["series"] = _obter_series_por_escola(escola, municipio, user_dict, permissao)
                    
                    # 5. Se série fornecido, retornar turmas (nível 4)
                    if len(serie_ids) == 1:
                        response["turmas"] = _obter_turmas_por_serie(escola, serie_ids[0], municipio, user_dict, permissao)
                    elif serie_ids:
                        response["turmas"] = _turmas_varias_series(escola, serie_ids, municipio, user_dict, permissao)
        
        return jsonify(response), 200

    except Exception as e:
        logging.error(f"Erro ao obter opções de filtros: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao obter opções de filtros", "details": str(e)}), 500


@bp.route('/next-filter-options', methods=['POST'])
@jwt_required()
def get_next_filter_options():
    """
    Retorna próximas opções de filtro (cascata) ✅ Suporta chamadas PARCIAIS
    
    POST /answer-sheets/next-filter-options
    {
        "state": "SP",
        "city": "São Paulo" (obrigatório APENAS para buscar schools/grades/classes),
        "school_id": "uuid-escola" (opcional),
        "grade_id": "uuid-série" (opcional)
    }
    
    Exemplos:
    
    1. Buscar cidades de um estado (PARCIAL):
       {"state": "SP"}
       → Retorna lista de cidades em SP
    
    2. Buscar escolas de uma cidade (PARCIAL):
       {"state": "SP", "city": "São Paulo"}
       → Retorna lista de escolas em São Paulo/SP
    
    3. Buscar séries de uma escola:
       {"state": "SP", "city": "São Paulo", "school_id": "uuid"}
       → Retorna lista de séries da escola
    
    4. Buscar turmas de uma série:
       {"state": "SP", "city": "São Paulo", "school_id": "uuid", "grade_id": "uuid"}
       → Retorna lista de turmas da série
    
    Response (sucesso):
    {
        "current_level": "state|city|school|grade",
        "next_level": "city|school|grade|class|none",
        "options": [
            {
                "id": "uuid",
                "name": "São Paulo",
                "count": 45
            },
            ...
        ]
    }
    
    Response (sem resultados):
    {
        "current_level": "state",
        "next_level": "city",
        "options": [],
        "error": "Nenhuma cidade encontrada para este estado"
    }
    """
    try:
        current_user_id = get_jwt_identity()
        current_user = User.query.get(current_user_id)
        
        if not current_user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        data = request.get_json()
        state = (data.get('state') or '').strip() if data else ''
        city = (data.get('city') or '').strip() if data else ''
        school_id = (data.get('school_id') or '').strip() or None if data else None
        grade_id = (data.get('grade_id') or '').strip() or None if data else None

        from app.services.cartao_resposta.hierarchical_generator import HierarchicalAnswerSheetGenerator
        
        hier_gen = HierarchicalAnswerSheetGenerator()
        user_dict = {
            'id': current_user.id,
            'email': current_user.email,
            'role': current_user.role,
            'city_id': getattr(current_user, 'city_id', None)
        }

        # Chamar função de validação (agora existe apenas uma)
        result = hier_gen.determine_generation_scope(
            state=state,
            city=city,
            school_id=school_id,
            grade_id=grade_id,
            user=user_dict
        )

        # Se houver validação_errors, retornar erro
        if result.get('validation_errors'):
            return jsonify({
                'error': 'Validação falhou',
                'errors': result['validation_errors']
            }), 400

        return jsonify({
            'scope_type': result['scope_type'],
            'parent_grouping': result['parent_grouping'],
            'city_id': str(result['city_id']),
            'scope': result
        }), 200

    except Exception as e:
        logging.error(f"Erro ao buscar opções de filtro: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro ao buscar opções"}), 500


# ==================== RELATÓRIO CONSOLIDADO MULTI-SELEÇÃO (CARTÃO) ====================


@bp.route('/relatorio-consolidado/opcoes-filtros', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
def relatorio_consolidado_opcoes_filtros_cartao():
    """
    Opções de filtro para relatório consolidado de cartões resposta (multi-seleção).

    Query params: estado, municipio, escola (opcional/all), periodo (opcional, YYYY-MM).
    """
    try:
        from app.routes.answer_sheet_evaluation_listing import obter_gabaritos_por_municipio
        from app.services.consolidated_report_service import get_answer_sheet_filter_options

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        from app.permissions import get_user_permission_scope

        permissao = get_user_permission_scope(user)
        if not permissao.get("permitted"):
            return jsonify({"error": permissao.get("error", "Acesso negado")}), 403

        estado = request.args.get("estado")
        municipio = request.args.get("municipio")
        escola = request.args.get("escola")
        periodo_raw = request.args.get("periodo")
        periodo_bounds = None
        periodo_iso = None
        if periodo_raw is not None and str(periodo_raw).strip():
            try:
                periodo_bounds = _parse_cartao_periodo_bounds(periodo_raw)
                periodo_iso = str(periodo_raw).strip()
            except ValueError as ve:
                return jsonify({
                    "error": "Parâmetro periodo inválido. Use YYYY-MM (ex.: 2026-06).",
                    "details": str(ve),
                }), 400

        if municipio:
            set_search_path(city_id_to_schema_name(str(municipio).strip()))

        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        def _list_gabaritos(municipio_id: str, u: dict, p: dict, escola_param: str):
            return obter_gabaritos_por_municipio(
                municipio_id, u, p, escola_param, periodo_bounds=periodo_bounds
            )

        response = get_answer_sheet_filter_options(
            estado,
            municipio,
            escola,
            user,
            permissao,
            list_estados_fn=_obter_estados_disponiveis_cartao,
            list_municipios_fn=_obter_municipios_por_estado_cartao,
            list_gabaritos_fn=_list_gabaritos,
            periodo_iso=periodo_iso,
            area_type=area_type,
        )
        return jsonify(response), 200
    except Exception as e:
        logging.error("Erro opcoes-filtros relatorio consolidado cartao: %s", e, exc_info=True)
        return jsonify({"error": "Erro ao obter opções de filtros", "details": str(e)}), 500


@bp.route('/relatorio-consolidado', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm", "aplicador")
def relatorio_consolidado_cartao():
    """
    Relatório consolidado de um ou mais cartões resposta (gabaritos).

    Query params obrigatórios: municipio, gabarito_ids (CSV).
    Opcional: escola (uuid ou all).
    """
    try:
        from app.services.consolidated_report_service import (
            build_answer_sheet_consolidated_report,
            parse_csv_ids,
        )

        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        from app.permissions import get_user_permission_scope

        permissao = get_user_permission_scope(user)
        if not permissao.get("permitted"):
            return jsonify({"error": permissao.get("error", "Acesso negado")}), 403

        municipio = request.args.get("municipio")
        if not municipio:
            return jsonify({"error": "Parâmetro municipio é obrigatório"}), 400

        set_search_path(city_id_to_schema_name(str(municipio).strip()))

        try:
            gabarito_ids = parse_csv_ids(request.args.get("gabarito_ids"), "gabarito_ids")
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        escola = request.args.get("escola")
        try:
            area_type = parse_area_type_filter(request.args.get("tipo_area"))
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        try:
            payload = build_answer_sheet_consolidated_report(
                str(municipio).strip(),
                escola,
                gabarito_ids,
                user,
                permissao,
                area_type=area_type,
            )
        except PermissionError as pe:
            return jsonify({"error": str(pe)}), 403
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

        return jsonify(payload), 200
    except Exception as e:
        logging.error("Erro relatorio consolidado cartao: %s", e, exc_info=True)
        return jsonify({"error": "Erro ao gerar relatório consolidado", "details": str(e)}), 500

