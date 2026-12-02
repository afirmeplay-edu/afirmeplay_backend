"""Comparação de avaliações: média geral entre avaliações, escopo do GERAL e professores."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.evaluation_calculator import EvaluationCalculator as EC
from app.services.evaluation_comparison_service import EvaluationComparisonService
from app.services.professores_turma import professores_por_turma
from app.utils.decimal_helpers import round_to_two_decimals
from app.utils.school_equal_weight_means import media_entre_avaliacoes


class TestMediaEntreAvaliacoes(unittest.TestCase):
    def test_mesmo_curso_nota_vem_da_proficiencia_media(self):
        out = media_entre_avaliacoes(
            [(200.0, "Anos Iniciais", True), (250.0, "Anos Iniciais", True)]
        )
        self.assertEqual(out["proficiencia"], 225.0)
        self.assertEqual(
            out["nota"],
            round_to_two_decimals(
                EC.calculate_grade(225.0, "Anos Iniciais", "GERAL", has_matematica=True)
            ),
        )
        self.assertEqual(
            out["classificacao"],
            EC.determine_classification(225.0, "Anos Iniciais", "GERAL", has_matematica=True),
        )
        self.assertEqual(out["total_avaliacoes"], 2)
        self.assertFalse(out["cursos_diferentes"])

    def test_nao_e_media_das_notas(self):
        # 30 fica abaixo da base: nota limitada a 0, então média das notas diverge.
        nota_1 = EC.calculate_grade(30.0, "Anos Iniciais", "GERAL", has_matematica=True)
        nota_2 = EC.calculate_grade(300.0, "Anos Iniciais", "GERAL", has_matematica=True)
        out = media_entre_avaliacoes(
            [(30.0, "Anos Iniciais", True), (300.0, "Anos Iniciais", True)]
        )
        self.assertEqual(
            out["nota"],
            round_to_two_decimals(
                EC.calculate_grade(165.0, "Anos Iniciais", "GERAL", has_matematica=True)
            ),
        )
        self.assertNotEqual(out["nota"], round_to_two_decimals((nota_1 + nota_2) / 2))

    def test_cursos_diferentes_sem_nota(self):
        out = media_entre_avaliacoes(
            [(200.0, "Anos Iniciais", True), (300.0, "Anos Finais", True)]
        )
        self.assertEqual(out["proficiencia"], 250.0)
        self.assertIsNone(out["nota"])
        self.assertIsNone(out["classificacao"])
        self.assertTrue(out["cursos_diferentes"])

    def test_sem_pontos(self):
        self.assertIsNone(media_entre_avaliacoes([]))


class TestMediaGeralComparacao(unittest.TestCase):
    def test_usa_cada_avaliacao_uma_vez(self):
        comparisons = [
            {"general_comparison": {"average_proficiency": {"evaluation_1": 200.0, "evaluation_2": 250.0}}},
            {"general_comparison": {"average_proficiency": {"evaluation_1": 250.0, "evaluation_2": 300.0}}},
        ]
        contextos = [("Anos Iniciais", True)] * 3
        out = EvaluationComparisonService._media_geral(comparisons, contextos)
        self.assertEqual(out["proficiencia"], 250.0)
        self.assertEqual(out["total_avaliacoes"], 3)

    def test_ignora_comparacao_com_erro(self):
        out = EvaluationComparisonService._media_geral([{"general_comparison": {}}], [("Anos Iniciais", True)] * 2)
        self.assertIsNone(out)


class TestEscopoGeralResultadoEscopo(unittest.TestCase):
    def _payload(self, nota, prof):
        return SimpleNamespace(
            indicadores=SimpleNamespace(nota=nota, proficiencia_media=prof)
        )

    def test_passa_turmas_e_filtro_do_recorte(self):
        test_1 = MagicMock(id="t1", course=None)
        test_2 = MagicMock(id="t2", course=None)
        with patch(
            "app.utils.school_equal_weight_means.hierarchical_mean_grade_and_proficiency",
            side_effect=[(5.0, 200.0), (6.0, 220.0)],
        ), patch(
            "app.services.resultado_escopo.indicadores_do_escopo",
            side_effect=[self._payload(5.5, 210.0), self._payload(6.5, 230.0)],
        ) as mock_escopo:
            out = EvaluationComparisonService._get_general_comparison(
                [MagicMock(classification="Básico")],
                [MagicMock(classification="Básico")],
                test_1,
                test_2,
                aggregation_level="turma",
                escopos=(
                    EvaluationComparisonService._escopo_resultado(["c1"], "m1"),
                    EvaluationComparisonService._escopo_resultado(["c2"], "m1"),
                ),
                alunos_filtro="adap",
            )

        primeiro = mock_escopo.call_args_list[0]
        self.assertEqual(primeiro.kwargs["escopo"]["class_ids"], ["c1"])
        self.assertEqual(primeiro.kwargs["escopo"]["municipio_id"], "m1")
        self.assertEqual(primeiro.kwargs["escopo"]["nivel"], "turma")
        self.assertEqual(primeiro.kwargs["alunos"], "adap")
        self.assertEqual(mock_escopo.call_args_list[1].kwargs["escopo"]["class_ids"], ["c2"])
        self.assertEqual(out["average_proficiency"]["evaluation_1"], 210.0)
        self.assertEqual(out["average_proficiency"]["evaluation_2"], 230.0)

    def test_ponto_mesclado_mantem_valor_local(self):
        test_1 = MagicMock(id="t1", course=None)
        test_2 = MagicMock(id="t2", course=None)
        with patch(
            "app.utils.school_equal_weight_means.hierarchical_mean_grade_and_proficiency",
            side_effect=[(5.0, 200.0), (6.0, 220.0)],
        ), patch(
            "app.services.resultado_escopo.indicadores_do_escopo",
            return_value=self._payload(9.0, 300.0),
        ) as mock_escopo:
            out = EvaluationComparisonService._get_general_comparison(
                [MagicMock(classification="Básico")],
                [MagicMock(classification="Básico")],
                test_1,
                test_2,
                escopos=(None, EvaluationComparisonService._escopo_resultado(None, "m1")),
            )

        self.assertEqual(mock_escopo.call_count, 1)
        self.assertIsNone(mock_escopo.call_args.kwargs["escopo"]["class_ids"])
        self.assertEqual(out["average_proficiency"]["evaluation_1"], 200.0)
        self.assertEqual(out["average_proficiency"]["evaluation_2"], 300.0)


class TestProfessoresTurma(unittest.TestCase):
    def test_anexa_professores_por_turma(self):
        classes = [{"id": "c1", "name": "A"}, {"id": "c2", "name": "B"}]
        with patch(
            "app.services.professores_turma.professores_por_turma",
            return_value={"c1": [{"id": "p1", "name": "Ana"}]},
        ):
            EvaluationComparisonService._anexar_professores(classes)
        self.assertEqual(classes[0]["professores"], [{"id": "p1", "name": "Ana"}])
        self.assertEqual(classes[1]["professores"], [])

    def test_ids_invalidos_nao_consultam(self):
        self.assertEqual(professores_por_turma(["nao-e-uuid", None]), {})


if __name__ == "__main__":
    unittest.main()
