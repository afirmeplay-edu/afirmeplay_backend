from flask import Flask, send_from_directory, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_cors import CORS
from flask_compress import Compress
from flask_jwt_extended import JWTManager
from flask_migrate import Migrate
from markupsafe import Markup

from .config import Config
from dotenv import load_dotenv
import os
import logging
import traceback
import re

# Importar configuração de logging e alertas Telegram
from .utils.logging_config import setup_logging
from .utils.tenant_query_logging import register_tenant_query_logging
from .utils.resultados_perf import register_resultados_perf
from .utils.telegram_alert import send_telegram_alert

from app.multitenant.tenant_aware_session import TenantAwareSession

db = SQLAlchemy(session_options={"class_": TenantAwareSession})
jwt = JWTManager()
migrate = Migrate()

# Configuração da documentação OpenAPI
OPENAPI_SPEC_URL = '/swagger.yaml'  # Caminho onde o arquivo OpenAPI será servido

def create_app():
    # Carregar variáveis de ambiente do arquivo .env da pasta app/
    load_dotenv('app/.env')
    
    app = Flask(__name__)
    
    # Configurar logging estruturado
    setup_logging(app)
    
    # Configuração para não redirecionar requisições OPTIONS
    app.url_map.strict_slashes = False

    # Configuração do CORS
    CORS(app, resources={
        r"/*": {
            "origins": [os.getenv('FRONTEND_URL'), "http://localhost:8080", re.compile(r"^https?://[a-zA-Z0-9-]+\.localhost:8080$")],
            "methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            "allow_headers": [
                "Content-Type", 
                "Authorization",
                "X-City-ID",      # Header para admin especificar cidade por UUID
                "X-City-Slug",   # Header para admin especificar cidade por slug
                "X-Device-Id",   # API mobile offline-first
                "X-Painel",      # Sala online do Ao Vivo (professor)
                "X-Jogador",     # Sala online do Ao Vivo (aluno)
            ],
            "expose_headers": ["Authorization"],
            "supports_credentials": True
        }
    })

    # Configuração do JWT
    app.config['JWT_SECRET_KEY'] = os.getenv('JWT_SECRET_KEY')
    app.config['JWT_TOKEN_LOCATION'] = ['headers']
    app.config['JWT_HEADER_NAME'] = 'Authorization'
    app.config['JWT_HEADER_TYPE'] = 'Bearer'
    # Permite enviar JWT na query (?access_token=) para <img src> nas rotas que usam
    # jwt_required(locations=['headers', 'query_string']).
    app.config['JWT_QUERY_STRING_NAME'] = 'access_token'
    
    # Configuração do banco de dados
    app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    # Teto do pool por processo (ver Config.SQLALCHEMY_ENGINE_OPTIONS).
    # Sem isso o SQLAlchemy usa pool_size=5 e max_overflow=10 por processo,
    # e vários workers ainda competem pelo max_connections do Postgres.
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = getattr(Config, "SQLALCHEMY_ENGINE_OPTIONS", {})

    # Inicialização das extensões
    db.init_app(app)
    jwt.init_app(app)
    migrate.init_app(app, db)
    register_tenant_query_logging(app, db)
    # Antes do middleware de tenant: o tempo medido inclui a resolução do tenant.
    register_resultados_perf(app)

    # Compressão gzip/brotli em respostas JSON/HTML (redeem mobile, etc.)
    app.config.setdefault("COMPRESS_MIMETYPES", [
        "application/json",
        "text/html",
        "text/css",
        "text/javascript",
        "application/javascript",
    ])
    app.config.setdefault("COMPRESS_MIN_SIZE", 1024)
    Compress(app)

    # ========================================
    # POSTGRES TIMEOUTS (anti "idle in transaction")
    # ========================================
    def _register_pg_timeouts():
        """
        Aplica timeouts por conexão do pool (Postgres).

        Motivação:
        - evitar sessões "idle in transaction" segurando locks indefinidamente
        - evitar statements presos por tempo ilimitado (ex.: locks)
        - evitar sessões só "idle" (pool, cliente morto) ocupando max_connections
        """
        from sqlalchemy import event, text

        # Valores definidos em Config (hardcoded no projeto)
        idle_ms = int(getattr(Config, "PG_IDLE_IN_TX_SESSION_TIMEOUT_MS", 60_000))
        idle_session_ms = int(getattr(Config, "PG_IDLE_SESSION_TIMEOUT_MS", 600_000))
        stmt_ms = int(getattr(Config, "PG_STATEMENT_TIMEOUT_MS", 300_000))

        def _apply(dbapi_conn, _):
            """
            Handler do evento SQLAlchemy 'connect'.

            Observação: aqui recebemos a conexão DBAPI (psycopg2), não um objeto Connection
            do SQLAlchemy. Portanto, usamos cursor().execute(...).
            """
            cur = dbapi_conn.cursor()
            try:
                # SET por sessão (não-local), para valer para toda a vida da conexão no pool.
                cur.execute(f"SET idle_in_transaction_session_timeout = {idle_ms}")
                cur.execute(f"SET idle_session_timeout = {idle_session_ms}")
                cur.execute(f"SET statement_timeout = {stmt_ms}")
            finally:
                try:
                    cur.close()
                except Exception:
                    pass

        with app.app_context():
            # Flask-SQLAlchemy pode gerenciar múltiplos engines (binds).
            for eng in db.engines.values():
                try:
                    if getattr(eng.dialect, "name", "") != "postgresql":
                        continue
                except Exception:
                    continue
                event.listen(eng, "connect", _apply)

        app.logger.info(
            "Postgres timeouts ativos: idle_in_transaction_session_timeout=%sms, idle_session_timeout=%sms, statement_timeout=%sms",
            idle_ms,
            idle_session_ms,
            stmt_ms,
        )

    try:
        _register_pg_timeouts()
    except Exception as e:
        app.logger.warning("Falha ao registrar timeouts do Postgres: %s", e)

    # ========================================
    # MIDDLEWARE MULTI-TENANT
    # ========================================
    # Resolução automática de schema PostgreSQL por request
    # baseado em: JWT token, headers X-City-ID/Slug, e subdomínio
    
    from .utils.tenant_middleware import tenant_middleware
    from app.multitenant.physical_schema_binding import clear_physical_schema_override
    
    @app.before_request
    def handle_tenant_resolution():
        """Middleware de resolução de contexto de tenant (cidade/município)"""
        # A sala online autentica pela credencial da própria sala e não usa o banco.
        if request.blueprint == "ao_vivo_sala":
            return None
        return tenant_middleware()
    
    @app.teardown_appcontext
    def reset_search_path(exception=None):
        """
        Commit/rollback da sessão ORM, limpa override de schema físico e remove a sessão.
        Fecha também `g.public_session` e `g.tenant_session` (sessões explícitas multi-tenant).
        """
        from flask import g

        def _safe_close_sessions():
            for name in ("tenant_session", "public_session"):
                sess = getattr(g, name, None)
                if sess is not None:
                    try:
                        if exception:
                            sess.rollback()
                        else:
                            try:
                                sess.commit()
                            except Exception as cmt_err:
                                app.logger.warning(
                                    "Erro ao commit em %s no teardown: %s", name, cmt_err
                                )
                                sess.rollback()
                    except Exception as rb_err:
                        app.logger.debug("Rollback em %s: %s", name, rb_err)
                    try:
                        sess.close()
                    except Exception as close_err:
                        app.logger.debug("Erro ao fechar %s: %s", name, close_err)
                    try:
                        delattr(g, name)
                    except Exception:
                        pass
            try:
                delattr(g, "request_context")
            except Exception:
                pass

        try:
            if exception:
                db.session.rollback()
            else:
                try:
                    db.session.commit()
                except Exception as commit_error:
                    app.logger.warning(f"Erro ao fazer commit no teardown: {commit_error}")
                    db.session.rollback()

            clear_physical_schema_override()
        except Exception as e:
            err_msg = str(e).lower()
            if "aborted" in err_msg or "current transaction" in err_msg:
                try:
                    db.session.rollback()
                    clear_physical_schema_override()
                except Exception as e2:
                    app.logger.error(f"Erro ao limpar override de schema (após rollback): {e2}")
            else:
                app.logger.error(f"Erro no teardown de sessão: {e}")
        finally:
            _safe_close_sessions()
            db.session.remove()
    
    # ========================================
    # FIM MIDDLEWARE MULTI-TENANT
    # ========================================
    
    # Registrar filtros Jinja2 globais
    @app.template_filter('formatar_texto_ia')
    def formatar_texto_ia(texto):
        """
        Formata texto da IA para HTML preservando quebras de linha e formatação
        Converte quebras de linha duplas em parágrafos e simples em <br/>
        """
        if not texto:
            return Markup("")
        
        # Se não houver quebras de linha duplas, tentar detectar padrões para quebrar
        if '\n\n' not in texto:
            # Detectar padrões de títulos no meio do texto
            texto = texto.replace('Destaques e Recomendações:', '\n\nDestaques e Recomendações:')
            texto = texto.replace('Classificação:', '\n\nClassificação:')
            texto = texto.replace('PARECER TÉCNICO:', '\n\nPARECER TÉCNICO:')
            # Detectar números como títulos (ex: "1. ", "2. ", "3. ")
            texto = re.sub(r'(\d+\.\s)', r'\n\n\1', texto)
            # Detectar títulos em maiúsculas seguidas de dois pontos
            texto = re.sub(r'([A-ZÁÊÔÇ][A-ZÁÊÔÇ\s]{10,}:)', r'\n\n\1', texto)
        
        # Dividir por quebras de linha duplas (parágrafos)
        paragrafos = texto.split('\n\n')
        
        resultado = []
        for paragrafo in paragrafos:
            paragrafo = paragrafo.strip()
            if not paragrafo:
                continue
            
            # Verificar se é um título (maiúsculas seguidas de dois pontos, ou números como "1. ", "2. ")
            if (len(paragrafo) > 10 and paragrafo.isupper() and paragrafo.endswith(':')) or \
               (len(paragrafo) > 2 and paragrafo[0].isdigit() and paragrafo[1] == '.' and paragrafo[2] == ' '):
                # É um título - converter para negrito
                resultado.append(f'<p style="font-weight: bold; margin-top: 12px; margin-bottom: 8px;">{paragrafo}</p>')
            # Verificar se começa com títulos específicos
            elif paragrafo.startswith('Destaques e Recomendações:') or \
                 paragrafo.startswith('Classificação:') or \
                 paragrafo.startswith('PARECER TÉCNICO:') or \
                 paragrafo.startswith('PARECER TÉCNICO DE PARTICIPAÇÃO:') or \
                 paragrafo.startswith('PARECER TÉCNICO: NOTA IDAV:'):
                # É um título - converter para negrito
                resultado.append(f'<p style="font-weight: bold; margin-top: 12px; margin-bottom: 8px;">{paragrafo}</p>')
            # Verificar se contém bullets (•) - converter em lista
            elif '•' in paragrafo:
                # Dividir por bullets
                partes = paragrafo.split('•')
                primeira_parte = partes[0].strip()
                itens_lista = [item.strip() for item in partes[1:] if item.strip()]
                
                if primeira_parte:
                    resultado.append(f'<p>{primeira_parte}</p>')
                
                if itens_lista:
                    resultado.append('<ul style="margin-left: 20px; margin-top: 8px; margin-bottom: 8px;">')
                    for item in itens_lista:
                        resultado.append(f'<li style="margin-bottom: 4px;">{item}</li>')
                    resultado.append('</ul>')
            else:
                # Parágrafo normal - converter quebras de linha simples em <br/>
                paragrafo_html = paragrafo.replace('\n', '<br/>')
                resultado.append(f'<p style="margin-top: 8px; margin-bottom: 8px;">{paragrafo_html}</p>')
        
        return Markup(''.join(resultado)) if resultado else Markup("")
    
    # Inicializar Celery (para processamento assíncrono de relatórios)
    try:
        from app.report_analysis.celery_app import init_celery
        init_celery(app)
        app.logger.info("Celery inicializado com sucesso")
    except Exception as e:
        app.logger.warning(f"Celery não pôde ser inicializado: {str(e)}. Processamento assíncrono desabilitado.")

    # Scheduler (APScheduler): por padrão desligado em produção.
    # Quando habilitado, usa advisory lock no Postgres para evitar múltiplas instâncias
    # em gunicorn (vários workers) ou reloader do Flask.
    try:
        if (os.getenv("ENABLE_SCHEDULER") or "").strip() == "1":
            from app.services.scheduled_tasks import start_scheduler

            start_scheduler(app)
    except Exception as e:
        app.logger.warning("Scheduler não pôde ser iniciado: %s", e)
    
    # Importar rotas
    from .routes import school_routes, test_routes, question_routes, login, logout, admin_route, educationStage_routes, grades_routes, persistUser_routes, city_routes, student_routes, student_preferences_routes, user_routes, class_routes, schoolTeacher, teacherClass, professor_route, subject_routes, skill_routes, student_answer_routes, userQuickLinks_routes, evaluation_results_routes, basic_endpoints, evaluation_routes, game_routes, manager_routes, report_routes, student_grades_routes, calendar_routes, dashboard_routes, answer_sheet_routes, subdomain_routes, lista_frequencia_routes, ranking_routes, municipal_ranking_routes, monitoring_routes, saved_ata_routes, folha_rascunho_routes, termo_compromisso_routes, etiquetas_routes, subjective_test_routes, cover_template_routes, evaluation_exam_pdf_routes
    from app.physical_tests.routes import bp as physical_test_bp
    from app.socioeconomic_forms.routes import socioeconomic_form_routes
    from app.socioeconomic_forms.routes import filter_routes
    from app.socioeconomic_forms.routes import results_routes
    from app.socioeconomic_forms.routes import aggregated_results_routes
    from .play_tv import routes as playtv_routes
    from app.rewards import models as content_reward_models  # noqa: F401  registra ContentSession/ContentReward
    from .plantao_online import routes as plantao_online_routes
    from app.certification.routes import certificate_routes
    from app.balance.routes import bp as balance_bp
    from app.competitions.routes import competitions_bp
    from app.ideb_meta.routes import bp as ideb_meta_bp
    from app.store.routes import bp as store_bp
    from app.afirme_ler.routes import bp as afirme_ler_bp
    from app.participation_report import bp as participation_report_bp
    from app.routes.comparative_report_routes import bp as comparative_report_bp
    from app.tempo_prova import bp as tempo_prova_bp
    from app.mapa_questoes import bp as mapa_questoes_bp
    from app.habilidade_gabarito import bp as habilidade_gabarito_bp
    from app.boletim_aluno import bp as boletim_aluno_bp
    from app.unified_report import bp as unified_report_bp
    from app.question_import import bp as question_import_bp
    from app.answer_sheet_import.routes import bp as answer_sheet_import_bp
    from app.logistics import bp as logistics_bp
    from app.notifications import bp as notifications_bp
    from app.continuing_education import bp as continuing_education_bp, certificate_bp as continuing_education_certificate_bp

    from app.ao_vivo import PREFIXO_SALA as ao_vivo_sala_prefixo
    from app.ao_vivo import bp as ao_vivo_bp
    from app.ao_vivo import sala_bp as ao_vivo_sala_bp

    # Importar rotas de report_analysis (processamento assíncrono)
    from app.report_analysis import routes as report_analysis_routes
    
    app.register_blueprint(school_routes.bp)
    app.register_blueprint(test_routes.bp)
    app.register_blueprint(evaluation_routes.bp)  # Novo blueprint separado para /evaluations/
    app.register_blueprint(cover_template_routes.bp)
    app.register_blueprint(evaluation_exam_pdf_routes.bp)
    app.register_blueprint(question_routes.bp)
    app.register_blueprint(login.bp)
    app.register_blueprint(logout.bp)
    app.register_blueprint(admin_route.bp)
    app.register_blueprint(educationStage_routes.bp)
    app.register_blueprint(grades_routes.bp)
    app.register_blueprint(persistUser_routes.bp)
    app.register_blueprint(city_routes.bp)
    app.register_blueprint(student_routes.bp)
    app.register_blueprint(student_preferences_routes.bp)
    app.register_blueprint(user_routes.bp)
    app.register_blueprint(class_routes.bp)
    from .routes import subturma_routes
    app.register_blueprint(subturma_routes.bp)
    app.register_blueprint(schoolTeacher.school_teacher_bp)
    app.register_blueprint(teacherClass.teacher_class_bp)
    app.register_blueprint(professor_route.bp)
    app.register_blueprint(subject_routes.bp)
    app.register_blueprint(skill_routes.skill_bp)
    from .routes import matriz_routes
    app.register_blueprint(matriz_routes.matriz_bp)
    app.register_blueprint(student_answer_routes.bp)
    app.register_blueprint(userQuickLinks_routes.bp)
    app.register_blueprint(evaluation_results_routes.bp)
    app.register_blueprint(subjective_test_routes.bp)
    # Registrar blueprint de report_analysis ANTES (para sobrescrever rotas antigas)
    from app.report_analysis import routes as report_analysis_routes
    app.register_blueprint(report_analysis_routes.bp)
    # Depois registrar report_routes (rotas antigas ficam como fallback para outras rotas)
    app.register_blueprint(report_routes.bp)
    app.register_blueprint(basic_endpoints.bp)
    app.register_blueprint(subdomain_routes.bp)
    # Mesmas rotas sob /api/* (proxies e frontends costumam usar esse prefixo).
    app.register_blueprint(subdomain_routes.bp, name='subdomain_api', url_prefix='/api')
    app.register_blueprint(game_routes.bp)
    app.register_blueprint(manager_routes.bp)
    app.register_blueprint(physical_test_bp)
    app.register_blueprint(student_grades_routes.bp)
    app.register_blueprint(calendar_routes.bp)
    app.register_blueprint(dashboard_routes.bp)
    app.register_blueprint(ranking_routes.bp)
    app.register_blueprint(municipal_ranking_routes.bp)
    app.register_blueprint(answer_sheet_routes.bp)
    app.register_blueprint(monitoring_routes.bp)
    app.register_blueprint(saved_ata_routes.bp)
    app.register_blueprint(folha_rascunho_routes.bp)
    app.register_blueprint(termo_compromisso_routes.bp)
    app.register_blueprint(etiquetas_routes.bp)
    app.register_blueprint(lista_frequencia_routes.bp)
    app.register_blueprint(socioeconomic_form_routes.bp)
    app.register_blueprint(filter_routes.bp)
    app.register_blueprint(results_routes.bp)
    app.register_blueprint(aggregated_results_routes.bp)  # Resultados agregados de múltiplos formulários
    app.register_blueprint(playtv_routes.bp)
    app.register_blueprint(plantao_online_routes.bp)
    app.register_blueprint(certificate_routes.bp)
    app.register_blueprint(balance_bp)
    app.register_blueprint(competitions_bp)
    app.register_blueprint(ideb_meta_bp)
    app.register_blueprint(store_bp)
    app.register_blueprint(afirme_ler_bp)
    app.register_blueprint(participation_report_bp)
    app.register_blueprint(comparative_report_bp)
    app.register_blueprint(tempo_prova_bp)
    app.register_blueprint(mapa_questoes_bp)
    app.register_blueprint(habilidade_gabarito_bp)
    app.register_blueprint(boletim_aluno_bp)
    app.register_blueprint(unified_report_bp)
    app.register_blueprint(question_import_bp)
    app.register_blueprint(answer_sheet_import_bp)
    app.register_blueprint(logistics_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(continuing_education_bp)
    app.register_blueprint(continuing_education_certificate_bp)
    app.register_blueprint(ao_vivo_bp)
    app.register_blueprint(ao_vivo_sala_bp)
    from app.utils.limite_concorrencia import registrar_limite_rest
    registrar_limite_rest(app, [ao_vivo_sala_prefixo + "/"])

    from app.routes.mobile import mobile_bp
    app.register_blueprint(mobile_bp)

    # ========================================================================
    # THREAD DE FINALIZAÇÃO DE COMPETIÇÕES REMOVIDA (multitenant + Gunicorn)
    # Thread interna + Gunicorn = arquitetura inválida: SIGKILL/timeout não
    # chama teardown; conexão com search_path sujo volta ao pool.
    # Finalização de competições expiradas é feita via Celery Beat:
    # competition_tasks.process_finished_competitions (a cada hora).
    # Código comentado abaixo para restauração em caso de necessidade.
    # ========================================================================
    # def _run_finalize_competitions_loop(app_ref):
    #     import time
    #     from sqlalchemy.exc import OperationalError, ProgrammingError
    #     interval_seconds = 15 * 60  # 15 minutos
    #     while True:
    #         time.sleep(interval_seconds)
    #         try:
    #             with app_ref.app_context():
    #                 from app.services.competition_ranking_service import CompetitionRankingService
    #                 result = CompetitionRankingService.finalize_all_expired_competitions()
    #                 if result.get("processed"):
    #                     app_ref.logger.info(
    #                         "Competições finalizadas em background: %s",
    #                         result,
    #                     )
    #         except ProgrammingError as e:
    #             err = str(getattr(e, "orig", e))
    #             if "does not exist" in err or "UndefinedColumn" in err:
    #                 if app_ref:
    #                     app_ref.logger.debug(
    #                         "Loop de competições: schema ainda não atualizado, omitindo."
    #                     )
    #                 if app_ref:
    #                     with app_ref.app_context():
    #                         try:
    #                             db.session.rollback()
    #                         except Exception:
    #                             pass
    #                         db.session.remove()
    #             else:
    #                 if app_ref:
    #                     app_ref.logger.warning("Erro de SQL no loop de competições: %s", str(e))
    #                     with app_ref.app_context():
    #                         try:
    #                             db.session.rollback()
    #                         except Exception:
    #                             pass
    #                         db.session.remove()
    #         except OperationalError as e:
    #             if app_ref:
    #                 with app_ref.app_context():
    #                     try:
    #                         db.session.rollback()
    #                     except Exception:
    #                         pass
    #                     db.session.remove()
    #                 app_ref.logger.warning(
    #                     "Conexão com o banco fechada no loop de competições (será retentado em 15 min): %s",
    #                     str(e),
    #                 )
    #         except Exception as e:
    #             if app_ref:
    #                 with app_ref.app_context():
    #                     try:
    #                         db.session.rollback()
    #                     except Exception:
    #                         pass
    #                     db.session.remove()
    #                 app_ref.logger.exception(
    #                     "Erro no loop de finalização de competições: %s",
    #                     str(e),
    #                 )
    #
    # try:
    #     import threading
    #     from sqlalchemy.exc import ProgrammingError
    #     with app.app_context():
    #         try:
    #             from app.services.competition_ranking_service import CompetitionRankingService
    #             r = CompetitionRankingService.finalize_all_expired_competitions()
    #             if r.get("processed"):
    #                 app.logger.info("Competições expiradas finalizadas na subida: %s", r)
    #         except ProgrammingError as e:
    #             err = str(e.orig) if getattr(e, "orig", None) else str(e)
    #             if "does not exist" in err or "UndefinedColumn" in err:
    #                 app.logger.debug(
    #                     "Finalização na subida omitida (schema de competições ainda não atualizado): %s",
    #                     err[:200],
    #                 )
    #             else:
    #                 app.logger.warning("Finalização na subida falhou: %s", str(e))
    #         except Exception as e:
    #             app.logger.warning("Finalização na subida falhou: %s", str(e))
    #     _competition_finalize_thread = threading.Thread(
    #         target=_run_finalize_competitions_loop,
    #         args=(app,),
    #         daemon=True,
    #         name="competition_finalize",
    #     )
    #     _competition_finalize_thread.start()
    #     app.logger.info("Thread de finalização de competições iniciada (intervalo 15 min)")
    # except Exception as e:
    #     app.logger.warning("Não foi possível iniciar thread de finalização de competições: %s", str(e))

    # Importar modelos para garantir que as tabelas sejam criadas
    from .models import City, School, SchoolTeacher, Teacher, Student, Subject, Class, ClassSubject, ClassTest, Test, EducationStage, Grade, Skill, Question, StudentAnswer, UserQuickLinks, TeacherClass, User, Manager, MonitoringAction, MonitoringActionHistory
    from app.certification.models import (
        CertificateTemplate,
        Certificate,
        CertificateArtwork,
        FormationCertificateEvent,
        FormationCertificateParticipant,
    )
    from app.models.coverTemplate import CoverTemplate  # noqa: F401
    from app.models.logisticsSchedule import LogisticsSchedule, LogisticsScheduleItem  # noqa: F401
    from app.models.notification import Notification, NotificationRecipient  # noqa: F401
    from app.continuing_education.models import (  # noqa: F401
        ContinuingEducationFormation,
        ContinuingEducationMeeting,
        ContinuingEducationParticipant,
        ContinuingEducationAttendance,
        ContinuingEducationCertificateFile,
        ContinuingEducationCertificate,
    )

    # Rota para servir o arquivo swagger.yaml a partir do diretório raiz do projeto
    @app.route('/swagger.yaml')
    def serve_swagger_yaml():
        return send_from_directory(os.path.dirname(app.root_path), 'swagger.yaml')

    @app.route('/mobile/mobile_sync.openapi.yaml')
    def serve_mobile_openapi_yaml():
        return send_from_directory(
            os.path.join(os.path.dirname(app.root_path), 'app', 'mobile'),
            'mobile_sync.openapi.yaml',
            mimetype='application/yaml',
        )
    
    # Rota para disponibilizar a documentação via Redoc
    @app.route('/')
    def root():
        return '''
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8" />
            <title>Backend Innovaplay API Documentation</title>
            <style>
                html, body { margin: 0; padding: 0; height: 100%; }
                body { font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; overflow-y: auto; }
                .redoc-wrap { min-height: 100vh; }
            </style>
        </head>
        <body>
            <div class="redoc-wrap" id="redoc-container"></div>
            <script src="https://cdn.jsdelivr.net/npm/redoc@2.1.3/bundles/redoc.standalone.js"></script>
            <script>
                (async function() {
                    const container = document.getElementById('redoc-container');
                    const candidates = ['/api/swagger.yaml', '/swagger.yaml'];
                    let specUrl = null;

                    for (const url of candidates) {
                        try {
                            const resp = await fetch(url, { method: 'HEAD' });
                            if (resp.ok) {
                                specUrl = url;
                                break;
                            }
                        } catch (err) {
                            console.warn('Tentativa de carregar spec falhou para', url, err);
                        }
                    }

                    if (!specUrl) {
                        container.innerHTML = '<p style="padding:16px;font-family:sans-serif;">Não foi possível localizar o arquivo swagger.yaml. Verifique se o backend está servindo o endpoint correto.</p>';
                        return;
                    }

                    Redoc.init(specUrl, {}, container);
                })();
            </script>
        </body>
        </html>
        '''
    
    # Error handler global para capturar exceções não tratadas
    @app.errorhandler(Exception)
    def handle_exception(e):
        """
        Handler global de exceções.
        Registra o erro com detalhes completos e envia alerta para Telegram.
        """
        from app.services.application_cycle_service import CycleResolutionError

        if isinstance(e, CycleResolutionError):
            from flask import jsonify

            return jsonify(e.payload), e.status
        print(f"=== DEBUG handle_exception: ERRO CAPTURADO PELO HANDLER GLOBAL ===")
        print(f"Erro: {str(e)}")
        print(f"Tipo do erro: {type(e).__name__}")
        
        # Obter informações do contexto da requisição
        route = request.path if request else None
        method = request.method if request else None
        print(f"DEBUG: Rota: {route}, Método: {method}")
        
        # Tentar obter informações do usuário autenticado
        user_id = None
        user_email = None
        try:
            from app.decorators.role_required import get_current_user_from_token
            user_info = get_current_user_from_token()
            if user_info:
                user_id = user_info.get('id')
                user_email = user_info.get('email')
        except Exception:
            # Se falhar ao obter user_id, continua sem ele
            pass
        print(f"DEBUG: Usuário - ID: {user_id}, Email: {user_email}")
        
        # Obter stack trace completo
        stack_trace = traceback.format_exc()
        print(f"DEBUG: Stack Trace completo:\n{stack_trace}")
        
        # Informações adicionais do contexto
        additional_info = {}
        if request:
            additional_info['URL Completa'] = request.url
            additional_info['IP'] = request.remote_addr
            additional_info['User-Agent'] = request.headers.get('User-Agent', 'N/A')
            if request.is_json:
                try:
                    json_data = request.get_json(silent=True)
                    if json_data:
                        json_str = str(json_data)[:300]
                        additional_info['Body JSON'] = json_str
                except Exception:
                    pass
            print(f"DEBUG: Query params: {request.args.to_dict()}")
        
        # Logar erro completo com stack trace
        app.logger.exception(
            f"Erro não tratado na rota {method} {route}: {str(e)}\n"
            f"Usuário ID: {user_id}, Email: {user_email}\n"
            f"Stack Trace:\n{stack_trace}"
        )
        
        # Enviar alerta para Telegram (apenas para erros críticos)
        # Verificar se é um erro 500 ou outro erro crítico
        if isinstance(e, Exception):
            send_telegram_alert(
                error_message=str(e),
                route=route,
                method=method,
                user_id=user_id,
                stack_trace=stack_trace,
                additional_info=additional_info if additional_info else None
            )
        
        # Retornar resposta genérica (não expor detalhes internos)
        print(f"=== DEBUG handle_exception: RETORNANDO ERRO 500 ===")
        return jsonify({
            "error": "Erro interno no servidor",
            "message": "Ocorreu um erro inesperado. Os administradores foram notificados.",
            "details": str(e)  # Adicionar detalhes para debug
        }), 500
    
    def _get_user_info():
        """Helper para obter informações do usuário autenticado"""
        user_id = None
        user_email = None
        try:
            from app.decorators.role_required import get_current_user_from_token
            user_info = get_current_user_from_token()
            if user_info:
                user_id = user_info.get('id')
                user_email = user_info.get('email')
        except Exception:
            pass
        return user_id, user_email
    
    def _get_request_context():
        """Helper para obter contexto da requisição"""
        route = request.path if request else None
        method = request.method if request else None
        
        additional_info = {}
        if request:
            additional_info['URL Completa'] = request.url
            additional_info['IP'] = request.remote_addr
            additional_info['User-Agent'] = request.headers.get('User-Agent', 'N/A')
            if request.is_json:
                try:
                    json_data = request.get_json(silent=True)
                    if json_data:
                        json_str = str(json_data)[:300]
                        additional_info['Body JSON'] = json_str
                except Exception:
                    pass
        
        return route, method, additional_info
    
    def _send_error_alert(status_code, error_message, route, method, user_id, additional_info):
        """Helper para enviar alerta Telegram para erros (exceto 404 — rotas inexistentes)."""
        if status_code == 404:
            return
        send_telegram_alert(
            error_message=error_message,
            route=route,
            method=method,
            user_id=user_id,
            stack_trace=None,
            additional_info=additional_info if additional_info else None
        )
    
    # Error handler para 400 (Bad Request)
    @app.errorhandler(400)
    def handle_400(e):
        """Handler para erros 400 (Bad Request)"""
        route, method, additional_info = _get_request_context()
        user_id, user_email = _get_user_info()
        
        error_msg = str(e) if e else "Bad Request"
        app.logger.warning(
            f"400 Bad Request: {method} {route} - "
            f"Usuário: {user_email or 'N/A'} ({user_id or 'N/A'}) - "
            f"Erro: {error_msg}"
        )
        
        _send_error_alert(400, f"Bad Request: {error_msg}", route, method, user_id, additional_info)
        return jsonify({"error": "Bad Request", "message": error_msg}), 400
    
    # Error handler para 401 (Unauthorized)
    @app.errorhandler(401)
    def handle_401(e):
        """Handler para erros 401 (Unauthorized)"""
        route, method, additional_info = _get_request_context()
        user_id, user_email = _get_user_info()
        
        error_msg = str(e) if e else "Unauthorized"
        app.logger.warning(
            f"401 Unauthorized: {method} {route} - "
            f"Usuário: {user_email or 'N/A'} ({user_id or 'N/A'}) - "
            f"IP: {request.remote_addr if request else 'N/A'}"
        )
        
        _send_error_alert(401, f"Unauthorized: {error_msg}", route, method, user_id, additional_info)
        return jsonify({"error": "Unauthorized", "message": error_msg}), 401
    
    # Error handler para 403 (Forbidden)
    @app.errorhandler(403)
    def handle_403(e):
        """Handler para erros 403 (Forbidden)"""
        route, method, additional_info = _get_request_context()
        user_id, user_email = _get_user_info()
        
        error_msg = str(e) if e else "Forbidden"
        app.logger.warning(
            f"403 Forbidden: {method} {route} - "
            f"Usuário: {user_email or 'N/A'} ({user_id or 'N/A'}) - "
            f"IP: {request.remote_addr if request else 'N/A'}"
        )
        
        _send_error_alert(403, f"Forbidden: {error_msg}", route, method, user_id, additional_info)
        return jsonify({"error": "Forbidden", "message": error_msg}), 403
    
    # Error handler para 404 (Not Found)
    @app.errorhandler(404)
    def handle_404(e):
        """Handler para erros 404 (Not Found)"""
        route, method, additional_info = _get_request_context()
        user_id, user_email = _get_user_info()
        
        error_msg = str(e) if e else "Recurso não encontrado"
        app.logger.warning(
            f"404 Not Found: {method} {route} - "
            f"Usuário: {user_email or 'N/A'} ({user_id or 'N/A'}) - "
            f"IP: {request.remote_addr if request else 'N/A'}"
        )

        return jsonify({"error": "Recurso não encontrado"}), 404
    
    # Error handler para 504 (Gateway Timeout)
    @app.errorhandler(504)
    def handle_504(e):
        """Handler para erros 504 (Gateway Timeout)"""
        route, method, additional_info = _get_request_context()
        user_id, user_email = _get_user_info()
        
        error_msg = str(e) if e else "Gateway Timeout"
        app.logger.error(
            f"504 Gateway Timeout: {method} {route} - "
            f"Usuário: {user_email or 'N/A'} ({user_id or 'N/A'}) - "
            f"IP: {request.remote_addr if request else 'N/A'}"
        )
        
        _send_error_alert(504, f"Gateway Timeout: {error_msg}", route, method, user_id, additional_info)
        return jsonify({"error": "Gateway Timeout", "message": error_msg}), 504
    
    # Error handler específico para 500
    @app.errorhandler(500)
    def handle_500(e):
        """Handler específico para erros 500 (já coberto pelo handler genérico, mas mantido para compatibilidade)"""
        return handle_exception(e)

    return app
