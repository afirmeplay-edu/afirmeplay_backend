# -*- coding: utf-8 -*-
"""AfirmePlay Ao Vivo: conversão de questões, pacote e recebimento de resultados.

Dados fictícios, SQLite em memória e MinIO simulado.
Execução: python -m pytest tests/test_ao_vivo.py
"""
import base64
import copy
import io
import json
import os
import uuid
import zipfile
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

os.environ.setdefault("JWT_SECRET_KEY", "segredo-ficticio-de-teste-com-32-bytes")

import jwt as pyjwt
import pytest
from flask import Flask
from flask_jwt_extended import JWTManager
from PIL import Image
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles

from app import db
from app.ao_vivo import bp, conversor, pacotes
from app.ao_vivo.conversor import QuestaoRecusada, converter_questao, html_para_texto, latex_para_texto
from app.ao_vivo.ddl import get_ao_vivo_tables_ddl
from app.ao_vivo.models import AoVivoPacote, AoVivoParticipante, AoVivoPartida, AoVivoResposta
from app.models.city import City
from app.models.educationStage import EducationStage
from app.models.grades import Grade
from app.models.manager import Manager
from app.models.question import Question
from app.models.school import School
from app.models.skill import Skill, skill_grade
from app.models.matriz import Matriz, skill_matriz
from app.models.student import Student
from app.models.studentClass import Class
from app.models.subject import Subject
from app.models.teacher import Teacher
from app.models.teacherClass import TeacherClass
from app.models.user import RoleEnum, User
from app.permissions import decorators as permissoes
from app.utils import tenant_middleware as tenant_mod
from app.utils.tenant_middleware import tenant_middleware


@compiles(PG_UUID, "sqlite")
def _uuid_sqlite(type_, compiler, **kw):
    return "VARCHAR(36)"


def ident(n):
    return str(uuid.UUID(int=n))


CIDADE, OUTRA_CIDADE, ESCOLA = ident(1), ident(2), ident(3)
TURMA, OUTRA_TURMA, TURMA_VAZIA = ident(10), ident(11), ident(12)
ANA, BIA, INATIVO, DE_FORA = ident(20), ident(21), ident(22), ident(23)
Q1, Q2, Q_CIENCIAS, Q_LER, Q_PRIVADA, Q_OUTRA_CIDADE = (ident(n) for n in range(30, 36))


def png(cor="red", tamanho=(40, 30), formato="PNG"):
    saida = io.BytesIO()
    Image.new("RGB", tamanho, cor).save(saida, formato)
    return saida.getvalue()


# ------------------------------------------------------------ conversão


def questao(**campos):
    base = dict(
        id=Q1, text="", formatted_text="<p>Leia o texto.</p><p>Quanto é 2 + 2?</p>", secondstatement=None, images=[],
        alternatives=[{"id": "option-0", "text": "3"}, {"id": "option-1", "text": "4"}], correct_answer="B",
        question_type="multipleChoice", formatted_solution="", difficulty_level="Básico",
        subject=SimpleNamespace(name="Matemática"), grade=SimpleNamespace(name="5º Ano"),
    )
    return SimpleNamespace(**{**base, **campos})


def converter(baixar=None, ano=None, **campos):
    def sem_imagem(*_):
        raise AssertionError("não deveria baixar imagem")

    return converter_questao(questao(**campos), "EF05MA01", ano, baixar or sem_imagem)


@pytest.mark.parametrize("latex, texto", [
    (r"x^{2}", "x²"), (r"x^2+1", "x²+1"), (r"\frac{1}{2}", "1/2"), (r"\frac{x+1}{2}", "(x+1)/2"),
    (r"\sqrt{16}", "√16"), (r"\sqrt[3]{8}", "∛8"), (r"\sqrt{x+1}", "√(x+1)"), (r"2 \times 3 \le \pi", "2 × 3 ≤ π"),
    (r"H_2O", "H₂O"), (r"30^{\circ}", "30°"), (r"2^{x+1}", "2^(x+1)"), (r"\frac{\sqrt{2}}{2}", "(√2)/2"),
])
def test_formula_vira_texto(latex, texto):
    assert latex_para_texto(latex) == texto


@pytest.mark.parametrize("latex", [r"\int_0^1 x", r"\begin{matrix}1&2\end{matrix}", r"\frac{1}", "{x", "x}", "x^"])
def test_formula_desconhecida_e_recusada(latex):
    with pytest.raises(QuestaoRecusada):
        latex_para_texto(latex)


