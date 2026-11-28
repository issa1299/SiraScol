# -*- coding: utf-8 -*-
"""Examens nationaux — DEF (9ᵉ) et BAC (Terminale).

Espace distinct des inscriptions scolaires : candidats internes (élèves) ou
externes, dossiers et pièces, import depuis les classes de 9ᵉ / Terminale,
listes, statistiques, résultats et impressions.
"""
import csv
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from academics.models import AcademicYear, ClassRoom
from core.permissions import get_role, permission_required, role_required
from core.year_context import get_selected_year
from students.models import Enrollment, Student

from .forms import CandidateForm, RecipientForm, RequiredDocumentForm, SessionForm
from .models import (
    Candidate, CandidateDocument, ExamAuditLog, ExamResult, ExamSession, ListTransmission,
    Recipient, RequiredDocument, ResultHistory, ResultImport, SubjectResult,
)


def _list_url(exam_type):
    return reverse('examens:candidats_bac' if exam_type == 'bac' else 'examens:candidats_def')


def _base(request, section, **extra):
    ctx = {
        'section': section,
        'today': date.today(),
        'year': get_selected_year(request),
        'menu': [
            {'key': 'dashboard', 'label': 'Tableau de bord',
             'icon': 'fa-gauge-high', 'url': reverse('examens:dashboard')},
            {'key': 'sessions', 'label': 'Sessions',
             'icon': 'fa-calendar', 'url': reverse('examens:sessions')},
            {'key': 'candidats_def', 'label': 'Candidats DEF (9ᵉ année)',
             'icon': 'fa-user-graduate', 'url': reverse('examens:candidats_def')},
            {'key': 'candidats_bac', 'label': 'Candidats BAC (12ᵉ année)',
             'icon': 'fa-user-tie', 'url': reverse('examens:candidats_bac')},
            {'key': 'inscriptions', 'label': 'Inscriptions',
             'icon': 'fa-file-signature', 'url': reverse('examens:inscriptions')},
            {'key': 'documents', 'label': 'Documents',
             'icon': 'fa-folder-open', 'url': reverse('examens:documents')},
            {'key': 'listes', 'label': 'Listes et statistiques',
             'icon': 'fa-chart-bar', 'url': reverse('examens:lists_stats')},
            {'key': 'transmission', 'label': 'Transmission des listes',
             'icon': 'fa-paper-plane', 'url': reverse('examens:transmission')},
            {'key': 'resultats', 'label': 'Résultats',
             'icon': 'fa-trophy', 'url': reverse('examens:results')},
        ],
    }
    ctx.update(extra)
    return ctx


def _audit(request, action, model_name='', object_id='', **details):
    """Trace une action importante (journal d'audit du module)."""
    ExamAuditLog.objects.create(
        user=request.user if getattr(request.user, 'is_authenticated', False) else None,
        action=action, model_name=model_name, object_id=str(object_id), details=details,
    )


def _exam_type(section):
    return 'bac' if section == 'candidats_bac' else 'def'


def _candidates_for(request, exam_type):
    year = get_selected_year(request)
    qs = Candidate.objects.filter(session__type=exam_type).select_related(
        'student', 'session', 'classroom'
    )
    if year:
        qs = qs.filter(session__academic_year=year)
    return qs, year


def _search(qs, q):
    if q:
        qs = qs.filter(
            Q(student__last_name__icontains=q) | Q(student__first_name__icontains=q)
            | Q(student__matricule__icontains=q)
            | Q(external_last_name__icontains=q) | Q(external_first_name__icontains=q)
            | Q(external_matricule__icontains=q)
            | Q(registration_number__icontains=q)
            | Q(official_number__icontains=q)
        )
    return qs


def _filtered_candidates(request):
    """Filtres partagés entre « Listes et statistiques » et les exports."""
    year = get_selected_year(request)
    qs = Candidate.objects.select_related('student', 'session', 'classroom').order_by(
        'registration_number'
    )
    if year:
        qs = qs.filter(session__academic_year=year)
    exam_type = request.GET.get('type', '')
    session_id = request.GET.get('session', '')
    classroom_id = request.GET.get('classroom', '')
    series = request.GET.get('series', '')
    if exam_type:
        qs = qs.filter(session__type=exam_type)
    if session_id:
        qs = qs.filter(session_id=session_id)
    if classroom_id:
        qs = qs.filter(classroom_id=classroom_id)
    if series:
        qs = qs.filter(series=series)
    qs = _search(qs, (request.GET.get('q') or '').strip())
    return qs, year


def _missing_documents(qs):
    """Nombre de pièces obligatoires non validées, par candidat."""
    requirements = {
        session_id: list(RequiredDocument.objects.filter(
            session_id=session_id, is_required=True
        ).values_list('id', flat=True))
        for session_id in set(qs.values_list('session_id', flat=True))
    }
    result = {}
    for candidate in qs:
        validated = set(candidate.documents.filter(
            status='valide'
        ).values_list('required_document_id', flat=True))
        result[candidate.pk] = sum(
            1 for requirement in requirements.get(candidate.session_id, [])
            if requirement not in validated
        )
    return result


@permission_required('examens.view')
def exam_dashboard(request):
    year = get_selected_year(request)
    sessions = ExamSession.objects.filter(academic_year=year) if year else ExamSession.objects.all()
    sessions = sessions.select_related('academic_year').order_by('-date')
    candidates = Candidate.objects.filter(session__academic_year=year) if year else Candidate.objects.all()
    stats = {
        'total': candidates.count(),
        'def': candidates.filter(session__type='def').count(),
        'bac': candidates.filter(session__type='bac').count(),
        'validated': candidates.filter(registration_status='valide').count(),
        'admitted': candidates.filter(status='admis').count(),
    }
    classrooms = ClassRoom.objects.filter(academic_year=year) if year else ClassRoom.objects.all()
    return render(request, 'examens/dashboard.html', _base(
        request, 'dashboard', sessions=sessions, stats=stats, classrooms=classrooms,
    ))


