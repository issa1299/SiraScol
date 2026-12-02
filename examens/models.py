# -*- coding: utf-8 -*-
"""Gestion des candidats aux examens nationaux : DEF et BAC."""
from django.conf import settings
from django.db import models

from academics.models import AcademicYear, ClassRoom
from core.models import Establishment
from students.models import Student


class ExamSession(models.Model):
    TYPE_CHOICES = [('def', 'DEF — Diplôme d’Études Fondamentales'),
                    ('bac', 'BAC — Baccalauréat')]
    SESSION_CHOICES = [('normal', 'Session normale'), ('rattrapage', 'Rattrapage')]
    STATUS_CHOICES = [
        ('preparation', 'Préparation'),
        ('ouverte', 'Ouverte'),
        ('cloturee', 'Clôturée'),
    ]

    type = models.CharField(max_length=5, choices=TYPE_CHOICES)
    establishment = models.ForeignKey(
        Establishment, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='exam_sessions', db_index=True, verbose_name='Établissement',
    )
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.CASCADE,
                                      related_name='exam_sessions')
    # `session` est conservé pour compatibilité ; `kind` est la typologie
    # configurable (normale, rattrapage, session spéciale…), jamais imposée.
    session = models.CharField(max_length=12, choices=SESSION_CHOICES, default='normal')
    kind = models.CharField(max_length=40, default='normale', verbose_name='Type de session')
    date = models.DateField(verbose_name='Date de l’examen')
    start_date = models.DateField(null=True, blank=True, verbose_name='Date de début')
    end_date = models.DateField(null=True, blank=True, verbose_name='Date de fin')
    academy = models.CharField(max_length=150, blank=True,
                               verbose_name='Académie d’enseignement')
    center = models.CharField(max_length=150, blank=True, verbose_name='Centre d’examen')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='preparation',
                              verbose_name='Statut de la session')
    is_open = models.BooleanField(default=True, verbose_name='Inscriptions ouvertes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['type', 'academic_year', 'session'],
                name='exam_unique_session',
            ),
            models.UniqueConstraint(
                fields=['type', 'academic_year', 'kind'],
                name='exam_unique_session_kind',
            ),
        ]
        ordering = ['-date']

    def __str__(self):
        return (f'{self.get_type_display()} — {self.academic_year.name} '
                f'({self.kind}, {self.get_status_display()})')

    def save(self, *args, **kwargs):
        if not self.start_date:
            self.start_date = self.date
        if not self.end_date:
            self.end_date = self.date
        # `is_open` reste cohérent avec le statut pour le code historique.
        self.is_open = self.status == 'ouverte'
        super().save(*args, **kwargs)