@pytest.mark.parametrize("html, texto", [
    ("<p>Um&nbsp;<b>dois</b></p>\n<p>três<br>quatro</p>", "Um dois\ntrês\nquatro"),
    ("<p>Se a<c e 3 < 5, x &lt; 2</p>", "Se a<c e 3 < 5, x < 2"),
    ("m<sup>2</sup> e H<sub>2</sub>O e 1<sup>o</sup> lugar", "m² e H₂O e 1º lugar"),
    ("<table><tr><td>Ana</td><td>10</td></tr><tr><td>Bia</td><td>9</td></tr></table>", "Ana | 10\nBia | 9"),
    ("Custa R$ 5,00 e depois R$ 7,00", "Custa R$ 5,00 e depois R$ 7,00"),
    ("Calcule $\\frac{3}{4}$ de 8", "Calcule 3/4 de 8"),
    ("linha 1\nlinha 2", "linha 1\nlinha 2"),
    ("<style>p{}</style><p>visível</p><script>x()</script>", "visível"),
    ("&amp;lt;", "&lt;"),
])
def test_html_vira_texto(html, texto):
    assert html_para_texto(html)[0] == texto


def test_questao_simples():
    item, avisos = converter()
    assert (item["texto"], item["enunciado"]) == ("Leia o texto.", "Quanto é 2 + 2?")
    assert (item["alternativas"], item["gabarito"], item["ano"]) == (["3", "4"], "B", 5)
    assert item["disciplina"] == "Matemática" and avisos == []


def test_fonte_nao_vira_pergunta():
    item, _ = converter(formatted_text="<p>Texto.</p><p>Qual o tema?</p>", secondstatement="Disponível em: livro.")
    assert item["enunciado"] == "Qual o tema?" and item["texto"] == "Texto.\nDisponível em: livro."


@pytest.mark.parametrize("gabarito", ["b", "option-1", "4", "Gabarito: B"])
def test_gabarito_em_formatos_antigos(gabarito):
    assert converter(correct_answer=gabarito)[0]["gabarito"] == "B"


@pytest.mark.parametrize("campos, motivo", [
    ({"question_type": "essay"}, "múltipla escolha"),
    ({"subject": SimpleNamespace(name="Ciências")}, "Matemática e Língua"),
    ({"subject": None}, "Matemática e Língua"),
    ({"grade": SimpleNamespace(name="EJA 1º período")}, "1º ao 9º ano"),
    ({"grade": None}, "1º ao 9º ano"),
    ({"correct_answer": ""}, "gabarito"),
    ({"correct_answer": "C"}, "gabarito"),
    ({"alternatives": [{"text": "só uma"}]}, "2 a 5"),
    ({"alternatives": [{"text": "a"}, {"text": " "}]}, "vazia"),
    ({"formatted_text": "", "text": ""}, "sem enunciado"),
    ({"formatted_text": "<p>x</p><img src='https://exemplo.test/a.png'>"}, "não está guardada"),
    ({"formatted_text": "<p>$\\int x$</p>"}, "fórmula"),
    ({"formatted_text": "<p>" + "x" * 16001 + "</p>"}, "longo demais"),
    ({"formatted_text": "<iframe src='x'></iframe>"}, "não consegue mostrar"),
])
def test_questao_que_o_jogo_nao_mostra_e_recusada(campos, motivo):
    with pytest.raises(QuestaoRecusada, match=motivo):
        converter(**campos)


def test_serie_da_turma_so_quando_a_questao_nao_tem():
    assert converter(ano=7, grade=None)[0]["ano"] == 7
    assert converter(ano=7)[0]["ano"] == 5


def test_avisos_de_sublinhado_e_explicacao():
    item, avisos = converter(formatted_text="<p>A palavra <u>casa</u> é?</p>", formatted_solution="$\\int x$")
    assert item["explicacao"] == "" and len(avisos) == 2


def test_imagens_do_enunciado_alternativas_e_cadastro():
    ids = [ident(n) for n in (60, 61, 62, 63)]
    meta = [{"id": i, "type": "image/png", "minio_bucket": "question-images", "minio_object_name": i} for i in ids]
    baixadas = []

    def baixar(bucket, objeto):
        baixadas.append((bucket, objeto))
        return png(formato="GIF" if objeto == ids[1] else "PNG")

    item, _ = converter(
        baixar,
        formatted_text=f'<p>Veja:</p><img src="/questions/{Q1}/images/{ids[0]}">',
        images=meta,
        alternatives=[{"text": "", "image": {"id": ids[1]}}, {"text": "4"}],
        formatted_solution=f'<img src="/questions/{Q1}/images/{ids[2]}">',
    )
    # A 3 é só da solução; a 4 está no cadastro sem aparecer em lugar nenhum e vai para o enunciado.
    assert [o for _, o in baixadas] == [ids[0], ids[1], ids[3]]
    assert len(item["imagens"]) == 2 and item["alternativas"] == ["Figura A", "4"]
    assert item["imagensAlternativas"][0].startswith("data:image/png;base64,") and item["imagensAlternativas"][1] == ""


def test_imagem_ilegivel_embutida_e_grande():
    embutida = "data:image/png;base64," + base64.b64encode(png()).decode()
    assert len(converter(formatted_text=f'<p>a?</p><img src="{embutida}">')[0]["imagens"]) == 1
    with pytest.raises(QuestaoRecusada, match="não pôde ser lida"):
        converter(formatted_text='<p>a?</p><img src="data:image/png;base64,QUJD">')
    with patch.object(conversor, "LIMITE_IMAGEM", 10), pytest.raises(QuestaoRecusada, match="grande demais"):
        converter(formatted_text=f'<p>a?</p><img src="{embutida}">')


