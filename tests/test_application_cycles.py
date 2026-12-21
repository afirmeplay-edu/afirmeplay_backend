# -*- coding: utf-8 -*-
"""Regras de ciclo anual sem depender de migration aplicada."""
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.services.application_cycle_ddl import get_application_cycle_ddl
from app.services.application_cycle_service import (
    CycleResolutionError,
    parse_year,
    resolve_apply_year,
    suggested_year,
    year_from_iso,
)


class TestApplicationCycleRules(unittest.TestCase):
    def test_ano_sugerido_e_o_ano_corrente_da_aplicacao(self):
        self.assertEqual(suggested_year(datetime(2027, 1, 10)), 2027)
        self.assertEqual(suggested_year(datetime(2026, 12, 20)), 2026)

    def test_cadastro_em_dezembro_nao_define_ano_da_aplicacao(self):
        created_at = datetime(2026, 12, 15)
        applied_at = datetime(2027, 1, 8)
        self.assertNotEqual(created_at.year, suggested_year(applied_at))
        self.assertEqual(resolve_apply_year({}, now=applied_at), 2027)

    def test_administrador_pode_escolher_outro_ano(self):
        self.assertEqual(
            resolve_apply_year({"year": 2026}, now=datetime(2027, 1, 8)),
            2026,
        )
        self.assertEqual(resolve_apply_year({"ano": "2028"}), 2028)

    def test_ano_invalido(self):
        with self.assertRaises(CycleResolutionError):
            parse_year("vinte")

    def test_ano_vem_da_data_de_aplicacao_da_turma(self):
        self.assertEqual(year_from_iso("2026-03-10T08:00:00-03:00"), 2026)
        self.assertIsNone(year_from_iso(""))

    def test_gabarito_de_2026_nao_entra_no_filtro_de_2027(self):
        from app.services.application_cycle_service import gabarito_belongs_to_year

        self.assertTrue(gabarito_belongs_to_year((), (2026,), 2026, 2026))
        self.assertFalse(gabarito_belongs_to_year((), (2026,), 2026, 2027))
        self.assertFalse(gabarito_belongs_to_year((), (), 2026, 2027))
        self.assertTrue(gabarito_belongs_to_year((2027,), (2026,), 2026, 2027))
        self.assertFalse(gabarito_belongs_to_year((2027,), (2026,), 2026, 2026))

    def test_ddl_cria_ciclo_por_municipio(self):
        sql = get_application_cycle_ddl("city_abc")
        self.assertIn('CREATE TABLE IF NOT EXISTS "city_abc".test_applications', sql)
        self.assertIn("uq_test_application_test_year", sql)
        self.assertIn("answer_sheet_applications", sql)
        self.assertIn("uq_class_test_class_application", sql)
        self.assertIn("answer_sheet_applications", sql)
        self.assertIn("PRIMARY KEY (id)", sql)
        self.assertIn("application_id", sql)
        self.assertNotIn("public.test_applications", sql)

    def test_resolucao_ambigua_nao_escolhe_ciclo(self):
        from app.services import application_cycle_service as svc

        apps = [
            SimpleNamespace(id="app-2026", test_id="t1", year=2026, to_dict=lambda: {"id": "app-2026"}),
            SimpleNamespace(id="app-2027", test_id="t1", year=2027, to_dict=lambda: {"id": "app-2027"}),
        ]
        with patch.object(svc, "_tables_ready", return_value=True), patch.object(
            svc, "applications_for_tests", return_value=apps
        ), patch.object(svc, "_request_cycle_args", return_value=(None, None)):
            with self.assertRaises(CycleResolutionError) as ctx:
                svc.resolve_report_application_ids(["t1"])
            self.assertEqual(ctx.exception.status, 400)

    def test_um_unico_ciclo_pode_ser_resolvido_sem_ano(self):
        from app.services import application_cycle_service as svc

        apps = [SimpleNamespace(id="app-2026", test_id="t1", year=2026)]
        with patch.object(svc, "_tables_ready", return_value=True), patch.object(
            svc, "applications_for_tests", return_value=apps
        ), patch.object(svc, "_request_cycle_args", return_value=(None, None)):
            self.assertEqual(svc.resolve_report_application_ids(["t1"]), ["app-2026"])

    def test_ano_explicito_seleciona_somente_aquele_ciclo(self):
        from app.services import application_cycle_service as svc

        apps = [SimpleNamespace(id="app-2027", test_id="t1", year=2027)]
        with patch.object(svc, "_tables_ready", return_value=True), patch.object(
            svc, "applications_for_tests", return_value=apps
        ) as mocked:
            ids = svc.resolve_report_application_ids(["t1"], year=2027)
            mocked.assert_called_with(["t1"], year=2027)
            self.assertEqual(ids, ["app-2027"])


if __name__ == "__main__":
    unittest.main()
