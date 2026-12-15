# -*- coding: utf-8 -*-
from django.contrib import admin

from .models import CallSession


@admin.register(CallSession)
class CallSessionAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'tenant', 'member', 'deal', 'task', 'status', 'verdict', 'created_at')
    list_filter = ('status', 'verdict', 'tenant')
    search_fields = ('title', 'audio', 'member__username')
    readonly_fields = ('transcript', 'segments', 'analysis', 'analysis_data',
                       'pipeline_info', 'error_message', 'created_at', 'updated_at')
