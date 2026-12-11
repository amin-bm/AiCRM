from django.contrib import admin

from .models import CompanyMember, UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'join_code', 'phone', 'created_at')
    search_fields = ('user__username', 'user__first_name', 'user__last_name', 'join_code')
    raw_id_fields = ('user',)
    readonly_fields = ('join_code', 'created_at', 'updated_at')


@admin.register(CompanyMember)
class CompanyMemberAdmin(admin.ModelAdmin):
    list_display = ('user', 'company', 'role', 'status', 'department', 'position', 'created_at')
    list_filter = ('role', 'status', 'company')
    search_fields = ('user__username', 'user__first_name', 'user__last_name',
                     'department', 'position', 'company__name')
    raw_id_fields = ('user', 'company', 'approved_by')
    readonly_fields = ('created_at', 'updated_at')
