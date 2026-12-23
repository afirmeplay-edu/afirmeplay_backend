# -*- coding: utf-8 -*-
"""
=============================================================================
CORRETOR OFICIAL EM PRODUÇÃO — OMR CARTÃO-RESPOSTA (AfirmePlay)
=============================================================================
Arquivo: app/services/cartao_resposta/correction_new_grid.py
Status: ATIVO — único pipeline usado nas rotas de correção atuais.

Templates calibrados:
  - app/templates/answer_sheet.html
  - app/templates/institutional_test_hybrid.html (bloco .answer-sheet)

Usado por:
  - app/routes/answer_sheet_routes.py
  - app/physical_tests/routes.py

Legado (não usar em produção; candidatos à limpeza):
  - correction_n.py, correcao_hybrid.py, answer_sheet_correction_service.py
  - answer_sheet_correction.py (pacote antigo)

PRINCÍPIO FUNDAMENTAL:
    "O template define o espaço.
     O JSON define a topologia.
     A imagem só confirma o preenchimento."

PROIBIÇÕES:
    ❌ NÃO usar ML
    ❌ NÃO usar OCR
    ❌ NÃO tentar inferir layout pela imagem
    ❌ NÃO assumir números fixos de questões/alternativas
"""

import cv2
import numpy as np
import json
import logging
import uuid
import re
from typing import Dict, List, Optional, Tuple, Any
from collections import defaultdict
from datetime import datetime
from app import db


class QrEntityNotFoundError(LookupError):
    """QR lido com sucesso, mas gabarito/aluno/prova não existe no tenant atual."""


