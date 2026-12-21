from .city import City
from .school import School
from .schoolTeacher import SchoolTeacher
from .schoolCourse import SchoolCourse
from .teacher import Teacher
from .student import Student
from .studentSchoolEnrollment import StudentSchoolEnrollment
from .subject import Subject
from .studentClass import Class
from .subturma import Subturma
from .classSubject import ClassSubject
from .classTest import ClassTest
from .studentTestOlimpics import StudentTestOlimpics
from .test import Test
from .testApplication import TestApplication
from .answerSheetApplication import AnswerSheetApplication
from .testQuestion import TestQuestion
from .educationStage import EducationStage
from .grades import Grade
from .skill import Skill
from .matriz import Matriz
from .question import Question
from .studentAnswer import StudentAnswer
from .testSession import TestSession
from .subjectiveTest import SubjectiveTest
from .subjectiveQuestion import SubjectiveQuestion
from .subjectiveResult import SubjectiveResult
from .subjectiveRubricMark import SubjectiveRubricMark
from .subjectiveRubricGroup import SubjectiveRubricGroup
from .subjectivePresence import SubjectivePresence
from .userQuickLinks import UserQuickLinks
from .teacherClass import TeacherClass
from .user import User
from .game import Game
from .evaluationResult import EvaluationResult
from .manager import Manager
from .physicalTestAnswer import PhysicalTestAnswer
from .physicalTestForm import PhysicalTestForm
from .coverTemplate import CoverTemplate
from .physicalTestZip import PhysicalTestZip
from .formCoordinates import FormCoordinates
from .studentPasswordLog import StudentPasswordLog
from .user_settings import UserSettings
from .reportAggregate import ReportAggregate
from .answerSheetGabarito import AnswerSheetGabarito
from app.services.cartao_resposta.answer_sheet_gabarito_generation import AnswerSheetGabaritoGeneration
from .answerSheetGenerationJob import AnswerSheetGenerationJob
from .answerSheetResult import AnswerSheetResult
from .answerSheetReportAggregate import AnswerSheetReportAggregate
from .answerSheetIdentityCode import AnswerSheetIdentityCode
from .monitoring_action import MonitoringAction
from .monitoring_action_history import MonitoringActionHistory
from .saved_ata_sala import SavedAtaSala

from .calendar_event import CalendarEvent, CalendarVisibilityScope
from .calendar_event_target import CalendarEventTarget, CalendarTargetType
from .calendar_event_user import CalendarEventUser
from .calendar_event_resource import CalendarEventResource

from .logisticsSchedule import LogisticsSchedule, LogisticsScheduleItem
from .notification import Notification, NotificationRecipient

# Formulários Socioeconômicos, Play TV e Plantão Online
from app.socioeconomic_forms.models import Form, FormQuestion, FormRecipient, FormResponse
from app.play_tv.models import PlayTvVideo, PlayTvVideoSchool, PlayTvVideoResource
from app.plantao_online.models import PlantaoOnline, PlantaoOnlineSchool

# Certificados
from app.certification.models import CertificateTemplate, Certificate

# Saldo e moedas do aluno
from app.balance.models import StudentCoins, CoinTransaction

# Competições
from app.competitions.models import Competition

# Calculadora de Metas IDEB
from app.ideb_meta.models import IdebMetaSave

# Loja (itens compráveis com afirmecoins)
from app.store.models import StoreItem, StudentPurchase

# Mobile offline-first (tabelas por schema city_*)
from .mobile_models import (
    MobileDevice,
    MobileOfflinePackCode,
    MobileOfflinePackRedeemDevice,
    MobileSyncBundleGeneration,
    MobileSyncSubmission,
)
from .mobile_offline_pack_registry import MobileOfflinePackRegistry
from .mobile_city_directory import MobileCityDirectory