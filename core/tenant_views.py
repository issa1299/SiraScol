# -*- coding: utf-8 -*-
"""Sélection de l'établissement courant (socle SaaS, mission 02)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from core.models import Establishment
from core.tenant_context import (
    SESSION_KEY, available_memberships, is_platform_admin,
)


@login_required
def tenant_select(request):
    """Liste des établissements accessibles à l'utilisateur connecté."""
    memberships = available_memberships(request.user)
    if is_platform_admin(request.user):
        establishments = [
            {
                'establishment': establishment,
                'role': 'Administration de la plateforme',
                'platform': True,
            }
            for establishment in Establishment.objects.filter(status='actif')
        ]
    else:
        establishments = [
            {
                'establishment': membership.establishment,
                'role': membership.get_role_display(),
                'platform': False,
            }
            for membership in (memberships or [])
        ]
        # Un utilisateur n'appartenant qu'à un seul établissement y est dirigé
        # automatiquement ; plusieurs établissements => la page de choix reste.
        if len(establishments) == 1 and request.tenant is None:
            establishment = establishments[0]['establishment']
            request.session[SESSION_KEY] = establishment.pk
            request.session.modified = True
            messages.success(request, f'Espace « {establishment} » activé.')
            return redirect('core:dashboard')
    return render(request, 'core/tenant_select.html', {
        'establishments': establishments,
        'current': request.tenant,
        'platform_admin': is_platform_admin(request.user),
    })


@login_required
def tenant_choose(request, pk):
    """Valide puis mémorise l'établissement choisi en session."""
    establishment = get_object_or_404(Establishment, pk=pk)
    if not establishment.is_accessible:
        messages.error(request, 'Cet établissement n’est pas accessible.')
        return redirect('core:tenant_select')

    if not is_platform_admin(request.user):
        memberships = available_memberships(request.user)
        if memberships is None or not memberships.filter(
            establishment=establishment
        ).exists():
            messages.error(request, 'Vous n’avez pas accès à cet établissement.')
            return redirect('core:tenant_select')

    request.session[SESSION_KEY] = establishment.pk
    request.session.modified = True
    messages.success(request, f'Espace « {establishment} » activé.')
    return redirect('core:dashboard')
