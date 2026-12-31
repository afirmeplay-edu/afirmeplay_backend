# -*- coding: utf-8 -*-
"""Monta o pacote de uma turma e o ZIP com o programa do professor."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import tempfile
import uuid
import zipfile
from datetime import datetime, timedelta
from typing import Any, BinaryIO, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from flask import has_request_context, request
from minio.error import S3Error
from sqlalchemy import and_, or_
from sqlalchemy.orm import joinedload

from app import db
from app.ao_vivo.conversor import QuestaoRecusada, ano_da_serie, converter_questao
from app.ao_vivo.models import AoVivoPacote
from app.models.city import City
from app.models.question import Question
from app.models.school import School
from app.models.student import Student
from app.models.studentClass import Class
from app.models.user import User
from app.permissions.query_filters import filter_classes_by_user
from app.services.skills_map_service import (
    _extract_skill_ids_from_question_field,
    _fetch_skills_batch,
    _norm_skill_key,
)
from app.services.storage.minio_service import MinIOService
from app.utils.question_helpers import play_questions_only
from app.utils import tenant_middleware
from app.utils.uuid_helpers import ensure_uuid

logger = logging.getLogger(__name__)

FORMATO = "afirmeplay-ao-vivo"
VERSAO = 1
ARQUIVO = "sala.afirme"
# ZIP pronto (programa, instruções e licenças), sem nenhuma turma dentro.
PROGRAMA = "programa/AfirmePlay-AoVivo.zip"

MAX_ALUNOS = 100
MAX_QUESTOES = 100
MAX_BYTES = 55_000_000
VALIDADE_PADRAO = 14
VALIDADE_MAXIMA = 30


class AoVivoErro(Exception):
    def __init__(self, mensagem: str, status: int = 400, **extra):
        super().__init__(mensagem)
        self.status = status
        self.extra = extra


def agora() -> datetime:
    """UTC sem fuso, como as demais colunas TIMESTAMP."""
    return datetime.utcnow().replace(microsecond=0)


def baixador_de_imagens():
    """Cliente único por pedido, criado só se houver imagem."""
    servico = None

    def baixar(bucket: str, objeto: str) -> bytes:
        nonlocal servico
        servico = servico or MinIOService()
        return servico.download_file(bucket, objeto)

    return baixar


def _ler_ids(dados: Dict[str, Any]) -> List[str]:
    ids = dados.get("question_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i.strip() for i in ids):
        raise AoVivoErro("Escolha pelo menos uma questão.")
    ids = list(dict.fromkeys(i.strip() for i in ids))
    if len(ids) > MAX_QUESTOES:
        raise AoVivoErro(f"Escolha até {MAX_QUESTOES} questões.")
    return ids


def _ler_pedido(dados: Any) -> Tuple[uuid.UUID, List[str], int]:
    dados = dados if isinstance(dados, dict) else {}
    turma_id = ensure_uuid(dados.get("class_id"))
    if not turma_id:
        raise AoVivoErro("Informe a turma.")
    ids = _ler_ids(dados)
    dias = dados.get("validade_dias", VALIDADE_PADRAO)
    if type(dias) is not int or not 1 <= dias <= VALIDADE_MAXIMA:
        raise AoVivoErro(f"A validade deve ser de 1 a {VALIDADE_MAXIMA} dias.")
    return turma_id, ids, dias


def aluno_da_conta(user: Dict[str, Any]) -> Student:
    aluno = Student.query_ativos().filter(Student.user_id == user["id"]).first()
    if not aluno:
        raise AoVivoErro("Aluno não encontrado.", 404)
    return aluno


def questoes_no_escopo(user: Dict[str, Any], city_id: str):
    """Mesmo escopo da listagem de questões: globais, do município e as próprias."""
    return play_questions_only(Question.query).filter(
        or_(
            Question.scope_type == "GLOBAL",
            and_(Question.scope_type == "CITY", Question.owner_city_id == str(city_id)),
            and_(
                Question.scope_type == "PRIVATE",
                or_(
                    Question.owner_user_id == user["id"],
                    # POST /questions grava owner_user_id vazio; nesse caso vale quem criou.
                    and_(Question.owner_user_id.is_(None), Question.created_by == user["id"]),
                ),
            ),
        ),
    )


def codigos_de_habilidade(questoes: Iterable[Question]) -> Dict[str, str]:
    """{question_id: "EF05MA01, ..."}, vazio quando a questão não tem habilidade."""
    por_questao = {str(q.id): _extract_skill_ids_from_question_field(q.skill) for q in questoes}
    habilidades = _fetch_skills_batch({s for lista in por_questao.values() for s in lista})
    saida = {}
    for i, lista in por_questao.items():
        achadas = (habilidades.get(_norm_skill_key(s)) for s in lista)
        saida[i] = ", ".join(c for c in ((h.code or "").strip() for h in achadas if h) if c)
    return saida


def _carregar_questoes(user: Dict[str, Any], city_id: str, ids: List[str]) -> Tuple[Dict[str, Question], Dict[str, str]]:
    """({id: questão}, {id: habilidade}) das que a pessoa pode ver."""
    query = questoes_no_escopo(user, city_id).options(joinedload(Question.subject), joinedload(Question.grade))
    visiveis = {str(q.id): q for q in query.filter(Question.id.in_(ids)).all()}
    return visiveis, codigos_de_habilidade(visiveis.values())


def soltar_conexao() -> None:
    """Devolve a conexão antes de baixar imagens e o programa, para não esbarrar no limite
    de transação parada (PG_IDLE_IN_TX_SESSION_TIMEOUT_MS). Tudo do banco já deve ter sido lido."""
    db.session.expunge_all()
    db.session.rollback()


def _converter_questoes(
    ids: List[str], visiveis: Dict[str, Question], habilidades: Dict[str, str], ano_da_turma: Optional[int]
) -> Tuple[List[dict], List[dict], List[dict]]:
    """Devolve (questões no formato do jogo, recusadas, avisos)."""
    baixar = baixador_de_imagens()
    questoes, recusadas, avisos = [], [], []
    for i in ids:
        try:
            if i not in visiveis:
                raise QuestaoRecusada("Questão não encontrada ou sem permissão.")
            questao, notas = converter_questao(visiveis[i], habilidades[i], ano_da_turma, baixar)
            questoes.append(questao)
            avisos += [{"question_id": i, "aviso": n} for n in notas]
        except QuestaoRecusada as exc:
            recusadas.append({"question_id": i, "motivo": str(exc)})
    return questoes, recusadas, avisos


def questoes_para_equipes(user: Dict[str, Any], city_id: str, dados: Any) -> Dict[str, Any]:
    """Questões completas, com gabarito, para o jogo em um único aparelho. Não grava nada."""
    ids = _ler_ids(dados if isinstance(dados, dict) else {})
    visiveis, habilidades = _carregar_questoes(user, city_id, ids)
    soltar_conexao()
    questoes, recusadas, avisos = _converter_questoes(ids, visiveis, habilidades, None)
    corpo = {"questoes": questoes, "recusadas": recusadas, "avisos": avisos}
    validar_tamanho(corpo)  # mesmo limite de tamanho da sala
    return corpo


def montar_pacote(user: Dict[str, Any], city_id: str, dados: Any) -> Tuple[Dict[str, Any], List[dict], List[dict]]:
    """Devolve (pacote sem credencial de envio, questões recusadas, avisos)."""
    turma_id, ids, dias = _ler_pedido(dados)
    turma = filter_classes_by_user(Class.query, user).filter(Class.id == turma_id).first()
    if not turma:
        raise AoVivoErro("Turma não encontrada ou sem permissão.", 404)

    alunos = Student.query_ativos().filter(Student.class_id == turma.id).order_by(Student.name, Student.id).all()
    alunos = [a for a in alunos if (a.name or "").strip()]
    if not alunos:
        raise AoVivoErro("Esta turma não tem alunos ativos.", 422)
    if len(alunos) > MAX_ALUNOS:
        raise AoVivoErro(f"O jogo aceita até {MAX_ALUNOS} alunos por turma.", 422)

    visiveis, habilidades = _carregar_questoes(user, city_id, ids)
    escola = School.query.filter(School.id == turma.school_id).first() if turma.school_id else None
    municipio = db.session.get(City, str(city_id))
    professor = db.session.get(User, user["id"])
    criado = agora()

    def ficha(objeto, ident):
        return {"id": str(ident or ""), "nome": (objeto.name if objeto else "") or ""}

    ano_da_turma = ano_da_serie(turma.grade.name) if turma.grade else None
    soltar_conexao()
    questoes, recusadas, avisos = _converter_questoes(ids, visiveis, habilidades, ano_da_turma)

    pacote = {
        "formato": FORMATO,
        "versao": VERSAO,
        "pacote_id": str(uuid.uuid4()),
        "gerado_em": criado.isoformat() + "Z",
        "valido_ate": (criado + timedelta(days=dias)).isoformat() + "Z",
        "municipio": ficha(municipio, city_id),
        "escola": ficha(escola, turma.school_id),
        "turma": ficha(turma, turma.id),
        "professor": ficha(professor, user["id"]),
        "alunos": [
            {"student_id": str(a.id), "nome": a.name.strip(), "matricula": a.registration or ""} for a in alunos
        ],
        "questoes": questoes,
    }
    return pacote, recusadas, avisos


def _bytes_do_pacote(pacote: Dict[str, Any]) -> bytes:
    conteudo = json.dumps(pacote, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(conteudo) > MAX_BYTES:
        raise AoVivoErro("As imagens deixaram o pacote grande demais. Escolha menos questões.", 422)
    return conteudo


def validar_tamanho(pacote: Dict[str, Any]) -> int:
    return len(_bytes_do_pacote(pacote))


def conferir(user: Dict[str, Any], city_id: str, dados: Any) -> Dict[str, Any]:
    """Mostra o que entraria no pacote, sem gravar nem gerar arquivo."""
    pacote, recusadas, avisos = montar_pacote(user, city_id, dados)
    return {
        "turma": pacote["turma"],
        "alunos": len(pacote["alunos"]),
        "questoes": len(pacote["questoes"]),
        "tamanho_bytes": validar_tamanho(pacote),
        "recusadas": recusadas,
        "avisos": avisos,
    }


def _zip_com_programa(conteudo: bytes) -> BinaryIO:
    """Copia o ZIP pronto e acrescenta a turma. O programa não é recompactado."""
    arquivo = tempfile.TemporaryFile()
    try:
        resposta = MinIOService().client.get_object(MinIOService.BUCKETS["AO_VIVO"], PROGRAMA)
        try:
            shutil.copyfileobj(resposta, arquivo, 1024 * 1024)
        finally:
            resposta.close()
            resposta.release_conn()
        with zipfile.ZipFile(arquivo, "a", zipfile.ZIP_DEFLATED) as z:
            nomes = z.namelist()
            exes = [n for n in nomes if n.lower().endswith(".exe")]
            if len(exes) != 1 or any(n.lower().endswith(".afirme") for n in nomes):
                raise zipfile.BadZipFile("esperado um .exe e nenhuma turma")
            z.writestr(exes[0].rpartition("/")[0] + "/" * ("/" in exes[0]) + ARQUIVO, conteudo)
        arquivo.seek(0)
        return arquivo
    except Exception as exc:
        arquivo.close()
        if isinstance(exc, (S3Error, zipfile.BadZipFile)):
            logger.error("Ao Vivo: programa %s indisponível: %s", PROGRAMA, exc)
            raise AoVivoErro("O programa para baixar não está disponível. Avise o suporte.", 503) from exc
        raise


def endereco_local(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return host in ("localhost", "127.0.0.1") or host.endswith(".localhost")


def endereco_da_api(api_url: str) -> str:
    """Endereço público da API. Em acesso local, vale o da própria requisição."""
    publica = (os.getenv("PUBLIC_API_BASE_URL") or "").strip().rstrip("/")
    if not publica or (endereco_local(publica) and endereco_local(api_url)):
        return api_url.rstrip("/")
    return publica


def _recusar_endereco() -> None:
    logger.error("Ao Vivo: o Host da requisição não serve para o envio dos resultados.")
    raise AoVivoErro("O envio de resultados não está configurado. Avise o suporte.", 503)


def _host_do_pedido() -> Tuple[str, str]:
    """Host visto pelo Flask. Cabeçalhos encaminhados pelo cliente não entram nesta escolha."""
    bruto = (request.host or "").strip().lower()
    if not bruto or any(c in bruto for c in "/\\@ \t\r\n"):
        _recusar_endereco()
    nome, separador, porta = bruto.partition(":")
    if not nome or (separador and (not porta.isdigit() or not 1 <= int(porta) <= 65535)):
        _recusar_endereco()
    return nome, bruto


def _endereco_de_envio() -> str:
    """Monta o endereço público do pacote a partir do Host já usado para reconhecer o município."""
    if not has_request_context():
        _recusar_endereco()
    nome, host = _host_do_pedido()
    local = nome in ("localhost", "127.0.0.1") or nome.endswith(".localhost")
    if local:
        if tenant_middleware.APP_ENV in ("homolog", "production"):
            _recusar_endereco()
        return f"http://{host}/ao-vivo/resultados"

    contexto = tenant_middleware.get_current_tenant_context()
    slug = tenant_middleware.extract_subdomain(nome)
    slug_cidade = str(getattr(contexto, "city_slug", "") or "").strip().lower()
    if not slug or not slug_cidade or slug != slug_cidade:
        _recusar_endereco()
    # O Nginx público encaminha somente /api. O programa do professor chama esse endereço de fora.
    return f"https://{nome}/api/ao-vivo/resultados"


def gerar_download(
    user: Dict[str, Any], city_id: str, dados: Any
) -> Tuple[BinaryIO, int, str]:
    """Grava o pacote e devolve (arquivo, tamanho, nome). Só grava se o arquivo ficou pronto."""
    pacote, recusadas, _ = montar_pacote(user, city_id, dados)
    if recusadas:
        raise AoVivoErro("Algumas questões não podem ser usadas no jogo.", 422, recusadas=recusadas)

    # Serve só para enviar resultados deste pacote; o banco guarda apenas o hash.
    segredo = secrets.token_urlsafe(32)
    pacote["envio"] = {
        "url": _endereco_de_envio(),
        "token": f"{city_id}.{pacote['pacote_id']}.{segredo}",
    }
    conteudo = _bytes_do_pacote(pacote)
    if dados.get("somente_dados") is True:
        arquivo, nome = tempfile.TemporaryFile(), ARQUIVO
        arquivo.write(conteudo)
        arquivo.seek(0)
    else:
        arquivo, nome = _zip_com_programa(conteudo), "AfirmePlay-AoVivo.zip"

    try:
        db.session.add(
            AoVivoPacote(
                id=pacote["pacote_id"],
                class_id=pacote["turma"]["id"],
                school_id=pacote["escola"]["id"] or None,
                created_by=user["id"],
                token_hash=hashlib.sha256(segredo.encode()).hexdigest(),
                alunos={a["student_id"]: a["nome"] for a in pacote["alunos"]},
                gabarito={q["id"]: q["gabarito"] for q in pacote["questoes"]},
                criado_em=datetime.fromisoformat(pacote["gerado_em"][:-1]),
                valido_ate=datetime.fromisoformat(pacote["valido_ate"][:-1]),
            )
        )
        db.session.commit()
    except Exception:
        arquivo.close()
        raise
    tamanho = arquivo.seek(0, os.SEEK_END)
    arquivo.seek(0)
    return arquivo, tamanho, nome
