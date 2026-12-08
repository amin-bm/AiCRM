from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


def manager_required(view_func):
    """فقط مدیر/صاحب شرکت اجازه دسترسی دارد."""
    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        user = request.user
        profile = getattr(user, 'profile', None)
        is_manager = user.is_superuser or bool(profile and profile.is_manager)
        if not is_manager:
            messages.error(request, 'این بخش فقط برای مدیر شرکت است.')
            return redirect('dashboard')
        request.user_profile = profile
        return view_func(request, *args, **kwargs)

    return _wrapped
