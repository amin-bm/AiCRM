# -*- coding: utf-8 -*-
"""ویوهای گزارش مالی — فقط خواندنی، با گیت دسترسی سمت سرور."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from core.jalali import parse_date_flex
from django.views.decorators.http import require_GET

from accounts.models import CompanyMember
from companies.models import Company
from ledger.services.access import user_can

from .services import account_ledger, cashbank, journal, partyledger, reports, stockrecon, stockval, xlsx

PERM_VIEW = 'report.view'
PERM_FIN = 'report.financial'
PERM_EXPORT = 'report.export'   # خروجی اکسل: از «دیدن صفحه» جداست


def _resolve_company(request, user):
    """سوپریوزر با ?company= شرکت دلخواه می‌گیرد؛ بقیه عضو فعال‌شان."""
    if user.is_superuser:
        cid = request.GET.get('company')
        if cid:
            try:
                c = Company.objects.filter(pk=int(cid)).first()
                if c:
                    return c
            except (TypeError, ValueError):
                pass
        return Company.objects.order_by('pk').first()
    m = (CompanyMember.objects.filter(user=user, status='active')
         .select_related('company').order_by('pk').first())
    return m.company if m else None


def _context(request, user):
    company = _resolve_company(request, user)
    ctx = {
        'company': company,
        'can_financial': bool(company) and user_can(user, company, PERM_FIN),
        'can_export': bool(company) and user_can(user, company, PERM_EXPORT),
        'fiscal_years': reports.company_fiscal_years(company),
    }
    ctx['fiscal_year'] = reports.resolve_fiscal_year(company, request.GET.get('fy'))
    return company, ctx


def _guard(request, user, company):
    """دروازهٔ مشترک همهٔ گزارش‌ها.

    دو کار می‌کند و هر دو باید *با ریکوئستِ خودش* انجام شوند:

    - شرکتِ ندارد → صفحهٔ صریحِ «عضوی در هیچ شرکتی ندارید». قبلاً تمپلیتِ خودِ
      گزارش با یک پرچم رندر می‌شد، ولی هیچ‌کدام از تمپلیت‌ها آن پرچم را نمی‌خواندند:
      کاربر صفحهٔ بی‌داده و بی‌توضیح می‌دید. حالا یک تمپلیتِ مستقل است.
    - مجوز ``report.view`` را دارد؟ اگر نه ``403``. بدون شرکت هرگز به این مرحله
      نمی‌رسیم (``user_can`` با ``company=None`` معنا ندارد).

    ``request`` صریح پاس داده می‌شود، نه از یک سراسری: سراسری بین ریکوئست‌های
    هم‌زمانِ چند ترد به اشتباه مشترک می‌شد و ریکوئستِ *کاربر دیگر* روی پاسخ
    کاربر فعلی رندر می‌شد (و ``stock_value``/``stock_recon`` اصلاً آن را مقدار
    نمی‌دادند → ``render(None, ...)``).
    """
    if company is None:
        return render(request, 'finreports/no_company.html',
                      {'no_company': True, 'company': None,
                       'fiscal_years': [], 'fiscal_year': None,
                       'can_financial': False, 'can_export': False})
    if not user_can(user, company, PERM_VIEW):
        raise PermissionDenied
    return None


@login_required
@require_GET
def hub(request):
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err
    return render(request, 'finreports/hub.html', ctx)


@login_required
@require_GET
def trial_balance(request):
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err
    ctx['tb'] = reports.get_trial_balance(company, ctx['fiscal_year'])
    if xlsx.wants(request):
        xlsx.ensure(user, company)   # گیت، پیش از هر تصمیمِ OTHER دربارهٔ فیلتر
        return xlsx.export(request, user, company, 'تراز آزمایشی',
                           xlsx.trial_balance_sheets(ctx), 'trial-balance')
    return render(request, 'finreports/trial_balance.html', ctx)


@login_required
@require_GET
def account_ledger_view(request):
    """دفتر معین: گردش یک حساب و پرده‌برداری از تراز آزمایشی.

    گیت‌ها: ``report.view`` برای خودِ صفحه (همراه تراز آزمایشی) و
    ``voucher.view`` فقط برای *لینک‌شدنِ* شمارهٔ سند؛ بدون آن شمارهٔ سند
    متنِ بی‌لینک است تا وجود/آدرس اسناد فاش نشود.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err

    ctx['can_voucher'] = user_can(user, company, 'voucher.view')
    ctx['account_list'] = account_ledger.accounts(company)
    ctx['selected_error'] = None

    account, err_account = account_ledger.resolve_account(company, request.GET.get('account'))
    if err_account:
        ctx['selected_error'] = 'account'   # پارامتر خراب: عددِ بی‌ربط نشان نمی‌دهیم

    fy = ctx['fiscal_year']
    party = None
    if account is not None:
        party, err_party = account_ledger.resolve_party(company, account, fy, request.GET.get('party'))
        if err_party:
            ctx['selected_error'] = ctx['selected_error'] or 'party'

    # ``as_of`` فقط تاریخ معتبر میلادی می‌پذیرد؛ مقدار خراب نادیده گرفته
    # می‌شود ولی صریحاً اعلام می‌شود (کاربر باید بداند فیلتر اعمال نشده).
    as_of = parse_date_flex(request.GET.get('as_of') or '') or None
    if (request.GET.get('as_of') or '') and as_of is None:
        ctx['selected_error'] = ctx['selected_error'] or 'as_of'

    ctx['account'] = account
    ctx['party'] = party
    ctx['as_of'] = as_of
    ctx['statement'] = account_ledger.account_statement(
        company, fy, account, party=party, as_of=as_of)
    ctx['party_options'] = (account_ledger.party_rows(company, fy, account)
                            if account is not None else [])

    # خروجی Excel. دو حالت را صریح رد می‌کنیم به‌جای تولید فایل بی‌محتوا:
    # فیلتر خراب (به‌جای عدد بی‌ربط خطا می‌فروشیم) و حسابِ انتخاب‌نشده
    # (صفحه خودش می‌گوید «یک حساب انتخاب کنید»؛ فایلِ بی‌برگه زشت‌تر است).
    if xlsx.wants(request):
        # گیت *اول*: کاربرِ بی‌مجوز باید برای هر فیلتری یک‌جور ``403`` بگیرد،
        # نه «فیلتر خراب» (۴۰۰) که وضعیتِ صفحه را فاش می‌کند.
        xlsx.ensure(user, company)
        if ctx['selected_error']:
            return xlsx.refuse('فیلتر صفحه معتبر نیست؛ اول خطاهای بالای صفحه را رفع کنید.')
        if account is None:
            return xlsx.refuse('حسابی انتخاب نشده است.')
        return xlsx.export(request, user, company, 'گردش حساب',
                           xlsx.account_ledger_sheets(ctx), f'ledger-{account.code}')
    return render(request, 'finreports/account_ledger.html', ctx)


