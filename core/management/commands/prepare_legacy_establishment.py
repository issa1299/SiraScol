# -*- coding: utf-8 -*-
"""Prépare le rattachement de l'établissement historique (mission 02).

Par défaut : `--dry-run` (aucune écriture). Avec `--apply` : crée UN seul
établissement à partir de SchoolSettings et des appartenances vérifiées
(rôle Profile + relation existante pour parent/élève/enseignant).

Aucune donnée métier existante n'est modifiée. Les superutilisateurs ne
reçoivent pas d'appartenance (administration plateforme distincte).
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from core.membership_roles import create_membership
from core.models import Establishment, Membership
from core.models import SchoolSettings
from students.models import Parent, Student
from teachers.models import Teacher


class Command(BaseCommand):
    help = 'Prépare un établissement historique unique et ses appartenances vérifiées'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Crée réellement les enregistrements (défaut : simulation)')
        parser.add_argument('--code', default='', help='Code de l’établissement')

    def handle(self, *args, **options):
        if Establishment.objects.exists():
            raise CommandError('Un établissement existe déjà : aucune création (évite les doublons).')

        school = SchoolSettings.get_solo()
        name = (school.name or '').strip() or 'Établissement historique'
        code = (options['code'] or '').strip() or slugify(name)[:50] or 'etablissement-historique'
        slug = slugify(name)[:80] or 'etablissement-historique'
        establish = Establishment(
            code=code, slug=slug, name=name,
            short_name=(school.short_name or '')[:80],
            establishment_type='prive' if 'priv' in (school.establishment_status or '').lower() else 'public',
            education_level='multiple',
            address=school.address or '', city=school.city or '',
            region=school.province or school.commune or '',
            country=school.country or 'Mali', phone=school.phone or '',
            email=school.email or '', director_name=school.director_name or '',
            status='actif',
        )

        excluded_ids = set(User.objects.filter(is_superuser=True).values_list('id', flat=True))
        excluded_ids |= set(User.objects.filter(is_active=False).values_list('id', flat=True))

        roles = dict(Membership.ROLE_CHOICES)
        planned = []
        skipped = []
        for user in User.objects.filter(is_superuser=False, is_active=True).select_related('profile'):
            role = getattr(getattr(user, 'profile', None), 'role', '') or ''
            if role == 'admin':
                role = 'directeur'
            if role not in roles:
                skipped.append(f'{user.username} (rôle {role or "absent"})')
                continue
            if role == 'parent' and not Parent.objects.filter(user=user).exists():
                skipped.append(f'{user.username} (parent sans fiche liée)')
                continue
            if role == 'eleve' and not Student.objects.filter(user=user).exists():
                skipped.append(f'{user.username} (élève sans fiche liée)')
                continue
            if role == 'enseignant' and not Teacher.objects.filter(user=user).exists():
                skipped.append(f'{user.username} (enseignant sans fiche liée)')
                continue
            planned.append((user, role))

        self.stdout.write(f'Établissement : {name} ({code})')
        self.stdout.write(f'Utilisateurs exclus (superutilisateurs ou désactivés) : {len(excluded_ids)}')
        self.stdout.write(f'Appartenances à créer : {len(planned)}')
        for user, role in planned:
            self.stdout.write(f'  + {user.username} → {role}')
        for item in skipped:
            self.stdout.write(self.style.WARNING(f'  - ignoré : {item}'))

        if not options['apply']:
            self.stdout.write(self.style.WARNING('Simulation : rien écrit. Relancez avec --apply.'))
            return

        with transaction.atomic():
            establish.save()
            for user, role in planned:
                create_membership(user, establish, role)
        self.stdout.write(self.style.SUCCESS(
            f'Établissement historique créé : {establish} — {len(planned)} appartenance(s).'
        ))
