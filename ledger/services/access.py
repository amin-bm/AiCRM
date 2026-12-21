# -*- coding: utf-8 -*-
"""لایهٔ دسترسی: بررسی مجوز سمت سرور (هرگز فقط در UI).

منبع حقیقت: ``MemberAccess`` هر کاربر در هر شرکت. قوانین:
- ``is_superuser`` (پنل جنگو) → دسترسی کامل به همهٔ شرکت‌ها.
- عضوِ بدون ``MemberAccess`` → هیچ دسترسی (fallback امن).
- مدیر شرکت از طریق سیگنال (``signals.py``) خودکار نقش «مدیر شرکت» می‌گیرد.
"""
from functools import wraps

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction

from ..models import AccountRole, AuditLog, MemberAccess
from .audit import log_event

MANAGER_ROLE_NAME = 'مدیر شرکت'
ALL = '*'


def _payload(access):
    """اسنپ‌شات خوانا از یک تخصیص، برای ``old``/``new`` در ``AuditLog``.

    ``MemberAccess.__str__`` فقط شناسه‌هاست («۳ ← ۷»)؛ برای پاسخ‌دادن به سؤالِ
    حسابرس («این کاربر چه مجوزی داشت؟») نام نقش و خودِ فهرست مجوزها لازم است.
    """
    member, role = access.member, access.role
    return {
        'member_id': member.pk,
        'user': member.user.username,
        'company_id': member.company_id,
        'role': role.name if role is not None else None,
        'role_id': role.pk if role is not None else None,
        'permissions': list(role.permissions or []) if role is not None else [],
    }


def _locked(member_id):
    return (
        MemberAccess.objects
        .select_related('role', 'member__user')
        .filter(member_id=member_id)
        .first()
    )


def perms_of(user, company):
    """مجموعهٔ مجوزهای کاربر در یک شرکت (list[str] از کدهای نقش)."""
    if user.is_superuser:
        return [ALL]
    access = (
        MemberAccess.objects
        .select_related('role')
        .filter(
            member__user=user,
            member__company=company,
            member__status='active',
        )
        .first()
    )
    if access is None or access.role is None:
        return []
    return list(access.role.permissions or [])


def user_can(user, company, perm):
    """آیا کاربر این مجوز را در این شرکت دارد؟ (سمت سرور صدا زده شود.)"""
    from ..permissions import matches
    return matches(perms_of(user, company), perm)


def ensure_manager_access(member, *, via='signal:auto_manager'):
    """برای یک ``CompanyMember`` با نقش manager، نقش و دسترسی مدیر را تضمین می‌کند.

    در صورت نیاز نقش سیستمی «مدیر شرکت» را می‌سازد و ``MemberAccess`` می‌دهد.
    اگر از قبل دسترسی دارد، چیزی را تغییر نمی‌دهد (idempotent) و **سطری هم
    نمی‌نویسد** — تاریخچه باید «تغییر» را نشان بدهد، نه تکرارِ یک وضعیت.

    این مسیر *اعطای ``*`` (همه‌چیز، از جمله ``report.export``)* است و تا امروز
    هیچ سطرِ تاریخچه‌ای نداشت: هر مدیری که از CRM ساخته می‌شد، بی‌صدا full
    دسترسی می‌گرفت و پاسخِ «چه‌کسی، کِی این دسترسی را گرفت» جایی ثبت نمی‌شد.
    حالا همان‌جا سطرِ ``permission_change`` نوشته می‌شود.

    «عامل» (``user`` سطرِ تاریخچه) را از ``approved_by`` عضویت می‌گیریم: در این
    مسیر کسی نقش را «تخصیص» نداده، خودکار داده شده؛ تأییدکنندهٔ عضویت نزدیک‌ترین
    پاسخِ مسئول به آن است. اگر ثبت نشده باشد ``None`` می‌ماند (نه دروغ‌گفتن).
    """
    with transaction.atomic():
        role, role_created = AccountRole.objects.get_or_create(
            company_id=member.company_id,
            name=MANAGER_ROLE_NAME,
            defaults={
                'is_system': True,
                'permissions': [ALL],
            },
        )
        access, created = MemberAccess.objects.get_or_create(
            member_id=member.pk,
            defaults={'role': role},
        )
        if created:
            access = _locked(member.pk)
            actor = None
            if member.approved_by_id:
                actor = get_user_model().objects.filter(
                    pk=member.approved_by_id).first()
            log_event(
                member.company, actor, AuditLog.Action.PERMISSION_CHANGE,
                obj=access, old=None,
                new={**_payload(access), 'via': via, 'role_created': role_created},
                obj_repr=f'{access.member.user} ← {access.role}',
            )
    return access