def test_ddl_recusa_schema_invalido():
    assert 'CREATE TABLE IF NOT EXISTS "city_x".ao_vivo_pacote' in get_ao_vivo_tables_ddl("city_x")
    for ruim in ("public", 'city_x"; DROP', ""):
        with pytest.raises(ValueError):
            get_ao_vivo_tables_ddl(ruim)


# ------------------------------------------------------------ rotas


@pytest.fixture
def app():
    from app.multitenant.tenant_aware_session import TenantAwareSession

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", TESTING=True, JWT_SECRET_KEY=permissoes.SECRET_KEY
    )
    db.init_app(app)
    JWTManager(app)
    app.before_request(tenant_middleware)
    app.register_blueprint(bp)
    modelos = [
        City, User, School, EducationStage, Grade, Subject, Matriz, Skill, Class, Teacher, TeacherClass, Manager,
        Student, Question, AoVivoPacote, AoVivoPartida, AoVivoParticipante, AoVivoResposta,
    ]
    with app.app_context():
        engine = db.engine.execution_options(schema_translate_map={"public": None, "tenant": None})
        with patch.object(TenantAwareSession, "get_bind", lambda self, *a, **k: engine):
            with engine.begin() as conn:
                db.metadata.create_all(conn, tables=[m.__table__ for m in modelos] + [skill_grade, skill_matriz])
            _semear()
            yield app
            db.session.remove()


def _semear():
    etapa, serie = uuid.UUID(int=40), uuid.UUID(int=41)
    habilidade = uuid.UUID(int=42)
    db.session.add_all([
        City(id=CIDADE, name="Cidade Teste", state="AL", slug="cidade-teste"),
        City(id=OUTRA_CIDADE, name="Outra", state="AL", slug="outra"),
        EducationStage(id=etapa, name="Anos Iniciais"),
        Subject(id="mat", name="Matemática"), Subject(id="cie", name="Ciências"),
        *[User(id=i, name=n, email=f"{i}@exemplo.test", role=r, city_id=CIDADE) for i, n, r in (
            ("prof", "Professor Teste", RoleEnum.PROFESSOR), ("prof2", "Outro Professor", RoleEnum.PROFESSOR),
            ("aluno", "Aluno Teste", RoleEnum.ALUNO), ("tec", "Técnico Teste", RoleEnum.TECADM),
            ("aplic", "Aplicador Teste", RoleEnum.APLICADOR),
        )],
    ])
    db.session.flush()
    db.session.add_all([
        Grade(id=serie, name="5º Ano", education_stage_id=etapa),
        School(id=ESCOLA, name="Escola Teste", city_id=CIDADE),
        Skill(id=habilidade, code="EF05MA01", description="Teste", subject_id="mat"),
        Teacher(id="t1", name="Professor Teste", user_id="prof"), Teacher(id="t2", name="Outro", user_id="prof2"),
    ])
    db.session.flush()
    db.session.add_all([Class(id=uuid.UUID(t), name=n, school_id=ESCOLA, grade_id=serie) for t, n in (
        (TURMA, "5º A"), (OUTRA_TURMA, "5º B"), (TURMA_VAZIA, "5º C"))])
    db.session.flush()
    db.session.add_all([
        TeacherClass(teacher_id="t1", class_id=uuid.UUID(TURMA)),
        TeacherClass(teacher_id="t1", class_id=uuid.UUID(TURMA_VAZIA)),
        *[Student(id=i, name=n, registration=i[-3:], class_id=uuid.UUID(t), school_id=ESCOLA, is_active=a)
          for i, n, t, a in ((BIA, "Bia Teste", TURMA, True), (ANA, "Ana Teste", TURMA, True),
                             (INATIVO, "Inativo Teste", TURMA, False), (DE_FORA, "De Fora", OUTRA_TURMA, True))],
    ])
    comum = dict(grade_level=serie, question_type="multipleChoice", correct_answer="B",
                 alternatives=[{"id": "option-0", "text": "um"}, {"id": "option-1", "text": "dois"}])
    db.session.add_all([
        Question(id=Q1, text="Pergunta 1?", subject_id="mat", skill=str(habilidade), **comum),
        Question(id=Q2, text="Pergunta 2?", subject_id="mat", **comum),
        Question(id=Q_CIENCIAS, text="Ciências?", subject_id="cie", **comum),
        Question(id=Q_LER, text="Ler?", subject_id="mat", origin="afirme_ler", **comum),
        Question(id=Q_PRIVADA, text="Minha?", subject_id="mat", scope_type="PRIVATE", created_by="prof", **comum),
        Question(id=Q_OUTRA_CIDADE, text="Outra?", subject_id="mat", scope_type="CITY",
                 owner_city_id=OUTRA_CIDADE, **comum),
    ])
    db.session.commit()


