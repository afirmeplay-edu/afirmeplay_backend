"""
Geração e resgate de pacotes offline (código digitável + escopo).
Usa tabelas mobile_offline_pack_* no schema do município.
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import qrcode

from sqlalchemy import false as sa_false
from sqlalchemy import text
from sqlalchemy.orm.attributes import flag_modified

from app import db
from app.models.mobile_models import (
    MobileOfflinePackCode,
    MobileOfflinePackRedeemDevice,
    MobileSyncBundleGeneration,
)
from app.models.mobile_offline_pack_registry import MobileOfflinePackRegistry
from app.models.school import School
from app.models.student import Student
from app.models.test import Test
from app.utils.uuid_helpers import ensure_uuid
from app.services.mobile.bundle_service import (
    build_tests_questions_payload,
    collect_school_scope,
    ensure_bundle_generation,
)
from app.services.mobile.student_bundle_serializer import (
    serialize_student_for_bundle,
    student_bundle_query_options,
)
from app.services.mobile.answer_sheet_mobile_service import (
    collect_gabaritos_for_school,
)
from app.services.mobile.socioeconomic_form_mobile_service import (
    build_form_school_bundle_warnings,
    build_forms_content_versions,
    collect_forms_for_school,
)

from app.services.aplicador_user_service import collect_aplicadores_for_city


logger = logging.getLogger(__name__)


_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def _pepper() -> str:
    return (os.getenv("OFFLINE_PACK_CODE_PEPPER") or os.getenv("JWT_SECRET_KEY") or "").strip()


def generate_activation_code(groups: int = 3, chars_per_group: int = 4) -> str:
    """Código no formato XXXX-XXXX-XXXX (sem 0,O,1,I)."""
    parts: List[str] = []
    for _ in range(groups):
        parts.append(
            "".join(secrets.choice(_CODE_ALPHABET) for _ in range(chars_per_group))
        )
    return "-".join(parts)


def normalize_code(raw: str) -> str:
    if not raw or not isinstance(raw, str):
        raise ValueError("código obrigatório")
    s = "".join(c for c in raw.upper() if c in _CODE_ALPHABET)
    if len(s) != 12:
        raise ValueError("código deve ter 12 caracteres após normalização")
    return s


def normalize_mobile_input_code(raw: str) -> str:
    """Aceita código digitado com ou sem hífens."""
    if not raw or not isinstance(raw, str):
        raise ValueError("código obrigatório")
    s = "".join(c for c in raw.upper() if c in _CODE_ALPHABET)
    if len(s) != 12:
        raise ValueError("código inválido (12 caracteres, sem 0,O,1,I)")
    return s


def format_code(normalized: str, chars_per_group: int = 4) -> str:
    parts = [
        normalized[i : i + chars_per_group]
        for i in range(0, len(normalized), chars_per_group)
    ]
    return "-".join(parts)


def build_offline_pack_qr_png_base64(activation_code: str) -> str:
    """
    QR PNG (preto/branco) com o texto do código de ativação (mesmo valor do redeem).
    Não é persistido; regenerar com o mesmo código produz a mesma imagem.
    """
    text = (activation_code or "").strip()
    if not text:
        raise ValueError("código obrigatório para gerar QR")
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def offline_pack_qrcode_api_dict(pack: MobileOfflinePackCode) -> Dict[str, Any]:
    code = (pack.activation_code or "").strip()
    if not code:
        raise ValueError("código indisponível para gerar QR")
    b64 = build_offline_pack_qr_png_base64(code)
    return {
        "offline_pack_id": str(pack.id),
        "code": code,
        "qr_code_png_base64": b64,
        "qr_code_data_url": f"data:image/png;base64,{b64}",
    }


def hash_code(normalized: str) -> str:
    """Legado: códigos antigos no registry usam SHA-256; novos usam texto normalizado."""
    return hashlib.sha256(f"{_pepper()}:{normalized}".encode("utf-8")).hexdigest()


def registry_lookup_key(normalized: str) -> str:
    """Chave de índice public.mobile_offline_pack_registry (texto claro, 12 caracteres)."""
    return normalized


def _schema_name_to_city_id(schema: str) -> Optional[str]:
    """Inverso de city_id_to_schema_name: city_<uuid_com_underscores> -> UUID com hífens."""
    if not schema or not schema.startswith("city_"):
        return None
    hex_only = schema[5:].replace("_", "")
    if len(hex_only) != 32 or any(c not in "0123456789abcdefABCDEF" for c in hex_only):
        return None
    return (
        f"{hex_only[:8]}-{hex_only[8:12]}-{hex_only[12:16]}-"
        f"{hex_only[16:20]}-{hex_only[20:]}"
    )


def _safe_city_schema(schema: str) -> str:
    if (
        not schema
        or not schema.startswith("city_")
        or not schema.replace("_", "").isalnum()
    ):
        raise ValueError(f"schema inválido: {schema!r}")
    return schema


def resolve_redeem_city_hint(
    *,
    city_id_header: Optional[str] = None,
    city_slug_header: Optional[str] = None,
) -> Optional[str]:
    """
    Resolve public.city.id a partir dos headers do resgate.
    Ignora X-City-ID que não exista em public.city (ex.: id do catálogo mobile).
    Preferência: slug, depois city_id.
    """
    from app.utils.tenant_middleware import resolve_city_from_id, resolve_city_from_slug

    slug = (city_slug_header or "").strip().lower()
    if slug:
        city = resolve_city_from_slug(slug)
        if city:
            return str(city.id)

    raw_id = (city_id_header or "").strip()
    if raw_id:
        city = resolve_city_from_id(raw_id)
        if city:
            return str(city.id)
    return None


def ensure_registry_row(
    city_id: str, pack_id: Any, normalized: str
) -> MobileOfflinePackRegistry:
    """
    Garante linha em public.mobile_offline_pack_registry com chave em texto claro.
    Insere via SQL explícito em public e relê; aborta se a linha não ficar legível.
    """
    key = registry_lookup_key(normalized)
    existing = MobileOfflinePackRegistry.query.filter_by(code_hash=key).first()
    if existing:
        if str(existing.pack_id) != str(pack_id) or str(existing.city_id) != str(city_id):
            raise RuntimeError(
                "índice público do código conflita com outro pacote; gere um novo código"
            )
        return existing

    db.session.execute(
        text(
            """
            INSERT INTO public.mobile_offline_pack_registry (code_hash, city_id, pack_id)
            VALUES (:code_hash, :city_id, CAST(:pack_id AS uuid))
            ON CONFLICT (code_hash) DO NOTHING
            """
        ),
        {
            "code_hash": key,
            "city_id": str(city_id),
            "pack_id": str(pack_id),
        },
    )
    db.session.flush()

    reg = MobileOfflinePackRegistry.query.filter_by(code_hash=key).first()
    if not reg:
        raise RuntimeError(
            "falha ao registar índice público do código; o pacote não ficaria resgatável no app"
        )
    if str(reg.pack_id) != str(pack_id) or str(reg.city_id) != str(city_id):
        raise RuntimeError(
            "índice público do código conflita com outro pacote; gere um novo código"
        )
    return reg


def _list_city_schemas_with_offline_pack_table(
    *, city_id: Optional[str] = None
) -> List[str]:
    from app.utils.tenant_middleware import city_id_to_schema_name

    if city_id:
        schema = _safe_city_schema(city_id_to_schema_name(str(city_id)))
        exists = db.session.execute(
            text(
                """
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = :schema
                  AND table_name = 'mobile_offline_pack_code'
                """
            ),
            {"schema": schema},
        ).scalar()
        return [schema] if exists else []

    rows = db.session.execute(
        text(
            """
            SELECT table_schema
            FROM information_schema.tables
            WHERE table_name = 'mobile_offline_pack_code'
              AND table_schema LIKE 'city\\_%' ESCAPE '\\'
            ORDER BY table_schema
            """
        )
    ).fetchall()
    out: List[str] = []
    for (schema,) in rows:
        try:
            out.append(_safe_city_schema(str(schema)))
        except ValueError:
            continue
    return out


def _find_pack_id_in_schema(schema: str, normalized: str) -> Optional[str]:
    schema = _safe_city_schema(schema)
    key = registry_lookup_key(normalized)
    legacy = hash_code(normalized)
    formatted = format_code(normalized)
    row = db.session.execute(
        text(
            f"""
            SELECT id::text
            FROM "{schema}".mobile_offline_pack_code
            WHERE code_hash = :key
               OR code_hash = :legacy
               OR activation_code = :formatted
            LIMIT 2
            """
        ),
        {"key": key, "legacy": legacy, "formatted": formatted},
    ).fetchall()
    if not row:
        return None
    if len(row) > 1:
        logger.warning(
            "vários pacotes com o mesmo código em %s; ignorando schema na recuperação",
            schema,
        )
        return None
    return str(row[0][0])


def _find_packs_in_city_schemas(
    normalized: str, *, city_id: Optional[str] = None
) -> List[Tuple[str, str]]:
    """Retorna lista de (city_id, pack_id) encontrados nos schemas municipais."""
    hits: List[Tuple[str, str]] = []
    for schema in _list_city_schemas_with_offline_pack_table(city_id=city_id):
        pack_id = _find_pack_id_in_schema(schema, normalized)
        if not pack_id:
            continue
        resolved_city = str(city_id) if city_id else _schema_name_to_city_id(schema)
        if not resolved_city:
            logger.warning(
                "não foi possível derivar city_id do schema %s na recuperação do índice",
                schema,
            )
            continue
        hits.append((resolved_city, pack_id))
        if city_id:
            break
        if len(hits) > 1:
            break
    return hits


def recover_registry_for_normalized(
    normalized: str, city_id: Optional[str] = None
) -> Optional[MobileOfflinePackRegistry]:
    """
    Se o índice público não tem o código, procura o pacote no schema da cidade
    (code_hash texto/legado ou activation_code formatado) e grava a linha que falta.
    Com vários municípios hit, devolve None (não escolhe ao acaso).
    """
    existing = find_registry_by_normalized(normalized)
    if existing:
        return existing

    hits = _find_packs_in_city_schemas(normalized, city_id=city_id)
    if not hits:
        return None
    if len(hits) > 1:
        logger.warning(
            "código %s encontrado em %s municípios; recusando recuperação ambígua",
            registry_lookup_key(normalized),
            len(hits),
        )
        return None

    hit_city_id, pack_id = hits[0]
    return ensure_registry_row(hit_city_id, pack_id, normalized)


def bind_tenant_context_for_redeem(city_id: str) -> None:
    """Define g.tenant_context + search_path para o schema do município (resgate pelo índice public)."""
    from flask import g

    from app.models.city import City
    from app.utils.tenant_middleware import TenantContext, city_id_to_schema_name, set_search_path

    city = City.query.get(city_id)
    if not city:
        raise ValueError("município não encontrado")
    ctx = TenantContext()
    ctx.city_id = str(city_id)
    ctx.city_slug = city.slug
    ctx.schema = city_id_to_schema_name(str(city_id))
    ctx.has_tenant_context = True
    g.tenant_context = ctx
    set_search_path(ctx.schema)


def user_scope_persisted(pack: MobileOfflinePackCode) -> Dict[str, Any]:
    d = dict(pack.scope_json or {})
    d.pop("_resolved", None)
    return d


def invalidate_pack_bundle_cache(pack: MobileOfflinePackCode) -> None:
    scope = dict(pack.scope_json or {})
    internal = dict(scope.get("_resolved") or {})
    internal.pop("sync_bundle_version_by_school", None)
    internal.pop("bundle_valid_until_min", None)
    internal.pop("redeem_student_ids", None)
    if internal:
        scope["_resolved"] = internal
    else:
        scope.pop("_resolved", None)
    pack.scope_json = scope
    flag_modified(pack, "scope_json")


def can_manage_offline_pack(
    pack: MobileOfflinePackCode, current_user: Dict[str, Any]
) -> bool:
    """
    Admin: qualquer código do município (tenant). Demais roles: só o criador.
    Pacotes sem created_by_user_id: apenas admin.
    """
    role = str(current_user.get("role") or "").strip().lower()
    if role == "admin":
        return True
    creator = pack.created_by_user_id
    if not creator:
        return False
    return str(creator) == str(current_user.get("id"))


def assert_can_manage_offline_pack(
    pack: MobileOfflinePackCode, current_user: Dict[str, Any]
) -> None:
    if not can_manage_offline_pack(pack, current_user):
        raise PermissionError(
            "sem permissão para alterar ou excluir este código (apenas o criador ou admin)"
        )


def pack_to_api_dict(
    pack: MobileOfflinePackCode,
    current_user: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    redeemed = _count_devices(pack.id)
    body: Dict[str, Any] = {
        "offline_pack_id": str(pack.id),
        "code": pack.activation_code,
        "scope": user_scope_persisted(pack),
        "expires_at": pack.expires_at.isoformat() + "Z",
        "max_redemptions": int(pack.max_redemptions),
        "redemptions_count": redeemed,
        "created_by_user_id": pack.created_by_user_id,
        "revoked_at": (
            pack.revoked_at.isoformat() + "Z" if pack.revoked_at else None
        ),
        "created_at": (
            pack.created_at.isoformat() + "Z" if pack.created_at else None
        ),
        "is_expired": pack.expires_at < datetime.utcnow(),
    }
    if current_user is not None:
        body["can_delete"] = can_manage_offline_pack(pack, current_user)
        body["can_edit"] = body["can_delete"]
    body["warnings"] = form_bundle_school_warnings_for_pack(pack)
    return body


def form_bundle_school_warnings_for_scope(
    city_id: str,
    scope: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Escolas do formulário que ficam fora do bundle por não terem aluno."""
    try:
        school_ids = resolve_school_ids(city_id, scope)
        form_ids = _optional_id_set("form_ids", scope)
        return build_form_school_bundle_warnings(school_ids, form_ids)
    except Exception:
        logger.warning(
            "Falha ao montar avisos de escolas sem aluno no bundle",
            exc_info=True,
        )
        return []