def grant(member, role, assigned_by=None, ip=None):
    """اعطای یک نقش حسابداری به یک عضویت (ایجاد یا به‌روزرسانی ``MemberAccess``).

    امضا عمداً با ``revoke(member)`` قرینه است: منبع حقیقتِ دسترسی *عضویت* است
    («کدام عضویت، در کدام شرکت»)، نه «کاربر + شرکت». ساختن ``MemberAccess``
    از ``user``/``company`` یعنی یک کوئریِ اضافه روی ``CompanyMember`` که
    خودش هم می‌تواند به عضویتِ اشتباه برسد.

    نسخهٔ پیشین ``update_or_create(member__user=..., member__company=...)`` بود.
    آن traversal معتبر است (روی ``CompanyMember`` باز می‌شود)، پس در مسیرِ
    «سطر از قبل هست» نقش درست ویرایش می‌شد و خطایی هم نشان نمی‌داد — ولی در
    مسیرِ *ایجاد*، دجنگو فیلد ناشناخته را دور می‌ریخت و ``MemberAccess`` با
    ``member=NULL`` ساخته می‌شد → ``IntegrityError: null value in column
    "member_id"``. یعنی دقیقاً «اولین تخصیصِ نقش به یک کاربرِ تازه» می‌مرد.
    چون هیچ صدایش‌زنندهٔ زنده‌ای نداشت، اشکال هرگز خود را نشان نداد و تا با
    تستِ دستی کشف شد. ``ledger/tests_access.py`` حالا نگهبانش است.

    ``assigned_by`` فقط وقتی نوشته می‌شود که پاس داده شود: در
    ``update_or_create`` هرچه در ``defaults`` بیاید روی سطرِ موجود هم اعمال
    می‌شود، پس اگر بی‌قید و شرط می‌گذاشتیم، تخصیصِ دوبارهٔ نقش، تخصیص‌دهندهٔ
    اولیه را پاک می‌کرد.

    تاریخچه: این تابع ``permission_change`` می‌نویسد — با ``old`` و ``new``، تا
    سؤالِ «چه‌کسی مجوزِ چه‌کسی را چه‌وقت عوض کرد» پاسخ‌پذیر باشد. پیش‌تر آن
    اکشن در ``AuditLog.Action`` *تعریف شده ولی هیچ‌جا استفاده نشده* بود؛ یعنی
    خروجی‌گیریِ حسابرس لاگ داشت ولی *مجوزِ* خروجی‌گیری لاگ نداشت — یعنی همان
    نیمی که حسابرس می‌پرسد («چرا این کاربر مجوز داشت؟») بی‌پاسخ می‌ماند.

    اتمیک و **fail-closed**: اگر ``log_event`` بشکند، خودِ تخصیص هم برمی‌گردد
    (همان تصمیمِ «no audit ⇒ no export» برای مسیرِ پول). تخصیصِ بی‌تاریخچه از
    تخصیصِ ناموفق بدتر است.
    """
    # نگهبانِ بین‌شرکتی: ``perms_of`` نقش را از ``member__company`` پیدا می‌کند
    # ولی *مجوزها* از خودِ نقش می‌آیند؛ نقشِ شرکت «ب» روی عضویتِ شرکت «الف»
    # یعنی نشتیِ دسترسی بین دو شرکت. نقش‌ها در این طرح همیشه مال خودِ شرکت‌اند.
    if role is not None and role.company_id != member.company_id:
        raise ValueError('نقش متعلق به شرکت دیگری است؛ تخصیص بین‌شرکتی ممنوع است.')
    with transaction.atomic():
        before = _locked(member.pk)
        old = _payload(before) if before is not None else None
        defaults = {'role': role}
        if assigned_by is not None:
            defaults['assigned_by'] = assigned_by
        access, _ = MemberAccess.objects.update_or_create(member=member, defaults=defaults)
        log_event(
            member.company, assigned_by, AuditLog.Action.PERMISSION_CHANGE,
            obj=access, old=old,
            new={**_payload(_locked(member.pk)), 'via': 'grant'},
            obj_repr=f'{access.member.user} ← {access.role}',
            ip=ip,
        )
    return access


def revoke(member, assigned_by=None, ip=None):
    """سلب کامل دسترسی حسابداری یک عضو (member بدون access = بدون دسترسی).

    ``role`` *قبل* از حذف خوانده و به‌عنوان ``old`` ثبت می‌شود، وگرنه سطرِ
    تاریخچه می‌گفت «حذف شد» ولی نمی‌گفت «چه چیزی» حذف شد. اگر چیزی برای سلب
    نبود سطری نوشته نمی‌شود — تاریخچه ≠ ضربان‌قلب.
    """
    with transaction.atomic():
        before = _locked(member.pk)
        if before is None:
            return
        old = _payload(before)
        MemberAccess.objects.filter(member_id=member.pk).delete()
        log_event(
            member.company, assigned_by, AuditLog.Action.PERMISSION_CHANGE,
            obj=before, old=old, new=None,
            obj_repr=f'{old["user"]} ← {old["role"]}',
            ip=ip,
        )


def require_perm(perm):
    """Decorator برای Function-Based Viewها.

    Usage::

        @require_perm('voucher.create')
        def voucher_create(request, company_id):
            ...

    کاربر باید به ``company_id`` (پارامتر/kwargs) هم دسترسی داشته باشد؛
    خود View باید شرکت را از همان مسیر Resolve کند (جلوگیری از access
    بین‌شرکتی). در صورت نداشتن مجوز → ``PermissionDenied`` (403).
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            company = kwargs.get('company') or kwargs.get('company_obj')
            if company is None:
                raise PermissionDenied('شناسهٔ شرکت در پارامترهای view پیدا نشد.')
            if not user_can(request.user, company, perm):
                raise PermissionDenied('شما مجوز این عملیات را ندارید.')
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator
