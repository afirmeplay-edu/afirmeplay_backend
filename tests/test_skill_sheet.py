# -*- coding: utf-8 -*-
"""Planilha de habilidades: modelo, cabeçalho e leitura."""

import io

from openpyxl import load_workbook

from app.utils.skill_sheet import (
    build_skill_template,
    fold_text,
    read_skill_sheet,
    split_cell_list,
)


class _Upload:
    def __init__(self, data, filename="habilidades.xlsx"):
        self._data = data
        self.filename = filename

    def read(self, *args, **kwargs):
        return self._data.read(*args, **kwargs)

    def seek(self, *args, **kwargs):
        return self._data.seek(*args, **kwargs)


def test_fold_ignora_acento_e_caixa():
    assert fold_text("  Matemática ") == fold_text("matematica")
    assert fold_text("1º Ano") == fold_text("1o ano") or fold_text("1º Ano") == "1º ano"


def test_split_varias_matrizes():
    assert split_cell_list("SAEB, SAVEAL") == ["SAEB", "SAVEAL"]
    assert split_cell_list("SAEB; SAVEAL") == ["SAEB", "SAVEAL"]
    assert split_cell_list("") == []


def test_modelo_tem_abas_e_cabecalho():
    buffer = build_skill_template(
        [("Matemática", "s1")],
        [("1º Ano", "g1")],
        [("BNCC", "m1")],
    )
    wb = load_workbook(buffer)
    assert wb.sheetnames[:4] == ["habilidades", "disciplinas", "series", "matrizes"]
    headers = [cell.value for cell in wb["habilidades"][1]]
    assert headers == ["codigo", "descricao", "disciplina", "serie", "matriz"]
    assert wb["disciplinas"]["A2"].value == "Matemática"
    assert wb["series"]["A2"].value == "1º Ano"
    assert wb["matrizes"]["A2"].value == "BNCC"


def test_leitura_exige_coluna_matriz():
    buffer = build_skill_template([], [], [])
    wb = load_workbook(buffer)
    wb["habilidades"]["E1"] = "outra"
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    rows, err = read_skill_sheet(_Upload(out))
    assert rows is None
    assert "matriz" in err


def test_leitura_linha_sem_matriz():
    buffer = build_skill_template(
        [("Matemática", "s1")],
        [("1º Ano", "g1")],
        [("BNCC", "m1")],
    )
    wb = load_workbook(buffer)
    sheet = wb["habilidades"]
    sheet["A2"] = "EI01EO01"
    sheet["B2"] = "Perceber que suas ações têm efeitos."
    sheet["C2"] = "Matemática"
    sheet["D2"] = "1º Ano"
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    rows, err = read_skill_sheet(_Upload(out))
    assert err is None
    assert len(rows) == 1
    assert rows[0]["codigo"] == "EI01EO01"
    assert rows[0]["matriz"] == ""
    assert rows[0]["row"] == 2
