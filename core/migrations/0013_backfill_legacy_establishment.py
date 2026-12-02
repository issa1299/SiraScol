# -*- coding: utf-8 -*-
"""Backfill de l'établissement historique (Mission 03a).

L'établissement est retrouvé par son slug, jamais par un ID codé en dur.
Aucune donnée n'est supprimée ; la migration inverse retire uniquement les
rattachements.
"""
from django.db import migrations

from core.tenant_backfill import (
    backfill_legacy_establishment,
    unbackfill_legacy_establishment,
)


def apply_backfill(apps, schema_editor):
    backfill_legacy_establishment(apps, schema_editor.connection.alias)


def revert_backfill(apps, schema_editor):
    unbackfill_legacy_establishment(apps, schema_editor.connection.alias)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0012_notification_establishment'),
        ('academics', '0005_academicyear_establishment'),
        ('students', '0005_parent_establishment_student_establishment'),
        ('teachers', '0005_teacher_establishment'),
        ('finance', '0006_feetype_establishment'),
        ('examens', '0011_examsession_establishment'),
    ]

    operations = [
        migrations.RunPython(apply_backfill, revert_backfill),
    ]