def zip_do_programa(*nomes):
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w") as z:
        for n in nomes or ("AfirmePlay-AoVivo/AfirmePlayAoVivo.exe", "AfirmePlay-AoVivo/LEIA-ME.txt"):
            z.writestr(n, b"programa ficticio")
    return saida.getvalue()


class RespostaMinio(io.BytesIO):
    def release_conn(self):
        pass


@pytest.fixture
def cliente(app):
    minio = SimpleNamespace(client=SimpleNamespace(get_object=lambda b, o: RespostaMinio(zip_do_programa())))
    with patch.object(pacotes, "MinIOService", side_effect=lambda: minio) as servico:
        servico.BUCKETS = {"AO_VIVO": "ao-vivo"}
        servico.falso = minio
        yield SimpleNamespace(http=app.test_client(), minio=minio)


def pedir(cliente, usuario="prof", papel="professor", rota="pacotes", tenant_id=CIDADE, cabecalhos=None,
          base_url=None, **corpo):
    token = pyjwt.encode(
        {"sub": usuario, "role": papel, "tenant_id": tenant_id, "type": "access", "jti": "x", "fresh": False, "iat": 0,
         "exp": 4102444800},
        permissoes.SECRET_KEY, algorithm="HS256",
    )
    extra = {"base_url": base_url} if base_url else {}
    return cliente.http.post(
        f"/ao-vivo/{rota}", json={"class_id": TURMA, "question_ids": [Q1, Q2], **corpo},
        headers={"Authorization": f"Bearer {token}", **(cabecalhos or {})}, **extra,
    )


def baixar_dados(cliente, cabecalhos=None, base_url=None, **corpo):
    r = pedir(cliente, somente_dados=True, cabecalhos=cabecalhos, base_url=base_url, **corpo)
    assert r.status_code == 200, r.get_json()
    return json.loads(r.data)


def recusar_endereco(cliente, **pedido):
    r = pedir(cliente, somente_dados=True, **pedido)
    assert r.status_code == 503
    assert r.get_json()["erro"] == "O envio de resultados não está configurado. Avise o suporte."
    assert AoVivoPacote.query.count() == 0


def test_desenvolvimento_local_mantem_http_direto(cliente, monkeypatch):
    monkeypatch.setenv("PUBLIC_API_BASE_URL", "https://api.exemplo.test/")
    pacote = baixar_dados(cliente)
    assert pacote["envio"]["url"] == "http://localhost/ao-vivo/resultados"
    assert set(pacote["envio"]) == {"url", "token"}
    assert baixar_dados(cliente, base_url="http://localhost:5002")["envio"]["url"] == (
        "http://localhost:5002/ao-vivo/resultados"
    )
    assert baixar_dados(cliente, cabecalhos={"Host": "cidade-teste.localhost"})["envio"]["url"] == (
        "http://cidade-teste.localhost/ao-vivo/resultados"
    )


def test_municipio_com_subdominio_em_producao(cliente, monkeypatch):
    monkeypatch.setattr(tenant_mod, "APP_ENV", "production")
    monkeypatch.setenv("PUBLIC_API_BASE_URL", "https://api.exemplo.test/")
    pacote = baixar_dados(cliente, cabecalhos={"Host": "cidade-teste.afirmeplay.com.br"})
    assert pacote["envio"]["url"] == "https://cidade-teste.afirmeplay.com.br/api/ao-vivo/resultados"
    assert set(pacote["envio"]) == {"url", "token"}


def test_municipios_diferentes_usam_o_proprio_host(cliente, monkeypatch):
    monkeypatch.setattr(tenant_mod, "APP_ENV", "homolog")
    escola, turma, aluno = ident(4), ident(13), ident(24)
    db.session.add_all([
        User(id="prof-outra", name="Professor Outra", email="prof-outra@exemplo.test",
             role=RoleEnum.PROFESSOR, city_id=OUTRA_CIDADE),
        School(id=escola, name="Escola Outra", city_id=OUTRA_CIDADE),
    ])
    db.session.flush()
    db.session.add_all([
        Teacher(id="t3", name="Professor Outra", user_id="prof-outra"),
        Class(id=uuid.UUID(turma), name="5º D", school_id=escola, grade_id=uuid.UUID(int=41)),
    ])
    db.session.flush()
    db.session.add_all([
        TeacherClass(teacher_id="t3", class_id=uuid.UUID(turma)),
        Student(id=aluno, name="Caio Teste", registration="024", class_id=uuid.UUID(turma),
                school_id=escola, is_active=True),
    ])
    db.session.commit()

    primeiro = baixar_dados(cliente, cabecalhos={"Host": "cidade-teste.afirmeplay.com"})
    segundo = pedir(
        cliente, usuario="prof-outra", tenant_id=OUTRA_CIDADE, somente_dados=True, class_id=turma,
        cabecalhos={"Host": "outra.afirmeplay.com"},
    )
    assert segundo.status_code == 200, segundo.get_json()
    assert primeiro["envio"]["url"] == "https://cidade-teste.afirmeplay.com/api/ao-vivo/resultados"
    assert json.loads(segundo.data)["envio"]["url"] == "https://outra.afirmeplay.com/api/ao-vivo/resultados"


