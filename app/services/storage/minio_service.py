# -*- coding: utf-8 -*-
"""
Serviço genérico para interação com MinIO (S3-compatible storage)
Suporta múltiplos tipos de arquivos: PDFs, imagens, logos, etc.
"""

import os
import logging
from datetime import timedelta
from typing import Optional, Dict, List
from minio import Minio
from minio.error import S3Error
from io import BytesIO

logger = logging.getLogger(__name__)


class MinIOService:
    """
    Serviço para upload/download de arquivos no MinIO
    Suporta múltiplos buckets e tipos de arquivo
    """
    
    # Mapeamento de extensões para MIME types
    MIME_TYPES = {
        'pdf': 'application/pdf',
        'zip': 'application/zip',
        'png': 'image/png',
        'jpg': 'image/jpeg',
        'jpeg': 'image/jpeg',
        'gif': 'image/gif',
        'webp': 'image/webp',
        'svg': 'image/svg+xml',
        'json': 'application/json',
        'txt': 'text/plain',
    }
    
    # Buckets disponíveis
    BUCKETS = {
        'ANSWER_SHEETS': 'answer-sheets',
        'PHYSICAL_TESTS': 'physical-tests',
        'SOCIOECONOMIC_FORMS': 'socioeconomic-forms',
        'MUNICIPALITY_LOGOS': 'municipality-logos',
        'SCHOOL_LOGOS': 'school-logos',
        'QUESTION_IMAGES': 'question-images',
        'CERTIFICATE_TEMPLATES': 'certificate-templates',
        'COVER_TEMPLATES': 'cover-templates',
        'USER_UPLOADS': 'user-uploads',
        'PLAY_TV_RESOURCES': 'play-tv-resources',
        'AFIRME_READING_AUDIO': 'afirme-reading-audio',
        'AO_VIVO': 'ao-vivo',
    }
    
    def __init__(self):
        self.endpoint = os.getenv('MINIO_ENDPOINT', 'minio-server:9000')
        self.access_key = os.getenv('MINIO_ACCESS_KEY', 'minioadmin')
        self.secret_key = os.getenv('MINIO_SECRET_KEY', 'minioadmin123')
        
        # 🔒 FORÇAR HTTP para comunicação interna entre containers
        # Se endpoint contém 'minio-server' ou 'localhost', sempre usar HTTP
        is_internal = 'minio-server' in self.endpoint or 'localhost' in self.endpoint
        if is_internal:
            self.secure = False
            logger.info(f"🔒 Endpoint interno detectado ({self.endpoint}), forçando secure=False")
        else:
            # Para endpoints externos, respeitar variável de ambiente
            self.secure = os.getenv('MINIO_SECURE', 'false').lower() == 'true'
        
        # URL pública (se houver nginx/proxy na frente)
        self.public_endpoint = os.getenv('MINIO_ENDPOINT_PUBLIC', f"http://{self.endpoint}")
        
        # ========================================================================
        # CLIENT INTERNO: Para operações diretas (upload, download, delete, list)
        # ========================================================================
        # Usa endpoint interno (minio-server:9000) para comunicação entre containers
        # Isso evita dependência do tunnel Cloudflare para operações internas,
        # melhora latência e reduz risco se o tunnel cair.
        self.client = Minio(
            self.endpoint,
            access_key=self.access_key,
            secret_key=self.secret_key,
            secure=self.secure
        )
        
        # ========================================================================
        # CLIENT PÚBLICO: APENAS para geração de URLs pré-assinadas
        # ========================================================================
        # ⚠️ REGRA CRÍTICA: URLs pré-assinadas S3 incluem o hostname na assinatura
        # e NÃO PODEM ser alteradas após a geração. Qualquer modificação da URL
        # (incluindo substituição de hostname) invalida a assinatura e resulta em
        # erro SignatureDoesNotMatch.
        #
        # Por isso, este client usa diretamente o domínio público (files.afirmeplay.com.br)
        # para que a URL gerada já contenha o hostname correto na assinatura.
        #
        # Formato da URL gerada (path-style, compatível com Cloudflare Tunnel):
        # https://files.afirmeplay.com.br/answer-sheets/gabaritos/.../cartoes.zip?X-Amz-Signature=...
        #
        # NÃO usar virtual-host-style (bucket.subdominio) - Cloudflare Tunnel requer path-style.
        public_endpoint = 'files.afirmeplay.com.br'
        self.public_client = Minio(
            public_endpoint,
            access_key=self.access_key,
            secret_key=self.secret_key,
            secure=True  # HTTPS obrigatório para domínio público
        )
        
        logger.info(f"✅ MinIO client interno inicializado: {self.endpoint} (secure={self.secure})")
        logger.info(f"✅ MinIO client público inicializado: {public_endpoint} (secure=True, apenas presigned URLs)")
    
    def _get_content_type(self, file_path: str) -> str:
        """Detecta MIME type baseado na extensão do arquivo"""
        ext = file_path.split('.')[-1].lower()
        return self.MIME_TYPES.get(ext, 'application/octet-stream')

    def _ensure_bucket(self, bucket_name: str) -> bool:
        """
        Garante que o bucket existe no MinIO (cria se necessário).
        Usado por upload_file / upload_from_path e evita NoSuchBucket.
        """
        try:
            if self.client.bucket_exists(bucket_name):
                return True
            self.client.make_bucket(bucket_name)
            logger.info("✅ Bucket MinIO criado automaticamente: %s", bucket_name)
            return True
        except S3Error as e:
            code = getattr(e, "code", "") or ""
            if code in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                return True
            if self.client.bucket_exists(bucket_name):
                return True
            logger.error(
                "❌ Erro ao garantir bucket MinIO %s: %s",
                bucket_name,
                e,
                exc_info=True,
            )
            return False

    def upload_file(
        self, 
        bucket_name: str, 
        object_name: str, 
        data: bytes,
        content_type: Optional[str] = None,
        metadata: Optional[Dict] = None
    ) -> Optional[Dict[str, str]]:
        """
        Upload genérico de arquivo para MinIO
        
        Args:
            bucket_name: Nome do bucket (use self.BUCKETS)
            object_name: Caminho/nome do arquivo no bucket
            data: Dados binários do arquivo
            content_type: MIME type (auto-detectado se None)
            metadata: Metadados opcionais
        
        Returns:
            Dict com 'url', 'object_name', 'bucket' e 'size' ou None se falhar
            NÃO lança exceção - retorna None para permitir tratamento não crítico
        """
        try:
            if not self._ensure_bucket(bucket_name):
                return None
            if content_type is None:
                content_type = self._get_content_type(object_name)

            self.client.put_object(
                bucket_name,
                object_name,
                data=BytesIO(data),
                length=len(data),
                content_type=content_type,
                metadata=metadata or {}
            )
            
            url = f"{self.public_endpoint}/{bucket_name}/{object_name}"
            logger.info(f"✅ Arquivo enviado para MinIO: {url}")
            
            return {
                'url': url,
                'object_name': object_name,
                'bucket': bucket_name,
                'size': len(data)
            }
            
        except (S3Error, Exception) as e:
            logger.error(f"❌ Erro ao enviar arquivo para MinIO: {str(e)}", exc_info=True)
            # NÃO fazer raise - retornar None para permitir tratamento não crítico
            return None
    
    def upload_from_path(
        self, 
        bucket_name: str, 
        object_name: str, 
        file_path: str
    ) -> Optional[Dict[str, str]]:
        """
        Upload de arquivo a partir de caminho no filesystem
        
        Returns:
            Dict com informações do upload ou None se falhar
            NÃO lança exceção - retorna None para permitir tratamento não crítico
        """
        try:
            if not self._ensure_bucket(bucket_name):
                return None
            content_type = self._get_content_type(file_path)

            self.client.fput_object(
                bucket_name,
                object_name,
                file_path,
                content_type=content_type
            )
            
            # Obter tamanho do arquivo
            file_size = os.path.getsize(file_path)
            
            url = f"{self.public_endpoint}/{bucket_name}/{object_name}"
            logger.info(f"✅ Arquivo enviado para MinIO: {url}")
            
            return {
                'url': url,
                'object_name': object_name,
                'bucket': bucket_name,
                'size': file_size
            }
            
        except (S3Error, Exception) as e:
            logger.error(f"❌ Erro ao enviar arquivo para MinIO: {str(e)}", exc_info=True)
            # NÃO fazer raise - retornar None para permitir tratamento não crítico
            return None
    
    def get_presigned_url(
        self, 
        bucket_name: str, 
        object_name: str,
        expires: timedelta = timedelta(hours=1)
    ) -> str:
        """
        Gera URL pré-assinada para download temporário
        
        ⚠️ IMPORTANTE: Usa public_client diretamente para garantir que o hostname
        correto (files.afirmeplay.com.br) esteja presente na assinatura S3.
        
        URLs pré-assinadas S3 incluem o hostname no cálculo da assinatura e NÃO PODEM
        ser modificadas após a geração. Qualquer alteração (incluindo substituição de
        hostname) invalida a assinatura e resulta em erro SignatureDoesNotMatch.
        
        Args:
            bucket_name: Nome do bucket
            object_name: Nome do objeto
            expires: Tempo de expiração (padrão: 1 hora)
        
        Returns:
            URL pré-assinada para download no formato path-style:
            https://files.afirmeplay.com.br/{bucket_name}/{object_name}?X-Amz-Signature=...
            
            A URL é gerada diretamente com o hostname público e NÃO é modificada.
        
        Raises:
            S3Error: Se houver erro ao gerar a URL pré-assinada
        """
        try:
            # Usar public_client diretamente - NÃO modificar a URL depois
            # O hostname (files.afirmeplay.com.br) já está correto na assinatura
            url = self.public_client.presigned_get_object(
                bucket_name,
                object_name,
                expires=expires
            )
            
            logger.info(f"✅ URL pré-assinada gerada (válida por {expires}): {url[:100]}...")
            return url
            
        except S3Error as e:
            logger.error(f"❌ Erro ao gerar URL pré-assinada: {str(e)}")
            raise
    
    def download_file(self, bucket_name: str, object_name: str) -> bytes:
        """Download de arquivo do MinIO como bytes"""
        try:
            response = self.client.get_object(bucket_name, object_name)
            data = response.read()
            response.close()
            response.release_conn()
            
            logger.info(f"✅ Arquivo baixado do MinIO: {bucket_name}/{object_name}")
            return data
            
        except S3Error as e:
            logger.error(f"❌ Erro ao baixar arquivo: {str(e)}")
            raise
    
    def delete_file(self, bucket_name: str, object_name: str) -> bool:
        """Deleta um arquivo do MinIO"""
        try:
            self.client.remove_object(bucket_name, object_name)
            logger.info(f"✅ Arquivo deletado: {bucket_name}/{object_name}")
            return True
            
        except S3Error as e:
            logger.error(f"❌ Erro ao deletar arquivo: {str(e)}")
            return False
    
    def list_files(self, bucket_name: str, prefix: str = '') -> List[str]:
        """Lista arquivos no bucket"""
        try:
            objects = self.client.list_objects(bucket_name, prefix=prefix, recursive=True)
            return [obj.object_name for obj in objects]
            
        except S3Error as e:
            logger.error(f"❌ Erro ao listar arquivos: {str(e)}")
            return []
    
    def file_exists(self, bucket_name: str, object_name: str) -> bool:
        """Verifica se um arquivo existe no MinIO"""
        try:
            self.client.stat_object(bucket_name, object_name)
            return True
        except S3Error:
            return False
    
    # ========================================================================
    # MÉTODOS ESPECÍFICOS PARA CADA TIPO DE ARQUIVO
    # ========================================================================
    
    def upload_answer_sheet_zip(self, gabarito_id: str, zip_data: bytes) -> Optional[Dict[str, str]]:
        """
        Upload de ZIP de cartões de resposta
        
        Args:
            gabarito_id: ID do gabarito
            zip_data: Dados binários do ZIP
        
        Returns:
            Dict com informações do upload ou None se falhar
        """
        object_name = f"gabaritos/{gabarito_id}/cartoes.zip"
        try:
            from app.services.application_cycle_service import resolve_answer_sheet_application

            sheet = resolve_answer_sheet_application(gabarito_id, create_if_missing=True)
            if sheet is not None:
                object_name = f"gabaritos/{gabarito_id}/{sheet.id}/cartoes.zip"
        except Exception:
            pass
        return self.upload_file(
            bucket_name=self.BUCKETS['ANSWER_SHEETS'],
            object_name=object_name,
            data=zip_data,
            content_type='application/zip'
        )
    
    def upload_physical_test_zip(self, test_id: str, zip_data: bytes) -> Optional[Dict[str, str]]:
        """
        Upload de ZIP de provas físicas
        
        Args:
            test_id: ID da prova
            zip_data: Dados binários do ZIP
        
        Returns:
            Dict com informações do upload ou None se falhar
        """
        object_name = f"{test_id}/all_forms.zip"
        try:
            from app.services.application_cycle_service import (
                get_or_create_test_application,
                resolve_apply_year,
            )

            cycle, _ = get_or_create_test_application(str(test_id), resolve_apply_year({}))
            object_name = f"{test_id}/{cycle.id}/all_forms.zip"
        except Exception:
            pass
        return self.upload_file(
            bucket_name=self.BUCKETS['PHYSICAL_TESTS'],
            object_name=object_name,
            data=zip_data,
            content_type='application/zip'
        )
    
    def upload_municipality_logo(self, city_id: str, image_data: bytes, extension: str = 'png') -> Dict[str, str]:
        """
        Upload de logo de município
        
        Args:
            city_id: ID da cidade
            image_data: Dados binários da imagem
            extension: Extensão do arquivo (padrão: png)
        
        Returns:
            Dict com informações do upload
        """
        object_name = f"{city_id}.{extension}"
        return self.upload_file(
            bucket_name=self.BUCKETS['MUNICIPALITY_LOGOS'],
            object_name=object_name,
            data=image_data
        )
    
    def upload_school_logo(self, school_id: str, image_data: bytes, extension: str = 'png') -> Dict[str, str]:
        """
        Upload de logo de escola
        
        Args:
            school_id: ID da escola
            image_data: Dados binários da imagem
            extension: Extensão do arquivo (padrão: png)
        
        Returns:
            Dict com informações do upload
        """
        object_name = f"{school_id}.{extension}"
        return self.upload_file(
            bucket_name=self.BUCKETS['SCHOOL_LOGOS'],
            object_name=object_name,
            data=image_data
        )
    
    def upload_question_image(self, question_id: str, image_data: bytes, image_name: str) -> Optional[Dict[str, str]]:
        """
        Upload de imagem de questão.
        Garante que o bucket question-images existe antes do upload.
        
        Args:
            question_id: ID da questão
            image_data: Dados binários da imagem
            image_name: Nome do arquivo da imagem (ex: {image_id}.png)
        
        Returns:
            Dict com url, object_name, bucket, size ou None se falhar
        """
        bucket_name = self.BUCKETS['QUESTION_IMAGES']
        object_name = f"{question_id}/{image_name}"
        return self.upload_file(
            bucket_name=bucket_name,
            object_name=object_name,
            data=image_data
        )

    def upload_certificate_template_image(
        self,
        evaluation_id: str,
        role: str,
        image_data: bytes,
        extension: str,
    ) -> Optional[Dict[str, str]]:
        """
        Upload de imagem de template de certificado (logo ou assinatura).
        Usa evaluation_id no path (um template por avaliação); sobrescreve
        o mesmo arquivo ao reenviar.

        Args:
            evaluation_id: ID da avaliação (test.id)
            role: 'logo' ou 'signature'
            image_data: bytes da imagem
            extension: extensão sem ponto (ex.: jpg, png)

        Returns:
            Dict com url, object_name, bucket, size ou None se falhar
        """
        bucket_name = self.BUCKETS['CERTIFICATE_TEMPLATES']
        ext = (extension or "png").lstrip(".").lower()
        safe_role = role if role in ("logo", "signature") else "logo"
        object_name = f"{evaluation_id}/{safe_role}.{ext}"
        return self.upload_file(
            bucket_name=bucket_name,
            object_name=object_name,
            data=image_data,
        )

    def ensure_municipality_logos_bucket(self) -> bool:
        """Garante que o bucket de logos/branding municipal existe."""
        bucket_name = self.BUCKETS['MUNICIPALITY_LOGOS']
        try:
            if not self.client.bucket_exists(bucket_name):
                self.client.make_bucket(bucket_name)
                logger.info(f"✅ Bucket '{bucket_name}' criado automaticamente")
            return True
        except S3Error as e:
            logger.error(f"❌ Erro ao garantir bucket municipality-logos: {str(e)}")
            return False

    def upload_city_branding_file(
        self,
        city_id: str,
        relative_object_name: str,
        data: bytes,
        content_type: Optional[str] = None,
    ) -> Optional[Dict[str, str]]:
        """
        Upload de arquivo de branding municipal sob cities/{city_id}/...

        Args:
            city_id: UUID do município
            relative_object_name: caminho sem prefixo de cidade, ex. 'logo.png' ou 'letterhead.pdf'
            data: bytes do arquivo
            content_type: opcional
        """
        if not self.ensure_municipality_logos_bucket():
            return None
        object_name = f"cities/{city_id}/{relative_object_name.lstrip('/')}"
        return self.upload_file(
            bucket_name=self.BUCKETS['MUNICIPALITY_LOGOS'],
            object_name=object_name,
            data=data,
            content_type=content_type,
        )
