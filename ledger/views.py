# -*- coding: utf-8 -*-
"""ویوهای اسناد حسابداری (ledger).

همهٔ عملیات نوشتاری از طریق سرویس‌های ledger.services انجام می‌شوند
(اعتبارسنجی، شماره‌یابی اتمیک، AuditLog) و مجوز هر اکشن سمت سرور با
user_can بررسی می‌شود. فقط پیش‌نویس‌ها ویرایش/حذف می‌شوند و نهایی‌کردن
و برگشت زدن هم با گیت مجوز انجام می‌گیرد.
"""
from datetime import date as date_cls
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from accounts.models import CompanyMember
from companies.models import Company
from core.utils import client_ip

from .models import Account, Cheque, FiscalYear, Voucher
from .services.access import user_can
from .services.fiscal import (
    close_fiscal_year, create_fiscal_year, open_with_carryforward,
    reopen_fiscal_year,
)
from .services.vouchers import (
    create_voucher, delete_voucher, finalize_voucher, reverse_voucher,
    update_voucher,
)

PERM_VIEW = 'voucher.view'
PERM_CREATE = 'voucher.create'
PERM_EDIT = 'voucher.edit'
PERM_DELETE = 'voucher.delete'
PERM_FISCAL_VIEW = 'fiscal.view'
PERM_FISCAL_CREATE = 'fiscal.create'
PERM_PERIOD_CLOSE = 'period.close'
PERM_PERIOD_REOPEN = 'period.reopen'
# فقط برای پل دوطرفهٔ چک↔سند در صفحهٔ سند؛ مجوزهای خودش در views_cheques است.
PERM_CHEQUE_VIEW = 'cheque.view'
PAGE_SIZE = 50


def _resolve_company(request, user):
    """شرکت فعالِ کاربر در ماژول حسابداری.

    سه قاعده، به همین ترتیب:

    ۱. **سوپریوزر**: ``?company=`` (یا فیلد ``company`` در POST) شرکت دلخواه
       را می‌دهد؛ عددِ خراب نادیده گرفته می‌شود و پیش‌فرض اولین شرکت است.
       سوییچرِ شرکت برای سوپرکاربر رندر نمی‌شود (میدل‌ور برایش شرکت فعال
       نمی‌گذارد و ``switch_company`` هم ۴۰۴ می‌دهد)، پس ``?company=`` تنها
       راهِ اوست و سشنِ شرکت روی او اثری ندارد.
    ۲. **کاربر عادی**: همان «شرکت فعالِ» سوییچرِ پلتفرم -- که
       ``ActiveCompanyMiddleware`` روی ``request.active_company`` می‌گذارد --
       *به شرطیکه عضویت فعالش باشد*.
    ۳. اگر شرکت فعالی تعیین نشده بود یا عضویتش را نداشت: اولین عضویت فعال (رفتار
       همیشگیِ ماژول؛ عملاً فقط وقتی می‌آید که میدل‌ور اجرا نشده باشد).

    چرا قاعدهٔ ۲؟ چون پیش از این حسابداری سوییچر را نمی‌دید و همیشه «اولین
    عضویت بر اساس pk» را برمی‌گرداند؛ یعنی کاربری که در پنل CRM از شرکت «الف»
    به «ب» سوییچ می‌کرد، در پنل حسابداری *دفاتر «الف»* را می‌دید -- بی هیچ
    خطایی. عددِ اشتباه از شرکتِ دیگر از خطا خطرناک‌تر است؛ برای همین این قاعده
    سمت سرور قفل شده و با تست پوشیده شده (``ledger/tests_company_scope.py``).
    """
    if user.is_superuser:
        cid = request.GET.get('company') or request.POST.get('company')
        if cid:
            try:
                c = Company.objects.filter(pk=int(cid)).first()
                if c:
                    return c
            except (TypeError, ValueError):
                pass
        return Company.objects.order_by('pk').first()

    active = getattr(request, 'active_company', None)
    if active is not None and CompanyMember.objects.filter(
            user=user, company=active, status='active').exists():
        return active

    m = (CompanyMember.objects.filter(user=user, status='active')
         .select_related('company').order_by('pk').first())
    return m.company if m else None


def _ip(request):
    # یک‌جا تعریف شده در ``core.utils`` تا خواندنِ IP بین لاگِ اسناد و
    # لاگِ خروجی‌گیریِ گزارش‌ها یکی بماند (دو تعریف = دو رفتار).
    return client_ip(request)