def form_bundle_school_warnings_for_pack(
    pack: MobileOfflinePackCode,
) -> List[Dict[str, Any]]:
    from flask import g, has_request_context

    if not has_request_context():
        return []
    ctx = getattr(g, "tenant_context", None)
    city_id = str(ctx.city_id) if ctx and getattr(ctx, "city_id", None) else None
    if not city_id:
        return []
    return form_bundle_school_warnings_for_scope(city_id, user_scope_persisted(pack))


def resolve_school_ids(city_id: str, scope: Dict[str, Any]) -> List[str]:
    typ = scope.get("type")
    if typ == "municipality":
        return [
            s.id
            for s in School.query.filter_by(city_id=city_id).order_by(School.name.asc()).all()
        ]
    if typ == "custom":
        raw_ids = scope.get("school_ids")
        if raw_ids:
            want = list({str(x) for x in raw_ids})
            schools = School.query.filter(
                School.id.in_(want), School.city_id == city_id
            ).all()
            if len(schools) != len(want):
                raise ValueError(
                    "uma ou mais escolas não existem ou não pertencem a este município"
                )
            return [s.id for s in schools]
        return [
            s.id
            for s in School.query.filter_by(city_id=city_id).order_by(School.name.asc()).all()
        ]
    raise ValueError('scope.type deve ser "municipality" ou "custom"')


