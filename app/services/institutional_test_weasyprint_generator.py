# -*- coding: utf-8 -*-
"""
Serviço para geração de PDFs de provas institucionais usando WeasyPrint + Jinja2
Permite uso completo de HTML e CSS sem as limitações do ReportLab
"""

from weasyprint import HTML, CSS
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from app.utils.render_math import render_math_in_html, render_math_in_text
from app.utils.pdf_question_image_optimizer import (
    ImageOptimizationStats,
    log_cover_optimization_summary,
    log_optimization_summary,
    optimize_base64_asset,
    optimize_html_data_uris,
    optimize_letterhead_image,
    optimize_logo_image,
)
from app.utils.pdf_question_image_layout import fit_questions_collection
from app.utils.afirme_cover_layout import (
    load_afirme_cover_layout,
    student_name_overlay_lines,
    student_overlay_coords_pt,
)
import os
import io
import base64
import logging
import json
import gc
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from PIL import Image as PILImage
from pypdf import PdfReader, PdfWriter

logger = logging.getLogger(__name__)


class InstitutionalTestWeasyPrintGenerator:
    """
    Gerador de PDFs para provas institucionais usando WeasyPrint + Jinja2
    Suporta HTML e CSS completos, sem limitações de atributos
    """

    def __init__(self):
        # Configurar Jinja2 para carregar templates
        template_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'templates')
        self.env = Environment(
            loader=FileSystemLoader(template_dir),
            autoescape=select_autoescape(['html', 'xml'])
        )

        # Adicionar filtros personalizados
        self.env.filters['safe'] = lambda x: x
        self._minio_service = None
        self._image_data_uri_cache: Dict[str, str] = {}

    def _get_minio_service(self):
        if self._minio_service is None:
            from app.services.storage.minio_service import MinIOService
            self._minio_service = MinIOService()
        return self._minio_service

    def _weasyprint_base_url(self) -> Optional[str]:
        """
        Retorna a base URL pública da API para resolver URLs relativas no WeasyPrint.
        
        CRÍTICO: Em produção, PUBLIC_API_BASE_URL DEVE estar configurada.
        Sem ela, imagens relativas (ex: ícones, assets) não serão resolvidas no PDF.
        """
        public_api_base_url = os.getenv("PUBLIC_API_BASE_URL")
        if not public_api_base_url:
            app_env = (os.getenv("APP_ENV") or "").lower()
            if app_env in ("development", "dev", "local"):
                public_api_base_url = "http://localhost:5000"
                logger.info(
                    "[PDF-GEN] Ambiente dev/local: usando fallback base_url=%s",
                    public_api_base_url
                )
            else:
                # PRODUÇÃO: PUBLIC_API_BASE_URL é OBRIGATÓRIA
                logger.error(
                    "[PDF-GEN] PUBLIC_API_BASE_URL não configurada em ambiente '%s'; "
                    "imagens relativas não serão resolvidas no PDF. "
                    "Configure a variável de ambiente PUBLIC_API_BASE_URL.",
                    app_env or "production"
                )
        return public_api_base_url

    def _get_afirme_cover_layout(self) -> Dict[str, Any]:
        return load_afirme_cover_layout()

    def _render_template(self, template_name: str, template_data: Dict[str, Any]) -> str:
        if 'afirme_cover_layout' not in template_data:
            template_data = {
                **template_data,
                'afirme_cover_layout': self._get_afirme_cover_layout(),
            }
        if 'header_font_bold_url' not in template_data:
            from app.services.cartao_resposta.header_label_metrics import header_font_template_vars
            template_data = {**template_data, **header_font_template_vars()}
        if 'id_grid_enabled' not in template_data:
            from app.config import Config
            template_data = {
                **template_data,
                'id_grid_enabled': bool(Config.ID_GRID_ENABLED),
            }
        template = self.env.get_template(template_name)
        return template.render(**template_data)

    def _html_to_pdf_bytes(self, html_content: str) -> bytes:
        pdf_buffer = io.BytesIO()
        base_url = self._weasyprint_base_url()
        if base_url:
            html_obj = HTML(string=html_content, base_url=base_url)
        else:
            html_obj = HTML(string=html_content)
        html_obj.write_pdf(pdf_buffer)
        pdf_buffer.seek(0)
        return pdf_buffer.read()

    def _inline_question_images_html(self, html: str, images_meta: Any) -> str:
        """
        Substitui <img src="/questions/<question_id>/images/<image_id>"> por data:...;base64,...
        Usa question.images (minio_bucket/minio_object_name) quando existir; senão fallback
        via MinIO com bucket question-images e object_name {question_id}/{image_id}.png

        Não otimiza rasters. A compressão/resize ocorre apenas em
        _optimize_question_images_for_questions_pdf(), no render das questões.
        """
        if not html or not isinstance(html, str):
            return html or ""

        import re
        def _sanitize_img_tag(img_tag_html: str) -> str:
            """
            Normaliza <img> vindo do editor para o PDF.
            
            DIFERENCIAÇÃO CRÍTICA:
            - Ícones inline (width/height <= 50px OU src contém /icons/): 
              preserva dimensões, adiciona classe 'icon-inline'
            - Imagens de conteúdo: remove dimensões para que CSS do template controle
            """
            if not img_tag_html:
                return img_tag_html

            # Extrair width/height originais dos atributos
            width_match = re.search(r'\bwidth\s*=\s*["\']?(\d+)', img_tag_html, re.IGNORECASE)
            height_match = re.search(r'\bheight\s*=\s*["\']?(\d+)', img_tag_html, re.IGNORECASE)
            
            # Extrair width/height do style inline
            style_match = re.search(r'\bstyle\s*=\s*["\']([^"\']*)["\']', img_tag_html, re.IGNORECASE)
            style_width = None
            style_height = None
            if style_match:
                style_content = style_match.group(1)
                style_width_match = re.search(r'\bwidth\s*:\s*(\d+)(?:px)?', style_content, re.IGNORECASE)
                style_height_match = re.search(r'\bheight\s*:\s*(\d+)(?:px)?', style_content, re.IGNORECASE)
                if style_width_match:
                    style_width = int(style_width_match.group(1))
                if style_height_match:
                    style_height = int(style_height_match.group(1))
            
            # Detectar se é ícone por dimensões
            is_icon = False
            if width_match or height_match or style_width or style_height:
                width = int(width_match.group(1)) if width_match else style_width
                height = int(height_match.group(1)) if height_match else style_height
                # Ícones são pequenos: width OU height <= 50px
                if (width and width <= 50) or (height and height <= 50):
                    is_icon = True
            
            # Detectar se é ícone por padrão de URL (fallback)
            if not is_icon:
                src_match = re.search(r'\bsrc\s*=\s*["\']([^"\']*)["\']', img_tag_html, re.IGNORECASE)
                if src_match:
                    src_url = src_match.group(1)
                    # Padrões comuns de ícones
                    if '/icons/' in src_url.lower() or '/icon/' in src_url.lower() or '/static/' in src_url.lower():
                        is_icon = True
            
            if is_icon:
                # Preservar dimensões e adicionar classe icon-inline
                if 'class=' not in img_tag_html:
                    img_tag_html = img_tag_html.replace('<img ', '<img class="icon-inline" ')
                else:
                    img_tag_html = re.sub(
                        r'class\s*=\s*["\']([^"\']*)["\']',
                        lambda m: f'class="{m.group(1)} icon-inline"',
                        img_tag_html,
                        count=1
                    )
                # NÃO remover width/height - preservar dimensões originais
                return img_tag_html
            
            # Imagens de conteúdo: remover dimensões (comportamento original)
            # Remove width/height como atributos (com ou sem aspas)
            img_tag_html = re.sub(r"""\s+\b(width|height)\b\s*=\s*(".*?"|'.*?'|[^\s>]+)""", "", img_tag_html, flags=re.IGNORECASE)

            # Remove width/height dentro do style inline, preservando outras regras
            def _strip_style(m: re.Match) -> str:
                quote = m.group(1)
                style = m.group(2) or ""
                # remove width/height: ...; (aceita com/sem ';' final)
                style = re.sub(r"""(^|;)\s*(width|height)\s*:\s*[^;]+""", "", style, flags=re.IGNORECASE)
                # normaliza separators e espaços
                style = re.sub(r"""\s*;\s*""", "; ", style).strip()
                style = style.strip("; ").strip()
                if not style:
                    return ""
                return f' style={quote}{style}{quote}'

            img_tag_html = re.sub(r"""\s+style\s*=\s*(")(.*?)\1""", _strip_style, img_tag_html, flags=re.IGNORECASE | re.DOTALL)
            img_tag_html = re.sub(r"""\s+style\s*=\s*(')(.*?)\1""", _strip_style, img_tag_html, flags=re.IGNORECASE | re.DOTALL)

            # Limpa espaços duplicados antes do fechamento
            img_tag_html = re.sub(r"""\s+>""", ">", img_tag_html)
            return img_tag_html

        # Captura tags <img ... src="/..." ...> (qualquer URL relativa)
        # Padrão expandido: captura URLs relativas genéricas, não só o padrão exato de UUID
        img_tag_pattern = re.compile(
            r"""<img\b[^>]*\bsrc\s*=\s*["'](/[^"']+)["'][^>]*>""",
            flags=re.IGNORECASE
        )

        by_id: Dict[str, Dict[str, Any]] = {}
        if isinstance(images_meta, list):
            for img in images_meta:
                if isinstance(img, dict) and img.get("id"):
                    by_id[str(img["id"])] = img

        def _replace(match: "re.Match"):
            img_tag = match.group(0)
            url_path = match.group(1)  # ex: /questions/.../images/... ou /static/icons/...
            
            # Estratégia 1: Padrão MinIO conhecido (/questions/<id>/images/<uuid>)
            question_img_match = re.match(r'/questions/([^/]+)/images/([a-fA-F0-9-]{36})', url_path)
            if question_img_match:
                question_id = question_img_match.group(1)
                image_id = question_img_match.group(2)
                meta = by_id.get(image_id)
                bucket = None
                object_name = None
                mime = "image/png"
                if meta:
                    bucket = meta.get("minio_bucket")
                    object_name = meta.get("minio_object_name")
                    mime = meta.get("type") or mime
                if not bucket or not object_name:
                    # Fallback: path padrão MinIO question-images/{question_id}/{image_id}.png
                    bucket = "question-images"
                    object_name = f"{question_id}/{image_id}.png"

                cache_key = f"{bucket}:{object_name}"
                cached = self._image_data_uri_cache.get(cache_key)
                if cached:
                    replaced = re.sub(
                        r"""\bsrc\s*=\s*["'][^"']*["']""",
                        f'src="{cached}"',
                        img_tag,
                        count=1,
                        flags=re.IGNORECASE
                    )
                    return _sanitize_img_tag(replaced)

                try:
                    data = self._get_minio_service().download_file(bucket, object_name)
                    if not data:
                        logger.warning(
                            "[PDF-IMAGE] MinIO download falhou para %s:%s",
                            bucket, object_name
                        )
                        return _sanitize_img_tag(img_tag)
                    b64 = base64.b64encode(data).decode("utf-8")
                    data_uri = f"data:{mime};base64,{b64}"
                    self._image_data_uri_cache[cache_key] = data_uri
                    replaced = re.sub(
                        r"""\bsrc\s*=\s*["'][^"']*["']""",
                        f'src="{data_uri}"',
                        img_tag,
                        count=1,
                        flags=re.IGNORECASE
                    )
                    return _sanitize_img_tag(replaced)
                except Exception as exc:
                    logger.warning(
                        "[PDF-IMAGE] Exceção MinIO para %s:%s - %s",
                        bucket, object_name, exc
                    )
                    # Continuar para tentar fallback HTTP
            
            # Estratégia 2: URL relativa genérica → requisição HTTP via PUBLIC_API_BASE_URL
            cache_key = f"url:{url_path}"
            cached = self._image_data_uri_cache.get(cache_key)
            if cached:
                replaced = re.sub(
                    r"""\bsrc\s*=\s*["'][^"']*["']""",
                    f'src="{cached}"',
                    img_tag,
                    count=1,
                    flags=re.IGNORECASE
                )
                return _sanitize_img_tag(replaced)
            
            base_url = self._weasyprint_base_url()
            if not base_url:
                logger.warning(
                    "[PDF-IMAGE] PUBLIC_API_BASE_URL não configurada; "
                    "imagem %s não pode ser inlined", url_path
                )
                return _sanitize_img_tag(img_tag)
            
            full_url = base_url.rstrip('/') + url_path
            try:
                import requests
                resp = requests.get(full_url, timeout=10)
                if resp.status_code == 200:
                    data = resp.content
                    # Detectar MIME type
                    mime = resp.headers.get('Content-Type', 'image/png').split(';')[0]
                    b64 = base64.b64encode(data).decode("utf-8")
                    data_uri = f"data:{mime};base64,{b64}"
                    # Cache
                    self._image_data_uri_cache[cache_key] = data_uri
                    replaced = re.sub(
                        r"""\bsrc\s*=\s*["'][^"']*["']""",
                        f'src="{data_uri}"',
                        img_tag,
                        count=1,
                        flags=re.IGNORECASE
                    )
                    logger.info(
                        "[PDF-IMAGE] HTTP download sucesso: %s (%s bytes)",
                        url_path, len(data)
                    )
                    return _sanitize_img_tag(replaced)
                else:
                    logger.warning(
                        "[PDF-IMAGE] Falha HTTP %s ao baixar %s",
                        resp.status_code, full_url
                    )
                    return _sanitize_img_tag(img_tag)
            except Exception as exc:
                logger.error(
                    "[PDF-IMAGE] Exceção ao baixar %s: %s",
                    full_url, exc, exc_info=True
                )
                return _sanitize_img_tag(img_tag)

        result_html = img_tag_pattern.sub(_replace, html)
        
        # Diagnóstico: contar imagens não convertidas para data URI
        non_inlined = self._count_non_inlined_images(result_html)
        if non_inlined > 0:
            logger.warning(
                "[PDF-IMAGE] %s imagem(ns) não foram convertidas para data URI; "
                "podem não aparecer no PDF se base_url estiver incorreto ou inacessível",
                non_inlined
            )
        
        return result_html
    
    def _count_non_inlined_images(self, html: str) -> int:
        """
        Conta imagens com src não-data-URI (para diagnóstico).
        Usado para detectar imagens que não foram convertidas e podem não aparecer no PDF.
        """
        if not html:
            return 0
        import re
        matches = re.findall(
            r'<img\b[^>]*\bsrc\s*=\s*["\']((?!data:)[^"\']+)["\']\s*[^>]*>',
            html,
            re.IGNORECASE
        )
        if matches:
            logger.debug(
                "[PDF-IMAGE] Imagens não-inlined encontradas: %s",
                matches
            )
        return len(matches)

    def _optimize_question_images_for_questions_pdf(
        self,
        questions_by_subject: Dict,
        questions_by_block: Optional[List],
    ) -> ImageOptimizationStats:
        """
        Otimiza data URIs já inlined no conteúdo das questões.

        Isolado do OMR: só reescreve content/prompt/alternatives. Não altera
        questions_map, CSS, overlay, nem o HTML do cartão-resposta.
        """
        stats = ImageOptimizationStats()
        cache: Dict[str, str] = {}

        def _optimize_field(value: Any) -> Any:
            if not value:
                return value
            html = str(value)
            if "data:image/" not in html:
                return value
            return Markup(optimize_html_data_uris(html, cache=cache, stats=stats))

        questions_iter: List[Dict] = []
        if questions_by_block:
            for block in questions_by_block:
                for q in (block.get("questions") or []):
                    if isinstance(q, dict):
                        questions_iter.append(q)
        else:
            for subject_questions in (questions_by_subject or {}).values():
                for q in subject_questions or []:
                    if isinstance(q, dict):
                        questions_iter.append(q)

        for q in questions_iter:
            q["content"] = _optimize_field(q.get("content"))
            if q.get("prompt"):
                q["prompt"] = _optimize_field(q.get("prompt"))
            if q.get("solution"):
                q["solution"] = _optimize_field(q.get("solution"))
            for alt in q.get("alternatives") or []:
                if isinstance(alt, dict) and alt.get("content"):
                    alt["content"] = _optimize_field(alt["content"])

        return stats

    def _fit_question_content_images_for_pdf(
        self,
        questions_by_subject: Optional[Dict],
        questions_by_block: Optional[List],
    ) -> None:
        """
        Define width/height em cm nas imagens do conteúdo das questões.

        Somente para o PDF de questões (hybrid Arch4). Não usar em capa nem OMR.
        """
        fit_questions_collection(questions_by_subject, questions_by_block)

    def _optimize_print_branding_copy(
        self,
        test_data: Optional[Dict],
        stats: ImageOptimizationStats,
        include_logo: bool = True,
    ) -> Dict:
        """
        Cópia de test_data com timbrado/logo otimizados.

        Nunca altera o dict original (OMR continua com os bytes originais
        no CSS compartilhado). Template do timbrado é data:image/png — PNG only.
        """
        copied = dict(test_data) if test_data else {}
        letterhead = copied.get("letterhead_image_base64")
        if letterhead:
            copied["letterhead_image_base64"], _ = optimize_base64_asset(
                letterhead, "image/png", optimize_letterhead_image, stats=stats
            )
        if include_logo and copied.get("municipality_logo"):
            copied["municipality_logo"], _ = optimize_base64_asset(
                copied["municipality_logo"], "image/png", optimize_logo_image, stats=stats
            )
        return copied

    FICHA_COVER_FIELD_KEYS = frozenset({
        "avaliacao.titulo",
        "disciplinas.nomes",
        "serie.nome",
    })

    def generate_generic_evaluation_pdf(
        self,
        test_data: Dict,
        questions_data: List[Dict],
        include_gabarito: bool = False,
    ) -> bytes:
        """
        Um PDF da ficha: capa (1 pág) + questões. Sem OMR, sem aluno, sem Celery.
        """
        questions_by_subject = self._organize_questions_by_subject(questions_data, test_data)
        question_number = 1
        for subject_questions in questions_by_subject.values():
            for question in subject_questions:
                question["question_number"] = question_number
                question_number += 1
                self._apply_exam_sheet_question_extras(question, include_gabarito)

        image_stats = self._optimize_question_images_for_questions_pdf(
            questions_by_subject, None
        )
        questions_html = self._render_template(
            "evaluation_exam_sheet.html",
            {
                "test_data": test_data,
                "questions_by_subject": questions_by_subject,
                "include_gabarito": include_gabarito,
                "generated_date": datetime.now().strftime("%d/%m/%Y %H:%M"),
                "datetime": datetime,
            },
        )
        questions_pdf_bytes = self._html_to_pdf_bytes(questions_html)
        log_optimization_summary(image_stats, questions_pdf_bytes)

        cover_pdf_bytes = self._generate_ficha_cover_pdf(test_data, questions_by_subject)

        writer = PdfWriter()
        cover_reader = PdfReader(io.BytesIO(cover_pdf_bytes))
        if not cover_reader.pages:
            raise RuntimeError("Capa da ficha sem páginas")
        writer.add_page(cover_reader.pages[0])
        questions_reader = PdfReader(io.BytesIO(questions_pdf_bytes))
        for page in questions_reader.pages:
            writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        pdf_bytes = out.getvalue()
        logger.info(
            "[FICHA] PDF: %.2f MB, %s pág (capa + %s questões)",
            len(pdf_bytes) / (1024 * 1024),
            1 + len(questions_reader.pages),
            question_number - 1,
        )
        return pdf_bytes

    def _apply_exam_sheet_question_extras(self, question: Dict, include_gabarito: bool) -> None:
        qtype = str(question.get("question_type") or "").replace("_", "").replace("-", "").lower()
        has_alts = bool(question.get("alternatives"))
        question["is_essay"] = qtype in ("essay", "open", "discursive", "dissertative") or not has_alts

        if include_gabarito:
            correct = question.get("correct_answer")
            for alt in question.get("alternatives") or []:
                if isinstance(alt, dict):
                    alt["is_correct"] = self._alternative_matches_correct(alt, correct)
            solution = question.get("formatted_solution") or ""
            if solution:
                images_meta = question.get("images") or []
                inlined = self._inline_question_images_html(str(solution), images_meta)
                question["solution"] = self._process_html_content(render_math_in_html(inlined))
            else:
                question["solution"] = None
        else:
            question["solution"] = None
            for alt in question.get("alternatives") or []:
                if isinstance(alt, dict):
                    alt["is_correct"] = False
            question.pop("correct_answer", None)
            question.pop("formatted_solution", None)

    @staticmethod
    def _alternative_matches_correct(alt: Dict, correct: Any) -> bool:
        if correct is None or correct == "":
            return bool(alt.get("isCorrect") or alt.get("is_correct") or alt.get("correct"))
        correct_s = str(correct).strip()
        letter = str(alt.get("letter") or "").strip()
        alt_id = str(alt.get("id") or "").strip()
        return correct_s.upper() == letter.upper() or correct_s == alt_id

    def _ficha_cover_fields_override(self, template: Any) -> Dict[str, Any]:
        raw = []
        fields = getattr(template, "fields", None) or {}
        if isinstance(fields, dict):
            raw = fields.get("fields") or []
        elif isinstance(fields, list):
            raw = fields
        filtered = [
            item for item in raw
            if isinstance(item, dict) and (item.get("key") or "") in self.FICHA_COVER_FIELD_KEYS
        ]
        return {"fields": filtered}

    def _generate_ficha_cover_pdf(
        self,
        test_data: Dict,
        questions_by_subject: Dict,
    ) -> bytes:
        template, cover_base = self._load_active_cover_template(test_data)
        if template and cover_base:
            from app.services.cover_templates.cover_composer import CoverComposer
            return CoverComposer.compose(
                cover_base,
                template,
                student={},
                test_data=test_data,
                sample=False,
                fields_override=self._ficha_cover_fields_override(template),
            )

        # Capa Afirme sem otimizador de questões (arte de marca em resolução nativa).
        test_print = dict(test_data) if test_data else {}
        afirme_b64, afirme_mime = self._load_afirme_cover_asset()
        default_logo = self._load_default_logo()
        cover_html = self._render_template(
            "institutional_test_hybrid.html",
            {
                "test_data": test_print,
                "student": {"name": "", "school_name": "", "class_name": ""},
                "questions_by_subject": questions_by_subject,
                "questions_by_block": None,
                "blocks_config": {},
                "questions_map": {},
                "answer_sheet_image": "",
                "total_questions": 0,
                "datetime": datetime,
                "generated_date": datetime.now().strftime("%d/%m/%Y %H:%M"),
                "default_logo": default_logo,
                "afirme_cover_base64": afirme_b64,
                "afirme_cover_mime": afirme_mime,
                "cover_year": self._cover_year_from_test_data(test_data),
                "include_cover": True,
                "include_questions": False,
                "include_answer_sheet": False,
            },
        )
        return self._html_to_pdf_bytes(cover_html)

    def generate_institutional_test_pdf_arch4(
        self,
        test_data: Dict,
        students_data: List[Dict],
        questions_data: List[Dict],
        class_test_id: str = None,
        output_dir: str = None
    ) -> List[Dict]:
        """
        Architecture 4-A OTIMIZADA:
        1× PDF Questões (sem capa) - compartilhado
        1× Template OMR - compartilhado
        N× PDFs Capa (por grupo escola+série+turma)
        M× Overlays OMR (por aluno)
        """
        if output_dir is None:
            output_dir = '/tmp/celery_pdfs/physical_tests'
        os.makedirs(output_dir, exist_ok=True)

        # ════════════════════════════════════════════════════════════════
        # ETAPA 1: Preparar estrutura de questões
        # ════════════════════════════════════════════════════════════════
        questions_by_subject = self._organize_questions_by_subject(questions_data, test_data)
        blocks_config = test_data.get('blocks_config', {})
        use_blocks = blocks_config.get('use_blocks', False)
        if use_blocks:
            questions_by_block = self._organize_questions_by_blocks(questions_data, test_data)
            question_counter = 1
            for block in questions_by_block:
                if block and 'questions' in block:
                    for question in block['questions']:
                        if question:
                            question['question_number'] = question_counter
                            question_counter += 1
        else:
            questions_by_block = None
            question_counter = 1
            for subject_name, subject_questions in questions_by_subject.items():
                for question in subject_questions:
                    question['question_number'] = question_counter
                    question_counter += 1

        total_questions = len(questions_data)
        questions_map = {}
        letters = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
        for question in questions_data:
            question_num = question.get('question_number')
            if not question_num:
                continue
            alternatives = question.get('alternatives', [])
            if isinstance(alternatives, str):
                try:
                    alternatives = json.loads(alternatives)
                except Exception:
                    alternatives = []
            options_list = []
            if isinstance(alternatives, list) and len(alternatives) > 0:
                for idx, _alt in enumerate(alternatives):
                    if idx < len(letters):
                        options_list.append(letters[idx])
            else:
                options_list = ['A', 'B', 'C', 'D']
            if len(options_list) < 2:
                options_list = ['A', 'B', 'C', 'D']
            questions_map[question_num] = options_list

        # Inline base64 nas questões
        if questions_by_block:
            for block in questions_by_block:
                for q in block.get('questions', []) or []:
                    if not isinstance(q, dict):
                        continue
                    q['content'] = Markup(self._inline_question_images_html(str(q.get('content') or ''), q.get('images') or []))
                    if q.get('prompt'):
                        q['prompt'] = Markup(self._inline_question_images_html(str(q.get('prompt') or ''), q.get('images') or []))
                    alts = q.get('alternatives') or []
                    if isinstance(alts, list):
                        for alt in alts:
                            if isinstance(alt, dict) and alt.get('content'):
                                alt['content'] = Markup(self._inline_question_images_html(str(alt['content']), q.get('images') or []))
        else:
            for subject_questions in questions_by_subject.values():
                for q in subject_questions:
                    if not isinstance(q, dict):
                        continue
                    q['content'] = Markup(self._inline_question_images_html(str(q.get('content') or ''), q.get('images') or []))
                    if q.get('prompt'):
                        q['prompt'] = Markup(self._inline_question_images_html(str(q.get('prompt') or ''), q.get('images') or []))
                    alts = q.get('alternatives') or []
                    if isinstance(alts, list):
                        for alt in alts:
                            if isinstance(alt, dict) and alt.get('content'):
                                alt['content'] = Markup(self._inline_question_images_html(str(alt['content']), q.get('images') or []))

        # Rasters das questões: otimizar SOMENTE o conteúdo usado no PDF de questões.
        # O OMR não renderiza question.content / prompt / alternativas.
        image_opt_stats = self._optimize_question_images_for_questions_pdf(
            questions_by_subject, questions_by_block
        )
        # Dimensões visuais em cm (proporção + tetos A4). Só PDF de questões / hybrid.
        self._fit_question_content_images_for_pdf(
            questions_by_subject, questions_by_block
        )

        default_logo_base64 = self._load_default_logo()
        afirme_cover_base64, afirme_cover_mime = self._load_afirme_cover_asset()
        cover_year = self._cover_year_from_test_data(test_data)
        custom_cover_template, custom_cover_base = self._load_active_cover_template(test_data)

        # Timbrado das questões @ 300 DPI. Capa Afirme/logo: bytes nativos (sem JPEG q80).
        # OMR recebe test_data original.
        cover_opt_stats = ImageOptimizationStats()
        test_data_for_print = self._optimize_print_branding_copy(
            test_data, cover_opt_stats, include_logo=False
        )
        afirme_cover_print, afirme_cover_print_mime = afirme_cover_base64, afirme_cover_mime
        default_logo_print = default_logo_base64

        # ════════════════════════════════════════════════════════════════
        # ETAPA 2: Gerar PDF QUESTÕES (sem capa) - 1× compartilhado
        # ════════════════════════════════════════════════════════════════
        logger.info(f"[ARCH4-A] Gerando PDF questões (sem capa) - 1× para todos")
        
        questions_template_data = {
            'test_data': test_data_for_print,
            'student': {'school_name': '', 'class_name': '', 'name': ''},
            'questions_by_subject': questions_by_subject,
            'questions_by_block': questions_by_block,
            'blocks_config': blocks_config,
            'questions_map': questions_map,
            'answer_sheet_image': '',
            'total_questions': total_questions,
            'datetime': datetime,
            'generated_date': datetime.now().strftime('%d/%m/%Y %H:%M'),
            'default_logo': default_logo_base64,
            'include_cover': False,
            'include_questions': True,
            'include_answer_sheet': False,
        }
        questions_html = self._render_template('institutional_test_hybrid.html', questions_template_data)
        questions_pdf_bytes = self._html_to_pdf_bytes(questions_html)
        questions_reader = PdfReader(io.BytesIO(questions_pdf_bytes))
        logger.info(f"[ARCH4-A] Questões: {len(questions_pdf_bytes) // 1024} kB, {len(questions_reader.pages)} pág")
        log_optimization_summary(image_opt_stats, questions_pdf_bytes)
        log_cover_optimization_summary(cover_opt_stats)

        # ════════════════════════════════════════════════════════════════
        # ETAPA 3: Gerar Template OMR - 1× compartilhado
        # ════════════════════════════════════════════════════════════════
        logger.info(f"[ARCH4-A] Gerando template OMR - 1× para todos")
        
        omr_placeholder_student = {
            'name': '',
            'school_name': '',
            'class_name': '',
            'qr_code': self._get_omr_placeholder_qr_base64(),
        }
        omr_template_data = {
            'test_data': test_data,
            'student': omr_placeholder_student,
            'questions_by_subject': questions_by_subject,
            'questions_by_block': questions_by_block,
            'blocks_config': blocks_config,
            'questions_map': questions_map,
            'answer_sheet_image': '',
            'total_questions': total_questions,
            'datetime': datetime,
            'generated_date': datetime.now().strftime('%d/%m/%Y %H:%M'),
            'default_logo': default_logo_base64,
            'include_cover': False,
            'include_questions': False,
            'include_answer_sheet': True,
        }
        omr_template_html = self._render_template('institutional_test_hybrid.html', omr_template_data)
        omr_template_pdf_bytes = self._html_to_pdf_bytes(omr_template_html)
        omr_template_reader = PdfReader(io.BytesIO(omr_template_pdf_bytes))
        if len(omr_template_reader.pages) < 1:
            raise RuntimeError("Template OMR sem páginas")
        del omr_template_reader
        logger.info(f"[ARCH4-A] OMR: {len(omr_template_pdf_bytes) // 1024} kB")

        # ════════════════════════════════════════════════════════════════
        # ETAPA 4: Agrupar alunos e gerar capas por grupo
        # ════════════════════════════════════════════════════════════════
        logger.info(f"[ARCH4-A] Agrupando {len(students_data)} alunos...")
        
        groups = {}
        for student in students_data:
            school_name = (student.get('school_name') or '').strip()
            class_name = (student.get('class_name') or '').strip()
            grade_name = (test_data.get('grade_name') or '').strip()
            
            group_key = (school_name, grade_name, class_name)
            
            if group_key not in groups:
                groups[group_key] = {
                    'school_name': school_name,
                    'grade_name': grade_name,
                    'class_name': class_name,
                    'students': []
                }
            groups[group_key]['students'].append(student)
        
        num_groups = len(groups)
        logger.info(f"[ARCH4-A] {num_groups} grupo(s) detectado(s)")
        
        covers_cache = {}
        if custom_cover_base:
            logger.info(
                "[ARCH4-A] Capa personalizada ativa (%s) — WeasyPrint da capa não será usado",
                getattr(custom_cover_template, "id", "?"),
            )
        else:
            for group_idx, (group_key, group_data) in enumerate(groups.items(), 1):
                school = group_data['school_name']
                grade = group_data['grade_name']
                class_n = group_data['class_name']
                num_students = len(group_data['students'])

                logger.info(f"[ARCH4-A] Capa {group_idx}/{num_groups} ({num_students} alunos): {school or '?'} | {grade or '?'} | {class_n or '?'}")

                group_student = {
                    'school_name': school,
                    'class_name': class_n,
                    'name': ''
                }

                test_data_group = test_data_for_print.copy()
                test_data_group['grade_name'] = grade

                cover_template_data = {
                    'test_data': test_data_group,
                    'student': group_student,
                    'questions_by_subject': questions_by_subject,
                    'questions_by_block': questions_by_block,
                    'blocks_config': blocks_config,
                    'questions_map': questions_map,
                    'answer_sheet_image': '',
                    'total_questions': total_questions,
                    'datetime': datetime,
                    'generated_date': datetime.now().strftime('%d/%m/%Y %H:%M'),
                    'default_logo': default_logo_print,
                    'afirme_cover_base64': afirme_cover_print,
                    'afirme_cover_mime': afirme_cover_print_mime,
                    'cover_year': cover_year,
                    'include_cover': True,
                    'include_questions': False,
                    'include_answer_sheet': False,
                }
                cover_html = self._render_template('institutional_test_hybrid.html', cover_template_data)
                cover_pdf_bytes = self._html_to_pdf_bytes(cover_html)
                covers_cache[group_key] = cover_pdf_bytes
                logger.info(f"[ARCH4-A] Capa {group_idx}: {len(cover_pdf_bytes) // 1024} kB")

        # ════════════════════════════════════════════════════════════════
        # ETAPA 5: Gerar PDFs por aluno (merge)
        # ════════════════════════════════════════════════════════════════
        logger.info(f"[ARCH4-A] Gerando {len(students_data)} PDFs individuais...")

        coordinates = self._map_existing_form_coordinates(questions_data)
        generated_files: List[Dict[str, Any]] = []
        total_students = len(students_data)
        job_id = (test_data or {}).get('job_id')
        previous_class_name = None
        
        for idx, student in enumerate(students_data, 1):
            index_0 = idx - 1
            current_class_name = student.get('class_name') or ''
            if job_id:
                try:
                    if current_class_name != previous_class_name:
                        from app.services.progress_store import update_job
                        update_job(job_id, {"stage_message": f"Gerando turma {current_class_name or '...'}..."})
                        previous_class_name = current_class_name
                except Exception:
                    pass
                try:
                    from app.services.progress_store import update_item_processing
                    update_item_processing(job_id, index_0, extra={
                        'student_id': str(student.get('id', '')),
                        'student_name': student.get('name', student.get('nome', '')),
                        'class_id': str(student.get('class_id', '')) if student.get('class_id') else None,
                        'class_name': student.get('class_name'),
                        'school_name': student.get('school_name'),
                    })
                except Exception:
                    pass
            try:
                student_id = str(student.get('id', ''))
                
                group_key = (
                    (student.get('school_name') or '').strip(),
                    (test_data.get('grade_name') or '').strip(),
                    (student.get('class_name') or '').strip()
                )
                
                cover_reader = None
                cover_page = None
                if custom_cover_base:
                    from app.services.cover_templates.cover_composer import CoverComposer
                    try:
                        cover_pdf_bytes = CoverComposer.compose(
                            custom_cover_base,
                            custom_cover_template,
                            student=student,
                            test_data=test_data,
                        )
                    except Exception as cover_exc:
                        logger.error(
                            "Falha ao compor capa personalizada do aluno %s: %s",
                            student.get("id"),
                            cover_exc,
                            exc_info=True,
                        )
                        cover_pdf_bytes = custom_cover_base
                    cover_reader = PdfReader(io.BytesIO(cover_pdf_bytes))
                    cover_page = cover_reader.pages[0]
                else:
                    cover_pdf_bytes = covers_cache.get(group_key)
                    if not cover_pdf_bytes:
                        logger.warning(f"Capa não encontrada para {group_key}, usando primeira")
                        cover_pdf_bytes = list(covers_cache.values())[0] if covers_cache else None

                    if not cover_pdf_bytes:
                        raise RuntimeError("Nenhuma capa disponível")

                    cover_reader = PdfReader(io.BytesIO(cover_pdf_bytes))

                    cover_page = cover_reader.pages[0]
                    if afirme_cover_base64:
                        cover_student_overlay = self._generate_afirme_cover_student_overlay_pdf(
                            student, test_data
                        )
                        if cover_student_overlay:
                            cover_overlay_reader = PdfReader(io.BytesIO(cover_student_overlay))
                            cover_page.merge_page(cover_overlay_reader.pages[0])

                omr_overlay_bytes = self._generate_student_overlay_pdf(student, test_data)
                if not omr_overlay_bytes:
                    raise RuntimeError("Falha ao gerar overlay OMR")
                
                omr_overlay_reader = PdfReader(io.BytesIO(omr_overlay_bytes))
                omr_fresh = PdfReader(io.BytesIO(omr_template_pdf_bytes))
                omr_page = omr_fresh.pages[0]
                omr_page.merge_page(omr_overlay_reader.pages[0])

                writer = PdfWriter()
                
                writer.add_page(cover_page)
                
                for page in questions_reader.pages:
                    writer.add_page(page)
                
                writer.add_page(omr_page)
                
                out = io.BytesIO()
                writer.write(out)
                final_pdf_bytes = out.getvalue()

                student_name_safe = student.get('name', student.get('nome', 'aluno')).replace(' ', '_').replace('/', '_')
                pdf_path = os.path.join(output_dir, f"prova_{student_name_safe}_{student.get('id')}.pdf")
                with open(pdf_path, 'wb') as f:
                    f.write(final_pdf_bytes)

                qr_data_job = self._generate_qr_code_with_metadata(student.get('id'), test_data.get('id'))
                file_info = {
                    'student_id': student.get('id'),
                    'student_name': student.get('name', student.get('nome', 'Nome não informado')),
                    'qr_code_data': json.dumps(qr_data_job),
                    'coordinates': coordinates,
                    'has_pdf_data': True,
                    'has_answer_sheet_data': False,
                    'pdf_path': pdf_path,
                }
                generated_files.append(file_info)

                if job_id:
                    try:
                        from app.services.progress_store import update_item_done
                        update_item_done(job_id, index_0, {
                            'student_id': student_id,
                            'student_name': student.get('name', student.get('nome', '')),
                            'class_id': str(student.get('class_id', '')) if student.get('class_id') else None,
                            'class_name': student.get('class_name'),
                            'school_name': student.get('school_name'),
                        })
                    except Exception:
                        pass

                if idx % 10 == 0:
                    logger.info(f"[ARCH4-A] {idx}/{total_students} PDFs")
                    gc.collect()

            except Exception as e:
                from app.services.cartao_resposta.identity_code_service import (
                    IdentityCodeTableMissingError,
                )
                try:
                    from app import db as _db
                    _db.session.rollback()
                except Exception:
                    pass

                err_msg = str(e)
                err_type = type(e).__name__
                is_missing_table = isinstance(e, IdentityCodeTableMissingError)
                is_aborted_tx = (
                    "InFailedSqlTransaction" in err_type
                    or "current transaction is aborted" in err_msg.lower()
                )
                is_fatal = is_missing_table or is_aborted_tx or (
                    "answer_sheet_identity_codes" in err_msg
                )
                logger.error(
                    "[ARCH4-A] Erro aluno %s (%s): %s",
                    student.get('id', 'N/A'),
                    err_type,
                    err_msg,
                    exc_info=True,
                )
                if job_id:
                    try:
                        from app.services.progress_store import update_item_error
                        update_item_error(job_id, index_0, err_msg, extra={
                            'student_id': str(student.get('id', '')),
                            'student_name': student.get('name', student.get('nome', '')),
                            'class_id': str(student.get('class_id', '')) if student.get('class_id') else None,
                            'class_name': student.get('class_name'),
                            'school_name': student.get('school_name'),
                        })
                    except Exception:
                        pass
                if is_missing_table:
                    remaining = total_students - idx
                    logger.error(
                        "[ARCH4-A] Interrompendo lote: tabela ID-Grid ausente. "
                        "Aluno=%s. Restantes sem tentativa=%s. %s",
                        student.get('id', 'N/A'),
                        remaining,
                        err_msg,
                    )
                    raise
                if is_fatal:
                    remaining = total_students - idx
                    logger.error(
                        "[ARCH4-A] Interrompendo lote após erro fatal no aluno %s "
                        "(%s). Alunos restantes sem tentativa: %s. Causa: %s",
                        student.get('id', 'N/A'),
                        err_type,
                        remaining,
                        err_msg,
                    )
                    if not generated_files:
                        raise RuntimeError(
                            f"Geração física interrompida sem PDFs ({err_type}): {err_msg}"
                        ) from e
                    break
                continue

        logger.info(f"[ARCH4-A] Concluído: {len(generated_files)}/{total_students} PDFs")
        return generated_files

    def generate_institutional_test_pdf(self, test_data: Dict, students_data: List[Dict],
                                      questions_data: List[Dict], class_test_id: str = None,
                                      output_dir: str = None) -> List[Dict]:
        """
        Gera PDFs de provas institucionais para todos os alunos usando WeasyPrint
        PROCESSAMENTO INCREMENTAL: gera → salva em disco → libera memória

        Args:
            test_data: Dados da prova (test_id, title, description, etc.)
            students_data: Lista de alunos com dados (id, nome, email, etc.)
            questions_data: Lista de questões ordenadas
            class_test_id: ID da aplicação da prova (ClassTest)
            output_dir: Diretório para salvar PDFs em disco (padrão: /tmp/celery_pdfs/physical_tests)

        Returns:
            Lista com informações dos PDFs gerados (com pdf_path se output_dir fornecido)
        """
        # Definir output_dir padrão para containers Linux
        if output_dir is None:
            output_dir = '/tmp/celery_pdfs/physical_tests'
        
        # Criar diretório de saída
        os.makedirs(output_dir, exist_ok=True)
        
        # Mapear coordenadas uma única vez (reutilizar para todos)
        coordinates = self._map_existing_form_coordinates(questions_data)
        
        generated_files = []
        total_students = len(students_data)

        for idx, student in enumerate(students_data, 1):
            try:
                # Gerar PDF individual para cada aluno
                pdf_data = self._generate_individual_institutional_pdf_data(
                    test_data, student, questions_data, class_test_id
                )

                if pdf_data:
                    # Gerar QR code
                    qr_data = self._generate_qr_code_with_metadata(
                        student['id'], test_data['id']
                    )
                    
                    file_info = {
                        'student_id': student['id'],
                        'student_name': student.get('name', student.get('nome', 'Nome não informado')),
                        'qr_code_data': json.dumps(qr_data),
                        'coordinates': coordinates,
                        'has_pdf_data': True,
                        'has_answer_sheet_data': False
                    }
                    
                    if output_dir:
                        # Salvar em disco e liberar memória imediatamente
                        student_name_safe = student.get('name', student.get('nome', 'aluno')).replace(' ', '_').replace('/', '_')
                        pdf_path = os.path.join(output_dir, f"prova_{student_name_safe}_{student['id']}.pdf")
                        
                        with open(pdf_path, 'wb') as f:
                            f.write(pdf_data)
                        
                        file_info['pdf_path'] = pdf_path
                        # NÃO incluir pdf_data quando salvo em disco
                        del pdf_data
                    else:
                        # Modo compatibilidade: retornar bytes em memória
                        file_info['pdf_data'] = pdf_data
                    
                    generated_files.append(file_info)
                    
                    # Liberar memória explicitamente após cada PDF
                    gc.collect()
                
                # Log de progresso apenas a cada 10 alunos ou no final
                if idx % 10 == 0 or idx == total_students:
                    logging.debug(f"Gerados {idx}/{total_students} PDFs institucionais")

            except Exception as e:
                # Log apenas em caso de erro (não dentro do loop normal)
                logging.error(f"Erro ao gerar PDF institucional WeasyPrint para aluno {student.get('id', 'N/A')}: {str(e)}", exc_info=True)
                continue

        return generated_files

    def _generate_individual_institutional_pdf_data(self, test_data: Dict, student: Dict,
                                                  questions_data: List[Dict], class_test_id: str = None) -> Optional[bytes]:
        """
        Gera PDF individual institucional para um aluno usando WeasyPrint
        """
        try:
            # Organizar questões por disciplina (mantido para compatibilidade)
            questions_by_subject = self._organize_questions_by_subject(questions_data, test_data)
            
            # Organizar questões por blocos conforme configuração
            blocks_config = test_data.get('blocks_config', {})
            use_blocks = blocks_config.get('use_blocks', False)
            
            if use_blocks:
                questions_by_block = self._organize_questions_by_blocks(questions_data, test_data)
                
                # Adicionar número sequencial às questões baseado nos blocos
                question_counter = 1
                for block in questions_by_block:
                    if block and 'questions' in block:
                        for question in block['questions']:
                            if question:
                                question['question_number'] = question_counter
                                question_counter += 1
            else:
                # Comportamento padrão: organizar por disciplina
                questions_by_block = None
                question_counter = 1
                for subject_name, subject_questions in questions_by_subject.items():
                    for question in subject_questions:
                        question['question_number'] = question_counter
                        question_counter += 1

            # Gerar formulário de resposta (imagem base64)
            answer_sheet_image = self._generate_answer_sheet_base64(
                student, questions_data, test_data
            )
            
            # Gerar QR code no formato JSON (igual ao answer_sheet.html)
            # Formato: {"student_id": "...", "test_id": "..."}
            # O correction_n.py buscará o gabarito pelo test_id
            import qrcode
            from io import BytesIO
            import base64
            import json
            
            total_questions = len(questions_data)
            
            # Prova física é a avaliação: só student_id e test_id, 12 primeiros caracteres.
            student_id = str(student.get('id', ''))[:12]
            test_id = str(test_data.get('id', ''))[:12]
            
            qr_metadata = {
                "student_id": student_id,
                "test_id": test_id
            }
            
            # Converter para JSON
            qr_data = json.dumps(qr_metadata)
            
            # Gerar QR code
            qr = qrcode.QRCode(
                version=1,
                error_correction=qrcode.constants.ERROR_CORRECT_L,
                box_size=10,  # Tamanho padrão (pode ajustar se necessário)
                border=2,
            )
            qr.add_data(qr_data)
            qr.make(fit=True)
            
            # Criar imagem do QR Code
            qr_img = qr.make_image(fill_color="black", back_color="white")
            
            # Converter para base64
            qr_buffer = BytesIO()
            qr_img.save(qr_buffer, format="PNG")
            qr_buffer.seek(0)
            qr_code_base64 = base64.b64encode(qr_buffer.read()).decode()
            
            # Adicionar QR code ao student dict para o template
            student_with_qr = student.copy()
            student_with_qr['qr_code'] = qr_code_base64
            
            # Carregar logo padrão (afirme_logo.png) se não houver logo do município
            default_logo_base64 = self._load_default_logo()
            afirme_cover_base64, afirme_cover_mime = self._load_afirme_cover_asset()
            cover_year = self._cover_year_from_test_data(test_data)
            
            # Gerar questions_map: mapear número da questão para lista de letras das alternativas
            # Formato: {1: ["A", "B", "C"], 2: ["A", "B", "C", "D"], ...}
            questions_map = {}
            letters = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
            
            for question in questions_data:
                question_num = question.get('question_number')
                if not question_num:
                    continue
                
                alternatives = question.get('alternatives', [])
                if isinstance(alternatives, str):
                    try:
                        alternatives = json.loads(alternatives)
                    except:
                        alternatives = []
                
                # Extrair letras das alternativas
                options_list = []
                if isinstance(alternatives, list) and len(alternatives) > 0:
                    for idx, alt in enumerate(alternatives):
                        if idx < len(letters):
                            options_list.append(letters[idx])
                else:
                    # Se não tem alternativas definidas, usar padrão A, B, C, D
                    options_list = ['A', 'B', 'C', 'D']
                
                # Garantir pelo menos 2 alternativas
                if len(options_list) < 2:
                    options_list = ['A', 'B', 'C', 'D']
                
                questions_map[question_num] = options_list
            
            # Preparar dados para o template
            template_data = {
                'test_data': test_data,
                'student': student_with_qr,  # Usar student com QR code
                'questions_by_subject': questions_by_subject,  # Mantido para compatibilidade
                'questions_by_block': questions_by_block,  # Nova estrutura de blocos
                'blocks_config': blocks_config,  # Configuração de blocos
                'questions_map': questions_map,  # Mapa de alternativas por questão (igual ao answer_sheet.html)
                'answer_sheet_image': answer_sheet_image,
                'total_questions': total_questions,
                'datetime': datetime,
                'generated_date': datetime.now().strftime('%d/%m/%Y %H:%M'),
                'default_logo': default_logo_base64,
                'afirme_cover_base64': afirme_cover_base64,
                'afirme_cover_mime': afirme_cover_mime,
                'cover_year': cover_year,
            }
            

            # Template OFICIAL em produção (ver cabeçalho em institutional_test_hybrid.html)
            # Legado: institutional_test.html — não usar
            html_content = self._render_template('institutional_test_hybrid.html', template_data)

            # Gerar PDF com WeasyPrint
            pdf_buffer = io.BytesIO()

            # Usar base_url público para resolver URLs relativas (ex: /questions/.../images/...)
            public_api_base_url = os.getenv("PUBLIC_API_BASE_URL")
            if not public_api_base_url:
                app_env = (os.getenv("APP_ENV") or "").lower()
                # Fallback sensato para desenvolvimento/local
                if app_env in ("development", "dev", "local"):
                    public_api_base_url = "http://localhost:5000"

            if public_api_base_url:
                html_obj = HTML(string=html_content, base_url=public_api_base_url)
            else:
                # Sem base_url: manter comportamento antigo (pode falhar para URLs relativas)
                html_obj = HTML(string=html_content)

            html_obj.write_pdf(pdf_buffer)
            pdf_buffer.seek(0)
            pdf_bytes = pdf_buffer.read()

            if afirme_cover_base64:
                pdf_bytes = self._apply_afirme_cover_student_overlay(pdf_bytes, student, test_data)

            return pdf_bytes

        except Exception as e:
            logging.error(f"Erro ao gerar PDF individual WeasyPrint: {str(e)}")
            import traceback
            logging.error(traceback.format_exc())
            return None

    def _organize_questions_by_subject(self, questions_data: List[Dict], test_data: Dict) -> Dict:
        """
        Organiza questões por disciplina
        """
        try:
            subjects = {}
            subjects_info = test_data.get('subjects_info', {})

            # Converter subjects_info para dict se for lista
            if isinstance(subjects_info, list):
                subjects_info_dict = {}
                for idx, item in enumerate(subjects_info):
                    if isinstance(item, dict) and 'id' in item:
                        # Item já é um dicionário com id e name
                        subjects_info_dict[str(item['id'])] = item
                    elif isinstance(item, str):
                        # Item é uma string (ID da disciplina) - buscar no banco
                        try:
                            from app.models.subject import Subject
                            from app import db
                            subject_obj = Subject.query.get(item)
                            if subject_obj:
                                subjects_info_dict[str(item)] = {
                                    'id': subject_obj.id,
                                    'name': subject_obj.name
                                }
                            else:
                                logging.warning(f"Subject não encontrado no banco: {item}")
                        except Exception as e:
                            logging.error(f"Erro ao buscar Subject {item}: {str(e)}")
                subjects_info = subjects_info_dict
            elif not isinstance(subjects_info, dict):
                logging.warning(f"subjects_info é de tipo inesperado: {type(subjects_info)}")
                subjects_info = {}
            
            for idx, question in enumerate(questions_data):
                subject_id = question.get('subject_id')

                if subject_id and str(subject_id) in subjects_info:
                    subject_name = subjects_info[str(subject_id)]['name']
                else:
                    # Fallback: tentar pegar do objeto subject
                    subject = question.get('subject', {})
                    if isinstance(subject, dict):
                        subject_name = subject.get('name', 'DISCIPLINA')
                    else:
                        subject_name = 'DISCIPLINA'

                if subject_name not in subjects:
                    subjects[subject_name] = []

                # Processar questão para o template
                processed_question = self._process_question_for_template(question)
                subjects[subject_name].append(processed_question)

            
            return subjects

        except Exception as e:
            logging.error(f"Erro ao organizar questões por disciplina: {str(e)}")
            import traceback
            logging.error(traceback.format_exc())
            return {}

    def _organize_questions_by_blocks(self, questions_data: List[Dict], test_data: Dict) -> List[Dict]:
        """
        Organiza questões por blocos conforme configuração
        
        Args:
            questions_data: Lista de questões ordenadas
            test_data: Dados da prova incluindo blocks_config
            
        Returns:
            Lista de blocos, cada um contendo:
            - block_number: número do bloco
            - subject_name: nome da disciplina (ou None se não separar por disciplina)
            - questions: lista de questões do bloco
            - start_question_num: número da primeira questão
            - end_question_num: número da última questão
        """
        blocks_config = test_data.get('blocks_config', {})
        use_blocks = blocks_config.get('use_blocks', False)
        separate_by_subject = blocks_config.get('separate_by_subject', False)
        
        blocks = []
        
        # Esta função só é chamada quando use_blocks = True
        # Se use_blocks = False, não deveria chegar aqui
        if separate_by_subject:
            # Separar por disciplina: 1 bloco = 1 disciplina
            questions_by_subject = self._organize_questions_by_subject(questions_data, test_data)
            
            block_num = 1
            question_counter = 1
            for subject_name, subject_questions in questions_by_subject.items():
                if subject_questions:
                    # As questões já foram processadas em _organize_questions_by_subject
                    blocks.append({
                        'block_number': block_num,
                        'subject_name': subject_name,
                        'questions': subject_questions,
                        'start_question_num': question_counter,
                        'end_question_num': question_counter + len(subject_questions) - 1
                    })
                    question_counter += len(subject_questions)
                    block_num += 1
        else:
            # Distribuir questões sequencialmente pelos blocos
            num_blocks = blocks_config.get('num_blocks', 1)
            questions_per_block = blocks_config.get('questions_per_block', 12)
            total_questions = len(questions_data)
            
            for block_num in range(1, num_blocks + 1):
                start_idx = (block_num - 1) * questions_per_block
                end_idx = min(block_num * questions_per_block, total_questions)
                block_questions_raw = questions_data[start_idx:end_idx]
                
                # Processar questões para o template
                block_questions = [self._process_question_for_template(q) for q in block_questions_raw]
                
                if block_questions:
                    blocks.append({
                        'block_number': block_num,
                        'subject_name': None,
                        'questions': block_questions,
                        'start_question_num': start_idx + 1,
                        'end_question_num': end_idx
                    })
        
        # Validar que temos pelo menos um bloco
        if not blocks:
            processed_questions = [self._process_question_for_template(q) for q in questions_data]
            if processed_questions:
                blocks.append({
                    'block_number': 1,
                    'subject_name': None,
                    'questions': processed_questions,
                    'start_question_num': 1,
                    'end_question_num': len(processed_questions)
                })
        
        return blocks

    def _process_question_for_template(self, question: Dict) -> Dict:
        """
        Processa questão para uso no template Jinja2
        Converte imagens e formata conteúdo HTML
        Separa instrução, título e conteúdo quando necessário
        """
        import json
        import re
        processed = question.copy()

        # Processar formatted_text como conteúdo principal
        content = processed.get('formatted_text') or processed.get('text', '')

        # Separar instrução inicial, título centralizado e conteúdo
        instruction = None
        title = None
        main_content = content

        if content:
            # Padrão: primeiro <p> com "Leia o texto" ou similar (instrução)
            instruction_match = re.match(r'<p[^>]*>(Leia o texto[^<]*)</p>', content, re.IGNORECASE)
            if instruction_match:
                instruction = instruction_match.group(1)
                # Remover a instrução do conteúdo
                main_content = content[instruction_match.end():]

                # Procurar título centralizado (segundo <p> com text-align: center e <strong>)
                title_match = re.match(r'<p[^>]*text-align:\s*center[^>]*><strong>([^<]+)</strong></p>', main_content, re.IGNORECASE)
                if title_match:
                    title = title_match.group(1)
                    # Remover o título do conteúdo
                    main_content = main_content[title_match.end():]

        images_meta = processed.get('images') or []

        processed['instruction'] = instruction
        processed['title'] = title
        main_content_inlined = self._inline_question_images_html(main_content, images_meta)
        main_content_with_math = render_math_in_html(main_content_inlined)
        processed['content'] = self._process_html_content(main_content_with_math)

        # Processar secondstatement como pergunta/objetivo (aparece APÓS content e ANTES de alternatives)
        prompt = processed.get('secondstatement', '')
        if prompt:
            prompt_inlined = self._inline_question_images_html(prompt, images_meta)
            prompt_with_math = render_math_in_html(prompt_inlined)
            processed['prompt'] = self._process_html_content(prompt_with_math)
        else:
            processed['prompt'] = None

        # Processar alternativas (podem vir como JSON string)
        alternatives_data = processed.get('alternatives', [])
        if isinstance(alternatives_data, str):
            try:
                alternatives_data = json.loads(alternatives_data)
            except:
                alternatives_data = []

        if alternatives_data and isinstance(alternatives_data, list):
            processed_alternatives = []
            question_id = processed.get('id', '')
            for i, alt in enumerate(alternatives_data):
                # Alternativas podem ter diferentes formatos
                if isinstance(alt, dict):
                    alt_content = alt.get('text') or alt.get('content', '')
                    alt_id = alt.get('id', chr(65 + i))
                    alt_image = alt.get('image')
                    if isinstance(alt_image, dict) and alt_image.get('id') and question_id:
                        img_tag = (
                            f'<img src="/questions/{question_id}/images/{alt_image["id"]}" />'
                        )
                        alt_content = f'{alt_content}{img_tag}' if alt_content else img_tag
                else:
                    alt_content = str(alt)
                    alt_id = chr(65 + i)

                alt_content_inlined = self._inline_question_images_html(alt_content, images_meta)
                alt_with_math = (
                    render_math_in_html(alt_content_inlined)
                    if '<' in alt_content_inlined
                    else render_math_in_text(alt_content_inlined)
                )
                processed_alt = {
                    'letter': chr(65 + i),  # A, B, C, D...
                    'content': self._process_html_content(alt_with_math),
                    'id': alt_id
                }
                processed_alternatives.append(processed_alt)
            processed['alternatives'] = processed_alternatives
        else:
            processed['alternatives'] = []

        # Processar código de habilidade
        if 'skill' in processed and processed['skill']:
            skill = processed['skill']
            if isinstance(skill, dict):
                processed['skill_code'] = skill.get('code', '')
            else:
                # Buscar código da skill no banco
                try:
                    from app.models.skill import Skill
                    skill_obj = Skill.query.get(skill)
                    if skill_obj:
                        processed['skill_code'] = skill_obj.code
                    else:
                        processed['skill_code'] = ''
                except:
                    processed['skill_code'] = str(skill)
        else:
            processed['skill_code'] = ''

        return processed

    def _process_html_content(self, content: str) -> Markup:
        """
        Processa conteúdo HTML para renderização pelo WeasyPrint.

        Princípio: o WeasyPrint renderiza HTML/CSS nativamente — passamos o HTML
        do editor o mais íntegro possível e usamos CSS como grade de proteção.

        O que é feito aqui:
          1. Remove APENAS os wrappers de imagem do editor (node-imageComponent,
             image-component) como pares completos — preserva todos os outros <span>
             e seus fechamentos (bold, italic, cores etc. do editor).
          2. Mantém todos os <p> com seus atributos de style (text-align, etc.),
             preservando quebras de parágrafo e alinhamento definidos pelo editor.
          3. Sanitiza dimensões de <img> para que o CSS do template controle o tamanho.
        """
        if not content:
            return Markup('')

        import re

        # Remove os wrappers de imagem do editor como PARES COMPLETOS (abertura + conteúdo + fechamento).
        # Isso preserva o conteúdo interno e não deixa </span> órfãos que causariam
        # vazamento de formatação (bold/italic leaking) para o texto seguinte.
        processed = re.sub(
            r'<span\s+class="node-imageComponent">(.*?)</span>',
            r'\1',
            content,
            flags=re.DOTALL | re.IGNORECASE,
        )
        processed = re.sub(
            r'<span\s+class="image-component">(.*?)</span>',
            r'\1',
            processed,
            flags=re.DOTALL | re.IGNORECASE,
        )

        # Sanitizar TODAS as <img> — remove width/height para que o CSS do template
        # (max-width: 100%) controle o tamanho.
        processed = self._sanitize_all_img_dimensions(processed)

        # Retornar como Markup para Jinja2 não escapar HTML.
        # Os <p> do editor (com style="text-align: center/justify/left" etc.) chegam
        # intactos ao WeasyPrint, que os renderiza respeitando os inline styles.
        return Markup(processed)

    def _sanitize_all_img_dimensions(self, html: str) -> str:
        """
        Remove atributos width/height e propriedades width/height do style inline
        de tags <img> de CONTEÚDO no HTML.
        
        DIFERENCIAÇÃO CRÍTICA:
        - Ícones inline (width/height <= 50px OU src contém /icons/): 
          preserva dimensões, adiciona classe 'icon-inline'
        - Imagens de conteúdo: remove dimensões para que CSS do template controle
        """
        import re

        def _strip_img_tag(m: re.Match) -> str:
            tag = m.group(0)
            
            # Extrair width/height originais dos atributos
            width_match = re.search(r'\bwidth\s*=\s*["\']?(\d+)', tag, re.IGNORECASE)
            height_match = re.search(r'\bheight\s*=\s*["\']?(\d+)', tag, re.IGNORECASE)
            
            # Extrair width/height do style inline
            style_match = re.search(r'\bstyle\s*=\s*["\']([^"\']*)["\']', tag, re.IGNORECASE)
            style_width = None
            style_height = None
            if style_match:
                style_content = style_match.group(1)
                style_width_match = re.search(r'\bwidth\s*:\s*(\d+)(?:px)?', style_content, re.IGNORECASE)
                style_height_match = re.search(r'\bheight\s*:\s*(\d+)(?:px)?', style_content, re.IGNORECASE)
                if style_width_match:
                    style_width = int(style_width_match.group(1))
                if style_height_match:
                    style_height = int(style_height_match.group(1))
            
            # Detectar se é ícone por dimensões
            is_icon = False
            if width_match or height_match or style_width or style_height:
                width = int(width_match.group(1)) if width_match else style_width
                height = int(height_match.group(1)) if height_match else style_height
                # Ícones são pequenos: width OU height <= 50px
                if (width and width <= 50) or (height and height <= 50):
                    is_icon = True
            
            # Detectar se é ícone por padrão de URL (fallback)
            if not is_icon:
                src_match = re.search(r'\bsrc\s*=\s*["\']([^"\']*)["\']', tag, re.IGNORECASE)
                if src_match:
                    src_url = src_match.group(1)
                    # Padrões comuns de ícones
                    if '/icons/' in src_url.lower() or '/icon/' in src_url.lower() or '/static/' in src_url.lower():
                        is_icon = True
            
            if is_icon:
                # Preservar dimensões e adicionar classe icon-inline
                if 'class=' not in tag:
                    tag = tag.replace('<img ', '<img class="icon-inline" ')
                else:
                    tag = re.sub(
                        r'class\s*=\s*["\']([^"\']*)["\']',
                        lambda m: f'class="{m.group(1)} icon-inline"',
                        tag,
                        count=1
                    )
                # NÃO remover width/height - preservar dimensões originais
                return tag
            
            # Imagens de conteúdo: remover dimensões (comportamento original)
            # Remove atributos width="..." e height="..."
            tag = re.sub(
                r"""\s+\b(width|height)\b\s*=\s*(?:"[^"]*"|'[^']*'|\S+)""",
                '',
                tag,
                flags=re.IGNORECASE,
            )
            # Remove width:/height: dentro do style inline, mantendo outras regras
            def _strip_style(sm: re.Match) -> str:
                quote = sm.group(1)
                style = sm.group(2) or ''
                style = re.sub(
                    r'(?:^|(?<=;))\s*(?:width|height)\s*:[^;]+',
                    '',
                    style,
                    flags=re.IGNORECASE,
                )
                style = re.sub(r';\s*;', ';', style).strip().strip(';').strip()
                if not style:
                    return ''
                return f' style={quote}{style}{quote}'

            tag = re.sub(
                r"""\s+style\s*=\s*(")(.*?)\1""",
                _strip_style,
                tag,
                flags=re.IGNORECASE | re.DOTALL,
            )
            tag = re.sub(
                r"""\s+style\s*=\s*(')(.*?)\1""",
                _strip_style,
                tag,
                flags=re.IGNORECASE | re.DOTALL,
            )
            return tag

        return re.sub(r'<img\b[^>]*>', _strip_img_tag, html, flags=re.IGNORECASE)

    def _generate_answer_sheet_base64(self, student: Dict, questions_data: List[Dict],
                                     test_data: Dict) -> str:
        """
        Gera imagem do formulário de resposta em base64
        """
        try:
            from app.formularios import gerar_formulario_com_qrcode
            import tempfile

            # Gerar formulário usando formularios.py
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                temp_path = tmp.name

            # Preparar dados do aluno
            student_data_complete = self._get_complete_student_data(student['id'])

            # Gerar formulário
            imagem, coordenadas_respostas, coordenadas_qr = gerar_formulario_com_qrcode(
                student['id'],
                student.get('name', student.get('nome', 'Nome não informado')),
                len(questions_data),
                temp_path,
                student_data=student_data_complete,
                test_data=test_data
            )

            if imagem:
                # Converter para base64
                img_buffer = io.BytesIO()
                imagem.save(img_buffer, format='PNG')
                img_buffer.seek(0)
                img_base64 = base64.b64encode(img_buffer.read()).decode('utf-8')

                # Limpar arquivo temporário
                try:
                    os.unlink(temp_path)
                except:
                    pass

                return img_base64

            return ''

        except Exception as e:
            logging.error(f"Erro ao gerar formulário de resposta: {str(e)}")
            return ''

    def _get_complete_student_data(self, student_id: str) -> Dict:
        """
        Obtém dados completos do aluno do banco de dados
        """
        try:
            from app.models.student import Student
            student = Student.query.get(student_id)

            if student:
                # Student pode não ter email, usar campos que existem
                return {
                    'id': str(student.id),
                    'name': student.name,
                    'registration': getattr(student, 'registration', ''),
                    'class_name': getattr(student, 'class_name', ''),
                    'class_id': str(student.class_id) if hasattr(student, 'class_id') else ''
                }

            return {}

        except Exception as e:
            logging.error(f"Erro ao buscar dados do aluno: {str(e)}")
            import traceback
            logging.error(traceback.format_exc())
            return {}

    def _get_omr_placeholder_qr_base64(self) -> str:
        """
        Retorna uma imagem PNG 1x1 branca em base64 para usar no template OMR
        quando não há dados de aluno (template base sem QR/nome).
        Evita quebrar o <img src="data:..."> do template.
        """
        buf = io.BytesIO()
        img = PILImage.new('RGB', (1, 1), (255, 255, 255))
        img.save(buf, format='PNG')
        buf.seek(0)
        return base64.b64encode(buf.read()).decode('utf-8')

    def _generate_student_overlay_pdf(
        self, student: Dict, test_data: Dict
    ) -> Optional[bytes]:
        """
        Gera um PDF A4 contendo apenas os dados variáveis do cartão OMR
        (nome, escola, turma, QR code) nas posições exatas do layout.
        Coordenadas fixas derivadas do template (COORDENADAS_OMR_OVERLAY.md);
        sem arquivo de configuração externo.
        """
        try:
            from reportlab.pdfgen.canvas import Canvas
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.utils import ImageReader
            from reportlab.lib.colors import HexColor

            # A4 em pontos (595.28 x 841.89); ReportLab: origem inferior esquerda
            buffer = io.BytesIO()
            c = Canvas(buffer, pagesize=A4)
            c.setPageSize(A4)

            # Mesma TTF do HTML (Liberation Sans via header_label_metrics). Y/QR intactos.
            from reportlab.pdfbase.pdfmetrics import stringWidth
            from app.services.cartao_resposta.header_label_metrics import (
                LABEL_FONT_SIZE,
                VALUE_MIN_SIZE,
                ensure_header_fonts_registered,
                overlay_value_x_positions,
            )

            _, FONT_NAME = ensure_header_fonts_registered()
            FONT_SIZE = LABEL_FONT_SIZE
            FONT_COLOR = HexColor('#374151')

            xs = overlay_value_x_positions()
            X_NOME = xs["nome"]
            X_ESCOLA = xs["escola"]
            X_TURMA = xs["turma"]

            Y_PDF_NAME   = 780.16  # baseline NOME COMPLETO  (linha 2)
            Y_PDF_SCHOOL = 744.31  # baseline ESCOLA          (linha 5, após ESTADO e MUNICÍPIO)
            Y_PDF_TURMA  = 732.36  # baseline TURMA           (linha 6, 1 linha abaixo de ESCOLA)
            QR_X = 441.46          # borda esquerda do qr-code-box
            QR_Y = 680.77          # borda inferior do qr-code-box
            QR_SIZE = 90
            TEXT_RIGHT = QR_X - 6

            def _clip_to_width(text: str, font: str, size: float, max_width: float) -> str:
                text = (text or '').strip()
                if not text or max_width <= 0:
                    return ''
                if stringWidth(text, font, size) <= max_width:
                    return text
                ell = '...'
                if stringWidth(ell, font, size) > max_width:
                    return ''
                trimmed = text
                while trimmed and stringWidth(trimmed + ell, font, size) > max_width:
                    trimmed = trimmed[:-1]
                return (trimmed.rstrip() + ell) if trimmed else ell

            def _fit_value_line(text: str, max_width: float):
                text = (text or '').strip()
                if not text:
                    return '', FONT_SIZE
                size = float(FONT_SIZE)
                while True:
                    if max_width > 0 and stringWidth(text, FONT_NAME, size) <= max_width:
                        return text, size
                    if size <= VALUE_MIN_SIZE:
                        return _clip_to_width(text, FONT_NAME, VALUE_MIN_SIZE, max_width), VALUE_MIN_SIZE
                    size = round(size - 0.25, 2)
                    if size < VALUE_MIN_SIZE:
                        size = VALUE_MIN_SIZE

            student_name, name_size = _fit_value_line(
                (student.get('name') or student.get('nome') or '').upper(),
                TEXT_RIGHT - X_NOME,
            )
            raw_school = (student.get('school_name') or '').strip()
            upper_school = raw_school.upper()
            if raw_school and 'NÃO INFORMADO' not in upper_school:
                school_name, school_size = _fit_value_line(upper_school, TEXT_RIGHT - X_ESCOLA)
            else:
                school_name, school_size = '', FONT_SIZE
            class_name = (student.get('class_name') or student.get('turma') or '').strip()
            grade_name = ((test_data or {}).get('grade_name') or '').strip()
            # Monta o valor completo de TURMA idêntico ao template:
            # "grade_name - class_name" → espelha {{ test_data.grade_name }} - {{ student.class_name }}
            if grade_name and class_name:
                turma_raw = f"{grade_name} - {class_name}"
            elif grade_name:
                turma_raw = grade_name
            else:
                turma_raw = class_name
            turma_display, turma_size = _fit_value_line(
                turma_raw.upper(),
                TEXT_RIGHT - X_TURMA,
            )

            c.setFillColor(FONT_COLOR)
            if student_name:
                c.setFont(FONT_NAME, name_size)
                c.drawString(X_NOME, Y_PDF_NAME, student_name)
            if school_name:
                c.setFont(FONT_NAME, school_size)
                c.drawString(X_ESCOLA, Y_PDF_SCHOOL, school_name)
            if turma_display:
                c.setFont(FONT_NAME, turma_size)
                c.drawString(X_TURMA, Y_PDF_TURMA, turma_display)

            # Prova física é a avaliação: só student_id e test_id, 12 primeiros caracteres.
            student_id = str(student.get('id', ''))[:12]
            test_id = str((test_data or {}).get('id', ''))[:12]
            qr_metadata = {"student_id": student_id, "test_id": test_id}
            import qrcode as _qrcode
            qr = _qrcode.QRCode(
                version=1,
                error_correction=_qrcode.constants.ERROR_CORRECT_L,
                box_size=10,
                border=2,
            )
            qr.add_data(json.dumps(qr_metadata))
            qr.make(fit=True)
            qr_img = qr.make_image(fill_color="black", back_color="white")
            qr_buffer = io.BytesIO()
            qr_img.save(qr_buffer, format="PNG")
            qr_buffer.seek(0)
            c.drawImage(
                ImageReader(qr_buffer),
                QR_X, QR_Y,
                width=QR_SIZE,
                height=QR_SIZE,
            )

            # ID-Grid (faixa abaixo do cabeçalho). Não altera QR_X/QR_Y/QR_SIZE.
            from app.config import Config
            if Config.ID_GRID_ENABLED:
                from app.services.cartao_resposta.identity_grid import (
                    KIND_PHYSICAL,
                    draw_identity_grid,
                )
                from app.services.cartao_resposta.identity_code_service import (
                    allocate_code,
                )
                full_student_id = str(student.get("id") or "").strip()
                full_test_id = str((test_data or {}).get("id") or "").strip()
                if full_student_id and full_test_id:
                    id_code = allocate_code(
                        KIND_PHYSICAL,
                        full_student_id,
                        test_id=full_test_id,
                    )
                    draw_identity_grid(c, id_code)

            c.save()
            buffer.seek(0)
            return buffer.read()
        except Exception as e:
            from app.services.cartao_resposta.identity_code_service import (
                IdentityCodeTableMissingError,
            )
            try:
                from app import db as _db
                _db.session.rollback()
            except Exception:
                pass
            logging.error(
                "Erro ao gerar overlay PDF do aluno %s (%s): %s",
                student.get('id', 'N/A'),
                type(e).__name__,
                e,
                exc_info=True,
            )
            if isinstance(e, IdentityCodeTableMissingError):
                raise
            raise RuntimeError(
                f"Falha ao gerar overlay OMR ({type(e).__name__}): {e}"
            ) from e

    def _map_existing_form_coordinates(self, questions_data: List[Dict]) -> Dict:
        """
        Mapeia coordenadas do formulário para compatibilidade
        """
        try:
            coordinates = {
                "subjects": {},
                "qr_code": {
                    "x": 10, "y": 100, "width": 100, "height": 100
                }
            }

            # Mapear questões por disciplina
            subjects = {}
            for question in questions_data:
                subject_id = question.get('subject_id')
                if subject_id:
                    from app.models.subject import Subject
                    subject_obj = Subject.query.get(subject_id)
                    if subject_obj:
                        subject_name = subject_obj.name
                        if subject_name not in subjects:
                            subjects[subject_name] = []
                        subjects[subject_name].append(question)

            for subject_name, subject_questions in subjects.items():
                subject_key = subject_name.lower().replace(' ', '_')
                coordinates["subjects"][subject_key] = {}

                for i, question in enumerate(subject_questions):
                    question_key = f"question_{i+1}"
                    coordinates["subjects"][subject_key][question_key] = {}

                    alternatives = question.get('alternatives', [])
                    for j, alt in enumerate(alternatives):
                        alt_id = alt.get('id', chr(65 + j))
                        coordinates["subjects"][subject_key][question_key][alt_id] = {
                            "x": 112 + (j * 50), "y": 950 + (i * 45), "radius": 10
                        }

            return coordinates

        except Exception as e:
            logging.error(f"Erro ao mapear coordenadas: {str(e)}")
            return {}

    def _load_default_logo(self) -> Optional[str]:
        """
        Carrega a logo padrão (afirme_logo.png) e converte para base64
        """
        try:
            # Caminho para a logo padrão
            assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
            logo_path = os.path.join(assets_dir, 'afirme_logo.png')
            
            if os.path.exists(logo_path):
                with open(logo_path, 'rb') as logo_file:
                    logo_data = logo_file.read()
                    logo_base64 = base64.b64encode(logo_data).decode('utf-8')
                    return logo_base64
            else:
                logging.warning(f"Logo padrão não encontrada em: {logo_path}")
                return None
                
        except Exception as e:
            logging.error(f"Erro ao carregar logo padrão: {str(e)}")
            return None

    def _load_active_cover_template(self, test_data: Optional[Dict]) -> Tuple[Optional[Any], Optional[bytes]]:
        """Carrega CoverTemplate active da avaliação, se existir. Falha → fallback Afirme."""
        try:
            from app.services.cover_templates.cover_template_service import CoverTemplateService

            test_id = (test_data or {}).get("id")
            template = CoverTemplateService.get_active_for_test(test_id)
            if not template:
                return None, None
            pdf_bytes = CoverTemplateService().load_print_pdf_bytes(template)
            if not pdf_bytes:
                return None, None
            return template, pdf_bytes
        except Exception as exc:
            logging.warning(
                "CoverTemplate indisponível; usando capa Afirme: %s",
                exc,
            )
            return None, None

    def _load_afirme_cover_asset(self) -> Tuple[Optional[str], str]:
        """Carrega nova_capa.jpeg (capa Afirme) como base64 + MIME para WeasyPrint."""
        try:
            assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
            candidates = [
                ('nova_capa.jpeg', 'image/jpeg'),
                ('nova_capa.jpg', 'image/jpeg'),
                ('capalimpa.png', 'image/png'),
            ]
            for filename, mime in candidates:
                cover_path = os.path.join(assets_dir, filename)
                if os.path.exists(cover_path):
                    with open(cover_path, 'rb') as cover_file:
                        return base64.b64encode(cover_file.read()).decode('utf-8'), mime
            logging.warning('Capa Afirme não encontrada em %s', assets_dir)
            return None, 'image/jpeg'
        except Exception as e:
            logging.error(f"Erro ao carregar capa Afirme: {str(e)}")
            return None, 'image/jpeg'

    def _load_afirme_cover_base64(self) -> Optional[str]:
        """Compatibilidade: retorna apenas o base64 da capa Afirme."""
        cover_base64, _ = self._load_afirme_cover_asset()
        return cover_base64

    def _cover_year_from_test_data(self, test_data: Optional[Dict]) -> int:
        """Ano exibido no subtítulo da capa (ex.: 9º ANO — 2026)."""
        test_data = test_data or {}
        for key in ('year', 'application_year', 'school_year'):
            value = test_data.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    pass
        return datetime.now().year

    def _generate_afirme_cover_student_overlay_pdf(
        self, student: Dict, test_data: Dict
    ) -> Optional[bytes]:
        """
        Overlay ReportLab: nome do aluno no campo ESTUDANTE da capa Afirme.
        Coordenadas calibradas sobre nova_capa.jpeg (@page afirme-cover, A4 21×29,7 cm).
        """
        try:
            from reportlab.pdfgen.canvas import Canvas
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.colors import HexColor

            student_name = (student.get('name') or student.get('nome') or '').strip()
            if not student_name:
                return None

            layout = self._get_afirme_cover_layout()
            x_pt, y_pt, font_pt = student_overlay_coords_pt(layout)
            lines = student_name_overlay_lines(student_name, layout)
            if not lines:
                return None

            FONT_NAME = 'Helvetica-Bold'
            FONT_COLOR = HexColor('#1a1a1a')
            line_height = font_pt * 1.15

            buffer = io.BytesIO()
            c = Canvas(buffer, pagesize=A4)
            c.setPageSize(A4)
            c.setFont(FONT_NAME, font_pt)
            c.setFillColor(FONT_COLOR)
            for i, line in enumerate(lines):
                c.drawString(x_pt, y_pt - (i * line_height), line)
            c.save()
            buffer.seek(0)
            return buffer.read()
        except Exception as e:
            logging.error(
                f"Erro ao gerar overlay da capa Afirme para aluno {student.get('id', 'N/A')}: {str(e)}",
                exc_info=True,
            )
            return None

    def _apply_afirme_cover_student_overlay(
        self, pdf_bytes: bytes, student: Dict, test_data: Dict
    ) -> bytes:
        """Aplica overlay do nome do aluno na primeira página (capa)."""
        overlay_bytes = self._generate_afirme_cover_student_overlay_pdf(student, test_data)
        if not overlay_bytes:
            return pdf_bytes
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
            if not reader.pages:
                return pdf_bytes
            overlay_reader = PdfReader(io.BytesIO(overlay_bytes))
            reader.pages[0].merge_page(overlay_reader.pages[0])
            out = io.BytesIO()
            writer = PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            writer.write(out)
            return out.getvalue()
        except Exception as e:
            logging.error(f"Erro ao aplicar overlay na capa: {str(e)}", exc_info=True)
            return pdf_bytes

    def _generate_qr_code_with_metadata(self, student_id: str, test_id: str, gabarito_id: str = None) -> dict:
        """
        Gera QR code com metadados simplificados (student_id, test_id e opcionalmente gabarito_id)
        
        Args:
            student_id: ID do aluno
            test_id: ID da prova
            gabarito_id: ID do gabarito central (opcional, usado para provas físicas)
        """
        try:
            qr_data = {
                'student_id': student_id,
                'test_id': test_id
            }
            
            # ✅ NOVO: Incluir gabarito_id se fornecido
            if gabarito_id:
                qr_data['gabarito_id'] = gabarito_id
            
            return qr_data

        except Exception as e:
            logging.error(f"Erro ao gerar QR code: {str(e)}")
            return {}