def _perm_ctx(request, user, company):
    return {
        'can_create': bool(company) and user_can(user, company, PERM_CREATE),
        'can_edit': bool(company) and user_can(user, company, PERM_EDIT),
        'can_delete': bool(company) and user_can(user, company, PERM_DELETE),
    }


def _open_fys(company):
    return FiscalYear.objects.filter(company=company, is_closed=False).order_by('-start_date')


def _accounts(company):
    return Account.objects.filter(company=company, is_active=True, is_postable=True).order_by('code')


def _service_errors(exc):
    out = []
    for m in exc.messages:
        if isinstance(m, dict):
            out += [str(x) for x in m.values()]
        else:
            out.append(str(m))
    return out or ['خطای نامشخص در ثبت سند.']


def _parse_lines(request, company):
    """از POST قلم‌ها را می‌خواند. خروجی: (lines, errors)."""
    errors = []
    account_map = {a.pk: a for a in _accounts(company)}
    valid_accounts = set(account_map)
    acc_ids = request.POST.getlist('line_account')
    debits = request.POST.getlist('line_debit')
    credits = request.POST.getlist('line_credit')
    descs = request.POST.getlist('line_description')
    lines = []
    for i in range(len(acc_ids)):
        d_raw = (debits[i] if i < len(debits) else '').strip().replace(',', '')
        c_raw = (credits[i] if i < len(credits) else '').strip().replace(',', '')
        desc = (descs[i] if i < len(descs) else '').strip()
        acc = acc_ids[i]
        if not acc and not d_raw and not c_raw and not desc:
            continue  # ردیف خالی
        try:
            debit = Decimal(d_raw) if d_raw else Decimal('0')
            credit = Decimal(c_raw) if c_raw else Decimal('0')
        except InvalidOperation:
            errors.append(f'قلم {i + 1}: مبلغ معتبر نیست.')
            continue
        if not acc:
            errors.append(f'قلم {i + 1}: حساب را انتخاب کنید.')
            continue
        try:
            acc_pk = int(acc)
        except (TypeError, ValueError):
            errors.append(f'قلم {i + 1}: حساب نامعتبر است.')
            continue
        if acc_pk not in valid_accounts:
            errors.append(f'قلم {i + 1}: حساب انتخابی فعال یا قابل ثبت نیست.')
            continue
        lines.append({'account': account_map[acc_pk], 'debit': debit, 'credit': credit,
                      'description': desc})
    if not lines:
        errors.append('حداقل دو قلم (یکی بدهکار و یکی بستانکار) ثبت کنید.')
    return lines, errors


def _form_ctx(request, user, company, voucher=None, errors=None):
    """کانتکست مشترک فرم ساخت/ویرایش سند."""
    post = request.POST
    rows = []
    if voucher is not None:
        for ln in voucher.lines.select_related('account').order_by('pk'):
            rows.append({'account': str(ln.account_id), 'debit': str(ln.debit),
                         'credit': str(ln.credit), 'description': ln.description})
    elif post:
        accs = post.getlist('line_account')
        debits = post.getlist('line_debit')
        credits = post.getlist('line_credit')
        descs = post.getlist('line_description')
        for i in range(len(accs)):
            rows.append({'account': accs[i],
                         'debit': debits[i] if i < len(debits) else '',
                         'credit': credits[i] if i < len(credits) else '',
                         'description': descs[i] if i < len(descs) else ''})
    if not rows:
        rows = [{'account': '', 'debit': '', 'credit': '', 'description': ''},
                {'account': '', 'debit': '', 'credit': '', 'description': ''}]
    ctx = {
        'company': company,
        'voucher': voucher,
        'is_edit': voucher is not None,
        'fiscal_years': _open_fys(company),
        'accounts': _accounts(company),
        'type_choices': Voucher.Type.choices,
        'form_fy': post.get('fiscal_year') or (str(voucher.fiscal_year_id) if voucher else ''),
        'form_date': post.get('date') or (voucher.date.isoformat() if voucher else date_cls.today().isoformat()),
        'form_type': post.get('voucher_type') or (voucher.voucher_type if voucher else Voucher.Type.GENERAL),
        'form_description': post.get('description') or (voucher.description if voucher else ''),
        'rows': rows,
        'errors': errors or [],
    }
    ctx.update(_perm_ctx(request, user, company))
    return ctx


