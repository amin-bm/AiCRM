# -*- coding: utf-8 -*-
"""میدل‌ور «شرکت فعال» + مسدودسازی کاربر بی‌عضویت."""
from django.shortcuts import redirect

EXEMPT_PREFIXES = (
    '/accounts/pending',
    '/accounts/logout',
    '/accounts/create-company/',
    '/accounts/switch-company/',
    '/admin/',
    '/static/',
    '/favicon.ico',
)
SESSION_KEY = 'active_company_id'


class ActiveCompanyMiddleware:
    """شرکت فعال درخواست را تعیین می‌کند و بی‌عضویت‌ها را به صفحهٔ انتظار می‌فرستد.

    - سوپرکاربر: بدون محدودیت (``active_company=None`` یعنی همهٔ داده).
    - کاربر عادی: شرکت‌های «فعال»ش از session انتخاب می‌شود؛ اگر شرکت فعال
      نامعتبر/نداشته باشد، پیش‌فرض = شرکتی که در آن مدیر است (بعد به‌ترتیب نام).
    - بدون عضویت فعال → صفحهٔ «در انتظار پیوستن به شرکت» (کد اختصاصی + ساخت شرکت).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.active_company = None
        request.active_membership = None
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated or user.is_superuser:
            return self.get_response(request)

        from .models import CompanyMember, Role

        memberships = list(
            user.memberships.filter(status='active').select_related('company')
        )
        # ترتیب پیش‌فرض: اول شرکت‌هایی که کاربر در آن‌ها مدیر است، بعد نام شرکت.
        memberships.sort(key=lambda m: (m.role != Role.MANAGER, m.company.name))
        wanted = request.session.get(SESSION_KEY)
        active = next((m.company for m in memberships if m.company_id == wanted), None)
        if active is None and memberships:
            active = memberships[0].company
        if active is not None:
            request.session[SESSION_KEY] = active.pk
            request.active_company = active
            request.active_membership = next(
                (m for m in memberships if m.company_id == active.pk), None)

        path = request.path
        exempt = any(path.startswith(prefix) for prefix in EXEMPT_PREFIXES)
        if active is None and not exempt:
            return redirect('pending')
        return self.get_response(request)