@login_required
@require_GET
def cash_bank_view(request):
    """گردش صندوق و بانک: ورود/خروج پول نقد و ماندهٔ لحظه‌ای به تفکیک حساب.

    گیت‌ها مثل دفتر معین: ``report.view`` برای خودِ صفحه و ``voucher.view``
    فقط برای *لینک‌شدنِ* شمارهٔ سند؛ بدون آن شماره متنِ بی‌لینک است.

    بازهٔ پیش‌فرض کل سال مالی انتخابی است. تاریخ خراب یا بازهٔ وارونه (از >
    تا) عددِ بی‌ربط تولید نمی‌کند: صریحاً به‌عنوان خطا اعلام می‌شود و صفحه
    هیچ مانی نشان نمی‌دهد.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err

    ctx['can_voucher'] = user_can(user, company, 'voucher.view')
    ctx['selected_error'] = None
    fy = ctx['fiscal_year']

    start, end = None, None
    if fy is not None:
        start, end = fy.start_date, fy.end_date
    for key in ('start', 'end'):
        raw = request.GET.get(key) or ''
        if not raw:
            continue
        val = parse_date_flex(raw)
        if val is None:
            ctx['selected_error'] = ctx['selected_error'] or 'dates'
        elif key == 'start':
            start = val
        else:
            end = val

    account, err_account = cashbank.resolve_cash_account(company, request.GET.get('account'))
    if err_account:
        # حسابِ «نقد» نیست (مثلاً ۱۲۰۲ اسناد دریافتنی) → چیزی نمایش نمی‌دهیم
        ctx['selected_error'] = ctx['selected_error'] or 'account'

    ctx['account'] = account
    ctx['start'] = start
    ctx['end'] = end
    ctx['account_list'] = cashbank.cash_accounts(company)
    ctx['cash'] = cashbank.cash_statement(company, start=start, end=end,
                                          account=account)

    if xlsx.wants(request):
        # گیتِ دسترسی *قبل* از هر بررسیِ فیلتر: کسی که ``report.view`` ندارد
        # نباید با کد ۴۰۰ بفهمد که فیلتر صفحه خراب است.
        xlsx.ensure(user, company)
        if ctx['selected_error']:
            return xlsx.refuse('فیلتر صفحه معتبر نیست؛ اول خطاهای بالای صفحه را رفع کنید.')
        if not ctx['cash']['dates_ok']:
            # بازهٔ *وارونه* ``selected_error`` نمی‌سازد (صفحه هم خالی می‌شود)،
            # پس اینجا جداگانه بررسی می‌شود؛ وگرنه فایلِ صفر‌ردیفی ساخته می‌شد.
            return xlsx.refuse('بازهٔ تاریخ نامعتبر است؛ «از» باید پیش از «تا» باشد.')
        base = 'cash-bank'
        if account is not None:
            base = f'cash-bank-{getattr(account, "code", account.pk)}'
        return xlsx.export(request, user, company, 'گردش صندوق و بانک',
                           xlsx.cash_bank_sheets(ctx), base)
    return render(request, 'finreports/cash_bank.html', ctx)


@login_required
@require_GET
def journal_view(request):
    """روزنامهٔ کل: اسناد ثبت‌شده به ترتیب تاریخ.

    گیت‌ها مثل دفتر معین: ``report.view`` برای خود صفحه و ``voucher.view``
    فقط برای *لینک‌شدنِ* شمارهٔ سند؛ بدون آن شماره متنِ بی‌لینک است.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err

    ctx['can_voucher'] = user_can(user, company, 'voucher.view')
    ctx['account_list'] = account_ledger.accounts(company)
    ctx['selected_error'] = None

    account, err_account = account_ledger.resolve_account(company, request.GET.get('account'))
    if err_account:
        ctx['selected_error'] = 'account'   # پارامتر خراب: بی‌صدا بی‌فیلتر نمی‌گذاریم

    as_of = parse_date_flex(request.GET.get('as_of') or '') or None
    if (request.GET.get('as_of') or '') and as_of is None:
        ctx['selected_error'] = ctx['selected_error'] or 'as_of'

    ctx['account'] = account
    ctx['as_of'] = as_of
    ctx['data'] = journal.journal(company, fy=ctx['fiscal_year'],
                                  account=account, as_of=as_of)

    # خروجی Excel. اینجا مثل دفتر معین «حسابِ انتخاب‌نشده» را رد نمی‌کنیم:
    # روزنامه ذاتاً گزارشِ *همهٔ* اسناد است و فیلتر حساب اختیاری است. فقط
    # پارامترِ خراب را رد می‌کنیم (فایلِ بی‌فیلترِ بی‌سروصدا بدتر از خطاست).
    if xlsx.wants(request):
        # گیت *اول*: کاربرِ بی‌مجوز برای هر فیلتری یک‌جور ``403`` می‌گیرد،
        # نه ``400``ی که وضعیتِ داخلی صفحه را فاش کند.
        xlsx.ensure(user, company)
        if ctx['selected_error']:
            return xlsx.refuse('فیلتر صفحه معتبر نیست؛ اول خطاهای بالای صفحه را رفع کنید.')
        return xlsx.export(request, user, company, 'روزنامهٔ کل',
                           xlsx.journal_sheets(ctx),
                           f'journal-{account.code}' if account else 'journal')
    return render(request, 'finreports/journal.html', ctx)


