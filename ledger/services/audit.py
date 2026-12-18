# -*- coding: utf-8 -*-
"""سرویس ثبت تاریخچهٔ عملیات (Audit Log) — فقط append، بدون ویرایش/حذف."""
from ..models import AuditLog


def log_event(company, user, action, obj=None, *, old=None, new=None, ip=None, extra=None):
    """ثبت یک رویداد. ``obj`` می‌تواند هر مدل با FK به شرکت باشد.

    - ``old``/``new`` دیکشنری JSON از تغییرات (قبل/بعد).
    - اگر ``user`` احراز هویت نشده باشد، ``user=None`` ثبت می‌شود.
    - خطا در ثبت لاگ نباید عملیات اصلی را بشکند؛ اما در تراکنش اتمیک
      صدا زده می‌شود تا «رویداد مالی بدون لاگ» نماند.
    """
    return AuditLog.objects.create(
        company=company,
        user=user if getattr(user, 'is_authenticated', False) else None,
        action=action,
        model_name=_model_label(obj),
        object_id=str(obj.pk) if obj is not None and getattr(obj, 'pk', None) is not None else '',
        object_repr=_obj_repr(obj),
        old_data=old,
        new_data=new,
        ip=ip,
    )


def _model_label(obj):
    """برچسب مدل مثل ``ledger.Voucher`` (به‌جای FK به contenttypes)."""
    if obj is None:
        return ''
    meta = obj._meta
    return f'{meta.app_label}.{meta.object_name}'


def _obj_repr(obj):
    if obj is None:
        return ''
    try:
        return str(obj)[:200]
    except Exception:  # pragma: no cover - __str__ هرگز نباید بشکند
        return ''
