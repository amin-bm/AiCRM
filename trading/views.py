# -*- coding: utf-8 -*-
"""ویوهای خرید و فروش (trading).

همهٔ عملیات نوشتاری از طریق سرویس‌های ``services_purchases`` و
``services_sales`` انجام می‌شوند (سند مالی + سند انبار، اتمی) و مجوز هر
اکشن سمت سرور با ``ledger.services.access.user_can`` بررسی می‌شود —
مخفی‌کردن دکمه در UI هرگز مجوز نیست. لیست انبارهای قابل انتخاب هم از
``inventory.access.accessible_warehouses`` خوانده می‌شود تا انباردار فقط
انبارهای خودش را ببیند.
"""
import datetime
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from accounts.models import CompanyMember
from companies.models import Company
from inventory.access import (accessible_warehouses, ensure_warehouse_access,
                              user_can_warehouse)
from inventory.models import Product, Warehouse
from ledger.models import Party
from ledger.services.access import user_can

from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator

from .models import Invoice, PurchaseInvoice
from .services_purchases import (cancel_purchase, pay_purchase, receipt_of,
                                 register_purchase)
from .services_sales import (cancel_sale, delivery_of, issue_sale,
                             receive_payment)

PAGE_SIZE = 50

PUR_VIEW, PUR_CREATE = 'purchase.view', 'purchase.create'
PUR_PAY, PUR_CANCEL = 'treasury.create', 'purchase.delete'
SAL_VIEW, SAL_CREATE = 'sales.view', 'sales.create'
SAL_PAY, SAL_CANCEL = 'treasury.create', 'sales.delete'


# --------------------------------------------------------------------------- #
#  کمکی‌ها
# --------------------------------------------------------------------------- #
def _resolve_company(request, user):
    """سوپریوزر با ``?company=`` شرکت دلخواه می‌گیرد؛ بقیه عضو فعال‌شان."""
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
    m = (CompanyMember.objects.filter(user=user, status='active')
         .select_related('company').order_by('pk').first())
    return m.company if m else None


def _can(user, company, perm):
    return bool(company) and user_can(user, company, perm)


def _guard(user, company, perm):
    if company is None:
        raise PermissionDenied('هیچ شرکت فعالی برای شما تعریف نشده است.')
    if not _can(user, company, perm):
        raise PermissionDenied('اجرای این عملیات را ندارید.')


def _service_errors(exc):
    """پیام‌های ``ValidationError`` سرویس‌ها را به لیست متن تبدیل می‌کند."""
    out = []
    for m in getattr(exc, 'messages', []):
        if isinstance(m, dict):
            out += [str(x) for x in m.values()]
        else:
            out.append(str(m))
    return out or ['خطای نامشخص در ثبت عملیات.']


def _status_choices(model):
    """``choices`` فیلد ``status`` مدل (برای پر کردن فیلتر لیست)."""
    return list(model._meta.get_field('status').choices)


def _dec(raw, label, minimum=None):
    """تبدین متن به ``Decimal`` با پیام خطای فارسی."""
    raw = (raw or '').strip().replace(',', '')
    if not raw:
        raw = '0'
    try:
        val = Decimal(raw)
    except InvalidOperation:
        raise ValidationError({label: 'مبلغ/عدد معتبر نیست.'})
    if minimum is not None and val < minimum:
        raise ValidationError({label: f'مقدار نباید کمتر از {minimum} باشد.'})
    return val


def _int_pk(raw, label):
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValidationError({label: 'انتخاب نامعتبر است.'})


def _date(raw, label='تاریخ'):
    """مقدار ورودی تاریخ فرم (YYYY-MM-DD) را به ``datetime.date`` تبدیل می‌کند.

    رشتهٔ خام نباید به سرویس‌ها برسد؛ آن‌ها آن را با ``FiscalYear.start_date``
    (که ``date`` است) مقایسه می‌کنند و با رشته ``TypeError`` می‌گیرند.
    مقدار خالی یعنی «تاریخ امروز» (سرویس خودش می‌گیرد).
    """
    raw = (raw or '').strip()
    if not raw:
        return None
    # تجزیهٔ صریح به‌جای ``date.fromisoformat`` (در بعضی محیط‌ها پچ/شیمال شده
    # و حتی مقدار معتبر را هم رد می‌کند).
    parts = raw.split('-')
    if len(parts) == 3:
        try:
            return datetime.date(*(int(part.strip()) for part in parts))
        except (TypeError, ValueError):
            pass
    raise ValidationError({label: 'تاریخ معتبر نیست (YYYY-MM-DD).'})