@login_required
@require_GET
def pnl(request):
    """صورت سود و زیان: درآمد/هزینهٔ اسناد نهایی‌شده در بازهٔ انتخابی.

    بازهٔ پیش‌فرض کل سال مالی است. تاریخِ خوانده‌نشده یا بازهٔ نامعتبر (وارونه
    یا بیرونِ مرزهای سال مالی) عددِ بی‌ربط تولید نمی‌کند: صریحاً به‌عنوان خطا
    اعلام می‌شود و صفحه هیچ مانی نشان نمی‌دهد. نتیجهٔ «بدون عدد» با
    ``pnl_unavailable`` ساخته می‌شود، نه با dict دستی، تا فیلدهای قالب از قلم
    نیفتند.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err
    if not ctx['can_financial']:
        raise PermissionDenied

    ctx['selected_error'] = None
    fy = ctx['fiscal_year']
    start = end = None
    for key in ('start', 'end'):
        raw = request.GET.get(key) or ''
        if not raw:
            continue
        val = parse_date_flex(raw)
        if val is None:
            ctx['selected_error'] = 'dates'   # بی‌صدا کل سال نمی‌گیریم
        elif key == 'start':
            start = val
        else:
            end = val

    if fy is None:
        ctx['pnl'] = reports.pnl_unavailable('no_fy')
    elif ctx['selected_error']:
        ctx['pnl'] = reports.pnl_unavailable('dates')
    else:
        ctx['pnl'] = reports.profit_and_loss(company, fy, start=start, end=end)
    ctx['start'] = start
    ctx['end'] = end
    if xlsx.wants(request):
        xlsx.ensure(user, company)
        if ctx['selected_error']:
            return xlsx.refuse('تاریخ واردشده معتبر نیست؛ فایل با فیلتر خراب ساخته نمی‌شود.')
        return xlsx.export(request, user, company, 'صورت سود و زیان', xlsx.pnl_sheets(ctx),
                           f'pnl-{fy.start_date}-{fy.end_date}' if fy else 'pnl')
    return render(request, 'finreports/pnl.html', ctx)


@login_required
@require_GET
def balance_sheet(request):
    """ترازنامه: ماندهٔ تجمعی دارایی/بدهی/سرمایه تا ``as_of``.

    ``as_of`` فقط تاریخ معتبر میلادی می‌پذیرد؛ مقدار خراب یا بیرونِ مرزهای سال
    مالی نادیده گرفته نمی‌شود بلکه صریحاً اعلام می‌شود و صفحه هیچ مانِی نشان
    نمی‌دهد (ماندِ «تا امروز» با عددِ اشتباه بدتر از نبودِ عدد است).
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err
    if not ctx['can_financial']:
        raise PermissionDenied

    ctx['selected_error'] = None
    fy = ctx['fiscal_year']
    as_of = None
    raw = request.GET.get('as_of') or ''
    if raw:
        as_of = parse_date_flex(raw)
        if as_of is None:
            ctx['selected_error'] = 'dates'

    if fy is None:
        ctx['bs'] = reports.bs_unavailable('no_fy')
    elif ctx['selected_error']:
        ctx['bs'] = reports.bs_unavailable('dates')
    else:
        ctx['bs'] = reports.balance_sheet(company, fy, as_of=as_of)
    ctx['as_of'] = as_of
    if xlsx.wants(request):
        xlsx.ensure(user, company)
        if ctx['selected_error']:
            return xlsx.refuse('تاریخ واردشده معتبر نیست؛ فایل با فیلتر خراب ساخته نمی‌شود.')
        return xlsx.export(request, user, company, 'ترازنامه',
                           xlsx.balance_sheet_sheets(ctx), 'balance-sheet')
    return render(request, 'finreports/balance_sheet.html', ctx)


