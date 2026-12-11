# -*- coding: utf-8 -*-
"""دادهٔ سوییچر شرکت در همهٔ قالب‌ها."""
from .scoping import is_manager


def company_context(request):
    user = getattr(request, 'user', None)
    if not (user is not None and user.is_authenticated) or user.is_superuser:
        # سوپرکاربر بدون محدودیت شرکت است؛ سوییچری نیاز ندارد.
        return {
            'company_memberships': [],
            'active_company': None,
            'active_membership': None,
            'can_manage_anywhere': True,
            # لینک «پنل مدیریت» در قالب فروشنده: سوپرکاربر همیشه می‌بیند.
            'can_manage': True,
        }
    memberships = list(
        user.memberships.filter(status='active')
        .select_related('company')
        .order_by('company__name')
    )
    active_company = getattr(request, 'active_company', None)
    return {
        'company_memberships': memberships,
        'active_company': active_company,
        'active_membership': getattr(request, 'active_membership', None),
        'can_manage_anywhere': is_manager(user),
        # لینک «پنل مدیریت» فقط وقتی معنا دارد که کاربر مدیرِ «شرکت فعال» باشد
        # (پنل در بستر شرکت فعال کار می‌کند؛ وگرنه manager_required رد می‌کند).
        'can_manage': is_manager(user, active_company),
    }