def _parse_lines(request):
    """قلم‌های فرم خرید/فروش را از POST می‌خواند. خروجی: (lines, errors)."""
    errors = []
    lines = []
    ids = request.POST.getlist('line_product')
    qtys = request.POST.getlist('line_qty')
    prices = request.POST.getlist('line_price')
    discs = request.POST.getlist('line_discount')
    descs = request.POST.getlist('line_description')

    def _at(seq, i):
        return seq[i].strip() if i < len(seq) else ''

    for i in range(max(len(ids), len(prices))):
        pid = _at(ids, i)
        q_raw = _at(qtys, i)
        p_raw = _at(prices, i)
        d_raw = _at(discs, i)
        desc = _at(descs, i)
        if not (pid or q_raw or p_raw or d_raw or desc):
            continue  # ردیف خالی
        qty = _dec(q_raw, f'qty_{i}', minimum=Decimal('0.0001'))
        price = _dec(p_raw, f'price_{i}', minimum=Decimal('0'))
        discount = _dec(d_raw, f'discount_{i}', minimum=Decimal('0'))
        product = None
        if pid:
            product_pk = _int_pk(pid, f'product_{i}')
            product = Product.objects.filter(pk=product_pk).first()
            if product is None:
                errors.append(f'ردیف {i + 1}: کالا انتخاب نشده یا وجود ندارد.')
                continue
        lines.append({'product': product, 'description': desc,
                      'qty': qty, 'unit_price': price, 'discount': discount})
    if not lines:
        errors.append('حداقل یک ردیف کالا/خدمت ثبت کنید.')
    return lines, errors


def _parties(company, code):
    """اشخاص با نقش ``code``؛ اگر نقش‌گذاری نشده باشد همهٔ اشخاص فعال."""
    qs = (Party.objects.filter(company=company, is_active=True)
          .filter(roles__code=code).distinct().order_by('name'))
    if not qs.exists():
        return Party.objects.filter(company=company, is_active=True).order_by('name')
    return qs


def _warehouses(request, company):
    """انبارهای قابل انتخاب کاربر در همین شرکت."""
    if company is None:
        return type('Empty', (), {'all': lambda self, **kw: []})().all()
    return accessible_warehouses(request.user, company).order_by('name')


def _warehouse_or_none(request, company, raw):
    """انبار انتخابی از POST؛ ``None`` یعنی «بدون انبار» وگرنه چک دسترسی.

    تفکیک دو حالت مهم است: انباری که وجود ندارد (یا متعلق به شرکت دیگر است)
    = ``404``، ولی انباری که وجود دارد و کاربر به آن دسترسی ندارد = ``403``.
    """
    if not raw:
        return None
    wh = (Warehouse.objects
          .filter(company=company, pk=_int_pk(raw, 'warehouse'), is_active=True)
          .first())
    if wh is None:
        raise Http404('انبار یافت نشد.')
    return ensure_warehouse_access(request.user, company, wh)
def _paginator(qs, per_page=PAGE_SIZE):
    return Paginator(qs, per_page)


def _page_items(paginator, page):
    try:
        return paginator.page(page)
    except (PageNotAnInteger, EmptyPage):
        return paginator.page(1)


def _doc_links(request, company, invoice, kind):
    """لینک سند مالی و سند انبار متصل؛ اگر مجوز دیدن ندارند ``None`` می‌شود."""
    user = request.user
    voucher = invoice.voucher
    if voucher is not None and not _can(user, company, 'voucher.view'):
        voucher = None
    doc = delivery_of(invoice) if kind == 'sale' else receipt_of(invoice)
    if doc is not None and not user_can_warehouse(user, company, doc.warehouse):
        doc = None
    return voucher, doc


