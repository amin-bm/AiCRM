# -*- coding: utf-8 -*-
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

from .scoping import is_manager


def manager_required(view_func):
    """پنل مدیریت: سوپرکاربر یا مدیرِ فعال در «شرکت جاری».

    نقش به‌ازای شرکت است: کسی که در شرکت A کارمند و در B مدیر است، فقط در
    بستر شرکت B به پنل دسترسی دارد (با سوییچر هدر بین شرکت‌ها جابه‌جا شود).
    """

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        user = request.user
        company = getattr(request, 'active_company', None)
        if not is_manager(user, company):
            messages.error(request, 'این بخش فقط برای مدیر شرکت (در شرکت انتخاب‌شده) است.')
            return redirect('dashboard')
        return view_func(request, *args, **kwargs)

    return _wrapped