@permission_required('examens.view')
def candidate_list(request, exam_type=None):
    """Liste des candidats DEF ou BAC (URL dédiée ou paramètre ``?type=``)."""
    url_name = request.resolver_match.url_name if request.resolver_match else ''
    if url_name == 'candidats_bac':
        section, exam_type = 'candidats_bac', 'bac'
    elif url_name == 'candidats_def':
        section, exam_type = 'candidats_def', 'def'
    else:
        section = request.GET.get('section', 'candidats_def')
        exam_type = request.GET.get('type') or _exam_type(section)
    qs, year = _candidates_for(request, exam_type)
    status = request.GET.get('status', '')
    reg_status = request.GET.get('registration_status', '')
    q = (request.GET.get('q') or '').strip()
    if status:
        qs = qs.filter(status=status)
    if reg_status:
        qs = qs.filter(registration_status=reg_status)
    qs = _search(qs, q)
    return render(request, 'examens/candidate_list.html', _base(
        request, section, rows=qs[:300], exam_type=exam_type, status=status,
        reg_status=reg_status, q=q,
        statuses=Candidate.STATUS_CHOICES,
        reg_statuses=Candidate.REGISTRATION_STATUS_CHOICES,
    ))


@permission_required('examens.manage')
def import_from_class(request):
    """Étape 1 : élèves de 9ᵉ (DEF) ou de Terminale (BAC) de l'année choisie."""
    section = request.GET.get('section', 'candidats_def')
    exam_type = _exam_type(section)
    year = get_selected_year(request)
    sessions = ExamSession.objects.filter(type=exam_type)
    if year:
        sessions = sessions.filter(academic_year=year)
    levels = (Q(level__name__icontains='9') if exam_type == 'def'
              else Q(level__name__icontains='12') | Q(level__name__icontains='Terminale'))
    classrooms = ClassRoom.objects.filter(levels, academic_year=year) if year else ClassRoom.objects.none()
    students = []
    if year:
        ids = Enrollment.objects.filter(
            classroom__in=classrooms, is_active=True
        ).values_list('student_id', flat=True)
        students = list(Student.objects.filter(pk__in=ids).order_by('last_name', 'first_name'))
    else:
        students = []
    existing = {
        c.student_id: c for c in Candidate.objects.filter(
            session__type=exam_type, session__academic_year=year
        ) if c.student_id
    } if year else {}
    for student in students:
        student.exam_candidate = existing.get(student.pk)
    return render(request, 'examens/import_from_class.html', _base(
        request, section, students=students, sessions=sessions,
        existing=existing, exam_type=exam_type, classrooms=classrooms,
    ))


@permission_required('examens.manage')
@require_POST
def import_confirm(request):
    """Étape 2 : inscrire les élèves cochés (transaction atomique)."""
    session = get_object_or_404(ExamSession, pk=request.POST.get('session'))
    student_ids = request.POST.getlist('students')
    created = 0
    with transaction.atomic():
        for student in Student.objects.filter(pk__in=student_ids):
            enrollment = student.current_enrollment()
            _, was_created = Candidate.objects.get_or_create(
                student=student, session=session,
                defaults={
                    'classroom': enrollment.classroom if enrollment else None,
                    'birth_place': student.place_of_birth or '',
                    'school_name': '',
                    'registration_status': 'a_verifier',
                    'exam_center': session.center,
                    'academy': session.academy,
                    'candidate_kind': 'regulier',
                    'series': (enrollment.classroom.serie if enrollment
                               and enrollment.classroom else ''),
                    'recorded_by': request.user,
                },
            )
            created += int(was_created)
    _audit(request, 'candidate.import', 'Candidate', object_id=session.pk,
           created=created, session=session.kind)
    messages.success(request, f'{created} candidat(s) inscrit(s). Statut : À vérifier.')
    return redirect(_list_url(session.type))


@permission_required('examens.view')
def inscriptions_home(request):
    """Page d'entrée des inscriptions : individuelle, groupée ou Excel."""
    year = get_selected_year(request)
    sessions = ExamSession.objects.filter(is_open=True)
    if year:
        sessions = sessions.filter(academic_year=year)
    return render(request, 'examens/inscriptions.html', _base(
        request, 'inscriptions', sessions=sessions,
    ))


