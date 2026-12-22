# -*- coding: utf-8 -*-
"""تنظیمات حسابداری شرکت در پنل — یک صفحه، خواندن و نوشتن.

چرا این صفحه وجود دارد: ``LedgerSetting`` واسطه‌ای است که ``trading.services._settings``
و ``ledger.services.cheques`` از حساب‌های پیش‌فرضش سند می‌سازند؛ اما تا امروز
تنظیم‌کردنش فقط از ادمین جنگو ممکن بود، یعنی عملاً فقط سوپریوزر. نتیجه: مدیر
شرکتی که دسترسی ترمینال ندارد، همان پیامی را می‌بیند که کاربر عادی را به دنیای
دیگری می‌فرستد.

گیت‌ها: ``setting.view`` برای صفحه و ``setting.edit`` برای ذخیره؛ کاربری که فقط
دیدن دارد، فرم را غیرفعال می‌بیند و دروازهٔ POST هم بسته است (غیرفعال‌کردن در
تمپلیت محافظت نیست).

``_resolve_company`` و ``active_company_id`` را از ``ledger.views`` قرض می‌گیریم:
قانون این‌که کاربر نتواند با ``?company=`` شرکتی را ببیند که عضوش نیست، باید
در همه‌جا دقیقاً یکی باشد؛ دو پیاده‌سازیِ متفاوت یعنی یکی‌شان در بری‌آپتر از
قانون بیرون می‌ماند.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import (PermissionDenied,
                                    ValidationError)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .models import Account
from .services.access import user_can
from .services.company_settings import (ACCOUNT_FIELDS,
                                       ACCOUNT_FIELD_NAMES,
                                       get_setting,
                                       save_setting)
from .views import _resolve_company

PERM_VIEW = 'setting.view'
PERM_EDIT = 'setting.edit'


def _gate(request, user, *perms):
    """(شرکت، خطا) — یا ``PermissionDenied`` که خود ویو بالا می‌برد.

    ``_resolve_company`` خودش برای کاربرِ عضو‌نشده
    ``PermissionDenied`` می‌دهد و میدل‌ور اول کاربر را به صف تأیید می‌فرستد؛
    این‌جا فقط لایهٔ مجوزِ خودِ ماژول اضافه می‌شود.

    چرا ``*perms`` و نه یک مجوز؟ دروازهٔ GET با «دیدن **یا** ویرایش» باز می‌شود
    (``_gate(request, user, PERM_VIEW, PERM_EDIT)``). اگر فقط ``setting.edit``
    اعطا شده باشد و کاربر صفحه را نبیند، هیچ‌وقت فرم را باز نمی‌کند که ذخیره
    کند -- یعنی مجوزی که داده شده اما بی‌استفاده است، و کاربر فکر می‌کند سیستم
    خراب است. دروازهٔ POST فقط ``setting.edit`` را می‌خواهد و همین‌قدر سخت
    می‌ماند.
    """
    company = _resolve_company(request, user)
    if company is None:
        messages.info(request, 'برای دیدن تنظیمات حسابداری باید عضو یک شرکت باشید.')
        return None, redirect('dashboard')
    if not any(user_can(user, company, perm) for perm in perms):
        raise PermissionDenied
    return company, None


def _field_rows(setting, posted=None):
    """ردیف‌های فرم: هر فیلد با برچسب و مقدارِ انتخاب‌شده (به‌صورت رشته).

    مقدار به *رشته* داده می‌شود چون ``<option value>`` همیشه رشته است؛ اگر
    pk عدد بماند، تمپلیت مجبور می‌شود خودش تبدیل کند و همان‌جاست که انتخابِ
    اشتباه بی‌صدا می‌شود.
    """
    rows = []
    for name, label in ACCOUNT_FIELDS:
        account = getattr(setting, name, None) if setting is not None else None
        if posted is not None and name in posted:
            selected = str(posted[name] or '')
        else:
            selected = str(account.pk) if account is not None else ''
        rows.append({'field': name, 'label': label, 'account': account,
                     'selected': selected})
    return rows


def _error_items(errors):
    """``{'ar_account': ['…']}`` → ``[{'field','label','messages'}]``.

    برچسبِ فارسی از خودِ ``ACCOUNT_FIELDS`` می‌آید و نه از یک نگاشتِ موازی در
    تمپلیت: دو فهرستِ موازی دیر یا زود از هم جدا می‌افتند و کاربر خطایی می‌بیند
    که با نامِ انگلیسیِ نامیدان نوشته شده است.
    """
    labels = dict(ACCOUNT_FIELDS)
    labels.setdefault('currency_unit', 'واحد پول')
    return [{'field': f, 'label': labels.get(f, f), 'messages': msgs}
            for f, msgs in (errors or {}).items()]


def _context(request, user, company, *, setting, can_edit, errors=None,
             posted=None):
    fy = company.fiscal_years.filter(is_active=True).first()
    fields = _field_rows(setting, posted)
    return {
        'page_title': 'تنظیمات حسابداری',
        'page_sub': 'حساب‌های پیش‌فرضِ ماژول‌های خرید/فروش/چک و واحد پول شرکت',
        'active_page': 'settings',
        'company': company,
        'fiscal_year': fy,
        'can_edit': can_edit,
        'setting': setting,
        'fields': fields,
        'errors': errors or {},
        'error_items': _error_items(errors),
        # مقدارِ *posted* عیناً بازتاب می‌شود (حتی تهی): اگر پس از یک
        # خطایی دیگر دوباره «تومان» نشان داده شود، کاربر می‌پندارد
        # ورودیه‌اش ذخیره شده است.
        'currency_unit': (posted['currency_unit']
                          if posted and 'currency_unit' in posted
                          else (setting.currency_unit if setting else 'تومان')),
        # فقط حساب‌های *قابل‌ثبت و فعالِ همین شرکت*: پیشنهادِ حسابِ گروهی در
        # لیست، یعنی کاربر همان‌جا خطای اعتبارسنجی می‌گیرد.
        'accounts': (Account.objects
                     .filter(company=company, is_active=True, is_postable=True)
                     .only('pk', 'code', 'name')
                     .order_by('code', 'id')),
    }


@login_required
@require_GET
def panel_settings(request):
    """نمایش تنظیمات (خواندن). چیزی نمی‌نویسد."""
    user = request.user
    company, denied = _gate(request, user, PERM_VIEW, PERM_EDIT)
    if denied is not None:
        return denied
    return render(request, 'ledger/setting_form.html',
                  _context(request, user, company,
                           setting=get_setting(company),
                           can_edit=user_can(user, company, PERM_EDIT)))


@login_required
@require_POST
def panel_settings_save(request):
    """ذخیرهٔ تنظیمات + یک سطر تاریخچه (کارِ سرویس است، نه اینجا)."""
    user = request.user
    company, denied = _gate(request, user, PERM_EDIT)
    if denied is not None:
        return denied
    # فقط نامیدان‌هایی که در POST *حاضر*اند: فرمِ HTML هر یازده فیلد را
    # می‌فرستد، اما اگر صداکننده‌ای فقط بخشی را بفرستد، بقیه نباید بی‌صدا
    # پاک شوند. سرویس «به‌روزرسانی جزئی» را پشتیبانی می‌کند و این قرارداد
    # باید از دروازهٔ ویو هم دیده شود؛ وگرنه فرستادنِ یک فیلد، بقیهٔ
    # حساب‌های پیش‌فرض را پاک می‌کند و ماژول‌های خرید/فروش سند نمی‌سازند.
    accounts = {name: request.POST[name]
                for name in ACCOUNT_FIELD_NAMES if name in request.POST}
    try:
        save_setting(company, user, currency_unit=request.POST.get('currency_unit'),
                     accounts=accounts)
    except ValidationError as exc:
        messages.error(request, 'تنظیمات ذخیره نشد؛ خطاهای زیر را برطرف کنید.')
        ctx = _context(request, user, company, setting=get_setting(company),
                       can_edit=True, errors=getattr(exc, 'message_dict', {}),
                       posted=request.POST)
        return render(request, 'ledger/setting_form.html', ctx)
    messages.success(request, 'تنظیمات حسابداری ذخیره شد.')
    # بازگشت به صفحهٔ *خواندنی*، نه به ``request.path``: آن‌جا همان مسیرِ
    # POST-only است و ``require_GET`` روی آن یک GET بعدی (یا refresh مرورگر)
    # را ۴۰۵ می‌دهد -- یعنی کاربر بلافاصله بعد از «ذخیره شد» صفحهٔ خطا می‌دید.
    # ``company`` را نگه می‌داریم تا سوپرکاربر بعد از ذخیره سرِ شرکتِ دیگری
    # نایستد؛ عددِ خراب رد می‌شود چون ``_resolve_company`` هم نادیده‌اش می‌گیرد.
    target = reverse('ledger:panel_settings')
    cid = request.POST.get('company') or request.GET.get('company')
    if cid and str(cid).strip().isdigit():
        target = f'{target}?company={cid.strip()}'
    return redirect(target)