# --------------------------------------------------------------------------- #
#  خرید
# --------------------------------------------------------------------------- #
@login_required
@require_GET
def purchase_list(request):
    """لیست فاکتورهای خرید (با فیلتر وضعیت/فروشنده/تاریخ/جستجو)."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, PUR_VIEW)
    qs = (PurchaseInvoice.objects
          .select_related('supplier', 'voucher', 'warehouse')
          .filter(company=company))
    status = request.GET.get('status') or ''
    if status in dict(_status_choices(PurchaseInvoice)):
        qs = qs.filter(status=status)
    supplier_id = request.GET.get('supplier') or ''
    if supplier_id:
        qs = qs.filter(supplier_id=_int_pk(supplier_id, 'supplier'))
    date_from = request.GET.get('from') or ''
    date_to = request.GET.get('to') or ''
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    q = (request.POST.get('q') or request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(description__icontains=q)
                       | Q(supplier__name__icontains=q))
    try:
        page = max(int(request.GET.get('page') or 1), 1)
    except ValueError:
        page = 1
    paginator = _paginator(qs)
    return render(request, 'trading/purchase_list.html', {
        'company': company,'who_id': str(None or ''), 'title': 'فاکتورهای خرید',  'invoices': _page_items(paginator, page),
        'paginator': paginator, 'page': page, 'total': paginator.count,
        'status': status, 'supplier': supplier_id, 'q': q,
        'date_from': date_from, 'date_to': date_to,
        'parties': _parties(company, 'supplier'),
        'can_create': _can(request.user, company, PUR_CREATE),
        'status_choices': _status_choices(PurchaseInvoice),
    })


@login_required
@require_GET
def purchase_detail(request, pk):
    """جزئیات یک فاکتور خرید + قلم‌ها + حوالهٔ رسید انبار + سند مالی."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, PUR_VIEW)
    invoice = get_object_or_404(PurchaseInvoice, company=company, pk=pk)
    voucher, doc = _doc_links(request, company, invoice, 'purchase')
    return render(request, 'trading/purchase_detail.html', {
        'company': company,'title': 'فاکتور خرید',  'invoice': invoice, 'lines': invoice.lines.all(),
        'voucher': voucher, 'doc': doc,
        'can_pay': _can(request.user, company, PUR_PAY) or _can(request.user, company, PUR_CREATE),
        'can_cancel': _can(request.user, company, PUR_CANCEL),
    })


@login_required
def purchase_create(request):
    """فرم و ثبت فاکتور خرید (سند خرید + سند رسید انبار، اتمی)."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, PUR_CREATE)
    if request.method == 'GET':
        return render(request, 'trading/purchase_form.html', {
            'company': company,
            'products': _products(company),
            'title': 'فاکتور خرید جدید',
            'parties': _parties(company, 'supplier'),
            'warehouses': _warehouses(request, company),
        })
    errors = []
    supplier = warehouse = None
    vat = Decimal('0')
    try:
        supplier = Party.objects.filter(
            company=company,
            pk=_int_pk(request.POST.get('supplier'), 'supplier')).first()
        if supplier is None:
            raise ValidationError({'supplier': 'فروشنده را انتخاب کنید.'})
        warehouse = _warehouse_or_none(request, company, request.POST.get('warehouse'))
        vat = _dec(request.POST.get('vat_rate'), 'vat_rate', minimum=Decimal('0'))
        lines, errors = _parse_lines(request)
    except ValidationError as exc:
        errors += _service_errors(exc)
    if errors:
        for e in errors:
            messages.error(request, e)
        return redirect('trading:purchase_create')
    try:
        invoice = register_purchase(
            company, request.user, supplier=supplier, lines=lines,
            warehouse=warehouse, vat_rate=vat,
            date=_date(request.POST.get('date')),
            description=request.POST.get('description') or '',
            note=request.POST.get('note') or '',
        )
    except ValidationError as exc:
        for e in _service_errors(exc):
            messages.error(request, e)
        return redirect('trading:purchase_create')
    messages.success(request, f'فاکتور خرید {invoice.number} ثبت شد.')
    return redirect('trading:purchase_detail', pk=invoice.pk)


@login_required
@require_POST
def purchase_pay(request, pk):
    """ثبت پرداخت (نقدی/بانکی) روی یک فاکتور خرید."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, PUR_VIEW)
    if not (_can(request.user, company, PUR_PAY)
            or _can(request.user, company, PUR_CREATE)):
        raise PermissionDenied('اجرای این عملیات را ندارید.')
    invoice = get_object_or_404(PurchaseInvoice, company=company, pk=pk)
    try:
        amount = _dec(request.POST.get('amount'), 'amount', minimum=Decimal('0.01'))
        method = request.POST.get('method') or 'cash'
        pay_purchase(invoice, request.user, amount, method=method)
    except ValidationError as exc:
        for e in _service_errors(exc):
            messages.error(request, e)
        return redirect('trading:purchase_detail', pk=pk)
    note = (request.POST.get('note') or '').strip()
    if note:
        messages.info(request, f'توضیح: {note}')
    messages.success(request, f'پرداخت {amount:,} ریال ثبت شد. '
                              f'مانده: {invoice.balance:,} ریال')
    return redirect('trading:purchase_detail', pk=invoice.pk)


