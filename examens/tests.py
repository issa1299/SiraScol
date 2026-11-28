# -*- coding: utf-8 -*-
"""Tests du module Examens nationaux : DEF (9ᵉ) et BAC (Terminale)."""
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from academics.models import AcademicYear, ClassRoom, Cycle, Level
from core.models import UserPermission
from core.permissions import can
from students.models import Enrollment, Student

from .models import (
    Candidate, CandidateDocument, ExamAuditLog, ExamResult, ExamSession, ListTransmission,
    Recipient, RequiredDocument, ResultHistory, ResultImport, SubjectResult,
)


class ExamensTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='test_exam', password='x')
        cls.user.profile.role = 'directeur'
        cls.user.profile.save()
        cls.year = AcademicYear.objects.create(
            name='TEST-EXAM-2026', start_date=date(2026, 1, 1), is_current=True
        )
        cls.session_def = ExamSession.objects.create(
            type='def', academic_year=cls.year, date=date(2026, 6, 10), center='Centre Test'
        )
        cls.session_bac = ExamSession.objects.create(
            type='bac', academic_year=cls.year, date=date(2026, 6, 20), center='Centre Test'
        )
        cls.cycle = Cycle.objects.create(name='Lycée', code='lycee', order=3)
        cls.level9 = Level.objects.create(name='9ème', cycle=cls.cycle, order=9)
        cls.level12 = Level.objects.create(name='Terminale', cycle=cls.cycle, order=12)
        cls.class9 = ClassRoom.objects.create(name='9ème A TEST', level=cls.level9, academic_year=cls.year)
        cls.class12 = ClassRoom.objects.create(name='Terminale A TEST', level=cls.level12, academic_year=cls.year)
        cls.student9 = Student.objects.create(
            first_name='Neuf', last_name='Elève', gender='M',
            date_of_birth=date(2012, 1, 1), enrollment_date=date.today(),
        )
        cls.student12 = Student.objects.create(
            first_name='Terminal', last_name='Elève', gender='F',
            date_of_birth=date(2009, 1, 1), enrollment_date=date.today(),
        )
        Enrollment.objects.create(
            student=cls.student9, classroom=cls.class9, academic_year=cls.year,
            enrollment_date=date.today(),
        )
        Enrollment.objects.create(
            student=cls.student12, classroom=cls.class12, academic_year=cls.year,
            enrollment_date=date.today(),
        )

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session['selected_year_id'] = self.year.pk
        session.save()

    def test_menu_pages_load(self):
        for name in ('dashboard', 'sessions', 'candidats_def', 'candidats_bac',
                     'inscriptions', 'documents', 'required_documents', 'lists_stats',
                     'transmission', 'results', 'session_create', 'excel_import'):
            response = self.client.get(reverse('examens:' + name))
            self.assertEqual(response.status_code, 200, name)

    def test_phase1_session_fields_and_status(self):
        response = self.client.post(reverse('examens:session_create'), {
            'type': 'bac',
            'academic_year': self.year.pk,
            'kind': 'Rattrapage spécial',
            'start_date': '10/06/2027',
            'end_date': '20/06/2027',
            'academy': 'Académie de Bamako',
            'center': 'Centre Test',
            'status': 'preparation',
        })
        self.assertEqual(response.status_code, 302)
        session = ExamSession.objects.get(kind='Rattrapage spécial')
        self.assertEqual(session.start_date, date(2027, 6, 10))
        self.assertEqual(session.end_date, date(2027, 6, 20))
        self.assertEqual(session.academy, 'Académie de Bamako')
        self.assertEqual(session.status, 'preparation')
        self.assertFalse(session.is_open)
        self.client.post(reverse('examens:session_status', args=[session.pk]),
                         {'status': 'ouverte'})
        session.refresh_from_db()
        self.assertEqual(session.status, 'ouverte')
        self.assertTrue(session.is_open)
        html = self.client.get(reverse('examens:sessions')).content.decode('utf8')
        self.assertIn('Académie de Bamako', html)
        self.assertIn('Rattrapage spécial', html)

    def test_single_sidebar_entry_for_exams(self):
        html = self.client.get(reverse('examens:dashboard')).content.decode('utf8')
        # Une seule entrée « Examens nationaux » dans la barre latérale, et les
        # rubriques ne subsistent que dans les onglets internes du module.
        self.assertEqual(html.count('Candidats DEF (9ᵉ année)'), 1)
        self.assertEqual(html.count('Candidats BAC (12ᵉ année)'), 1)
        self.assertIn('Examens nationaux', html)

    def test_candidate_number_generation(self):
        d = Candidate.objects.create(student=self.student9, session=self.session_def)
        b = Candidate.objects.create(student=self.student12, session=self.session_bac)
        self.assertTrue(d.registration_number.startswith('D2026'))
        self.assertTrue(b.registration_number.startswith('B2026'))

    def test_registration_status_and_filters(self):
        c = Candidate.objects.create(student=self.student9, session=self.session_def,
                                     registration_status='a_verifier')
        response = self.client.get(reverse('examens:candidats_def') + '?registration_status=a_verifier')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, c.registration_number)
        response = self.client.get(reverse('examens:candidats_def') + '?q=Elève')
        self.assertContains(response, c.registration_number)

    def test_create_external_candidate(self):
        response = self.client.post(reverse('examens:candidate_create'), {
            'session': self.session_def.pk,
            'is_external': 'on',
            'external_last_name': 'Externe', 'external_first_name': 'Candidat',
            'external_gender': 'M', 'external_date_of_birth': '12/02/2010',
            'registration_status': 'brouillon',
        })
        self.assertEqual(response.status_code, 302)
        c = Candidate.objects.get(is_external=True)
        self.assertEqual(c.candidate_name, 'Externe Candidat')
        self.assertTrue(c.external_matricule.startswith('EXT2026'))
        self.assertEqual(c.candidate_birth_date, date(2010, 2, 12))

    def test_official_number_director_only_and_search(self):
        response = self.client.post(reverse('examens:candidate_create'), {
            'session': self.session_def.pk, 'student': self.student9.pk,
            'candidate_kind': 'regulier', 'official_number': 'PLACE-001',
            'registration_status': 'a_verifier',
        })
        self.assertEqual(response.status_code, 302)
        candidate = Candidate.objects.get(student=self.student9)
        self.assertEqual(candidate.official_number, 'PLACE-001')
        self.assertEqual(candidate.candidate_kind, 'regulier')
        html = self.client.get(
            reverse('examens:candidats_def') + '?q=PLACE-001'
        ).content.decode('utf8')
        self.assertIn(candidate.candidate_name, html)
        # Un numéro officiel en doublon est refusé.
        response = self.client.post(reverse('examens:candidate_create'), {
            'session': self.session_def.pk, 'student': self.student12.pk,
            'candidate_kind': 'regulier', 'official_number': 'PLACE-001',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Candidate.objects.filter(student=self.student12).exists())

    def test_secretary_cannot_set_official_number(self):
        secretary = User.objects.create_user(username='exam_sec', password='x')
        secretary.profile.role = 'secretaire'
        secretary.profile.save()
        client = Client()
        client.force_login(secretary)
        form = client.get(reverse('examens:candidate_create')).context['form']
        self.assertTrue(form.fields['official_number'].disabled)
        response = client.post(reverse('examens:candidate_create'), {
            'session': self.session_def.pk, 'student': self.student9.pk,
            'candidate_kind': 'regulier', 'official_number': 'FAKE-001',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Candidate.objects.get(student=self.student9).official_number, '')

    def test_candidate_kind_rules(self):
        # Un candidat libre ne peut pas être un élève de l'établissement.
        response = self.client.post(reverse('examens:candidate_create'), {
            'session': self.session_def.pk, 'student': self.student9.pk,
            'candidate_kind': 'libre',
            'external_last_name': 'Libre', 'external_first_name': 'Faux',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Candidate.objects.filter(student=self.student9).exists())
        # Un candidat externe doit être déclaré comme libre.
        response = self.client.post(reverse('examens:candidate_create'), {
            'session': self.session_def.pk, 'is_external': 'on',
            'candidate_kind': 'regulier',
            'external_last_name': 'Externe', 'external_first_name': 'Régulier',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Candidate.objects.exists())

    def test_import_uses_class_series_and_session_academy(self):
        self.class9.serie = 'Littéraire'
        self.class9.save()
        self.session_def.academy = 'Académie Test'
        self.session_def.save()
        response = self.client.post(reverse('examens:import_confirm'), {
            'session': self.session_def.pk, 'students': [self.student9.pk],
        })
        self.assertEqual(response.status_code, 302)
        candidate = Candidate.objects.get(student=self.student9)
        self.assertEqual(candidate.series, 'Littéraire')
        self.assertEqual(candidate.academy, 'Académie Test')
        self.assertEqual(candidate.candidate_kind, 'regulier')

    def test_required_documents_config_upload_and_validation(self):
        requirement = RequiredDocument.objects.create(
            session=self.session_def, code='photo', name='Photo d’identité',
            is_required=True, order=1,
        )
        html = self.client.get(
            reverse('examens:required_documents') + f'?session={self.session_def.pk}'
        ).content.decode('utf8')
        self.assertIn('Photo d’identité', html)

        candidate = Candidate.objects.create(student=self.student9, session=self.session_def)
        upload = SimpleUploadedFile('photo.png', b'fakepng', content_type='image/png')
        response = self.client.post(
            reverse('examens:candidate_document_upload', args=[candidate.pk, requirement.pk]),
            {'file': upload},
        )
        self.assertEqual(response.status_code, 302)
        piece = CandidateDocument.objects.get(candidate=candidate)
        self.assertEqual(piece.status, 'recu')
        self.assertIsNotNone(piece.deposited_at)

        response = self.client.post(
            reverse('examens:candidate_document_status', args=[candidate.pk, piece.pk]),
            {'status': 'valide'},
        )
        self.assertEqual(response.status_code, 302)
        piece.refresh_from_db()
        self.assertEqual(piece.status, 'valide')
        self.assertEqual(piece.verified_by, self.user)
        self.assertIsNotNone(piece.verified_at)

        self.assertEqual(
            self.client.get(reverse('examens:candidate_detail', args=[candidate.pk])).status_code,
            200,
        )
        html = self.client.get(reverse('examens:documents')).content.decode('utf8')
        self.assertIn(candidate.candidate_name, html)

    def test_secretary_cannot_validate_document(self):
        requirement = RequiredDocument.objects.create(
            session=self.session_def, code='extrait', name='Extrait', is_required=True
        )
        candidate = Candidate.objects.create(student=self.student9, session=self.session_def)
        piece = CandidateDocument.objects.create(
            candidate=candidate, required_document=requirement, status='recu'
        )
        secretary = User.objects.create_user(username='exam_doc_sec', password='x')
        secretary.profile.role = 'secretaire'
        secretary.profile.save()
        client = Client()
        client.force_login(secretary)
        response = client.post(
            reverse('examens:candidate_document_status', args=[candidate.pk, piece.pk]),
            {'status': 'valide'},
        )
        self.assertEqual(response.status_code, 302)
        piece.refresh_from_db()
        self.assertEqual(piece.status, 'recu')

    def test_phase4_stats_filters_and_reports(self):
        requirement = RequiredDocument.objects.create(
            session=self.session_def, code='photo', name='Photo', is_required=True
        )
        candidate = Candidate.objects.create(
            student=self.student9, session=self.session_def, official_number='PLACE-42',
            registration_status='valide',
        )
        html = self.client.get(reverse('examens:lists_stats')).content.decode('utf8')
        for label in ('Total', 'DEF', 'BAC', 'Validées', 'Rejetées', 'Incomplètes',
                      'Masculin', 'Féminin', 'Par série', 'Dossiers incomplets'):
            self.assertIn(label, html)
        self.assertIn(candidate.candidate_name, html)

        filtered = self.client.get(
            reverse('examens:lists_stats'), {'q': 'PLACE-42'}
        ).content.decode('utf8')
        self.assertIn(candidate.candidate_name, filtered)
        other = Candidate.objects.filter(student=self.student12).first()
        self.assertNotIn(
            other.registration_number if other else 'D20260002', filtered
        )

        for report in ('general_def', 'general_bac', 'par_classe', 'par_serie',
                       'incomplets', 'valides'):
            response = self.client.get(reverse('examens:export'),
                                       {'report': report, 'format': 'pdf'})
            self.assertEqual(response.status_code, 200, report)
            self.assertTrue(response.content.startswith(b'%PDF'), report)
            response = self.client.get(reverse('examens:export'),
                                       {'report': report, 'format': 'excel'})
            self.assertEqual(response.status_code, 200, report)
            self.assertTrue(response.content.startswith(b'PK'), report)

        pdf = self.client.get(reverse('examens:candidate_fiche_pdf', args=[candidate.pk]))
        self.assertEqual(pdf.status_code, 200)
        from pypdf import PdfReader
        text = '\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn('Numero officiel de place', text)
        self.assertIn('PLACE-42', text)
        self.assertIn('Photo', text)

    def test_phase5_transmission_workflow(self):
        recipient = Recipient.objects.create(
            name='CAP Bamako', recipient_type='cap', contact='cap@bamako.ml'
        )
        Candidate.objects.create(
            student=self.student9, session=self.session_def,
            registration_status='valide',
        )
        response = self.client.get(reverse('examens:transmission'), {
            'type': 'def', 'session': self.session_def.pk,
        })
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf8')
        self.assertIn('CAP Bamako', html)
        self.assertIn('Candidatures validées', html)
        self.assertIn('report=valides', html)

        response = self.client.post(reverse('examens:transmission'), {
            'type': 'def', 'session': self.session_def.pk,
            'recipient_name': '1', 'recipient': recipient.pk,
            'status': 'transmise', 'notes': 'Liste transmise au CAP',
        })
        self.assertEqual(response.status_code, 302)
        transmission = ListTransmission.objects.get()
        self.assertEqual(transmission.recipient_name, 'CAP Bamako')
        self.assertEqual(transmission.candidate_count, 1)
        self.assertIsNotNone(transmission.transmitted_at)
        self.assertEqual(transmission.created_by, self.user)

        self.client.post(
            reverse('examens:transmission_status', args=[transmission.pk]),
            {'status': 'confirmee'},
        )
        transmission.refresh_from_db()
        self.assertEqual(transmission.status, 'confirmee')

    def test_phase5_secretary_cannot_transmit_and_recipient_create(self):
        secretary = User.objects.create_user(username='exam_trans_sec', password='x')
        secretary.profile.role = 'secretaire'
        secretary.profile.save()
        client = Client()
        client.force_login(secretary)
        response = client.post(reverse('examens:transmission'), {
            'recipient_name': '1', 'status': 'transmise',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ListTransmission.objects.exists())

        response = self.client.post(reverse('examens:recipient_create'), {
            'name': 'Académie de Bamako', 'recipient_type': 'academie',
            'contact': 'academie@bamako.ml', 'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Recipient.objects.filter(name='Académie de Bamako').exists())

    def test_phase6a_result_entry_history_stats_and_fiche(self):
        candidate = Candidate.objects.create(
            student=self.student9, session=self.session_def, official_number='PLACE-7'
        )
        response = self.client.post(reverse('examens:results'), {
            f'select_{candidate.pk}': 'on',
            f'decision_{candidate.pk}': 'admis',
            f'average_{candidate.pk}': '14,25',
            f'mention_{candidate.pk}': 'Assez Bien',
            f'subjects_{candidate.pk}': 'Mathématiques:15; Français:13,5',
            f'notes_{candidate.pk}': 'Décision du jury',
        })
        self.assertEqual(response.status_code, 302)
        result = ExamResult.objects.get(candidate=candidate)
        self.assertEqual(result.decision, 'admis')
        self.assertEqual(result.average, Decimal('14.25'))
        self.assertEqual(result.source, 'manuelle')
        self.assertEqual(result.subjects.count(), 2)
        self.assertEqual(ResultHistory.objects.filter(result=result).count(), 1)
        candidate.refresh_from_db()
        self.assertEqual(candidate.status, 'admis')

        # Correction tracée.
        self.client.post(reverse('examens:results'), {
            f'select_{candidate.pk}': 'on',
            f'decision_{candidate.pk}': 'eche',
            f'average_{candidate.pk}': '9',
        })
        result.refresh_from_db()
        self.assertEqual(result.decision, 'eche')
        self.assertTrue(ResultHistory.objects.filter(result=result).count() >= 2)

        html = self.client.get(reverse('examens:results')).content.decode('utf8')
        self.assertIn('Taux réussite', html)

        pdf = self.client.get(reverse('examens:result_fiche_pdf', args=[candidate.pk]))
        self.assertEqual(pdf.status_code, 200)
        from pypdf import PdfReader
        text = '\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn('PLACE-7', text)
        self.assertIn('consultation interne', text)

    def test_phase6b_excel_preview_and_apply(self):
        from openpyxl import Workbook
        candidate = Candidate.objects.create(
            student=self.student9, session=self.session_def, official_number='OFF-10'
        )
        wb = Workbook()
        ws = wb.active
        ws.append(['N° officiel', 'Décision', 'Moyenne', 'Mention', 'Matières'])
        ws.append(['OFF-10', 'Admis', '15,5', 'Bien', 'Mathématiques:16'])
        ws.append(['OFF-10', 'Admis', '15', '', ''])
        ws.append(['INCONNU', 'Admis', '10', '', ''])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        uploaded = SimpleUploadedFile('resultats.xlsx', buf.getvalue(),
                                      content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response = self.client.post(reverse('examens:result_import'), {
            'session': self.session_def.pk, 'file_format': 'xlsx', 'file': uploaded,
            'source_ref': 'Liste académie',
        })
        self.assertEqual(response.status_code, 302)
        imp = ResultImport.objects.get()
        self.assertEqual(imp.summary['rows'], 3)
        self.assertEqual(imp.preview[0]['candidate_id'], candidate.pk)
        self.assertFalse(imp.preview[0]['issues'])
        self.assertIn('doublon dans le fichier', imp.preview[1]['issues'])
        self.assertIn('candidat introuvable', imp.preview[2]['issues'])

        response = self.client.post(
            reverse('examens:result_import_apply', args=[imp.pk]), {'apply_0': 'on'}
        )
        self.assertEqual(response.status_code, 302)
        result = ExamResult.objects.get(candidate=candidate)
        self.assertEqual(result.source, 'import_officiel')
        self.assertEqual(result.source_ref, 'Liste académie')
        self.assertEqual(result.subjects.count(), 1)
        imp.refresh_from_db()
        self.assertEqual(imp.status, 'applique')

    def test_phase6b_does_not_overwrite_unchecked_definitive_result(self):
        candidate = Candidate.objects.create(
            student=self.student9, session=self.session_def, official_number='OFF-20'
        )
        ExamResult.objects.create(candidate=candidate, decision='admis', average=Decimal('16'))
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.append(['N° officiel', 'Décision'])
        wb.active.append(['OFF-20', 'Échoué'])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        uploaded = SimpleUploadedFile('r.xlsx', buf.getvalue())
        self.client.post(reverse('examens:result_import'), {
            'session': self.session_def.pk, 'file_format': 'xlsx', 'file': uploaded,
        })
        imp = ResultImport.objects.get()
        self.assertTrue(any(any('résultat définitif existant' in issue for issue in i['issues'])
                            for i in imp.preview))
        self.client.post(reverse('examens:result_import_apply', args=[imp.pk]))
        candidate.refresh_from_db()
        self.assertEqual(candidate.exam_result.decision, 'admis')

    def test_phase6b_csv_and_pdf_parsing(self):
        candidate = Candidate.objects.create(
            student=self.student9, session=self.session_def, official_number='OFF-30'
        )
        csv_file = SimpleUploadedFile(
            'r.csv', b'N\xc2\xb0 officiel,Decision\nOFF-30,Admis\n', content_type='text/csv'
        )
        self.client.post(reverse('examens:result_import'), {
            'session': self.session_def.pk, 'file_format': 'csv', 'file': csv_file,
        })
        imp = ResultImport.objects.order_by('-pk').first()
        self.assertEqual(imp.preview[0]['official_number'], 'OFF-30')
        self.assertEqual(imp.preview[0]['decision'], 'admis')

        from reportlab.pdfgen import canvas
        buf = BytesIO()
        pdf = canvas.Canvas(buf)
        pdf.drawString(50, 700, 'OFF-30 Admis')
        pdf.save()
        buf.seek(0)
        pdf_file = SimpleUploadedFile('r.pdf', buf.getvalue(), content_type='application/pdf')
        response = self.client.post(reverse('examens:result_import'), {
            'session': self.session_def.pk, 'file_format': 'pdf', 'file': pdf_file,
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ResultImport.objects.filter(file_format='pdf').exists())

    def test_phase7_permissions_and_audit(self):
        teacher = User.objects.create_user(username='exam_teacher', password='x')
        teacher.profile.role = 'enseignant'
        teacher.profile.save()
        client = Client()
        client.force_login(teacher)
        self.assertEqual(client.get(reverse('examens:dashboard')).status_code, 302)
        self.assertFalse(can(teacher, 'examens.view'))

        UserPermission.objects.create(user=teacher, permission='examens.view')
        self.assertTrue(can(teacher, 'examens.view'))
        self.assertEqual(client.get(reverse('examens:dashboard')).status_code, 200)
        self.assertEqual(client.get(reverse('examens:audit_log')).status_code, 302)

        # Une action importante est journalisée et visible par le directeur.
        self.client.post(reverse('examens:session_status', args=[self.session_def.pk]),
                         {'status': 'ouverte'})
        self.assertTrue(ExamAuditLog.objects.filter(action='session.status').exists())
        self.assertEqual(
            self.client.get(reverse('examens:audit_log')).status_code, 200
        )
        html = self.client.get(reverse('examens:audit_log')).content.decode('utf8')
        self.assertIn('session.status', html)

    def test_import_from_class_9_and_terminale(self):
        for section, expected in (('candidats_def', 'Neuf'), ('candidats_bac', 'Terminal')):
            response = self.client.get(reverse('examens:import_from_class') + '?section=' + section)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, expected)
        response = self.client.post(reverse('examens:import_confirm'), {
            'session': self.session_def.pk, 'students': [self.student9.pk],
        })
        self.assertEqual(response.status_code, 302)
        c = Candidate.objects.get(student=self.student9)
        self.assertEqual(c.registration_status, 'a_verifier')
        self.assertEqual(c.classroom, self.class9)

    def test_documents_page_and_fiche_pdf(self):
        c = Candidate.objects.create(student=self.student9, session=self.session_def)
        response = self.client.get(reverse('examens:documents'))
        self.assertContains(response, c.registration_number)
        response = self.client.get(reverse('examens:candidate_fiche_pdf', args=[c.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_excel_import(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(['Matricule', 'Nom', 'Prénom', 'Sexe', 'Date', 'Lieu', 'Établissement',
                   'Parent', 'Téléphone'])
        ws.append([self.student9.matricule, 'Elève', 'Neuf', 'M', '', '', '', '', ''])
        ws.append(['', 'Externe', 'Importé', 'F', '', '', '', '', ''])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        upload = SimpleUploadedFile('import.xlsx', buf.getvalue(),
                                    content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response = self.client.post(reverse('examens:excel_import'), {
            'session': self.session_def.pk, 'file': upload,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Candidate.objects.count(), 2)

    def test_exports(self):
        Candidate.objects.create(student=self.student9, session=self.session_def)
        for fmt, magic in (('pdf', b'%PDF'), ('excel', b'PK')):
            response = self.client.get(reverse('examens:export') + f'?format={fmt}')
            self.assertEqual(response.status_code, 200, fmt)
            self.assertTrue(response.content.startswith(magic), fmt)

    def test_role_access(self):
        other = User.objects.create_user(username='test_parent', password='x')
        other.profile.role = 'parent'
        other.profile.save()
        client = Client()
        client.force_login(other)
        response = client.get(reverse('examens:candidats_def'))
        self.assertEqual(response.status_code, 302)