@login_required
@require_GET
def stock_value(request):
    """ارزش ریالی موجودی انبار — گزارش مالی با ستون پولی مجوزدار.

    دروازه: ``report.view`` (همان بقیهٔ گزارش‌ها). رقم ریالی علاوه بر آن
    مجوز انبارداری ``stock.value`` می‌خواهد و اگر نباشد در سطح سرور ساخته
    نمی‌شود. این گزارش تصویر *لحظه‌ای* موجودی است و به سال مالی ربطی ندارد،
    برای همین نوار سال مالی نشان داده نمی‌شود.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err
    wh, wh_err = stockval.resolve_warehouse(company, request.GET.get('warehouse'))
    if wh_err:
        return render(request, 'finreports/stock_value.html',
                      dict(ctx, warehouse_error=True,
                           warehouses=stockval.warehouses(company)), status=400)
    ctx['warehouses'] = stockval.warehouses(company)
    ctx['warehouse'] = wh
    ctx['show_value'] = user_can(user, company, 'stock.value')
    ctx['can_movements'] = user_can(user, company, 'movement.view')
    ctx['sv'] = stockval.stock_value(company, warehouse=wh,
                                     show_value=ctx['show_value'])
    if xlsx.wants(request):
        # گیت، پیش از ساختنِ فایل: کاربرِ بی‌مجوز با فیلترِ خراب ``403``
        # می‌گیرد، نه ``400`` — همان قاعدهٔ بقیهٔ گزارش‌ها، تا پاسخ از
        # دادهٔ درخواست مستقل باشد.
        xlsx.ensure(user, company)
        base = 'stock-value'
        if wh is not None:
            base = f'{base}-wh{wh.pk}'
        return xlsx.export(request, user, company, 'ارزش ریالی موجودی',
                           xlsx.stock_value_sheets(ctx), base)
    return render(request, 'finreports/stock_value.html', ctx)


@login_required
@require_GET
def stock_recon(request):
    """مغایرت‌گیری ماندهٔ انبار ↔ دفتر، به تفکیک حسابِ موجودی کالا.

    همان دروازهٔ ``report.view``؛ ستون‌های ریالی مثل گزارش ارزش موجودی
    مجوز ``stock.value`` می‌خواهند و اگر نباشد در سطح سرور خالی می‌شوند.
    ``?empty=0`` ردیف‌های بی‌مانده در هر دو طرف را حذف می‌کند.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err
    ctx['show_value'] = user_can(user, company, 'stock.value')
    ctx['can_movements'] = user_can(user, company, 'movement.view')
    ctx['include_empty'] = request.GET.get('empty') != '0'
    ctx['recon'] = stockrecon.reconcile(company,
                                       include_empty=ctx['include_empty'],
                                       show_value=ctx['show_value'])
    if xlsx.wants(request):
        xlsx.ensure(user, company)
        return xlsx.export(request, user, company, 'مغایرت‌گیری موجودی انبار و دفتر',
                           xlsx.stock_recon_sheets(ctx), 'stock-recon')
    return render(request, 'finreports/stock_recon.html', ctx)


