"""
Middleware SiraScol — mode maintenance.
Les staff / superuser / admin / directeur passent toujours.
"""
from django.shortcuts import redirect, render


class ForcePasswordChangeMiddleware:
    """Bloque l'accès à l'application tant que le mot de passe initial n'a pas été changé."""

    # L'admin Django n'est PAS exempté : un compte avec mot de passe initial
    # ne doit pas pouvoir y accéder avant de l'avoir changé.
    EXEMPT_PREFIXES = (
        '/accounts/', '/static/', '/media/', '/health',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path or '/'
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            profile = getattr(user, 'profile', None)
            if profile and profile.must_change_password:
                if not any(path.startswith(p) for p in self.EXEMPT_PREFIXES):
                    return redirect('accounts:force_password_change')
        return self.get_response(request)


class TenantContextMiddleware:
    """Résout l'établissement courant et protège les espaces scolaires.

    Mission 02 : contexte et contrôle d'accès uniquement. Aucune donnée métier
    n'est encore filtrée par tenant (mission 03).
    """

    EXEMPT_PREFIXES = (
        '/accounts/', '/admin/', '/static/', '/media/', '/health',
        '/etablissements/', '/configuration/plateforme/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from core.models import Establishment
        from core.tenant_context import (
            clear_session, is_platform_admin, resolve_from_session, set_current_establishment,
        )

        request.tenant = None
        request.membership = None
        set_current_establishment(None)

        has_establishments = Establishment.objects.exists()
        if has_establishments and getattr(request.user, 'is_authenticated', False):
            establishment, membership = resolve_from_session(request)
            if establishment:
                request.tenant = establishment
                request.membership = membership
                set_current_establishment(establishment)

        path = request.path or '/'
        if (has_establishments
                and getattr(request.user, 'is_authenticated', False)
                and not is_platform_admin(request.user)
                and request.tenant is None
                and not any(path.startswith(prefix) for prefix in self.EXEMPT_PREFIXES)):
            clear_session(request)
            return redirect('core:tenant_select')

        return self.get_response(request)


class MaintenanceModeMiddleware:
    """
    Si SchoolSettings.maintenance_mode est actif, toutes les pages
    affichent l'écran de maintenance sauf pour les comptes staff.
    """

    ALLOWED_PREFIXES = (
        '/admin/',
        '/static/',
        '/media/',
        '/accounts/login',
        '/accounts/logout',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path or '/'
        if any(path.startswith(p) for p in self.ALLOWED_PREFIXES):
            return self.get_response(request)

        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            if user.is_superuser or user.is_staff:
                return self.get_response(request)
            # Rôles direction
            role = getattr(user, 'role', None) or ''
            if role in ('admin', 'directeur', 'administrator'):
                return self.get_response(request)
            # Profil linked
            try:
                from core.permissions import get_role
                if get_role(user) in ('admin', 'directeur'):
                    return self.get_response(request)
            except Exception:
                pass

        # Vérifier le flag
        try:
            from core.models import SchoolSettings
            school = SchoolSettings.get_solo()
            if school and school.maintenance_mode:
                return render(
                    request,
                    'maintenance.html',
                    {
                        'school': school,
                        'message': getattr(school, 'footer_text', '') or (
                            'SiraScol est temporairement en maintenance. '
                            'Merci de réessayer dans quelques minutes.'
                        ),
                    },
                    status=503,
                )
        except Exception:
            pass

        return self.get_response(request)
