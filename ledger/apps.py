# -*- coding: utf-8 -*-
"""پیکربندی اپلیکیشن حسابداری و انبارداری."""
from django.apps import AppConfig


class LedgerConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'ledger'
    verbose_name = 'حسابداری و انبار'

    def ready(self):
        # سیگنال‌های «دسترسی خودکار» (عضو جدیدِ مدیر ← نقش مدیر شرکت)
        from . import signals  # noqa: F401