def _nav_qs(request, skip=('page',)):
    """QueryString فعلی بدون کلیدهای داده‌شده.

    برای لینک صفحه‌بندی: لینک «بعدی/قبلی» باید فیلترهای کاربر (سال مالی،
    وضعیت، جستجو) و ``?company=`` سوپریوزر را با خود ببرد، وگرنه صفحهٔ دوم
    کاربر را به فهرست بی‌فیلتر پرتاب می‌کند.
    """
    qd = request.GET.copy()
    for key in skip:
        if key in qd:
            del qd[key]
    return qd.urlencode()


@login_required
@require_GET
def voucher_list(request):
    user = request.user
    company = _resolve_company(request, user)
    if company is None:
        messages.info(request, 'برای دسترسی به اسناد حسابداری باید عضو یک شرکت باشید.')
        return redirect('dashboard')
    if not user_can(user, company, PERM_VIEW):
        raise PermissionDenied
    qs = Voucher.objects.filter(company=company).select_related('fiscal_year')
    fy = None
    fy_id = request.GET.get('fy')
    if fy_id:
        fy = FiscalYear.objects.filter(company=company, pk=fy_id).first()
        if fy:
            qs = qs.filter(fiscal_year=fy)
    status = request.GET.get('status')
    if status in dict(Voucher.Status.choices):
        qs = qs.filter(status=status)
    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(description__icontains=q)
    total = qs.count()
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    last_page = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, last_page)
    vouchers = qs.order_by('-date', '-pk')[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    ctx = {
        'company': company,
        'vouchers': vouchers,
        'fiscal_years': FiscalYear.objects.filter(company=company).order_by('-start_date'),
        'fy': fy, 'status': status, 'q': q,
        'page': page, 'last_page': last_page, 'total': total,
        'status_choices': Voucher.Status.choices,
        'nav_qs': _nav_qs(request),
    }
    ctx.update(_perm_ctx(request, user, company))
    return render(request, 'ledger/voucher_list.html', ctx)


@login_required
def voucher_create(request):
    user = request.user
    company = _resolve_company(request, user)
    if company is None:
        messages.info(request, 'برای ثبت سند باید عضو یک شرکت باشید.')
        return redirect('dashboard')
    if not user_can(user, company, PERM_CREATE):
        raise PermissionDenied
    if request.method == 'GET':
        return render(request, 'ledger/voucher_form.html', _form_ctx(request, user, company))
    errors = []
    fy = FiscalYear.objects.filter(company=company, pk=request.POST.get('fiscal_year') or 0).first()
    if fy is None:
        errors.append('سال مالی را انتخاب کنید.')
    date_val = None
    raw = (request.POST.get('date') or '').strip()
    if raw:
        try:
            date_val = _fy_date(raw, 'date')
        except ValidationError:
            errors.append('تاریخ سند معتبر نیست.')
    vtype = request.POST.get('voucher_type') or Voucher.Type.GENERAL
    if vtype not in dict(Voucher.Type.choices):
        errors.append('نوع سند نامعتبر است.')
        vtype = Voucher.Type.GENERAL
    description = (request.POST.get('description') or '').strip()
    lines, line_errors = _parse_lines(request, company)
    errors += line_errors
    if not errors:
        try:
            v = create_voucher(company, user, fiscal_year=fy, date=date_val,
                               voucher_type=vtype, description=description,
                               lines=lines, ip=_ip(request))
        except ValidationError as exc:
            errors = _service_errors(exc)
        else:
            messages.success(request, 'سند پیش‌نویس ثبت شد؛ برای صدور شماره، آن را نهایی کنید.')
            return redirect('ledger:voucher_detail', pk=v.pk)
    return render(request, 'ledger/voucher_form.html',
                  _form_ctx(request, user, company, errors=errors))


@login_required
def voucher_update(request, pk):
    user = request.user
    company = _resolve_company(request, user)
    voucher = get_object_or_404(Voucher, pk=pk, company=company)
    if not user_can(user, company, PERM_EDIT):
        raise PermissionDenied
    if voucher.status != Voucher.Status.DRAFT:
        messages.error(request, 'فقط اسناد پیش‌نویس قابل ویرایش‌اند.')
        return redirect('ledger:voucher_detail', pk=voucher.pk)
    if request.method == 'GET':
        return render(request, 'ledger/voucher_form.html',
                      _form_ctx(request, user, company, voucher=voucher))
    errors = []
    raw = (request.POST.get('date') or '').strip()
    date_val = None
    if raw:
        try:
            date_val = _fy_date(raw, 'date')
        except ValidationError:
            errors.append('تاریخ سند معتبر نیست.')
    description = (request.POST.get('description') or '').strip()
    lines, line_errors = _parse_lines(request, company)
    errors += line_errors
    if not errors:
        try:
            update_voucher(voucher, user, date=date_val, description=description,
                           lines=lines or None, ip=_ip(request))
        except ValidationError as exc:
            errors = _service_errors(exc)
        else:
            messages.success(request, 'سند به‌روزرسانی شد.')
            return redirect('ledger:voucher_detail', pk=voucher.pk)
    return render(request, 'ledger/voucher_form.html',
                  _form_ctx(request, user, company, voucher=voucher, errors=errors))


def _inventory_link_ctx(user, company, voucher):
    """پل دوطرفه: سند(های) انباری که به این سند حسابداری منتهی شده‌اند.

    همان قاعدهٔ سمت انبار اینجا برعکس اجرا می‌شود: لینک به ``inventory:doc-detail``
    فقط وقتی داده می‌شود که کاربر هم مجوز ``doc.view`` داشته باشد و هم به انبارِ
    آن سند دسترسی (``WarehouseStaff``). در غیر این صورت شمارهٔ سند انبار به‌صورت
    متنِ بی‌لینک نشان داده می‌شود تا وجود/آدرس اسناد پنل انبار فاش نشود.

    importها داخل تابع‌اند تا ماژول حسابداری به ماژول انبار وابستهٔ بارگذاری نشود.
    """
    from inventory.access import user_can_warehouse
    from inventory.models import WarehouseDoc

    docs = list(WarehouseDoc.objects.filter(company=company, voucher=voucher)
                .select_related('warehouse'))
    has_perm = user_can(user, company, 'doc.view')
    return {
        'inventory_docs': [
            {
                'doc': d,
                'can_open': bool(has_perm and
                                 user_can_warehouse(user, company, d.warehouse)),
            }
            for d in docs
        ],
    }


def _cheque_link_ctx(user, company, voucher):
    """پل دوطرفهٔ چک ↔ سند: چک‌هایی که سند صدور یا تسویه/برگشتِ این سندند.

    برعکسِ ``_inventory_link_ctx`` اینجا مدل در همان اپ ``ledger`` است، پس
    وابستگیِ بارگذاری نداریم؛ چیزی که هست **گیت مجوز** است: چک‌ها پنل جدا با
    مجوزهای ``cheque.*`` دارند، بنابراین اگر ``cheque.view`` نباشد هیچ چکی —
    حتی شماره و مبلغش — در صفحهٔ سند نشان داده نمی‌شود. تفاوت با انبار این است
    که آنجا متنِ بی‌لینک می‌گذاریم و اینجا نه؛ آنجا وجود سند انبار از قبل در
    پنل انبار فاش می‌شد و اینجا اصلاً چنین داده‌ای نباید بیرون برود.

    ترتیب: چک‌های «صدور» اول، بعد «تسویه/برگشت».
    """
    if not user_can(user, company, PERM_CHEQUE_VIEW):
        return {'cheque_links': []}
    issued = (Cheque.objects.filter(company=company, voucher=voucher)
              .select_related('party').order_by('pk'))
    settled = (Cheque.objects.filter(company=company, settle_voucher=voucher)
               .select_related('party').exclude(pk__in=[c.pk for c in issued]))
    links = [{'cheque': c, 'role': 'issue'} for c in issued]
    links += [{'cheque': c, 'role': 'settle'} for c in settled]
    return {'cheque_links': links}


@login_required
@require_GET
def voucher_detail(request, pk):
    user = request.user
    company = _resolve_company(request, user)
    if company is None or not user_can(user, company, PERM_VIEW):
        raise PermissionDenied
    voucher = get_object_or_404(
        Voucher.objects.select_related('fiscal_year', 'created_by', 'reverses'),
        pk=pk, company=company)
    ctx = {
        'company': company,
        'voucher': voucher,
        'lines': voucher.lines.select_related('account').order_by('pk'),
        'reversals': voucher.reversals.select_related('created_by'),
    }
    ctx.update(_perm_ctx(request, user, company))
    ctx.update(_inventory_link_ctx(user, company, voucher))
    ctx.update(_cheque_link_ctx(user, company, voucher))
    return render(request, 'ledger/voucher_detail.html', ctx)


@login_required
@require_POST
def voucher_finalize(request, pk):
    user = request.user
    company = _resolve_company(request, user)
    voucher = get_object_or_404(Voucher, pk=pk, company=company)
    if not user_can(user, company, PERM_EDIT):
        raise PermissionDenied
    try:
        voucher = finalize_voucher(voucher, user, ip=_ip(request))
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, f'سند نهایی شد و شمارهٔ {voucher.number} گرفت.')
    return redirect('ledger:voucher_detail', pk=voucher.pk)


