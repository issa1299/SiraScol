# -*- coding: utf-8 -*-
"""Contexte de l'établissement courant (socle SaaS, mission 02).

Ce module ne filtre PAS encore les données métier : il fournit seulement
``request.tenant``, la vérification d'appartenance et l'établissement actif
en session. L'isolation des tables arrivera en mission 03.
"""
import threading

SESSION_KEY = 'active_establishment_id'

_local = threading.local()


def get_current_establishment():
    return getattr(_local, 'establishment', None)


def set_current_establishment(establishment):
    _local.establishment = establishment


def is_platform_admin(user):
    """Administration de la plateforme : compte Django superutilisateur.

    Un directeur d'établissement n'est PAS un superutilisateur et n'obtient
    aucun droit plateforme automatiquement.
    """
    return bool(user and getattr(user, 'is_authenticated', False) and user.is_superuser)


def available_memberships(user):
    """Appartenances utilisables : compte actif, membre actif, établissement actif."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    from core.models import Membership
    return (Membership.objects
            .filter(user=user, is_active=True, establishment__status='actif')
            .select_related('establishment')
            .order_by('establishment__name'))


def resolve_from_session(request):
    """Retourne (establishment, membership) validés depuis la session, sinon (None, None)."""
    if not request or not getattr(request.user, 'is_authenticated', False):
        return None, None
    establishment_id = request.session.get(SESSION_KEY)
    if not establishment_id:
        return None, None
    memberships = available_memberships(request.user)
    if memberships is None:
        return None, None
    membership = memberships.filter(establishment_id=establishment_id).first()
    if not membership:
        clear_session(request)
        return None, None
    return membership.establishment, membership


def clear_session(request):
    if request and SESSION_KEY in request.session:
        del request.session[SESSION_KEY]
        request.session.modified = True


def has_legacy_access(user):
    """Compatibilité : tant qu'aucun établissement n'existe, garder le comportement actuel.

    Évite de casser les utilisateurs et les tests existants avant la mission 03.
    """
    from core.models import Establishment
    return not Establishment.objects.exists() and bool(
        user and getattr(user, 'is_authenticated', False)
    )


def tenant_context(request):
    """Context processor : expose le tenant et les établissements disponibles."""
    from core.models import Establishment
    user = getattr(request, 'user', None)
    memberships = available_memberships(user) if user and user.is_authenticated else None
    return {
        'tenant': getattr(request, 'tenant', None),
        'tenant_memberships': list(memberships) if memberships is not None else [],
        'platform_admin': is_platform_admin(user),
        'tenant_selection_required': (
            Establishment.objects.exists()
            and bool(user and user.is_authenticated)
            and not is_platform_admin(user)
            and getattr(request, 'tenant', None) is None
        ),
    }
