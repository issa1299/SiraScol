# -*- coding: utf-8 -*-
"""Tests de sécurité et de configuration (régression)."""
import re
from io import StringIO

from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.core.management import call_command, CommandError
from django.db import IntegrityError, transaction
from django.utils.text import slugify

from core.account_sync import _slug, ensure_user_for_parent
from core.migration_guards import check_no_duplicate_users
from core.membership_roles import (
    add_role, backfill_membership_roles, create_membership, roles_for,
    sync_membership_role,
)
from core.models import Establishment, Membership, MembershipRole, Notification, SchoolSettings
from core.tenant_backfill import (
    backfill_legacy_establishment, find_historical_establishment,
    unbackfill_legacy_establishment,
)
from core.permissions import (
    get_linked_parent, get_linked_student, get_linked_teacher,
    get_parent_students, get_teacher_classrooms,
)
from core.tenant_context import is_platform_admin
from core.validators import validate_upload
from academics.models import (
    AcademicYear, ClassRoom, Cycle, Level, Subject, SubjectAssignment,
)
from examens.models import ExamSession
from finance.models import FeeType
from students.models import Parent, ParentStudent, Student
from teachers.models import Teacher


class UploadValidatorTests(TestCase):
    class _File:
        def __init__(self, name, size):
            self.name = name
            self.size = size

    def test_rejects_executable_extension(self):
        with self.assertRaises(ValidationError):
            validate_upload(self._File('evil.exe', 100))

    def test_rejects_oversized_file(self):
        with self.assertRaises(ValidationError):
            validate_upload(self._File('note.pdf', 11 * 1024 * 1024))

    def test_accepts_valid_pdf(self):
        self.assertEqual(validate_upload(self._File('note.pdf', 1024)).name, 'note.pdf')


class TenantSocleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='tenant_user', password='x')
        cls.user.profile.role = 'directeur'
        cls.user.profile.save()
        cls.e1 = Establishment.objects.create(
            code='E1', slug='ecole-un', name='École Un', status='actif'
        )
        cls.e2 = Establishment.objects.create(
            code='E2', slug='ecole-deux', name='École Deux', status='actif'
        )
        cls.suspended = Establishment.objects.create(
            code='E3', slug='ecole-suspendue', name='École Suspendue', status='suspendu'
        )

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.user)

    def test_multiple_establishments_with_different_roles(self):
        create_membership(self.user, self.e1, 'directeur')
        create_membership(self.user, self.e2, 'enseignant')
        self.assertEqual(self.user.memberships.count(), 2)
        self.assertEqual(
            set(self.user.memberships.values_list('role', flat=True)),
            {'directeur', 'enseignant'},
        )
        html = self.client.get(reverse('core:tenant_select')).content.decode('utf8')
        self.assertIn('École Un', html)
        self.assertIn('École Deux', html)
        self.assertIn('Directeur', html)
        self.assertIn('Enseignant', html)

    def test_duplicate_membership_rejected(self):
        create_membership(self.user, self.e1, 'directeur')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Membership.objects.create(user=self.user, establishment=self.e1,
                                          role='secretaire')

    def test_choose_allowed_refused_and_suspended(self):
        create_membership(self.user, self.e1, 'directeur')
        response = self.client.get(reverse('core:tenant_choose', args=[self.e1.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session['active_establishment_id'], self.e1.pk)

        for establishment in (self.e2, self.suspended):
            response = self.client.get(reverse('core:tenant_choose', args=[establishment.pk]))
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.client.session['active_establishment_id'], self.e1.pk)

    def test_middleware_requires_tenant_then_allows(self):
        create_membership(self.user, self.e1, 'directeur')
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('core:tenant_select'), response['Location'])
        self.client.get(reverse('core:tenant_choose', args=[self.e1.pk]))
        self.assertEqual(self.client.get('/').status_code, 200)

    def test_single_membership_auto_redirect(self):
        create_membership(self.user, self.e2, 'secretaire')
        response = self.client.get(reverse('core:tenant_select'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session['active_establishment_id'], self.e2.pk)

    def test_platform_admin_distinct_from_director(self):
        superuser = User.objects.create_superuser(username='platform_admin', password='x',
                                                  email='admin@example.com')
        self.assertTrue(is_platform_admin(superuser))
        self.assertFalse(is_platform_admin(self.user))
        self.assertEqual(Membership.objects.filter(user=superuser).count(), 0)
        client = Client()
        client.force_login(superuser)
        self.assertEqual(client.get('/').status_code, 200)


class TenantProfileConversionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Establishment.objects.create(code='C-A', slug='conv-a', name='École A', status='actif')
        cls.b = Establishment.objects.create(code='C-B', slug='conv-b', name='École B', status='actif')
        cls.user = User.objects.create_user(username='multi_profiles', password='x')

    def _student(self, establishment, suffix=''):
        return Student.objects.create(
            user=self.user, establishment=establishment,
            first_name='Élève' + suffix, last_name='Test', gender='M',
            enrollment_date='2026-09-01',
        )

    def _parent(self, establishment):
        return Parent.objects.create(
            user=self.user, establishment=establishment,
            first_name='Parent', last_name='Test', phone='76 00 00 00 77',
        )

    def test_student_and_parent_same_user_same_establishment(self):
        student = self._student(self.a)
        parent = self._parent(self.a)
        self.assertEqual(student.user_id, parent.user_id)
        self.assertEqual(student.establishment_id, parent.establishment_id)
        self.assertEqual(self.user.students.count(), 1)
        self.assertEqual(self.user.parents.count(), 1)

    def test_teacher_and_parent_same_user_same_establishment(self):
        parent = self._parent(self.a)
        teacher = Teacher.objects.create(
            user=self.user, establishment=self.a, matricule='CONV-T1',
            first_name='Prof', last_name='Test', gender='M',
        )
        self.assertEqual(parent.user_id, teacher.user_id)
        self.assertEqual(self.user.teachers.count(), 1)
        self.assertEqual(self.user.parents.count(), 1)

    def test_same_profile_type_in_two_establishments(self):
        a = self._student(self.a, 'A')
        b = self._student(self.b, 'B')
        self.assertEqual(a.user_id, b.user_id)
        self.assertEqual(self.user.students.count(), 2)

    def test_duplicate_same_type_same_establishment_rejected(self):
        self._student(self.a)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Student.objects.create(
                    user=self.user, establishment=self.a,
                    first_name='Doublon', last_name='Test', gender='F',
                    enrollment_date='2026-09-01',
                )

    def test_legacy_associations_preserved(self):
        student = self._student(self.a)
        student.refresh_from_db()
        self.assertEqual(student.user, self.user)
        self.assertEqual(student.establishment, self.a)

    def test_tenant_helpers_with_multiple_profiles(self):
        a = self._student(self.a, 'A')
        b = self._student(self.b, 'B')
        self.assertEqual(get_linked_student(self.user, self.a).pk, a.pk)
        self.assertEqual(get_linked_student(self.user, self.b).pk, b.pk)
        self.assertIsNone(get_linked_student(self.user, Establishment.objects.create(
            code='C-C', slug='conv-c', name='École C', status='actif'
        )))
        with self.assertRaises(PermissionDenied):
            get_linked_student(self.user)

    def test_cross_establishment_access_refused(self):
        self._student(self.a)
        self.assertIsNone(get_linked_student(self.user, self.b))
        self.assertEqual(set(get_parent_students(self.user, self.a).values_list('id', flat=True)), set())
        self._parent(self.b)
        self.assertEqual(set(get_parent_students(self.user, self.a).values_list('id', flat=True)), set())

    def test_rollback_guard_rejects_global_duplicates(self):
        check_no_duplicate_users(apps, 'students', 'Student')
        self._student(self.a)
        self._student(self.b)
        with self.assertRaises(CommandError):
            check_no_duplicate_users(apps, 'students', 'Student')


class MembershipRolesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='roles_user', password='x')
        cls.a = Establishment.objects.create(code='R-A', slug='roles-a', name='École A', status='actif')
        cls.b = Establishment.objects.create(code='R-B', slug='roles-b', name='École B', status='actif')

    def test_create_membership_sets_primary_role(self):
        membership = create_membership(self.user, self.a, 'directeur')
        self.assertEqual(membership.role, 'directeur')
        self.assertEqual(roles_for(membership).count(), 1)
        role = roles_for(membership).get()
        self.assertEqual(role.role, 'directeur')
        self.assertTrue(role.is_primary)

    def test_add_secondary_role_keeps_membership_role_compatible(self):
        membership = create_membership(self.user, self.a, 'directeur')
        add_role(membership, 'enseignant')
        self.assertEqual(roles_for(membership).count(), 2)
        self.assertEqual(membership.role, 'directeur')
        self.assertEqual(roles_for(membership).filter(is_primary=True).count(), 1)

    def test_duplicate_role_is_rejected(self):
        membership = create_membership(self.user, self.a, 'directeur')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MembershipRole.objects.create(membership=membership, role='directeur')

    def test_two_primary_roles_are_rejected(self):
        membership = create_membership(self.user, self.a, 'directeur')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MembershipRole.objects.create(
                    membership=membership, role='enseignant', is_primary=True
                )

    def test_set_primary_role_synchronises_membership(self):
        membership = create_membership(self.user, self.a, 'directeur')
        from core.membership_roles import set_primary_role
        set_primary_role(membership, 'secretaire')
        membership.refresh_from_db()
        self.assertEqual(membership.role, 'secretaire')
        self.assertEqual(roles_for(membership).filter(is_primary=True).get().role, 'secretaire')
        self.assertEqual(roles_for(membership).count(), 2)

    def test_sync_repairs_legacy_role_change(self):
        membership = create_membership(self.user, self.a, 'directeur')
        membership.role = 'enseignant'
        membership.save(update_fields=['role'])
        sync_membership_role(membership)
        self.assertEqual(roles_for(membership).filter(is_primary=True).get().role, 'enseignant')
        self.assertEqual(roles_for(membership).filter(is_primary=True).count(), 1)

    def test_roles_are_isolated_between_establishments(self):
        m_a = create_membership(self.user, self.a, 'directeur')
        m_b = create_membership(self.user, self.b, 'enseignant')
        self.assertEqual({r.role for r in roles_for(m_a)}, {'directeur'})
        self.assertEqual({r.role for r in roles_for(m_b)}, {'enseignant'})
        self.assertEqual(m_a.role, 'directeur')
        self.assertEqual(m_b.role, 'enseignant')

    def test_backfill_creates_one_primary_role_per_membership(self):
        membership = Membership.objects.create(user=self.user, establishment=self.a,
                                                role='comptable')
        self.assertEqual(roles_for(membership).count(), 0)
        backfill_membership_roles(apps)
        self.assertEqual(roles_for(membership).count(), 1)
        self.assertTrue(roles_for(membership).get().is_primary)
        self.assertEqual(membership.role, 'comptable')


class TenantAwareHelpersTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Establishment.objects.create(code='H-A', slug='ecole-a', name='École A', status='actif')
        cls.b = Establishment.objects.create(code='H-B', slug='ecole-b', name='École B', status='actif')
        cls.cycle = Cycle.objects.first() or Cycle.objects.create(
            name='Test SaaS', code='test-saas', order=99
        )
        cls.level = Level.objects.filter(name='6ème année').first() or Level.objects.create(
            name='6ème année', cycle=cls.cycle, order=6
        )
        cls.subject = Subject.objects.first() or Subject.objects.create(
            name='Maths', code='MATH-AUDIT'
        )
        cls.year_a = AcademicYear.objects.create(name='2026-2027 A', establishment=cls.a)
        cls.year_b = AcademicYear.objects.create(name='2026-2027 B', establishment=cls.b)
        cls.user = User.objects.create_user(username='helper_user', password='x')
        cls.user.profile.role = 'parent'
        cls.user.profile.save()
        cls.student_a = Student.objects.create(
            first_name='A', last_name='Élève', gender='M',
            enrollment_date='2026-09-01', establishment=cls.a,
        )
        cls.student_b = Student.objects.create(
            first_name='B', last_name='Élève', gender='F',
            enrollment_date='2026-09-01', establishment=cls.b,
        )
        cls.parent = Parent.objects.create(
            user=cls.user, first_name='Parent', last_name='Test',
            phone='76 00 00 00 10', establishment=cls.a,
        )
        ParentStudent.objects.create(parent=cls.parent, student=cls.student_a, is_primary=True)
        ParentStudent.objects.create(parent=cls.parent, student=cls.student_b, is_primary=False)
        cls.room_a = ClassRoom.objects.create(
            name='6ème A', level=cls.level, academic_year=cls.year_a,
        )
        cls.room_b = ClassRoom.objects.create(
            name='6ème B', level=cls.room_a.level, academic_year=cls.year_b,
        )
        cls.teacher_user = User.objects.create_user(username='teacher_helper', password='x')
        cls.teacher = Teacher.objects.create(
            user=cls.teacher_user, matricule='T-HELP', first_name='Prof',
            last_name='Test', gender='M', establishment=cls.a,
        )
        SubjectAssignment.objects.create(
            teacher=cls.teacher, subject=cls.subject,
            classroom=cls.room_a, hours_per_week=2,
        )
        SubjectAssignment.objects.create(
            teacher=cls.teacher, subject=cls.subject,
            classroom=cls.room_b, hours_per_week=2,
        )

    def test_linked_profiles_are_strictly_tenant_scoped(self):
        self.assertEqual(get_linked_parent(self.user, self.a), self.parent)
        self.assertIsNone(get_linked_parent(self.user, self.b))
        self.assertIsNone(get_linked_student(self.user, self.a))
        self.assertEqual(get_linked_teacher(self.teacher_user, self.a), self.teacher)
        self.assertIsNone(get_linked_teacher(self.teacher_user, self.b))

    def test_single_fiche_keeps_legacy_behaviour(self):
        self.assertEqual(get_linked_parent(self.user), self.parent)
        self.assertEqual(get_linked_teacher(self.teacher_user), self.teacher)

    def test_ambiguous_call_without_establishment_is_refused(self):
        fake_rows = [SimpleNamespace(pk=1), SimpleNamespace(pk=2)]

        class FakeManager:
            def filter(self, **kwargs):
                return self

            def __iter__(self):
                return iter(fake_rows)

            def __getitem__(self, item):
                return fake_rows[item]

            def first(self):
                return fake_rows[0]

        fake_model = SimpleNamespace(objects=FakeManager())
        with patch('core.permissions._profile_model', return_value=fake_model):
            with self.assertRaises(PermissionDenied):
                get_linked_parent(self.user)

    def test_two_profiles_for_same_user_resolve_by_establishment(self):
        est_a, est_b = self.a, self.b
        a = SimpleNamespace(pk='A')
        b = SimpleNamespace(pk='B')

        class FakeManager:
            def filter(self, user=None, establishment=None):
                self.establishment = establishment
                return self

            def first(self):
                return a if self.establishment == est_a else b if self.establishment == est_b else None

        fake_model = SimpleNamespace(objects=FakeManager())
        with patch('core.permissions._profile_model', return_value=fake_model):
            self.assertIs(get_linked_student(self.user, self.a), a)
            self.assertIs(get_linked_student(self.user, self.b), b)
            self.assertIsNone(get_linked_student(self.user, Establishment.objects.create(
                code='H-C', slug='ecole-c', name='École C', status='actif'
            )))

    def test_parent_students_and_teacher_classrooms_are_filtered(self):
        ids_a = set(get_parent_students(self.user, self.a).values_list('id', flat=True))
        self.assertIn(self.student_a.pk, ids_a)
        self.assertNotIn(self.student_b.pk, ids_a)
        self.assertEqual(set(get_parent_students(self.user, self.b).values_list('id', flat=True)), set())

        secretaire = User.objects.create_user(username='secretary_helper', password='x')
        secretaire.profile.role = 'secretaire'
        secretaire.profile.save()
        from core.access import filter_students_for_user
        ids_b = set(filter_students_for_user(secretaire, None, self.b).values_list('id', flat=True))
        self.assertIn(self.student_b.pk, ids_b)
        self.assertNotIn(self.student_a.pk, ids_b)

        rooms_a = set(get_teacher_classrooms(self.teacher_user, self.a).values_list('id', flat=True))
        rooms_b = set(get_teacher_classrooms(self.teacher_user, self.b).values_list('id', flat=True))
        self.assertIn(self.room_a.pk, rooms_a)
        self.assertNotIn(self.room_b.pk, rooms_a)
        self.assertEqual(rooms_b, set())


