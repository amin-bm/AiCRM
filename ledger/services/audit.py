# -*- coding: utf-8 -*-
"""سرویس ثبت تاریخچهٔ عملیات (Audit Log) — فقط append، بدون ویرایش/حذف."""
from ..models import AuditLog


class UnknownAuditAction(ValueError):
    """اکشنی که در ``AuditLog.Action``/``DYNAMIC_ACTIONS`` اعلام نشده است.

    «بی‌صدا بنویس» عمداً گزینه نیست: سطرِ تاریخچه‌ای که اکشنِ اعلام‌نشده دارد
    از فیلترِ ادمین بیرون می‌افتد، یعنی رویداد ثبت شده ولی برای آدمِ حسابرس
    *نیست*. بهتر است صدا بلند شود و توسعه‌دهنده enum را کامل کند.
    """


def is_declared(action):
    """آیا ``action`` جزو اکشن‌های اعلام‌شده است؟ (ایستا، یا پیشوندِ پویا)

    برای اکشنِ پویا باید *واریانت* هم باشد: ``inventory.movement.`` خالی
    (و ``inventory.movement`` بی‌نقطه) رد می‌شود، چون سطرِ تکه‌شده با هیچ ردیفی
    از فیلترِ ادمین نمی‌خواند — همان «گمنام»ی که این دروازه آمد جلوش را بگیرد.
    """
    action = str(action)
    if action in AuditLog.Action.values:
        return True
    prefix, _, variant = action.rpartition('.')
    return bool(variant) and prefix in AuditLog.DYNAMIC_ACTIONS


def client_ip(request):
    """IPِ عملیات — سطرِ تاریخچهٔ بی‌IP، نصفِ سند است."""
    return request.META.get('REMOTE_ADDR') if request is not None else None


def log_event(company, user, action, obj=None, *, old=None, new=None, ip=None,
              label=None, obj_repr=None):
    """ثبت یک رویداد. ``obj`` می‌تواند هر مدل با FK به شرکت باشد.

    - ``old``/``new`` دیکشنری JSON از تغییرات (قبل/بعد).
    - اگر ``user`` احراز هویت نشده باشد، ``user=None`` ثبت می‌شود.
    - خطا در ثبت لاگ نباید عملیات اصلی را بشکند؛ اما در تراکنش اتمیک
      صدا زده می‌شود تا «رویداد مالی بدون لاگ» نماند.

    ``label``/``obj_repr`` برای رویدادهایی که *شیء ORM ندارند*: خروجی‌گیری
    گزارش (``finreports``) روی هیچ ردیفی نوشته نمی‌شود، ولی «چه‌کسی چه
    گزارشی را بیرون برد» همان چیزی است که حسابرس می‌خواهد. بدون این دو
    پارامتر،``model_name``/``object_repr`` خالی ثبت می‌شد و فهرستِ تاریخچه
    در ادمین فقط «خروجی‌گیری —» نشان می‌داد؛ یعنی سطرِ بی‌محتوا. با آن‌ها
    سطر به «خروجی‌گیری — تراز آزمایشی» خوانده می‌شود.

    توجه: این سرویس *عمداً* خطا را نمی‌خورد. اگر ثبت لاگ شکست بخورد، صدا
    زننده تصمیم می‌گیرد: یا عملیات بی‌لاگ ادامه می‌یابد یا بی‌لاگ نمی‌ماند.
    برای «خروجی‌گیری» تصمیمِ دوم گرفته شده (no audit ⇒ no export)، چون
    فایلِ اکسل یک‌بار دانلود شود دیگر برنمی‌گردد.

    استثنا: اکشنِ اعلام‌نشده *همیشه* خطاست (``UnknownAuditAction``). این
    تایپو را به سطرِ تاریخچه تبدیل نمی‌کند؛ به خطای برنامه تبدیل می‌کند، چون
    سطرِ گمنام از فیلترِ ادمین بیرون می‌افتد.
    """
    if not is_declared(action):
        raise UnknownAuditAction(
            f'اکشن {action!r} اعلام نشده است. اول آن را به ``AuditLog.Action`` '
            f'(ایستا) یا ``AuditLog.DYNAMIC_ACTIONS`` (پویا) اضافه کنید؛ '
            f'وگرنه سطر در فیلترِ تاریخچهٔ ادمین دیده نمی‌شود.')
    return AuditLog.objects.create(
        company=company,
        user=user if getattr(user, 'is_authenticated', False) else None,
        action=action,
        model_name=(label if label is not None else _model_label(obj))[:60],
        object_id=str(obj.pk) if obj is not None and getattr(obj, 'pk', None) is not None else '',
        object_repr=(_obj_repr(obj) if obj_repr is None else str(obj_repr))[:200],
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