def _optional_id_set(key: str, scope: Dict[str, Any]) -> Optional[Set[str]]:
    raw = scope.get(key)
    if not raw:
        return None
    return {str(x) for x in raw}


def pack_scope_year(scope: Dict[str, Any]) -> int:
    """Ano letivo do pacote. Pacotes antigos sem ano usam o ciclo sugerido."""
    from app.services.application_cycle_service import parse_year, suggested_year

    try:
        year = parse_year(scope.get("ano") if scope.get("ano") is not None else scope.get("year"))
    except Exception:
        year = None
    return year if year is not None else suggested_year()


def collect_filtered_scope(
    school_ids: List[str],
    test_ids: Optional[Set[str]],
    class_ids: Optional[Set[str]],
    student_ids: Optional[Set[str]],
    gabarito_ids: Optional[Set[str]],
    form_ids: Optional[Set[str]] = None,
    year: Optional[int] = None,
) -> Tuple[
    Dict[str, Test],
    List[Tuple[str, str]],
    Dict[str, Dict[str, Any]],
    List[Tuple[str, str]],
    Dict[str, Dict[str, Any]],
    List[Tuple[str, str]],
    List[Tuple[str, str]],
]:
    """
    Agrega provas online, gabaritos de cartões e formulários socioeconômicos conforme filtros.

    Returns:
        Tupla (
            all_tests, test_links, gabaritos_map, gabarito_links,
            forms_map, student_form_links, user_form_links,
        )
    """
    all_tests: Dict[str, Test] = {}
    links_out: List[Tuple[str, str]] = []
    seen: Set[Tuple[str, str]] = set()
    pending: List[Tuple[str, str, str]] = []
    all_stu_ids: Set[str] = set()

    all_gabaritos: Dict[str, Dict[str, Any]] = {}
    all_gabarito_links: List[Tuple[str, str]] = []
    all_forms: Dict[str, Dict[str, Any]] = {}
    all_student_form_links: List[Tuple[str, str]] = []
    all_user_form_links: List[Tuple[str, str]] = []

    for sch_id in school_ids:
        try:
            (
                _,
                tests_map,
                school_links,
                gabaritos_map,
                gabarito_links,
                forms_map,
                student_form_links,
                user_form_links,
            ) = collect_school_scope(
                sch_id,
                gabarito_ids_filter=gabarito_ids,
                class_ids_filter=class_ids,
                form_ids_filter=form_ids,
                year=year,
            )
        except ValueError:
            continue
        
        # Processar testes online (código existente)
        for stu_id, tid in school_links:
            if test_ids and tid not in test_ids:
                continue
            all_stu_ids.add(stu_id)
            pending.append((sch_id, stu_id, tid))
            t = tests_map.get(tid)
            if t:
                all_tests[tid] = t
        
        # Processar gabaritos de cartões (com filtros aplicados)
        for gab_id, gab_data in gabaritos_map.items():
            all_gabaritos[gab_id] = gab_data
        for stu_id, gab_id in gabarito_links:
            all_stu_ids.add(stu_id)
            all_gabarito_links.append((stu_id, gab_id))

        for form_id, form_data in forms_map.items():
            all_forms[form_id] = form_data
        for stu_id, fid in student_form_links:
            all_stu_ids.add(stu_id)
            all_student_form_links.append((stu_id, fid))
        for uid, fid in user_form_links:
            all_user_form_links.append((uid, fid))

    students_by_id: Dict[str, Student] = {}
    if all_stu_ids:
        for stu in Student.query.filter(Student.id.in_(all_stu_ids)).all():
            students_by_id[stu.id] = stu

    # Filtrar vínculos de testes online (código existente)
    for sch_id, stu_id, tid in pending:
        stu = students_by_id.get(stu_id)
        if not stu or stu.school_id != sch_id:
            continue
        if class_ids:
            cid = str(stu.class_id) if stu.class_id else None
            if not cid or cid not in class_ids:
                continue
        if student_ids and stu_id not in student_ids:
            continue
        key = (stu_id, tid)
        if key in seen:
            continue
        seen.add(key)
        links_out.append(key)
    
    # Filtrar vínculos de gabaritos (aplicar student_ids se especificado)
    filtered_gabarito_links: List[Tuple[str, str]] = []
    seen_gab: Set[Tuple[str, str]] = set()
    for stu_id, gab_id in all_gabarito_links:
        stu = students_by_id.get(stu_id)
        if not stu:
            continue
        # class_ids já foi filtrado em collect_gabaritos_for_school
        if student_ids and stu_id not in student_ids:
            continue
        key = (stu_id, gab_id)
        if key in seen_gab:
            continue
        seen_gab.add(key)
        filtered_gabarito_links.append(key)

    filtered_student_form_links: List[Tuple[str, str]] = []
    seen_form: Set[Tuple[str, str]] = set()
    for stu_id, fid in all_student_form_links:
        stu = students_by_id.get(stu_id)
        if not stu:
            continue
        if student_ids and stu_id not in student_ids:
            continue
        key = (stu_id, fid)
        if key in seen_form:
            continue
        seen_form.add(key)
        filtered_student_form_links.append(key)

    filtered_user_form_links: List[Tuple[str, str]] = []
    seen_user_form: Set[Tuple[str, str]] = set()
    for uid, fid in all_user_form_links:
        key = (uid, fid)
        if key in seen_user_form:
            continue
        seen_user_form.add(key)
        filtered_user_form_links.append(key)

    return (
        all_tests,
        links_out,
        all_gabaritos,
        filtered_gabarito_links,
        all_forms,
        filtered_student_form_links,
        filtered_user_form_links,
    )