class Tenant03aBackfillTests(TestCase):
    SCHOOL_NAME = 'Lycée Backfill Test'

    @classmethod
    def setUpTestData(cls):
        cls.school = SchoolSettings.get_solo()
        cls.school.name = cls.SCHOOL_NAME
        cls.school.save()
        cls.establishment = Establishment.objects.create(
            code='BACKFILL-TEST', slug=slugify(cls.SCHOOL_NAME)[:80],
            name=cls.SCHOOL_NAME, status='actif',
        )
        cls.user = User.objects.create_user(username='backfill_user', password='x')
        cls.year = AcademicYear.objects.create(name='2020-2021 Backfill')
        cls.student = Student.objects.create(
            first_name='Elève', last_name='Test', gender='M',
            enrollment_date='2020-09-01',
        )
        cls.parent = Parent.objects.create(
            first_name='Parent', last_name='Test', phone='76 00 00 00 01'
        )
        cls.teacher = Teacher.objects.create(
            matricule='BF-001', first_name='Prof', last_name='Test', gender='M'
        )
        cls.fee = FeeType.objects.create(name='Frais Backfill')
        cls.session = ExamSession.objects.create(
            type='def', academic_year=cls.year, date='2021-06-01'
        )
        cls.school_notification = Notification.objects.create(
            user=cls.user, title='Note scolaire', category='note'
        )
        cls.platform_notification = Notification.objects.create(
            user=cls.user, title='Maintenance plateforme', category='plateforme'
        )
        cls.models = (
            cls.year, cls.student, cls.parent, cls.teacher,
            cls.fee, cls.session, cls.school_notification,
        )

    def test_fk_fields_exist_on_all_seven_models(self):
        from academics.models import AcademicYear
        from examens.models import ExamSession
        from finance.models import FeeType
        from students.models import Parent, Student
        from teachers.models import Teacher

        for model in (AcademicYear, Student, Parent, Teacher, FeeType,
                      ExamSession, Notification):
            field = model._meta.get_field('establishment')
            self.assertEqual(field.related_model, Establishment)
            self.assertTrue(field.null)
            self.assertTrue(field.blank)
            self.assertTrue(field.db_index)

    def test_historical_establishment_found_without_hardcoded_id(self):
        found = find_historical_establishment(apps)
        self.assertEqual(found.pk, self.establishment.pk)
        self.establishment.delete()
        with self.assertRaises(RuntimeError):
            find_historical_establishment(apps)

    def test_ambiguous_establishment_is_rejected(self):
        Establishment.objects.create(
            code='BACKFILL-AMBIGU', slug='autre-slug', name=self.SCHOOL_NAME
        )
        with self.assertRaises(RuntimeError):
            find_historical_establishment(apps)

    def test_backfill_attaches_business_data_and_preserves_counts(self):
        before = [type(obj).objects.count() for obj in self.models]
        backfill_legacy_establishment(apps)
        for obj in self.models:
            obj.refresh_from_db()
            self.assertEqual(obj.establishment_id, self.establishment.pk)
        self.platform_notification.refresh_from_db()
        self.assertIsNone(self.platform_notification.establishment_id)
        self.assertEqual([type(obj).objects.count() for obj in self.models], before)

        # Idempotence : aucun doublon, aucun changement supplémentaire.
        backfill_legacy_establishment(apps)
        self.assertEqual([type(obj).objects.count() for obj in self.models], before)

    def test_failed_backfill_leaves_no_partial_data(self):
        Establishment.objects.create(
            code='BACKFILL-AMBIGU2', slug='autre-slug-2', name=self.SCHOOL_NAME
        )
        with self.assertRaises(RuntimeError):
            backfill_legacy_establishment(apps)
        for obj in self.models:
            obj.refresh_from_db()
            self.assertIsNone(obj.establishment_id)

    def test_reverse_backfill_keeps_all_rows(self):
        backfill_legacy_establishment(apps)
        before = [type(obj).objects.count() for obj in self.models]
        unbackfill_legacy_establishment(apps)
        for obj in self.models:
            obj.refresh_from_db()
            self.assertIsNone(obj.establishment_id)
        self.assertEqual([type(obj).objects.count() for obj in self.models], before)


