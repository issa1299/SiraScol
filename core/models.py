from django.contrib.auth.models import User
from django.core.validators import RegexValidator
from django.db import models


class SchoolSettings(models.Model):
    """Paramètres généraux de l'établissement (une seule instance)"""
    name = models.CharField(max_length=200, blank=True, default='', verbose_name="Nom de l'école")
    short_name = models.CharField(max_length=50, blank=True, verbose_name='Sigle')
    motto = models.CharField(max_length=255, blank=True, verbose_name='Devise')
    address = models.TextField(blank=True, verbose_name='Adresse')
    city = models.CharField(max_length=100, blank=True, verbose_name='Ville')
    phone = models.CharField(max_length=30, blank=True, verbose_name='Téléphone')
    phone2 = models.CharField(max_length=30, blank=True, verbose_name='Téléphone 2')
    email = models.EmailField(blank=True)
    website = models.URLField(blank=True, verbose_name='Site web')
    establishment_type = models.CharField(
        max_length=50, blank=True, default='Polyvalent',
        verbose_name="Type d'établissement",
        help_text='Ex: Polyvalent, Primaire, Secondaire, Lycée',
    )
    establishment_status = models.CharField(
        max_length=30, blank=True, default='Privé',
        verbose_name='Statut',
        help_text='Ex: Privé, Public, Confessionnel',
    )
    country = models.CharField(max_length=80, blank=True, default='Mali', verbose_name='Pays')
    province = models.CharField(max_length=100, blank=True, verbose_name='Région / Province')
    commune = models.CharField(max_length=100, blank=True, verbose_name='Commune')
    district = models.CharField(max_length=100, blank=True, verbose_name='District / Cercle')
    inspection = models.CharField(max_length=150, blank=True, verbose_name='Inspection / CAP')
    maintenance_mode = models.BooleanField(default=False, verbose_name='Mode maintenance')
    cover_photo = models.ImageField(
        upload_to='school/covers/', blank=True, null=True,
        verbose_name='Photo de couverture',
    )
    logo = models.ImageField(upload_to='school/', blank=True, null=True, verbose_name='Logo')
    stamp = models.ImageField(
        upload_to='school/', blank=True, null=True,
        verbose_name='Cachet / tampon',
        help_text='Image du cachet de l\'école (PNG transparent recommandé). Affiché sur les bulletins.',
    )
    director_name = models.CharField(max_length=150, blank=True, verbose_name='Nom du directeur')
    academic_year_label = models.CharField(max_length=30, blank=True, verbose_name='Libellé année (ex: 2025-2026)')
    currency = models.CharField(max_length=10, default='FCFA', verbose_name='Devise')
    footer_text = models.CharField(max_length=255, blank=True, verbose_name='Texte pied de page bulletins')
    # En-tête bulletin (personnalisable — rien n'est imposé)
    header_left = models.CharField(
        max_length=200, blank=True,
        verbose_name='En-tête gauche (bulletin)',
        help_text='Ex: CAP de..., Inspection..., ou laissez vide',
    )
    header_right = models.CharField(
        max_length=200, blank=True,
        verbose_name='En-tête droite (bulletin)',
        help_text='Ex: devise, ou laissez vide',
    )
    bulletin_subtitle = models.CharField(
        max_length=150, blank=True,
        verbose_name='Sous-titre bulletin',
        help_text='Ex: Bulletin scolaire du 2e trimestre',
    )
    CARD_TEMPLATE_CHOICES = [
        ('official', 'Officiel (fond blanc)'),
        ('modern', 'Moderne (bleu nuit)'),
        ('classic', 'Classique (bleu roi)'),
        ('gold', 'Prestige (or & noir)'),
        ('green', 'Émeraude'),
        ('burgundy', 'Bordeaux'),
    ]
    card_template = models.CharField(
        max_length=20, default='official',
        choices=CARD_TEMPLATE_CHOICES,
        verbose_name='Modèle de carte scolaire',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Paramètres de l'école"
        verbose_name_plural = "Paramètres de l'école"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Singleton : une seule ligne
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1, defaults={'name': 'Mon École'})
        return obj


