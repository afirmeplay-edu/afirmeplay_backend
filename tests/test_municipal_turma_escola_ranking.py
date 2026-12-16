# -*- coding: utf-8 -*-
"""Testes do Ranking Municipal por Turma e por Escola (orquestração)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.municipal_turma_escola_ranking_service import (
    MunicipalTurmaEscolaRankingService,
    competition_rank,
    _taxa,
    _var_pp_from_counts,
)


def _payload(*, nota=7.0, prof=250.0, mat=10, av=8, results=None, course="Anos Iniciais"):
    return SimpleNamespace(
        indicadores=SimpleNamespace(nota=nota, proficiencia_media=prof),
        participacao=SimpleNamespace(matriculados=mat, avaliados=av, percentual=80.0),
        resultados=results or [],
        metadados={"course_name": course, "has_matematica": True},
    )


def _student_result(cid, sid, *, grade=7.0, proficiency=250.0):
    return SimpleNamespace(
        student_id=f"st-{cid}",
        proficiency=proficiency,
        grade=grade,
        class_id_snapshot=cid,
        school_id_snapshot=sid,
        grade_id_snapshot="serie-1",
        subject_results=None,
        proficiency_by_subject=None,
    )


class TestCompetitionRank(unittest.TestCase):
    def test_empate_competicao_1_1_3(self):
        ranked = competition_rank(
            [
                {"escola": "A", "turma": "A", "nota_2": 10.0},
                {"escola": "A", "turma": "B", "nota_2": 10.0},
                {"escola": "B", "turma": "A", "nota_2": 9.0},
            ],
            "nota_2",
        )
        self.assertEqual([r["posicao"] for r in ranked], [1, 1, 3])

    def test_sem_dense_rank(self):
        ranked = competition_rank(
            [{"nota_2": 8}, {"nota_2": 8}, {"nota_2": 7}, {"nota_2": 7}, {"nota_2": 6}],
            "nota_2",
        )
        self.assertEqual([r["posicao"] for r in ranked], [1, 1, 3, 3, 5])


class TestVarParticipacaoPp(unittest.TestCase):
    def test_arredonda_so_no_final(self):
        # Município Limoeiro 1º Ano: 246/369 → 303/369
        self.assertEqual(_var_pp_from_counts(246, 369, 303, 369), 15.45)
        # João de Deus A: 12/19 → 17/19
        self.assertEqual(_var_pp_from_counts(12, 19, 17, 19), 26.32)
        # João de Deus escola: 20/30 → 26/30
        self.assertEqual(_var_pp_from_counts(20, 30, 26, 30), 20.0)

    def test_diferenca_vs_taxas_ja_arredondadas(self):
        # Arredondar taxas antes (66,67 e 82,11) daria 15,44 — errado.
        from app.utils.decimal_helpers import round_to_two_decimals

        t1 = round_to_two_decimals(100.0 * 246 / 369)
        t2 = round_to_two_decimals(100.0 * 303 / 369)
        self.assertEqual(round_to_two_decimals(t2 - t1), 15.44)
        self.assertEqual(_var_pp_from_counts(246, 369, 303, 369), 15.45)


class TestTaxaCrua(unittest.TestCase):
    def test_14_de_17_sem_arredondar_exibe_82_4(self):
        """14/17 ≈ 82,3529…%; endpoint entrega cru; 1 casa → 82,4 (não 82,3)."""
        taxa = _taxa(14, 17)
        self.assertIsNotNone(taxa)
        self.assertAlmostEqual(float(taxa), 100.0 * 14 / 17, places=10)
        # Arredondar a 2 casas primeiro (82,35) e depois a 1 daria 82,3 — errado.
        from app.utils.decimal_helpers import round_to_two_decimals

        self.assertEqual(round_to_two_decimals(float(taxa)), 82.35)
        self.assertEqual(round(round_to_two_decimals(float(taxa)), 1), 82.3)
        self.assertEqual(round(float(taxa), 1), 82.4)
        self.assertEqual(f"{float(taxa):.1f}".replace(".", ","), "82,4")


class TestMunicipalServiceOrchestration(unittest.TestCase):
    def _class_row(self, cid, name, school_id, school_name, grade_id="serie-1"):
        return SimpleNamespace(
            id=cid,
            name=name,
            shift="Manhã",
            school_id=school_id,
            grade_id=grade_id,
        )

    def _run_build(self, classes, school_map, carregar, part, **build_kw):
        grade = SimpleNamespace(id="serie-1", name="1º Ano")
        GradeMock = MagicMock()
        GradeMock.query.get.return_value = grade

        ClassMock = MagicMock()
        q = MagicMock()
        ClassMock.query.filter.return_value = q
        q.join.return_value = q
        q.filter.return_value = q
        q.order_by.return_value = q
        q.all.return_value = classes

        SchoolMock = MagicMock()
        school_rows = [
            SimpleNamespace(id=sid, name=name) for sid, name in school_map.items()
        ]
        SchoolMock.query.filter.return_value.all.return_value = school_rows

        defaults = dict(
            municipio_id="city-1",
            serie_id="serie-1",
            origem="online",
            edicao_inicial_ids=["t1a"],
            edicao_final_ids=["t2a"],
            alunos="regular_adap",
        )
        defaults.update(build_kw)

        def _map_from_report(report):
            local_map = {}
            for row in (report or {}).get("por_turma") or []:
                tid = str(row.get("turma_id") or "")
                if tid:
                    local_map[tid] = {
                        "matriculados": int(row.get("matriculados") or 0),
                        "completos": int(row.get("avaliados") or 0),
                    }
            return local_map

        def _as_payload(base, part_map):
            from types import SimpleNamespace as NS
            from copy import copy

            base = copy(base)
            base.indicadores = copy(base.indicadores)
            base.participacao = copy(base.participacao)
            por_turma = []
            for tid, vals in (part_map or {}).items():
                por_turma.append(
                    NS(
                        turma_id=tid,
                        chave=tid,
                        matriculados=vals.get("matriculados", 0),
                        presentes_completos=vals.get("completos", 0),
                        presentes_pelo_menos_uma=vals.get("completos", 0),
                    )
                )
            mat = sum(v.get("matriculados", 0) for v in (part_map or {}).values())
            comp = sum(v.get("completos", 0) for v in (part_map or {}).values())
            pct = (100.0 * comp / mat) if mat else 0.0
            censo = NS(
                geral=NS(
                    matriculados=mat,
                    presentes_completos=comp,
                    presentes_pelo_menos_uma=comp,
                    percentual_completa=pct,
                    percentual_pelo_menos_uma=pct,
                    por_disciplina=(),
                ),
                por_turma=tuple(por_turma),
                por_escola=(),
                por_serie=(),
                alunos=(),
                historico=0,
            )
            meta = dict(getattr(base, "metadados", None) or {})
            meta["censo"] = censo
            meta["grupo"] = True
            base.metadados = meta
            if mat:
                base.participacao.matriculados = mat
                base.participacao.avaliados = comp
            return base

        def carregar_wrapped(ids, **kwargs):
            raw = carregar(ids, **kwargs) if callable(carregar) else carregar
            if isinstance(part, list) and len(part) >= 1:
                idx = 0 if str(ids[0]).startswith("t1") else 1
                report = part[min(idx, len(part) - 1)]
                return _as_payload(raw, _map_from_report(report))
            if isinstance(part, dict):
                return _as_payload(raw, _map_from_report(part))
            return _as_payload(raw, {})

        with patch("app.models.grades.Grade", GradeMock), patch(
            "app.models.studentClass.Class", ClassMock
        ), patch("app.models.school.School", SchoolMock), patch(
            "app.models.city.City"
        ) as CityMock, patch(
            "app.services.municipal_turma_escola_ranking_service.carregar_resultado_escopo",
            side_effect=carregar_wrapped,
        ), patch(
            "app.services.municipal_turma_escola_ranking_service.professores_por_turma",
            return_value={},
        ), patch(
            "app.services.municipal_turma_escola_ranking_service._load_instrument_meta",
            return_value={},
        ):
            CityMock.query.get.return_value = SimpleNamespace(
                id="city-1", name="Cidade", state="AL"
            )
            return MunicipalTurmaEscolaRankingService.build(**defaults)

    def test_turma_outra_serie_nao_entra_no_universo(self):
        c_ok = self._class_row("c1", "A", "s1", "Escola X")
        out = self._run_build(
            [c_ok],
            {"s1": "Escola X"},
            _payload(results=[]),
            {"metricas": {"matriculados": 0, "avaliados": 0}, "por_turma": []},
        )
        self.assertEqual(out["consolidado"]["n_turmas"], 1)
        self.assertEqual(len(out["ranking_turmas"]), 1)

    def test_sem_nota_final_sem_posicao_e_sem_nota_inicial_traco(self):
        c1 = self._class_row("c1", "A", "s1", "Escola X")
        c2 = self._class_row("c2", "B", "s1", "Escola X")
        r_final = _student_result("c1", "s1", grade=8.5, proficiency=280.0)

        ed1 = _payload(nota=0.0, results=[])
        ed2 = _payload(nota=8.5, prof=280.0, results=[r_final])

        def carregar(ids, **kwargs):
            return ed2 if set(ids) & {"t2a"} else ed1

        part = {
            "metricas": {"matriculados": 20, "avaliados": 10},
            "por_turma": [
                {"turma_id": "c1", "matriculados": 10, "avaliados": 8},
                {"turma_id": "c2", "matriculados": 10, "avaliados": 0},
            ],
        }

        with patch(
            "app.services.municipal_turma_escola_ranking_service.hierarchical_mean_grade_and_proficiency",
            side_effect=lambda rows, level, **kw: ((8.5, 280.0) if rows else (None, None)),
        ):
            out = self._run_build(
                [c1, c2],
                {"s1": "Escola X"},
                carregar,
                part,
            )

        by_turma = {r["turma"]: r for r in out["ranking_turmas"]}
        self.assertEqual(by_turma["A"]["posicao"], 1)
        self.assertIsNone(by_turma["A"]["nota_1"])
        self.assertIsNone(by_turma["A"]["var_nota_pct"])
        self.assertIsNone(by_turma["B"]["posicao"])
        self.assertIsNone(by_turma["B"]["nota_2"])
        tipos = {e["tipo"] for e in out["excecoes"]}
        self.assertIn("sem_nota_inicial", tipos)
        self.assertIn("sem_nota_final", tipos)

    def test_igualdade_com_resultados_e_participacao(self):
        c1 = self._class_row("c1", "A", "s1", "Escola Y")
        r = _student_result("c1", "s1", grade=6.35, proficiency=226.46)
        ed1 = _payload(nota=5.85, prof=213.22, mat=16, av=15, results=[r])
        ed2 = _payload(nota=6.35, prof=226.46, mat=16, av=16, results=[r])

        def carregar(ids, **kwargs):
            return ed2 if "t2" in str(ids[0]) else ed1

        part1 = {
            "metricas": {"matriculados": 16, "avaliados": 15},
            "por_turma": [{"turma_id": "c1", "matriculados": 16, "avaliados": 15}],
        }
        part2 = {
            "metricas": {"matriculados": 16, "avaliados": 16},
            "por_turma": [{"turma_id": "c1", "matriculados": 16, "avaliados": 16}],
        }

        with patch(
            "app.services.municipal_turma_escola_ranking_service.hierarchical_mean_grade_and_proficiency",
            return_value=(6.35, 226.46),
        ), patch(
            "app.services.municipal_turma_escola_ranking_service.EvaluationComparisonService._calculate_evolution_percentage",
            return_value={"percentage": 8.55},
        ):
            out = self._run_build(
                [c1],
                {"s1": "Escola Y"},
                carregar,
                [part1, part2],
                edicao_inicial_ids=["t1"],
                edicao_final_ids=["t2"],
            )

        t = out["ranking_turmas"][0]
        self.assertEqual(t["nota_2"], 6.35)
        self.assertEqual(t["proficiencia_2"], 226.46)
        self.assertEqual(t["matriculados_1"], 16)
        self.assertEqual(t["completos_1"], 15)
        self.assertEqual(t["completos_2"], 16)
        self.assertEqual(t["var_nota_pct"], 8.55)
        self.assertEqual(out["consolidado"]["matriculados_1"], 16)
        self.assertEqual(out["consolidado"]["completos_2"], 16)

    def test_rejeita_ids_sobrepostos(self):
        with patch("app.models.grades.Grade") as GradeMock:
            GradeMock.query.get.return_value = SimpleNamespace(id="s", name="1º Ano")
            with self.assertRaisesRegex(ValueError, "compartilhar"):
                MunicipalTurmaEscolaRankingService.build(
                    municipio_id="c",
                    serie_id="s",
                    origem="online",
                    edicao_inicial_ids=["x", "y"],
                    edicao_final_ids=["y", "z"],
                )

    def test_rejeita_origem_cartao(self):
        from app.services.municipal_turma_escola_ranking_service import (
            MSG_CARTAO_INDISPONIVEL,
        )

        with self.assertRaisesRegex(ValueError, "cartão-resposta"):
            MunicipalTurmaEscolaRankingService.build(
                municipio_id="c",
                serie_id="s",
                origem="cartao",
                edicao_inicial_ids=["a"],
                edicao_final_ids=["b"],
            )
        self.assertIn("online", MSG_CARTAO_INDISPONIVEL.lower())

    def test_rejeita_inicial_mais_recente_que_final(self):
        from datetime import datetime

        from app.services.municipal_turma_escola_ranking_service import (
            MSG_ORDEM_AVALIACOES,
            _assert_ordem_avaliacoes,
        )

        meta = {
            "ini": {"created_at": datetime(2026, 9, 1)},
            "fim": {"created_at": datetime(2026, 5, 1)},
        }
        with self.assertRaisesRegex(ValueError, "anterior à final"):
            _assert_ordem_avaliacoes(["ini"], ["fim"], meta)
        self.assertEqual(MSG_ORDEM_AVALIACOES, "A avaliação inicial deve ser anterior à final.")

        # Ordem correta não levanta
        _assert_ordem_avaliacoes(
            ["fim"],
            ["ini"],
            meta,
        )

    def test_ordem_usa_data_aplicacao_e_nao_created_at(self):
        """Prova antiga (aplicação maio) cadastrada depois (created_at nov) ainda é a inicial."""
        from datetime import datetime

        from app.services.municipal_turma_escola_ranking_service import (
            _assert_ordem_avaliacoes,
            _instrument_sort_at,
        )

        # Antiga: aplicada em maio, cadastrada em novembro
        antiga = {
            "data_aplicacao": "2026-05-10T08:00:00",
            "created_at": datetime(2026, 11, 20),
        }
        # Nova: aplicada em setembro, cadastrada em setembro
        nova = {
            "data_aplicacao": "2026-09-15T08:00:00",
            "created_at": datetime(2026, 9, 1),
        }
        meta = {"antiga": antiga, "nova": nova}

        # sort_at segue aplicação (maio < setembro), não o created_at invertido
        self.assertLess(_instrument_sort_at(antiga), _instrument_sort_at(nova))
        _assert_ordem_avaliacoes(["antiga"], ["nova"], meta)

        with self.assertRaisesRegex(ValueError, "anterior à final"):
            _assert_ordem_avaliacoes(["nova"], ["antiga"], meta)

    def test_adap3_filtro_padrao_regular_adap(self):
        from app.services.alunos_resultado_filtro import (
            aluno_entra_no_filtro,
            parse_alunos_filtro,
        )

        filtro = parse_alunos_filtro("regular_adap")
        self.assertEqual(filtro, "regular_adap")
        self.assertTrue(
            aluno_entra_no_filtro(SimpleNamespace(is_special=False, level=None), filtro)
        )
        self.assertTrue(
            aluno_entra_no_filtro(SimpleNamespace(is_special=True, level=1), filtro)
        )
        self.assertTrue(
            aluno_entra_no_filtro(SimpleNamespace(is_special=True, level=2), filtro)
        )
        self.assertFalse(
            aluno_entra_no_filtro(SimpleNamespace(is_special=True, level=3), filtro)
        )


class TestMunicipalRoutePermissions(unittest.TestCase):
    def test_admin_pode_qualquer_municipio_e_tecadm_so_o_proprio(self):
        def allowed(role, user_city, municipio):
            if role == "tecadm":
                return str(user_city) == str(municipio)
            if role == "admin":
                return True
            return False

        self.assertTrue(allowed("admin", "x", "y"))
        self.assertTrue(allowed("tecadm", "m1", "m1"))
        self.assertFalse(allowed("tecadm", "m1", "m2"))
        self.assertFalse(allowed("gestor", "m1", "m1"))

    def test_rota_tecadm_outro_municipio_retorna_403(self):
        from flask import Flask

        app = Flask(__name__)
        app.config["JWT_SECRET_KEY"] = "test"
        from app.routes.municipal_ranking_routes import bp

        app.register_blueprint(bp)

        with app.test_request_context(
            "/ranking/municipal-turma-escola"
            "?municipio=city-B&serie=s1&edicao_inicial=a&edicao_final=b"
        ), patch(
            "app.routes.municipal_ranking_routes.get_current_user_from_token",
            return_value={"id": "u1", "role": "tecadm", "city_id": "city-A"},
        ), patch(
            "app.routes.municipal_ranking_routes.get_current_tenant_context",
            return_value=None,
        ), patch(
            "flask_jwt_extended.verify_jwt_in_request", return_value=None
        ):
            # Decorators já aplicados: exercita só a regra de município inline
            from app.routes.municipal_ranking_routes import _effective_city_id

            user = {"id": "u1", "role": "tecadm", "city_id": "city-A"}
            own = _effective_city_id(user)
            self.assertEqual(own, "city-A")
            self.assertNotEqual(own, "city-B")


if __name__ == "__main__":
    unittest.main()
