from django.contrib import admin

from .models import UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'status', 'position', 'join_code', 'created_at')
    list_filter = ('role', 'status')
    search_fields = ('user__username', 'user__first_name', 'user__last_name', 'join_code', 'position')
    autocomplete_fields = ('user', 'approved_by')
    readonly_fields = ('join_code', 'created_at', 'updated_at')