def test_host_invalido_nao_grava_pacote(cliente, monkeypatch):
    monkeypatch.setattr(tenant_mod, "APP_ENV", "homolog")
    recusar_endereco(cliente, cabecalhos={"Host": "evil.example"})
    recusar_endereco(cliente, cabecalhos={"Host": "afirmeplay.com"})
    monkeypatch.setattr(tenant_mod, "APP_ENV", "production")
    recusar_endereco(cliente, cabecalhos={"Host": "localhost"})
    recusar_endereco(cliente, cabecalhos={"Host": "cidade-teste.afirmeplay.com"})


def test_host_manipulado_e_cabecalhos_encaminhados(cliente, monkeypatch):
    monkeypatch.setattr(tenant_mod, "APP_ENV", "homolog")
    recusar_endereco(cliente, cabecalhos={"Host": "outra.afirmeplay.com"})
    recusar_endereco(cliente, cabecalhos={
        "Host": "localhost",
        "X-Forwarded-Host": "cidade-teste.afirmeplay.com",
        "X-Forwarded-Proto": "https",
    })
    pacote = baixar_dados(cliente, cabecalhos={
        "Host": "cidade-teste.afirmeplay.com",
        "X-Forwarded-Host": "evil.example",
        "X-Forwarded-Proto": "http",
    })
    assert pacote["envio"]["url"] == "https://cidade-teste.afirmeplay.com/api/ao-vivo/resultados"


def test_http_publico_nao_entra_no_pacote(cliente, monkeypatch):
    monkeypatch.setattr(tenant_mod, "APP_ENV", "homolog")
    pacote = baixar_dados(cliente, cabecalhos={"Host": "cidade-teste.afirmeplay.com"},
                          base_url="http://cidade-teste.afirmeplay.com")
    url = urlsplit(pacote["envio"]["url"])
    assert url.scheme == "https"
    assert url.path == "/api/ao-vivo/resultados"
    assert "http://" not in pacote["envio"]["url"]


def test_envio_posterior_usa_url_gerada(cliente, monkeypatch):
    monkeypatch.setattr(tenant_mod, "APP_ENV", "homolog")
    pacote = baixar_dados(cliente, cabecalhos={"Host": "cidade-teste.afirmeplay.com"})
    url = urlsplit(pacote["envio"]["url"])
    assert (url.scheme, url.netloc, url.path) == (
        "https", "cidade-teste.afirmeplay.com", "/api/ao-vivo/resultados",
    )
    # O Nginx público remove o prefixo /api antes de chegar ao Flask.
    r = cliente.http.post(
        url.path[len("/api"):], json=resultado(pacote),
        headers={"X-Ao-Vivo-Token": pacote["envio"]["token"]},
    )
    assert (r.status_code, r.get_json()["status"]) == (201, "recebida")


def test_zip_traz_programa_e_turma(cliente):
    r = pedir(cliente)
    assert r.status_code == 200 and r.mimetype == "application/zip" and r.headers["Cache-Control"] == "no-store"
    assert r.content_length == len(r.data)
    with zipfile.ZipFile(io.BytesIO(r.data)) as z:
        assert z.testzip() is None
        assert z.namelist()[-1] == "AfirmePlay-AoVivo/sala.afirme" and len(z.namelist()) == 3
        pacote = json.loads(z.read("AfirmePlay-AoVivo/sala.afirme"))
    assert [a["student_id"] for a in pacote["alunos"]] == [ANA, BIA]  # ordem alfabética, sem o inativo
    assert [q["id"] for q in pacote["questoes"]] == [Q1, Q2]
    assert [q["habilidade"] for q in pacote["questoes"]] == ["EF05MA01", "Sem código"]
    assert pacote["turma"] == {"id": TURMA, "nome": "5º A"} and pacote["escola"]["nome"] == "Escola Teste"
    guardado = db.session.get(AoVivoPacote, pacote["pacote_id"])
    assert guardado.gabarito == {Q1: "B", Q2: "B"} and set(guardado.alunos) == {ANA, BIA}
    assert pacote["envio"]["token"].split(".")[2] not in (guardado.token_hash, json.dumps(guardado.alunos))
    assert "exemplo.test" not in json.dumps(pacote)  # nenhum e-mail