@login_required
@require_GET
def party_ledger_view(request):
    """مانده و معین اشخاص: پرس‌وجو از *طرفِ حساب*، نه از طرفِ شخص.

    گیت‌ها عمداً مثل ``account_ledger_view``: ``report.view`` برای خودِ صفحه و
    ``voucher.view`` فقط برای *لینک‌شدنِ* شمارهٔ سند؛ بدون آن شمارهٔ سند
    متنِ بی‌لینک است.

    ``party.view`` به‌عنوان درواازهٔ *اضافی* گذاشته نشد و این عمدی است: دفتر
    معین و روزنامهٔ کل هم نام اشخاص را از قفل‌های سند نشان می‌دهند، پس
    ساختنِ یک قاعدهٔ تازه فقط در این گزارش، مدلِ مجوزِ ماژول را
    غیرقابل‌پیش‌بینی می‌کرد. اگر روزی نامِ شخص «دادهٔ محافظت‌شده» اعلام شد،
    همان تصمیم باید برای آن سه گزارش *با هم* گرفته شود، نه اینجا.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(request, user, company)
    if err:
        return err

    ctx['can_voucher'] = user_can(user, company, 'voucher.view')
    ctx['selected_error'] = None
    ctx['q'] = (request.GET.get('q') or '').strip()
    ctx['party_list'] = partyledger.parties(company, q=ctx['q'])
    ctx['role_options'] = partyledger.role_options(company)

    # هر چهار فیلتر لیستِ سفید می‌خواهند: مقدارِ ناشناخته نباید بی‌صدا به
    # «بدون فیلتر» تبدیل شود؛ کاربر باید بداند فیلترش اعمال نشده است، وگرنه
    # عددی می‌بیند که فکر می‌کند فیلتر شده و آن را به مدیر مالی می‌دهد.
    role_id = request.GET.get('role') or ''
    role = None
    if role_id:
        role = ctx['role_options'].filter(pk=role_id).first()
        if role is None:
            ctx['selected_error'] = 'role'
    ctx['role'] = role

    side = request.GET.get('side') or 'all'
    if side not in partyledger.SIDES:
        side = 'all'
        ctx['selected_error'] = ctx['selected_error'] or 'side'
    ctx['side'] = side

    party, err_party = partyledger.resolve_party(company, request.GET.get('party'))
    if err_party:
        ctx['selected_error'] = ctx['selected_error'] or 'party'

    # ``as_of`` سقف است نه جایگزینِ سال: فقط تاریخ میلادیِ معتبر پذیرفته می‌شود
    # و مقدار خراب صریحاً اعلام می‌شود (مثل دفتر معین).
    as_of = parse_date_flex(request.GET.get('as_of') or '') or None
    if (request.GET.get('as_of') or '') and as_of is None:
        ctx['selected_error'] = ctx['selected_error'] or 'as_of'

    fy = ctx['fiscal_year']
    ctx['party'] = party
    ctx['as_of'] = as_of
    ctx['balances'] = partyledger.party_balances(company, fy=fy, as_of=as_of,
                                                 role=role, side=side)
    ctx['statement'] = (partyledger.party_statement(company, fy, party, as_of=as_of)
                        if party is not None else None)

    if xlsx.wants(request):
        # گیت *قبل از* شاخه‌های refuse: پاسخِ کاربرِ بی‌مجوز باید از دادهٔ
        # درخواست مستقل باشد، نه «فیلتر خراب» که وضعیتِ داخلی صفحه را فاش می‌کند.
        xlsx.ensure(user, company)
        if ctx['selected_error']:
            return xlsx.refuse('فیلتر صفحه معتبر نیست؛ اول خطاهای بالای صفحه را رفع کنید.')
        return xlsx.export(request, user, company, 'ماندهٔ اشخاص',
                           xlsx.party_ledger_sheets(ctx), 'party-ledger')
    return render(request, 'finreports/party_ledger.html', ctx)
