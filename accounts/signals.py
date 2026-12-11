# -*- coding: utf-8 -*-
"""سیگنال‌های کاربر: ساخت پروفایل + کد اختصاصی برای هر کاربر جدید."""
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import UserProfile, generate_join_code


@receiver(post_save, sender=User)
def ensure_profile(sender, instance, created, **kwargs):
    """برای هر کاربر: پروفایل را تضمین و کد اختصاصی بدهد.

    کد، «کد اختصاصی کاربر» است (سطح کاربر، نه شرکت): مدیر هر شرکتی
    با همین کد کاربر را به تیم خودش اضافه می‌کند. سوپرکاربر کد نمی‌گیرد.
    """
    profile, _ = UserProfile.objects.get_or_create(user=instance)
    if not instance.is_superuser and not profile.join_code:
        profile.join_code = generate_join_code()
        profile.save(update_fields=['join_code', 'updated_at'])