@pytest.mark.parametrize("corpo, status", [
    ({"class_id": OUTRA_TURMA}, 404), ({"class_id": ident(999)}, 404), ({"class_id": "x"}, 400),
    ({"class_id": TURMA_VAZIA}, 422), ({"question_ids": []}, 400), ({"question_ids": "x"}, 400),
    ({"question_ids": [ident(n) for n in range(101)]}, 400), ({"validade_dias": 31}, 400),
    ({"validade_dias": True}, 400), ({"question_ids": [Q1, Q_CIENCIAS]}, 422), ({"question_ids": [Q_LER]}, 422),
    ({"question_ids": [Q_OUTRA_CIDADE]}, 422),
])
def test_pedidos_recusados_nao_gravam(cliente, corpo, status):
    assert pedir(cliente, **corpo).status_code == status
    assert AoVivoPacote.query.count() == 0


def test_permissoes(cliente):
    assert cliente.http.post("/ao-vivo/pacotes", json={}).status_code == 401
    assert pedir(cliente, "aluno", "aluno").status_code == 403
    assert pedir(cliente, "prof2").status_code == 404
    assert pedir(cliente, "aplic", "aplicador").status_code == 404
    assert pedir(cliente, "tec", "tecadm").status_code == 200


def test_questao_privada_so_para_quem_criou(cliente):
    assert baixar_dados(cliente, question_ids=[Q_PRIVADA])["questoes"][0]["id"] == Q_PRIVADA
    assert pedir(cliente, "tec", "tecadm", question_ids=[Q_PRIVADA]).status_code == 422


def test_conferir_lista_recusadas_sem_gravar(cliente):
    r = pedir(cliente, rota="pacotes/conferir", question_ids=[Q1, Q1, Q_CIENCIAS]).get_json()
    assert (r["alunos"], r["questoes"]) == (2, 1)
    assert [x["question_id"] for x in r["recusadas"]] == [Q_CIENCIAS]
    assert AoVivoPacote.query.count() == 0


def test_programa_ausente_ou_com_turma_dentro(cliente):
    from minio.error import S3Error

    def ausente(*_):
        raise S3Error("NoSuchKey", "x", "x", "x", "x", None)

    for falha in (ausente, lambda *_: RespostaMinio(zip_do_programa("a.exe", "sala.afirme")),
                  lambda *_: RespostaMinio(b"nao e zip")):
        cliente.minio.client.get_object = falha
        assert pedir(cliente).status_code == 503
    assert AoVivoPacote.query.count() == 0


# ------------------------------------------------------------ resultados


def resultado(pacote, corrigidas=2, situacao="finalizada", minuto=10, **extra):
    """Ana acerta tudo; Bia erra a primeira e não responde a segunda."""
    def linha(ordem, letra, pontos, bonus):
        return {"question_id": [Q1, Q2][ordem - 1], "ordem": ordem, "resposta": letra, "correta": letra == "B",
                "tempo_ms": None if letra is None else 1000, "pontos": pontos, "bonus": bonus}

    return {
        "formato": "afirmeplay-ao-vivo-resultado", "versao": 1, "partida_id": ident(500),
        "pacote_id": pacote["pacote_id"], "criada_em": "2026-12-28T12:00:00.000Z",
        "atualizado_em": f"2026-12-28T12:{minuto}:00.000Z", "situacao": situacao, "titulo": "Revisão", "jogo": "Quiz",
        "segundos": 30, "valor_estrela": 10, "questoes_previstas": 2, "questoes_corrigidas": corrigidas,
        "participantes": [
            {"student_id": BIA, "nome": "x", "respostas": [linha(1, "A", 0, 0), linha(2, None, 0, 0)][:corrigidas]},
            {"student_id": ANA, "nome": "x", "respostas": [linha(1, "B", 983, 30), linha(2, "B", 900, 0)][:corrigidas]},
        ],
        **extra,
    }


def enviar(cliente, pacote, corpo, token=None):
    return cliente.http.post(
        "/ao-vivo/resultados", json=corpo, headers={"X-Ao-Vivo-Token": token or pacote["envio"]["token"]}
    )


def test_resultado_gravado_por_aluno_e_repeticao_ignorada(cliente):
    pacote = baixar_dados(cliente)
    r = enviar(cliente, pacote, resultado(pacote))
    assert (r.status_code, r.get_json()["status"]) == (201, "recebida")
    partida = db.session.get(AoVivoPartida, ident(500))
    ana, bia = partida.participantes
    assert (ana.student_id, ana.nome, ana.posicao, ana.pontos, ana.acertos, ana.bonus, ana.estrelas) == (
        ANA, "Ana Teste", 1, 1913, 2, 30, 3)
    assert (bia.student_id, bia.posicao, bia.pontos, bia.acertos) == (BIA, 2, 0, 0)
    assert [x.resposta for x in bia.respostas] == ["A", None]

    r = enviar(cliente, pacote, resultado(pacote))
    assert (r.status_code, r.get_json()["status"]) == (200, "ja_recebida")
    assert (AoVivoPartida.query.count(), AoVivoParticipante.query.count(), AoVivoResposta.query.count()) == (1, 2, 4)