@login_required
@require_POST
def voucher_reverse(request, pk):
    user = request.user
    company = _resolve_company(request, user)
    voucher = get_object_or_404(Voucher, pk=pk, company=company)
    if not user_can(user, company, PERM_CREATE):
        raise PermissionDenied
    try:
        new_v = reverse_voucher(voucher, user, ip=_ip(request))
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, f'سند برگشت (اصلاحی) ساخته شد؛ سند جدید پیش‌نویس است.')
        return redirect('ledger:voucher_detail', pk=new_v.pk)
    return redirect('ledger:voucher_detail', pk=voucher.pk)


@login_required
@require_POST
def voucher_delete(request, pk):
    user = request.user
    company = _resolve_company(request, user)
    voucher = get_object_or_404(Voucher, pk=pk, company=company)
    if not user_can(user, company, PERM_DELETE):
        raise PermissionDenied
    if voucher.status != Voucher.Status.DRAFT:
        messages.error(request, 'فقط اسناد پیش‌نویس قابل حذف‌اند؛ سند نهایی را برعکس کنید.')
        return redirect('ledger:voucher_detail', pk=voucher.pk)
    try:
        delete_voucher(voucher, user, ip=_ip(request))
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, 'سند پیش‌نویس حذف شد.')
    return redirect('ledger:voucher_list')