def _linked_student_ids(
    links: List[Tuple[str, str]],
    gabarito_links: List[Tuple[str, str]],
    student_form_links: List[Tuple[str, str]],
) -> Set[str]:
    return (
        {sid for sid, _ in links}
        | {sid for sid, _ in gabarito_links}
        | {sid for sid, _ in student_form_links}
    )


def _enrolled_student_ids(
    school_ids: List[str],
    class_ids: Optional[Set[str]],
    student_ids: Optional[Set[str]],
) -> Set[str]:
    """Alunos que ainda estão nas escolas do pacote, com ou sem vínculo de prova."""
    if not school_ids:
        return set()
    query = db.session.query(Student.id).filter(
        Student.school_id.in_([str(school_id) for school_id in school_ids])
    )
    if student_ids:
        query = query.filter(Student.id.in_(list(student_ids)))
    if class_ids:
        class_uuids = [parsed for parsed in (ensure_uuid(cid) for cid in class_ids) if parsed]
        if not class_uuids:
            return set()
        query = query.filter(Student.class_id.in_(class_uuids))
    return {row[0] for row in query.all()}


def redeem_student_keys(
    school_ids: List[str],
    links: List[Tuple[str, str]],
    gabarito_links: List[Tuple[str, str]],
    student_form_links: List[Tuple[str, str]],
    class_ids: Optional[Set[str]],
    student_ids: Optional[Set[str]],
) -> List[str]:
    """
    Quem entra em students.

    O vínculo (student_test_links) decide quem vê cada prova. O aluno que sai
    da prova continua aqui se ainda pertence à escola do pacote.
    """
    linked = _linked_student_ids(links, gabarito_links, student_form_links)
    enrolled = _enrolled_student_ids(school_ids, class_ids, student_ids)
    return sorted(linked | enrolled)