class SchoolPhoto(models.Model):
    """Photos de l'école (galerie / couverture)."""
    title = models.CharField(max_length=120, blank=True, verbose_name='Titre')
    image = models.ImageField(upload_to='school/photos/', verbose_name='Photo')
    is_primary = models.BooleanField(default=False, verbose_name='Photo principale')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Photo de l'école"
        verbose_name_plural = "Photos de l'école"
        ordering = ['-is_primary', '-created_at']

    def __str__(self):
        return self.title or f'Photo #{self.pk}'

    def save(self, *args, **kwargs):
        if self.is_primary:
            SchoolPhoto.objects.filter(is_primary=True).exclude(pk=self.pk).update(is_primary=False)
        super().save(*args, **kwargs)


class Notification(models.Model):
    """Notification interne affichée dans les portails dédiés."""

    CATEGORY_CHOICES = [
        ('note', 'Nouvelle note'),
        ('absence', 'Absence / retard'),
        ('annonce', 'Annonce'),
        ('devoir', 'Devoir'),
        ('emploi', 'Emploi du temps'),
        ('bulletin', 'Bulletin'),
        ('paiement', 'Paiement'),
        ('info', 'Information'),
    ]

    user = models.ForeignKey(
        'auth.User', on_delete=models.CASCADE, related_name='notifications',
    )
    title = models.CharField(max_length=200, verbose_name='Titre')
    establishment = models.ForeignKey(
        'core.Establishment', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='notifications', db_index=True, verbose_name='Établissement',
    )
    message = models.TextField(blank=True, verbose_name='Message')
    category = models.CharField(
        max_length=20, choices=CATEGORY_CHOICES, default='info',
    )
    link = models.CharField(max_length=255, blank=True, verbose_name='Lien')
    is_read = models.BooleanField(default=False, verbose_name='Lu')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Notification'
        verbose_name_plural = 'Notifications'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.title} — {self.user.username}'


class UserPermission(models.Model):
    """Permission individuelle accordée en plus du rôle (accès exceptionnel)."""
    user = models.ForeignKey(User, on_delete=models.CASCADE,
                             related_name='extra_permissions')
    permission = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)
    granted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='permissions_granted')
    granted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Permission individuelle'
        verbose_name_plural = 'Permissions individuelles'
        constraints = [
            models.UniqueConstraint(fields=['user', 'permission'],
                                    name='core_unique_user_permission'),
        ]
        ordering = ['user__username', 'permission']

    def __str__(self):
        return f'{self.user.username} — {self.permission}'


