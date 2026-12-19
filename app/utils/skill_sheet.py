# -*- coding: utf-8 -*-
"""Planilha modelo e leitura do lote de habilidades em Excel."""

import io
import re
import unicodedata

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

SHEET_SKILLS = "habilidades"
SHEET_SUBJECTS = "disciplinas"
SHEET_GRADES = "series"
SHEET_MATRIZES = "matrizes"

SKILL_HEADERS = ("codigo", "descricao", "disciplina", "serie", "matriz")

_HEADER_ALIASES = {
    "codigo": "codigo",
    "code": "codigo",
    "descricao": "descricao",
    "description": "descricao",
    "disciplina": "disciplina",
    "subject": "disciplina",
    "subject_id": "disciplina",
    "serie": "serie",
    "grade": "serie",
    "grade_id": "serie",
    "grade_ids": "serie",
    "matriz": "matriz",
    "matrizes": "matriz",
}

_SPLIT = re.compile(r"[,;]")


def fold_text(value):
    """Compara nomes ignorando maiúscula, espaço nas pontas e acento."""
    if value is None:
        return ""
    text = str(value).strip().lower()
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", text)


def split_cell_list(value):
    """Separa valores da célula por vírgula ou ponto e vírgula."""
    if value is None:
        return []
    text = str(value).strip()
    if not text:
        return []
    return [part.strip() for part in _SPLIT.split(text) if part.strip()]


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _header_key(value):
    folded = fold_text(value).replace(" ", "_")
    return _HEADER_ALIASES.get(folded)


def build_skill_template(subjects, grades, matrizes):
    """
    Monta o xlsx base.
    subjects, grades e matrizes: listas de (nome, id). A coluna nome alimenta a lista da planilha.
    """
    wb = Workbook()
    skills = wb.active
    skills.title = SHEET_SKILLS

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for col, header in enumerate(SKILL_HEADERS, start=1):
        cell = skills.cell(1, col, header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
        skills.column_dimensions[get_column_letter(col)].width = 28
    skills.column_dimensions["B"].width = 60
    skills.freeze_panes = "A2"
    skills.auto_filter.ref = "A1:E1"

    def _fill_lookup(title, rows, headers):
        sheet = wb.create_sheet(title)
        for col, header in enumerate(headers, start=1):
            cell = sheet.cell(1, col, header)
            cell.font = header_font
            cell.fill = header_fill
        for index, row in enumerate(rows, start=2):
            for col, value in enumerate(row, start=1):
                sheet.cell(index, col, value)
        sheet.column_dimensions["A"].width = 40
        sheet.column_dimensions["B"].width = 40
        return sheet

    _fill_lookup(SHEET_SUBJECTS, subjects, ("nome", "id"))
    _fill_lookup(SHEET_GRADES, grades, ("nome", "id"))
    _fill_lookup(SHEET_MATRIZES, matrizes, ("nome", "id"))

    max_row = 500
    if subjects:
        dv = DataValidation(
            type="list",
            formula1=f"={SHEET_SUBJECTS}!$A$2:$A${len(subjects) + 1}",
            allow_blank=True,
            errorStyle="warning",
        )
        dv.error = "Escolha uma disciplina da lista"
        dv.errorTitle = "Disciplina"
        skills.add_data_validation(dv)
        dv.add(f"C2:C{max_row}")
    if grades:
        dv = DataValidation(
            type="list",
            formula1=f"={SHEET_GRADES}!$A$2:$A${len(grades) + 1}",
            allow_blank=True,
            errorStyle="warning",
        )
        dv.error = "Escolha uma série da lista"
        dv.errorTitle = "Série"
        skills.add_data_validation(dv)
        dv.add(f"D2:D{max_row}")
    if matrizes:
        dv = DataValidation(
            type="list",
            formula1=f"={SHEET_MATRIZES}!$A$2:$A${len(matrizes) + 1}",
            allow_blank=True,
            errorStyle="warning",
        )
        dv.error = "Escolha uma matriz da lista"
        dv.errorTitle = "Matriz"
        skills.add_data_validation(dv)
        dv.add(f"E2:E{max_row}")

    note = wb.create_sheet("instrucoes")
    note["A1"] = "Preencha a aba habilidades. Não altere o cabeçalho."
    note["A2"] = "disciplina, serie e matriz: use somente os nomes das abas disciplinas, series e matrizes. Várias séries ou matrizes: separe por vírgula."
    note["A3"] = "matriz pode ficar vazia. A habilidade entra sem matriz."
    note["A4"] = "Se o código já existir na mesma disciplina, a matriz é acrescentada. Matriz já ligada gera aviso e a linha não é gravada de novo."
    note.column_dimensions["A"].width = 120

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def read_skill_sheet(file_storage):
    """
    Lê a aba habilidades de um xlsx.
    Retorna (linhas, erro). Cada linha é dict com row, codigo, descricao, disciplina, serie, matriz.
    """
    filename = (getattr(file_storage, "filename", None) or "").lower()
    if not filename.endswith(".xlsx"):
        return None, "Envie um arquivo .xlsx"

    try:
        raw = file_storage.read()
        workbook = load_workbook(io.BytesIO(raw), data_only=True)
    except Exception:
        return None, "Não foi possível ler a planilha"

    sheet = workbook[SHEET_SKILLS] if SHEET_SKILLS in workbook.sheetnames else workbook.active
    rows_iter = sheet.iter_rows(values_only=True)
    try:
        header_row = next(rows_iter)
    except StopIteration:
        return None, "Planilha vazia"

    columns = {}
    for index, header in enumerate(header_row or []):
        key = _header_key(header)
        if key and key not in columns:
            columns[key] = index

    missing = [name for name in ("codigo", "descricao", "matriz") if name not in columns]
    if missing:
        return None, "Cabeçalho sem as colunas: " + ", ".join(missing)

    parsed = []
    for excel_row, values in enumerate(rows_iter, start=2):
        values = values or ()
        item = {"row": excel_row}
        empty = True
        for key in SKILL_HEADERS:
            index = columns.get(key)
            raw = values[index] if index is not None and index < len(values) else None
            text = cell_text(raw)
            item[key] = text
            if text:
                empty = False
        if empty:
            continue
        parsed.append(item)

    if not parsed:
        return None, "Nenhuma habilidade preenchida na planilha"
    return parsed, None