@permission_required('examens.manage')
def candidate_create(request):
    is_modal = request.GET.get('modal') == '1' or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if request.method == 'POST':
        form = CandidateForm(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            candidate = form.save(commit=False)
            candidate.recorded_by = request.user
            if candidate.student_id and Candidate.objects.filter(
                student_id=candidate.student_id, session=candidate.session
            ).exists():
                messages.info(request, 'Cet élève est déjà candidat pour cette session.')
            else:
                candidate.save()
                _audit(request, 'candidate.create', 'Candidate', object_id=candidate.pk,
                       registration_number=candidate.registration_number,
                       kind=candidate.candidate_kind)
                messages.success(request, f'Candidat {candidate.registration_number} enregistré.')
                if is_modal:
                    return render(request, 'examens/candidate_done.html', {'candidate': candidate})
                return redirect(_list_url(candidate.session.type))
        else:
            messages.error(request, 'Vérifiez les champs du formulaire.')
        if is_modal:
            return render(request, 'examens/candidate_form_modal.html', _base(
                request, 'inscriptions', form=form,
                form_action=reverse('examens:candidate_create'),
            ))
    else:
        year = get_selected_year(request)
        initial = {'registration_status': 'brouillon'}
        sessions = ExamSession.objects.filter(is_open=True)
        if year:
            sessions = sessions.filter(academic_year=year)
        if sessions.exists():
            initial['session'] = sessions.first().pk
        form = CandidateForm(initial=initial, user=request.user)
        if year:
            form.fields['session'].queryset = sessions
    template = 'examens/candidate_form_modal.html' if is_modal else 'examens/candidate_form.html'
    return render(request, template, _base(
        request, 'inscriptions', form=form,
        form_action=reverse('examens:candidate_create'),
    ))


@permission_required('examens.manage')
def candidate_edit(request, pk):
    candidate = get_object_or_404(Candidate, pk=pk)
    if request.method == 'POST':
        form = CandidateForm(request.POST, request.FILES, instance=candidate,
                             user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Dossier du candidat mis à jour.')
            return redirect(_list_url(candidate.session.type))
        messages.error(request, 'Vérifiez les champs du formulaire.')
    else:
        form = CandidateForm(instance=candidate, user=request.user)
    return render(request, 'examens/candidate_edit.html', _base(
        request, 'inscriptions', candidate=candidate, form=form,
    ))


@permission_required('examens.manage')
@require_POST
def candidate_delete(request, pk):
    candidate = get_object_or_404(Candidate, pk=pk)
    exam_type = candidate.session.type
    _audit(request, 'candidate.delete', 'Candidate', object_id=pk,
           registration_number=candidate.registration_number)
    candidate.delete()
    messages.success(request, 'Candidat retiré.')
    return redirect(_list_url(exam_type))


@permission_required('examens.view')
def candidate_detail(request, pk):
    candidate = get_object_or_404(Candidate, pk=pk)
    requirements = RequiredDocument.objects.filter(
        session=candidate.session
    ).order_by('order', 'name')
    existing = {d.required_document_id: d for d in candidate.documents.all()}
    documents = [(requirement, existing.get(requirement.pk)) for requirement in requirements]
    return render(request, 'examens/candidate_detail.html', _base(
        request, 'documents', candidate=candidate, documents=documents,
        status_choices=CandidateDocument.STATUS_CHOICES,
    ))


@permission_required('examens.view')
def documents(request):
    """Suivi des pièces exigées, avec configuration par session."""
    year = get_selected_year(request)
    sessions = ExamSession.objects.filter(academic_year=year) if year else ExamSession.objects.all()
    required = list(RequiredDocument.objects.filter(
        session__in=sessions
    ).select_related('session').order_by('session__date', 'order', 'name'))

    q = (request.GET.get('q') or '').strip()
    qs = _search(Candidate.objects.select_related('student', 'session'), q)
    if year:
        qs = qs.filter(session__academic_year=year)
    qs = qs.order_by('registration_number')

    rows = []
    for candidate in qs[:300]:
        by_requirement = {d.required_document_id: d for d in candidate.documents.all()}
        docs = []
        missing = 0
        for requirement in required:
            if requirement.session_id != candidate.session_id:
                continue
            piece = by_requirement.get(requirement.pk)
            if piece is None or piece.status == 'manquant':
                if requirement.is_required:
                    missing += 1
            docs.append((requirement, piece))
        rows.append({'candidate': candidate, 'docs': docs, 'missing': missing})
    return render(request, 'examens/documents.html', _base(
        request, 'documents', rows=rows, q=q, required=required,
    ))


@permission_required('examens.validate')
def required_documents(request):
    """Configuration des pièces exigées pour une session."""
    sessions = ExamSession.objects.select_related('academic_year').order_by('-date')
    session_id = request.GET.get('session') or (sessions.first().pk if sessions else None)
    session = sessions.filter(pk=session_id).first() if session_id else None
    if request.method == 'POST':
        form = RequiredDocumentForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Pièce exigée ajoutée.')
            return redirect(reverse('examens:required_documents')
                            + f'?session={form.cleaned_data["session"].pk}')
        messages.error(request, 'Vérifiez les champs.')
    else:
        form = RequiredDocumentForm(initial={'session': session} if session else {})
    documents = (RequiredDocument.objects.filter(session=session).order_by('order', 'name')
                 if session else RequiredDocument.objects.none())
    return render(request, 'examens/required_documents.html', _base(
        request, 'documents', sessions=sessions, session=session, form=form,
        documents=documents,
    ))


@permission_required('examens.validate')
@require_POST
def required_document_delete(request, pk):
    get_object_or_404(RequiredDocument, pk=pk).delete()
    messages.success(request, 'Pièce exigée retirée.')
    return redirect('examens:required_documents')


@permission_required('examens.manage')
@require_POST
def candidate_document_upload(request, pk, document_id):
    candidate = get_object_or_404(Candidate, pk=pk)
    requirement = get_object_or_404(RequiredDocument, pk=document_id)
    if requirement.session_id != candidate.session_id or not request.FILES.get('file'):
        messages.error(request, 'Dépôt invalide.')
        return redirect('examens:candidate_detail', pk=pk)
    now = timezone.now()
    piece, _ = CandidateDocument.objects.update_or_create(
        candidate=candidate, required_document=requirement,
        defaults={
            'file': request.FILES['file'], 'status': 'recu',
            'deposited_at': now, 'verified_by': None, 'verified_at': None,
        },
    )
    _audit(request, 'document.upload', 'CandidateDocument', object_id=piece.pk,
           candidate_id=candidate.pk, document=requirement.code)
    messages.success(request, f'Pièce « {requirement.name} » déposée.')
    return redirect('examens:candidate_detail', pk=pk)


@permission_required('examens.validate')
@require_POST
def candidate_document_status(request, pk, doc_pk):
    piece = get_object_or_404(CandidateDocument, pk=doc_pk, candidate_id=pk)
    status = request.POST.get('status')
    if status in dict(CandidateDocument.STATUS_CHOICES):
        piece.status = status
        if status in ('valide', 'rejete', 'a_verifier'):
            piece.verified_by = request.user
            piece.verified_at = timezone.now()
        piece.save()
        _audit(request, 'document.status', 'CandidateDocument', object_id=piece.pk,
               status=status)
        messages.success(request, 'Statut de la pièce mis à jour.')
    return redirect('examens:candidate_detail', pk=pk)


@permission_required('examens.view')
def lists_stats(request):
    qs, year = _filtered_candidates(request)
    total = qs.count()
    by_type = {
        'DEF': qs.filter(session__type='def').count(),
        'BAC': qs.filter(session__type='bac').count(),
    }
    by_gender = {
        'Masculin': qs.filter(Q(student__gender='M') | Q(external_gender='M')).count(),
        'Féminin': qs.filter(Q(student__gender='F') | Q(external_gender='F')).count(),
    }
    by_status = []
    for value, label in Candidate.REGISTRATION_STATUS_CHOICES:
        n = qs.filter(registration_status=value).count()
        by_status.append((label, n, round(n * 100 / total) if total else 0))
    by_class = []
    for classroom in (ClassRoom.objects.filter(academic_year=year) if year
                      else ClassRoom.objects.none()):
        n = qs.filter(classroom=classroom).count()
        if n:
            by_class.append((classroom.name, n))
    by_series = []
    for value, label in Candidate.SERIES_CHOICES:
        if not value:
            continue
        n = qs.filter(series=value).count()
        if n:
            by_series.append((label, n))
    missing = _missing_documents(qs)
    incomplete = sum(1 for count in missing.values() if count)
    rows = list(qs[:200])
    for candidate in rows:
        candidate.missing_count = missing.get(candidate.pk, 0)
    report_links = [
        ('general_def', 'Liste DEF'),
        ('general_bac', 'Liste BAC'),
        ('par_classe', 'Par classe'),
        ('par_serie', 'Par série'),
        ('incomplets', 'Dossiers incomplets'),
        ('valides', 'Candidats validés'),
    ]
    return render(request, 'examens/lists_stats.html', _base(
        request, 'listes', by_type=by_type, by_gender=by_gender, by_status=by_status,
        by_class=by_class, by_series=by_series, total=total, incomplete=incomplete,
        validated=qs.filter(registration_status='valide').count(),
        rejected=qs.filter(registration_status='rejete').count(),
        sessions=(ExamSession.objects.filter(academic_year=year) if year
                  else ExamSession.objects.all()),
        classrooms=(ClassRoom.objects.filter(academic_year=year) if year
                    else ClassRoom.objects.none()),
        series_choices=Candidate.SERIES_CHOICES,
        filter_type=request.GET.get('type', ''),
        filter_session=request.GET.get('session', ''),
        filter_classroom=request.GET.get('classroom', ''),
        filter_series=request.GET.get('series', ''),
        q=request.GET.get('q', ''),
        rows=rows, missing=missing, report_links=report_links,
    ))


@permission_required('examens.manage')
def results(request):
    """Saisie et consultation des résultats DEF/BAC, avec traçabilité."""
    year = get_selected_year(request)
    qs = Candidate.objects.select_related('student', 'session', 'classroom')
    if year:
        qs = qs.filter(session__academic_year=year)
    exam_type = request.GET.get('type', '')
    session_id = request.GET.get('session', '')
    if exam_type:
        qs = qs.filter(session__type=exam_type)
    if session_id:
        qs = qs.filter(session_id=session_id)
    qs = _search(qs, (request.GET.get('q') or '').strip())
    candidates = list(qs)

    if request.method == 'POST':
        saved = 0
        for candidate in candidates:
            if request.POST.get(f'select_{candidate.pk}') != 'on':
                continue
            decision = request.POST.get(f'decision_{candidate.pk}', 'en_attente')
            if decision not in dict(ExamResult.DECISION_CHOICES):
                continue
            average = None
            raw = (request.POST.get(f'average_{candidate.pk}') or '').strip()
            if raw:
                try:
                    average = Decimal(raw.replace(',', '.'))
                except InvalidOperation:
                    pass
            previous = ExamResult.objects.filter(candidate=candidate).first()
            changes = {}
            if previous:
                for field, value in (
                    ('decision', decision),
                    ('average', str(average) if average is not None else ''),
                    ('mention', request.POST.get(f'mention_{candidate.pk}', '')),
                    ('notes', request.POST.get(f'notes_{candidate.pk}', '')),
                ):
                    old = getattr(previous, field)
                    old_value = str(old) if old is not None else ''
                    if old_value != str(value):
                        changes[field] = {'from': old_value, 'to': str(value)}
            result, created = ExamResult.objects.update_or_create(
                candidate=candidate,
                defaults={
                    'decision': decision,
                    'average': average,
                    'mention': request.POST.get(f'mention_{candidate.pk}', ''),
                    'notes': request.POST.get(f'notes_{candidate.pk}', ''),
                    'source': 'manuelle',
                    'recorded_by': request.user,
                },
            )
            ResultHistory.objects.create(
                result=result,
                changes=changes or {'action': 'creation' if created else 'sans changement'},
                changed_by=request.user,
            )
            candidate.status = {
                'en_attente': 'inscrit', 'admis': 'admis', 'eche': 'eche',
                'absent': 'absent', 'autre': 'inscrit',
            }[decision]
            candidate.save(update_fields=['status'])

            # Notes par matière : « Mathématiques:12,5; Français:14 »
            result.subjects.all().delete()
            for part in (request.POST.get(f'subjects_{candidate.pk}') or '').split(';'):
                name, _, score = part.partition(':')
                if not name.strip() or not score.strip():
                    continue
                try:
                    value = Decimal(score.strip().replace(',', '.'))
                except InvalidOperation:
                    continue
                SubjectResult.objects.create(result=result, subject_name=name.strip(),
                                             score=value)
            saved += 1
        _audit(request, 'result.manual', 'ExamResult', object_id=saved, count=saved)
        messages.success(request, f'{saved} résultat(s) enregistré(s).')
        return redirect('examens:results')

    results_map = {r.candidate_id: r for r in ExamResult.objects.filter(
        candidate__in=candidates
    ).select_related('candidate')}
    rows = []
    for candidate in candidates:
        result = results_map.get(candidate.pk)
        subjects = ''
        if result:
            subjects = '; '.join(
                f'{s.subject_name}:{s.score}' for s in result.subjects.all()
            )
        rows.append({'candidate': candidate, 'result': result, 'subjects': subjects})

    # Statistiques calculées uniquement sur les décisions définitives connues.
    decided = sum(1 for r in rows if r['result'] and r['result'].is_definitive)
    admitted = sum(1 for r in rows if r['result'] and r['result'].decision == 'admis')
    failed = sum(1 for r in rows if r['result'] and r['result'].decision == 'eche')
    absent = sum(1 for r in rows if r['result'] and r['result'].decision == 'absent')
    stats = {
        'total': len(rows), 'decided': decided, 'admitted': admitted,
        'failed': failed, 'absent': absent,
        'rate': round(admitted * 100 / decided) if decided else 0,
        'male': sum(1 for r in rows if r['candidate'].candidate_gender_display == 'Masculin'),
        'female': sum(1 for r in rows if r['candidate'].candidate_gender_display == 'Féminin'),
    }
    by_class = []
    for classroom in (ClassRoom.objects.filter(academic_year=year) if year
                      else ClassRoom.objects.none()):
        n = sum(1 for r in rows if r['candidate'].classroom_id == classroom.pk)
        if n:
            by_class.append((classroom.name, n))
    by_series = []
    for value, label in Candidate.SERIES_CHOICES:
        if not value:
            continue
        n = sum(1 for r in rows if r['candidate'].series == value)
        if n:
            by_series.append((label, n))
    return render(request, 'examens/results.html', _base(
        request, 'resultats', rows=rows, stats=stats, by_class=by_class,
        by_series=by_series, decisions=ExamResult.DECISION_CHOICES,
        filter_type=exam_type, filter_session=session_id,
        q=request.GET.get('q', ''),
        sessions=(ExamSession.objects.filter(academic_year=year) if year
                  else ExamSession.objects.all()),
    ))


def _parse_result_file(uploaded, file_format):
    """Convertit un fichier Excel/CSV/PDF en lignes::

    {'official_number', 'decision', 'average', 'mention', 'subjects'}
    """
    rows = []
    if file_format in ('xlsx', 'xls'):
        from openpyxl import load_workbook
        wb = load_workbook(uploaded, read_only=True, data_only=True)
        source = list(wb.active.iter_rows(values_only=True))[1:]
        raw_rows = [[str(v).strip() if v is not None else '' for v in row]
                    for row in source]
    elif file_format == 'csv':
        data = uploaded.read().decode('utf-8-sig', errors='replace')
        delimiter = ';' if data.count(';') >= data.count(',') else ','
        reader = csv.reader(StringIO(data), delimiter=delimiter)
        raw_rows = list(reader)[1:]
    else:  # pdf
        from pypdf import PdfReader
        reader = PdfReader(uploaded)
        text = '\n'.join(page.extract_text() or '' for page in reader.pages)
        raw_rows = []
        for line in text.splitlines():
            match = re.search(r'\b([A-Z0-9][A-Z0-9-]{2,})\b', line.upper())
            if not match or not any(char.isdigit() for char in match.group(1)):
                continue
            lowered = line.lower()
            decision = ('admis' if 'admis' in lowered else
                        'eche' if ('échec' in lowered or 'eche' in lowered
                                   or 'échou' in lowered) else
                        'absent' if 'absent' in lowered else 'en_attente')
            raw_rows.append([match.group(1), decision, '', '', ''])

    for row in raw_rows:
        cells = (row + [''] * 5)[:5]
        number, decision, average, mention, subjects = cells
        if not any(str(v).strip() for v in cells):
            continue
        lowered = str(decision).lower()
        decision = ('admis' if 'admis' in lowered else
                    'eche' if ('échec' in lowered or 'eche' in lowered
                               or 'échou' in lowered) else
                    'absent' if 'absent' in lowered else 'en_attente')
        rows.append({
            'official_number': str(number).strip(),
            'decision': decision,
            'average': str(average).strip(),
            'mention': str(mention).strip(),
            'subjects': str(subjects).strip(),
        })
    return rows


@permission_required('examens.manage')
def result_import(request):
    """Aperçu d'un import de résultats avant application définitive."""
    year = get_selected_year(request)
    sessions = ExamSession.objects.select_related('academic_year')
    if year:
        sessions = sessions.filter(academic_year=year)
    if request.method == 'POST':
        uploaded = request.FILES.get('file')
        session = sessions.filter(pk=request.POST.get('session')).first()
        file_format = request.POST.get('file_format', 'xlsx')
        if not uploaded or not session:
            messages.error(request, 'Fichier et session obligatoires.')
            return redirect('examens:result_import')
        try:
            rows = _parse_result_file(uploaded, file_format)
        except Exception as exc:
            messages.error(request, f'Lecture impossible : {exc}')
            return redirect('examens:result_import')

        candidates = {
            c.official_number.strip(): c for c in Candidate.objects.filter(
                session=session
            ).exclude(official_number='')
        }
        matricules = {}
        for candidate in Candidate.objects.filter(session=session):
            if candidate.candidate_matricule:
                matricules[candidate.candidate_matricule.strip()] = candidate

        preview = []
        seen = set()
        for row in rows:
            number = row['official_number']
            candidate = candidates.get(number)
            if not candidate:
                candidate = matricules.get(number)
            issues = []
            if not number:
                issues.append('numéro officiel manquant')
            elif number in seen:
                issues.append('doublon dans le fichier')
            if not candidate:
                issues.append('candidat introuvable')
            existing = ExamResult.objects.filter(candidate=candidate).first() if candidate else None
            if existing and existing.is_definitive:
                issues.append('résultat définitif existant — à modifier explicitement')
            preview.append({
                'official_number': number,
                'candidate_id': candidate.pk if candidate else None,
                'name': candidate.candidate_name if candidate else '—',
                'decision': row['decision'],
                'average': row['average'],
                'mention': row['mention'],
                'subjects': row['subjects'],
                'existing': (existing.get_decision_display() + ' / '
                             + str(existing.average or '—')) if existing else '—',
                'issues': issues,
            })
            seen.add(number)
        summary = {
            'rows': len(preview),
            'ok': sum(1 for item in preview if not item['issues']),
            'errors': sum(1 for item in preview if item['issues']),
        }
        upload = ResultImport.objects.create(
            session=session, file=uploaded, file_format=file_format,
            source_ref=request.POST.get('source_ref', ''),
            preview=preview, summary=summary, created_by=request.user,
        )
        messages.success(request, 'Aperçu généré : vérifiez les lignes avant confirmation.')
        return redirect(reverse('examens:result_import') + f'?apercu={upload.pk}')

    import_id = request.GET.get('apercu')
    current = ResultImport.objects.filter(pk=import_id).first() if import_id else None
    imports = ResultImport.objects.select_related('session', 'applied_by')
    return render(request, 'examens/result_import.html', _base(
        request, 'resultats', sessions=sessions, current=current, imports=imports,
    ))


@permission_required('examens.results_import')
@require_POST
def result_import_apply(request, pk):
    """Applique les lignes cochées de l'aperçu, avec traçabilité."""
    upload = get_object_or_404(ResultImport, pk=pk, status='apercu')
    applied = 0
    with transaction.atomic():
        for index, item in enumerate(upload.preview):
            if request.POST.get(f'apply_{index}') != 'on':
                continue
            if not item.get('candidate_id') or 'candidat introuvable' in item.get('issues', []):
                continue
            candidate = get_object_or_404(Candidate, pk=item['candidate_id'])
            previous = ExamResult.objects.filter(candidate=candidate).first()
            changes = {}
            if previous:
                for field, value in (
                    ('decision', item['decision']),
                    ('average', item['average']),
                    ('mention', item['mention']),
                ):
                    old = getattr(previous, field)
                    if str(old or '') != str(value or ''):
                        changes[field] = {'from': str(old or ''), 'to': str(value or '')}
            average = None
            if item['average']:
                try:
                    average = Decimal(str(item['average']).replace(',', '.'))
                except InvalidOperation:
                    pass
            result, _ = ExamResult.objects.update_or_create(
                candidate=candidate,
                defaults={
                    'decision': item['decision'], 'average': average,
                    'mention': item['mention'], 'source': 'import_officiel',
                    'source_ref': upload.source_ref, 'recorded_by': request.user,
                },
            )
            ResultHistory.objects.create(
                result=result,
                changes=changes or {'action': 'import officiel'},
                changed_by=request.user,
            )
            candidate.status = {
                'en_attente': 'inscrit', 'admis': 'admis', 'eche': 'eche',
                'absent': 'absent', 'autre': 'inscrit',
            }.get(item['decision'], 'inscrit')
            candidate.save(update_fields=['status'])
            if item['subjects']:
                result.subjects.all().delete()
                for part in item['subjects'].split(';'):
                    name, _, score = part.partition(':')
                    if not name.strip() or not score.strip():
                        continue
                    try:
                        value = Decimal(score.strip().replace(',', '.'))
                    except InvalidOperation:
                        continue
                    SubjectResult.objects.create(result=result, subject_name=name.strip(),
                                                 score=value)
            applied += 1
        upload.status = 'applique'
        upload.applied_at = timezone.now()
        upload.applied_by = request.user
        upload.save()
    _audit(request, 'result.import', 'ResultImport', object_id=upload.pk,
           applied=applied, source_ref=upload.source_ref)
    messages.success(request, f'{applied} résultat(s) importé(s) depuis la source officielle.')
    return redirect('examens:results')


@permission_required('examens.audit')
def audit_log(request):
    """Journal d'audit du module (accès directeur ou permission explicite)."""
    logs = ExamAuditLog.objects.select_related('user').order_by('-created_at')
    action = request.GET.get('action', '').strip()
    if action:
        logs = logs.filter(action__icontains=action)
    actions = list(ExamAuditLog.objects.order_by('action').values_list(
        'action', flat=True
    ).distinct())
    return render(request, 'examens/audit.html', _base(
        request, 'dashboard', logs=logs[:300], actions=actions, action=action,
    ))


@permission_required('examens.view')
def result_fiche_pdf(request, pk):
    """Fiche individuelle de résultat (consultation interne)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    candidate = get_object_or_404(Candidate, pk=pk)
    result = get_object_or_404(ExamResult, candidate=candidate)
    from core.models import SchoolSettings
    school = SchoolSettings.get_solo()
    buf = BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 60
    name = (getattr(school, 'name', None) or 'Établissement scolaire')
    pdf.setFont('Helvetica-Bold', 14)
    pdf.drawCentredString(width / 2, y, name[:80])
    y -= 24
    pdf.setFont('Helvetica-Bold', 12)
    pdf.drawCentredString(width / 2, y, 'FICHE DE RESULTAT — CONSULTATION INTERNE')
    y -= 30
    lines = [
        f'Candidat : {candidate.candidate_name}',
        f'Matricule : {candidate.candidate_matricule or "—"}',
        f'Numero officiel de place : {candidate.official_number or "—"}',
        f'Examen : {candidate.session.get_type_display()} — {candidate.session.kind}',
        f'Session : {candidate.session.academic_year.name}',
        f'Serie : {candidate.get_series_display() or "—"}',
        f'Centre : {candidate.exam_center or candidate.session.center or "—"}',
        f'Academie : {candidate.academy or candidate.session.academy or "—"}',
        f'Decision : {result.get_decision_display()}',
        f'Moyenne : {result.average if result.average is not None else "—"}',
        f'Mention : {result.mention or "—"}',
        f'Date de proclamation : {result.proclaimed_at.strftime("%d/%m/%Y") if result.proclaimed_at else "—"}',
    ]
    pdf.setFont('Helvetica', 11)
    for line in lines:
        pdf.drawString(70, y, line[:95])
        y -= 20
    y -= 8
    pdf.setFont('Helvetica-Bold', 11)
    pdf.drawString(70, y, 'NOTES PAR MATIERE')
    y -= 18
    pdf.setFont('Helvetica', 10)
    for subject in result.subjects.all():
        pdf.drawString(70, y, f'- {subject.subject_name[:50]} : {subject.score}')
        y -= 16
    y -= 10
    pdf.setFont('Helvetica-Bold', 10)
    pdf.drawString(70, y,
                   'Document de consultation interne - ne remplace pas le releve officiel')
    pdf.showPage()
    pdf.save()
    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="resultat_{candidate.registration_number}.pdf"'
    return resp


@permission_required('examens.view')
def sessions_home(request):
    """Liste des sessions, filtrée par année de travail."""
    year = get_selected_year(request)
    qs = ExamSession.objects.select_related('academic_year')
    if year:
        qs = qs.filter(academic_year=year)
    type_filter = request.GET.get('type', '')
    status_filter = request.GET.get('status', '')
    if type_filter:
        qs = qs.filter(type=type_filter)
    if status_filter:
        qs = qs.filter(status=status_filter)
    return render(request, 'examens/sessions.html', _base(
        request, 'sessions', sessions=qs, types=ExamSession.TYPE_CHOICES,
        statuses=ExamSession.STATUS_CHOICES, type_filter=type_filter,
        status_filter=status_filter,
    ))


@permission_required('examens.manage')
def session_create(request):
    is_modal = request.GET.get('modal') == '1' or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if request.method == 'POST':
        form = SessionForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            legacy = ('rattrapage' if 'rattrapage' in data['kind'].lower() else 'normal')
            session, _ = ExamSession.objects.update_or_create(
                type=data['type'], academic_year=data['academic_year'], kind=data['kind'],
                defaults={
                    'date': data['start_date'] or date.today(),
                    'start_date': data['start_date'], 'end_date': data['end_date'],
                    'academy': data['academy'], 'center': data['center'],
                    'status': data['status'], 'session': legacy,
                },
            )
            _audit(request, 'session.create', 'ExamSession', object_id=session.pk,
                   type=session.type, kind=session.kind, status=session.status)
            messages.success(request, 'Session d’examen enregistrée.')
            return redirect('examens:sessions')
        messages.error(request, 'Vérifiez les champs de la session.')
    else:
        year = get_selected_year(request)
        form = SessionForm(initial={
            'type': 'def', 'kind': 'normale', 'status': 'preparation',
            'start_date': date.today(), 'end_date': date.today(),
            'academic_year': year,
        })
    template = 'examens/session_form_modal.html' if is_modal else 'examens/session_form.html'
    return render(request, template, _base(
        request, 'sessions', form=form,
        form_action=reverse('examens:session_create'),
    ))


@permission_required('examens.manage')
def session_edit(request, pk):
    session = get_object_or_404(ExamSession, pk=pk)
    if request.method == 'POST':
        form = SessionForm(request.POST, instance=session)
        if form.is_valid():
            data = form.cleaned_data
            form.save(commit=False)
            session.date = data['start_date'] or session.date
            session.session = ('rattrapage' if 'rattrapage' in data['kind'].lower()
                               else 'normal')
            session.save()
            messages.success(request, 'Session mise à jour.')
            return redirect('examens:sessions')
        messages.error(request, 'Vérifiez les champs de la session.')
    else:
        form = SessionForm(instance=session)
    return render(request, 'examens/session_form.html', _base(
        request, 'sessions', form=form, is_edit=True, form_action=request.path,
    ))


@permission_required('examens.validate')
@require_POST
def session_status(request, pk):
    """Ouvre ou clôture définitivement une session (directeur uniquement)."""
    session = get_object_or_404(ExamSession, pk=pk)
    status = request.POST.get('status')
    if status in dict(ExamSession.STATUS_CHOICES):
        session.status = status
        session.save()
        _audit(request, 'session.status', 'ExamSession', object_id=session.pk,
               status=session.status)
        messages.success(request, f'Session passée en « {session.get_status_display()} ».')
    return redirect('examens:sessions')


@permission_required('examens.manage')
def transmission_home(request):
    """Préparation, génération et historique des transmissions de listes."""
    year = get_selected_year(request)
    sessions = ExamSession.objects.select_related('academic_year')
    if year:
        sessions = sessions.filter(academic_year=year)
    params = request.POST if request.method == 'POST' else request.GET
    exam_type = params.get('type', 'def')
    session_id = params.get('session', '')
    session = sessions.filter(pk=session_id).first() if session_id else sessions.first()

    candidates = Candidate.objects.filter(
        registration_status='valide', session__type=exam_type
    ).select_related('student', 'session', 'classroom')
    if year:
        candidates = candidates.filter(session__academic_year=year)
    if session:
        candidates = candidates.filter(session=session)
    candidates = list(candidates)
    candidates.sort(key=lambda c: (
        c.series or '', c.student.last_name if c.student_id else c.external_last_name,
        c.student.first_name if c.student_id else c.external_first_name,
    ) if exam_type == 'bac' else (
        c.student.last_name if c.student_id else c.external_last_name,
        c.student.first_name if c.student_id else c.external_first_name,
    ))

    recipient_form = RecipientForm()
    if request.method == 'POST' and 'recipient_name' in request.POST:
        if request.user.is_superuser or get_role(request.user) == 'directeur':
            recipient = Recipient.objects.filter(
                pk=request.POST.get('recipient')
            ).first()
            transmitted_at = timezone.now() if request.POST.get('status') != 'preparation' else None
            transmission = ListTransmission.objects.create(
                session=session or ExamSession.objects.first(),
                exam_type=exam_type,
                recipient=recipient,
                recipient_name=(recipient.name if recipient
                                else request.POST.get('recipient_name') or '—'),
                status=request.POST.get('status', 'preparation'),
                candidate_count=len(candidates),
                transmitted_at=transmitted_at,
                notes=request.POST.get('notes', ''),
                pdf_file=request.FILES.get('pdf_file') or None,
                created_by=request.user,
            )
            _audit(request, 'transmission.create', 'ListTransmission',
                   object_id=transmission.pk, recipient=transmission.recipient_name,
                   status=transmission.status)
            messages.success(request, 'Transmission enregistrée dans l’historique.')
        else:
            messages.error(request, 'Seul le directeur peut enregistrer une transmission.')
        return redirect('examens:transmission')

    transmissions = ListTransmission.objects.select_related(
        'session', 'recipient', 'created_by'
    )
    return render(request, 'examens/transmission.html', _base(
        request, 'transmission', sessions=sessions, session=session,
        exam_type=exam_type, candidates=candidates, transmissions=transmissions,
        recipients=Recipient.objects.filter(is_active=True),
        recipient_form=recipient_form,
        statuses=ListTransmission.STATUS_CHOICES,
    ))


@permission_required('examens.validate')
@require_POST
def recipient_create(request):
    form = RecipientForm(request.POST)
    if form.is_valid():
        form.save()
        messages.success(request, 'Destinataire ajouté.')
    return redirect('examens:transmission')


@permission_required('examens.validate')
@require_POST
def transmission_status(request, pk):
    transmission = get_object_or_404(ListTransmission, pk=pk)
    status = request.POST.get('status')
    if status in dict(ListTransmission.STATUS_CHOICES):
        transmission.status = status
        transmission.transmitted_at = (
            timezone.now() if status != 'preparation' else transmission.transmitted_at
        )
        transmission.save()
        _audit(request, 'transmission.status', 'ListTransmission',
               object_id=transmission.pk, status=status)
        messages.success(request, 'Statut de transmission mis à jour.')
    return redirect('examens:transmission')


@permission_required('examens.manage')
@require_POST
def bulk_enroll(request):
    classroom_id = request.POST.get('classroom')
    session = get_object_or_404(ExamSession, pk=request.POST.get('session'))
    if not classroom_id:
        messages.error(request, 'Classe obligatoire.')
        return redirect('examens:dashboard')
    students = Student.objects.filter(
        enrollments__classroom_id=classroom_id, enrollments__is_active=True
    )
    source_serie = (ClassRoom.objects.filter(pk=classroom_id)
                    .values_list('serie', flat=True).first() or '')
    created = 0
    with transaction.atomic():
        for student in students:
            _, was_created = Candidate.objects.get_or_create(
                student=student, session=session,
                defaults={
                    'classroom_id': int(classroom_id), 'recorded_by': request.user,
                    'registration_status': 'a_verifier', 'exam_center': session.center,
                    'academy': session.academy, 'candidate_kind': 'regulier',
                    'series': source_serie,
                },
            )
            created += int(was_created)
    messages.success(request, f'{created} candidat(s) inscrit(s) depuis la classe.')
    return redirect(_list_url(session.type))


@permission_required('examens.manage')
def excel_import(request):
    """Import groupé depuis un fichier Excel (matricule, nom, prénom, …)."""
    if request.method == 'POST':
        uploaded = request.FILES.get('file')
        session = get_object_or_404(ExamSession, pk=request.POST.get('session'))
        if not uploaded:
            messages.error(request, 'Fichier obligatoire.')
            return redirect('examens:excel_import')
        from openpyxl import load_workbook
        try:
            wb = load_workbook(uploaded, read_only=True, data_only=True)
            rows = list(wb.active.iter_rows(values_only=True))
        except Exception as exc:
            messages.error(request, f'Lecture impossible : {exc}')
            return redirect('examens:excel_import')
        created = errors = 0
        with transaction.atomic():
            for row in rows[1:]:
                if not row or not any(v for v in row):
                    continue
                values = ['' if v is None else str(v).strip() for v in row]
                values += [''] * (8 - len(values))
                matricule, last, first = values[0], values[1], values[2]
                student = Student.objects.filter(matricule=matricule).first() if matricule else None
                defaults = {
                    'registration_status': 'a_verifier',
                    'recorded_by': request.user,
                    'exam_center': session.center,
                    'external_matricule': '' if student else matricule,
                    'external_last_name': '' if student else last,
                    'external_first_name': '' if student else first,
                    'is_external': not student,
                    'candidate_kind': 'libre' if not student else 'regulier',
                    'academy': session.academy,
                    'parent_name': values[6], 'parent_phone': values[7],
                    'birth_place': values[4], 'school_name': values[5],
                }
                if not student and not (last and first):
                    errors += 1
                    continue
                if student:
                    lookup = {'student': student, 'session': session}
                elif matricule:
                    lookup = {'student': None, 'session': session, 'external_matricule': matricule}
                else:
                    lookup = {'student': None, 'session': session,
                              'external_last_name': last, 'external_first_name': first}
                _, was_created = Candidate.objects.get_or_create(defaults=defaults, **lookup)
                created += int(was_created)
        messages.success(request, f'{created} candidat(s) importé(s), {errors} ligne(s) ignorée(s).')
        return redirect(_list_url(session.type))
    sessions = ExamSession.objects.filter(is_open=True)
    return render(request, 'examens/excel_import.html', _base(
        request, 'inscriptions', sessions=sessions,
    ))


@permission_required('examens.view')
def export_report(request):
    """Listes ciblées : général DEF/BAC, par classe, par série, incomplets, validés."""
    kind = request.GET.get('format', 'excel')
    report = request.GET.get('report', 'general')
    qs, year = _filtered_candidates(request)

    titles = {
        'general_def': 'Liste générale des candidats DEF',
        'general_bac': 'Liste générale des candidats BAC',
        'par_classe': 'Liste des candidats par classe',
        'par_serie': 'Liste des candidats par série',
        'incomplets': 'Liste des dossiers incomplets',
        'valides': 'Liste des candidatures validées',
    }
    title = titles.get(report, 'Liste des candidats DEF / BAC')
    if report == 'general_def':
        qs = qs.filter(session__type='def')
    elif report == 'general_bac':
        qs = qs.filter(session__type='bac')
    elif report == 'valides':
        qs = qs.filter(registration_status='valide')

    missing = _missing_documents(qs)
    if report == 'incomplets':
        qs = qs.filter(pk__in=[pk for pk, count in missing.items() if count])
    candidates = list(qs)
    if report == 'par_classe':
        candidates.sort(key=lambda c: (
            c.classroom.name if c.classroom else '—', c.candidate_name
        ))
    elif report == 'par_serie':
        candidates.sort(key=lambda c: (c.series or '—', c.candidate_name))
    elif report == 'incomplets':
        candidates.sort(key=lambda c: (-missing.get(c.pk, 0), c.candidate_name))

    headers = ['N° candidat', 'N° officiel', 'Nom', 'Prénom', 'Sexe', 'Matricule',
               'Classe', 'Série', 'Examen', 'Session', 'Statut inscription',
               'Pièces manquantes']
    rows = []
    for c in candidates:
        if c.student_id:
            last, first = c.student.last_name, c.student.first_name
        else:
            last, first = c.external_last_name, c.external_first_name
        rows.append([
            c.registration_number, c.official_number or '—', last, first,
            c.candidate_gender_display, c.candidate_matricule or '—',
            c.classroom.name if c.classroom else '—', c.get_series_display(),
            c.session.get_type_display(), c.session.kind,
            c.get_registration_status_display(), missing.get(c.pk, 0),
        ])

    if kind == 'pdf':
        from core.list_pdf import build_list_pdf
        return build_list_pdf(title, '', headers, rows, 'candidats_examens.pdf',
                              landscape_mode=True)
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = 'Candidats'
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='1E40AF')
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="candidats_examens.xlsx"'
    return resp


@permission_required('examens.view')
def candidate_fiche_pdf(request, pk):
    """Fiche individuelle de candidature (PDF A4, reportlab)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    candidate = get_object_or_404(Candidate, pk=pk)
    birth = candidate.candidate_birth_date
    lines = [
        f'Numero de candidat : {candidate.registration_number}',
        f'Numero officiel de place : {candidate.official_number or "non attribue"}',
        f'Type de candidature : {candidate.get_candidate_kind_display()}',
        f'Nom et prenom : {candidate.candidate_name}',
        f'Sexe : {candidate.candidate_gender_display}',
        f'Ne(e) le : {birth.strftime("%d/%m/%Y") if birth else "—"}',
        f'Lieu de naissance : {candidate.birth_place or "—"}',
        f'Matricule : {candidate.candidate_matricule or "—"}',
        f'Classe : {candidate.classroom.name if candidate.classroom else "—"}',
        f'Etablissement : {candidate.school_name or "—"}',
        f'Parent / tuteur : {candidate.parent_name or "—"}',
        f'Telephone parent : {candidate.parent_phone or "—"}',
        f'Centre d examen : {candidate.exam_center or candidate.session.center or "—"}',
        f'Academie : {candidate.academy or candidate.session.academy or "—"}',
        f'Session : {candidate.session.kind} ({candidate.session.get_status_display()})',
        f'Serie / specialite : {(candidate.get_series_display() + " " + candidate.speciality).strip()}',
        f'Classe de Terminale : {candidate.terminale_class or "—"}',
        f'Langue vivante : {candidate.get_living_language_display() or "—"}',
        f'Matieres et options : {candidate.subjects_options or "—"}',
        f'Statut d inscription : {candidate.get_registration_status_display()}',
    ]
    buf = BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    pdf.setFont('Helvetica-Bold', 16)
    pdf.drawCentredString(width / 2, height - 60, 'FICHE DE CANDIDATURE')
    pdf.setFont('Helvetica-Bold', 12)
    pdf.drawCentredString(
        width / 2, height - 82,
        f'{candidate.session.get_type_display()} — {candidate.session.academic_year.name}',
    )
    y = height - 120
    pdf.setFont('Helvetica', 11)
    for line in lines:
        pdf.drawString(70, y, line[:95])
        y -= 22
    y -= 8
    pdf.setFont('Helvetica-Bold', 11)
    pdf.drawString(70, y, 'PIECES DU DOSSIER')
    y -= 20
    pdf.setFont('Helvetica', 10)
    for requirement in RequiredDocument.objects.filter(
        session=candidate.session
    ).order_by('order', 'name'):
        piece = candidate.documents.filter(required_document=requirement).first()
        if y < 70:
            pdf.showPage()
            y = height - 60
            pdf.setFont('Helvetica', 10)
        pdf.drawString(
            70, y,
            f'- {requirement.name[:55]} : {piece.get_status_display() if piece else "Manquant"}',
        )
        y -= 16
    pdf.showPage()
    pdf.save()
    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="fiche_{candidate.registration_number}.pdf"'
    return resp