def _schools_touched_from_links(
    links: List[Tuple[str, str]], fallback_school_ids: List[str]
) -> Set[str]:
    schools: Set[str] = set()
    if links:
        stu_ids = list({sid for sid, _ in links})
        for stu in Student.query.filter(Student.id.in_(stu_ids)).all():
            if stu.school_id:
                schools.add(stu.school_id)
    if not schools and fallback_school_ids:
        schools = set(fallback_school_ids)
    return schools


def _cache_redeem_student_ids(
    pack: MobileOfflinePackCode, student_keys: List[str]
) -> None:
    scope = dict(pack.scope_json or {})
    internal = dict(scope.get("_resolved") or {})
    internal["redeem_student_ids"] = list(student_keys)
    scope["_resolved"] = internal
    pack.scope_json = scope
    flag_modified(pack, "scope_json")


def _cached_redeem_student_ids(pack: MobileOfflinePackCode) -> Optional[List[str]]:
    internal = (pack.scope_json or {}).get("_resolved") or {}
    raw = internal.get("redeem_student_ids")
    if isinstance(raw, list) and raw:
        return [str(x) for x in raw]
    return None


def _pack_bundle_valid_until(pack: MobileOfflinePackCode) -> datetime:
    """Validade de upload alinhada ao expires_at do código offline."""
    return pack.expires_at


def _resolved_versions_map(pack: MobileOfflinePackCode) -> Dict[str, int]:
    internal = (pack.scope_json or {}).get("_resolved") or {}
    raw = internal.get("sync_bundle_version_by_school")
    if not isinstance(raw, dict) or not raw:
        return {}
    return {str(k): int(v) for k, v in raw.items()}


def _align_generation_to_pack_expiry(
    school_id: str, sync_version: int, pack_expires_at: datetime
) -> bool:
    """Define bundle_valid_until da geração igual ao expires_at do pacote."""
    gen = MobileSyncBundleGeneration.query.filter_by(
        school_id=str(school_id),
        sync_bundle_version=int(sync_version),
    ).first()
    if not gen:
        return False
    if gen.bundle_valid_until == pack_expires_at:
        return False
    gen.bundle_valid_until = pack_expires_at
    db.session.flush()
    return True


def _sync_cached_pack_generations_to_pack_expiry(pack: MobileOfflinePackCode) -> None:
    """Alinha gerações do mapa _resolved e bundle_valid_until_min ao expires_at do código."""
    versions = _resolved_versions_map(pack)
    if not versions:
        return
    pack_valid = _pack_bundle_valid_until(pack)
    for school_id, sync_version in versions.items():
        _align_generation_to_pack_expiry(school_id, sync_version, pack_valid)

    scope = dict(pack.scope_json or {})
    internal = dict(scope.get("_resolved") or {})
    internal["bundle_valid_until_min"] = pack_valid.isoformat() + "Z"
    scope["_resolved"] = internal
    pack.scope_json = scope
    flag_modified(pack, "scope_json")
    db.session.flush()


def _bundle_versions_from_pack(
    pack: MobileOfflinePackCode,
) -> Tuple[Dict[str, int], datetime]:
    internal = (pack.scope_json or {}).get("_resolved") or {}
    versions_raw = internal.get("sync_bundle_version_by_school")
    raw_min = internal.get("bundle_valid_until_min")
    if not isinstance(versions_raw, dict) or not versions_raw or not raw_min:
        raise ValueError(
            "baixe a página 1 deste código neste dispositivo antes das demais páginas"
        )
    versions = {str(k): int(v) for k, v in versions_raw.items()}
    return versions, _parse_iso_naive(raw_min)


def _ensure_pack_bundle_versions(
    pack: MobileOfflinePackCode, school_ids_for_bundle: Set[str]
) -> Tuple[Dict[str, int], datetime]:
    """
    Garante mobile_sync_bundle_generation para cada escola do pacote e grava
    versões em scope_json._resolved. Escolas novas recebem nova geração; escolas
    já mapeadas reutilizam a versão em cache.

    bundle_valid_until de cada geração e bundle_valid_until_min do pacote seguem
    pack.expires_at (validade do código), não MOBILE_BUNDLE_TTL_HOURS.
    """
    pack_valid = _pack_bundle_valid_until(pack)
    scope = dict(pack.scope_json or {})
    internal = dict(scope.get("_resolved") or {})
    existing = internal.get("sync_bundle_version_by_school")
    versions: Dict[str, int] = {}
    if isinstance(existing, dict) and existing:
        versions = {str(k): int(v) for k, v in existing.items()}

    for sch_id in sorted(school_ids_for_bundle):
        key = str(sch_id)
        if key in versions:
            continue
        v, _, _ = ensure_bundle_generation(
            sch_id,
            None,
            True,
            1,
            bundle_valid_until=pack_valid,
        )
        versions[key] = int(v)

    for key, ver in versions.items():
        _align_generation_to_pack_expiry(key, ver, pack_valid)

    internal["sync_bundle_version_by_school"] = versions
    internal["bundle_valid_until_min"] = pack_valid.isoformat() + "Z"
    scope["_resolved"] = internal
    pack.scope_json = scope
    flag_modified(pack, "scope_json")
    db.session.flush()
    return versions, pack_valid


_MAX_TTL_HOURS = 24 * 14
_DEFAULT_TTL_HOURS = 48