class PrepareLegacyRoleTests(TestCase):
    def test_command_apply_creates_primary_membership_role(self):
        school = SchoolSettings.get_solo()
        school.name = 'Commande Test'
        school.save()
        user = User.objects.create_user(username='cmd_user', password='x')
        user.profile.role = 'secretaire'
        user.profile.save()

        # Simulation : aucune écriture.
        call_command('prepare_legacy_establishment')
        self.assertEqual(Establishment.objects.count(), 0)
        self.assertEqual(Membership.objects.count(), 0)
        self.assertEqual(MembershipRole.objects.count(), 0)

        call_command('prepare_legacy_establishment', apply=True)
        self.assertEqual(Establishment.objects.count(), 1)
        membership = Membership.objects.get(user=user)
        self.assertEqual(membership.role, 'secretaire')
        role = MembershipRole.objects.get(membership=membership)
        self.assertEqual(role.role, 'secretaire')
        self.assertTrue(role.is_primary)


class PrepareLegacyEstablishmentTests(TestCase):
    def test_inactive_and_superusers_are_never_proposed(self):
        active = User.objects.create_user(username='legacy_dir', password='x')
        active.profile.role = 'directeur'
        active.profile.save()

        inactive = User.objects.create_user(username='legacy_off', password='x')
        inactive.is_active = False
        inactive.save()
        inactive.profile.role = 'directeur'
        inactive.profile.save()

        superuser = User.objects.create_superuser(
            username='legacy_super', password='x', email='super@example.com'
        )
        superuser.profile.role = 'directeur'
        superuser.profile.save()

        teacher = User.objects.create_user(username='legacy_teacher', password='x')
        teacher.profile.role = 'enseignant'
        teacher.profile.save()

        output = StringIO()
        call_command('prepare_legacy_establishment', stdout=output)
        text = output.getvalue()

        self.assertIn('legacy_dir → directeur', text)
        self.assertNotIn('legacy_off', text)
        self.assertNotIn('legacy_super', text)
        self.assertIn('enseignant sans fiche liée', text)
        self.assertIn('Utilisateurs exclus', text)
        self.assertEqual(Establishment.objects.count(), 0)
        self.assertEqual(Membership.objects.count(), 0)


