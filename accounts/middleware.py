from django.shortcuts import redirect

EXEMPT_PREFIXES = (
    '/accounts/pending',
    '/accounts/logout',
    '/admin/',
    '/static/',
    '/favicon.ico',
)


class EmployeeApprovalMiddleware:
    """کارمندی که مدیر تأیید نکرده فقط صفحه «در انتظار تأیید» را می‌بیند."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and not user.is_superuser:
            profile = getattr(user, 'profile', None)
            path = request.path
            exempt = any(path.startswith(prefix) for prefix in EXEMPT_PREFIXES)
            if profile is not None and not exempt and profile.status != 'active':
                return redirect('pending')
        return self.get_response(request)