class ExamAuditLog(models.Model):
    """Journal des actions importantes du module Examens nationaux."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                             null=True, blank=True)
    action = models.CharField(max_length=80)
    model_name = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Action journalisée'
        verbose_name_plural = 'Journal d’audit'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.action} — {self.user or "système"} ({self.created_at:%d/%m/%Y %H:%M})'


class ExamResult(models.Model):
    """Résultat officiel d'un candidat (distinct du statut administratif)."""
    DECISION_CHOICES = [
        ('en_attente', 'En attente'),
        ('admis', 'Admis'),
        ('eche', 'Échoué'),
        ('absent', 'Absent'),
        ('autre', 'Autre décision officielle'),
    ]
    SOURCE_CHOICES = [
        ('manuelle', 'Saisie manuelle'),
        ('import_officiel', 'Import depuis source officielle'),
    ]
    candidate = models.OneToOneField('Candidate', on_delete=models.CASCADE,
                                     related_name='exam_result')
    decision = models.CharField(max_length=12, choices=DECISION_CHOICES,
                                default='en_attente')
    average = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    mention = models.CharField(max_length=80, blank=True)
    source = models.CharField(max_length=16, choices=SOURCE_CHOICES, default='manuelle')
    source_ref = models.CharField(max_length=200, blank=True,
                                  verbose_name='Référence de la source')
    proclaimed_at = models.DateTimeField(null=True, blank=True,
                                         verbose_name='Date de proclamation')
    notes = models.TextField(blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Résultat d’examen'
        verbose_name_plural = 'Résultats d’examens'

    def __str__(self):
        return f'{self.candidate} — {self.get_decision_display()}'

    @property
    def is_definitive(self):
        return self.decision in ('admis', 'eche', 'absent', 'autre')


class SubjectResult(models.Model):
    """Note par matière d'un résultat."""
    result = models.ForeignKey(ExamResult, on_delete=models.CASCADE,
                               related_name='subjects')
    subject_name = models.CharField(max_length=120, verbose_name='Matière')
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    coefficient = models.DecimalField(max_digits=3, decimal_places=1, default=1)

    class Meta:
        verbose_name = 'Note par matière'
        verbose_name_plural = 'Notes par matière'
        constraints = [
            models.UniqueConstraint(fields=['result', 'subject_name'],
                                    name='exam_unique_subject_result'),
        ]
        ordering = ['subject_name']

    def __str__(self):
        return f'{self.subject_name} : {self.score}'


class ResultImport(models.Model):
    """Lot d'import de résultats, conservé avec son aperçu et son historique."""
    FORMAT_CHOICES = [
        ('xlsx', 'Excel'), ('csv', 'CSV'), ('pdf', 'PDF'),
    ]
    STATUS_CHOICES = [
        ('apercu', 'Aperçu — en attente de confirmation'),
        ('applique', 'Appliqué'),
        ('annule', 'Annulé'),
    ]
    session = models.ForeignKey(ExamSession, on_delete=models.PROTECT,
                                related_name='result_imports')
    file = models.FileField(upload_to='examens/resultats/', blank=True, null=True)
    file_format = models.CharField(max_length=5, choices=FORMAT_CHOICES)
    source_ref = models.CharField(max_length=200, blank=True,
                                  verbose_name='Référence de la source officielle')
    preview = models.JSONField(default=list)
    summary = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='apercu')
    applied_at = models.DateTimeField(null=True, blank=True)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='exam_result_imports')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='exam_result_uploads')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Import de résultats'
        verbose_name_plural = 'Imports de résultats'
        ordering = ['-created_at']

    def __str__(self):
        return f'Import {self.get_file_format_display()} — {self.session} ({self.get_status_display()})'


class ResultHistory(models.Model):
    """Traçabilité des modifications de résultats."""
    result = models.ForeignKey(ExamResult, on_delete=models.CASCADE,
                               related_name='history')
    changes = models.JSONField(default=dict)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True)
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Historique de résultat'
        verbose_name_plural = 'Historiques de résultats'
        ordering = ['-changed_at']

    def __str__(self):
        return f'{self.result} — {self.changed_at:%d/%m/%Y %H:%M}'


class Recipient(models.Model):
    """Destinataire configurable des listes (CAP, académie, autre service)."""
    TYPE_CHOICES = [
        ('cap', 'CAP — Centre d’animation pédagogique'),
        ('academie', 'Académie d’enseignement'),
        ('autre', 'Autre service compétent'),
    ]
    name = models.CharField(max_length=200, verbose_name='Nom du destinataire')
    recipient_type = models.CharField(max_length=12, choices=TYPE_CHOICES, default='cap')
    contact = models.CharField(max_length=200, blank=True, verbose_name='Contact')
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Destinataire de listes'
        verbose_name_plural = 'Destinataires de listes'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.get_recipient_type_display()})'