def _parse_iso_naive(raw: str) -> datetime:
    """Parse ISO 8601 para datetime naive UTC (aceita Z e offsets)."""
    s = (raw or "").strip()
    if not s:
        raise ValueError("datetime ISO vazio")
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _resolve_pack_expires_at(
    *,
    expires_at: Optional[Any] = None,
    ttl_hours: Optional[int] = None,
    default_ttl_hours: Optional[int] = None,
) -> Optional[datetime]:
    """
    Resolve validade do pacote.
    Preferência: expires_at > ttl_hours > default_ttl_hours.
    Retorna None se nenhum for informado (update sem alterar validade).
    """
    now = datetime.utcnow()
    max_until = now + timedelta(hours=_MAX_TTL_HOURS)

    if expires_at is not None and expires_at != "":
        if isinstance(expires_at, datetime):
            dt = expires_at
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        elif isinstance(expires_at, str):
            try:
                dt = _parse_iso_naive(expires_at)
            except (TypeError, ValueError) as e:
                raise ValueError(f"expires_at inválido: {e}") from e
        else:
            raise ValueError("expires_at deve ser string ISO 8601")
        if dt <= now:
            raise ValueError("expires_at deve ser posterior ao momento atual")
        if dt > max_until:
            raise ValueError(
                "expires_at não pode ultrapassar 14 dias a partir de agora"
            )
        return dt

    if ttl_hours is not None:
        if ttl_hours < 1 or ttl_hours > _MAX_TTL_HOURS:
            raise ValueError("ttl_hours deve estar entre 1 e 336")
        return now + timedelta(hours=ttl_hours)

    if default_ttl_hours is not None:
        if default_ttl_hours < 1 or default_ttl_hours > _MAX_TTL_HOURS:
            raise ValueError("ttl_hours deve estar entre 1 e 336")
        return now + timedelta(hours=default_ttl_hours)

    return None


def register_offline_pack(
    *,
    city_id: str,
    created_by_user_id: str,
    scope: Dict[str, Any],
    max_redemptions: int,
    ttl_hours: Optional[int] = None,
    expires_at: Optional[Any] = None,
) -> Tuple[str, MobileOfflinePackCode]:
    """
    Gera código único, persiste hash e escopo. Retorna (código formatado, modelo).

    Validade: preferir expires_at (ISO); senão ttl_hours; senão default 48h.
    """
    resolved_expires = _resolve_pack_expires_at(
        expires_at=expires_at,
        ttl_hours=ttl_hours,
        default_ttl_hours=(
            _DEFAULT_TTL_HOURS
            if expires_at is None and ttl_hours is None
            else None
        ),
    )
    if resolved_expires is None:
        raise ValueError("informe expires_at ou ttl_hours")
    if max_redemptions < 1 or max_redemptions > 10_000:
        raise ValueError("max_redemptions inválido")

    resolve_school_ids(city_id, scope)

    plain = None
    lookup_key = None
    formatted = None
    for _ in range(24):
        candidate = generate_activation_code()
        norm = "".join(c for c in candidate if c in _CODE_ALPHABET)
        if len(norm) != 12:
            continue
        key = registry_lookup_key(norm)
        if MobileOfflinePackCode.query.filter_by(code_hash=key).first():
            continue
        if MobileOfflinePackCode.query.filter_by(activation_code=format_code(norm)).first():
            continue
        if MobileOfflinePackRegistry.query.filter_by(code_hash=key).first():
            continue
        if MobileOfflinePackRegistry.query.filter_by(code_hash=hash_code(norm)).first():
            continue
        plain = norm
        lookup_key = key
        formatted = format_code(norm)
        break
    if not plain or not lookup_key or not formatted:
        raise RuntimeError("não foi possível gerar código único; tente novamente")

    row = MobileOfflinePackCode(
        activation_code=formatted,
        code_hash=lookup_key,
        scope_json=dict(scope),
        created_by_user_id=created_by_user_id,
        expires_at=resolved_expires,
        max_redemptions=max_redemptions,
    )
    db.session.add(row)
    db.session.flush()
    ensure_registry_row(city_id, row.id, plain)
    return formatted, row


def update_offline_pack(
    *,
    pack: MobileOfflinePackCode,
    city_id: str,
    scope: Optional[Dict[str, Any]] = None,
    ttl_hours: Optional[int] = None,
    expires_at: Optional[Any] = None,
    max_redemptions: Optional[int] = None,
) -> MobileOfflinePackCode:
    """Atualiza escopo e/ou metadados; invalida cache de bundle para novo resgate."""
    if pack.revoked_at:
        raise ValueError("código revogado")
    if (
        pack.expires_at < datetime.utcnow()
        and ttl_hours is None
        and (expires_at is None or expires_at == "")
    ):
        raise ValueError(
            "código expirado; informe expires_at ou ttl_hours para renovar validade"
        )

    if scope is not None:
        resolve_school_ids(city_id, scope)
        pack.scope_json = dict(scope)
        flag_modified(pack, "scope_json")
        invalidate_pack_bundle_cache(pack)

    resolved_expires = _resolve_pack_expires_at(
        expires_at=expires_at,
        ttl_hours=ttl_hours,
    )
    if resolved_expires is not None:
        pack.expires_at = resolved_expires
        _sync_cached_pack_generations_to_pack_expiry(pack)

    if max_redemptions is not None:
        if max_redemptions < 1 or max_redemptions > 10_000:
            raise ValueError("max_redemptions inválido")
        redeemed = _count_devices(pack.id)
        if max_redemptions < redeemed:
            raise ValueError(
                f"max_redemptions não pode ser menor que dispositivos já resgatados ({redeemed})"
            )
        pack.max_redemptions = max_redemptions

    db.session.flush()
    return pack


