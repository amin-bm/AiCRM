# -*- coding: utf-8 -*-
"""حساب کاربری: ثبت‌نام بدون شرکت، صفحهٔ انتظار، ساخت شرکت و سوییچ شرکت."""
from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required, login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import CompanyCreateForm, RegistrationForm
from .models import CompanyMember, Role, Status


def redirect_by_role(user):
    """مسیر پیش‌فرض بعد از ورود: مدیر→پنل، عضو فعال→داشبورد، بی‌عضویت→انتظار."""
    from .scoping import active_memberships, is_manager

    if user.is_superuser or is_manager(user):
        return 'panel:dashboard'
    if active_memberships(user).exists():
        return 'dashboard'
    return 'pending'


class RoleAwareLoginView(LoginView):
    template_name = 'registration/login.html'

    def get_success_url(self):
        from django.urls import reverse

        return reverse(redirect_by_role(self.request.user))


@login_not_required
def register(request):
    """ثبت‌نام ساده: نام کاربری/نام/ایمیل/تلفن/رمز — بدون هیچ خبری از شرکت‌ها."""
    if request.user.is_authenticated:
        return redirect(redirect_by_role(request.user))
    form = RegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()  # سیگنال: پروفایل + کد اختصاصی ساخته می‌شود
        login(request, user)
        messages.success(
            request,
            'حساب کاربری ساخته شد. کد اختصاصی‌ات را به مدیر شرکتت بده تا به تیم اضافه‌ات کند.',
        )
        return redirect('pending')
    return render(request, 'accounts/register.html', {'form': form})


def _create_company(request, form):
    """شرکت جدید + عضویت مدیرِ فعال برای سازنده + ست‌شدن به‌عنوان شرکت جاری."""
    with transaction.atomic():
        company = form.save(commit=False)
        company.owner = request.user
        company.save()
        CompanyMember.objects.create(
            user=request.user,
            company=company,
            role=Role.MANAGER,
            status=Status.ACTIVE,
            approved_by=request.user,
            approved_at=timezone.now(),
        )
    request.session['active_company_id'] = company.pk
    messages.success(
        request,
        f'شرکت «{company.name}» ساخته شد. حالا کارمندان را با کد اختصاصی‌شان به تیم اضافه کن.',
    )
    return redirect('panel:dashboard')


@login_required
def create_company(request):
    """ساخت شرکت جدید — از صفحهٔ انتظار یا دکمهٔ «شرکت جدید» در پنل."""
    form = CompanyCreateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        return _create_company(request, form)
    return render(request, 'accounts/create_company.html', {'form': form})


def _safe_next_url(request):
    """مقصد بازگشت بعد از سوییچ شرکت — فقط مسیرهای داخلی.

    ۱) فیلد پنهان ``next`` فرم سوییچ (همان صفحه‌ای که کاربر در آن است، با query)
    ۲) در غیاب آن، آدرس قبلی (Referer) اگر متعلق به همین سایت باشد
    ۳) در نهایت داشبورد فروشنده.
    """
    candidates = [request.POST.get('next') or '']
    referer = request.META.get('HTTP_REFERER') or ''
    if referer:
        parts = urlsplit(referer)
        if not parts.netloc or parts.netloc == request.get_host():
            # SplitResult متد get_full_path ندارد؛ مسیر+query دستی ساخته می‌شود
            path = parts.path or '/'
            candidates.append(f'{path}?{parts.query}' if parts.query else path)
    for url in candidates:
        # فقط مسیرهای داخلی (جلوگیری از open redirect)
        if url.startswith('/') and not url.startswith('//'):
            return url
    return reverse('dashboard')


@login_required
@require_POST
def switch_company(request, company_id):
    """سوییچ شرکت فعال (از سوییچر منوی هدر). فقط عضویت‌های «فعال».

    کاربر در همان صفحه‌ای می‌ماند و فقط داده‌ها به شرکت تازه تغییر می‌کنند.
    """
    member = get_member_or_404(request, company_id)
    request.session['active_company_id'] = member.company_id
    messages.success(request, f'شرکت فعال تغییر کرد: {member.company.name}')
    return redirect(_safe_next_url(request))


def get_member_or_404(request, company_id):
    from django.shortcuts import get_object_or_404

    return get_object_or_404(
        CompanyMember, user=request.user, company_id=company_id, status=Status.ACTIVE)


def pending(request):
    """صفحهٔ «در انتظار پیوستن به شرکت»: کد اختصاصی + ساخت شرکت."""
    user = request.user
    if not user.is_authenticated:
        return redirect('login')
    if user.is_superuser:
        return redirect('panel:dashboard')
    memberships = list(
        user.memberships.select_related('company').order_by('company__name'))
    if any(m.status == Status.ACTIVE for m in memberships):
        return redirect('dashboard')
    form = CompanyCreateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        return _create_company(request, form)
    return render(request, 'accounts/pending.html', {
        'profile': getattr(user, 'profile', None),
        'memberships': memberships,
        'form': form,
    })
