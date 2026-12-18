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


def grant(user, company, role):
    """اعطای نقش حسابداری به یک عضو شرکت (update or create)."""
    access, _ = MemberAccess.objects.update_or_create(
        member__user=user, member__company=company,
        defaults={'role': role},
    )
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
