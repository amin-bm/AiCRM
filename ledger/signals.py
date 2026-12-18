# -*- coding: utf-8 -*-
"""سیگنال‌های اپ ledger.

فقط یک کار: وقتی ``CompanyMember`` با نقش ``manager`` ساخته می‌شود
(مثلاً از CRM)، نقش و دسترسی «مدیر شرکت» در حسابداری خودکار داده می‌شود.
اگر بعداً نقش عضو عوض شود، دسترسی دستی از طریق UI نقش‌ها مدیریت می‌شود.
"""
from django.db.models.signals import post_save
from django.dispatch import receiver

from accounts.models import CompanyMember, Role

from .services.access import ensure_manager_access


@receiver(post_save, sender=CompanyMember, dispatch_uid='ledger_ensure_manager_access')
def create_manager_access(sender, instance, created, **kwargs):
    if not created or instance.company_id is None:
        return
    if instance.role != Role.MANAGER:
        return
    ensure_manager_access(instance)
