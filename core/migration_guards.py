# -*- coding: utf-8 -*-
"""Gardes de migration pour la conversion des fiches métier (03c-1c-2)."""
from django.core.management.base import CommandError
from django.db.models import Count


def check_no_duplicate_users(apps, app_label, model_name, using='default'):
    """Interdit le retour arrière si un User possède plusieurs fiches du même type.

    La contrainte (user, establishment) autorise plusieurs fiches par User dans
    des établissements différents. Restaurer un OneToOneField global écraserait
    ces associations : on refuse donc la migration inverse tant que des doublons
    globaux existent.
    """
    model = apps.get_model(app_label, model_name)
    duplicates = list(
        model.objects.using(using)
        .exclude(user_id=None)
        .values('user_id')
        .annotate(n=Count('id'))
        .filter(n__gt=1)
        .values_list('user_id', 'n')
    )
    if duplicates:
        raise CommandError(
            f'Retour arrière interrompu pour {app_label}.{model_name} : '
            f'{len(duplicates)} utilisateur(s) possèdent plusieurs fiches '
            f'(ex. user_id={duplicates[0][0]}, fiches={duplicates[0][1]}). '
            'La restauration du OneToOneField supprimerait des associations.'
        )