@login_required
@require_POST
def purchase_cancel(request, pk):
    """ابطال فاکتور خرید (سند معکوس + برگشت به انبار)."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, PUR_VIEW)
    _guard(request.user, company, PUR_CANCEL)
    invoice = get_object_or_404(PurchaseInvoice, company=company, pk=pk)
    try:
        cancel_purchase(invoice, request.user, note=request.POST.get('note') or '')
    except ValidationError as exc:
        for e in _service_errors(exc):
            messages.error(request, e)
        return redirect('trading:purchase_detail', pk=pk)
    messages.success(request, f'فاکتور خرید {invoice.number} ابطال شد.')
    return redirect('trading:purchase_detail', pk=pk)


# --------------------------------------------------------------------------- #
#  فروش
# --------------------------------------------------------------------------- #
@login_required
@require_GET
def sales_list(request):
    """لیست فاکتورهای فروش (با فیلتر وضعیت/مشتری/تاریخ/جستجو)."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, SAL_VIEW)
    qs = (Invoice.objects
          .select_related('customer', 'voucher', 'warehouse')
          .filter(company=company))
    status = request.GET.get('status') or ''
    if status in dict(_status_choices(Invoice)):
        qs = qs.filter(status=status)
    customer_id = request.GET.get('customer') or ''
    if customer_id:
        qs = qs.filter(customer_id=_int_pk(customer_id, 'customer'))
    date_from = request.GET.get('from') or ''
    date_to = request.GET.get('to') or ''
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(description__icontains=q)
                       | Q(customer__name__icontains=q))
    try:
        page = max(int(request.GET.get('page') or 1), 1)
    except ValueError:
        page = 1
    paginator = _paginator(qs)
    return render(request, 'trading/sales_list.html', {
        'company': company,'who_id': str(None or ''), 'title': 'فاکتورهای فروش',  'invoices': _page_items(paginator, page),
        'paginator': paginator, 'page': page, 'total': paginator.count,
        'status': status, 'customer': customer_id, 'q': q,
        'date_from': date_from, 'date_to': date_to,
        'parties': _parties(company, 'customer'),
        'can_create': _can(request.user, company, SAL_CREATE),
        'status_choices': _status_choices(Invoice),
    })


