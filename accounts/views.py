from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required, login_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from .forms import RegistrationForm
from .models import UserProfile


def redirect_by_role(user):
    """مدیر به پنل مدیریت، کارمند فعال به داشبورد، کارمند در انتظار به صفحه انتظار."""
    profile = getattr(user, 'profile', None)
    if user.is_superuser or (profile and profile.is_manager):
        return 'panel:dashboard'
    if profile and profile.status == UserProfile.Status.PENDING:
        return 'pending'
    return 'dashboard'


class RoleAwareLoginView(LoginView):
    template_name = 'registration/login.html'

    def get_success_url(self):
        from django.urls import reverse

        return reverse(redirect_by_role(self.request.user))


@login_not_required
def register(request):
    if request.user.is_authenticated:
        return redirect(redirect_by_role(request.user))

    form = RegistrationForm(request.POST or None)
    if request.method == 'POST':
        if form.is_valid():
            user = form.save()
            profile = user.profile
            role = form.cleaned_data['role']
            profile.role = role
            profile.position = form.cleaned_data.get('position', '')
            profile.phone = form.cleaned_data.get('phone', '')
            # sync_with_role کد عضویت و وضعیت را تنظیم می‌کند و نام فیلدهای تغییریافته را می‌دهد.
            changed = profile.sync_with_role()
            # نقش، سمت و شماره تماس هم باید ذخیره شوند وگرنه در دیتابیس نمی‌نشینند.
            fields = list(dict.fromkeys(changed + ['role', 'position', 'phone', 'status', 'updated_at']))
            profile.save(update_fields=fields)
            if role == UserProfile.Role.MANAGER:
                login(request, user)
                messages.success(request, 'خوش آمدید! پنل مدیریت آماده است.')
                return redirect('panel:dashboard')
            # کارمند: کد عضویت یکتا می‌گیرد و منتظر تأیید مدیر می‌ماند.
            login(request, user)
            messages.success(request, 'ثبت‌نام انجام شد. کد عضویت خود را به مدیر بدهید.')
            return redirect('pending')
        else:
            messages.error(request, 'لطفاً خطاهای فرم ثبت‌نام را برطرف کنید.')

    return render(request, 'accounts/register.html', {'form': form})


@login_required
def pending(request):
    """صفحه «در انتظار تأیید مدیر» + نمایش کد عضویت."""
    profile = request.user.profile
    return render(request, 'accounts/pending.html', {'profile': profile})
