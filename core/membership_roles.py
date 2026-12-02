# -*- coding: utf-8 -*-
"""Service centralisé des responsabilités d'appartenance (03c-1b).

``Membership.role`` reste la source de vérité du rôle principal pour la
compatibilité ; ``MembershipRole`` porte les responsabilités supplémentaires.
Toute écriture passe par ce module afin d'éviter les doubles écritures.
"""
from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import Membership, MembershipRole

ROLE_CHOICES = dict(Membership.ROLE_CHOICES)


def _check_role(role):
    if role not in ROLE_CHOICES:
        raise ValidationError(f'Rôle invalide : {role!r}')


def create_membership(user, establishment, role, is_active=True, extra_permissions=None):
    """Crée une appartenance et son rôle principal (transaction unique)."""
    _check_role(role)
    with transaction.atomic():
        membership = Membership.objects.create(
            user=user, establishment=establishment, role=role,
            is_active=is_active,
            extra_permissions=extra_permissions or [],
        )
        MembershipRole.objects.create(
            membership=membership, role=role, is_primary=True
        )
        return membership


def roles_for(membership):
    return MembershipRole.objects.filter(membership=membership)


def add_role(membership, role, is_primary=False):
    """Ajoute une responsabilité ; la définit comme principale si demandé."""
    _check_role(role)
    with transaction.atomic():
        if is_primary:
            roles_for(membership).filter(is_primary=True).update(is_primary=False)
        item, _ = MembershipRole.objects.get_or_create(
            membership=membership, role=role,
            defaults={'is_primary': is_primary},
        )
        if is_primary and not item.is_primary:
            item.is_primary = True
            item.save(update_fields=['is_primary'])
        if is_primary and membership.role != role:
            membership.role = role
            membership.save(update_fields=['role', 'updated_at'])
        return item


def set_primary_role(membership, role):
    """Définit le rôle principal et synchronise ``Membership.role``."""
    return add_role(membership, role, is_primary=True)


def remove_role(membership, role):
    """Retire une responsabilité ; refuse de retirer l'unique rôle principal."""
    with transaction.atomic():
        item = roles_for(membership).filter(role=role).first()
        if not item:
            return False
        if item.is_primary and roles_for(membership).count() == 1:
            raise ValidationError('Une appartenance doit conserver un rôle principal.')
        was_primary = item.is_primary
        item.delete()
        if was_primary:
            replacement = roles_for(membership).order_by('role').first()
            replacement.is_primary = True
            replacement.save(update_fields=['is_primary'])
            if membership.role != replacement.role:
                membership.role = replacement.role
                membership.save(update_fields=['role', 'updated_at'])
        return True


def sync_membership_role(membership):
    """Crée/réaligne le rôle principal à partir de ``Membership.role``."""
    _check_role(membership.role)
    with transaction.atomic():
        roles_for(membership).filter(is_primary=True).update(is_primary=False)
        item, _ = MembershipRole.objects.get_or_create(
            membership=membership, role=membership.role,
            defaults={'is_primary': True},
        )
        if not item.is_primary:
            item.is_primary = True
            item.save(update_fields=['is_primary'])
        return item


def backfill_membership_roles(apps, using='default'):
    """Migration 03c-1b : un rôle principal par appartenance existante."""
    MembershipModel = apps.get_model('core', 'Membership')
    RoleModel = apps.get_model('core', 'MembershipRole')
    with transaction.atomic(using=using):
        for membership in MembershipModel.objects.using(using).all():
            RoleModel.objects.using(using).get_or_create(
                membership=membership, role=membership.role,
                defaults={'is_primary': True},
            )