def list_offline_packs(*, include_expired: bool = False) -> List[MobileOfflinePackCode]:
    q = MobileOfflinePackCode.query.filter(MobileOfflinePackCode.revoked_at.is_(None))
    if not include_expired:
        q = q.filter(MobileOfflinePackCode.expires_at >= datetime.utcnow())
    return q.order_by(MobileOfflinePackCode.created_at.desc()).all()


def get_offline_pack_by_id(pack_id: str) -> Optional[MobileOfflinePackCode]:
    try:
        import uuid as _uuid

        pid = _uuid.UUID(str(pack_id))
    except (TypeError, ValueError):
        return None
    return MobileOfflinePackCode.query.get(pid)


_BULK_DELETE_MAX = 200


def _remove_pack_registry_entries(pack: MobileOfflinePackCode) -> None:
    """Remove linha em public.mobile_offline_pack_registry (resgate deixa de funcionar)."""
    MobileOfflinePackRegistry.query.filter_by(pack_id=pack.id).delete(
        synchronize_session=False
    )
    if pack.code_hash:
        MobileOfflinePackRegistry.query.filter_by(code_hash=pack.code_hash).delete(
            synchronize_session=False
        )


def delete_offline_pack(pack: MobileOfflinePackCode) -> None:
    """Exclui pacote no tenant; dispositivos resgatados em cascade."""
    _remove_pack_registry_entries(pack)
    db.session.delete(pack)
    db.session.flush()


def delete_offline_packs_bulk(
    offline_pack_ids: List[str], current_user: Dict[str, Any]
) -> Dict[str, List[str]]:
    """
    Exclui vários pacotes. Retorna ids apagados, não encontrados e sem permissão.
    """
    if not offline_pack_ids:
        raise ValueError("offline_pack_ids não pode ser vazio")
    if len(offline_pack_ids) > _BULK_DELETE_MAX:
        raise ValueError(f"máximo de {_BULK_DELETE_MAX} ids por requisição")

    deleted: List[str] = []
    not_found: List[str] = []
    forbidden: List[str] = []
    seen: Set[str] = set()

    for raw_id in offline_pack_ids:
        pid = str(raw_id).strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        pack = get_offline_pack_by_id(pid)
        if not pack:
            not_found.append(pid)
            continue
        if not can_manage_offline_pack(pack, current_user):
            forbidden.append(pid)
            continue
        delete_offline_pack(pack)
        deleted.append(pid)

    return {"deleted": deleted, "not_found": not_found, "forbidden": forbidden}


def _count_devices(pack_id) -> int:
    return MobileOfflinePackRedeemDevice.query.filter_by(pack_id=pack_id).count()


def _reserve_device_slot(pack: MobileOfflinePackCode, device_id: str) -> None:
    existing = MobileOfflinePackRedeemDevice.query.filter_by(
        pack_id=pack.id, device_id=device_id
    ).first()
    if existing:
        return
    if _count_devices(pack.id) >= pack.max_redemptions:
        raise PermissionError(
            "limite de dispositivos para este código foi atingido"
        )
    db.session.add(
        MobileOfflinePackRedeemDevice(pack_id=pack.id, device_id=device_id)
    )
    db.session.flush()


