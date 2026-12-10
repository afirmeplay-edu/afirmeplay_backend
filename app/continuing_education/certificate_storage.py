# -*- coding: utf-8 -*-
"""Armazenamento (MinIO) dos arquivos de certificados de Formação Continuada."""
from __future__ import annotations

import logging
from typing import Iterable, Optional, Tuple

from app.services.storage.minio_service import MinIOService

logger = logging.getLogger(__name__)

# Bucket dedicado ao módulo (criado automaticamente pelo MinIOService).
CONTINUING_EDUCATION_BUCKET = "continuing-education"


class CertificateStorageError(RuntimeError):
    """Falha ao gravar ou ler arquivo de certificado no storage."""


def _client() -> MinIOService:
    return MinIOService()


def file_object_name(formation_id: str, side: str, file_id: str, extension: str) -> str:
    return f"formations/{formation_id}/files/{side}/{file_id}.{extension}"


def certificate_object_name(formation_id: str, certificate_id: str) -> str:
    return f"formations/{formation_id}/certificates/{certificate_id}.pdf"


def upload_bytes(bucket: str, object_name: str, data: bytes, content_type: str) -> Tuple[str, str]:
    result = _client().upload_file(bucket, object_name, data, content_type=content_type)
    if not result:
        raise CertificateStorageError("Não foi possível gravar o arquivo no armazenamento.")
    return bucket, object_name


def download_bytes(bucket: str, object_name: str) -> bytes:
    try:
        return _client().download_file(bucket, object_name)
    except Exception as exc:
        raise CertificateStorageError("Não foi possível ler o arquivo no armazenamento.") from exc


def delete_objects_best_effort(objects: Iterable[Tuple[Optional[str], Optional[str]]]) -> None:
    client: Optional[MinIOService] = None
    for bucket, object_name in objects:
        if not bucket or not object_name:
            continue
        try:
            if client is None:
                client = _client()
            client.delete_file(bucket, object_name)
        except Exception:  # pragma: no cover - limpeza não deve quebrar a operação
            logger.warning("Falha ao remover objeto %s/%s", bucket, object_name, exc_info=True)