def test_partida_avanca_mas_nao_volta(cliente):
    pacote = baixar_dados(cliente)
    envios = [
        (resultado(pacote, 1, "em_andamento", 10), "recebida"),
        (resultado(pacote, 1, "em_andamento", 11), "atualizada"),
        (resultado(pacote, 1, "em_andamento", 10), "ja_recebida"),
        (resultado(pacote, 2, "finalizada", 12), "atualizada"),
        (resultado(pacote, 1, "interrompida", 13), "ja_recebida"),
        (resultado(pacote, 2, "finalizada", 14), "ja_recebida"),
    ]
    for corpo, esperado in envios:
        assert enviar(cliente, pacote, corpo).get_json()["status"] == esperado
    assert db.session.get(AoVivoPartida, ident(500)).situacao == "finalizada"
    assert (AoVivoParticipante.query.count(), AoVivoResposta.query.count()) == (2, 4)


def test_credencial(cliente):
    pacote = baixar_dados(cliente)
    cidade, pid, segredo = pacote["envio"]["token"].split(".")
    corpo = resultado(pacote)
    for ruim in ("x", "a.b.c", f"{cidade}.{pid}.errado", f"{ident(77)}.{pid}.{segredo}", f"{cidade}.{ident(7)}.{segredo}"):
        assert enviar(cliente, pacote, corpo, ruim).status_code == 401
    assert cliente.http.post("/ao-vivo/resultados", json=corpo).status_code == 401
    outro = baixar_dados(cliente)
    assert enviar(cliente, outro, corpo).status_code == 422  # resultado de outro pacote
    assert enviar(cliente, pacote, corpo).status_code == 201
    assert enviar(cliente, outro, {**corpo, "pacote_id": outro["pacote_id"]}).status_code == 409


def test_prazo_de_envio(cliente):
    pacote = baixar_dados(cliente)
    guardado = db.session.get(AoVivoPacote, pacote["pacote_id"])
    guardado.valido_ate = pacotes.agora() - timedelta(days=29)
    db.session.commit()
    assert enviar(cliente, pacote, resultado(pacote)).status_code == 201
    guardado = db.session.get(AoVivoPacote, pacote["pacote_id"])
    guardado.valido_ate = pacotes.agora() - timedelta(days=31)
    db.session.commit()
    assert enviar(cliente, pacote, resultado(pacote)).status_code == 410


def _mexer(caminho, valor):
    def aplicar(corpo):
        alvo = corpo
        for passo in caminho[:-1]:
            alvo = alvo[passo]
        alvo[caminho[-1]] = valor
    return aplicar


_R = ("participantes", 1, "respostas", 0)


@pytest.mark.parametrize("mudanca", [
    _mexer(("formato",), "x"), _mexer(("versao",), 2), _mexer(("partida_id",), "x"), _mexer(("situacao",), []),
    _mexer(("atualizado_em",), "ontem"), _mexer(("questoes_corrigidas",), 3), _mexer(("segundos",), "30"),
    _mexer(("participantes",), []), _mexer(("participantes", 0, "student_id"), DE_FORA),
    _mexer(("participantes", 0, "student_id"), ANA), _mexer(("participantes", 0, "respostas"), []),
    _mexer((*_R, "question_id"), Q_CIENCIAS), _mexer((*_R, "question_id"), Q2), _mexer((*_R, "pontos"), 5000),
    _mexer((*_R, "bonus"), 60), _mexer((*_R, "bonus"), 7), _mexer((*_R, "tempo_ms"), 30001),
    _mexer((*_R, "tempo_ms"), None), _mexer((*_R, "resposta"), "A"), _mexer((*_R, "resposta"), "BB"),
    _mexer(("participantes", 0, "respostas", 0, "correta"), True), _mexer((*_R, "ordem"), 2),
])
def test_resultado_adulterado_e_recusado(cliente, mudanca):
    pacote = baixar_dados(cliente)
    corpo = copy.deepcopy(resultado(pacote))
    mudanca(corpo)
    assert enviar(cliente, pacote, corpo).status_code == 422
    assert AoVivoPartida.query.count() == 0


def test_corpo_invalido_ou_grande(cliente):
    pacote = baixar_dados(cliente)
    assert enviar(cliente, pacote, [1]).status_code == 422
    r = enviar(cliente, pacote, {"titulo": "x" * (5 * 1024 * 1024)})
    assert r.status_code == 413 and "grande demais" in r.get_json()["erro"]


# ------------------------------------------------------------ consultas da tela


def ver(cliente, caminho, usuario="prof", papel="professor", **filtros):
    token = pyjwt.encode(
        {"sub": usuario, "role": papel, "tenant_id": CIDADE, "type": "access", "jti": "x", "fresh": False, "iat": 0,
         "exp": 4102444800},
        permissoes.SECRET_KEY, algorithm="HS256",
    )
    r = cliente.http.get(f"/ao-vivo/{caminho}", query_string=filtros, headers={"Authorization": f"Bearer {token}"})
    return r.status_code, r.get_json()