class ListTransmission(models.Model):
    """Historique des transmissions de listes aux autorités."""
    STATUS_CHOICES = [
        ('preparation', 'En préparation'),
        ('transmise', 'Transmise'),
        ('confirmee', 'Confirmée'),
    ]
    session = models.ForeignKey(ExamSession, on_delete=models.PROTECT,
                                related_name='transmissions')
    exam_type = models.CharField(max_length=5, choices=ExamSession.TYPE_CHOICES)
    recipient = models.ForeignKey(Recipient, on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name='transmissions')
    recipient_name = models.CharField(max_length=200, verbose_name='Destinataire (figé)')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='preparation')
    candidate_count = models.PositiveIntegerField(default=0)
    transmitted_at = models.DateTimeField(null=True, blank=True,
                                          verbose_name='Date de transmission')
    pdf_file = models.FileField(upload_to='examens/transmissions/', blank=True, null=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Transmission de liste'
        verbose_name_plural = 'Transmissions de listes'
        ordering = ['-created_at']

    def __str__(self):
        return (f'{self.get_exam_type_display()} — {self.recipient_name} '
                f'({self.get_status_display()})')


class RequiredDocument(models.Model):
    """Pièce exigée pour une session donnée (modalités officielles)."""
    session = models.ForeignKey(ExamSession, on_delete=models.CASCADE,
                                related_name='required_documents')
    code = models.CharField(max_length=40, verbose_name='Code')
    name = models.CharField(max_length=120, verbose_name='Nom de la pièce')
    is_required = models.BooleanField(default=True, verbose_name='Obligatoire')
    order = models.PositiveIntegerField(default=0, verbose_name='Ordre')
    help_text = models.TextField(blank=True, verbose_name='Précisions')

    class Meta:
        verbose_name = 'Pièce exigée'
        verbose_name_plural = 'Pièces exigées'
        constraints = [
            models.UniqueConstraint(fields=['session', 'code'],
                                    name='exam_unique_required_document'),
        ]
        ordering = ['order', 'name']

    def __str__(self):
        return f'{self.name} ({self.session})'


class CandidateDocument(models.Model):
    """Pièce déposée pour un candidat, avec statut de vérification."""
    STATUS_CHOICES = [
        ('manquant', 'Manquant'),
        ('recu', 'Reçu'),
        ('a_verifier', 'À vérifier'),
        ('valide', 'Validé'),
        ('rejete', 'Rejeté'),
    ]
    candidate = models.ForeignKey('Candidate', on_delete=models.CASCADE,
                                  related_name='documents')
    required_document = models.ForeignKey(RequiredDocument, on_delete=models.SET_NULL,
                                          null=True, blank=True,
                                          related_name='candidate_documents')
    legacy_label = models.CharField(max_length=120, blank=True,
                                    verbose_name='Libellé (pièce historique)')
    file = models.FileField(upload_to='examens/documents/', blank=True, null=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='manquant')
    deposited_at = models.DateTimeField(null=True, blank=True, verbose_name='Date de dépôt')
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='exam_documents_verified')
    verified_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Pièce du candidat'
        verbose_name_plural = 'Pièces des candidats'
        constraints = [
            models.UniqueConstraint(
                fields=['candidate', 'required_document'],
                name='exam_unique_candidate_document',
                condition=models.Q(required_document__isnull=False),
            )
        ]
        ordering = ['required_document__order', 'id']

    def __str__(self):
        label = (self.required_document.name if self.required_document
                 else self.legacy_label or 'Pièce')
        return f'{label} — {self.candidate}'