class Establishment(models.Model):
    """Établissement scolaire — socle multi-établissements (mission 02)."""
    TYPE_CHOICES = [
        ('public', 'Public'),
        ('prive', 'Privé'),
    ]
    LEVEL_CHOICES = [
        ('maternelle', 'Maternelle'),
        ('fondamental', 'Fondamental'),
        ('secondaire', 'Secondaire'),
        ('superieur', 'Supérieur'),
        ('multiple', 'Plusieurs niveaux'),
    ]
    STATUS_CHOICES = [
        ('en_attente', 'En attente'),
        ('actif', 'Actif'),
        ('suspendu', 'Suspendu'),
        ('desactive', 'Désactivé'),
    ]
    subdomain_validator = RegexValidator(
        regex=r'^[a-z0-9]+(?:-[a-z0-9]+)*$',
        message='Identifiant technique : lettres minuscules, chiffres et tirets uniquement.',
    )

    code = models.CharField(max_length=50, unique=True, verbose_name='Code unique')
    slug = models.SlugField(
        max_length=80, unique=True, validators=[subdomain_validator],
        verbose_name='Identifiant technique (sous-domaine)',
        help_text='Ex. ecole-exemple — sera utilisé pour ecole-exemple.sirascol.com '
                  '(sous-domaines non activés dans cette mission).',
    )
    name = models.CharField(max_length=200, verbose_name='Nom officiel')
    short_name = models.CharField(max_length=80, blank=True, verbose_name='Nom abrégé')
    establishment_type = models.CharField(max_length=10, choices=TYPE_CHOICES,
                                          default='public', verbose_name='Type')
    education_level = models.CharField(max_length=20, choices=LEVEL_CHOICES,
                                       default='multiple', verbose_name='Niveau d’enseignement')
    address = models.TextField(blank=True, verbose_name='Adresse')
    city = models.CharField(max_length=100, blank=True, verbose_name='Ville')
    region = models.CharField(max_length=100, blank=True, verbose_name='Région')
    country = models.CharField(max_length=80, default='Mali', verbose_name='Pays')
    phone = models.CharField(max_length=30, blank=True, verbose_name='Téléphone')
    email = models.EmailField(blank=True, verbose_name='Adresse e-mail')
    director_name = models.CharField(max_length=150, blank=True,
                                     verbose_name='Nom du directeur')
    logo = models.ImageField(upload_to='establishments/logos/', blank=True, null=True,
                             verbose_name='Logo')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES,
                              default='en_attente', verbose_name='Statut')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Établissement'
        verbose_name_plural = 'Établissements'
        ordering = ['name']

    def __str__(self):
        return self.short_name or self.name

    @property
    def is_accessible(self):
        return self.status == 'actif'


class Membership(models.Model):
    """Appartenance d'un utilisateur à un établissement, avec son rôle local."""
    ROLE_CHOICES = [
        ('directeur', 'Directeur'),
        ('secretaire', 'Secrétaire'),
        ('comptable', 'Comptable'),
        ('surveillant', 'Surveillant'),
        ('enseignant', 'Enseignant'),
        ('parent', 'Parent'),
        ('eleve', 'Élève'),
        ('admin', 'Administrateur (alias directeur)'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='memberships')
    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE,
                                      related_name='memberships')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    is_active = models.BooleanField(default=True, verbose_name='Actif')
    # Permissions propres à cette appartenance (non encore branchées sur can()
    # dans cette mission : la réécriture des permissions est prévue en mission 06).
    extra_permissions = models.JSONField(default=list, blank=True,
                                         verbose_name='Permissions propres')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Appartenance'
        verbose_name_plural = 'Appartenances'
        constraints = [
            models.UniqueConstraint(fields=['user', 'establishment'],
                                    name='core_unique_membership'),
        ]
        ordering = ['establishment__name', 'user__username']

    def __str__(self):
        return f'{self.user.username} — {self.establishment} ({self.get_role_display()})'

    def has_permission(self, permission):
        return permission in (self.extra_permissions or [])


class MembershipRole(models.Model):
    """Responsabilité complémentaire dans une appartenance (03c-1b).

    ``Membership.role`` reste le rôle principal pour la compatibilité avec
    l'existant ; cette table permet d'ajouter plusieurs responsabilités dans
    le même établissement sans dupliquer le compte utilisateur.
    """
    membership = models.ForeignKey(Membership, on_delete=models.CASCADE,
                                    related_name='roles')
    role = models.CharField(max_length=20, choices=Membership.ROLE_CHOICES)
    is_primary = models.BooleanField(default=False, verbose_name='Rôle principal')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Responsabilité d’appartenance'
        verbose_name_plural = 'Responsabilités d’appartenance'
        constraints = [
            models.UniqueConstraint(fields=['membership', 'role'],
                                    name='core_unique_membership_role'),
            models.UniqueConstraint(
                fields=['membership'], condition=models.Q(is_primary=True),
                name='core_unique_primary_membership_role',
            ),
        ]
        ordering = ['-is_primary', 'role']

    def __str__(self):
        return f'{self.membership} — {self.get_role_display()}'