@login_required
@require_GET
def sales_detail(request, pk):
    """جزئیات یک فاکتور فروش + قلم‌ها + حوالهٔ خروج + بهای تمام‌شده."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, SAL_VIEW)
    invoice = get_object_or_404(Invoice, company=company, pk=pk)
    voucher, doc = _doc_links(request, company, invoice, 'sale')
    return render(request, 'trading/sales_detail.html', {
        'company': company,'title': 'فاکتور فاروش',  'invoice': invoice, 'lines': invoice.lines.all(),
        'voucher': voucher, 'doc': doc,
        'can_receive': _can(request.user, company, SAL_PAY) or _can(request.user, company, SAL_CREATE),
        'can_cancel': _can(request.user, company, SAL_CANCEL),
    })


@login_required
def sales_create(request):
    """فرم و ثبت فاکتور فروش (سند فروش + سند خروج انبار، اتمی)."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, SAL_CREATE)
    if request.method == 'GET':
        return render(request, 'trading/sales_form.html', {
            'company': company,
            'products': _products(company),
            'title': 'فاکتور فروش جدید',
            'parties': _parties(company, 'customer'),
            'warehouses': _warehouses(request, company),
        })
    errors = []
    customer = warehouse = None
    vat = Decimal('0')
    try:
        customer = Party.objects.filter(
            company=company,
            pk=_int_pk(request.POST.get('customer'), 'customer')).first()
        if customer is None:
            raise ValidationError({'customer': 'مشتری را انتخاب کنید.'})
        warehouse = _warehouse_or_none(request, company, request.POST.get('warehouse'))
        vat = _dec(request.POST.get('vat_rate'), 'vat_rate', minimum=Decimal('0'))
        lines, errors = _parse_lines(request)
    except ValidationError as exc:
        errors += _service_errors(exc)
    if errors:
        for e in errors:
            messages.error(request, e)
        return redirect('trading:sales_create')
    try:
        invoice = issue_sale(
            company, request.user, customer=customer, lines=lines,
            warehouse=warehouse, vat_rate=vat,
            date=_date(request.POST.get('date')),
            description=request.POST.get('description') or '',
            note=request.POST.get('note') or '',
        )
    except ValidationError as exc:
        for e in _service_errors(exc):
            messages.error(request, e)
        return redirect('trading:sales_create')
    messages.success(request, f'فاکتور فروش {invoice.number} صادر شد.')
    return redirect('trading:sales_detail', pk=invoice.pk)


@login_required
@require_POST
def sales_receive(request, pk):
    """ثبت دریافت وجه از مشتری روی یک فاکتور فروش."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, SAL_VIEW)
    if not (_can(request.user, company, SAL_PAY)
            or _can(request.user, company, SAL_CREATE)):
        raise PermissionDenied('اجرای این عملیات را ندارید.')
    invoice = get_object_or_404(Invoice, company=company, pk=pk)
    try:
        amount = _dec(request.POST.get('amount'), 'amount', minimum=Decimal('0.01'))
        method = request.POST.get('method') or 'cash'
        receive_payment(invoice, request.user, amount, method=method)
    except ValidationError as exc:
        for e in _service_errors(exc):
            messages.error(request, e)
        return redirect('trading:sales_detail', pk=pk)
    note = (request.POST.get('note') or '').strip()
    if note:
        messages.info(request, f'توضیح: {note}')
    messages.success(request, f'دریافت {amount:,} ریال ثبت شد. '
                              f'مانده: {invoice.balance:,} ریال')
    return redirect('trading:sales_detail', pk=invoice.pk)


@login_required
@require_POST
def sales_cancel(request, pk):
    """ابطال فاکتور فروش (سند معکوس + برگشت موجودی به انبار)."""
    company = _resolve_company(request, request.user)
    _guard(request.user, company, SAL_VIEW)
    _guard(request.user, company, SAL_CANCEL)
    invoice = get_object_or_404(Invoice, company=company, pk=pk)
    try:
        cancel_sale(invoice, request.user, note=request.POST.get('note') or '')
    except ValidationError as exc:
        for e in _service_errors(exc):
            messages.error(request, e)
        return redirect('trading:sales_detail', pk=pk)
    messages.success(request, f'فاکتور فروش {invoice.number} ابطال شد.')
    return redirect('trading:sales_detail', pk=invoice.pk)


def _products(company):
    """کالاهای فعال شرکت؛ برای فهرست انتخاب سطرها در فرم فاکتور."""
    from inventory.models import Product

    return Product.objects.filter(company=company, is_active=True).order_by('name')
