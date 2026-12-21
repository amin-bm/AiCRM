# -*- coding: utf-8 -*-
"""سیگنال‌های اپ ledger.

دو کار انجام می‌دهد:

۱) وقتی ``CompanyMember`` با نقش ``manager`` ساخته می‌شود (مثلاً از CRM)، نقش
   و دسترسی «مدیر شرکت» در حسابداری خودکار داده می‌شود. اگر بعداً نقش عضو عوض
   شود، دسترسی دستی از طریق UI نقش‌ها مدیریت می‌شود.
۲) رویدادهای نشست (ورود / خروج / ورود ناموفق) در تاریخچه ثبت می‌شوند.
"""
import logging

from django.contrib.auth.signals import (
    user_logged_in, user_logged_out, user_login_failed,
)
from django.db.models.signals import post_save
from django.dispatch import receiver

from accounts.models import CompanyMember, Role

from .models import AuditLog
from .services.access import ensure_manager_access
from .services.audit import client_ip, log_event

logger = logging.getLogger(__name__)


@receiver(post_save, sender=CompanyMember, dispatch_uid='ledger_ensure_manager_access')
def create_manager_access(sender, instance, created, **kwargs):
    if not created or instance.company_id is None:
        return
    if instance.role != Role.MANAGER:
        return
    ensure_manager_access(instance)


# --- تاریخچهٔ نشست‌ها ------------------------------------------------------
# ``AuditLog.Action`` این سه اکشن را از اول اعلام کرده بود ولی هیچ‌جا نوشته
# نمی‌شدند: سطرِ «چه‌کسی، کی، از کدام IP وارد شد» غایب بود. برای سؤالی مثل
# «بعد از تسویهٔ چک، چه‌کسی وارد شد» این سطرهای مبنایی‌اند.


def _safe_session_event(action, *, user=None, username=None, request=None):
    """ثبتِ رویدادِ نشست، بی‌آنکه ورود/خروج را بشکند.

    جهتِ برخلافِ بقیهٔ ``log_event``ها: اگر ثبت لاگ بشکند، *نشست* باید ادامه
    پیدا کند — یعنی «تاریخچه» نباید به «قفل‌شدنِ کاربر» تبدیل شود. ولی سکوت
    هم قبول نیست، پس ``logger.exception`` می‌نویسد تا شکست در لاگِ سرور بماند
    و بعداً بتوان گفت چه روزهایی لاگِ نشست ندارند.
    """
    try:
        log_event(
            None, user, action,
            label='auth.session',
            obj_repr=username if username is not None else (str(user) if user is not None else ''),
            ip=client_ip(request),
        )
    except Exception:
        logger.exception('ثبت تاریخچهٔ نشست (%s) شکست خورد', action)


@receiver(user_logged_in, dispatch_uid='ledger_audit_login')
def audit_login(sender, request, user, **kwargs):
    _safe_session_event(AuditLog.Action.LOGIN, user=user, request=request)


@receiver(user_logged_out, dispatch_uid='ledger_audit_logout')
def audit_logout(sender, request, user, **kwargs):
    if user is None:
        # خروجِ نشستی که هیچ کاربری نداشت: نه سطرِ بی‌محتوا، نه سنجشی برای
        # «چه‌کسی خارج شد».
        return
    _safe_session_event(AuditLog.Action.LOGOUT, user=user, request=request)


@receiver(user_login_failed, dispatch_uid='ledger_audit_login_failed')
def audit_login_failed(sender, request, credentials, **kwargs):
    """ورودِ ناموفق: کاربر در ``credentials`` است، نه در ``user``.

    فقط *نامِ کاربری* ثبت می‌شود و هرگز رمز: این جدول append-only و
    غیرویرایشپذیر است، پس رمزِ اشتباه برای همیشه در دیتابیس می‌ماند.
    """
    _safe_session_event(
        AuditLog.Action.LOGIN_FAILED,
        username=(credentials or {}).get('username') or '',
        request=request,
    )
