# -*- coding: utf-8 -*-
"""لایهٔ دسترسی: بررسی مجوز سمت سرور (هرگز فقط در UI).

منبع حقیقت: ``MemberAccess`` هر کاربر در هر شرکت. قوانین:
- ``is_superuser`` (پنل جنگو) → دسترسی کامل به همهٔ شرکت‌ها.
- عضوِ بدون ``MemberAccess`` → هیچ دسترسی (fallback امن).
- مدیر شرکت از طریق سیگنال (``signals.py``) خودکار نقش «مدیر شرکت» می‌گیرد.
"""
from functools import wraps

from django.core.exceptions import PermissionDenied

from ..models import AccountRole, MemberAccess

MANAGER_ROLE_NAME = 'مدیر شرکت'
ALL = '*'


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


def ensure_manager_access(member):
    """برای یک ``CompanyMember`` با نقش manager، نقش و دسترسی مدیر را تضمین می‌کند.

    در صورت نیاز نقش سیستمی «مدیر شرکت» را می‌سازد و ``MemberAccess`` می‌دهد.
    اگر از قبل دسترسی دارد، چیزی را تغییر نمی‌دهد (idempotent).
    """
    role, _ = AccountRole.objects.get_or_create(
        company_id=member.company_id,
        name=MANAGER_ROLE_NAME,
        defaults={
            'is_system': True,
            'permissions': [ALL],
        },
    )
    access, _ = MemberAccess.objects.get_or_create(
        member_id=member.pk,
        defaults={'role': role},
    )
    return access


def grant(member, role, assigned_by=None):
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
    """
    # نگهبانِ بین‌شرکتی: ``perms_of`` نقش را از ``member__company`` پیدا می‌کند
    # ولی *مجوزها* از خودِ نقش می‌آیند؛ نقشِ شرکت «ب» روی عضویتِ شرکت «الف»
    # یعنی نشتیِ دسترسی بین دو شرکت. نقش‌ها در این طرح همیشه مال خودِ شرکت‌اند.
    if role is not None and role.company_id != member.company_id:
        raise ValueError('نقش متعلق به شرکت دیگری است؛ تخصیص بین‌شرکتی ممنوع است.')
    defaults = {'role': role}
    if assigned_by is not None:
        defaults['assigned_by'] = assigned_by
    access, _ = MemberAccess.objects.update_or_create(member=member, defaults=defaults)
    return access


def revoke(member):
    """سلب کامل دسترسی حسابداری یک عضو (member بدون access = بدون دسترسی)."""
    MemberAccess.objects.filter(member=member).delete()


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
