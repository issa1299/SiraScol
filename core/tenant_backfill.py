# -*- coding: utf-8 -*-
"""Backfill sécurisé de l'établissement historique (Mission 03a).

L'établissement n'est jamais identifié par un ID codé en dur : il est retrouvé
par son slug unique dérivé du nom de l'école historique (SchoolSettings).
Si zéro ou plusieurs établissements correspondent, la migration s'arrête avec
une erreur explicite plutôt que de rattacher des données au mauvais tenant.
"""
from django.db import transaction
from django.db.models import Q
from django.utils.text import slugify

# Catégories de notifications strictement scolaires. Toutes les autres
# (notamment une éventuelle catégorie « plateforme ») restent non rattachées.
SCHOOL_NOTIFICATION_CATEGORIES = (
    'note', 'absence', 'annonce', 'devoir', 'emploi',
    'bulletin', 'paiement', 'info',
)

BUSINESS_MODELS = (
    'academics.AcademicYear',
    'students.Student',
    'students.Parent',
    'teachers.Teacher',
    'finance.FeeType',
    'examens.ExamSession',
    'core.Notification',
)


def find_historical_establishment(apps):
    """Retourne l'unique établissement historique ou lève RuntimeError."""
    Establishment = apps.get_model('core', 'Establishment')
    SchoolSettings = apps.get_model('core', 'SchoolSettings')

    school = SchoolSettings.objects.order_by('id').first()
    name = (school.name or '').strip() if school else ''
    expected_slug = slugify(name)[:80] if name else ''

    query = Q(slug=expected_slug) if expected_slug else Q(pk__isnull=True)
    if name:
        query |= Q(name=name)
    query |= Q(slug='etablissement-historique')

    candidates = list(Establishment.objects.filter(query).distinct().order_by('id'))
    if len(candidates) != 1:
        raise RuntimeError(
            'Backfill interrompu : établissement historique introuvable ou ambigu '
            f'(nom={name!r}, slug={expected_slug!r}, candidats={len(candidates)}). '
            'Vérifiez l’établissement créé par prepare_legacy_establishment.'
        )
    return candidates[0]


def pending_backfill_count(apps, using='default'):
    """Nombre de lignes historiques encore sans établissement."""
    total = 0
    for label in BUSINESS_MODELS:
        model = apps.get_model(*label.split('.'))
        qs = model.objects.using(using).filter(establishment__isnull=True)
        if label == 'core.Notification':
            qs = qs.filter(category__in=SCHOOL_NOTIFICATION_CATEGORIES)
        total += qs.count()
    return total


def backfill_legacy_establishment(apps, using='default'):
    """Rattache les données historiques à l'établissement unique (idempotent).

    Sur une base neuve ou de test sans donnée historique, il n'y a rien à
    rattacher : la migration se termine sans exiger d'établissement.
    """
    with transaction.atomic(using=using):
        if pending_backfill_count(apps, using) == 0:
            return
        establishment = find_historical_establishment(apps)
        for label in BUSINESS_MODELS:
            model = apps.get_model(*label.split('.'))
            qs = model.objects.using(using).filter(establishment__isnull=True)
            if label == 'core.Notification':
                qs = qs.filter(category__in=SCHOOL_NOTIFICATION_CATEGORIES)
            qs.update(establishment=establishment)


def unbackfill_legacy_establishment(apps, using='default'):
    """Migration inverse : retire le rattachement sans supprimer la moindre ligne."""
    with transaction.atomic(using=using):
        for label in BUSINESS_MODELS:
            model = apps.get_model(*label.split('.'))
            model.objects.using(using).filter(establishment__isnull=False).update(
                establishment=None
            )