# ------------------------------------------------------------------ سال مالی


def _fiscal_company(request, user):
    """شرکت فعلی + گیت ``fiscal.view`` (وگرنه ۴۰۳)."""
    company = _resolve_company(request, user)
    if company is None or not user_can(user, company, PERM_FISCAL_VIEW):
        raise PermissionDenied
    return company


def _fiscal_rows(company):
    """هر سال مالی + تعداد اسنادش (برای نمایش در فهرست)."""
    rows = []
    for fy in (FiscalYear.objects.filter(company=company)
               .select_related('closed_by').order_by('-start_date')):
        rows.append({
            'fy': fy,
            'voucher_count': fy.vouchers.count(),
            'draft_count': fy.vouchers.filter(status=Voucher.Status.DRAFT).count(),
        })
    return rows


def _fiscal_ctx(request, user, company):
    return {
        'company': company,
        'rows': _fiscal_rows(company),
        'can_create': user_can(user, company, PERM_FISCAL_CREATE),
        'can_close': user_can(user, company, PERM_PERIOD_CLOSE),
        'can_reopen': user_can(user, company, PERM_PERIOD_REOPEN),
        'has_closed_fy': FiscalYear.objects.filter(company=company, is_closed=True).exists(),
    }


def _fy_date(raw, field):
    """رشتهٔ ``YYYY-MM-DD`` را به ``datetime.date`` تبدیل می‌کند.

    عمداً از ``date.fromisoformat`` استفاده نمی‌کنیم: بعضی محیط‌ها (شیمال‌های
    تاریخ/جلیلی یا پچ‌های stdlib) آن را طوری جایگزین می‌کنند که حتی مقدار معتبر
    ``2027-03-21`` هم ValueError بدهد. تجزیهٔ صریح، قطعی و مستقل از محیط است.
    """
    raw = (raw or '').strip()
    parts = raw.split('-')
    if len(parts) != 3:
        raise ValidationError({field: 'تاریخ نامعتبر است؛ قالب ``YYYY-MM-DD``.'})
    try:
        year, month, day = (int(part.strip()) for part in parts)
        return date_cls(year, month, day)
    except (TypeError, ValueError) as _e:
        raise ValidationError({field: 'تاریخ نامعتبر است؛ قالب ``YYYY-MM-DD``.'})