def redeem_offline_pack_page(
    *,
    pack: MobileOfflinePackCode,
    device_id: str,
    page: int,
    page_size: int,
    city_id: str,
) -> Dict[str, Any]:
    """Monta uma página do payload de download (alunos paginados; meta completa na pág. 1)."""
    if page < 1 or page_size < 1 or page_size > 200:
        raise ValueError("page >= 1 e 1 <= page_size <= 200")

    now = datetime.utcnow()
    if pack.revoked_at:
        raise ValueError("código revogado")
    if pack.expires_at < now:
        raise ValueError("código expirado")

    include_full = page == 1
    user_sc = user_scope_persisted(pack)

    if include_full:
        school_ids = resolve_school_ids(city_id, user_sc)
        test_ids = _optional_id_set("test_ids", user_sc)
        class_ids = _optional_id_set("class_ids", user_sc)
        student_ids = _optional_id_set("student_ids", user_sc)
        gabarito_ids = _optional_id_set("gabarito_ids", user_sc)
        form_ids = _optional_id_set("form_ids", user_sc)
        pack_year = pack_scope_year(user_sc)

        logger.info(
            f"[OFFLINE-PACK-REDEEM] Filtros aplicados: "
            f"schools={len(school_ids)} tests={len(test_ids) if test_ids else 0} "
            f"classes={len(class_ids) if class_ids else 0} gabaritos={len(gabarito_ids) if gabarito_ids else 0} "
            f"forms={len(form_ids) if form_ids else 0} ano={pack_year}"
        )

        (
            tests_map,
            links,
            gabaritos_map,
            gabarito_links,
            forms_map,
            student_form_links,
            user_form_links,
        ) = collect_filtered_scope(
            school_ids, test_ids, class_ids, student_ids, gabarito_ids, form_ids, year=pack_year
        )

        logger.info(
            f"[OFFLINE-PACK-REDEEM] Resultado: "
            f"tests={len(tests_map)} test_links={len(links)} "
            f"gabaritos={len(gabaritos_map)} gabarito_links={len(gabarito_links)} "
            f"forms={len(forms_map)} student_form_links={len(student_form_links)} "
            f"user_form_links={len(user_form_links)}"
        )

        student_keys = redeem_student_keys(
            school_ids,
            links,
            gabarito_links,
            student_form_links,
            class_ids,
            student_ids,
        )
        schools_touched = _schools_touched_from_links(links, school_ids) | {
            str(school_id) for school_id in school_ids
        }

        _reserve_device_slot(pack, device_id)
        versions, valid_min = _ensure_pack_bundle_versions(pack, schools_touched)
        _cache_redeem_student_ids(pack, student_keys)

        tests_payload, content_versions, questions_by_test = (
            build_tests_questions_payload(tests_map)
        )
        form_content_versions = build_forms_content_versions(forms_map)
        links_out = []
        for a, b in links:
            item = {"student_id": a, "test_id": b}
            try:
                from app.models.testApplication import TestApplication

                cycle = TestApplication.query.filter_by(test_id=str(b), year=int(pack_year)).first()
                if cycle is None:
                    student = Student.query.get(a)
                    from app.services.application_cycle_service import resolve_student_application

                    cycle, _ct, _ol = (
                        resolve_student_application(student, b) if student else (None, None, None)
                    )
                if cycle is not None:
                    item["application_id"] = cycle.id
                    item["year"] = cycle.year
            except Exception:
                pass
            links_out.append(item)
        gabarito_links_out = [{"student_id": a, "gabarito_id": b} for a, b in gabarito_links]
        student_form_links_out = [{"student_id": a, "form_id": b} for a, b in student_form_links]
        user_form_links_out = [{"user_id": a, "form_id": b} for a, b in user_form_links]
        aplicadores_payload = collect_aplicadores_for_city(city_id)
    else:
        if not MobileOfflinePackRedeemDevice.query.filter_by(
            pack_id=pack.id, device_id=device_id
        ).first():
            raise ValueError(
                "baixe a página 1 deste código neste dispositivo antes das demais páginas"
            )

        student_keys = _cached_redeem_student_ids(pack)
        if student_keys is None:
            school_ids = resolve_school_ids(city_id, user_sc)
            test_ids = _optional_id_set("test_ids", user_sc)
            class_ids = _optional_id_set("class_ids", user_sc)
            student_ids = _optional_id_set("student_ids", user_sc)
            gabarito_ids = _optional_id_set("gabarito_ids", user_sc)
            form_ids = _optional_id_set("form_ids", user_sc)
            pack_year = pack_scope_year(user_sc)
            (
                _,
                links,
                _,
                gabarito_links,
                _,
                student_form_links,
                _,
            ) = collect_filtered_scope(
                school_ids, test_ids, class_ids, student_ids, gabarito_ids, form_ids, year=pack_year
            )
            student_keys = redeem_student_keys(
                school_ids,
                links,
                gabarito_links,
                student_form_links,
                class_ids,
                student_ids,
            )

        versions, valid_min = _bundle_versions_from_pack(pack)
        tests_payload = {}
        content_versions = {}
        questions_by_test = {}
        links_out = []
        gabarito_links_out = []
        gabaritos_map = {}
        forms_map = {}
        student_form_links_out = []
        user_form_links_out = {}
        form_content_versions = {}
        aplicadores_payload = []

    if student_keys:
        eligible_query = student_bundle_query_options(
            Student.query.filter(Student.id.in_(student_keys))
        )
    else:
        eligible_query = student_bundle_query_options(
            Student.query.filter(sa_false())
        )
    eligible_query = eligible_query.order_by(
        Student.school_id.asc(), Student.name.asc()
    )
    total_students = eligible_query.count()
    total_pages = max(1, (total_students + page_size - 1) // page_size)
    rows = eligible_query.offset((page - 1) * page_size).limit(page_size).all()
    students_payload = [serialize_student_for_bundle(s) for s in rows]

    sync_single: Optional[int] = None
    if len(versions) == 1:
        sync_single = int(next(iter(versions.values())))

    body: Dict[str, Any] = {
        "api_contract_version": "1.1",
        "city_id": city_id,
        "offline_pack_id": str(pack.id),
        "bundle_valid_until": valid_min.isoformat() + "Z",
        "sync_bundle_version_by_school": versions,
        "sync_bundle_version": sync_single,
        "page": page,
        "page_size": page_size,
        "total_students": total_students,
        "total_pages": total_pages,
        "unchanged": False,
        "students": students_payload,
        "aplicadores": aplicadores_payload,
        "student_test_links": links_out if include_full else [],
        "tests": tests_payload if include_full else {},
        "questions_by_test": questions_by_test if include_full else {},
        "test_content_version": content_versions if include_full else {},
        "answer_sheet_gabaritos": gabaritos_map if include_full else {},
        "student_gabarito_links": gabarito_links_out if include_full else {},
        "socioeconomic_forms": forms_map if include_full else {},
        "student_form_links": student_form_links_out if include_full else [],
        "user_form_links": user_form_links_out if include_full else [],
        "form_content_version": form_content_versions if include_full else {},
        "warnings": (
            form_bundle_school_warnings_for_scope(city_id, user_sc)
            if include_full
            else []
        ),
    }
    if not include_full:
        body["includes_full_payload"] = False
    return body


def find_registry_by_normalized(normalized: str) -> Optional[MobileOfflinePackRegistry]:
    key = registry_lookup_key(normalized)
    reg = MobileOfflinePackRegistry.query.filter_by(code_hash=key).first()
    if reg:
        return reg
    return MobileOfflinePackRegistry.query.filter_by(
        code_hash=hash_code(normalized)
    ).first()


def find_pack_by_code_normalized(normalized: str) -> MobileOfflinePackCode:
    reg = find_registry_by_normalized(normalized)
    if reg:
        pack = MobileOfflinePackCode.query.get(reg.pack_id)
        if pack:
            return pack
    key = registry_lookup_key(normalized)
    row = MobileOfflinePackCode.query.filter_by(code_hash=key).first()
    if not row:
        row = MobileOfflinePackCode.query.filter_by(code_hash=hash_code(normalized)).first()
    if not row:
        formatted = format_code(normalized)
        row = MobileOfflinePackCode.query.filter_by(activation_code=formatted).first()
    if not row:
        raise ValueError("código não encontrado")
    return row