class Candidate(models.Model):
    STATUS_CHOICES = [
        ('inscrit', 'Inscrit'),
        ('valide', 'Validé'),
        ('absent', 'Absent'),
        ('admis', 'Admis'),
        ('eche', 'Échoué'),
        ('rattrapage', 'Rattrapage'),
    ]
    SERIES_CHOICES = [
        ('', '—'),
        ('scientifique', 'Scientifique'),
        ('litteraire', 'Littéraire'),
        ('stg', 'STG — Sciences et technologiques de gestion'),
        ('sti', 'STI — Sciences et techniques industrielles'),
    ]

    REGISTRATION_STATUS_CHOICES = [
        ('brouillon', 'Brouillon'),
        ('a_verifier', 'À vérifier'),
        ('valide', 'Validé'),
        ('rejete', 'Rejeté'),
    ]
    LANGUAGE_CHOICES = [
        ('', '—'), ('anglais', 'Anglais'), ('arabe', 'Arabe'),
        ('espagnol', 'Espagnol'), ('allemand', 'Allemand'),
    ]

    # ``student`` est facultatif : un candidat externe n'est pas inscrit comme élève
    # dans l'établissement (module distinct des inscriptions scolaires classiques).
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='exam_candidates',
                                null=True, blank=True)
    session = models.ForeignKey(ExamSession, on_delete=models.CASCADE, related_name='candidates')
    registration_number = models.CharField(max_length=30, unique=True, blank=True,
                                            verbose_name='Numéro de candidat')
    classroom = models.ForeignKey(ClassRoom, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='exam_candidates')
    is_external = models.BooleanField(default=False, verbose_name='Candidat externe')
    CANDIDATE_KIND_CHOICES = [
        ('regulier', 'Candidat régulier (élève de l’établissement)'),
        ('libre', 'Candidat libre (dossier spécifique)'),
    ]
    candidate_kind = models.CharField(max_length=10, choices=CANDIDATE_KIND_CHOICES,
                                      default='regulier', verbose_name='Type de candidature')
    official_number = models.CharField(max_length=30, blank=True,
                                       verbose_name='Numéro officiel de place')
    academy = models.CharField(max_length=150, blank=True,
                               verbose_name='Académie d’enseignement')

    # Identité du candidat externe (élève : ces données sont lues sur ``student``)
    external_matricule = models.CharField(max_length=30, blank=True, verbose_name='Matricule (externe)')
    external_last_name = models.CharField(max_length=100, blank=True, verbose_name='Nom (externe)')
    external_first_name = models.CharField(max_length=100, blank=True, verbose_name='Prénom (externe)')
    external_gender = models.CharField(max_length=1, choices=Student.GENDER_CHOICES, blank=True,
                                       verbose_name='Sexe (externe)')
    external_date_of_birth = models.DateField(null=True, blank=True,
                                              verbose_name='Date de naissance (externe)')

    # Identité / naissance (figées au moment de l'inscription)
    birth_place = models.CharField(max_length=120, blank=True, verbose_name='Lieu de naissance')
    school_name = models.CharField(max_length=200, blank=True, verbose_name='Établissement d’origine')

    # Identification / parents
    parent_name = models.CharField(max_length=200, blank=True, verbose_name='Nom du parent / tuteur')
    parent_phone = models.CharField(max_length=30, blank=True, verbose_name='Téléphone du parent')

    # Pièces du dossier
    photo = models.ImageField(upload_to='examens/photos/', blank=True, null=True)
    birth_certificate = models.FileField(upload_to='examens/pieces/', blank=True, null=True,
                                          verbose_name='Extrait de naissance')
    other_document = models.FileField(upload_to='examens/pieces/', blank=True, null=True,
                                       verbose_name='Autre pièce')

    # Examen
    registration_status = models.CharField(max_length=12, choices=REGISTRATION_STATUS_CHOICES,
                                            default='brouillon', verbose_name='Statut d’inscription')
    exam_center = models.CharField(max_length=150, blank=True, verbose_name='Centre d’examen')
    series = models.CharField(max_length=20, choices=SERIES_CHOICES, blank=True,
                              verbose_name='Série du BAC')
    speciality = models.CharField(max_length=120, blank=True,
                                   verbose_name='Spécialité / option')
    terminale_class = models.CharField(max_length=60, blank=True, verbose_name='Classe de Terminale')
    living_language = models.CharField(max_length=20, choices=LANGUAGE_CHOICES, blank=True,
                                        verbose_name='Langue vivante')
    subjects_options = models.TextField(blank=True, verbose_name='Matières et options')

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='inscrit',
                              verbose_name='Résultat / présence')
    exam_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                    verbose_name='Frais d’examen')
    fee_paid = models.BooleanField(default=False, verbose_name='Frais payés')
    notes = models.TextField(blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['student', 'session'], name='exam_unique_candidate',
            ),
            models.UniqueConstraint(
                fields=['session', 'official_number'], name='exam_unique_official_number',
                condition=models.Q(official_number__gt=''),
            ),
        ]
        ordering = ['registration_number', 'student__last_name']

    # ── Accès uniformes élève / candidat externe ──────────────────────────────
    @property
    def candidate_name(self):
        if self.student_id:
            return self.student.full_name
        return f'{self.external_last_name} {self.external_first_name}'.strip() or '—'

    @property
    def candidate_matricule(self):
        if self.student_id:
            return self.student.matricule
        return self.external_matricule

    @property
    def candidate_gender_display(self):
        if self.student_id:
            return self.student.get_gender_display()
        return dict(Student.GENDER_CHOICES).get(self.external_gender, '—')

    @property
    def candidate_birth_date(self):
        if self.student_id:
            return self.student.date_of_birth
        return self.external_date_of_birth

    def __str__(self):
        return f'{self.registration_number} — {self.candidate_name}'

    def save(self, *args, **kwargs):
        year = self.session.academic_year.name.replace('-', '')[-4:]
        if not self.registration_number:
            prefix = 'D' if self.session.type == 'def' else 'B'
            last = Candidate.objects.filter(
                registration_number__startswith=f'{prefix}{year}'
            ).order_by('-registration_number').values_list('registration_number', flat=True).first()
            n = 1
            if last:
                try:
                    n = int(last[-4:]) + 1
                except ValueError:
                    n = Candidate.objects.count() + 1
            self.registration_number = f'{prefix}{year}{n:04d}'
        if self.is_external and not self.external_matricule:
            prefix = f'EXT{year}'
            last = Candidate.objects.filter(
                external_matricule__startswith=prefix
            ).order_by('-external_matricule').values_list('external_matricule', flat=True).first()
            n = int(last[-4:]) + 1 if last and last[-4:].isdigit() else 1
            self.external_matricule = f'{prefix}{n:04d}'
        super().save(*args, **kwargs)
