from django.contrib import admin
from .models import SchoolSettings, SchoolPhoto, Establishment, Membership


@admin.register(SchoolSettings)
class SchoolSettingsAdmin(admin.ModelAdmin):
    list_display = ['name', 'city', 'phone', 'director_name']


@admin.register(SchoolPhoto)
class SchoolPhotoAdmin(admin.ModelAdmin):
    list_display = ('title', 'is_primary', 'created_at')


@admin.register(Establishment)
class EstablishmentAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'establishment_type', 'status', 'city', 'created_at')
    list_filter = ('establishment_type', 'status', 'education_level')
    search_fields = ('name', 'short_name', 'code', 'city', 'email')
    readonly_fields = ('created_at', 'updated_at')
    prepopulated_fields = {'slug': ('short_name',)}


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'establishment', 'role', 'is_active', 'created_at')
    list_filter = ('role', 'is_active', 'establishment')
    search_fields = ('user__username', 'user__email', 'establishment__name')
    readonly_fields = ('created_at', 'updated_at')