def test_turmas_seguem_a_permissao_do_pacote(cliente):
    _, turmas = ver(cliente, "turmas")
    assert [(t["nome"], t["alunos"], t["disponivel"], t["ano"]) for t in turmas] == [("5º A", 2, True, 5), ("5º C", 0, False, 5)]
    assert turmas[0]["escola"]["nome"] == "Escola Teste"
    assert ver(cliente, "turmas", "prof2") == (200, [])
    assert len(ver(cliente, "turmas", "tec", "tecadm")[1]) == 3
    for caminho in ("turmas", "questoes", "partidas", "partidas/x"):
        assert ver(cliente, caminho, "aluno", "aluno")[0] == 403
        assert cliente.http.get(f"/ao-vivo/{caminho}").status_code == 401


def test_questoes_so_as_que_o_jogo_aceita_e_no_escopo(cliente):
    # translate() e lower() com acento existem no Postgres, mas não no SQLite.
    banco = db.session.connection().connection.driver_connection
    banco.create_function("lower", 1, lambda s: s and s.lower())
    banco.create_function("translate", 3, lambda s, de, para: s and s.translate(str.maketrans(de, para)))
    db.session.add(Question(id=ident(300), text="Dissertativa?", subject_id="mat", grade_level=uuid.UUID(int=41),
                            question_type="open", correct_answer="x"))
    db.session.add(Question(id=ident(301), text="Área do TRIÂNGULO 50%?", subject_id="mat", grade_level=uuid.UUID(int=41),
                            question_type="multipleChoice", correct_answer="B", difficulty_level="Básico",
                            alternatives=[{"id": "option-0", "text": "só uma"}]))
    db.session.commit()
    _, r = ver(cliente, "questoes")
    por = {q["id"]: q for q in r["questoes"]}
    assert set(por) == {Q1, Q2, Q_PRIVADA, ident(301)} and r["total"] == 4
    assert por[Q1]["habilidade"] == "EF05MA01" and por[Q1]["previa"]["gabarito"] == "B" and por[Q1]["ano"] == 5
    assert por[ident(301)]["previa"] is None and "alternativas" in por[ident(301)]["motivo"]
    assert Q_PRIVADA not in {q["id"] for q in ver(cliente, "questoes", "prof2")[1]["questoes"]}

    def ids(**f):
        return {q["id"] for q in ver(cliente, "questoes", **f)[1]["questoes"]}

    assert ids(minhas=1) == {Q_PRIVADA}
    assert ids(busca="triangulo area") == ids(busca="50%") == ids(dificuldade="Básico") == {ident(301)}
    assert ids(busca="%") == {ident(301)} and ids(busca="_") == set()
    assert ids(ano=4) == ids(disciplina="Língua Portuguesa") == ids(pagina=2) == set()
    assert len(ids(ano=5, disciplina="Matemática", pagina="x")) == 4


def test_partidas_lista_e_detalhe(cliente):
    assert ver(cliente, "partidas")[1]["partidas"] == []
    pacote = baixar_dados(cliente)
    enviar(cliente, pacote, resultado(pacote))
    _, r = ver(cliente, "partidas", class_id=TURMA)
    (linha,) = r["partidas"]
    assert (linha["participantes"], linha["aproveitamento"], linha["turma"]["nome"], linha["situacao"]) == (2, 50, "5º A", "finalizada")
    assert linha["criada_em"] == "2026-12-28T12:00:00Z"
    assert ver(cliente, "partidas", class_id=OUTRA_TURMA)[1]["total"] == 0
    status, d = ver(cliente, f"partidas/{linha['id']}")
    assert status == 200 and d["ausentes"] == []
    assert [(p["nome"], p["posicao"], p["pontos"], p["acertos"]) for p in d["participantes"]] == [
        ("Ana Teste", 1, 1913, 2), ("Bia Teste", 2, 0, 0)]
    assert [(q["acertos"], q["erros"], q["brancos"], q["aproveitamento"]) for q in d["questoes"]] == [(1, 1, 0, 50), (1, 0, 1, 50)]
    assert d["questoes"][0]["resumo"] == "Pergunta 1?" and d["participantes"][1]["respostas"][1]["resposta"] is None
    # Quem não tem a turma não vê; o técnico do município vê.
    assert ver(cliente, "partidas", "prof2")[1]["total"] == 0 and ver(cliente, f"partidas/{linha['id']}", "prof2")[0] == 404
    assert ver(cliente, "partidas", "tec", "tecadm")[1]["total"] == 1
    assert ver(cliente, "partidas/nao-existe")[0] == 404


def test_detalhe_distingue_alunos_de_mesmo_nome(cliente):
    from app.ao_vivo.consultas import _nomes_distintos

    aluno = Student.query.filter(Student.registration.isnot(None)).first()
    outro = str(uuid.uuid4())
    nomes = _nomes_distintos({str(aluno.id): "Ana Lima", outro: "Ana Lima", "x": "Bia"})
    assert nomes == {str(aluno.id): f"Ana Lima (matrícula {aluno.registration})", outro: "Ana Lima", "x": "Bia"}