class AnswerSheetCorrectionNewGrid:
    """
    Pipeline OMR Robusto - 9 Etapas Determinísticas
    
    Etapas:
        1. Pré-processamento
        2. Detectar âncoras A4 (4 quadrados)
        3. Normalizar para A4 lógico (2480x3508)
        4. Detectar triângulos do grid (4 triângulos)
        5. Detectar blocos de resposta
        6. Mapear JSON → Grid (CRÍTICO)
        7. Calcular centros das bolhas
        8. Detectar marcações
        9. Construir resultado
    """
    
    # Constantes de normalização A4 (300 DPI)
    A4_WIDTH_PX = 2480   # 21cm × 11.811 px/cm
    A4_HEIGHT_PX = 3508  # 29.7cm × 11.811 px/cm
    
    # Threshold de detecção de marcação (legado V1 — NÃO alterar; usado por
    # _detect_marked_bubbles_legacy e pela bolha "aluno ausente")
    FILL_THRESHOLD = 0.45  # 45% da área preenchida

    # =========================================================================
    # DETECÇÃO DE MARCAÇÃO V2 (ink-agnostic, multi-feature + decisão adaptativa)
    # Evolução in-place: mesma API de retorno {q: letra|None|INVALID}.
    # =========================================================================
    # Disco de análise (evita borda impressa ~ r*1.0). Antes: 0.65 (média só no centro).
    # 0.78 cobre anéis/rabiscos sem engolir o anel impresso da bolha.
    BUBBLE_MARK_INNER_RADIUS_RATIO = 0.78
    # Regiões concêntricas (frações do raio geométrico)
    BUBBLE_MARK_CORE_RADIUS_RATIO = 0.40
    BUBBLE_MARK_RING_INNER_RATIO = 0.55  # início do anel intermediário
    # Piso absoluto ALTO — marcações claras (caneta / grafite escuro)
    BUBBLE_MARK_SCORE_FLOOR = 28.0
    # Piso absoluto BAIXO — candidatas fracas só com evidência relativa
    BUBBLE_MARK_SCORE_FLOOR_LO = 18.0
    # Margem 1º−2º para alta confiança
    BUBBLE_MARK_SCORE_MARGIN = 14.0
    # Margem mínima para média confiança (marca fraca mas dominante)
    BUBBLE_MARK_SCORE_MARGIN_LO = 9.0
    # top − mediana das demais alternativas
    BUBBLE_MARK_REL_EVIDENCE = 9.0
    # Densidade: fração de pixels com ink_strength acima deste limiar
    BUBBLE_MARK_DENSITY_INK_ABS = 22.0
    # Pesos do score combinado (média + densidade + núcleo)
    BUBBLE_MARK_W_MEAN = 0.50
    BUBBLE_MARK_W_DENSITY = 0.40
    BUBBLE_MARK_W_CORE = 0.10
    # Blur para estimar papel local (iluminação desigual)
    BUBBLE_MARK_PAPER_BLUR_SIGMA = 14.0
    # CLAHE: desligado por padrão — em cartões reais elevava bolhas vazias
    # (borda impressa) acima do floor_hi e gerava INVALID em massa.
    # Mantido como opção experimental (clip baixo).
    BUBBLE_MARK_USE_CLAHE = False
    BUBBLE_MARK_CLAHE_CLIP = 1.5
    BUBBLE_MARK_CLAHE_TILE = 8
    # V2 é a única implementação ativa no pipeline (constante documental).
    USE_BUBBLE_DETECTION_V2 = True

    # =========================================================================
    # FASE B — geometria / ink map / template vazio (flags com fallback)
    # =========================================================================
    # B1: o grid do bloco é fixo (template CSS); só se procura o deslocamento
    # global que alinha o reticulado inteiro aos círculos impressos (Hough).
    # Com fiducial (answer_sheet.html) o desvio medido foi 1–7px em lote real;
    # sem fiducial (prova física híbrida) a origem do bloco erra dezenas de px.
    USE_GRID_REFINE_B1 = True
    GRID_REFINE_SEARCH_PX = 130.0          # janela de busca do deslocamento (±)
    GRID_REFINE_INLIER_TOL_PX = 10.0       # círculo ↔ centro alinhado
    GRID_REFINE_PITCH_TOL = 0.07           # passo ajustado: ±7% do nominal
    GRID_REFINE_MIN_INLIER_FRAC = 0.25     # mínimo de bolhas com círculo alinhado
    GRID_REFINE_EXPECTED_SHIFT_PX = 15.0   # acima disso: log de origem aproximada
    # B2: papel via dilatação elíptica (~2,6·r) + GaussianBlur σ≈10
    USE_PAPER_DILATE_B2 = True
    PAPER_DILATE_RADIUS_FACTOR = 2.6
    PAPER_DILATE_BLUR_SIGMA = 10.0
    # B3: score relativo a template de bolha vazia (mediana dos patches alinhados)
    # Default OFF até geometria estável no harness (ativável por flag).
    USE_EMPTY_TEMPLATE_B3 = False
    EMPTY_TEMPLATE_MIN_ALIGN_FRAC = 0.60
    EMPTY_TEMPLATE_MATCH_MIN = 0.35
    EMPTY_TEMPLATE_W_RESIDUAL = 0.35  # peso do residual patch−template no score

    # =========================================================================
    # FASE C — robustez em scan binário / decisão adaptativa / bleed vertical
    # =========================================================================
    # C1: suaviza ink map e usa cobertura do disco interno (~0,6·r) se binário
    USE_BINARY_ROBUST_C1 = True
    BINARY_HIST_EDGE_FRAC = 0.97
    BINARY_INK_BLUR_SIGMA = 4.5
    BINARY_INK_CLOSE_PX = 7
    BINARY_INNER_RADIUS_RATIO = 0.60
    # C2: 2ª passada com limiar relativo marca/vazio do cartão
    USE_ADAPTIVE_TWO_PASS_C2 = True
    TWO_PASS_MIN_HIGH = 6
    TWO_PASS_EMPTY_FRAC = 0.35  # limiar = vazio + frac*(marca−vazio)
    # C3: bleed vertical entre linhas consecutivas
    USE_VERTICAL_BLEED_C3 = True
    VERTICAL_BLEED_HEIGHT_ROWS = 1.30

    # =========================================================================
    # FASE D — ausente seguro / needs_review
    # =========================================================================
    # Só trata "cartão em branco" como ausente se TODOS os top scores < piso.
    ABSENT_BLANK_SCORE_MAX = 22.0

    # =========================================================================
    # CONSTANTES CALIBRADAS EMPIRICAMENTE (answer_sheet.html)
    # =========================================================================
    # ✅ VALORES FINAIS CALIBRADOS com calibrate_block_simple.py
    # A4 normalizado a 300 DPI: 1cm = 118.11px
    # ⚠️ CSS pixels ≠ DPI pixels na normalização!
    
    # Altura da linha (0.44cm CSS → 51.97px na normalização)
    ROW_HEIGHT_PX = 51.97
    
    # Raio da bolha (15px CSS → 25px calibrado na imagem normalizada)
    BUBBLE_RADIUS_PX = 25
    
    # Espaçamento entre bolhas horizontalmente (bubble + gap)
    # ⚠️ CRÍTICO: 15px + 4px CSS → 61px calibrado na imagem normalizada!
    BUBBLE_SPACING_PX = 61  # Calibrado empiricamente
    
    # Offsets iniciais (compensam borda + padding + número da questão)
    # ⚠️ CRÍTICO: Valores calibrados empiricamente!
    BLOCK_OFFSET_X = 115  # Calibrado: 31 base + 84 ajuste
    BLOCK_OFFSET_Y = 40   # Calibrado: 10 base + 30 ajuste
    
    # Valores CSS de referência (apenas documentação, não usados diretamente)
    BUBBLE_WIDTH_PX = 15           # CSS: width: 15px
    BUBBLE_HEIGHT_PX = 15          # CSS: height: 15px
    BUBBLE_GAP_PX = 4              # CSS: gap: 4px
    QUESTION_NUM_WIDTH_PX = 25     # CSS: width: 25px
    BLOCK_PADDING_TOP_PX = 8       # CSS: padding-top: 8px
    BLOCK_PADDING_LEFT_PX = 4      # CSS: padding-left: 4px

    # Centro da 1ª bolha (A) da 1ª linha, relativo à origem do bloco (TL de
    # .answer-block, obtido pelo fiducial). Derivado do CSS do answer_sheet.html
    # (box-sizing: border-box; 1px CSS = 300/96 px na A4 normalizada):
    #   X = borda 1 + padding-left 4 + .question-num 25 + .bubbles padding-left 6
    #       + meia bolha 7.5 = 43.5px CSS
    #   Y = borda 1 + padding-top 8 = 9px CSS, + meia linha (.answer-row 0.44cm)
    # Bolhas alinhadas à esquerda: 2, 3 ou 4 alternativas usam as mesmas colunas.
    CSS_PX_TO_A4 = 300.0 / 96.0
    GRID_FIRST_BUBBLE_CX_PX = 43.5 * CSS_PX_TO_A4             # ≈ 135.9
    GRID_FIRST_ROW_CY_PX = 9 * CSS_PX_TO_A4 + ROW_HEIGHT_PX / 2  # ≈ 54.1

    # =========================================================================
    # BOLHA "ALUNO AUSENTE" (bloco do aplicador) — CONSTANTES ISOLADAS
    # =========================================================================
    # NÃO reutilizar ROW_HEIGHT / BLOCK_OFFSET / BUBBLE_* das questões.
    # NÃO alterar o template HTML/CSS. Coordenadas só nesta leitura extra.
    # CSS de referência (answer_sheet.html / institutional_test_hybrid.html):
    #   .applicator-box { height: 2.6cm }
    #   .applicator-checkbox { width: 18px; height: 18px }
    #   .answer-sheet { padding-left: 2cm }
    #   .applicator-content { padding: 4px 8px }
    # A4 lógico 2480x3508 @ 300 DPI; âncoras ~0.2cm dos cantos.
    PX_PER_CM_A4 = 118.11
    CSS_PX_TO_A4 = 300.0 / 96.0  # 3.125
    APPLICATOR_BOX_HEIGHT_CM = 2.6
    APPLICATOR_CHECKBOX_CSS_PX = 18
    # A caixa do aplicador fica em posição fixa na PÁGINA (padding da folha +
    # cabeçalho 6.4cm + instruções 3.8cm), independente dos blocos de questão.
    # Medido em scans normalizados (cartão-resposta e prova física, 11/2026):
    # bolinha 1 em x≈268–274, y≈1469–1477; passo vertical 66–67px.
    # (A versão anterior media a partir do topo do bloco e passou a ler a
    # bolinha 2 quando o fiducial de bloco empurrou os blocos ~0.5cm.)
    APPLICATOR_AUSENTE_CX_PX = 272
    APPLICATOR_AUSENTE_CY_PX = 1474
    APPLICATOR_BUBBLE_PITCH_PX = 66.5
    APPLICATOR_PITCH_TOL_PX = 8.0
    APPLICATOR_COLUMN_X_TOL_PX = 8.0
    # Janela de busca da coluna de 3 bolinhas em torno da posição esperada
    APPLICATOR_SEARCH_X_PX = 70
    APPLICATOR_SEARCH_ABOVE_PX = 110
    APPLICATOR_SEARCH_BELOW_PX = 230
    # Sem a coluna completa: só aceita círculo isolado bem perto do esperado
    APPLICATOR_NEAR_MAX_OFFSET_PX = 25
    APPLICATOR_AUSENTE_RADIUS_PX = 28  # 18px CSS ≈ 56px de diâmetro

    # =========================================================================
    # FIDUCIAL LOCAL DO BLOCO (OMR V1) — .omr-block-anchor no template
    # =========================================================================
    # HTML/CSS: width/height 0.25cm, margin-bottom 0.2cm, alinhado à esquerda do bloco.
    # Âncoras A4 no warp: vértices externos inset ~0.2cm da borda da página.
    A4_ANCHOR_INSET_CM = 0.2
    BLOCK_FIDUCIAL_SIZE_CM = 0.25
    BLOCK_FIDUCIAL_GAP_CM = 0.2  # margin-bottom até .answer-block
    # Centro do fiducial → TL de .answer-block (origem dos BLOCK_OFFSET_* atuais)
    BLOCK_ANCHOR_OFFSET_X = -int(round(0.5 * BLOCK_FIDUCIAL_SIZE_CM * 118.11))  # ~-15
    BLOCK_ANCHOR_OFFSET_Y = int(
        round((0.5 * BLOCK_FIDUCIAL_SIZE_CM + BLOCK_FIDUCIAL_GAP_CM) * 118.11)
    )  # ~38
    # ROI de busca ao redor da posição esperada (±)
    BLOCK_FIDUCIAL_SEARCH_HALF_W_PX = int(0.9 * 118.11)  # ~106
    BLOCK_FIDUCIAL_SEARCH_HALF_H_PX = int(0.9 * 118.11)
    # Margem extra no ROI de leitura das bolhas
    BLOCK_ROI_MARGIN_PX = 80

    def __init__(self, debug: bool = False):
        """
        Inicializa o serviço de correção
        
        Args:
            debug: Se True, salva imagens de debug

        Localização de blocos: sempre via fiducial .omr-block-anchor (sem fallback por bordas).
        """
        self.debug = debug
        self.logger = logging.getLogger(__name__)
        self.debug_dir = "debug_corrections_new"
        # Diagnóstico por questão da última detecção V2 (não altera contrato de answers)
        self.last_bubble_diagnostics: Dict[int, Dict[str, Any]] = {}
        # Diagnóstico de geometria por bloco (Fase B1)
        self.last_geometry_diagnostics: Dict[Any, Dict[str, Any]] = {}
        # Estado por cartão (is_binary, template vazio, etc.)
        self.last_card_diagnostics: Dict[str, Any] = {}
        
        if self.debug:
            import os
            if not os.path.exists(self.debug_dir):
                os.makedirs(self.debug_dir)
            self.debug_timestamp = ""
            abspath = os.path.abspath(self.debug_dir)
            self.logger.info(f"🐛 Debug OMR ativado — imagens em: {abspath}")
        
        self.logger.info("✅ Pipeline OMR Robusto inicializado (block_fiducials=ON)")
    
    # =========================================================================
    # DETECÇÃO DE QR CODE
    # =========================================================================

    def _is_valid_omr_qr_payload(self, payload: Optional[str]) -> bool:
        """Aceita apenas payload JSON do cartão (formato legado intacto)."""
        if not payload or not isinstance(payload, str):
            return False
        text = payload.strip()
        if not text.startswith("{") or len(text) < 20:
            return False
        return (
            ("student_id" in text)
            or ("gabarito_id" in text)
            or ("test_id" in text)
        )

    def _try_decode_qr_raw(self, img: np.ndarray, try_quad: bool = True) -> Optional[str]:
        """
        Tenta decodificar QR em uma única imagem (pyzbar → OpenCV).
        Retorna a string bruta do payload ou None.
        """
        if img is None or getattr(img, "size", 0) == 0:
            return None

        # pyzbar
        try:
            from pyzbar.pyzbar import decode as zbar_decode
            codes = zbar_decode(img)
            if codes:
                payload = codes[0].data.decode("utf-8")
                if self._is_valid_omr_qr_payload(payload):
                    return payload
        except ImportError:
            pass
        except Exception:
            pass

        # OpenCV
        try:
            detector = cv2.QRCodeDetector()
            data, points, _ = detector.detectAndDecode(img)
            if self._is_valid_omr_qr_payload(data):
                return data

            if try_quad:
                if points is None:
                    try:
                        found, points = detector.detect(img)
                        if not found:
                            points = None
                    except Exception:
                        points = None
                if points is not None:
                    payload = self._decode_qr_from_quad(img, points)
                    if payload:
                        return payload
        except Exception:
            pass

        return None

    def _order_qr_quad_points(self, points: np.ndarray) -> np.ndarray:
        """Ordena 4 pontos do QR como TL, TR, BR, BL."""
        pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
        s = pts.sum(axis=1)
        diff = np.diff(pts, axis=1).reshape(-1)
        tl = pts[np.argmin(s)]
        br = pts[np.argmax(s)]
        tr = pts[np.argmin(diff)]
        bl = pts[np.argmax(diff)]
        return np.float32([tl, tr, br, bl])

    def _decode_qr_from_quad(self, gray: np.ndarray, points: np.ndarray) -> Optional[str]:
        """Warpa o QR detectado para um quadrado e tenta decodificar com upscale."""
        try:
            if len(gray.shape) == 3:
                gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
            src = self._order_qr_quad_points(points)
            for side in (200, 300, 400):
                dst = np.float32([
                    [0, 0],
                    [side - 1, 0],
                    [side - 1, side - 1],
                    [0, side - 1],
                ])
                matrix = cv2.getPerspectiveTransform(src, dst)
                warped = cv2.warpPerspective(gray, matrix, (side, side))
                for prep in (
                    warped,
                    cv2.threshold(warped, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1],
                    cv2.adaptiveThreshold(
                        warped, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                        cv2.THRESH_BINARY, 31, 5,
                    ),
                ):
                    # Evitar recursão infinita: decoders diretos sem re-warp
                    try:
                        from pyzbar.pyzbar import decode as zbar_decode
                        codes = zbar_decode(prep)
                        if codes:
                            payload = codes[0].data.decode("utf-8")
                            if self._is_valid_omr_qr_payload(payload):
                                return payload
                    except Exception:
                        pass
                    try:
                        data, _, _ = cv2.QRCodeDetector().detectAndDecode(prep)
                        if self._is_valid_omr_qr_payload(data):
                            return data
                    except Exception:
                        pass
        except Exception:
            return None
        return None

    def _iter_qr_roi_variants(self, roi: np.ndarray):
        """Gera variantes de pré-processamento para um ROI de QR (ordem: mais eficaz primeiro)."""
        blur = cv2.GaussianBlur(roi, (0, 0), 1.0)
        sharpened = cv2.addWeighted(roi, 1.8, blur, -0.8, 0)
        _, otsu = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        adaptive = cv2.adaptiveThreshold(
            roi, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 5
        )
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(roi)
        return (
            ("raw", roi),
            ("sharpen", sharpened),
            ("otsu", otsu),
            ("adaptive", adaptive),
            ("clahe", clahe),
        )

    def _decode_qr_roi_cascade(self, roi: np.ndarray, label: str) -> Optional[str]:
        """Tenta decodificar um ROI com variantes e upscales (limitado por tamanho)."""
        if roi is None or roi.size == 0:
            return None

        rh, rw = roi.shape[:2]
        # Se o ROI já é grande, poucos upscales bastam
        if max(rh, rw) >= 280:
            scales = (1, 2)
        elif max(rh, rw) >= 160:
            scales = (1, 2, 3)
        else:
            scales = (2, 3, 4, 5)

        for prep_name, prep in self._iter_qr_roi_variants(roi):
            for scale in scales:
                if scale == 1:
                    candidate = prep
                else:
                    interp = (
                        cv2.INTER_NEAREST
                        if prep_name in ("otsu", "adaptive")
                        else cv2.INTER_CUBIC
                    )
                    candidate = cv2.resize(
                        prep, None, fx=scale, fy=scale, interpolation=interp
                    )
                payload = self._try_decode_qr_raw(candidate, try_quad=False)
                if payload:
                    self.logger.info(
                        f"✅ QR Code detectado via ROI ({label}, {prep_name}"
                        f"{'' if scale == 1 else f' x{scale}'})"
                    )
                    return payload
        return None

    def _find_qr_density_crops(self, gray: np.ndarray) -> List[np.ndarray]:
        """
        Localiza recortes candidatos ao QR no cabeçalho (canto superior direito)
        por densidade de pixels escuros — busca em miniatura para ficar rápido.
        """
        h, w = gray.shape[:2]
        y1, y2 = int(h * 0.02), int(h * 0.20)
        x1, x2 = int(w * 0.60), int(w * 0.99)
        region = gray[y1:y2, x1:x2]
        if region.size == 0:
            return []

        # Trabalha em escala reduzida e mapeia de volta
        target_w = 320
        scale = min(1.0, target_w / float(region.shape[1]))
        small = (
            region
            if scale >= 0.999
            else cv2.resize(region, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        )
        sh, sw = small.shape[:2]
        crops = []
        seen = set()

        for win in (48, 64, 80):
            if win >= min(sh, sw):
                continue
            best = None
            step = max(4, win // 6)
            for yy in range(0, sh - win, step):
                for xx in range(0, sw - win, step):
                    patch = small[yy:yy + win, xx:xx + win]
                    dark = float(np.mean(patch < 140))
                    if not (0.28 < dark < 0.55):
                        continue
                    std = float(patch.std())
                    score = std * (1.0 - abs(dark - 0.40))
                    if best is None or score > best[0]:
                        best = (score, xx, yy, win)
            if best is None:
                continue
            _, xx, yy, win = best
            # mapear para coordenadas da imagem original
            ox = int(xx / scale)
            oy = int(yy / scale)
            owin = int(win / scale)
            for pad in (10, 20):
                xa = max(0, x1 + ox - pad)
                ya = max(0, y1 + oy - pad)
                xb = min(w, x1 + ox + owin + pad)
                yb = min(h, y1 + oy + owin + pad)
                key = (xa, ya, xb, yb)
                if key in seen:
                    continue
                seen.add(key)
                crop = gray[ya:yb, xa:xb]
                if crop.size:
                    crops.append(crop)
        return crops[:6]

    def _detectar_qr_code_via_roi(self, gray: np.ndarray) -> Optional[str]:
        """
        Cascata para scans com muita luz / QR pequeno:
        recorta o canto superior direito (posição fixa do template) e tenta
        upscale + pré-processamentos locais. Formato do payload inalterado.
        """
        h, w = gray.shape[:2]
        # Crops relativos ao template (QR no header à direita) — do mais justo ao amplo
        roi_boxes = [
            (0.02, 0.16, 0.70, 0.98),
            (0.00, 0.20, 0.62, 1.00),
            (0.00, 0.22, 0.55, 1.00),
            (0.00, 0.28, 0.50, 1.00),
        ]

        self.logger.info("🔍 Tentando QR via ROI (canto superior direito)...")

        for y1r, y2r, x1r, x2r in roi_boxes:
            y1, y2 = int(h * y1r), int(h * y2r)
            x1, x2 = int(w * x1r), int(w * x2r)
            roi = gray[y1:y2, x1:x2]
            payload = self._decode_qr_roi_cascade(
                roi, f"box=y{y1r:.2f}-{y2r:.2f}/x{x1r:.2f}-{x2r:.2f}"
            )
            if payload:
                return payload

        for idx, crop in enumerate(self._find_qr_density_crops(gray)):
            payload = self._decode_qr_roi_cascade(crop, f"density#{idx}")
            if payload:
                return payload

        return None

    # QR novo grava os 12 primeiros caracteres do UUID (com hífen).
    # Cartões já impressos continuam com o UUID inteiro.
    QR_ID_PREFIX_LEN = 12

    def _resolve_qr_id(self, model, raw: Optional[str], label: str) -> Optional[str]:
        """
        UUID completo volta como está.
        Prefixo de até 12 caracteres vira o id único que começa com esse texto.
        """
        if raw is None:
            return None
        text = str(raw).strip()
        if not text:
            return None
        if len(text) > self.QR_ID_PREFIX_LEN:
            return text

        matches = model.query.filter(model.id.startswith(text)).limit(2).all()
        if len(matches) == 1:
            return str(matches[0].id)
        if not matches:
            self.logger.error(f"❌ {label} não encontrado para o prefixo {text}")
        else:
            self.logger.error(f"❌ Prefixo ambíguo de {label}: {text}")
        return None

    def _parse_qr_payload(self, qr_data_str: str) -> Optional[Dict[str, str]]:
        """Parseia JSON do QR. Aceita UUID completo ou prefixo de 12 caracteres."""
        import json as json_module

        try:
            qr_data = json_module.loads(qr_data_str)
            gabarito_raw = qr_data.get("gabarito_id")
            student_raw = qr_data.get("student_id")
            test_raw = qr_data.get("test_id")

            if not gabarito_raw and not test_raw:
                self.logger.error("❌ Nem gabarito_id nem test_id encontrados no QR Code")
                self.logger.error(f"Dados do QR Code: {qr_data_str[:100]}...")
                return None

            from app.models.answerSheetGabarito import AnswerSheetGabarito
            from app.models.student import Student
            from app.models.test import Test

            gabarito_id = self._resolve_qr_id(AnswerSheetGabarito, gabarito_raw, "Gabarito")
            student_id = self._resolve_qr_id(Student, student_raw, "Aluno")
            test_id = self._resolve_qr_id(Test, test_raw, "Prova")

            # QR foi lido; falha de lookup NÃO deve virar "QR não detectado".
            if gabarito_raw and not gabarito_id:
                raise QrEntityNotFoundError(
                    "Cartão não encontrado no sistema para o código QR lido."
                )
            if student_raw and not student_id:
                raise QrEntityNotFoundError(
                    "Aluno não encontrado no sistema para o código QR lido."
                )
            if test_raw and not test_id:
                raise QrEntityNotFoundError(
                    "Prova não encontrada no sistema para o código QR lido."
                )

            if test_id and not gabarito_id:
                self.logger.info(f"🔍 QR Code com test_id (prova física): {test_id[:8]}...")

            self.logger.info("✅ QR Code decodificado com sucesso!")
            if gabarito_id:
                self.logger.info(f"   Gabarito: {gabarito_id[:8]}...")
            if student_id:
                self.logger.info(f"   Aluno: {student_id[:8]}...")
            if test_id:
                self.logger.info(f"   Test: {test_id[:8]}...")

            return {
                "gabarito_id": gabarito_id,
                "student_id": student_id,
                "test_id": test_id,
            }
        except json_module.JSONDecodeError as e:
            self.logger.error(f"❌ Erro ao decodificar JSON do QR Code: {str(e)}")
            self.logger.error(f"Dados recebidos: {qr_data_str[:200]}...")
            return None
        except QrEntityNotFoundError:
            raise
        except Exception as e:
            self.logger.error(f"❌ Erro ao processar QR Code: {str(e)}")
            return None

    def _detectar_qr_code(self, img: np.ndarray) -> Optional[Dict[str, str]]:
        """
        Detecta e decodifica QR Code no cartão resposta.
        Mantém o formato JSON legado (student_id + gabarito_id/test_id).

        Returns:
            Dict com gabarito_id, student_id, test_id ou None
        """
        self.logger.info("🔍 Iniciando detecção de QR Code...")

        if len(img.shape) == 3:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        else:
            gray = img.copy()

        qr_data_str = None
        h, w = gray.shape[:2]
        large_image = max(h, w) >= 1600

        # 1) pyzbar na imagem original/gray (caminho estável de produção)
        try:
            from pyzbar.pyzbar import decode

            sources = [("imagem original", img), ("grayscale", gray)]
            if large_image:
                scale = min(1.0, 1400.0 / float(max(h, w)))
                if scale < 0.999:
                    small = cv2.resize(
                        gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
                    )
                    sources.append(("miniatura", small))

            for label, source in sources:
                qr_codes = decode(source)
                if qr_codes:
                    payload = qr_codes[0].data.decode("utf-8")
                    if self._is_valid_omr_qr_payload(payload):
                        qr_data_str = payload
                        self.logger.info(f"✅ QR Code detectado com pyzbar ({label})")
                        break
        except ImportError:
            self.logger.warning("⚠️ pyzbar não disponível, tentando OpenCV...")
        except Exception as e:
            self.logger.warning(f"⚠️ Erro ao usar pyzbar: {str(e)}")

        # 2) ROI no grayscale original
        if not qr_data_str:
            try:
                qr_data_str = self._detectar_qr_code_via_roi(gray)
            except Exception as e:
                self.logger.warning(f"⚠️ Erro na detecção QR via ROI: {str(e)}")

        # 3) Low-res: ROI após upscale 2x (só se ainda falhou)
        if not qr_data_str and max(h, w) < 1400:
            try:
                gray_up = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
                qr_data_str = self._detectar_qr_code_via_roi(gray_up)
            except Exception as e:
                self.logger.warning(f"⚠️ Erro na detecção QR via ROI (upscale): {str(e)}")

        # 4) OpenCV (+ retificação)
        if not qr_data_str:
            try:
                self.logger.debug("Tentando OpenCV QRCodeDetector...")
                for source in (img, gray):
                    payload = self._try_decode_qr_raw(source)
                    if payload:
                        qr_data_str = payload
                        self.logger.info("✅ QR Code detectado com OpenCV")
                        break
            except Exception as e:
                self.logger.warning(f"⚠️ Erro ao usar OpenCV QRCodeDetector: {str(e)}")

        # 5) Reforço final
        if not qr_data_str:
            try:
                from pyzbar.pyzbar import decode

                equalized = cv2.equalizeHist(gray)
                qr_codes = decode(equalized)
                if qr_codes:
                    payload = qr_codes[0].data.decode("utf-8")
                    if self._is_valid_omr_qr_payload(payload):
                        qr_data_str = payload
                        self.logger.info("✅ QR Code detectado com pyzbar (equalizado)")

                if not qr_data_str and not large_image:
                    enlarged = cv2.resize(
                        gray, (w * 2, h * 2), interpolation=cv2.INTER_CUBIC
                    )
                    qr_codes = decode(enlarged)
                    if qr_codes:
                        payload = qr_codes[0].data.decode("utf-8")
                        if self._is_valid_omr_qr_payload(payload):
                            qr_data_str = payload
                            self.logger.info("✅ QR Code detectado com pyzbar (aumentado)")
            except ImportError:
                pass
            except Exception as e:
                self.logger.warning(f"⚠️ Erro no fallback pyzbar reforçado: {str(e)}")

        if not qr_data_str:
            self.logger.error("❌ QR Code não encontrado após todas as tentativas")
            self.logger.error("Dicas:")
            self.logger.error("  - Verifique se o QR code está visível na imagem")
            self.logger.error("  - Aumente a resolução da imagem (mínimo 1000x1400)")
            self.logger.error("  - Certifique-se que o QR code tem pelo menos 100x100px")
            return None

        return self._parse_qr_payload(qr_data_str)
    
    def _criar_gabarito_de_test(self, test_id: str):
        """
        Cria gabarito temporário a partir dos dados da prova (Test).
        Usado quando prova física foi corrigida sem ter gabarito gerado antes.
        
        Args:
            test_id: ID da prova
        
        Returns:
            Objeto temporário com atributos: id, correct_answers, blocks_config, num_questions, use_blocks
            ou None se falhar
        """
        try:
            from app.models.test import Test
            from app.models.testQuestion import TestQuestion
            from app.models.question import Question
            
            # Buscar prova
            test = Test.query.get(test_id)
            if not test:
                self.logger.error(f"❌ Prova {test_id} não encontrada")
                return None
            
            # Buscar questões ordenadas
            test_questions = TestQuestion.query.filter_by(
                test_id=test_id
            ).order_by(TestQuestion.order).all()
            
            if not test_questions:
                self.logger.error(f"❌ Prova {test_id} não tem questões")
                return None
            
            # Montar correct_answers
            correct_answers = {}
            for i, tq in enumerate(test_questions, start=1):
                question = Question.query.get(tq.question_id)
                if question:
                    correct_answers[str(i)] = question.correct_answer
                else:
                    self.logger.warning(f"⚠️ Questão {tq.question_id} não encontrada")
                    correct_answers[str(i)] = 'A'  # Fallback
            
            num_questions = len(correct_answers)
            self.logger.info(f"📝 Gabarito montado com {num_questions} questões")
            
            # Criar topology padrão (4 blocos de 26 questões)
            blocks_config = {
                'use_blocks': True,
                'num_blocks': 4,
                'questions_per_block': 26,
                'topology': {
                    'blocks': []
                }
            }
            
            # Montar topology
            for block_num in range(1, 5):
                start_q = (block_num - 1) * 26 + 1
                end_q = min(block_num * 26, num_questions)
                
                block_questions = []
                for q_num in range(start_q, end_q + 1):
                    block_questions.append({
                        'q': q_num,
                        'alternatives': ['A', 'B', 'C', 'D']
                    })
                
                blocks_config['topology']['blocks'].append({
                    'block_id': block_num,
                    'questions': block_questions
                })
            
            # Criar objeto temporário (não salva no banco)
            class GabaritoTemp:
                def __init__(self):
                    self.id = f"temp_{test_id}"
                    self.correct_answers = correct_answers
                    self.blocks_config = blocks_config
                    self.num_questions = num_questions
                    self.use_blocks = True
            
            self.logger.info(f"✅ Gabarito temporário criado para test_id {test_id[:8]}...")
            return GabaritoTemp()
            
        except Exception as e:
            self.logger.error(f"❌ Erro ao criar gabarito de test: {str(e)}")
            return None
    
    # =========================================================================
    # ETAPA 1: PRÉ-PROCESSAMENTO
    # =========================================================================
    
    def _preprocess_image(self, img: np.ndarray) -> Dict[str, np.ndarray]:
        """
        Pré-processamento padrão da imagem
        
        Args:
            img: Imagem colorida (BGR)
        
        Returns:
            Dict com: gray, blur, thresh, edges
        """
        # Converter para grayscale
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        
        # Gaussian blur para reduzir ruído
        blur = cv2.GaussianBlur(gray, (5, 5), 0)
        
        # Threshold adaptativo (melhor para iluminação irregular)
        thresh = cv2.adaptiveThreshold(
            blur, 255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY_INV,
            11, 2
        )
        
        # Detecção de bordas
        edges = cv2.Canny(blur, 50, 150)
        
        return {
            "gray": gray,
            "blur": blur,
            "thresh": thresh,
            "edges": edges
        }
    
    # =========================================================================
    # ETAPA 2: DETECTAR ÂNCORAS A4
    # =========================================================================

    def _detect_a4_anchors(self, img: np.ndarray, edges: np.ndarray = None) -> Optional[Dict]:
        """
        Detecta 4 quadrados pretos nos cantos (âncoras A4).

        Estabilidade (compatibilidade primeiro):
          1) Método clássico (Otsu global) — o que já salvava cartões em produção
          2) Fallback ROI por canto — só se o clássico falhar
          3) Fallback só é aceito se a geometria for um retângulo plausível

        Template/bolhas/triângulos intactos; destino do warp continua A4 lógico fixo.
        """
        classic = self._detect_a4_anchors_classic(img, aspect_lo=0.9, aspect_hi=1.1)
        if classic is not None:
            self.logger.info("✅ Âncoras A4 via método clássico (0.9–1.1)")
            self._log_and_debug_anchors(img, classic, "classic")
            return classic

        # Mesmo algoritmo clássico com aspect um pouco mais tolerante
        classic_relaxed = self._detect_a4_anchors_classic(img, aspect_lo=0.85, aspect_hi=1.15)
        if classic_relaxed is not None:
            self.logger.info("✅ Âncoras A4 via método clássico relaxado (0.85–1.15)")
            self._log_and_debug_anchors(img, classic_relaxed, "classic_relaxed")
            return classic_relaxed

        self.logger.info("ℹ️ Clássico falhou — tentando fallback ROI de canto...")
        corner = self._detect_a4_anchors_corner_roi(img)
        if corner is None:
            self.logger.warning("❌ Âncoras A4 não detectadas (clássico + ROI)")
            return None

        if not self._anchors_geometry_plausible(corner, img.shape[1], img.shape[0]):
            self.logger.warning(
                "❌ Fallback ROI rejeitado: geometria das âncoras não é retângulo plausível"
            )
            return None

        self.logger.info("✅ Âncoras A4 via fallback ROI de canto (geometria OK)")
        self._log_and_debug_anchors(img, corner, "corner_roi")
        return corner

    def _log_and_debug_anchors(self, img: np.ndarray, ordered: Dict, tag: str) -> None:
        self.logger.info(f"   [{tag}] TL={ordered['TL']}, TR={ordered['TR']}")
        self.logger.info(f"   [{tag}] BR={ordered['BR']}, BL={ordered['BL']}")
        if self.debug:
            img_debug = img.copy()
            for label, vertex in ordered.items():
                vx, vy = int(vertex[0]), int(vertex[1])
                cv2.circle(img_debug, (vx, vy), 15, (0, 255, 0), -1)
                cv2.putText(
                    img_debug,
                    f"{label}:{tag[:3]}",
                    (vx + 20, vy),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    (0, 255, 0),
                    2,
                )
            self._save_debug_image("01_a4_anchors_detected.jpg", img_debug)

    def _anchors_geometry_plausible(
        self, anchors: Dict, img_width: int, img_height: int
    ) -> bool:
        """
        Exige retângulo/paralelogramo plausível cobrindo a folha.
        Evita aceitar blobs errados no fallback ROI.
        """
        try:
            tl = np.array(anchors["TL"], dtype=np.float64)
            tr = np.array(anchors["TR"], dtype=np.float64)
            br = np.array(anchors["BR"], dtype=np.float64)
            bl = np.array(anchors["BL"], dtype=np.float64)

            # Ordem de cantos
            if not (tl[0] < tr[0] and bl[0] < br[0] and tl[1] < bl[1] and tr[1] < br[1]):
                return False

            top = np.linalg.norm(tr - tl)
            bottom = np.linalg.norm(br - bl)
            left = np.linalg.norm(bl - tl)
            right = np.linalg.norm(br - tr)
            if min(top, bottom, left, right) < 1:
                return False

            # Lados opostos similares (paralelogramo)
            if abs(top - bottom) / max(top, bottom) > 0.18:
                return False
            if abs(left - right) / max(left, right) > 0.18:
                return False

            # Deve cobrir boa parte da imagem (marcadores nos cantos da folha)
            width_px = float((tr[0] + br[0]) / 2.0 - (tl[0] + bl[0]) / 2.0)
            height_px = float((bl[1] + br[1]) / 2.0 - (tl[1] + tr[1]) / 2.0)
            width_cov = width_px / float(img_width)
            height_cov = height_px / float(img_height)
            if width_cov < 0.70 or height_cov < 0.70:
                return False

            # Proporção A4 aproximada em pixels (h/w ~ 1.414), com folga para skew
            page_aspect = height_px / max(width_px, 1e-6)
            if not (1.15 < page_aspect < 1.75):
                return False

            # Fechamento do paralelogramo: TL+BR ≈ TR+BL
            diag_err = np.linalg.norm((tl + br) - (tr + bl))
            diag_scale = max(top, left)
            if diag_err / diag_scale > 0.08:
                return False

            return True
        except Exception:
            return False

    def _detect_a4_anchors_classic(
        self,
        img: np.ndarray,
        aspect_lo: float = 0.9,
        aspect_hi: float = 1.1,
    ) -> Optional[Dict]:
        """
        Método clássico de produção: Otsu global + 4 vértices + canto + aspect.
        """
        try:
            if len(img.shape) == 3:
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            else:
                gray = img.copy()

            img_height, img_width = gray.shape[:2]
            img_area = img_width * img_height

            _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
            contours, _ = cv2.findContours(binary, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)

            min_area = img_area * 0.0001
            max_area = img_area * 0.002
            margin_x = img_width * 0.1
            margin_y = img_height * 0.1

            squares = []
            for cnt in contours:
                peri = cv2.arcLength(cnt, True)
                approx = cv2.approxPolyDP(cnt, 0.04 * peri, True)
                if len(approx) != 4:
                    continue
                area = cv2.contourArea(approx)
                if not (min_area < area < max_area):
                    continue
                x, y, w, h = cv2.boundingRect(approx)
                aspect_ratio = w / float(h) if h > 0 else 0
                if not (aspect_lo < aspect_ratio < aspect_hi):
                    continue
                M = cv2.moments(approx)
                if M["m00"] == 0:
                    continue
                cx = int(M["m10"] / M["m00"])
                cy = int(M["m01"] / M["m00"])
                near_left = cx < margin_x
                near_right = cx > img_width - margin_x
                near_top = cy < margin_y
                near_bottom = cy > img_height - margin_y
                is_near_corner = (
                    (near_left and near_top)
                    or (near_right and near_top)
                    or (near_right and near_bottom)
                    or (near_left and near_bottom)
                )
                if not is_near_corner:
                    continue
                squares.append({"contour": approx, "center": (cx, cy), "area": area})

            if len(squares) < 4:
                self.logger.debug(
                    f"Clássico ({aspect_lo}-{aspect_hi}): {len(squares)}/4 quadrados"
                )
                return None

            corners = {"TL": [], "TR": [], "BR": [], "BL": []}
            for s in squares:
                cx, cy = s["center"]
                if cx < img_width / 2 and cy < img_height / 2:
                    corners["TL"].append(s)
                elif cx >= img_width / 2 and cy < img_height / 2:
                    corners["TR"].append(s)
                elif cx >= img_width / 2 and cy >= img_height / 2:
                    corners["BR"].append(s)
                else:
                    corners["BL"].append(s)

            if any(not items for items in corners.values()):
                return None

            corner_targets = {
                "TL": (0, 0),
                "TR": (img_width - 1, 0),
                "BR": (img_width - 1, img_height - 1),
                "BL": (0, img_height - 1),
            }
            ordered = {}
            for corner, items in corners.items():
                tx, ty = corner_targets[corner]
                best_square = min(
                    items,
                    key=lambda s: (s["center"][0] - tx) ** 2 + (s["center"][1] - ty) ** 2,
                )
                vertices = best_square["contour"].reshape(-1, 2)
                if corner == "TL":
                    distances = vertices[:, 0] + vertices[:, 1]
                    corner_vertex = vertices[np.argmin(distances)]
                elif corner == "TR":
                    scores = vertices[:, 0] - vertices[:, 1]
                    corner_vertex = vertices[np.argmax(scores)]
                elif corner == "BR":
                    distances = vertices[:, 0] + vertices[:, 1]
                    corner_vertex = vertices[np.argmax(distances)]
                else:
                    scores = vertices[:, 0] - vertices[:, 1]
                    corner_vertex = vertices[np.argmin(scores)]
                ordered[corner] = [float(corner_vertex[0]), float(corner_vertex[1])]

            return ordered
        except Exception as e:
            self.logger.debug(f"Clássico falhou com exceção: {e}")
            return None

    def _detect_a4_anchors_corner_roi(self, img: np.ndarray) -> Optional[Dict]:
        """
        Fallback: busca LOCAL em ROI de cada canto + inferência do 4º.
        """
        try:
            if len(img.shape) == 3:
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            else:
                gray = img.copy()

            img_height, img_width = gray.shape[:2]
            img_area = float(img_width * img_height)
            min_area = img_area * 0.00005
            max_area = img_area * 0.003
            frac = 0.14

            regions = {
                "TL": (0, int(img_height * frac), 0, int(img_width * frac)),
                "TR": (0, int(img_height * frac), int(img_width * (1 - frac)), img_width),
                "BR": (
                    int(img_height * (1 - frac)),
                    img_height,
                    int(img_width * (1 - frac)),
                    img_width,
                ),
                "BL": (int(img_height * (1 - frac)), img_height, 0, int(img_width * frac)),
            }
            targets = {
                "TL": (0.0, 0.0),
                "TR": (float(img_width - 1), 0.0),
                "BR": (float(img_width - 1), float(img_height - 1)),
                "BL": (0.0, float(img_height - 1)),
            }

            ordered: Dict[str, List[float]] = {}
            for corner, (y1, y2, x1, x2) in regions.items():
                crop = gray[y1:y2, x1:x2]
                if crop.size == 0:
                    continue
                best = None
                for binary in self._corner_binaries(crop):
                    binary = binary.copy()
                    binary[0, :] = 0
                    binary[-1, :] = 0
                    binary[:, 0] = 0
                    binary[:, -1] = 0
                    contours, _ = cv2.findContours(
                        binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                    )
                    tx, ty = targets[corner]
                    for cnt in contours:
                        area = float(cv2.contourArea(cnt))
                        if area < min_area or area > max_area:
                            continue
                        x, y, bw, bh = cv2.boundingRect(cnt)
                        if bw < 4 or bh < 4:
                            continue
                        fill = area / float(bw * bh)
                        if fill < 0.50:
                            continue
                        aspect = bw / float(bh)
                        if not (0.45 < aspect < 2.2):
                            continue
                        cx = x1 + x + bw / 2.0
                        cy = y1 + y + bh / 2.0
                        dist2 = (cx - tx) ** 2 + (cy - ty) ** 2
                        score = (-dist2) + (fill * 80.0) + min(area, 400.0)
                        if best is None or score > best["score"]:
                            best = {"score": score, "box": (x1 + x, y1 + y, bw, bh)}

                if best is None:
                    continue
                bx, by, bw, bh = best["box"]
                if corner == "TL":
                    ordered[corner] = [float(bx), float(by)]
                elif corner == "TR":
                    ordered[corner] = [float(bx + bw - 1), float(by)]
                elif corner == "BR":
                    ordered[corner] = [float(bx + bw - 1), float(by + bh - 1)]
                else:
                    ordered[corner] = [float(bx), float(by + bh - 1)]

            if len(ordered) == 3:
                inferred = self._infer_missing_a4_anchor(ordered)
                if inferred:
                    corner, vertex = inferred
                    ordered[corner] = vertex
                    self.logger.info(
                        f"ℹ️ Âncora {corner} inferida por paralelogramo: {vertex}"
                    )

            if len(ordered) < 4:
                missing = [c for c in ("TL", "TR", "BR", "BL") if c not in ordered]
                self.logger.warning(
                    f"❌ ROI de canto: {len(ordered)}/4. Ausentes: {missing}"
                )
                return None

            return ordered
        except Exception as e:
            self.logger.error(f"❌ Erro no fallback ROI de canto: {str(e)}", exc_info=True)
            return None

    def _corner_binaries(self, crop: np.ndarray) -> List[np.ndarray]:
        """Thresholds locais para achar o marcador preto no ROI do canto."""
        binaries = []
        _, otsu = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        binaries.append(otsu)
        for thr in (80, 100, 120, 140):
            _, b = cv2.threshold(crop, thr, 255, cv2.THRESH_BINARY_INV)
            binaries.append(b)
        adaptive = cv2.adaptiveThreshold(
            crop, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 21, 5
        )
        binaries.append(adaptive)
        return binaries

    def _infer_missing_a4_anchor(
        self, ordered: Dict[str, List[float]]
    ) -> Optional[Tuple[str, List[float]]]:
        """Infere o canto faltante: TL + BR = TR + BL (paralelogramo)."""
        missing = [c for c in ("TL", "TR", "BR", "BL") if c not in ordered]
        if len(missing) != 1:
            return None
        corner = missing[0]
        try:
            if corner == "TL":
                tr = np.array(ordered["TR"], dtype=np.float64)
                bl = np.array(ordered["BL"], dtype=np.float64)
                br = np.array(ordered["BR"], dtype=np.float64)
                pt = tr + bl - br
            elif corner == "TR":
                tl = np.array(ordered["TL"], dtype=np.float64)
                br = np.array(ordered["BR"], dtype=np.float64)
                bl = np.array(ordered["BL"], dtype=np.float64)
                pt = tl + br - bl
            elif corner == "BR":
                tl = np.array(ordered["TL"], dtype=np.float64)
                tr = np.array(ordered["TR"], dtype=np.float64)
                bl = np.array(ordered["BL"], dtype=np.float64)
                pt = tr + bl - tl
            else:  # BL
                tl = np.array(ordered["TL"], dtype=np.float64)
                tr = np.array(ordered["TR"], dtype=np.float64)
                br = np.array(ordered["BR"], dtype=np.float64)
                pt = tl + br - tr
            return corner, [float(pt[0]), float(pt[1])]
        except Exception:
            return None

    # =========================================================================
    # ETAPA 3: NORMALIZAR PARA A4
    # =========================================================================
    
    def _normalize_to_a4(self, img: np.ndarray, anchors: Dict) -> np.ndarray:
        """
        Normaliza imagem para A4 lógico FIXO (2480x3508 pixels a 300 DPI)
        
        Args:
            img: Imagem original
            anchors: Dict {"TL": [x,y], "TR": [x,y], "BR": [x,y], "BL": [x,y]}
        
        Returns:
            Imagem normalizada com tamanho FIXO
        """
        # Pontos de origem (4 vértices dos quadrados detectados)
        src_pts = np.float32([
            anchors["TL"],  # Top-Left
            anchors["TR"],  # Top-Right
            anchors["BR"],  # Bottom-Right
            anchors["BL"]   # Bottom-Left
        ])
        
        # Pontos de destino (A4 lógico)
        dst_pts = np.float32([
            [0, 0],                                # TL
            [self.A4_WIDTH_PX, 0],                # TR
            [self.A4_WIDTH_PX, self.A4_HEIGHT_PX], # BR
            [0, self.A4_HEIGHT_PX]                 # BL
        ])
        
        # Calcular matriz de transformação
        matrix = cv2.getPerspectiveTransform(src_pts, dst_pts)
        
        # Aplicar warp
        warped = cv2.warpPerspective(img, matrix, (self.A4_WIDTH_PX, self.A4_HEIGHT_PX))
        
        self.logger.info(f"✅ Imagem normalizada para A4 lógico ({self.A4_WIDTH_PX}x{self.A4_HEIGHT_PX})")
        
        if self.debug:
            self._save_debug_image("03_normalized_a4.jpg", warped)
        
        return warped
    
    # =========================================================================
    # ETAPA 4: ÁREA DO GRID (BASEADA NO TEMPLATE FIXO)
    # =========================================================================
    
    def _get_grid_area_from_template(self, img_a4: np.ndarray) -> Dict:
        """
        Calcula área do grid baseada nas coordenadas FIXAS do template HTML
        
        TEMPLATE HTML (.answer-grid-wrapper):
            - padding: 0.3cm 0.6cm 1.5cm 0.6cm (top right bottom left)
            - height: 13.5cm
            - Posição: após header, instruções, bloco aplicador
        
        .answer-sheet padding: 1.2cm 2cm 2.2cm 2cm
        
        A4 normalizado: 2480x3508px @ 300 DPI
        1cm = 11.811 pixels @ 300 DPI
        
        Returns:
            Dict com x, y, w, h da área do grid
        """
        # Conversão: 1cm = 11.811px @ 300 DPI
        CM_TO_PX = 11.811
        
        # answer-sheet padding
        sheet_padding_top = 1.2 * CM_TO_PX     # 14.17px
        sheet_padding_right = 2.0 * CM_TO_PX   # 23.62px
        sheet_padding_left = 2.0 * CM_TO_PX    # 23.62px
        
        # Cálculo baseado no template:
        # Top: sheet_padding_top + header(~6.4cm) + instruções(~3.8cm) + aplicador(~2.6cm)
        # Aproximadamente: 1.2 + 6.4 + 3.8 + 2.6 = 14cm
        grid_top = 14.0 * CM_TO_PX  # ~165px
        
        # answer-grid-wrapper dimensions
        wrapper_padding_top = 0.3 * CM_TO_PX      # 3.54px
        wrapper_padding_right = 0.6 * CM_TO_PX    # 7.09px
        wrapper_padding_bottom = 1.5 * CM_TO_PX   # 17.72px
        wrapper_padding_left = 0.6 * CM_TO_PX     # 7.09px
        
        wrapper_height = 13.5 * CM_TO_PX  # 159.45px
        
        # Largura do wrapper: A4 width - sheet padding left/right - wrapper padding left/right
        wrapper_width = self.A4_WIDTH_PX - sheet_padding_left - sheet_padding_right - wrapper_padding_left - wrapper_padding_right
        
        # Área útil do grid (dentro do wrapper, excluindo padding)
        grid_x = int(sheet_padding_left + wrapper_padding_left)
        grid_y = int(grid_top + wrapper_padding_top)
        grid_w = int(wrapper_width)
        grid_h = int(wrapper_height - wrapper_padding_top - wrapper_padding_bottom)
        
        self.logger.info(f"✅ Área do grid calculada do template: x={grid_x}, y={grid_y}, w={grid_w}, h={grid_h}")
        
        return {
            "x": grid_x,
            "y": grid_y,
            "w": grid_w,
            "h": grid_h
        }
    
    def _detect_grid_triangles(self, img_a4: np.ndarray, edges: np.ndarray) -> Optional[List[Dict]]:
        """
        Detecta 4 triângulos pretos delimitando o grid
        
        Estratégia robusta:
            - Detecta TODOS os triângulos (pode ser mais de 4)
            - Remove duplicatas (triângulos muito próximos)
            - Seleciona os 4 MAIORES
        
        Returns:
            Lista [TL, TR, BR, BL] ou None se inválido
        """
        # Converter para grayscale se necessário
        if len(img_a4.shape) == 3:
            gray = cv2.cvtColor(img_a4, cv2.COLOR_BGR2GRAY)
        else:
            gray = img_a4.copy()
        
        all_triangles = []
        
        # ========================================
        # ESTRATÉGIA 1: Threshold Otsu padrão
        # ========================================
        self.logger.info("   Tentando threshold Otsu...")
        _, binary1 = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        if self.debug:
            self._save_debug_image("04a_triangles_binary_otsu.jpg", binary1)
        triangles1 = self._extract_triangles_from_binary(binary1)
        self.logger.info(f"   Otsu: {len(triangles1)} triângulos")
        all_triangles.extend(triangles1)
        
        # ========================================
        # ESTRATÉGIA 2: Adaptive threshold
        # ========================================
        self.logger.info("   Tentando adaptive threshold...")
        binary2 = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                       cv2.THRESH_BINARY_INV, 11, 2)
        if self.debug:
            self._save_debug_image("04b_triangles_binary_adaptive.jpg", binary2)
        triangles2 = self._extract_triangles_from_binary(binary2)
        self.logger.info(f"   Adaptive: {len(triangles2)} triângulos")
        all_triangles.extend(triangles2)
        
        # ========================================
        # ESTRATÉGIA 3: Otsu com blur
        # ========================================
        self.logger.info("   Tentando Otsu com blur...")
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        _, binary3 = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        if self.debug:
            self._save_debug_image("04c_triangles_binary_otsu_blur.jpg", binary3)
        triangles3 = self._extract_triangles_from_binary(binary3)
        self.logger.info(f"   Otsu+Blur: {len(triangles3)} triângulos")
        all_triangles.extend(triangles3)
        
        self.logger.info(f"   {len(all_triangles)} triângulos detectados (antes de filtrar duplicatas)")
        
        # Remove duplicatas (triângulos muito próximos)
        candidates = self._remove_duplicate_triangles(all_triangles, min_dist=20)
        
        self.logger.info(f"   {len(candidates)} triângulos após remover duplicatas")
        
        # Validar quantidade mínima
        if len(candidates) < 4:
            self.logger.error(f"❌ REJEIÇÃO: Apenas {len(candidates)} triângulos detectados (necessário pelo menos 4)")
            return None
        
        # Se detectou mais de 4, pegar os 4 MAIORES
        if len(candidates) > 4:
            self.logger.info(f"   Selecionando os 4 maiores de {len(candidates)} triângulos")
            candidates = sorted(candidates, key=lambda t: t["area"], reverse=True)[:4]
        
        # Ordenar: TL, TR, BR, BL
        centers = np.array([(t["cx"], t["cy"]) for t in candidates], dtype="float32")
        soma = centers.sum(axis=1)
        diff = np.diff(centers, axis=1).flatten()
        
        tl_idx = np.argmin(soma)
        br_idx = np.argmax(soma)
        tr_idx = np.argmin(diff)
        bl_idx = np.argmax(diff)
        
        # Garantir índices diferentes
        if len(set([tl_idx, tr_idx, br_idx, bl_idx])) != 4:
            # Fallback: ordenar manualmente
            centers_list = centers.tolist()
            tl = min(centers_list, key=lambda p: p[0] + p[1])
            br = max(centers_list, key=lambda p: p[0] + p[1])
            remaining = [p for p in centers_list if p != tl and p != br]
            tr = min(remaining, key=lambda p: p[0] - p[1])
            bl = [p for p in remaining if p != tr][0]
            
            # Encontrar os triângulos correspondentes
            ordered = []
            for target in [tl, tr, br, bl]:
                for t in candidates:
                    if abs(t["cx"] - target[0]) < 1 and abs(t["cy"] - target[1]) < 1:
                        ordered.append(t)
                        break
        else:
            ordered = [
                candidates[tl_idx],
                candidates[tr_idx],
                candidates[br_idx],
                candidates[bl_idx]
            ]
        
        self.logger.info("✅ 4 triângulos detectados e ordenados")
        
        if self.debug:
            img_debug = img_a4.copy()
            labels = ["TL", "TR", "BR", "BL"]
            for i, (t, label) in enumerate(zip(ordered, labels)):
                cx, cy = t["cx"], t["cy"]
                cv2.circle(img_debug, (cx, cy), 15, (0, 255, 0), -1)
                cv2.putText(img_debug, label, (cx+20, cy), 
                          cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 3)
            self._save_debug_image("04_grid_triangles_detected.jpg", img_debug)
        
        return ordered
    
    def _extract_triangles_from_binary(self, binary: np.ndarray) -> List[Dict]:
        """
        Extrai triângulos de uma imagem binária
        
        Args:
            binary: Imagem binária (threshold aplicado)
        
        Returns:
            Lista de triângulos detectados
        """
        triangles = []
        min_triangle_area = 100  # Área mínima
        max_triangle_area = 800  # Área máxima
        
        # Usar RETR_TREE para pegar todos os contornos
        contours, _ = cv2.findContours(binary, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        
        count_3vertices = 0
        count_area_ok = 0
        
        for cnt in contours:
            # Aproximar contorno
            epsilon = 0.04 * cv2.arcLength(cnt, True)
            approx = cv2.approxPolyDP(cnt, epsilon, True)
            
            # Filtro 1: Exatamente 3 vértices
            if len(approx) != 3:
                continue
            
            count_3vertices += 1
            area = cv2.contourArea(approx)
            
            # Filtro 2: Área dentro do intervalo
            if not (min_triangle_area < area < max_triangle_area):
                continue
            
            count_area_ok += 1
            
            # Calcular centro
            M = cv2.moments(approx)
            if M["m00"] != 0:
                cx = int(M["m10"] / M["m00"])
                cy = int(M["m01"] / M["m00"])
                triangles.append({
                    'contour': approx,
                    'cx': cx,
                    'cy': cy,
                    'area': area
                })
        
        self.logger.debug(f"      Contornos totais: {len(contours)}, 3 vértices: {count_3vertices}, área OK: {count_area_ok}, final: {len(triangles)}")
        
        return triangles
    
    def _remove_duplicate_triangles(self, triangles: List[Dict], min_dist: int = 20) -> List[Dict]:
        """
        Remove triângulos duplicados com base na proximidade dos centros
        
        Args:
            triangles: Lista de triângulos detectados
            min_dist: Distância mínima em pixels para considerar triângulos distintos
        
        Returns:
            Lista de triângulos únicos (mantém o de maior área em caso de duplicata)
        """
        if len(triangles) <= 1:
            return triangles
        
        unique = []
        
        for tri in triangles:
            cx, cy = tri['cx'], tri['cy']
            found_duplicate = False
            duplicate_idx = -1
            
            # Verificar se já existe um triângulo muito próximo
            for idx, u in enumerate(unique):
                ux, uy = u['cx'], u['cy']
                # Calcular distância euclidiana
                dist = np.hypot(cx - ux, cy - uy)
                
                if dist < min_dist:
                    # Triângulos muito próximos - manter o de maior área
                    if tri['area'] > u['area']:
                        duplicate_idx = idx
                    found_duplicate = True
                    break
            
            if found_duplicate:
                # Substituir o duplicado pelo novo (se tiver maior área)
                if duplicate_idx >= 0:
                    unique[duplicate_idx] = tri
            else:
                # Triângulo único, adicionar
                unique.append(tri)
        
        return unique
    
    # =========================================================================
    # ETAPA 5: DETECTAR BLOCOS
    # =========================================================================
    
    def _calculate_grid_area(self, triangles: List[Dict]) -> Dict:
        """Calcula área do grid baseado nos 4 triângulos"""
        min_x = min(t["cx"] for t in triangles)
        max_x = max(t["cx"] for t in triangles)
        min_y = min(t["cy"] for t in triangles)
        max_y = max(t["cy"] for t in triangles)
        
        margin = 20
        
        return {
            "x": min_x - margin,
            "y": min_y - margin,
            "w": (max_x - min_x) + (2 * margin),
            "h": (max_y - min_y) + (2 * margin)
        }

    # =========================================================================
    # FIDUCIAL LOCAL DO BLOCO (OMR V1)
    # =========================================================================

    def _expected_block_fiducial_centers(self, num_blocks: int) -> List[Tuple[float, float]]:
        """
        Centros esperados dos .omr-block-anchor no A4 lógico 2480×3508.
        Layout: grid CSS repeat(4, 1fr); blocos ocupam as primeiras N colunas.
        """
        px = self.PX_PER_CM_A4
        inset = self.A4_ANCHOR_INSET_CM
        # Origem do warp ≈ canto externo da âncora A4 (inset 0.2cm)
        grid_x0 = (2.0 - inset + 0.6) * px
        grid_x1 = self.A4_WIDTH_PX - (2.0 - inset + 0.6) * px
        grid_w = grid_x1 - grid_x0
        gap = 0.4 * px
        col_w = (grid_w - 3 * gap) / 4.0

        # Topo esperado de .answer-block (cm a partir do warp origin)
        # sheet 1.2 + header 6.4 + instr 3.8 + aplic 2.6 + wrap-pad 0.3
        # + block-header (~1.0cm: min-height 2.5em + labels A–D) + fiducial 0.25 + gap 0.2
        # Calibrado vs scans A4: bloco medido y≈1837 → fórmula com header 1.0cm
        block_top_y = (
            (1.2 - inset) * px
            + 6.4 * px
            + 3.8 * px
            + 2.6 * px
            + 0.3 * px
            + 1.0 * px
            + self.BLOCK_FIDUCIAL_SIZE_CM * px
            + self.BLOCK_FIDUCIAL_GAP_CM * px
        )
        half = 0.5 * self.BLOCK_FIDUCIAL_SIZE_CM * px
        fid_cy = block_top_y - self.BLOCK_FIDUCIAL_GAP_CM * px - half

        centers = []
        n = max(1, min(int(num_blocks), 4))
        for i in range(n):
            col_left = grid_x0 + i * (col_w + gap)
            fid_cx = col_left + half
            centers.append((float(fid_cx), float(fid_cy)))
        return centers

    def _block_roi_size_from_config(self, block_config: Dict) -> Tuple[int, int]:
        """Tamanho do ROI de leitura a partir da topologia (não depende da borda)."""
        questions = block_config.get("questions", []) or []
        num_rows = max(len(questions), 1)
        max_alts = 4
        for q in questions:
            alts = q.get("alternatives") or []
            if len(alts) > max_alts:
                max_alts = len(alts)
        w = int(self.BLOCK_OFFSET_X + max_alts * self.BUBBLE_SPACING_PX + self.BLOCK_ROI_MARGIN_PX)
        h = int(self.BLOCK_OFFSET_Y + num_rows * self.ROW_HEIGHT_PX + self.BLOCK_ROI_MARGIN_PX)
        # Largura mínima próxima à coluna do grid (~1/4 da área útil)
        w = max(w, int(0.15 * self.A4_WIDTH_PX))
        h = max(h, int(self.BLOCK_OFFSET_Y + 3 * self.ROW_HEIGHT_PX + self.BLOCK_ROI_MARGIN_PX))
        return w, h

    def _detect_single_block_fiducial(
        self, gray_a4: np.ndarray, expected_cx: float, expected_cy: float, block_idx: int
    ) -> Optional[Dict]:
        """Procura um quadrado sólido preto numa ROI centrada na posição esperada."""
        h, w = gray_a4.shape[:2]
        half_w = self.BLOCK_FIDUCIAL_SEARCH_HALF_W_PX
        half_h = self.BLOCK_FIDUCIAL_SEARCH_HALF_H_PX
        x0 = max(0, int(expected_cx - half_w))
        y0 = max(0, int(expected_cy - half_h))
        x1 = min(w, int(expected_cx + half_w))
        y1 = min(h, int(expected_cy + half_h))
        if x1 - x0 < 20 or y1 - y0 < 20:
            return None

        roi = gray_a4[y0:y1, x0:x1]
        blur = cv2.GaussianBlur(roi, (3, 3), 0)
        _, thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

        kernel = np.ones((3, 3), np.uint8)
        closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel, iterations=1)

        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        expected_side = self.BLOCK_FIDUCIAL_SIZE_CM * self.PX_PER_CM_A4
        min_side = expected_side * 0.45
        max_side = expected_side * 2.2
        min_area = (expected_side * 0.4) ** 2
        max_area = (expected_side * 2.4) ** 2

        best = None
        best_score = float("inf")

        for cnt in contours:
            bx, by, bw, bh = cv2.boundingRect(cnt)
            if bw < min_side or bh < min_side or bw > max_side or bh > max_side:
                continue
            bbox_area = float(bw * bh)
            if bbox_area < min_area or bbox_area > max_area:
                continue
            aspect = bw / float(bh) if bh > 0 else 0
            if not (0.55 < aspect < 1.8):
                continue
            contour_area = float(cv2.contourArea(cnt))
            fill = contour_area / bbox_area if bbox_area > 0 else 0
            if fill < 0.35:
                continue

            patch = closed[by:by + bh, bx:bx + bw]
            density = float(cv2.countNonZero(patch)) / bbox_area if bbox_area > 0 else 0
            if density < 0.35:
                continue

            cx = x0 + bx + bw / 2.0
            cy = y0 + by + bh / 2.0
            dist = (cx - expected_cx) ** 2 + (cy - expected_cy) ** 2
            score = dist - 50.0 * fill - 50.0 * density
            if score < best_score:
                best_score = score
                best = {
                    "anchor_x": float(cx),
                    "anchor_y": float(cy),
                    "bbox": (int(x0 + bx), int(y0 + by), int(bw), int(bh)),
                    "fill": float(fill),
                    "density": float(density),
                    "block_idx": block_idx,
                    "expected_cx": float(expected_cx),
                    "expected_cy": float(expected_cy),
                }

        return best

    def _detect_blocks_via_fiducials(
        self,
        img_a4: np.ndarray,
        num_blocks_expected: int,
        blocks_topology: List[Dict],
    ) -> Optional[List[Dict]]:
        """
        Localiza blocos via .omr-block-anchor (ROI esperada + quadrado sólido).
        Retorna lista compatível {x,y,w,h,...} ou None se não achar todos.
        """
        self.logger.info("[OMR] Block fiducial detection enabled")
        self.logger.info(f"[OMR] Expected block fiducials: {num_blocks_expected}")

        if num_blocks_expected <= 0:
            return None

        if len(img_a4.shape) == 3:
            gray = cv2.cvtColor(img_a4, cv2.COLOR_BGR2GRAY)
        else:
            gray = img_a4.copy()

        expected = self._expected_block_fiducial_centers(num_blocks_expected)
        if len(expected) != num_blocks_expected:
            self.logger.error(
                f"[OMR] Expected centers mismatch: {len(expected)} vs {num_blocks_expected}"
            )
            return None

        detected = []
        for i, (ecx, ecy) in enumerate(expected):
            hit = self._detect_single_block_fiducial(gray, ecx, ecy, i)
            if hit is None:
                self.logger.warning(
                    f"[OMR] Fiducial {i} NOT found near expected=({ecx:.0f},{ecy:.0f})"
                )
                continue
            self.logger.info(
                f"[OMR] Fiducial {i} detected at x={hit['anchor_x']:.1f}, y={hit['anchor_y']:.1f}"
            )
            detected.append(hit)

        if len(detected) != num_blocks_expected:
            self.logger.error("[OMR] Block fiducial detection failed")
            self.logger.error(f"[OMR] Expected: {num_blocks_expected}")
            self.logger.error(f"[OMR] Detected: {len(detected)}")
            return None

        used = set()
        ordered_hits = []
        for i, (ecx, ecy) in enumerate(expected):
            best_j = None
            best_d = float("inf")
            for j, hit in enumerate(detected):
                if j in used:
                    continue
                d = (hit["anchor_x"] - ecx) ** 2 + (hit["anchor_y"] - ecy) ** 2
                if d < best_d:
                    best_d = d
                    best_j = j
            if best_j is None:
                return None
            used.add(best_j)
            ordered_hits.append(detected[best_j])

        blocks = []
        img_h, img_w = gray.shape[:2]
        for i, hit in enumerate(ordered_hits):
            ax, ay = hit["anchor_x"], hit["anchor_y"]
            bx = int(round(ax + self.BLOCK_ANCHOR_OFFSET_X))
            by = int(round(ay + self.BLOCK_ANCHOR_OFFSET_Y))

            block_config = blocks_topology[i] if i < len(blocks_topology) else {}
            rw, rh = self._block_roi_size_from_config(block_config)

            bx = max(0, min(bx, img_w - 1))
            by = max(0, min(by, img_h - 1))
            rw = min(rw, img_w - bx)
            rh = min(rh, img_h - by)

            self.logger.info(f"[OMR] Block {i} origin: x={bx}, y={by} (w={rw}, h={rh})")

            blocks.append({
                "x": bx,
                "y": by,
                "w": rw,
                "h": rh,
                "anchor_x": ax,
                "anchor_y": ay,
                "source": "block_fiducial",
                "area": float(rw * rh),
                "aspect_ratio": rw / float(rh) if rh else 0,
            })

        if self.debug:
            self._debug_draw_block_fiducials(img_a4, blocks, expected)

        return blocks

    def _debug_draw_block_fiducials(
        self,
        img_a4: np.ndarray,
        blocks: List[Dict],
        expected_centers: List[Tuple[float, float]],
    ) -> None:
        """Overlay: fiducial, origem do bloco, ROI e centros das bolhas (cálculo atual)."""
        img_debug = img_a4.copy()
        if len(img_debug.shape) == 2:
            img_debug = cv2.cvtColor(img_debug, cv2.COLOR_GRAY2BGR)

        for ecx, ecy in expected_centers:
            cv2.circle(img_debug, (int(ecx), int(ecy)), 8, (255, 128, 0), 2)

        for i, block in enumerate(blocks):
            ax = int(round(block.get("anchor_x", 0)))
            ay = int(round(block.get("anchor_y", 0)))
            bx, by = block["x"], block["y"]
            bw, bh = block["w"], block["h"]

            side = int(round(self.BLOCK_FIDUCIAL_SIZE_CM * self.PX_PER_CM_A4))
            cv2.rectangle(
                img_debug,
                (ax - side // 2, ay - side // 2),
                (ax + side // 2, ay + side // 2),
                (0, 255, 255),
                2,
            )
            cv2.circle(img_debug, (ax, ay), 3, (0, 255, 255), -1)

            cv2.drawMarker(
                img_debug, (bx, by), (0, 0, 255), cv2.MARKER_CROSS, 24, 2
            )
            cv2.putText(
                img_debug, f"B{i} origin", (bx + 8, by - 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2,
            )

            cv2.rectangle(img_debug, (bx, by), (bx + bw, by + bh), (0, 255, 0), 2)

            max_rows = max(1, int((bh - self.BLOCK_OFFSET_Y) / self.ROW_HEIGHT_PX))
            max_rows = min(max_rows, 26)
            for row_idx in range(max_rows):
                cy = int(self.GRID_FIRST_ROW_CY_PX + self.ROW_HEIGHT_PX * row_idx)
                if cy >= bh:
                    break
                for col_idx in range(4):
                    cx = int(
                        self.GRID_FIRST_BUBBLE_CX_PX + col_idx * self.BUBBLE_SPACING_PX
                    )
                    if cx >= bw:
                        break
                    cv2.circle(
                        img_debug, (bx + cx, by + cy), 4, (255, 0, 255), 1
                    )

        self._save_debug_image("05c_block_fiducials.jpg", img_debug)

    # =========================================================================
    # ETAPA 6: MAPEAR JSON → GRID (🔴 CRÍTICA)
    # =========================================================================
    
    def _map_topology_to_grid(self, block_roi: np.ndarray, block_config: Dict) -> Optional[Dict]:
        """
        🔴 FUNÇÃO MAIS IMPORTANTE DO SISTEMA
        
        Mapeia topologia do JSON para um grid matemático
        
        A IMAGEM NÃO DEFINE NADA
        O JSON DEFINE TUDO
        
        Args:
            block_roi: ROI do bloco (apenas para dimensões)
            block_config: {
                "block_id": 1,
                "questions": [
                    {"q": 1, "alternatives": ["A","B","C"]},
                    {"q": 2, "alternatives": ["A","B","C","D"]},
                    ...
                ]
            }
        
        Returns:
            Grid completo com posições calculadas
        """
        block_height, block_width = block_roi.shape[:2]
        
        # Obter questões do JSON
        questions = block_config.get("questions", [])
        num_rows = len(questions)
        
        # 🔍 DEBUG: Mostrar topologia recebida
        block_id = block_config.get("block_id", "?")
        self.logger.info(f"🔍 Bloco {block_id} - Topologia JSON:")
        for q in questions[:3]:  # Mostrar primeiras 3 questões
            self.logger.info(f"   Q{q.get('q')}: {q.get('alternatives')}")
        if len(questions) > 3:
            self.logger.info(f"   ... (total: {len(questions)} questões)")
        
        if num_rows == 0:
            self.logger.error("❌ Nenhuma questão no bloco")
            return None
        
        # ⚠️ VALORES FIXOS DO CSS - NÃO CALCULAR PELA IMAGEM!
        row_height = self.ROW_HEIGHT_PX  # FIXO: 51.97px (0.44cm a 300 DPI)
        
        # 🔍 DEBUG: Logs detalhados das dimensões
        self.logger.info(f"📐 Dimensões do bloco ROI: {block_width}x{block_height}px")
        self.logger.info(f"📐 row_height (CALIBRADO): {row_height:.2f}px")
        self.logger.info(
            f"📐 1ª bolha (fixa, CSS): X={self.GRID_FIRST_BUBBLE_CX_PX:.1f}px, "
            f"Y={self.GRID_FIRST_ROW_CY_PX:.1f}px"
        )
        self.logger.info(f"📐 Bolha radius: {self.BUBBLE_RADIUS_PX}px, spacing: {self.BUBBLE_SPACING_PX}px (CALIBRADOS)")
        
        grid_map = {
            "num_rows": num_rows,
            "row_height": row_height,
            "block_width": block_width,
            "block_height": block_height,
            "questions": []
        }
        
        for row_idx, question in enumerate(questions):
            q_num = question.get("q")
            alternatives = question.get("alternatives", [])
            num_cols = len(alternatives)
            
            if num_cols == 0:
                self.logger.warning(f"⚠️ Questão {q_num} sem alternativas, pulando")
                continue
            
            # Centro vertical da linha (geometria fixa do template)
            cy = self.GRID_FIRST_ROW_CY_PX + (row_height * row_idx)
            
            # 🔍 DEBUG: Log detalhado da primeira questão
            if row_idx == 0:
                self.logger.info(f"📐 Primeira questão (Q{q_num}): {num_cols} alternativas")
                self.logger.info(f"   cy: {cy:.2f}px (1ª linha={self.GRID_FIRST_ROW_CY_PX:.1f} + row={row_idx} * {row_height:.2f})")
            
            question_map = {
                "q_num": q_num,
                "row_idx": row_idx,
                "cy": cy,
                "num_cols": num_cols,
                "alternatives": []
            }
            
            for col_idx, alt_letter in enumerate(alternatives):
                # Centro horizontal (geometria fixa; espaçamento medido em scans)
                cx = self.GRID_FIRST_BUBBLE_CX_PX + (col_idx * self.BUBBLE_SPACING_PX)
                
                # 🔍 DEBUG: Log da primeira alternativa da primeira questão
                if row_idx == 0 and col_idx == 0:
                    self.logger.info(f"   Primeira alternativa ({alt_letter}):")
                    self.logger.info(f"   cx: {cx:.2f}px (coluna A={self.GRID_FIRST_BUBBLE_CX_PX:.1f} + col={col_idx} * spacing={self.BUBBLE_SPACING_PX})")
                
                question_map["alternatives"].append({
                    "letter": alt_letter,
                    "col_idx": col_idx,
                    "cx": cx
                })
            
            grid_map["questions"].append(question_map)
        
        self.logger.info(
            f"✅ Grid mapeado: {num_rows} questões, "
            f"larguras de coluna variáveis"
        )
        
        if self.debug:
            self.logger.debug(f"   Row height (CSS FIXO): {row_height:.2f}px")
            bubble_spacing = self.BUBBLE_WIDTH_PX + self.BUBBLE_GAP_PX
            for q in grid_map["questions"][:3]:
                self.logger.debug(
                    f"   Q{q['q_num']}: {q['num_cols']} alternativas, "
                    f"espaçamento={bubble_spacing}px ({self.BUBBLE_WIDTH_PX}px + {self.BUBBLE_GAP_PX}px gap)"
                )
        
        # ✅ VALIDAÇÃO: Verificar se cálculo está consistente com CSS
        if len(grid_map["questions"]) >= 2:
            q1_cy = grid_map["questions"][0]["cy"]
            q2_cy = grid_map["questions"][1]["cy"]
            calculado_row_height = q2_cy - q1_cy
            esperado_row_height = self.ROW_HEIGHT_PX  # CSS FIXO
            
            diff = abs(calculado_row_height - esperado_row_height)
            if diff > 0.1:  # Margem de erro 0.1px (float)
                self.logger.warning(
                    f"⚠️ Espaçamento vertical inconsistente! "
                    f"CSS esperado: {esperado_row_height:.2f}px, "
                    f"Calculado: {calculado_row_height:.2f}px"
                )
            else:
                self.logger.debug(f"✓ Espaçamento vertical OK (CSS: {esperado_row_height:.2f}px)")
        
        return grid_map
    
    # =========================================================================
    # ETAPA 7: CALCULAR CENTROS DAS BOLHAS
    # =========================================================================
    
    def _extract_block_roi(
        self, img_a4: np.ndarray, block: Dict
    ) -> Tuple[np.ndarray, int, int]:
        """
        Recorta o bloco com margem igual à janela de busca do B1, para que o
        reticulado verdadeiro esteja sempre dentro do recorte mesmo quando a
        origem do bloco é aproximada (sem fiducial). Retorna (roi, ox, oy):
        posição da origem do bloco dentro do roi.
        """
        x, y, w, h = block["x"], block["y"], block["w"], block["h"]
        pad = int(self.GRID_REFINE_SEARCH_PX) if self.USE_GRID_REFINE_B1 else 0
        img_h, img_w = img_a4.shape[:2]
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(img_w, x + w + pad), min(img_h, y + h + pad)
        return img_a4[y0:y1, x0:x1], x - x0, y - y0

    def _calculate_bubble_centers(
        self, grid_map: Dict, origin: Tuple[int, int] = (0, 0)
    ) -> List[Dict]:
        """
        Calcula centros e raios de TODAS as bolhas matematicamente.
        `origin` = posição da origem do bloco dentro do ROI recortado.

        Returns:
            Lista de bolhas com cx, cy, r
        """
        ox, oy = origin
        # ⚠️ RAIO FIXO DO CSS - NÃO CALCULAR DINAMICAMENTE!
        # .bubble { width: 15px; height: 15px; }
        bubble_radius = int(self.BUBBLE_RADIUS_PX)
        
        self.logger.info(f"🔍 Raio das bolhas (CSS FIXO): {bubble_radius}px")
        
        bubbles = []
        
        for question in grid_map["questions"]:
            q_num = question["q_num"]
            cy = int(question["cy"] + oy)

            for alt in question["alternatives"]:
                cx = int(alt["cx"] + ox)
                letter = alt["letter"]
                
                bubbles.append({
                    "q_num": q_num,
                    "alternative": letter,
                    "cx": cx,
                    "cy": cy,
                    "r": bubble_radius
                })
        
        self.logger.info(f"✅ {len(bubbles)} centros de bolhas calculados")
        return bubbles

    # =========================================================================
    # FASE B1 — REFINO DE GRID POR BLOCO
    # =========================================================================

    def _hough_circles_in_block(self, gray: np.ndarray) -> List[Tuple[int, int, int]]:
        """Círculos impressos via Hough (passo grosso B1 — estável em scan binário)."""
        r = int(self.BUBBLE_RADIUS_PX)
        blur = cv2.GaussianBlur(gray, (5, 5), 1.2)
        circles = cv2.HoughCircles(
            blur,
            cv2.HOUGH_GRADIENT,
            dp=1.2,
            minDist=max(20, int(r * 1.1)),
            param1=80,
            param2=22,
            minRadius=max(14, r - 8),
            maxRadius=r + 10,
        )
        if circles is None:
            return []
        return [
            (int(round(c[0])), int(round(c[1])), int(round(c[2])))
            for c in circles[0]
        ]

    def _refine_block_grid(
        self,
        block_roi: np.ndarray,
        grid_map: Dict,
        bubbles: List[Dict],
        block_id: Any = None,
    ) -> Tuple[List[Dict], Dict[str, Any]]:
        """
        B1: alinha o grid fixo do bloco aos círculos impressos.

        A topologia das bolhas é fixa (template CSS); variam só a origem do
        bloco (~0–7px com fiducial; dezenas de px na prova física sem fiducial)
        e a escala de impressão/scan (passo ±~4%).

        Método: cada par (círculo Hough, centro nominal) vota num deslocamento.
        Para cada candidato forte, ajusta-se x = ax + px·col e y = ay + py·row
        pelos círculos alinhados (passo limitado a ±GRID_REFINE_PITCH_TOL) e
        reconta-se. Vence o reticulado que alinha MAIS círculos; empate → menor
        deslocamento. Um reticulado deslocado de ±1 linha/coluna deixa uma
        linha/coluna sem círculo e perde na contagem — sem depender de tinta.

        Retorna (bubbles_ajustadas, diagnóstico).
        """
        diag: Dict[str, Any] = {
            "enabled": True,
            "used_refined": False,
            "coarse_method": None,
            "n_hits_coarse": 0,
            "n_inliers": 0,
            "n_nominal": len(bubbles),
            "median_dx": None,
            "median_dy": None,
            "large_shift": False,
            "fallback_reason": None,
        }
        if not self.USE_GRID_REFINE_B1 or not bubbles:
            diag["enabled"] = False
            diag["fallback_reason"] = "flag_off_or_empty"
            return bubbles, diag

        if len(block_roi.shape) == 3:
            gray = cv2.cvtColor(block_roi, cv2.COLOR_BGR2GRAY)
        else:
            gray = block_roi

        circles = self._hough_circles_in_block(gray)
        diag["n_hits_coarse"] = len(circles)
        if not circles:
            diag["fallback_reason"] = "no_printed_circles"
            return bubbles, diag
        circ = np.array([(float(c[0]), float(c[1])) for c in circles])
        nominal = np.array([(float(b["cx"]), float(b["cy"])) for b in bubbles])

        col_of, row_of = {}, {}
        for qm in grid_map.get("questions", []):
            for alt in qm.get("alternatives", []):
                col_of[(qm["q_num"], alt["letter"])] = int(alt["col_idx"])
                row_of[(qm["q_num"], alt["letter"])] = int(qm["row_idx"])
        cols = np.array([col_of.get((b["q_num"], b["alternative"]), 0) for b in bubbles], float)
        rows = np.array([row_of.get((b["q_num"], b["alternative"]), 0) for b in bubbles], float)

        search = float(self.GRID_REFINE_SEARCH_PX)
        tol = float(self.GRID_REFINE_INLIER_TOL_PX)
        pitch_tol = float(self.GRID_REFINE_PITCH_TOL)
        sp0 = float(self.BUBBLE_SPACING_PX)
        rh0 = float(self.ROW_HEIGHT_PX)
        # origem nominal do reticulado (col 0 / row 0) no roi
        ax0 = float(np.median(nominal[:, 0] - sp0 * cols))
        ay0 = float(np.median(nominal[:, 1] - rh0 * rows))

        def _lattice(ax, px, ay, py):
            return np.stack([ax + px * cols, ay + py * rows], axis=1)

        def _match(pts):
            d = np.hypot(
                circ[:, None, 0] - pts[None, :, 0],
                circ[:, None, 1] - pts[None, :, 1],
            )
            j = d.argmin(axis=1)
            ok = d[np.arange(len(circ)), j] <= tol
            return ok, j

        def _fit_axis(vals, idx, pitch_nom, a_cur, p_cur):
            if len(np.unique(idx)) >= 2:
                p_, a_ = np.polyfit(idx, vals, 1)
                if abs(p_ / pitch_nom - 1.0) <= pitch_tol:
                    return float(a_), float(p_)
            # passo inválido/indeterminado: mantém passo, ajusta só a origem
            return float(np.median(vals - p_cur * idx)), p_cur

        def _fit_and_count(dx, dy):
            ax, px, ay, py = ax0 + dx, sp0, ay0 + dy, rh0
            ok, j = _match(_lattice(ax, px, ay, py))
            for _ in range(3):
                if ok.sum() < 2:
                    break
                ax, px = _fit_axis(circ[ok, 0], cols[j[ok]], sp0, ax, px)
                ay, py = _fit_axis(circ[ok, 1], rows[j[ok]], rh0, ay, py)
                ok, j = _match(_lattice(ax, px, ay, py))
            return int(ok.sum()), ax, px, ay, py

        # Votos: deslocamentos círculo − nominal dentro da janela de busca
        sh = (circ[:, None, :] - nominal[None, :, :]).reshape(-1, 2)
        sh = sh[(np.abs(sh[:, 0]) <= search) & (np.abs(sh[:, 1]) <= search)]
        cands = [(0.0, 0.0)]
        if len(sh):
            bins = np.round(sh / tol).astype(int)
            uniq, counts = np.unique(bins, axis=0, return_counts=True)
            for k in np.argsort(-counts)[:12]:
                m = np.all(bins == uniq[k], axis=1)
                cands.append((float(np.median(sh[m, 0])), float(np.median(sh[m, 1]))))

        best = None
        for dx0, dy0 in cands:
            n, ax, px, ay, py = _fit_and_count(dx0, dy0)
            shift = float(np.hypot(ax - ax0, ay - ay0))
            key = (n, -shift)
            if best is None or key > best[0]:
                best = (key, ax, px, ay, py)

        min_inl = max(4, int(round(self.GRID_REFINE_MIN_INLIER_FRAC * len(bubbles))))
        n_inl = 0 if best is None else best[0][0]
        if n_inl < min_inl:
            diag["fallback_reason"] = "few_inliers"
            diag["n_inliers"] = n_inl
            self.logger.warning(
                f"⚠️ [B1] Bloco {block_id}: grid fixo sem ajuste "
                f"({n_inl} círculos alinhados, mínimo {min_inl})"
            )
            return bubbles, diag

        _, ax, px, ay, py = best
        dx, dy = ax - ax0, ay - ay0
        large = max(abs(dx), abs(dy)) > float(self.GRID_REFINE_EXPECTED_SHIFT_PX)
        pts = _lattice(ax, px, ay, py)

        refined = []
        for b, (cx, cy) in zip(bubbles, pts):
            nb = dict(b)
            nb["cx_nominal"] = b["cx"]
            nb["cy_nominal"] = b["cy"]
            nb["cx"] = int(round(cx))
            nb["cy"] = int(round(cy))
            refined.append(nb)

        diag.update(
            {
                "used_refined": True,
                "coarse_method": "lattice_vote",
                "n_inliers": n_inl,
                "median_dx": dx,
                "median_dy": dy,
                "a_x": ax,
                "d_x": px,
                "a_y": ay,
                "b_y": py,
                "large_shift": large,
            }
        )
        self.logger.info(
            f"✅ [B1] Bloco {block_id}: grid alinhado dx={dx:+.1f} dy={dy:+.1f} "
            f"passo={px:.1f}x{py:.1f} ({n_inl}/{len(bubbles)} círculos"
            f"{', deslocamento grande — origem do bloco aproximada' if large else ''})"
        )
        return refined, diag

    def _build_empty_bubble_template(
        self,
        block_roi: np.ndarray,
        bubbles: List[Dict],
        ink_map: np.ndarray,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        """
        B3: mediana dos patches alinhados de bolhas com baixo score de tinta
        (candidatas a vazias). Só ativa se fração alinhada >= limiar.
        """
        meta = {"enabled": bool(self.USE_EMPTY_TEMPLATE_B3), "n_used": 0, "active": False}
        if not self.USE_EMPTY_TEMPLATE_B3 or not bubbles or ink_map is None or ink_map.size == 0:
            return None, meta

        r = int(bubbles[0]["r"])
        pad = r + 2
        patches = []
        scores = []
        for b in bubbles:
            cx, cy = int(b["cx"]), int(b["cy"])
            sc = float(self._bubble_ink_score(ink_map, cx, cy, r))
            scores.append(sc)
            y0, y1 = cy - pad, cy + pad + 1
            x0, x1 = cx - pad, cx + pad + 1
            if y0 < 0 or x0 < 0 or y1 > ink_map.shape[0] or x1 > ink_map.shape[1]:
                continue
            patches.append((sc, ink_map[y0:y1, x0:x1].astype(np.float32)))

        if len(patches) < max(8, int(0.3 * len(bubbles))):
            meta["fallback_reason"] = "few_patches"
            return None, meta

        # Bolhas "vazias": score abaixo da mediana do bloco
        med = float(np.median(scores)) if scores else 0.0
        empty_patches = [p for sc, p in patches if sc <= med]
        align_frac = len(empty_patches) / max(len(bubbles), 1)
        meta["align_frac"] = align_frac
        meta["n_used"] = len(empty_patches)
        if align_frac < float(self.EMPTY_TEMPLATE_MIN_ALIGN_FRAC):
            meta["fallback_reason"] = "low_align_frac"
            return None, meta
        if len(empty_patches) < 8:
            meta["fallback_reason"] = "few_empty"
            return None, meta

        stack = np.stack(empty_patches, axis=0)
        tmpl = np.median(stack, axis=0).astype(np.float32)
        meta["active"] = True
        return tmpl, meta

    def _empty_template_residual(
        self, ink_map: np.ndarray, cx: int, cy: int, r: int, tmpl: np.ndarray
    ) -> float:
        """Residual médio |patch − template| no disco interno (maior = mais tinta extra)."""
        pad = r + 2
        y0, y1 = cy - pad, cy + pad + 1
        x0, x1 = cx - pad, cx + pad + 1
        if y0 < 0 or x0 < 0 or y1 > ink_map.shape[0] or x1 > ink_map.shape[1]:
            return 0.0
        if tmpl.shape != (y1 - y0, x1 - x0):
            return 0.0
        patch = ink_map[y0:y1, x0:x1].astype(np.float32)
        diff = np.clip(patch - tmpl, 0.0, 255.0)
        h, w = diff.shape
        yy, xx = np.ogrid[:h, :w]
        rr = max(2, int(round(r * float(self.BUBBLE_MARK_INNER_RADIUS_RATIO))))
        mask = (xx - pad) ** 2 + (yy - pad) ** 2 <= rr * rr
        vals = diff[mask]
        if vals.size == 0:
            return 0.0
        return float(np.mean(vals))
    
    # =========================================================================
    # ETAPA 8: DETECTAR MARCAÇÕES
    # =========================================================================

    def _detect_marked_bubbles(self, block_roi: np.ndarray, bubbles: List[Dict],
                               block_id: int = None) -> Dict[int, str]:
        """
        Detecta quais bolhas estão marcadas.

        Contrato de retorno (inalterado):
            {q_num: "A"|"B"|...|None|"INVALID", ...}

        Pipeline atual: somente V2 (ink-agnostic + decisão relativa).
        A V1 (_detect_marked_bubbles_legacy) está preservada mas NÃO é executada.
        """
        return self._detect_marked_bubbles_v2(block_roi, bubbles, block_id)

    def _build_ink_strength_map(self, block_roi: np.ndarray) -> np.ndarray:
        """
        Mapa ink-agnostic (float32, ~0–255): quanto cada pixel é mais escuro
        que o papel local estimado.

        Representação: min(B, G, R) — caneta/lápis de qualquer cor escurece
        ao menos um canal. Opcionalmente CLAHE leve no canal, depois subtração
        do papel local.

        B2 (USE_PAPER_DILATE_B2): papel = dilatação elíptica (~2,6·r) +
        GaussianBlur σ≈10 — evita que marcas densas elevem o "papel" local.
        Fallback legado: GaussianBlur da própria imagem.
        """
        if block_roi is None or block_roi.size == 0:
            return np.zeros((0, 0), dtype=np.float32)
        if len(block_roi.shape) == 2:
            channel_min_u8 = block_roi.astype(np.uint8)
        else:
            channel_min_u8 = np.min(block_roi, axis=2).astype(np.uint8)

        if self.BUBBLE_MARK_USE_CLAHE:
            tile = int(self.BUBBLE_MARK_CLAHE_TILE)
            clahe = cv2.createCLAHE(
                clipLimit=float(self.BUBBLE_MARK_CLAHE_CLIP),
                tileGridSize=(tile, tile),
            )
            channel_min_u8 = clahe.apply(channel_min_u8)

        channel_min = channel_min_u8.astype(np.float32)

        if self.USE_PAPER_DILATE_B2:
            k = int(round(float(self.PAPER_DILATE_RADIUS_FACTOR) * float(self.BUBBLE_RADIUS_PX)))
            if k % 2 == 0:
                k += 1
            k = max(3, k)
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            # Dilatação no canal claro ≈ "fecha" buracos de tinta → estima papel
            paper_u8 = cv2.dilate(channel_min_u8, kernel)
            paper = cv2.GaussianBlur(
                paper_u8.astype(np.float32),
                (0, 0),
                sigmaX=float(self.PAPER_DILATE_BLUR_SIGMA),
                sigmaY=float(self.PAPER_DILATE_BLUR_SIGMA),
            )
        else:
            sigma = float(self.BUBBLE_MARK_PAPER_BLUR_SIGMA)
            paper = cv2.GaussianBlur(channel_min, (0, 0), sigmaX=sigma, sigmaY=sigma)

        ink = np.clip(paper - channel_min, 0.0, 255.0).astype(np.float32)

        # C1: em scan quase binário, suaviza pontilhado e fecha buracos da marca
        is_bin = self._is_nearly_binary_u8(channel_min_u8)
        self.last_is_binary = bool(is_bin)
        if self.USE_BINARY_ROBUST_C1 and is_bin:
            sig = float(self.BINARY_INK_BLUR_SIGMA)
            ink = cv2.GaussianBlur(ink, (0, 0), sigmaX=sig, sigmaY=sig)
            k = int(self.BINARY_INK_CLOSE_PX)
            if k % 2 == 0:
                k += 1
            k = max(3, k)
            ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            ink_u8 = np.clip(ink, 0, 255).astype(np.uint8)
            ink = cv2.morphologyEx(ink_u8, cv2.MORPH_CLOSE, ker).astype(np.float32)
        return ink

    def _is_nearly_binary_u8(self, gray_u8: np.ndarray) -> bool:
        """True se histograma concentrado nos extremos (scan 1-bit / threshold)."""
        if gray_u8 is None or gray_u8.size == 0:
            return False
        hist = cv2.calcHist([gray_u8], [0], None, [256], [0, 256]).flatten()
        hist = hist / max(float(hist.sum()), 1.0)
        edge = float(hist[:16].sum() + hist[240:].sum())
        return edge >= float(self.BINARY_HIST_EDGE_FRAC)

    def _bubble_mark_features(
        self, ink_map: np.ndarray, cx: int, cy: int, r: int
    ) -> Dict[str, float]:
        """
        Features multi-região + densidade para uma bolha.

        - core: disco central
        - mid: disco de análise (até INNER_RADIUS_RATIO)
        - ring: anel intermediário (RING_INNER..INNER) — anéis/rabiscos periféricos
        - density: % de pixels no disco mid com ink >= DENSITY_INK_ABS
        - score: combinação média/densidade/núcleo (escala ~0–255)

        C1 (binário): disco mid mais interno (~0,6·r) e peso maior em densidade.
        """
        empty = {
            "mean_core": 0.0,
            "mean_mid": 0.0,
            "mean_ring": 0.0,
            "density": 0.0,
            "p90": 0.0,
            "score": 0.0,
        }
        if ink_map is None or ink_map.size == 0 or r <= 0:
            return empty
        h, w = ink_map.shape[:2]
        cx, cy, r = int(cx), int(cy), int(r)
        if not (0 <= cx < w and 0 <= cy < h):
            return empty

        binary_mode = bool(
            self.USE_BINARY_ROBUST_C1 and getattr(self, "last_is_binary", False)
        )
        inner_ratio = (
            float(self.BINARY_INNER_RADIUS_RATIO)
            if binary_mode
            else float(self.BUBBLE_MARK_INNER_RADIUS_RATIO)
        )
        r_mid = max(2, int(round(r * inner_ratio)))
        r_core = max(2, int(round(r * float(self.BUBBLE_MARK_CORE_RADIUS_RATIO))))
        r_ring_in = max(2, int(round(r * float(self.BUBBLE_MARK_RING_INNER_RATIO))))
        if r_core >= r_mid:
            r_core = max(2, r_mid - 1)
        if r_ring_in >= r_mid:
            r_ring_in = max(2, r_mid - 1)

        yy, xx = np.ogrid[:h, :w]
        dist2 = (xx - cx) ** 2 + (yy - cy) ** 2
        mask_mid = dist2 <= (r_mid * r_mid)
        mask_core = dist2 <= (r_core * r_core)
        mask_ring = (dist2 >= (r_ring_in * r_ring_in)) & mask_mid

        vals_mid = ink_map[mask_mid]
        if vals_mid.size == 0:
            return empty
        vals_core = ink_map[mask_core]
        vals_ring = ink_map[mask_ring]

        mean_mid = float(np.mean(vals_mid))
        mean_core = float(np.mean(vals_core)) if vals_core.size else mean_mid
        mean_ring = float(np.mean(vals_ring)) if vals_ring.size else 0.0
        dens_thr = float(self.BUBBLE_MARK_DENSITY_INK_ABS)
        density = float(np.mean(vals_mid >= dens_thr))
        p90 = float(np.percentile(vals_mid, 90))

        # Anel com tinta mas centro fraco: reforça o score via mean_ring
        ring_boost = max(0.0, mean_ring - mean_core) * 0.25
        w_mean = float(self.BUBBLE_MARK_W_MEAN)
        w_dens = float(self.BUBBLE_MARK_W_DENSITY)
        w_core = float(self.BUBBLE_MARK_W_CORE)
        if binary_mode:
            # Em 1-bit a cobertura do disco interno é o sinal mais estável
            w_mean, w_dens, w_core = 0.30, 0.55, 0.15
        score_area = (
            w_mean * mean_mid
            + w_dens * (density * 255.0)
            + w_core * mean_core
            + ring_boost
        )
        # Rabisco/X concentrado no núcleo: média do disco mid dilui demais;
        # caminho core-focado recupera evidência sem baixar floor global.
        score_core = 0.70 * mean_core + 0.30 * (density * 255.0)
        score = float(min(255.0, max(0.0, score_area, score_core)))

        return {
            "mean_core": mean_core,
            "mean_mid": mean_mid,
            "mean_ring": mean_ring,
            "density": density,
            "p90": p90,
            "score": score,
        }

    def _bubble_ink_score(
        self, ink_map: np.ndarray, cx: int, cy: int, r: int
    ) -> float:
        """Score combinado V2 (compatível com chamadas que esperam float)."""
        return float(self._bubble_mark_features(ink_map, cx, cy, r)["score"])

    def _decide_question_mark_v2_with_meta(
        self, scored: List[Dict[str, Any]]
    ) -> Tuple[Optional[str], Dict[str, Any]]:
        """
        Decisão adaptativa com confiança.

        scored: [{"letter": "A", "score": float, ...features opcionais}, ...]

        Níveis:
          - high: top >= FLOOR e margem >= MARGIN (comportamento clássico)
          - medium: FLOOR_LO <= top < FLOOR, ou margem intermediária, com
            evidência relativa (top − mediana das demais)
          - low: sem evidência → None (não inventa resposta)

        Duplas: segundo >= FLOOR → INVALID (preservado).
        """
        meta: Dict[str, Any] = {
            "confidence": "low",
            "reason": "empty_input",
            "top_letter": None,
            "top_score": 0.0,
            "second_letter": None,
            "second_score": 0.0,
            "margin": 0.0,
            "rel_evidence": 0.0,
        }
        if not scored:
            return None, meta

        ordered = sorted(scored, key=lambda x: x["score"], reverse=True)
        top = ordered[0]
        second = ordered[1] if len(ordered) > 1 else {"letter": None, "score": 0.0}
        top_score = float(top["score"])
        second_score = float(second["score"])
        margin = top_score - second_score
        other_scores = [float(x["score"]) for x in ordered[1:]] or [0.0]
        rel_evidence = top_score - float(np.median(other_scores))

        floor_hi = float(self.BUBBLE_MARK_SCORE_FLOOR)
        floor_lo = float(self.BUBBLE_MARK_SCORE_FLOOR_LO)
        margin_hi = float(self.BUBBLE_MARK_SCORE_MARGIN)
        margin_lo = float(self.BUBBLE_MARK_SCORE_MARGIN_LO)
        rel_min = float(self.BUBBLE_MARK_REL_EVIDENCE)

        meta.update({
            "top_letter": top["letter"],
            "top_score": top_score,
            "second_letter": second.get("letter"),
            "second_score": second_score,
            "margin": margin,
            "rel_evidence": rel_evidence,
        })

        if top_score < floor_lo:
            meta["confidence"] = "low"
            meta["reason"] = f"top<{floor_lo:.0f} (floor_lo)"
            return None, meta

        # Densidade do 2º (se disponível): evita INVALID por borda impressa
        # com score inchado sem tinta real.
        second_density = float(second.get("density") or 0.0)
        top_density = float(top.get("density") or 0.0)
        dens_min_double = 0.28

        # Dupla marcação forte: ambos acima do piso clássico E com densidade
        # mínima de tinta (ou sem feature de densidade → fallback clássico).
        second_looks_marked = second_score >= floor_hi and (
            "density" not in second or second_density >= dens_min_double
        )
        if second_looks_marked and top_score >= floor_hi and (
            "density" not in top or top_density >= dens_min_double
        ):
            if margin < margin_hi and top_score < (floor_hi + margin_hi * 1.5):
                meta["confidence"] = "low"
                meta["reason"] = "ambiguous_double_weak"
                return None, meta
            meta["confidence"] = "high"
            meta["reason"] = "double_mark_invalid"
            return "INVALID", meta

        # Duas candidatas fracas/medias próximas → não escolhe vencedor
        if second_score >= floor_lo and margin < margin_lo:
            meta["confidence"] = "low"
            meta["reason"] = "ambiguous_close_pair"
            return None, meta

        # Alta confiança (equivalente ao floor/margin clássicos)
        if top_score >= floor_hi and margin >= margin_hi:
            meta["confidence"] = "high"
            meta["reason"] = "high_score_clear_margin"
            return top["letter"], meta

        # Média confiança: marca fraca mas dominante na questão
        if (
            top_score >= floor_lo
            and margin >= margin_lo
            and rel_evidence >= rel_min
        ):
            meta["confidence"] = "medium"
            meta["reason"] = "weak_mark_relative_winner"
            return top["letter"], meta

        meta["confidence"] = "low"
        meta["reason"] = "insufficient_relative_evidence"
        return None, meta

    def _decide_question_mark_v2(
        self, scored: List[Dict[str, Any]]
    ) -> Optional[str]:
        """Wrapper compatível: retorna só a decisão (letra|None|INVALID)."""
        decision, _meta = self._decide_question_mark_v2_with_meta(scored)
        return decision

    def _detect_marked_bubbles_v2(
        self, block_roi: np.ndarray, bubbles: List[Dict], block_id: int = None
    ) -> Dict[int, str]:
        """
        V2: ink-agnostic + features (média/densidade/regiões) + decisão adaptativa.

        Contrato de retorno inalterado: {q_num: letra|None|INVALID}.
        Diagnóstico detalhado acumulado em self.last_bubble_diagnostics.
        """
        ink_map = self._build_ink_strength_map(block_roi)

        # B3: template de bolha vazia (mediana) — reforça score se ativo
        empty_tmpl, empty_meta = self._build_empty_bubble_template(
            block_roi, bubbles, ink_map
        )
        w_resid = float(self.EMPTY_TEMPLATE_W_RESIDUAL) if empty_meta.get("active") else 0.0

        if self.debug and block_id is not None and ink_map.size:
            vis = np.clip(ink_map, 0, 255).astype(np.uint8)
            self._save_debug_image(f"06_block{block_id}_ink_strength_v2.jpg", vis)
            debug_img = block_roi.copy() if len(block_roi.shape) == 3 else cv2.cvtColor(
                block_roi, cv2.COLOR_GRAY2BGR
            )
            for bubble in bubbles:
                cx, cy, r = int(bubble["cx"]), int(bubble["cy"]), int(bubble["r"])
                r_in = max(2, int(round(r * float(self.BUBBLE_MARK_INNER_RADIUS_RATIO))))
                r_core = max(2, int(round(r * float(self.BUBBLE_MARK_CORE_RADIUS_RATIO))))
                cv2.circle(debug_img, (cx, cy), r, (0, 255, 0), 1)
                cv2.circle(debug_img, (cx, cy), r_in, (0, 255, 255), 1)
                cv2.circle(debug_img, (cx, cy), r_core, (255, 128, 0), 1)
            self._save_debug_image(f"06_block{block_id}_bubbles_mapped_v2.jpg", debug_img)

        questions_dict = defaultdict(list)
        for bubble in bubbles:
            questions_dict[bubble["q_num"]].append(bubble)

        answers: Dict[int, str] = {}
        all_scores: List[float] = []

        for q_num, q_bubbles in questions_dict.items():
            scored = []
            for bubble in q_bubbles:
                feats = self._bubble_mark_features(
                    ink_map, bubble["cx"], bubble["cy"], bubble["r"]
                )
                score = float(feats["score"])
                resid = 0.0
                if empty_tmpl is not None and w_resid > 0:
                    resid = self._empty_template_residual(
                        ink_map,
                        int(bubble["cx"]),
                        int(bubble["cy"]),
                        int(bubble["r"]),
                        empty_tmpl,
                    )
                    # Mistura: tinta absoluta + residual vs bolha vazia típica
                    score = float(
                        min(255.0, (1.0 - w_resid) * score + w_resid * resid)
                    )
                entry = {
                    "letter": bubble["alternative"],
                    "score": score,
                    "mean_core": feats["mean_core"],
                    "mean_mid": feats["mean_mid"],
                    "mean_ring": feats["mean_ring"],
                    "density": feats["density"],
                    "p90": feats["p90"],
                    "empty_resid": resid,
                    "cx": bubble["cx"],
                    "cy": bubble["cy"],
                    "r": bubble["r"],
                }
                scored.append(entry)
                all_scores.append(score)
                if self.debug:
                    self.logger.info(
                        f"   [V2] Q{q_num}{bubble['alternative']}: "
                        f"cx={bubble['cx']}, cy={bubble['cy']}, r={bubble['r']} → "
                        f"score={score:.2f} mid={feats['mean_mid']:.2f} "
                        f"core={feats['mean_core']:.2f} ring={feats['mean_ring']:.2f} "
                        f"dens={feats['density']:.3f} p90={feats['p90']:.2f}"
                    )

            decision, meta = self._decide_question_mark_v2_with_meta(scored)
            answers[q_num] = decision

            by_letter = {s["letter"]: s for s in scored}
            self.last_bubble_diagnostics[int(q_num)] = {
                "block_id": block_id,
                "decision": decision,
                "confidence": meta["confidence"],
                "reason": meta["reason"],
                "top_letter": meta["top_letter"],
                "top_score": meta["top_score"],
                "second_letter": meta["second_letter"],
                "second_score": meta["second_score"],
                "margin": meta["margin"],
                "rel_evidence": meta["rel_evidence"],
                "empty_template_active": bool(empty_meta.get("active")),
                "alternatives": {
                    let: {
                        "score": float(s["score"]),
                        "mean_core": float(s["mean_core"]),
                        "mean_mid": float(s["mean_mid"]),
                        "mean_ring": float(s["mean_ring"]),
                        "density": float(s["density"]),
                        "p90": float(s["p90"]),
                        "empty_resid": float(s.get("empty_resid") or 0.0),
                    }
                    for let, s in by_letter.items()
                },
            }

            if self.debug:
                self.logger.info(
                    f"   [V2] Q{q_num}: top={meta['top_score']:.2f} "
                    f"({meta['top_letter']}) second={meta['second_score']:.2f} "
                    f"({meta['second_letter']}) margin={meta['margin']:.2f} "
                    f"rel={meta['rel_evidence']:.2f} → {decision!r} "
                    f"conf={meta['confidence']} reason={meta['reason']}"
                )

        # C2: 2ª passada — limiar adaptativo marca/vazio do bloco
        if self.USE_ADAPTIVE_TWO_PASS_C2:
            answers = self._two_pass_adaptive_redecide(answers, block_id)

        # C3: bleed vertical (mesma letra em linhas vizinhas + componente alto)
        if self.USE_VERTICAL_BLEED_C3:
            self._flag_vertical_bleed(ink_map, bubbles, answers, block_id)

        for q in answers:
            diag = self.last_bubble_diagnostics.get(int(q))
            if diag is not None:
                diag["is_binary"] = bool(getattr(self, "last_is_binary", False))

        self.logger.info(
            f"✅ [V2] {len(answers)} respostas detectadas "
            f"({sum(1 for a in answers.values() if a and a != 'INVALID')} marcadas, "
            f"{sum(1 for a in answers.values() if a is None)} em branco, "
            f"{sum(1 for a in answers.values() if a == 'INVALID')} inválidas) "
            f"binary={getattr(self, 'last_is_binary', False)}"
        )
        if all_scores:
            arr = np.array(all_scores, dtype=np.float64)
            self.logger.info(
                f"📊 [V2] Scores: min={arr.min():.2f}, max={arr.max():.2f}, "
                f"mean={arr.mean():.2f}, median={np.median(arr):.2f} | "
                f"floor_hi={self.BUBBLE_MARK_SCORE_FLOOR} "
                f"floor_lo={self.BUBBLE_MARK_SCORE_FLOOR_LO} "
                f"margin_hi={self.BUBBLE_MARK_SCORE_MARGIN} "
                f"margin_lo={self.BUBBLE_MARK_SCORE_MARGIN_LO} "
                f"inner_r={self.BUBBLE_MARK_INNER_RADIUS_RATIO} "
                f"clahe={self.BUBBLE_MARK_USE_CLAHE}"
            )
        return answers

    def _two_pass_adaptive_redecide(
        self, answers: Dict[int, Any], block_id: Any = None
    ) -> Dict[int, Any]:
        """
        C2: com ≥ TWO_PASS_MIN_HIGH marcas high, estima nível_marca / nível_vazio
        e reavalia questões medium/low / None com limiar adaptativo.
        Sem marcas high suficientes, mantém a 1ª passada.
        """
        high_tops = []
        empty_scores = []
        for q, diag in self.last_bubble_diagnostics.items():
            if block_id is not None and diag.get("block_id") != block_id:
                continue
            conf = diag.get("confidence")
            top = float(diag.get("top_score") or 0.0)
            if conf == "high" and diag.get("decision") not in (None, "INVALID"):
                high_tops.append(top)
            alts = diag.get("alternatives") or {}
            for let, ad in alts.items():
                sc = float(ad.get("score") or 0.0)
                if diag.get("decision") == let:
                    continue
                empty_scores.append(sc)

        floor_hi = float(self.BUBBLE_MARK_SCORE_FLOOR)
        # Cartão/bloco esparso: sem enough high → medium só com score bem alto
        # (evita FM por mancha/anel em folhas quase em branco).
        sparse_floor = max(floor_hi * 2.5, 70.0)
        if len(high_tops) < int(self.TWO_PASS_MIN_HIGH):
            for q, diag in list(self.last_bubble_diagnostics.items()):
                if block_id is not None and diag.get("block_id") != block_id:
                    continue
                if diag.get("confidence") != "medium":
                    continue
                if diag.get("decision") in (None, "INVALID"):
                    continue
                top = float(diag.get("top_score") or 0.0)
                if top < sparse_floor:
                    answers[q] = None
                    diag["decision"] = None
                    diag["confidence"] = "low"
                    diag["reason"] = f"two_pass_sparse_reject top={top:.1f}"
            return answers

        nivel_marca = float(np.median(high_tops))
        nivel_vazio = float(np.median(empty_scores)) if empty_scores else 0.0
        thr = nivel_vazio + float(self.TWO_PASS_EMPTY_FRAC) * max(
            0.0, nivel_marca - nivel_vazio
        )
        # não baixar abaixo do floor_lo clássico
        thr = max(thr, float(self.BUBBLE_MARK_SCORE_FLOOR_LO))
        margin_need = max(
            float(self.BUBBLE_MARK_SCORE_MARGIN_LO),
            0.20 * max(1.0, nivel_marca - nivel_vazio),
        )

        for q, diag in list(self.last_bubble_diagnostics.items()):
            if block_id is not None and diag.get("block_id") != block_id:
                continue
            if diag.get("confidence") == "high":
                continue
            if diag.get("decision") == "INVALID":
                continue
            top = float(diag.get("top_score") or 0.0)
            second = float(diag.get("second_score") or 0.0)
            margin = top - second
            letter = diag.get("top_letter")
            old = answers.get(q)
            if top >= thr and margin >= margin_need and letter:
                answers[q] = letter
                diag["decision"] = letter
                diag["confidence"] = "medium"
                diag["reason"] = (
                    f"two_pass_adapt thr={thr:.1f} marca={nivel_marca:.1f} "
                    f"vazio={nivel_vazio:.1f}"
                )
            elif old and old != "INVALID" and top < thr:
                # marca fraca demais vs nível do cartão → blank (corta FM)
                answers[q] = None
                diag["decision"] = None
                diag["confidence"] = "low"
                diag["reason"] = (
                    f"two_pass_reject thr={thr:.1f} top={top:.1f}"
                )
        return answers

    def _flag_vertical_bleed(
        self,
        ink_map: np.ndarray,
        bubbles: List[Dict],
        answers: Dict[int, Any],
        block_id: Any = None,
    ) -> None:
        """
        C3: se a mesma letra vence em linhas consecutivas e o blob de tinta
        tem altura > VERTICAL_BLEED_HEIGHT_ROWS · row_h, marca vertical_bleed
        (confiança low) sem alterar a letra — Fase D usa needs_review.
        """
        if not bubbles or not answers or ink_map is None or ink_map.size == 0:
            return
        # agrupa bolhas por (letra) e ordena por cy
        by_letter: Dict[str, List[Dict]] = defaultdict(list)
        for b in bubbles:
            by_letter[str(b["alternative"])].append(b)
        row_h = float(self.ROW_HEIGHT_PX)
        min_h = float(self.VERTICAL_BLEED_HEIGHT_ROWS) * row_h

        # mascara tinta forte
        _, bw = cv2.threshold(
            np.clip(ink_map, 0, 255).astype(np.uint8), 40, 255, cv2.THRESH_BINARY
        )

        for let, blist in by_letter.items():
            blist = sorted(blist, key=lambda b: (int(b["cy"]), int(b["cx"])))
            # pares de questões consecutivas com mesma decisão = let
            qs = []
            for b in blist:
                q = int(b["q_num"])
                if answers.get(q) == let:
                    qs.append((q, int(b["cx"]), int(b["cy"]), int(b["r"])))
            for i in range(len(qs) - 1):
                q1, x1, y1, r1 = qs[i]
                q2, x2, y2, r2 = qs[i + 1]
                if abs(x1 - x2) > max(r1, r2):
                    continue
                if abs(y2 - y1) > row_h * 1.6:
                    continue
                # componente conectado na união das duas bolhas
                y0 = max(0, min(y1, y2) - max(r1, r2))
                y1b = min(bw.shape[0], max(y1, y2) + max(r1, r2) + 1)
                x0 = max(0, min(x1, x2) - max(r1, r2))
                x1b = min(bw.shape[1], max(x1, x2) + max(r1, r2) + 1)
                crop = bw[y0:y1b, x0:x1b]
                if crop.size == 0:
                    continue
                n, labels, stats, _ = cv2.connectedComponentsWithStats(crop, 8)
                tall = False
                for li in range(1, n):
                    if stats[li, cv2.CC_STAT_HEIGHT] >= min_h:
                        tall = True
                        break
                if not tall:
                    continue
                for q in (q1, q2):
                    diag = self.last_bubble_diagnostics.get(q)
                    if not diag:
                        continue
                    diag["vertical_bleed"] = True
                    diag["confidence"] = "low"
                    reason = diag.get("reason") or ""
                    if "vertical_bleed" not in reason:
                        diag["reason"] = (reason + "|vertical_bleed").strip("|")

    def _detect_marked_bubbles_legacy(self, block_roi: np.ndarray, bubbles: List[Dict],
                               block_id: int = None) -> Dict[int, str]:
        """
        LEGACY / TEMPORARIAMENTE PRESERVADO — NÃO utilizado pelo pipeline atual.

        V1: BGR→GRAY → blur → Otsu global → fill_ratio > FILL_THRESHOLD.
        Mantido apenas para eventual comparação/rollback durante testes reais.
        Não alterar FILL_THRESHOLD. Remoção definitiva após validação do chefe.

        Para cada bolha:
            1. Criar máscara circular
            2. Contar pixels escuros
            3. Calcular fill_ratio
        
        Para cada questão:
            - Se 1 alternativa > THRESHOLD → marcada
            - Se 0 alternativas > THRESHOLD → em branco
            - Se 2+ alternativas > THRESHOLD → INVÁLIDA
        
        Returns:
            {1: "C", 2: None, 3: "INVALID", ...}
        """
        # Pré-processar bloco
        gray = cv2.cvtColor(block_roi, cv2.COLOR_BGR2GRAY)
        blur = cv2.GaussianBlur(gray, (5, 5), 0)
        
        # Threshold: pixels escuros (marcações) ficam BRANCOS (255)
        # ⚠️ Usar BINARY_INV para que marcações pretas virem brancas
        _, thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        
        # 🔍 DEBUG: Salvar threshold e centros das bolhas
        if self.debug and block_id:
            # Salvar threshold
            self._save_debug_image(f"06_block{block_id}_threshold.jpg", thresh)
            
            # Criar imagem mostrando centros das bolhas E grid de referência
            debug_img = block_roi.copy()
            h, w = debug_img.shape[:2]
            
            # Desenhar grid de linhas horizontais (questões) usando ROW_HEIGHT CSS FIXO
            # Agrupar para contar questões
            temp_questions = defaultdict(list)
            for b in bubbles:
                temp_questions[b["q_num"]].append(b)
            num_questions = len(temp_questions)
            
            if num_questions > 0:
                # ⚠️ Usar ROW_HEIGHT_PX fixo do CSS!
                for i in range(num_questions + 1):
                    y = int(self.BLOCK_OFFSET_Y + (self.ROW_HEIGHT_PX * i))
                    if 0 <= y < h:
                        cv2.line(debug_img, (0, y), (w, y), (255, 255, 0), 1)  # Linhas amarelas
            
            # Desenhar bolhas calculadas
            for bubble in bubbles:
                cx, cy, r = bubble["cx"], bubble["cy"], bubble["r"]
                letter = bubble["alternative"]
                q_num = bubble["q_num"]
                
                # Desenhar círculo e letra
                cv2.circle(debug_img, (cx, cy), r, (0, 255, 0), 2)
                cv2.circle(debug_img, (cx, cy), 3, (0, 0, 255), -1)  # Centro
                cv2.putText(debug_img, f"Q{q_num}{letter}", (cx-15, cy-r-5),
                          cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 0, 0), 1)
            
            # Adicionar informação dos valores CSS na imagem
            cv2.putText(debug_img, f"CSS: row={self.ROW_HEIGHT_PX:.1f}px, bubble={self.BUBBLE_WIDTH_PX}px+{self.BUBBLE_GAP_PX}px", 
                       (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
            cv2.putText(debug_img, f"Offset: X={self.BLOCK_OFFSET_X}px, Y={self.BLOCK_OFFSET_Y}px", 
                       (10, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
            
            self._save_debug_image(f"06_block{block_id}_bubbles_mapped.jpg", debug_img)
        
        # Agrupar bolhas por questão
        questions_dict = defaultdict(list)
        for bubble in bubbles:
            q_num = bubble["q_num"]
            questions_dict[q_num].append(bubble)
        
        answers = {}
        all_fill_ratios = []  # Para log resumido
        
        for q_num, q_bubbles in questions_dict.items():
            fill_ratios = []
            
            for bubble in q_bubbles:
                cx, cy, r = bubble["cx"], bubble["cy"], bubble["r"]
                letter = bubble["alternative"]
                
                # Criar máscara circular
                mask = np.zeros_like(thresh)
                cv2.circle(mask, (cx, cy), r, 255, -1)
                
                # Aplicar máscara ao threshold
                masked = cv2.bitwise_and(thresh, mask)
                
                # 🔍 DEBUG: Salvar máscara das primeiras bolhas
                if self.debug and block_id and q_num == 12:  # Questão 12 para debug
                    mask_debug = np.zeros((thresh.shape[0], thresh.shape[1], 3), dtype=np.uint8)
                    mask_debug[:, :, 0] = thresh  # Canal azul = threshold
                    mask_debug[:, :, 1] = mask    # Canal verde = máscara
                    mask_debug[:, :, 2] = masked  # Canal vermelho = resultado
                    self._save_debug_image(f"07_block{block_id}_Q{q_num}{letter}_mask.jpg", mask_debug)
                
                # Contar pixels
                black_pixels = cv2.countNonZero(masked)
                total_pixels = cv2.countNonZero(mask)
                
                # Calcular taxa de preenchimento
                fill_ratio = black_pixels / total_pixels if total_pixels > 0 else 0
                
                fill_ratios.append({
                    "letter": letter,
                    "fill_ratio": fill_ratio
                })
                
                all_fill_ratios.append(fill_ratio)
                
                # 🔍 DEBUG DETALHADO: Logar apenas em modo debug
                if self.debug and q_num <= 13:  # Primeiras questões para debug
                    self.logger.info(
                        f"   Q{q_num}{letter}: cx={cx}, cy={cy}, r={r} → "
                        f"pixels_brancos={black_pixels}/{total_pixels} → "
                        f"fill_ratio={fill_ratio:.3f} "
                        f"({'✅MARCADA' if fill_ratio > self.FILL_THRESHOLD else '⚪vazia'})"
                    )
            
            # Ordenar por fill_ratio (maior primeiro)
            fill_ratios.sort(key=lambda x: x["fill_ratio"], reverse=True)
            
            # Contar quantas estão acima do threshold
            marked_count = sum(1 for fr in fill_ratios if fr["fill_ratio"] > self.FILL_THRESHOLD)
            
            if marked_count == 0:
                # Nenhuma marcada → em branco
                answers[q_num] = None
                if self.debug:
                    self.logger.debug(f"   Q{q_num}: EM BRANCO")
            
            elif marked_count == 1:
                # Exatamente uma marcada
                answers[q_num] = fill_ratios[0]["letter"]
                if self.debug:
                    self.logger.debug(f"   Q{q_num}: MARCADO {fill_ratios[0]['letter']}")
            
            else:
                # Múltiplas marcadas → inválida
                answers[q_num] = "INVALID"
                marked_letters = [fr["letter"] for fr in fill_ratios if fr["fill_ratio"] > self.FILL_THRESHOLD]
                if self.debug:
                    self.logger.warning(f"   Q{q_num}: INVÁLIDA ({marked_letters})")
        
        self.logger.info(
            f"✅ {len(answers)} respostas detectadas "
            f"({sum(1 for a in answers.values() if a and a != 'INVALID')} marcadas, "
            f"{sum(1 for a in answers.values() if a is None)} em branco, "
            f"{sum(1 for a in answers.values() if a == 'INVALID')} inválidas)"
        )
        
        # 🔍 DEBUG: Estatísticas dos fill_ratios
        if all_fill_ratios:
            arr = np.array(all_fill_ratios)
            self.logger.info(
                f"📊 Fill ratios: min={arr.min():.3f}, max={arr.max():.3f}, "
                f"mean={arr.mean():.3f}, median={np.median(arr):.3f}"
            )
            self.logger.info(f"🎯 Threshold atual: {self.FILL_THRESHOLD}")
            above_threshold = sum(1 for fr in all_fill_ratios if fr > self.FILL_THRESHOLD)
            self.logger.info(f"   {above_threshold}/{len(all_fill_ratios)} bolhas acima do threshold")
        
        return answers
    
    # =========================================================================
    # ETAPA 9: CONSTRUIR RESULTADO
    # =========================================================================
    
    def _build_result(self, answers: Dict[int, str], gabarito: Dict[int, str]) -> Dict:
        """
        Constrói resultado final comparando com gabarito
        
        Returns:
            Resultado completo com estatísticas
        """
        total_questions = len(gabarito)
        correct = 0
        wrong = 0
        blank = 0
        invalid = 0
        
        detailed_answers = []
        
        for q_num in sorted(gabarito.keys()):
            marked = answers.get(q_num)
            correct_answer = gabarito[q_num]
            
            if marked == "INVALID":
                invalid += 1
                is_correct = False
            elif marked is None:
                blank += 1
                is_correct = False
            elif marked == correct_answer:
                correct += 1
                is_correct = True
            else:
                wrong += 1
                is_correct = False
            
            diag = self.last_bubble_diagnostics.get(int(q_num), {})
            detailed_answers.append({
                "question": q_num,
                "marked": marked,
                "correct": correct_answer,
                "is_correct": is_correct,
                "confidence": diag.get("confidence"),
                "decision_reason": diag.get("reason"),
            })
        
        score = (correct / total_questions * 100) if total_questions > 0 else 0
        
        # Converter chaves para strings para serialização JSON
        student_answers_str = {str(q): answers.get(q) for q in sorted(gabarito.keys())}
        answer_key_str = {str(q): gabarito[q] for q in sorted(gabarito.keys())}
        confidence_str = {
            str(q): (self.last_bubble_diagnostics.get(int(q), {}) or {}).get("confidence")
            for q in sorted(gabarito.keys())
        }
        n_high = n_medium = n_low = 0
        needs_review: List[int] = []
        for q_num in sorted(gabarito.keys()):
            diag = self.last_bubble_diagnostics.get(int(q_num), {}) or {}
            conf = diag.get("confidence") or "low"
            if conf == "high":
                n_high += 1
            elif conf == "medium":
                n_medium += 1
            else:
                n_low += 1
            marked = answers.get(q_num)
            if (
                conf == "low"
                or marked == "INVALID"
                or bool(diag.get("vertical_bleed"))
            ):
                needs_review.append(int(q_num))

        return {
            "success": True,
            "total_questions": total_questions,
            "correct_answers": correct,  # Contador de corretas
            "wrong_answers": wrong,
            "blank_answers": blank,
            "invalid_answers": invalid,
            "score": round(score, 2),
            "detailed_answers": detailed_answers,  # Lista detalhada: [{question, marked, correct, is_correct}, ...]
            "student_answers": student_answers_str,  # Dicionário: {"1": "A", "2": "B", ...}
            "answer_key": answer_key_str,  # Gabarito oficial: {"1": "A", "2": "C", ...}
            "mark_confidence": confidence_str,  # high|medium|low por questão
            "confidence_summary": {
                "n_high": n_high,
                "n_medium": n_medium,
                "n_low": n_low,
            },
            "needs_review": needs_review,
            "mark_diagnostics": {
                str(q): self.last_bubble_diagnostics[q]
                for q in sorted(self.last_bubble_diagnostics.keys())
                if q in gabarito
            },
        }

    @staticmethod
    def _cartao_sem_nenhuma_resposta(correction: Dict) -> bool:
        """True se nenhuma questão foi marcada (nem letra, nem INVALID)."""
        total = int(correction.get("total_questions") or 0)
        if total <= 0:
            return False
        blank = int(correction.get("blank_answers") or 0)
        invalid = int(correction.get("invalid_answers") or 0)
        return blank == total and invalid == 0

    def _evidence_cartao_em_branco(self) -> bool:
        """
        Evidência positiva de folha em branco: todos os top scores abaixo do piso.
        Sem diagnósticos (pipeline falhou parcial) → False (não assume ausente).
        """
        if not self.last_bubble_diagnostics:
            return False
        tops = [
            float(d.get("top_score") or 0.0)
            for d in self.last_bubble_diagnostics.values()
        ]
        if not tops:
            return False
        return max(tops) < float(self.ABSENT_BLANK_SCORE_MAX)
    
    # =========================================================================
    # FORMATAÇÃO DE ERROS AMIGÁVEIS
    # =========================================================================
    
    def _format_user_friendly_error(self, technical_error: str, context: Dict = None) -> str:
        """
        Converte mensagens de erro técnicas em mensagens amigáveis para o usuário final
        
        Args:
            technical_error: Mensagem de erro técnica original
            context: Dicionário com contexto adicional (ex: num_blocks_expected, num_blocks_found)
        
        Returns:
            Mensagem de erro amigável
        """
        if context is None:
            context = {}
        
        # Verificar primeiro se é erro de quantidade de blocos (precisa de contexto)
        blocks_pattern = r"Esperava\s+(\d+)\s+blocos.*encontrou\s+(\d+)|Esperava\s+(\d+)\s+blocos.*encontrou.*diferente"
        blocks_match = re.search(blocks_pattern, technical_error, re.IGNORECASE)
        if blocks_match:
            # Se não temos contexto, tentar extrair dos números na mensagem
            if not context or 'num_blocks_expected' not in context:
                try:
                    expected = int(blocks_match.group(1)) if blocks_match.group(1) else int(blocks_match.group(3))
                    found = context.get('num_blocks_found', 0)
                    context = {
                        'num_blocks_expected': expected,
                        'num_blocks_found': found
                    }
                except:
                    pass
            return self._format_blocks_quantity_error(context)
        
        # Mapeamento de padrões técnicos para mensagens amigáveis
        error_patterns = [
            # Detecção de elementos
            (r"âncoras\s+A4|Âncoras\s+A4|quadrados\s+A4", "Não foi possível identificar os marcadores nos cantos da folha. Verifique se a imagem está completa e os cantos estão visíveis."),
            (r"triângulos", "Não foi possível identificar os marcadores de alinhamento. Certifique-se de que a imagem está nítida e os triângulos estão visíveis."),
            (r"blocos.*detectado|Nenhum bloco", "Não foi possível identificar as áreas de resposta. Verifique se a imagem está bem iluminada e as bordas dos blocos estão visíveis."),
            # QR realmente não lido/detectado (não usar para lookup de cartão)
            (r"QR\s+Code.*não\s+detectado|QR\s+Code.*inválido|QR\s+Code.*não\s+encontrado", "Não foi possível ler o código QR do cartão. Verifique se o código está visível, não está danificado e a imagem está nítida."),
            
            # Processamento
            (r"decodificar\s+imagem|Falha ao carregar imagem", "Não foi possível processar a imagem. Verifique se o arquivo está em um formato válido (JPG, PNG)."),
            (r"normalizar.*A4", "Não foi possível ajustar a imagem. Tente escanear novamente com a folha bem posicionada e os cantos visíveis."),
            (r"crop.*área", "Não foi possível identificar a área de respostas. Verifique se a imagem está completa e bem alinhada."),
            
            # Dados (QR lido, entidade ausente no município/banco)
            (r"Cartão.*não\s+encontrado", "Cartão não encontrado no sistema. Verifique se o cartão foi gerado neste município e ainda está cadastrado."),
            (r"Aluno.*não\s+encontrado", "Aluno não encontrado no sistema. Verifique se o código QR está correto."),
            (r"Gabarito.*não\s+encontrado", "Gabarito não encontrado. Verifique se a prova está cadastrada corretamente."),
            (r"Prova.*não\s+encontrada", "Prova não encontrada. Verifique se a prova está cadastrada corretamente."),
            (r"topology_json.*obrigatório|gabarito.*obrigatório", "Configuração da prova incompleta. Entre em contato com o suporte técnico."),
        ]
        
        # Buscar padrão correspondente
        for pattern, friendly_msg in error_patterns:
            if re.search(pattern, technical_error, re.IGNORECASE):
                return friendly_msg
        
        # Se não encontrou padrão específico, retornar mensagem genérica
        return "Não foi possível processar a imagem. Por favor, verifique se a imagem está nítida e completa, e tente novamente."
    
    def _format_blocks_quantity_error(self, context: Dict) -> str:
        """Formata erro específico de quantidade de blocos"""
        expected = context.get('num_blocks_expected', None)
        found = context.get('num_blocks_found', 0)
        
        if expected is None:
            return "A quantidade de blocos de resposta não corresponde ao esperado. Verifique se a imagem está completa e todas as áreas de resposta estão visíveis."
        
        if found == 0:
            return "Nenhuma área de resposta foi identificada. Verifique se a imagem está completa e as bordas dos blocos estão visíveis."
        elif found < expected:
            return f"Foram identificadas apenas {found} área(s) de resposta, mas esperava-se {expected}. Verifique se a imagem está completa e todas as áreas estão visíveis."
        else:
            return f"Foram identificadas {found} áreas de resposta, mas esperava-se {expected}. Verifique se há elementos extras na imagem que possam estar sendo confundidos com áreas de resposta."
    
    # =========================================================================
    # BOLHA "ALUNO AUSENTE" (bloco do aplicador)
    # =========================================================================

    def _circle_fill_ratio(self, img: np.ndarray, cx: int, cy: int, r: int) -> float:
        """Taxa de preenchimento de uma bolha circular (Otsu no recorte local)."""
        if img is None or r <= 0:
            return 0.0
        h, w = img.shape[:2]
        cx, cy, r = int(cx), int(cy), int(r)
        if not (0 <= cx < w and 0 <= cy < h):
            return 0.0
        pad = max(r * 3, 20)
        x0 = max(0, cx - pad)
        y0 = max(0, cy - pad)
        x1 = min(w, cx + pad)
        y1 = min(h, cy + pad)
        patch = img[y0:y1, x0:x1]
        if patch.size == 0:
            return 0.0
        if len(patch.shape) == 3:
            gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
        else:
            gray = patch
        blur = cv2.GaussianBlur(gray, (5, 5), 0)
        _, thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        local_cx = cx - x0
        local_cy = cy - y0
        mask = np.zeros_like(thresh)
        cv2.circle(mask, (local_cx, local_cy), r, 255, -1)
        masked = cv2.bitwise_and(thresh, mask)
        total_pixels = cv2.countNonZero(mask)
        if total_pixels <= 0:
            return 0.0
        return float(cv2.countNonZero(masked)) / float(total_pixels)

    def _locate_aluno_ausente_bubble(
        self, img_a4: np.ndarray
    ) -> Tuple[int, int, str]:
        """
        Centro da bolinha "1. Aluno ausente" no A4 normalizado.

        Procura, em torno da posição fixa esperada, a COLUNA das três bolinhas
        do aplicador (mesmo x, passo ~APPLICATOR_BUBBLE_PITCH_PX) e devolve a
        primeira. Escolher pela estrutura — e não pelo círculo mais próximo —
        evita ler a bolinha 2 ("deficiência") ou a faixa cinza do título.

        Retorna (cx, cy, método): "column", "near" ou "expected".
        """
        ex, ey = int(self.APPLICATOR_AUSENTE_CX_PX), int(self.APPLICATOR_AUSENTE_CY_PX)
        h, w = img_a4.shape[:2]
        x1 = max(0, ex - int(self.APPLICATOR_SEARCH_X_PX))
        x2 = min(w, ex + int(self.APPLICATOR_SEARCH_X_PX))
        y1 = max(0, ey - int(self.APPLICATOR_SEARCH_ABOVE_PX))
        y2 = min(h, ey + int(self.APPLICATOR_SEARCH_BELOW_PX))
        roi = img_a4[y1:y2, x1:x2]
        if roi.size == 0:
            return ex, ey, "expected"
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
        r = int(self.APPLICATOR_AUSENTE_RADIUS_PX)
        try:
            found = cv2.HoughCircles(
                cv2.GaussianBlur(gray, (5, 5), 0),
                cv2.HOUGH_GRADIENT,
                dp=1.2,
                minDist=40,
                param1=80,
                param2=18,
                minRadius=max(12, int(r * 0.75)),
                maxRadius=int(r * 1.45),
            )
        except cv2.error:
            found = None
        if found is None or len(found) == 0:
            return ex, ey, "expected"

        circles = sorted(
            (float(c[1]) + y1, float(c[0]) + x1) for c in found[0]
        )  # (y, x), de cima para baixo
        pitch = float(self.APPLICATOR_BUBBLE_PITCH_PX)
        p_tol = float(self.APPLICATOR_PITCH_TOL_PX)
        x_tol = float(self.APPLICATOR_COLUMN_X_TOL_PX)

        # Trincas (b1, b2, b3) alinhadas em x e com o passo do template
        best = None
        for i, (ya, xa) in enumerate(circles):
            for yb, xb in circles[i + 1:]:
                if abs(xb - xa) > x_tol or abs((yb - ya) - pitch) > p_tol:
                    continue
                for yc, xc in circles:
                    if abs(xc - xa) > x_tol or abs((yc - yb) - pitch) > p_tol:
                        continue
                    dist = float(np.hypot(xa - ex, ya - ey))
                    if best is None or dist < best[0]:
                        best = (dist, xa, ya)
        if best is not None:
            return int(round(best[1])), int(round(best[2])), "column"

        # Só um par alinhado (1–2 ou 2–3; ex.: bolinha preenchida sem borda
        # para o Hough): a bolinha 1 é o topo do par ou um passo acima dele.
        best = None
        for i, (ya, xa) in enumerate(circles):
            for yb, xb in circles[i + 1:]:
                if abs(xb - xa) > x_tol or abs((yb - ya) - pitch) > p_tol:
                    continue
                step = yb - ya
                for top in (ya, ya - step):
                    dist = float(np.hypot(xa - ex, top - ey))
                    if best is None or dist < best[0]:
                        best = (dist, xa, top)
        if best is not None and best[0] <= float(self.APPLICATOR_NEAR_MAX_OFFSET_PX):
            return int(round(best[1])), int(round(best[2])), "pair"

        # Coluna incompleta: aceita só um círculo bem próximo do esperado
        near = min(circles, key=lambda c: np.hypot(c[1] - ex, c[0] - ey))
        if np.hypot(near[1] - ex, near[0] - ey) <= float(self.APPLICATOR_NEAR_MAX_OFFSET_PX):
            return int(round(near[1])), int(round(near[0])), "near"
        return ex, ey, "expected"

    def _detect_aluno_ausente(self, img_a4: np.ndarray, blocks: List[Dict]) -> Dict[str, Any]:
        """
        Lê a bolinha "1. Aluno ausente" na imagem A4 já normalizada.

        Isolado do grid de questões. `blocks` é mantido na assinatura por
        compatibilidade; a posição vem da página, não dos blocos.
        """
        cx, cy, method = self._locate_aluno_ausente_bubble(img_a4)
        r = int(self.APPLICATOR_AUSENTE_RADIUS_PX)
        fill_ratio = self._circle_fill_ratio(img_a4, cx, cy, r)
        marked = fill_ratio > self.FILL_THRESHOLD

        log = self.logger.info if method == "column" else self.logger.warning
        log(
            f"🟣 Aluno ausente: method={method} cx={cx} cy={cy} r={r} "
            f"fill={fill_ratio:.3f} marked={marked}"
        )

        if self.debug:
            debug_img = img_a4.copy()
            if len(debug_img.shape) == 2:
                debug_img = cv2.cvtColor(debug_img, cv2.COLOR_GRAY2BGR)
            color = (0, 0, 255) if marked else (0, 255, 0)
            cv2.circle(debug_img, (cx, cy), r, color, 3)
            cv2.circle(debug_img, (cx, cy), 3, color, -1)
            label = f"AUSENTE {'SIM' if marked else 'NAO'} {fill_ratio:.2f} ({method})"
            cv2.putText(
                debug_img, label, (max(10, cx - r), max(30, cy - r - 12)),
                cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 2,
            )
            self._save_debug_image("04_aluno_ausente.jpg", debug_img)

        return {
            "marked": marked,
            "fill_ratio": round(fill_ratio, 4),
            "method": method,
            "cx": cx,
            "cy": cy,
            "r": r,
        }

    def _descartar_resultado_se_ausente(
        self, gabarito_id: Optional[str], student_id: Optional[str]
    ) -> None:
        """Se o cartão for reprocessado como ausente, remove nota 0 já gravada deste aluno."""
        if not gabarito_id or not student_id:
            return
        try:
            from app.models.answerSheetResult import AnswerSheetResult

            from app.services.application_cycle_service import (
                find_answer_sheet_result,
                resolve_answer_sheet_application,
            )

            sheet_app = resolve_answer_sheet_application(str(gabarito_id), create_if_missing=False)
            existing_row = find_answer_sheet_result(
                gabarito_id, student_id, getattr(sheet_app, "id", None)
            )
            existing = [existing_row] if existing_row else []
            if not existing:
                return
            for row in existing:
                db.session.delete(row)
            db.session.commit()
            self.logger.info(
                f"🗑️ AnswerSheetResult removido (aluno ausente): "
                f"gabarito={gabarito_id[:8]}... student={student_id[:8]}..."
            )
            try:
                from app.report_analysis.answer_sheet_aggregate_service import (
                    invalidate_answer_sheet_report_cache_after_result,
                )
                invalidate_answer_sheet_report_cache_after_result(
                    gabarito_id, student_id, commit=True
                )
            except Exception as inv_err:
                self.logger.warning("Invalidate answer_sheet report cache: %s", inv_err)
        except Exception as e:
            db.session.rollback()
            self.logger.warning("Falha ao descartar resultado de ausente: %s", e)

    # =========================================================================
    # PIPELINE PRINCIPAL
    # =========================================================================
    
    def _execute_omr_pipeline(
        self,
        img: np.ndarray,
        topology_json: Dict,
        anchors: Optional[Dict] = None,
        img_a4: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """
        Pipeline de 9 etapas - Execução sequencial

        Args:
            img: Imagem original
            topology_json: Topologia dos blocos
            anchors: Âncoras já detectadas (opcional — evita reprocessar)
            img_a4: Imagem já normalizada para A4 (opcional)

        Returns:
            {"success": True, "answers": {...}} ou
            {"success": False, "error": "..."}
        """
        # ETAPA 1: Pré-processamento
        self.logger.info("🔄 Etapa 1: Pré-processamento")
        processed = self._preprocess_image(img)
        edges = processed["edges"]

        # ETAPA 2: Detectar âncoras A4
        self.logger.info("🔄 Etapa 2: Detectar âncoras A4")
        if anchors is None:
            anchors = self._detect_a4_anchors(img, edges)
        else:
            self.logger.info("   (reutilizando âncoras já detectadas)")
        if anchors is None:
            error_msg = self._format_user_friendly_error("Âncoras A4 não detectadas")
            return {"success": False, "error": error_msg}

        # ETAPA 3: Normalizar para A4 lógico
        self.logger.info("🔄 Etapa 3: Normalizar para A4")
        if img_a4 is None:
            img_a4 = self._normalize_to_a4(img, anchors)
        else:
            self.logger.info("   (reutilizando imagem A4 já normalizada)")

        # ETAPA 4-5: Localizar blocos via fiducial (.omr-block-anchor)
        self.logger.info("🔄 Etapa 4-5: Detectar blocos (fiducial)")
        num_blocks_expected = topology_json.get("num_blocks", 4)
        blocks_topology = topology_json.get("topology", {}).get("blocks", [])
        # Preferir comprimento da topology se divergir
        if blocks_topology:
            num_blocks_expected = len(blocks_topology)

        blocks = self._detect_blocks_via_fiducials(
            img_a4, num_blocks_expected, blocks_topology
        )

        if blocks is None:
            context = {
                'num_blocks_expected': num_blocks_expected,
                'num_blocks_found': 0
            }
            error_msg = self._format_user_friendly_error(
                f"Esperava {num_blocks_expected} blocos, encontrou quantidade diferente",
                context
            )
            return {
                "success": False,
                "error": error_msg
            }

        # Leitura isolada da bolinha "Aluno ausente" (acima do grid, sem alterar blocos)
        ausente_info = self._detect_aluno_ausente(img_a4, blocks)
        
        # ETAPAS 6-9: Processar cada bloco
        self.logger.info("🔄 Etapas 6-9: Processar blocos")
        all_answers = {}
        self.last_bubble_diagnostics = {}
        self.last_geometry_diagnostics = {}
        
        for idx, block in enumerate(blocks):
            block_num = idx + 1
            self.logger.info(f"  📦 Processando bloco {block_num}")
            
            # Extrair ROI do bloco (com margem para o alinhamento B1)
            block_roi, roi_ox, roi_oy = self._extract_block_roi(img_a4, block)

            # Obter configuração do bloco do JSON
            if block_num - 1 >= len(blocks_topology):
                self.logger.error(f"❌ Bloco {block_num} não encontrado no JSON")
                continue
            
            block_config = blocks_topology[block_num - 1]
            
            # ETAPA 6: Mapear topologia → grid
            grid_map = self._map_topology_to_grid(block_roi, block_config)
            if not grid_map:
                continue
            
            # ETAPA 7: Calcular centros das bolhas (nominais do template/JSON)
            bubbles = self._calculate_bubble_centers(grid_map, (roi_ox, roi_oy))

            # ETAPA 7b (B1): alinhar o grid fixo aos círculos impressos
            block_id = block_config.get('block_id', block_num)
            bubbles, geom_diag = self._refine_block_grid(
                block_roi, grid_map, bubbles, block_id=block_id
            )
            self.last_geometry_diagnostics[block_id] = geom_diag
            
            # ETAPA 8: Detectar marcações
            block_answers = self._detect_marked_bubbles(block_roi, bubbles, block_id)
            
            # Adicionar ao resultado geral
            all_answers.update(block_answers)
        
        # ETAPA 9: Construir resultado (feito externamente)
        return {
            "success": True,
            "answers": all_answers,
            "mark_diagnostics": dict(self.last_bubble_diagnostics),
            "geometry_diagnostics": dict(self.last_geometry_diagnostics),
            "aluno_ausente": bool(ausente_info.get("marked")),
            "aluno_ausente_fill_ratio": ausente_info.get("fill_ratio", 0.0),
            "aluno_ausente_method": ausente_info.get("method"),
        }
    
    # =========================================================================
    # ID-GRID (identidade OMR) — constantes próprias; NÃO altera FILL/âncoras/aplicador
    # =========================================================================
    IDGRID_MIN_SEPARATION = 18.0  # score médio filled − empty (escala ~0–255)
    IDGRID_MARKER_SEARCH_PX = 28
    IDGRID_OTSU_BINS = 64
    # Warp A4 eleva baseline das bolhas vazias (~40–65); Otsu puro corta nesse
    # platô. Preferir o maior gap entre scores ordenados quando ele for dominante.
    IDGRID_MIN_GAP_ABS = 40.0
    IDGRID_MIN_GAP_FRAC = 0.25
    # Cartões impressos no layout 4×12 / 12 hex (fase de testes). Remover depois.
    IDGRID_ACCEPT_LEGACY_4ROW = True
    # Cartões com encode prefix K+DD+SS+C (sem linha em identity_codes). Remover depois.
    IDGRID_ACCEPT_LEGACY_PREFIX = True

    def _resolve_idgrid_prefix(
        self, model, prefix: str, label: str
    ) -> Tuple[Optional[str], str]:
        """
        Resolve prefixo hex do ID-Grid (case-insensitive).
        Retorna (id|None, status) com status in {'ok','ambiguous','missing'}.
        NÃO altera _resolve_qr_id.
        """
        text = (prefix or "").strip().lower()
        if not text:
            return None, "missing"
        matches = (
            model.query.filter(model.id.ilike(f"{text}%")).limit(2).all()
        )
        if len(matches) == 1:
            return str(matches[0].id), "ok"
        if not matches:
            self.logger.error(f"❌ {label} não encontrado para prefixo ID-Grid {text}")
            return None, "missing"
        self.logger.error(f"❌ Prefixo ID-Grid ambíguo de {label}: {text}")
        return None, "ambiguous"

    def _otsu_threshold_scores(self, scores: np.ndarray) -> Optional[float]:
        """
        Limiar 1D para scores do ID-Grid.

        Preferência: maior gap entre scores ordenados (robusto a baseline elevada
        pós-warp). Fallback: Otsu em histograma fixo. None se degenerado.
        """
        if scores is None or scores.size < 2:
            return None
        vals = np.asarray(scores, dtype=np.float64).ravel()
        lo, hi = float(vals.min()), float(vals.max())
        span = hi - lo
        if span < 1e-6:
            return None

        order = np.sort(vals)
        gaps = np.diff(order)
        gap_i = int(np.argmax(gaps))
        max_gap = float(gaps[gap_i])
        min_gap = max(
            float(self.IDGRID_MIN_GAP_ABS),
            float(self.IDGRID_MIN_GAP_FRAC) * span,
        )
        if max_gap >= min_gap:
            return float((order[gap_i] + order[gap_i + 1]) / 2.0)

        # Fallback Otsu (histograma em bins fixos)
        hist, bin_edges = np.histogram(
            vals, bins=int(self.IDGRID_OTSU_BINS), range=(lo, hi)
        )
        hist = hist.astype(np.float64)
        total = hist.sum()
        if total <= 0:
            return None
        prob = hist / total
        omega = np.cumsum(prob)
        mu = np.cumsum(prob * (bin_edges[:-1] + bin_edges[1:]) / 2.0)
        mu_t = mu[-1]
        sigma_b = (mu_t * omega - mu) ** 2 / (omega * (1.0 - omega) + 1e-12)
        sigma_b[omega <= 0] = 0
        sigma_b[omega >= 1] = 0
        k = int(np.argmax(sigma_b))
        return float((bin_edges[k] + bin_edges[k + 1]) / 2.0)

    def _idgrid_refine_origin(
        self, gray: np.ndarray, geo: Dict[str, Any]
    ) -> Tuple[float, float]:
        """Desloca origem da faixa via marcadores sólidos (±search)."""
        dx = dy = 0.0
        h, w = gray.shape[:2]
        half = int(self.IDGRID_MARKER_SEARCH_PX)

        def _marker_offset(cx: float, cy: float, size: float) -> Tuple[float, float]:
            x0 = max(0, int(cx - size / 2 - half))
            x1 = min(w, int(cx + size / 2 + half))
            y0 = max(0, int(cy - size / 2 - half))
            y1 = min(h, int(cy + size / 2 + half))
            roi = gray[y0:y1, x0:x1]
            if roi.size == 0:
                return 0.0, 0.0
            # Marcador = região mais escura
            blur = cv2.GaussianBlur(roi, (5, 5), 0)
            _, thr = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
            ys, xs = np.where(thr > 0)
            if xs.size < 8:
                return 0.0, 0.0
            found_cx = float(xs.mean()) + x0
            found_cy = float(ys.mean()) + y0
            return found_cx - cx, found_cy - cy

        lm = geo["left_marker"]
        rm = geo["right_marker"]
        odx_l, ody_l = _marker_offset(lm["cx"], lm["cy"], lm["size"])
        odx_r, ody_r = _marker_offset(rm["cx"], rm["cy"], rm["size"])
        # Média dos dois; se um falhar (0,0) e o outro não, usa o válido
        offsets = []
        if abs(odx_l) + abs(ody_l) > 0.5:
            offsets.append((odx_l, ody_l))
        if abs(odx_r) + abs(ody_r) > 0.5:
            offsets.append((odx_r, ody_r))
        if offsets:
            dx = float(np.mean([o[0] for o in offsets]))
            dy = float(np.mean([o[1] for o in offsets]))
            # Limita deslocamento para não pular para fora da faixa
            dx = float(np.clip(dx, -half, half))
            dy = float(np.clip(dy, -half, half))
        return dx, dy

    def _score_idgrid_centers(
        self,
        gray: np.ndarray,
        geo: Dict[str, Any],
        centers: List[Tuple[float, float]],
    ) -> Tuple[Optional[np.ndarray], List[Tuple[int, int]], int, Dict[str, Any]]:
        """Ink-map + scores nas posições. Retorna (scores, centers_xy, r, meta_roi)."""
        slot = geo["slot"]
        pad = max(24, int(round(float(geo["radius"]) * 2)))
        y0 = max(0, int(slot["top"]) - pad)
        y1 = min(gray.shape[0], int(slot["bottom"]) + pad)
        x0 = max(0, int(slot["left"]) - pad)
        x1 = min(gray.shape[1], int(slot["right"]) + pad)
        roi = gray[y0:y1, x0:x1]
        if roi.size == 0:
            return None, [], 0, {}
        ink_map = self._build_ink_strength_map(roi)
        dx, dy = self._idgrid_refine_origin(gray, geo)
        r = max(2, int(round(float(geo["radius"]))))
        scores: List[float] = []
        centers_xy: List[Tuple[int, int]] = []
        for cx0, cy0 in centers:
            cx = int(round(cx0 + dx)) - x0
            cy = int(round(cy0 + dy)) - y0
            feats = self._bubble_mark_features(ink_map, cx, cy, r)
            scores.append(float(feats["score"]))
            centers_xy.append((cx + x0, cy + y0))
        return (
            np.asarray(scores, dtype=np.float64),
            centers_xy,
            r,
            {"slot": slot, "y0": y0, "x0": x0},
        )

    def _decode_idgrid_from_scores(
        self,
        scores_arr: np.ndarray,
        *,
        n_groups: int,
        bits_per_group: int,
        decode_fn,
        group_major: bool,
    ) -> Dict[str, Any]:
        """
        Otsu + nibbles.
        group_major=True: scores em ordem grupo×bit (1×24).
        group_major=False: scores em ordem col×row legado (4×12, row=bit).
        """
        thr = self._otsu_threshold_scores(scores_arr)
        if thr is None:
            if float(scores_arr.max()) < 25.0:
                return {"absent": True}
            return {
                "present": True,
                "checksum_ok": False,
                "decoded": None,
                "raw": None,
                "reason": "sem_separacao",
                "filled": None,
                "separation": 0.0,
                "threshold": None,
                "n_filled": 0,
            }

        filled = scores_arr >= thr
        if filled.any() and (~filled).any():
            sep = float(scores_arr[filled].mean() - scores_arr[~filled].mean())
        else:
            sep = 0.0
        n_on = int(filled.sum())
        if n_on < 2 and sep < self.IDGRID_MIN_SEPARATION:
            return {"absent": True}
        if sep < self.IDGRID_MIN_SEPARATION:
            return {
                "present": True,
                "checksum_ok": False,
                "decoded": None,
                "raw": None,
                "reason": "separacao_insuficiente",
                "filled": filled,
                "separation": sep,
                "threshold": thr,
                "n_filled": n_on,
            }

        from app.services.cartao_resposta.identity_grid import bits_to_nibble

        nibbles: List[int] = []
        if group_major:
            for g in range(n_groups):
                base = g * bits_per_group
                bits = [bool(filled[base + b]) for b in range(bits_per_group)]
                nibbles.append(bits_to_nibble(bits))
        else:
            # legado: col major, cada col tem bits_per_group rows
            for col in range(n_groups):
                base = col * bits_per_group
                bits = [bool(filled[base + row]) for row in range(bits_per_group)]
                nibbles.append(bits_to_nibble(bits))
        raw = "".join(f"{n:X}" for n in nibbles)
        decoded = decode_fn(raw)
        return {
            "present": True,
            "checksum_ok": decoded is not None,
            "decoded": decoded,
            "raw": raw,
            "filled": filled,
            "separation": sep,
            "threshold": thr,
            "n_filled": n_on,
        }

    def _resolve_idgrid_decoded(self, raw: Optional[str]) -> Optional[Dict[str, Any]]:
        """
        Token DB (v2) → IDs completos; senão legado prefix K+DD+SS+C.
        Retorna dict no formato de decoded (com source) ou None.
        """
        if not raw:
            return None
        from app.services.cartao_resposta.identity_code_service import (
            identity_dict_from_code,
        )
        from app.services.cartao_resposta.identity_grid import decode as decode_prefix

        token_ids = identity_dict_from_code(raw)
        if token_ids:
            return token_ids

        if not self.IDGRID_ACCEPT_LEGACY_PREFIX:
            return None
        legacy = decode_prefix(raw)
        if not legacy:
            return None
        legacy = dict(legacy)
        legacy["source"] = "prefix"
        return legacy

    def _read_identity_grid(self, img_a4: np.ndarray) -> Optional[Dict[str, Any]]:
        """
        Lê a faixa ID-Grid na imagem A4 normalizada (layout 1×24 / 6 hex).

        Fluxo 1×24: checksum token (decode_token) → lookup DB; se miss, prefixo legado.
        Se IDGRID_ACCEPT_LEGACY_4ROW e o layout novo falhar, tenta 4×12 / 12 hex.

        Returns:
            None se a faixa está ausente (cartão sem ID-Grid).
            Dict com decoded/raw/checksum_ok/present=True; decoded=None se inválida.
        """
        from app.services.cartao_resposta.identity_grid import (
            BITS_PER_GROUP,
            N_COLS_LEGACY,
            N_GROUPS,
            N_ROWS_LEGACY,
            decode_legacy_12,
            decode_token,
            grid_geometry_px,
            grid_geometry_px_legacy_4row,
        )

        if img_a4 is None or img_a4.size == 0:
            return None

        if len(img_a4.shape) == 3:
            gray = cv2.cvtColor(img_a4, cv2.COLOR_BGR2GRAY)
        else:
            gray = img_a4

        # --- Layout novo 1×24 ---
        geo = grid_geometry_px()
        centers_new = [(float(x), float(geo["center_y"])) for x in geo["centers_x"]]
        scores_new, centers_xy, r, _meta = self._score_idgrid_centers(
            gray, geo, centers_new
        )
        if scores_new is None:
            return None

        result = self._decode_idgrid_from_scores(
            scores_new,
            n_groups=N_GROUPS,
            bits_per_group=BITS_PER_GROUP,
            decode_fn=decode_token,
            group_major=True,
        )
        if result.get("absent"):
            # Pode ser cartão sem faixa OU legado com geometria diferente —
            # tenta legado antes de declarar ausente.
            pass
        elif result.get("checksum_ok"):
            resolved = self._resolve_idgrid_decoded(result.get("raw"))
            ok = resolved is not None
            if self.debug:
                self._debug_draw_idgrid(
                    img_a4, geo["slot"], centers_xy, result["filled"], r,
                    result.get("raw"), ok, result.get("separation") or 0.0,
                    layout="1x24",
                )
            return {
                "present": True,
                "checksum_ok": ok,
                "decoded": resolved,
                "raw": result.get("raw"),
                "separation": result.get("separation"),
                "threshold": result.get("threshold"),
                "n_filled": result.get("n_filled"),
                "layout": "1x24",
                "reason": None if ok else "code_not_found",
            }

        # --- Fallback legado 4×12 / 12 hex ---
        # IDGRID_ACCEPT_LEGACY_4ROW: remover quando não houver mais cartões 4×12.
        if self.IDGRID_ACCEPT_LEGACY_4ROW:
            geo_l = grid_geometry_px_legacy_4row()
            centers_l: List[Tuple[float, float]] = []
            for col in range(N_COLS_LEGACY):
                for row in range(N_ROWS_LEGACY):
                    centers_l.append(
                        (float(geo_l["cols_x"][col]), float(geo_l["rows_y"][row]))
                    )
            scores_l, centers_xy_l, r_l, _ = self._score_idgrid_centers(
                gray, geo_l, centers_l
            )
            if scores_l is not None:
                legacy = self._decode_idgrid_from_scores(
                    scores_l,
                    n_groups=N_COLS_LEGACY,
                    bits_per_group=N_ROWS_LEGACY,
                    decode_fn=decode_legacy_12,
                    group_major=False,
                )
                if legacy.get("checksum_ok"):
                    if self.debug:
                        self._debug_draw_idgrid(
                            img_a4, geo_l["slot"], centers_xy_l, legacy["filled"], r_l,
                            legacy.get("raw"), True, legacy.get("separation") or 0.0,
                            layout="4x12-legacy",
                        )
                    return {
                        "present": True,
                        "checksum_ok": True,
                        "decoded": legacy["decoded"],
                        "raw": legacy["raw"],
                        "separation": legacy["separation"],
                        "threshold": legacy["threshold"],
                        "n_filled": legacy["n_filled"],
                        "layout": "4x12-legacy",
                    }
                if result.get("absent") and legacy.get("absent"):
                    return None
                # Preferir o resultado novo (inválido) se legado também falhou
                if result.get("absent") and not legacy.get("absent"):
                    result = legacy

        if result.get("absent"):
            return None

        if self.debug:
            filled = result.get("filled")
            self._debug_draw_idgrid(
                img_a4, geo["slot"], centers_xy,
                filled if filled is not None else np.zeros(len(centers_xy), dtype=bool),
                r, result.get("raw"), bool(result.get("checksum_ok")),
                result.get("separation") or 0.0,
                layout=result.get("layout") or "1x24",
            )

        return {
            "present": True,
            "checksum_ok": bool(result.get("checksum_ok")),
            "decoded": result.get("decoded"),
            "raw": result.get("raw"),
            "separation": result.get("separation"),
            "threshold": result.get("threshold"),
            "n_filled": result.get("n_filled"),
            "reason": result.get("reason"),
            "layout": result.get("layout") or "1x24",
        }

    def _debug_draw_idgrid(
        self,
        img_a4: np.ndarray,
        slot: Dict[str, Any],
        centers: List[Tuple[int, int]],
        filled: np.ndarray,
        r: int,
        raw: Optional[str],
        checksum_ok: bool,
        sep: float,
        layout: str,
    ) -> None:
        dbg = (
            img_a4.copy()
            if len(img_a4.shape) == 3
            else cv2.cvtColor(img_a4, cv2.COLOR_GRAY2BGR)
        )
        for i, (cx, cy) in enumerate(centers):
            on = bool(filled[i]) if filled is not None and i < len(filled) else False
            color = (0, 200, 0) if on else (80, 80, 200)
            cv2.circle(dbg, (int(cx), int(cy)), r, color, 2)
        cv2.putText(
            dbg,
            f"IDGRID[{layout}] {raw} ok={checksum_ok} sep={sep:.1f}",
            (int(slot["left"]), max(20, int(slot["top"]) - 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (0, 0, 255),
            2,
        )
        self._save_debug_image("05_identity_grid.jpg", dbg)

    def _identity_from_idgrid(
        self, decoded: Dict[str, str]
    ) -> Dict[str, Any]:
        """Resolve student/document a partir do decode do ID-Grid."""
        from app.models.answerSheetGabarito import AnswerSheetGabarito
        from app.models.student import Student
        from app.models.test import Test
        from app.services.cartao_resposta.identity_grid import KIND_GABARITO

        # Token v2: IDs completos já vieram do banco.
        if decoded.get("source") == "token":
            student_id = decoded.get("student_id")
            gabarito_id = decoded.get("gabarito_id")
            test_id = decoded.get("test_id")
            kind = decoded.get("kind")
            st_ok = "ok" if student_id else "missing"
            doc_ok = "ok" if (gabarito_id or test_id) else "missing"
            return {
                "student_id": student_id,
                "student_status": st_ok,
                "gabarito_id": gabarito_id,
                "test_id": test_id,
                "doc_status": doc_ok,
                "kind": kind,
            }

        student_id, st_status = self._resolve_idgrid_prefix(
            Student, decoded["student_prefix"], "Aluno"
        )
        kind = decoded["kind"]
        if kind == KIND_GABARITO:
            doc_id, doc_status = self._resolve_idgrid_prefix(
                AnswerSheetGabarito, decoded["document_prefix"], "Gabarito"
            )
            return {
                "student_id": student_id,
                "student_status": st_status,
                "gabarito_id": doc_id,
                "test_id": None,
                "doc_status": doc_status,
                "kind": kind,
            }
        doc_id, doc_status = self._resolve_idgrid_prefix(
            Test, decoded["document_prefix"], "Prova"
        )
        return {
            "student_id": student_id,
            "student_status": st_status,
            "gabarito_id": None,
            "test_id": doc_id,
            "doc_status": doc_status,
            "kind": kind,
        }

    def _merge_qr_and_idgrid(
        self,
        qr_data: Optional[Dict[str, str]],
        idgrid: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Cruza QR e ID-Grid conforme matriz do plano.

        Retorno:
          ok, mismatch, ambiguous, identity_source, identity_confidence,
          idgrid_checksum_ok, student_id, gabarito_id, test_id
        """
        qr_ok = bool(qr_data and (qr_data.get("gabarito_id") or qr_data.get("test_id")))
        grid_present = bool(idgrid and idgrid.get("present"))
        grid_checksum_ok = bool(idgrid and idgrid.get("checksum_ok") and idgrid.get("decoded"))
        idgrid_checksum_ok = bool(idgrid.get("checksum_ok")) if grid_present else None

        base = {
            "ok": False,
            "mismatch": False,
            "ambiguous": False,
            "identity_source": None,
            "identity_confidence": None,
            "idgrid_checksum_ok": idgrid_checksum_ok,
            "identity_mismatch": False,
            "student_id": None,
            "gabarito_id": None,
            "test_id": None,
        }

        # Legado: faixa ausente + QR ok
        if not grid_present and qr_ok:
            base.update({
                "ok": True,
                "identity_source": "qr",
                "identity_confidence": None,  # igual a hoje
                "student_id": qr_data.get("student_id"),
                "gabarito_id": qr_data.get("gabarito_id"),
                "test_id": qr_data.get("test_id"),
            })
            return base

        grid_ids = None
        if grid_checksum_ok:
            grid_ids = self._identity_from_idgrid(idgrid["decoded"])
            ambiguous = (
                grid_ids["student_status"] == "ambiguous"
                or grid_ids["doc_status"] == "ambiguous"
            )
            grid_resolved = (
                grid_ids["student_status"] == "ok"
                and grid_ids["doc_status"] == "ok"
                and grid_ids["student_id"]
                and (grid_ids["gabarito_id"] or grid_ids["test_id"])
            )
        else:
            ambiguous = False
            grid_resolved = False

        # Prefixo ambíguo: cruza com QR; se continuar ambíguo → needs_review
        if grid_checksum_ok and ambiguous:
            if qr_ok:
                # QR desempata se prefixos batem
                same_student = (
                    not qr_data.get("student_id")
                    or not grid_ids["student_id"]
                    or qr_data.get("student_id") == grid_ids["student_id"]
                    or (
                        grid_ids["student_status"] == "ambiguous"
                        and qr_data.get("student_id")
                        and str(qr_data["student_id"]).lower().startswith(
                            idgrid["decoded"]["student_prefix"].lower()
                        )
                    )
                )
                if same_student and (
                    (qr_data.get("gabarito_id") and grid_ids.get("gabarito_id") in (None, qr_data.get("gabarito_id")))
                    or (qr_data.get("test_id") and grid_ids.get("test_id") in (None, qr_data.get("test_id")))
                    or grid_ids["doc_status"] == "ambiguous"
                ):
                    base.update({
                        "ok": True,
                        "identity_source": "qr",
                        "identity_confidence": "medium",
                        "student_id": qr_data.get("student_id"),
                        "gabarito_id": qr_data.get("gabarito_id"),
                        "test_id": qr_data.get("test_id"),
                    })
                    return base
            base.update({"ok": False, "ambiguous": True})
            return base

        if qr_ok and grid_resolved:
            qr_student = qr_data.get("student_id")
            qr_gab = qr_data.get("gabarito_id")
            qr_test = qr_data.get("test_id")
            g_student = grid_ids["student_id"]
            g_gab = grid_ids.get("gabarito_id")
            g_test = grid_ids.get("test_id")

            student_match = (not qr_student) or (qr_student == g_student)
            doc_match = True
            if qr_gab or g_gab:
                doc_match = qr_gab == g_gab
            elif qr_test or g_test:
                doc_match = qr_test == g_test

            if student_match and doc_match:
                base.update({
                    "ok": True,
                    "identity_source": "qr+idgrid",
                    "identity_confidence": "high",
                    "student_id": qr_student or g_student,
                    "gabarito_id": qr_gab or g_gab,
                    "test_id": qr_test or g_test,
                })
                return base

            base.update({
                "ok": False,
                "mismatch": True,
                "identity_mismatch": True,
                "identity_source": "conflict",
                "identity_confidence": "low",
                "student_id": qr_student or g_student,
                "gabarito_id": qr_gab or g_gab,
                "test_id": qr_test or g_test,
            })
            return base

        if qr_ok and not grid_resolved:
            # Faixa presente mas inválida: segue só com QR (medium)
            # Faixa ausente já tratada acima
            conf = "medium" if grid_present else None
            base.update({
                "ok": True,
                "identity_source": "qr",
                "identity_confidence": conf,
                "student_id": qr_data.get("student_id"),
                "gabarito_id": qr_data.get("gabarito_id"),
                "test_id": qr_data.get("test_id"),
            })
            return base

        if grid_resolved and not qr_ok:
            base.update({
                "ok": True,
                "identity_source": "idgrid",
                "identity_confidence": "medium",
                "student_id": grid_ids["student_id"],
                "gabarito_id": grid_ids.get("gabarito_id"),
                "test_id": grid_ids.get("test_id"),
            })
            return base

        # Nenhum válido
        return base

    def _load_gabarito_for_identity(
        self, gabarito_id: Optional[str], test_id: Optional[str], student_id: Optional[str]
    ) -> Tuple[Optional[Any], Optional[Dict], Optional[str]]:
        """
        Carrega gabarito/topology a partir da identidade resolvida.
        Retorna (gabarito_obj, gabarito_dict, error_msg).
        """
        from app.models.answerSheetGabarito import AnswerSheetGabarito

        gabarito_obj = None
        if gabarito_id:
            gabarito_obj = AnswerSheetGabarito.query.get(gabarito_id)
            if not gabarito_obj:
                return None, None, f"Gabarito {gabarito_id[:8]}... não encontrado"
        elif test_id:
            gabarito_obj = AnswerSheetGabarito.query.filter_by(test_id=test_id).first()
            if gabarito_obj:
                self.logger.info(
                    f"✅ Gabarito encontrado em AnswerSheetGabarito (fonte central) "
                    f"para test_id: {gabarito_obj.id[:8]}..."
                )
            else:
                from app.models.physicalTestForm import PhysicalTestForm

                physical_form = PhysicalTestForm.query.filter_by(test_id=test_id).first()
                if physical_form and physical_form.blocks_config and physical_form.correct_answers:
                    class GabaritoTemp:
                        def __init__(self, form):
                            self.id = f"physical_{form.test_id}"
                            self.test_id = form.test_id
                            self.num_questions = form.num_questions
                            self.use_blocks = form.use_blocks
                            self.blocks_config = form.blocks_config
                            self.correct_answers = form.correct_answers

                    gabarito_obj = GabaritoTemp(physical_form)
                    self.logger.info(
                        f"✅ Dados de correção encontrados em PhysicalTestForm "
                        f"(fallback) para test_id: {test_id[:8]}..."
                    )
                else:
                    self.logger.warning(
                        f"⚠️ Dados de correção não encontrados para test_id "
                        f"{test_id[:8]}..., montando dinamicamente"
                    )
                    gabarito_obj = self._criar_gabarito_de_test(test_id)
                    if not gabarito_obj:
                        return None, None, f"Prova {test_id[:8]}... não encontrada ou sem questões"
        else:
            return None, None, "Identidade sem gabarito_id ou test_id"

        if not gabarito_obj:
            return None, None, "Gabarito não encontrado"

        topology_json = {
            "num_blocks": gabarito_obj.blocks_config.get("num_blocks", 1),
            "use_blocks": gabarito_obj.use_blocks,
            "total_questions": gabarito_obj.num_questions,
            "topology": gabarito_obj.blocks_config.get("topology", {}),
        }
        if not topology_json.get("topology") or not topology_json["topology"].get("blocks"):
            return None, None, "Gabarito não possui estrutura de topologia. Regenere os cartões."

        gabarito_raw = gabarito_obj.correct_answers or {}
        gabarito: Dict[int, str] = {}
        for key, value in gabarito_raw.items():
            try:
                gabarito[int(key)] = value
            except (ValueError, TypeError):
                self.logger.warning(f"⚠️ Chave de gabarito inválida: {key}")

        self.logger.info(f"✅ Gabarito carregado: {len(gabarito)} questões")
        if self.debug and len(gabarito) > 0:
            sample_questions = sorted(list(gabarito.keys()))[:5]
            sample_str = ", ".join([f"Q{q}={gabarito[q]}" for q in sample_questions])
            self.logger.info(f"   Amostra gabarito: {sample_str}")

        return gabarito_obj, {"topology_json": topology_json, "gabarito": gabarito}, None

    # =========================================================================
    # FUNÇÃO PRINCIPAL PÚBLICA
    # =========================================================================
    
    def _fail_correction(self, error_msg: str, student_id: Optional[str] = None) -> Dict[str, Any]:
        """Erro da correção. Inclui student_id quando o QR já foi lido."""
        payload: Dict[str, Any] = {"success": False, "error": error_msg}
        if student_id:
            payload["student_id"] = student_id
        return payload

    def corrigir_cartao_resposta(self, image_path: str = None, image_data: bytes = None,
                                 topology_json: Dict = None, gabarito: Dict[int, str] = None,
                                 auto_detect_qr: bool = True) -> Dict[str, Any]:
        """
        Função principal - Corrige um cartão-resposta completo
        
        Args:
            image_path: Caminho da imagem (opcional se image_data for fornecido)
            image_data: Bytes da imagem (opcional se image_path for fornecido)
            topology_json: JSON com estrutura do cartão (opcional se auto_detect_qr=True)
            gabarito: Respostas corretas {1: "A", 2: "C", ...} (opcional se auto_detect_qr=True)
            auto_detect_qr: Se True, detecta QR code e carrega gabarito automaticamente
        
        Returns:
            Resultado completo com estatísticas
        """
        student_id = None
        try:
            if self.debug:
                import os
                if not os.path.exists(self.debug_dir):
                    os.makedirs(self.debug_dir)
                self.debug_timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                self.logger.info(f"🐛 Debug: run_id={self.debug_timestamp}")

            # Carregar imagem
            if image_path:
                self.logger.info(f"🎯 Iniciando correção: {image_path}")
                img = cv2.imread(image_path)
            elif image_data:
                self.logger.info(f"🎯 Iniciando correção de bytes")
                import numpy as np
                nparr = np.frombuffer(image_data, np.uint8)
                img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            else:
                error_msg = self._format_user_friendly_error("Nenhuma imagem fornecida")
                return {"success": False, "error": error_msg}
            
            if img is None:
                error_msg = self._format_user_friendly_error("Falha ao carregar imagem")
                return {"success": False, "error": error_msg}
            
            # Salvar imagem de entrada para debug
            if self.debug:
                self._save_debug_image("00_input_image.jpg", img)

            precomputed_anchors = None
            precomputed_img_a4 = None
            qr_data = None
            student_id = None
            gabarito_id = None
            test_id = None
            gabarito_obj = None
            identity_meta: Dict[str, Any] = {
                "identity_source": None,
                "identity_confidence": None,
                "idgrid_checksum_ok": None,
                "identity_mismatch": False,
            }

            # Ordem: QR (não aborta se ausente) → âncoras → A4 → ID-Grid → identidade
            if auto_detect_qr:
                self.logger.info("🔍 QR na imagem original (prioridade de estabilidade)...")
                try:
                    qr_data = self._detectar_qr_code(img)

                    precomputed_anchors = self._detect_a4_anchors(img, None)

                    if not qr_data and precomputed_anchors is not None:
                        precomputed_img_a4 = self._normalize_to_a4(img, precomputed_anchors)
                        self.logger.info("🔍 Fallback: QR na imagem A4 normalizada...")
                        qr_data = self._detectar_qr_code(precomputed_img_a4)
                except QrEntityNotFoundError as e:
                    # QR detectado e decodificado; cartão/aluno/prova ausente no tenant
                    error_msg = self._format_user_friendly_error(str(e))
                    return self._fail_correction(error_msg)

                if precomputed_anchors is None:
                    precomputed_anchors = self._detect_a4_anchors(img, None)
                if precomputed_anchors is None:
                    error_msg = self._format_user_friendly_error("Âncoras A4 não detectadas")
                    return self._fail_correction(
                        error_msg, (qr_data or {}).get("student_id")
                    )

                if precomputed_img_a4 is None:
                    precomputed_img_a4 = self._normalize_to_a4(img, precomputed_anchors)

                idgrid_result = None
                try:
                    from app.config import Config
                    if Config.ID_GRID_ENABLED:
                        self.logger.info("🔍 Lendo ID-Grid na imagem A4...")
                        idgrid_result = self._read_identity_grid(precomputed_img_a4)
                except Exception as e:
                    self.logger.warning(f"⚠️ Falha ao ler ID-Grid (segue com QR): {e}")
                    idgrid_result = None

                identity = self._merge_qr_and_idgrid(qr_data, idgrid_result)
                identity_meta = {
                    "identity_source": identity.get("identity_source"),
                    "identity_confidence": identity.get("identity_confidence"),
                    "idgrid_checksum_ok": identity.get("idgrid_checksum_ok"),
                    "identity_mismatch": bool(identity.get("identity_mismatch")),
                }

                if identity.get("mismatch"):
                    self.logger.warning("⚠️ Identificadores QR e ID-Grid divergentes")
                    return {
                        "success": True,
                        "status": "needs_review",
                        "needs_review_reason": "identificadores_divergentes",
                        "saved": False,
                        "student_id": identity.get("student_id"),
                        "gabarito_id": identity.get("gabarito_id"),
                        "test_id": identity.get("test_id"),
                        "total_questions": 0,
                        "correct_answers": 0,
                        "wrong_answers": 0,
                        "blank_answers": 0,
                        "invalid_answers": 0,
                        "score": 0,
                        "detailed_answers": [],
                        "student_answers": {},
                        "answer_key": {},
                        **identity_meta,
                    }

                if identity.get("ambiguous"):
                    self.logger.warning("⚠️ Prefixo ID-Grid ambíguo sem desempate")
                    return {
                        "success": True,
                        "status": "needs_review",
                        "needs_review_reason": "identificador_ambiguo",
                        "saved": False,
                        "student_id": identity.get("student_id"),
                        "gabarito_id": identity.get("gabarito_id"),
                        "test_id": identity.get("test_id"),
                        "total_questions": 0,
                        "correct_answers": 0,
                        "wrong_answers": 0,
                        "blank_answers": 0,
                        "invalid_answers": 0,
                        "score": 0,
                        "detailed_answers": [],
                        "student_answers": {},
                        "answer_key": {},
                        **identity_meta,
                    }

                if not identity.get("ok"):
                    error_msg = self._format_user_friendly_error(
                        "QR Code não encontrado no cartão"
                    )
                    return self._fail_correction(error_msg)

                student_id = identity.get("student_id")
                gabarito_id = identity.get("gabarito_id")
                test_id = identity.get("test_id")

                gabarito_obj, loaded, load_err = self._load_gabarito_for_identity(
                    gabarito_id, test_id, student_id
                )
                if load_err:
                    error_msg = self._format_user_friendly_error(load_err)
                    return self._fail_correction(error_msg, student_id)
                topology_json = loaded["topology_json"]
                gabarito = loaded["gabarito"]

            # Validar parâmetros
            if not topology_json:
                error_msg = self._format_user_friendly_error("topology_json é obrigatório")
                return self._fail_correction(error_msg, student_id)
            if not gabarito:
                error_msg = self._format_user_friendly_error("gabarito é obrigatório ou está vazio")
                return self._fail_correction(error_msg, student_id)
            
            # Executar pipeline (reutiliza âncoras/A4 se já calculados para o QR)
            result = self._execute_omr_pipeline(
                img,
                topology_json,
                anchors=precomputed_anchors,
                img_a4=precomputed_img_a4,
            )

            if not result["success"]:
                if student_id:
                    result["student_id"] = student_id
                return result
            
            # Comparar com gabarito
            answers = result["answers"]
            correction = self._build_result(answers, gabarito)
            aluno_ausente = bool(result.get("aluno_ausente"))
            motivo_ausencia = "bolinha_aplicador" if aluno_ausente else None
            # D1: cartão sem respostas só vira ausente com evidência positiva de
            # branco (scores baixos). Caso contrário → needs_review (não zera).
            needs_review_blank = False
            if not aluno_ausente and self._cartao_sem_nenhuma_resposta(correction):
                if self._evidence_cartao_em_branco():
                    aluno_ausente = True
                    motivo_ausencia = "cartao_em_branco"
                else:
                    needs_review_blank = True
                    self.logger.warning(
                        "Cartão sem respostas marcadas, mas sem evidência de "
                        "branco — status needs_review (não marca ausente)"
                    )
            correction["aluno_ausente"] = aluno_ausente
            correction["motivo_ausencia"] = motivo_ausencia
            correction["aluno_ausente_fill_ratio"] = result.get("aluno_ausente_fill_ratio", 0.0)
            correction["aluno_ausente_method"] = (
                result.get("aluno_ausente_method")
                if motivo_ausencia == "bolinha_aplicador"
                else motivo_ausencia
            )
            correction["saved"] = False
            if aluno_ausente:
                correction["status"] = "aluno_ausente"
            elif needs_review_blank:
                correction["status"] = "needs_review"
                correction["needs_review_reason"] = "marcacoes_fracas_ou_duvidosas"
            else:
                correction["status"] = "corrigido"
            
            # ============================================
            # IMPRIMIR RESUMO DETALHADO NO TERMINAL
            # ============================================
            self._print_correction_summary(topology_json, answers, gabarito, correction)
            
            # Identidade resolvida (QR e/ou ID-Grid)
            if auto_detect_qr:
                correction["student_id"] = student_id
                correction["gabarito_id"] = gabarito_id or (
                    getattr(gabarito_obj, "id", None) if gabarito_obj is not None else None
                )
                correction["test_id"] = test_id
                correction.update(identity_meta)
            
            if aluno_ausente:
                self.logger.info(
                    "Aluno ausente (%s, fill=%.3f, method=%s) — nota NAO sera persistida",
                    motivo_ausencia,
                    correction.get("aluno_ausente_fill_ratio") or 0.0,
                    correction.get("aluno_ausente_method"),
                )
                self._descartar_resultado_se_ausente(
                    correction.get("gabarito_id"),
                    correction.get("student_id"),
                )
                return correction

            # needs_review: não descarta resultado salvo nem força nota zero
            if correction.get("status") == "needs_review" and needs_review_blank:
                self.logger.info(
                    "needs_review (sem evidência de branco) — não persistindo "
                    "nota automática"
                )
                return correction

            self.logger.info(
                f"✅ Correção finalizada: "
                f"{correction['correct_answers']}/{correction['total_questions']} corretas "
                f"({correction['score']:.1f}%)"
            )
            
            # Salvar resultado no banco automaticamente
            saved_result = None
            if correction.get('student_id') and (correction.get('gabarito_id') or correction.get('test_id')):
                saved_result = self.salvar_resultado(correction)
                if saved_result:
                    correction['answer_sheet_result_id'] = saved_result.get('id')
                    correction['evaluation_result_id'] = saved_result.get('id')
                    correction['saved'] = True
            
            return correction
            
        except Exception as e:
            self.logger.error(f"❌ Erro ao corrigir cartão: {str(e)}", exc_info=True)
            error_msg = self._format_user_friendly_error(f"Erro interno: {str(e)}")
            return self._fail_correction(error_msg, student_id)
    
    # =========================================================================
    # FUNÇÕES AUXILIARES
    # =========================================================================
    
    def _print_correction_summary(self, topology_json: Dict, answers: Dict,
                                  gabarito: Dict, correction: Dict):
        """
        Imprime resumo detalhado da correção no terminal
        
        Args:
            topology_json: JSON com topologia dos blocos
            answers: Respostas detectadas {1: "A", 2: "B", ...}
            gabarito: Respostas corretas {1: "A", 2: "C", ...}
            correction: Resultado da correção
        """
        print("\n" + "="*80)
        print("📊 RESUMO DA CORREÇÃO - PIPELINE OMR ROBUSTO")
        print("="*80)
        
        # Informações gerais
        print(f"\n🎯 RESULTADO GERAL:")
        print(f"   Total de questões: {correction['total_questions']}")
        print(f"   ✅ Corretas: {correction['correct_answers']}")
        print(f"   ❌ Erradas: {correction['wrong_answers']}")
        print(f"   ⭕ Em branco: {correction['blank_answers']}")
        print(f"   ⚠️  Inválidas: {correction['invalid_answers']}")
        print(f"   📈 Nota: {correction['score']:.2f}%")
        if correction.get("aluno_ausente"):
            print(
                f"   ALUNO AUSENTE ({correction.get('motivo_ausencia')}) "
                f"fill={correction.get('aluno_ausente_fill_ratio')} "
                f"method={correction.get('aluno_ausente_method')} — resultado NAO salvo"
            )
        
        # Detalhes por bloco
        if topology_json.get('use_blocks') and topology_json.get('topology', {}).get('blocks'):
            blocks = topology_json['topology']['blocks']
            
            print(f"\n📦 BLOCOS DETECTADOS: {len(blocks)}")
            print("-" * 80)
            
            for block_data in blocks:
                block_id = block_data.get('block_id', '?')
                questions = block_data.get('questions', [])
                
                print(f"\n🔹 BLOCO {block_id} - {len(questions)} questões")
                print("   " + "-" * 75)
                
                # Agrupar questões em linhas de 4 para não ficar muito longo
                for i in range(0, len(questions), 4):
                    line_questions = questions[i:i+4]
                    line_parts = []
                    
                    for q_data in line_questions:
                        q_num = q_data.get('q')
                        student_answer = answers.get(q_num, "___")
                        correct_answer = gabarito.get(q_num, "?")
                        
                        # Determinar símbolo
                        if student_answer == "___":
                            symbol = "⭕"  # Em branco
                            color = ""
                        elif student_answer == "INVALID":
                            symbol = "⚠️"  # Inválida
                            color = ""
                        elif student_answer == correct_answer:
                            symbol = "✅"  # Correta
                            color = ""
                        else:
                            symbol = "❌"  # Errada
                            color = ""
                        
                        # Formatar questão
                        if student_answer == correct_answer:
                            line_parts.append(f"Q{q_num:02d}:{student_answer}{symbol}")
                        else:
                            line_parts.append(f"Q{q_num:02d}:{student_answer}≠{correct_answer}{symbol}")
                    
                    print(f"   {' | '.join(line_parts)}")
        
        else:
            # Sem blocos - mostrar todas as questões
            print(f"\n📝 TODAS AS QUESTÕES:")
            print("-" * 80)
            
            all_questions = sorted(answers.keys())
            for i in range(0, len(all_questions), 5):
                line_questions = all_questions[i:i+5]
                line_parts = []
                
                for q_num in line_questions:
                    student_answer = answers.get(q_num, "___")
                    correct_answer = gabarito.get(q_num, "?")
                    
                    if student_answer == "___":
                        symbol = "⭕"
                    elif student_answer == "INVALID":
                        symbol = "⚠️"
                    elif student_answer == correct_answer:
                        symbol = "✅"
                    else:
                        symbol = "❌"
                    
                    if student_answer == correct_answer:
                        line_parts.append(f"Q{q_num:02d}:{student_answer}{symbol}")
                    else:
                        line_parts.append(f"Q{q_num:02d}:{student_answer}≠{correct_answer}{symbol}")
                
                print(f"   {' | '.join(line_parts)}")
        
        print("\n" + "="*80)
        print("✨ FIM DO RESUMO")
        print("="*80 + "\n")
    
    def _save_debug_image(self, filename: str, img: np.ndarray):
        """Salva imagem de debug"""
        if not self.debug:
            return
        
        import os
        filepath = os.path.join(self.debug_dir, f"{self.debug_timestamp}_{filename}")
        cv2.imwrite(filepath, img)
        self.logger.debug(f"💾 Debug: {filepath}")
    
    # =========================================================================
    # PERSISTÊNCIA - SALVAMENTO NO BANCO
    # =========================================================================
    
    def _calcular_proficiencia_classificacao(self, correct_answers: int, total_questions: int,
                                             gabarito_obj) -> Tuple[float, str]:
        """
        Calcula proficiência e classificação baseado no gabarito
        
        Args:
            correct_answers: Número de acertos
            total_questions: Total de questões
            gabarito_obj: Objeto AnswerSheetGabarito
            
        Returns:
            Tuple: (proficiência, classificação)
        """
        try:
            from app.services.evaluation_calculator import EvaluationCalculator
            from app.services.cartao_resposta.course_name_resolver import (
                infer_course_name_from_grade,
                resolve_grade_name_for_proficiency,
            )

            grade_name = resolve_grade_name_for_proficiency(gabarito_obj=gabarito_obj)
            course_name = infer_course_name_from_grade(grade_name)
            
            # Inferir nome da disciplina (string) baseado no title
            title = gabarito_obj.title or ''
            subject_name = 'Outras'  # Padrão
            
            if 'matemática' in title.lower() or 'matematica' in title.lower():
                subject_name = 'Matemática'
            
            # Calcular proficiência usando os parâmetros corretos
            proficiency = EvaluationCalculator.calculate_proficiency(
                correct_answers=correct_answers,
                total_questions=total_questions,
                course_name=course_name,
                subject_name=subject_name
            )
            
            # Calcular classificação usando os parâmetros corretos
            classification = EvaluationCalculator.determine_classification(
                proficiency=proficiency,
                course_name=course_name,
                subject_name=subject_name
            )
            
            return proficiency, classification
            
        except Exception as e:
            self.logger.error(f"Erro ao calcular proficiência/classificação: {str(e)}", exc_info=True)
            return 0.0, "Não calculado"
    
    def _salvar_respostas_no_banco(self, test_id: str, student_id: str,
                                  respostas_detectadas: Dict[int, Optional[str]],
                                  gabarito: Dict[int, str]) -> List[Dict[str, Any]]:
        """
        Salva respostas detectadas no banco de dados (StudentAnswer)
        Necessário para que EvaluationResultService possa calcular o resultado
        """
        try:
            from app.models.testQuestion import TestQuestion
            from app.models.question import Question
            from app.models.studentAnswer import StudentAnswer
            
            # Buscar questões do teste
            test_questions = TestQuestion.query.filter_by(test_id=test_id).order_by(TestQuestion.order).all()
            
            if not test_questions:
                self.logger.warning(f"Nenhuma questão encontrada para test_id={test_id}")
                return []
            
            # Criar mapeamento: índice sequencial -> test_question
            questions_by_index = {}
            for idx, tq in enumerate(test_questions, start=1):
                questions_by_index[idx] = tq
            
            saved_answers = []
            from app.services.application_cycle_service import (
                bind_answer_cycle,
                find_answer,
                resolve_write_application_id,
            )
            application_id = resolve_write_application_id(str(test_id), str(student_id))
            
            for q_num, detected_answer in respostas_detectadas.items():
                if q_num not in questions_by_index:
                    continue
                
                test_question = questions_by_index[q_num]
                question_id = test_question.question_id
                correct_answer = gabarito.get(q_num, '')
                
                # Verificar se está correta
                is_correct = None
                if detected_answer and correct_answer:
                    is_correct = (detected_answer.upper() == correct_answer.upper())
                
                # Verificar se já existe resposta neste ciclo
                existing_answer = find_answer(student_id, test_id, question_id, application_id)
                
                if existing_answer:
                    # Atualizar resposta existente
                    bind_answer_cycle(existing_answer, application_id)
                    existing_answer.answer = detected_answer if detected_answer else ''
                    existing_answer.is_correct = is_correct
                    existing_answer.answered_at = datetime.utcnow()
                    student_answer = existing_answer
                else:
                    # Criar nova resposta
                    student_answer = StudentAnswer(
                        student_id=student_id,
                        test_id=test_id,
                        application_id=application_id,
                        question_id=question_id,
                        answer=detected_answer if detected_answer else '',
                        is_correct=is_correct
                    )
                    db.session.add(student_answer)
                
                saved_answers.append({
                    'question_number': q_num,
                    'question_id': question_id,
                    'detected_answer': detected_answer,
                    'correct_answer': correct_answer,
                    'is_correct': is_correct
                })
            
            # Commit
            db.session.commit()
            self.logger.info(f"✅ {len(saved_answers)} respostas salvas em StudentAnswer")
            
            return saved_answers
            
        except Exception as e:
            db.session.rollback()
            self.logger.error(f"Erro ao salvar respostas no banco: {str(e)}", exc_info=True)
            return []
    
    def _criar_sessao_minima_para_evaluation_result(self, test_id: str, student_id: str) -> Optional[str]:
        """
        Cria uma sessão mínima apenas para satisfazer a foreign key do EvaluationResult
        Não é uma sessão real de teste, apenas um registro técnico
        
        Args:
            test_id: ID da prova
            student_id: ID do aluno
            
        Returns:
            session_id: ID da sessão criada ou None se erro
        """
        try:
            from app.models.testSession import TestSession
            from app.services.application_cycle_service import (
                bind_row_cycle,
                resolve_write_application_id,
                session_query_for_cycle,
            )

            application_id = resolve_write_application_id(str(test_id), str(student_id))
            
            # Verificar se já existe uma sessão para esta correção física neste ciclo
            existing_session = session_query_for_cycle(student_id, test_id, application_id).filter(
                TestSession.status == 'corrigida',
                TestSession.user_agent == 'Physical Test Correction (NewGrid)',
            ).first()
            
            if existing_session:
                bind_row_cycle(existing_session, application_id)
                db.session.commit()
                self.logger.info(f"Sessão existente encontrada: {existing_session.id}")
                return existing_session.id
            
            # Criar nova sessão mínima para correção física
            session = TestSession(
                id=str(uuid.uuid4()),
                student_id=student_id,
                test_id=test_id,
                application_id=application_id,
                time_limit_minutes=None,
                ip_address=None,
                user_agent='Physical Test Correction (NewGrid)',
                status='corrigida',
                started_at=datetime.utcnow(),
                submitted_at=datetime.utcnow()
            )
            
            session_id = session.id
            db.session.add(session)
            db.session.commit()
            
            self.logger.info(f"✅ Sessão mínima criada: {session_id}")
            return session_id
            
        except Exception as e:
            db.session.rollback()
            self.logger.error(f"Erro ao criar sessão mínima: {str(e)}", exc_info=True)
            return None
    
    def _salvar_resultado_answer_sheet(self, gabarito_id: str, student_id: str,
                                      detected_answers: Dict[int, Optional[str]],
                                      correction: Dict[str, Any],
                                      grade: float, proficiency: float,
                                      classification: str,
                                      proficiency_by_subject: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Salva resultado em AnswerSheetResult (cartões resposta)"""
        try:
            from app.models.answerSheetResult import AnswerSheetResult
            
            # Verificar se já existe resultado
            from app.services.application_cycle_service import (
                find_answer_sheet_result,
                resolve_answer_sheet_application,
            )

            sheet_app = resolve_answer_sheet_application(
                gabarito_id, create_if_missing=True
            )
            existing_result = find_answer_sheet_result(
                gabarito_id, student_id, getattr(sheet_app, "id", None)
            )
            
            if existing_result:
                # Atualizar
                existing_result.detected_answers = detected_answers
                existing_result.correct_answers = correction.get('correct_answers', 0)
                existing_result.total_questions = correction.get('total_questions', 0)
                existing_result.incorrect_answers = correction.get('wrong_answers', 0)
                existing_result.unanswered_questions = correction.get('blank_answers', 0)
                existing_result.answered_questions = correction.get('total_questions', 0) - correction.get('blank_answers', 0)
                existing_result.score_percentage = correction.get('score', 0.0)
                existing_result.grade = grade
                existing_result.proficiency = proficiency
                existing_result.classification = classification
                existing_result.proficiency_by_subject = proficiency_by_subject
                existing_result.corrected_at = datetime.utcnow()
                existing_result.detection_method = correction.get('detection_method', 'new_grid')
                from app.services.answer_sheet_result_snapshot import (
                    fill_answer_sheet_result_snapshots,
                )
                fill_answer_sheet_result_snapshots(existing_result, only_if_empty=True)
                
                db.session.flush()
                payload = existing_result.to_dict()
                db.session.commit()
                self.logger.info(f"✅ AnswerSheetResult atualizado: {payload['id']}")
                try:
                    from app.report_analysis.answer_sheet_aggregate_service import (
                        invalidate_answer_sheet_report_cache_after_result,
                    )

                    invalidate_answer_sheet_report_cache_after_result(
                        gabarito_id, student_id, commit=True
                    )
                except Exception as inv_err:
                    self.logger.warning("Invalidate answer_sheet report cache: %s", inv_err)
                return payload
            else:
                # Criar novo
                result = AnswerSheetResult(
                    gabarito_id=gabarito_id,
                    application_id=getattr(sheet_app, "id", None),
                    student_id=student_id,
                    detected_answers=detected_answers,
                    correct_answers=correction.get('correct_answers', 0),
                    total_questions=correction.get('total_questions', 0),
                    incorrect_answers=correction.get('wrong_answers', 0),
                    unanswered_questions=correction.get('blank_answers', 0),
                    answered_questions=correction.get('total_questions', 0) - correction.get('blank_answers', 0),
                    score_percentage=correction.get('score', 0.0),
                    grade=grade,
                    proficiency=proficiency,
                    classification=classification,
                    proficiency_by_subject=proficiency_by_subject,
                    detection_method=correction.get('detection_method', 'new_grid')
                )
                from app.services.answer_sheet_result_snapshot import (
                    fill_answer_sheet_result_snapshots,
                )
                fill_answer_sheet_result_snapshots(result, only_if_empty=False)
                
                db.session.add(result)
                db.session.flush()
                payload = result.to_dict()
                db.session.commit()
                self.logger.info(f"✅ AnswerSheetResult criado: {payload['id']}")
                try:
                    from app.report_analysis.answer_sheet_aggregate_service import (
                        invalidate_answer_sheet_report_cache_after_result,
                    )

                    invalidate_answer_sheet_report_cache_after_result(
                        gabarito_id, student_id, commit=True
                    )
                except Exception as inv_err:
                    self.logger.warning("Invalidate answer_sheet report cache: %s", inv_err)
                return payload
                
        except Exception as e:
            db.session.rollback()
            self.logger.error(f"Erro ao salvar resultado em answer_sheet_results: {str(e)}", exc_info=True)
            return None
    
    def _salvar_resultado_evaluation(self, test_id: str, student_id: str,
                                    detected_answers: Dict[int, Optional[str]],
                                    correction: Dict[str, Any],
                                    grade: float, proficiency: float,
                                    classification: str) -> Optional[Dict[str, Any]]:
        """
        Salva resultado em evaluation_results (provas físicas)
        Primeiro salva respostas em StudentAnswer, depois calcula EvaluationResult
        """
        try:
            # ✅ MODIFICADO: Buscar PRIMEIRO em AnswerSheetGabarito (fonte central)
            # Fallback: PhysicalTestForm (compatibilidade com provas antigas)
            from app.models.answerSheetGabarito import AnswerSheetGabarito
            
            # 1. Buscar AnswerSheetGabarito (fonte central)
            gabarito_obj = AnswerSheetGabarito.query.filter_by(test_id=test_id).first()
            
            if gabarito_obj and gabarito_obj.correct_answers:
                correct_answers = gabarito_obj.correct_answers
                self.logger.info(f"✅ Dados de correção obtidos de AnswerSheetGabarito (fonte central)")
            else:
                # Fallback: buscar em PhysicalTestForm (compatibilidade com provas antigas)
                from app.models.physicalTestForm import PhysicalTestForm
                physical_form = PhysicalTestForm.query.filter_by(test_id=test_id).first()
                
                if physical_form and physical_form.correct_answers:
                    correct_answers = physical_form.correct_answers
                    self.logger.info(f"✅ Dados de correção obtidos de PhysicalTestForm (fallback)")
                else:
                    self.logger.error(f"Gabarito não encontrado para test_id={test_id}")
                    return None
            
            # Converter correct_answers para dict
            if isinstance(correct_answers, str):
                correct_answers = json.loads(correct_answers)
            
            gabarito = {}
            for key, value in correct_answers.items():
                try:
                    q_num = int(key)
                    gabarito[q_num] = str(value).upper() if value else None
                except (ValueError, TypeError):
                    continue
            
            # 2. Salvar respostas do aluno em StudentAnswer
            saved_answers = self._salvar_respostas_no_banco(
                test_id=test_id,
                student_id=student_id,
                respostas_detectadas=detected_answers,
                gabarito=gabarito
            )
            
            if not saved_answers:
                self.logger.warning(f"Nenhuma resposta salva para test_id={test_id}, student_id={student_id}")
            
            # 3. Criar sessão mínima para EvaluationResult
            session_id = self._criar_sessao_minima_para_evaluation_result(
                test_id=test_id,
                student_id=student_id
            )
            
            if not session_id:
                self.logger.warning("Não foi possível criar sessão mínima, continuando sem EvaluationResult")
                return {
                    'id': None,
                    'test_id': test_id,
                    'student_id': student_id,
                    'saved_answers': saved_answers
                }
            
            # 4. Calcular e salvar EvaluationResult usando EvaluationResultService
            from app.services.evaluation_result_service import EvaluationResultService
            
            evaluation_result = EvaluationResultService.calculate_and_save_result(
                test_id=test_id,
                student_id=student_id,
                session_id=session_id
            )
            
            if evaluation_result:
                self.logger.info(f"✅ EvaluationResult criado/atualizado: {evaluation_result.get('id')}")
                
                # Marcar formulário físico como corrigido
                self._marcar_formulario_como_corrigido(test_id, student_id)
                
                return {
                    'id': evaluation_result.get('id'),
                    'test_id': test_id,
                    'student_id': student_id,
                    'session_id': session_id,
                    'correct_answers': evaluation_result.get('correct_answers', correction.get('correct_answers', 0)),
                    'total_questions': evaluation_result.get('total_questions', correction.get('total_questions', 0)),
                    'score_percentage': evaluation_result.get('score_percentage', correction.get('score', 0.0)),
                    'grade': evaluation_result.get('grade', grade),
                    'proficiency': evaluation_result.get('proficiency', proficiency),
                    'classification': evaluation_result.get('classification', classification),
                    'saved_answers': saved_answers
                }
            else:
                self.logger.warning("EvaluationResultService não retornou resultado")
                
                # Mesmo sem EvaluationResult, marcar formulário como corrigido
                self._marcar_formulario_como_corrigido(test_id, student_id)
                
                return {
                    'id': None,
                    'test_id': test_id,
                    'student_id': student_id,
                    'saved_answers': saved_answers
                }
                
        except Exception as e:
            db.session.rollback()
            self.logger.error(f"Erro ao salvar resultado em evaluation_results: {str(e)}", exc_info=True)
            return None
    
    def _marcar_formulario_como_corrigido(self, test_id: str, student_id: str) -> bool:
        """
        Marca o PhysicalTestForm como corrigido após processar a correção
        
        Args:
            test_id: ID da prova física
            student_id: ID do aluno
            
        Returns:
            True se marcado com sucesso, False caso contrário
        """
        try:
            from app.models.physicalTestForm import PhysicalTestForm
            
            from app.services.application_cycle_service import (
                bind_row_cycle,
                resolve_write_application_id,
            )

            application_id = resolve_write_application_id(str(test_id), str(student_id))
            form_query = PhysicalTestForm.query.filter_by(
                test_id=test_id,
                student_id=student_id
            )
            if application_id and hasattr(PhysicalTestForm, "application_id"):
                form = form_query.filter(PhysicalTestForm.application_id == str(application_id)).first()
                if form is None:
                    form = form_query.filter(PhysicalTestForm.application_id.is_(None)).first()
                    bind_row_cycle(form, application_id)
            else:
                form = form_query.first()
            
            if not form:
                self.logger.warning(f"Formulário físico não encontrado para test_id={test_id}, student_id={student_id}")
                return False
            
            # Marcar como enviado (se ainda não foi marcado)
            if not form.answer_sheet_sent_at:
                form.answer_sheet_sent_at = datetime.utcnow()
            
            # Marcar como corrigido
            form.is_corrected = True
            form.corrected_at = datetime.utcnow()
            form.status = 'corrigido'
            
            db.session.commit()
            
            self.logger.info(f"✅ Formulário físico marcado como corrigido: {form.id}")
            return True
            
        except Exception as e:
            db.session.rollback()
            self.logger.error(f"Erro ao marcar formulário como corrigido: {str(e)}", exc_info=True)
            return False
    
    def salvar_resultado(self, correction: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Salva resultado detectando automaticamente o tipo:
        - Se tem gabarito_id → salva em AnswerSheetResult (cartões resposta)
        - Se tem test_id → salva em EvaluationResult (provas físicas)
        
        Args:
            correction: Dicionário com resultado da correção
            
        Returns:
            Dicionário com informações do registro salvo ou None se erro
        """
        try:
            from app.models.answerSheetGabarito import AnswerSheetGabarito
            
            gabarito_id = correction.get('gabarito_id')
            student_id = correction.get('student_id')
            test_id = correction.get('test_id')
            
            if not student_id:
                self.logger.error("student_id não encontrado no resultado da correção")
                return None
            
            # Preparar respostas detectadas (converter de student_answers)
            detected_answers = {}
            if 'student_answers' in correction:
                for key, value in correction['student_answers'].items():
                    try:
                        q_num = int(key)
                        detected_answers[q_num] = value
                    except (ValueError, TypeError):
                        continue
            
            # Calcular grade (0-10) no modo complexo, alinhado às avaliações
            grade = 0.0
            
            # Calcular proficiência por disciplina e média geral (cartão resposta)
            proficiency = 0.0
            classification = "Não calculado"
            proficiency_by_subject = None
            gabarito_obj = None
            student_obj = None
            
            if gabarito_id:
                gabarito_obj = AnswerSheetGabarito.query.get(gabarito_id)
            elif test_id:
                gabarito_obj = AnswerSheetGabarito.query.filter_by(test_id=test_id).first()
            
            if gabarito_obj:
                blocks_config = getattr(gabarito_obj, 'blocks_config', None) or {}
                correct_answers_json = gabarito_obj.correct_answers
                if isinstance(correct_answers_json, str):
                    import json
                    correct_answers_json = json.loads(correct_answers_json)
                gabarito_dict = {}
                for k, v in (correct_answers_json or {}).items():
                    try:
                        gabarito_dict[int(k)] = str(v).upper() if v else ''
                    except (ValueError, TypeError):
                        pass
                from app.services.cartao_resposta.proficiency_by_subject import calcular_proficiencia_por_disciplina
                from app.services.cartao_resposta.course_name_resolver import resolve_grade_name_for_proficiency
                student_obj = None
                if student_id:
                    try:
                        from app.models.student import Student
                        student_obj = Student.query.get(student_id)
                    except Exception:
                        student_obj = None
                grade_name = resolve_grade_name_for_proficiency(
                    gabarito_obj=gabarito_obj,
                    student=student_obj,
                )
                proficiency_by_subject, proficiency, grade, classification, has_matematica = calcular_proficiencia_por_disciplina(
                    blocks_config=blocks_config,
                    validated_answers=detected_answers,
                    gabarito_dict=gabarito_dict,
                    grade_name=grade_name,
                    gabarito_obj=gabarito_obj,
                    student=student_obj,
                )
            
            # Decidir onde salvar
            if gabarito_id and not test_id:
                # Cartão resposta: salvar em AnswerSheetResult
                from app.services.cartao_resposta.answer_sheet_audience import (
                    warn_if_student_outside_audience,
                )
                warn_if_student_outside_audience(
                    gabarito_obj,
                    student_obj,
                    correction.get('detection_method') or 'omr',
                )
                self.logger.info(f"💾 Salvando resultado em AnswerSheetResult (gabarito_id={gabarito_id})")
                return self._salvar_resultado_answer_sheet(
                    gabarito_id=gabarito_id,
                    student_id=student_id,
                    detected_answers=detected_answers,
                    correction=correction,
                    grade=grade,
                    proficiency=proficiency,
                    classification=classification,
                    proficiency_by_subject=proficiency_by_subject
                )
            elif test_id:
                # Prova física: salvar em EvaluationResult (proficiency única, sem proficiency_by_subject)
                self.logger.info(f"💾 Salvando resultado em EvaluationResult (test_id={test_id})")
                return self._salvar_resultado_evaluation(
                    test_id=test_id,
                    student_id=student_id,
                    detected_answers=detected_answers,
                    correction=correction,
                    grade=grade,
                    proficiency=proficiency,
                    classification=classification
                )
            else:
                self.logger.error("Nem gabarito_id nem test_id encontrados no resultado da correção")
                return None
                
        except Exception as e:
            db.session.rollback()
            self.logger.error(f"Erro ao salvar resultado: {str(e)}", exc_info=True)
            return None


# =============================================================================
# EXEMPLO DE USO
# =============================================================================

if __name__ == "__main__":
    # Configurar logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # JSON de topologia (exemplo)
    topology_json = {
        "num_blocks": 4,
        "use_blocks": True,
        "total_questions": 48,
        "topology": {
            "blocks": [
                {
                    "block_id": 1,
                    "questions": [
                        {"q": 1, "alternatives": ["A", "B", "C", "D"]},
                        {"q": 2, "alternatives": ["A", "B", "C", "D"]},
                        {"q": 3, "alternatives": ["A", "B", "C"]},
                        {"q": 4, "alternatives": ["A", "B", "C", "D", "E"]},
                        # ... mais questões
                    ]
                },
                # ... mais blocos
            ]
        }
    }
    
    # Gabarito (exemplo)
    gabarito = {
        1: "A",
        2: "C",
        3: "B",
        4: "D",
        # ... mais respostas
    }
    
    # Criar instância (debug desativado por padrão)
    corrector = AnswerSheetCorrectionNewGrid(debug=False)
    
    # Corrigir cartão
    result = corrector.corrigir_cartao_resposta(
        image_path="test_images/cartao_001.jpg",
        topology_json=topology_json,
        gabarito=gabarito
    )
    
    # Exibir resultado
    if result["success"]:
        print(f"\n✅ CORREÇÃO FINALIZADA")
        print(f"Total de questões: {result['total_questions']}")
        print(f"Respostas corretas: {result['correct_answers']}")
        print(f"Respostas erradas: {result['wrong_answers']}")
        print(f"Em branco: {result['blank_answers']}")
        print(f"Inválidas: {result['invalid_answers']}")
        print(f"Nota: {result['score']:.2f}%")
    else:
        print(f"\n❌ ERRO: {result['error']}")