@login_required
@require_GET
def fiscal_year_list(request):
    """فهرست سال‌های مالی + وضعیت دوره (باز/بسته)."""
    user = request.user
    company = _fiscal_company(request, user)
    return render(request, 'ledger/fiscal_year_list.html', _fiscal_ctx(request, user, company))


@login_required
def fiscal_year_create(request):
    """فرم/ثبت سال مالی جدید. سال جدید خودش «باز» است.

    برای گرفتن موجودی افتتاحیه از فرم «گشایش با انتقال مانده» استفاده کنید.
    """
    user = request.user
    company = _fiscal_company(request, user)
    if not user_can(user, company, PERM_FISCAL_CREATE):
        raise PermissionDenied
    post = request.POST
    form = {
        'form_name': post.get('name') or '',
        'form_start': post.get('start_date') or '',
        'form_end': post.get('end_date') or '',
        'form_activate': post.get('activate') == 'on',
    }
    if post:
        name = form['form_name'].strip()
        try:
            start = _fy_date(form['form_start'], 'start_date')
            end = _fy_date(form['form_end'], 'end_date')
            if not name:
                raise ValidationError({'name': 'نام سال مالی را وارد کنید.'})
            fy = create_fiscal_year(company, user, name, start, end,
                                    activate=form['form_activate'], ip=_ip(request))
        except ValidationError as exc:
            messages.error(request, ' '.join(_service_errors(exc)))
        else:
            messages.success(request, f'سال مالی «{fy.name}» ساخته شد.')
            return redirect('ledger:fiscal_year_list')
    ctx = _fiscal_ctx(request, user, company)
    ctx.update(form)
    ctx['is_carryforward'] = False
    return render(request, 'ledger/fiscal_year_form.html', ctx)


@login_required
@require_POST
def fiscal_year_open_new(request):
    """گشایش سال مالی جدید با سند افتتاحیه (انتقال ماندهٔ حساب‌های دائمی).

    سال قبلی باید بسته شده باشد؛ در غیر این‌صورت سرویس ``ValidationError``
    می‌دهد و پیام خطا روی همان فهرست نمایش داده می‌شود.
    """
    user = request.user
    company = _fiscal_company(request, user)
    if not user_can(user, company, PERM_FISCAL_CREATE):
        raise PermissionDenied
    try:
        start = _fy_date(request.POST.get('start_date'), 'start_date')
        end = _fy_date(request.POST.get('end_date'), 'end_date')
        name = (request.POST.get('name') or '').strip()
        if not name:
            raise ValidationError({'name': 'نام سال مالی را وارد کنید.'})
        fy = open_with_carryforward(company, user, name, start, end, ip=_ip(request))
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
        return redirect('ledger:fiscal_year_list')
    messages.success(request, f'سال مالی «{fy.name}» با سند افتتاحیه گشایش خورد.')
    return redirect('ledger:fiscal_year_list')


@login_required
@require_POST
def fiscal_year_close(request, pk):
    """بستن دورهٔ مالی (سند اختتامیه با مجوز ``period.close`` صادر می‌شود)."""
    user = request.user
    company = _fiscal_company(request, user)
    fy = get_object_or_404(FiscalYear, pk=pk, company=company)
    if not user_can(user, company, PERM_PERIOD_CLOSE):
        raise PermissionDenied
    try:
        fy = close_fiscal_year(company, user, fy, ip=_ip(request))
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, f'دورهٔ مالی «{fy.name}» بسته شد و سند اختتامیه صادر شد.')
    return redirect('ledger:fiscal_year_list')


@login_required
@require_POST
def fiscal_year_reopen(request, pk):
    """بازکردن دورهٔ مالی؛ فقط با مجوز ``period.reopen``."""
    user = request.user
    company = _fiscal_company(request, user)
    fy = get_object_or_404(FiscalYear, pk=pk, company=company)
    if not user_can(user, company, PERM_PERIOD_REOPEN):
        raise PermissionDenied
    try:
        fy = reopen_fiscal_year(company, user, fy, ip=_ip(request))
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, f'دورهٔ مالی «{fy.name}» باز شد.')
    return redirect('ledger:fiscal_year_list')