class PrepareLegacyNoDuplicatesTests(TestCase):
    def test_preview_lists_each_user_once(self):
        for suffix in ('1', '2', '3'):
            user = User.objects.create_user(username=f'bintou.bah{suffix}', password='x')
            user.profile.role = 'parent'
            user.profile.save()
            Parent.objects.create(
                user=user, first_name='Bintou', last_name='Bah',
                phone=f'76 00 00 00 {suffix}',
            )

        output = StringIO()
        call_command('prepare_legacy_establishment', stdout=output)
        lines = [
            line.strip()[2:].split(' → ')[0]
            for line in output.getvalue().splitlines()
            if line.strip().startswith('+ ')
        ]
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(set(lines)), 3)
        for suffix in ('1', '2', '3'):
            self.assertEqual(lines.count(f'bintou.bah{suffix}'), 1)
        self.assertEqual(Establishment.objects.count(), 0)
        self.assertEqual(Membership.objects.count(), 0)


class LegacyNoTenantTests(TestCase):
    def test_legacy_access_when_no_establishment_exists(self):
        user = User.objects.create_user(username='legacy_user', password='x')
        user.profile.role = 'directeur'
        user.profile.save()
        client = Client()
        client.force_login(user)
        self.assertEqual(client.get('/').status_code, 200)


class SidebarActiveTests(TestCase):
    def test_exam_dashboard_has_single_active_sidebar_item(self):
        user = User.objects.create_user(username='sidebar_dir', password='x')
        user.profile.role = 'directeur'
        user.profile.save()
        client = Client()
        client.force_login(user)
        html = client.get('/examens/').content.decode('utf8')
        actives = re.findall(r'class="nav-link[^"]*active[^"]*"', html)
        self.assertEqual(len(actives), 1)
        self.assertIn('Examens nationaux', html)

    def test_assessment_types_template_comments_are_hidden(self):
        user = User.objects.create_user(username='config_dir', password='x')
        user.profile.role = 'directeur'
        user.profile.save()
        client = Client()
        client.force_login(user)
        html = client.get('/configuration/types-evaluation/').content.decode('utf8')
        self.assertNotIn('MODAL —', html)
        self.assertNotIn('{#', html)


class ParentUsernameTests(TestCase):
    def test_new_parent_identifier_is_name_not_phone(self):
        from students.models import Parent

        parent = Parent.objects.create(
            first_name='Bintou', last_name='Bah', phone='76 11 22 33 44'
        )
        user, _, _ = ensure_user_for_parent(parent)
        parent.refresh_from_db()
        self.assertEqual(user.username, 'bintou.bah')
        self.assertTrue(user.check_password('bintou.bah'))

    def test_fix_command_migrates_phone_usernames(self):
        from django.core.management import call_command
        from students.models import Parent

        parent = Parent.objects.create(
            first_name='Bintou', last_name='Bah', phone='76 11 22 33 44'
        )
        user, _, _ = ensure_user_for_parent(parent)
        user.username = _slug(parent.phone)
        user.set_password(parent.phone)
        user.save()

        call_command('fix_parent_usernames')

        user.refresh_from_db()
        self.assertEqual(user.username, 'bintou.bah')
        self.assertTrue(user.check_password('bintou.bah'))


class PermissionMatrixTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.parent = User.objects.create_user(username='test_parent', password='x')
        cls.parent.profile.role = 'parent'
        cls.parent.profile.save()
        cls.secretaire = User.objects.create_user(username='test_sec_user', password='x')
        cls.secretaire.profile.role = 'secretaire'
        cls.secretaire.profile.save()

    def test_parent_denied_global_settings_and_parent_directory(self):
        c = Client(); c.force_login(self.parent)
        for name in ('core:set_year', 'students:parent_list', 'students:cards_home',
                     'grades:saisie_classe', 'attendance:scan'):
            self.assertEqual(c.get(reverse(name)).status_code, 302, name)

    def test_secretary_allowed_parent_directory_but_not_finance(self):
        c = Client(); c.force_login(self.secretaire)
        self.assertEqual(c.get(reverse('students:parent_list')).status_code, 200)
        self.assertEqual(c.get(reverse('finance:classes')).status_code, 302)

    def test_logout_requires_post(self):
        c = Client(); c.force_login(self.parent)
        self.assertEqual(c.get(reverse('accounts:logout')).status_code, 405)
        self.assertEqual(c.post(reverse('accounts:logout')).status_code, 302)

    def test_shared_enrollment_stays_in_current_space(self):
        from datetime import date
        from students.models import Student
        from academics.models import AcademicYear, ClassRoom, Cycle, Level

        year = AcademicYear.objects.create(name='TEST-SPACE-2026')
        cycle = Cycle.objects.create(name='Test', code='test-space', order=99)
        level = Level.objects.create(name='Test', cycle=cycle, order=99)
        classroom = ClassRoom.objects.create(name='Test A', level=level, academic_year=year)
        student = Student.objects.create(
            first_name='Espace', last_name='Test', gender='M',
            date_of_birth=date(2012, 1, 1), enrollment_date=date.today(),
        )
        payload = {
            'student': student.pk,
            'classroom': classroom.pk,
            'academic_year': year.pk,
        }

        # Directeur : interface administration et retour vers son tableau de bord.
        directeur = User.objects.create_user(username='test_dir_space', password='x')
        directeur.profile.role = 'directeur'
        directeur.profile.save()
        c = Client(); c.force_login(directeur)
        response = c.get(reverse('students:enroll_existing'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf8')
        self.assertIn('Gestion des élèves', html)
        self.assertNotIn('Espace Secrétaire', html)
        response = c.post(reverse('students:enroll_existing'), payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')

        # Secrétaire : interface secrétariat et retour vers ses inscriptions.
        c2 = Client(); c2.force_login(self.secretaire)
        response = c2.get(reverse('students:enroll_existing'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf8')
        self.assertIn('Secrétariat', html)
        response = c2.post(reverse('students:enroll_existing'), payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('secretariat:inscriptions'))

    def test_each_role_dashboard_stays_in_own_portal(self):
        expected = {
            'directeur': (200, None),
            'secretaire': (302, '/mon-espace-secretaire/'),
            'comptable': (302, '/mon-espace-comptable/'),
            'enseignant': (302, '/mon-espace-prof/'),
            'surveillant': (302, '/mon-espace-surveillant/'),
            'parent': (302, '/mon-espace-parent/'),
            'eleve': (302, '/mon-espace/'),
        }
        for role, (status, location) in expected.items():
            user = User.objects.create_user(username=f'space_{role}', password='x')
            user.profile.role = role
            user.profile.save()
            c = Client(); c.force_login(user)
            response = c.get('/')
            self.assertEqual(response.status_code, status, role)
            if location:
                self.assertEqual(response['Location'], location, role)

    def test_teacher_password_initial_requires_change(self):
        from core.account_sync import ensure_user_for_teacher
        from teachers.models import Teacher
        t = Teacher.objects.create(
            matricule='TEST-T-999', first_name='Test', last_name='Prof', gender='M',
        )
        from accounts.models import Profile
        user, _created, _ = ensure_user_for_teacher(t)
        self.assertIsNotNone(user)
        profile = Profile.objects.get(user=user)
        profile.refresh_from_db()
        self.assertTrue(profile.must_change_password)
