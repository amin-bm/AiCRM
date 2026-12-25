"""پنل انبارداری: رسید/حواله، انتقال، موجودی، شمارش، گردش کالا و گزارش‌ها.

هر انباردار فقط به انبارهای تعیین‌شده‌اش دسترسی دارد (inventory.access).
"""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import CompanyMember
from companies.models import Company
from core.jalali import parse_date_flex

from .access import (accessible_warehouses, ensure_warehouse_access, user_can,
                     user_can_warehouse)
from .models import (Product, StockBalance, StockCount, StockCountLine,
                     StockMovement, Warehouse, WarehouseDoc)
from .services import documents as docsvc
from .services import stock as stocksvc


# ------------------------------------------------------------------ ابزارها


def _company(request):
    """شرکت فعال: سوپرکاربر با ?company= شرکت دلخواه می‌گیرد."""
    company = getattr(request, 'active_company', None)
    if company is not None:
        return company
    if request.user.is_superuser:
        cid = request.GET.get('company') or request.POST.get('company')
        if cid:
            try:
                found = Company.objects.filter(pk=int(cid)).first()
            except (TypeError, ValueError):
                found = None
            if found:
                return found
        return Company.objects.order_by('pk').first()
    member = (CompanyMember.objects.filter(user=request.user, status='active')
              .select_related('company').order_by('pk').first())
    return member.company if member else None


def _warehouses(request, company):
    if company is None:
        return Warehouse.objects.none()
    return accessible_warehouses(request.user, company)


def _products(company, kind=None):
    qs = Product.objects.filter(company=company, is_active=True)
    if kind:
        qs = qs.filter(product_type=kind)
    return qs.select_related('unit').order_by('name')


def _errors(exc):
    out = []
    for m in getattr(exc, 'messages', []):
        out += [str(x) for x in m.values()] if isinstance(m, dict) else [str(m)]
    return out or ['خطای نامشخص در عملیات انبار.']


def _dec(value, default=None):
    try:
        return Decimal(str(value).replace(',', '').strip() or 0)
    except (InvalidOperation, TypeError, ValueError):
        return default


def _can_view_voucher(request, company):
    """آیا کاربر به سند حسابداریِ متصل دسترسی دارد؟

    لینک «سند حسابداری» فقط وقتی نشان داده می‌شود که کاربر مجوز ``voucher.view``
    داشته باشد؛ در غیر این صورت شمارهٔ سند به‌عنوان متن صرف (بدون لینک) دیده می‌شود
    تا اطلاعات پنل حسابداری فاش نشود.
    """
    if company is None:
        return False
    try:
        return bool(user_can(request.user, company, 'voucher.view'))
    except Exception:
        return False


def _guard_doc(request, company, doc):
    if doc.company_id != company.pk:
        raise PermissionDenied('سند متعلق به شرکت دیگری است.')
    if not user_can_warehouse(request.user, company, doc.warehouse):
        raise PermissionDenied('به انبار این سند دسترسی ندارید.')
    return doc


def _lines_from_post(request, company):
    """سطرهای فرم سند -> فهرست Dictionary که ``create_doc`` می‌خواهد."""
    rows, merged = {}, {}
    ids = request.POST.getlist('product')
    qtys = request.POST.getlist('qty')
    costs = request.POST.getlist('unit_cost')
    descs = request.POST.getlist('description')
    for i, pid in enumerate(ids):
        qty = _dec(qtys[i] if i < len(qtys) else None)
        if not pid or qty is None or qty <= 0:
            continue
        product = Product.objects.filter(pk=int(pid), company=company).first()
        if product is None:
            continue
        if product.pk not in merged:
            merged[product.pk] = {'product': product, 'qty': qty, 'unit_cost': None,
                                  'description': ''}
            rows[product.pk] = merged[product.pk]
        merged[product.pk]['qty'] += qty
        cost = _dec(costs[i] if i < len(costs) else None)
        if cost is not None and cost > 0:
            merged[product.pk]['unit_cost'] = cost
        desc = descs[i].strip() if i < len(descs) else ''
        if desc:
            merged[product.pk]['description'] = desc[:200]
    return list(rows.values())


def _ctx(request, company, active_page, **extra):
    ctx = {
        'active_page': active_page,
        'company': company,
        'warehouses': _warehouses(request, company) if company else Warehouse.objects.none(),
        'can_create': bool(company) and user_can(request.user, company, 'doc.create'),
        'can_approve': bool(company) and user_can(request.user, company, 'doc.approve'),
        'can_transfer': bool(company) and user_can(request.user, company, 'transfer.create'),
        'can_count': bool(company) and user_can(request.user, company, 'count.create'),
        'can_apply': bool(company) and user_can(request.user, company, 'count.apply'),
        'can_value': bool(company) and user_can(request.user, company, 'stock.value'),
        # تنظیمات انبار/انباردار: مدیر شرکت باید حتی وقتی هنوز انباری ندارد،
        # صفحهٔ «تنظیمات» را ببیند (وگرنه قفل می‌شود).
        'can_manage_warehouses': bool(company) and
                                 user_can(request.user, company, 'warehouse.manage'),
        'can_manage_staff': bool(company) and user_can(request.user, company, 'staff.manage'),
        'today': timezone.localdate(),
    }
    ctx.update(extra)
    return ctx


# ------------------------------------------------------------------ داشبورد


def dashboard(request):
    company = _company(request)
    if company is None:
        messages.error(request, 'شرکت فعالی برای این حساب وجود ندارد.')
        return render(request, 'inventory/dashboard.html', _ctx(request, None, 'dashboard'))
    user = request.user
    whs = _warehouses(request, company)
    docs = docsvc.accessible_docs(user, company)
    balances = stocksvc.stock_levels(company)
    if whs is not None and hasattr(whs, 'filter'):
        balances = balances.filter(warehouse__in=whs)
    drafts = docs.filter(status=WarehouseDoc.Status.DRAFT).count()
    recent = docs.order_by('-id')[:8]
    # توجه: پیش از برش (slice) کوئری را فیلتر نمی‌توان کرد؛ پس شمارش‌های باز را
    # از همان کوئریِ اصلی و جدا از نسخهٔ برش‌خورده محاسبه می‌کنیم.
    counts_all = StockCount.objects.filter(company=company)
    counts = counts_all.order_by('-id')[:5]
    kpis = {
        'warehouses': whs.count() if hasattr(whs, 'count') else 0,
        'products': balances.count(),
        'drafts': drafts,
        'docs': docs.count(),
        'open_counts': counts_all.exclude(status=StockCount.Status.APPROVED).exclude(
            status=StockCount.Status.CANCELLED).count(),
    }
    return render(request, 'inventory/dashboard.html', _ctx(
        request, company, 'dashboard',
        kpis=kpis, recent=recent, balances=balances[:10], counts=counts,
        top=balances.order_by('-qty')[:10],
    ))


# ------------------------------------------------------- رسید / حواله انبار


def doc_list(request):
    company = _company(request)
    kind = request.GET.get('kind') or ''
    if kind not in ('receipt', 'issue'):
        kind = ''
    docs = docsvc.accessible_docs(request.user, company) if company else WarehouseDoc.objects.none()
    if kind:
        docs = docs.filter(kind=kind)
    q = (request.GET.get('q') or '').strip()
    if q:
        docs = docs.filter(Q(number__icontains=q) | Q(ref__icontains=q) | Q(note__icontains=q))
    status = request.GET.get('status') or ''
    if status:
        docs = docs.filter(status=status)
    wh = request.GET.get('warehouse')
    if wh:
        docs = docs.filter(warehouse_id=wh)
    return render(request, 'inventory/doc_list.html', _ctx(
        request, company, kind or 'docs', kind=kind,
        docs=docs.select_related('warehouse', 'voucher')[:200],
        q=q, status=status, wh=wh or '',
        can_view_voucher=_can_view_voucher(request, company),
    ))


def doc_create(request, kind):
    company = _company(request)
    if company is None:
        messages.error(request, 'شرکت فعالی وجود ندارد.')
        return redirect('inventory:dashboard')
    if not user_can(request.user, company, 'doc.create'):
        raise PermissionDenied('اجازهٔ ایجاد سند انبار را ندارید.')
    if kind not in ('receipt', 'issue'):
        raise PermissionDenied('نوع سند نامعتبر است.')
    whs = _warehouses(request, company)
    if request.method == 'POST':
        warehouse = whs.filter(pk=request.POST.get('warehouse')).first()
        if warehouse is None:
            messages.error(request, 'انبار را انتخاب کنید (یا دسترسی ندارید).')
        else:
            lines = _lines_from_post(request, company)
            if not lines:
                messages.error(request, 'حداقل یک قلم کالا با تعداد مثبت لازم است.')
            else:
                try:
                    doc = docsvc.create_doc(
                        company, request.user, kind=kind, warehouse=warehouse,
                        date=parse_date_flex(request.POST.get('date')) or None, lines=lines,
                        ref=request.POST.get('ref', ''), note=request.POST.get('note', ''),
                    )
                except ValidationError as exc:
                    for m in _errors(exc):
                        messages.error(request, m)
                else:
                    messages.success(request, f'سند «{doc}» ثبت شد.')
                    return redirect('inventory:doc-detail', pk=doc.pk)
    return render(request, 'inventory/doc_form.html', _ctx(
        request, company, kind, kind=kind, products=_products(company), warehouses=whs,
        today=timezone.localdate(),
    ))


def doc_detail(request, pk):
    company = _company(request)
    # جست‌وجو روی اسناد مجاز کاربر: سندِ انبارِ دیگری «۴۰۴» می‌دهد تا وجودش
    # فاش نشود (۴۰۳ یعنی سند هست ولی شما نمی‌توانید — اطلاعات لو می‌رود).
    # ``select_related`` روی کوئری‌ست انجام می‌شود نه روی نمونهٔ برگشتی
    # (وگرنه روی ``WarehouseDoc`` صدای ``select_related`` خطا می‌دهد).
    doc = get_object_or_404(
        docsvc.accessible_docs(request.user, company).select_related('voucher'), pk=pk)
    _guard_doc(request, company, doc)
    return render(request, 'inventory/doc_detail.html', _ctx(
        request, company, doc.kind, doc=doc,
        source_link=_source_link(request, company, doc),
        movements=docsvc.doc_movements(doc),
        can_view_voucher=_can_view_voucher(request, company),
        can_cancel=doc.status == WarehouseDoc.Status.DRAFT and user_can(request.user, company, 'doc.cancel'),
        can_approve=doc.status == WarehouseDoc.Status.DRAFT and user_can(request.user, company, 'doc.approve'),
    ))


@require_POST
def doc_approve(request, pk):
    company = _company(request)
    doc = _guard_doc(request, company, get_object_or_404(WarehouseDoc.objects.filter(company=company), pk=pk))
    if not user_can(request.user, company, 'doc.approve'):
        raise PermissionDenied('اجازهٔ تأیید سند را ندارید.')
    try:
        docsvc.approve_doc(doc, request.user, date=parse_date_flex(request.POST.get('date')) or None)
    except ValidationError as exc:
        for m in _errors(exc):
            messages.error(request, m)
    else:
        messages.success(request, 'سند تأیید و موجودی انبار اعمال شد.')
    return redirect('inventory:doc-detail', pk=doc.pk)


@require_POST
def doc_cancel(request, pk):
    company = _company(request)
    doc = _guard_doc(request, company, get_object_or_404(WarehouseDoc.objects.filter(company=company), pk=pk))
    if not user_can(request.user, company, 'doc.cancel'):
        raise PermissionDenied('اجازهٔ ابطال سند را ندارید.')
    try:
        docsvc.cancel_doc(doc, request.user, date=parse_date_flex(request.POST.get('date')) or None,
                          note=request.POST.get('note', ''))
    except ValidationError as exc:
        for m in _errors(exc):
            messages.error(request, m)
    else:
        messages.success(request, 'سند لغو شد.')
    return redirect('inventory:doc-detail', pk=doc.pk)


def transfer_create(request):
    company = _company(request)
    if company is None:
        messages.error(request, 'شرکت فعالی وجود ندارد.')
        return redirect('inventory:dashboard')
    if not user_can(request.user, company, 'transfer.create'):
        raise PermissionDenied('اجازهٔ انتقال کالا را ندارید.')
    whs = _warehouses(request, company)
    if request.method == 'POST':
        src = whs.filter(pk=request.POST.get('from_warehouse')).first()
        dst = whs.filter(pk=request.POST.get('to_warehouse')).first()
        product = Product.objects.filter(pk=request.POST.get('product'), company=company).first()
        qty = _dec(request.POST.get('qty'))
        if not (src and dst and product) or src.pk == dst.pk or qty is None or qty <= 0:
            messages.error(request, 'انبار مبدأ و مقصد، کالا و تعداد مثبت را درست وارد کنید.')
        else:
            try:
                stocksvc.transfer_stock(company, request.user, from_warehouse=src, to_warehouse=dst,
                                        product=product, qty=qty, date=parse_date_flex(request.POST.get('date')) or None,
                                        note=request.POST.get('note', ''))
            except ValidationError as exc:
                for m in _errors(exc):
                    messages.error(request, m)
            else:
                messages.success(request, 'انتقال کالا بین انبارها ثبت شد.')
                return redirect('inventory:stock')
    return render(request, 'inventory/transfer_form.html', _ctx(
        request, company, 'transfer', products=_products(company), today=timezone.localdate(),
    ))


def stock_list(request):
    company = _company(request)
    balances = StockBalance.objects.none()
    warehouse = None
    q = (request.GET.get('q') or '').strip()
    if company is not None:
        wh = request.GET.get('warehouse')
        warehouse = _warehouses(request, company).filter(pk=wh).first() if wh else None
        balances = stocksvc.stock_levels(company, warehouse=warehouse)
        if q:
            balances = balances.filter(Q(product__name__icontains=q) | Q(product__sku__icontains=q))
    return render(request, 'inventory/stock_list.html', _ctx(
        request, company, 'stock', balances=balances, wh=warehouse, q=q,
        can_value=user_can(request.user, company, 'stock.value') if company else False,
    ))


def movement_list(request):
    company = _company(request)
    qs = StockMovement.objects.none()
    if company is not None and user_can(request.user, company, 'movement.view'):
        qs = (StockMovement.objects.filter(company=company)
              .select_related('warehouse', 'product').order_by('-date', '-id'))
        if (w := request.GET.get('warehouse')):
            qs = qs.filter(warehouse_id=w)
        if (p := request.GET.get('product')):
            qs = qs.filter(product_id=p)
        if (d := parse_date_flex(request.GET.get('date') or '')):
            qs = qs.filter(date=d)
        allowed = _warehouses(request, company)
        qs = qs.filter(warehouse__in=allowed)
    return render(request, 'inventory/movement_list.html', _ctx(request, company, 'movements', movements=qs[:300]))


def count_list(request):
    company = _company(request)
    qs = StockCount.objects.none()
    if company is not None:
        qs = StockCount.objects.filter(company=company).select_related('warehouse').order_by('-id')[:200]
    return render(request, 'inventory/count_list.html', _ctx(request, company, 'count', counts=qs))


def _count(request, pk):
    company = _company(request)
    count = get_object_or_404(StockCount.objects.filter(company=company), pk=pk)
    ensure_warehouse_access(request.user, company, count.warehouse)
    return company, count


def count_start(request):
    company = _company(request)
    if company is None or not user_can(request.user, company, 'count.create'):
        raise PermissionDenied('اجازهٔ شروع شمارش را ندارید.')
    if request.method == 'POST':
        warehouse = _warehouses(request, company).filter(pk=request.POST.get('warehouse')).first()
        if warehouse is None:
            messages.error(request, 'انبار را انتخاب کنید.')
        else:
            try:
                count = docsvc.start_count(company, request.user, warehouse=warehouse,
                                           date=parse_date_flex(request.POST.get('date')) or None,
                                           note=request.POST.get('note', ''))
            except ValidationError as exc:
                for m in _errors(exc):
                    messages.error(request, m)
            else:
                messages.success(request, 'شمارش موجودی ایجاد شد.')
                return redirect('inventory:count-detail', pk=count.pk)
    return render(request, 'inventory/count_start.html', _ctx(request, company, 'count'))


def count_detail(request, pk):
    company, count = _count(request, pk)
    return render(request, 'inventory/count_detail.html', _ctx(
        request, company, 'count', count=count,
        lines=count.lines.select_related('product__unit').order_by('product__name'),
        movements=docsvc.count_movements(count),
        can_apply=user_can(request.user, company, 'count.apply'),
        products=[] if count.status != StockCount.Status.DRAFT else _products(company),
    ))


@require_POST
def count_add_line(request, pk):
    company, count = _count(request, pk)
    product = Product.objects.filter(pk=request.POST.get('product'), company=company).first()
    try:
        docsvc.add_count_line(count, request.user, product=product)
    except ValidationError as exc:
        for m in _errors(exc):
            messages.error(request, m)
    else:
        messages.success(request, 'قلم به شمارش اضافه شد.')
    return redirect('inventory:count-detail', pk=count.pk)


@require_POST
def count_record(request, pk):
    company, count = _count(request, pk)
    line = get_object_or_404(count.lines, pk=pk)
    qty = _dec(request.POST.get('counted_qty'), Decimal(0))
    try:
        docsvc.record_count(line, request.user, qty)
    except ValidationError as exc:
        for m in _errors(exc):
            messages.error(request, m)
    else:
        messages.success(request, 'عدد شمارش ثبت شد.')
    return redirect('inventory:count-detail', pk=count.pk)


@require_POST
def count_apply(request, pk):
    company, count = _count(request, pk)
    if not user_can(request.user, company, 'count.apply'):
        raise PermissionDenied('اجازهٔ اعمال شمارش را ندارید.')
    try:
        docsvc.apply_count(count, request.user, date=parse_date_flex(request.POST.get('date')) or None,
                           note=request.POST.get('note', ''))
    except ValidationError as exc:
        for m in _errors(exc):
            messages.error(request, m)
    else:
        messages.success(request, 'شمارش اعمال و مغایرت‌ها در انبار ثبت شد.')
    return redirect('inventory:count-detail', pk=count.pk)


@require_POST
def count_cancel(request, pk):
    company, count = _count(request, pk)
    try:
        docsvc.cancel_count(count, request.user, note=request.POST.get('note', ''))
    except ValidationError as exc:
        for m in _errors(exc):
            messages.error(request, m)
    else:
        messages.success(request, 'شمارش لغو شد.')
    return redirect('inventory:count-detail', pk=count.pk)


def report(request):
    company = _company(request)
    data = {}
    if company is not None:
        allowed = _warehouses(request, company)
        data['rows'] = (Warehouse.objects.filter(company=company, pk__in=allowed)
                        .annotate(item_count=Count('balances', distinct=True),
                                  total_qty=Sum('balances__qty'),
                                  total_value=Sum('balances__value'),
                                  total_docs=Count('docs', distinct=True))
                        .order_by('name'))
        data['movement_types'] = (StockMovement.objects.filter(company=company, warehouse__in=allowed)
                                  .values('movement_type').annotate(total=Sum('qty')))
        data['by_product'] = (stocksvc.stock_levels(company).filter(warehouse__in=allowed)
                              .select_related('product', 'warehouse')[:100])
    return render(request, 'inventory/report.html', _ctx(request, company, 'report', **data))


def source_invoice_of(doc):
    """ ``(فاکتور مبدأ، نوع آن)`` برای سند انبار؛ ``(None, None)`` اگر مبدأ ندارد.

    پل نمایشی دوطرفه: از سند انبار به سند تجاری. از رابطهٔ معکوس مدل
    استفاده می‌شود تا این ماژول نیازی به ``import trading`` در سطح ماژول
    نداشته باشد (جلوگیری از import حلقه‌ای). نوع صریح برمی‌گردد چون هر دو
    سند تجاری روی یک ``Invoice``-پدر تعریف نشده‌اند و تمپلیت نمی‌تواند با
    نگاه به یک نمونه، مسیر خرید را از فروش تشخیص دهد.
    """
    try:
        inv = doc.purchase_invoice          # OneToOne معکوس از PurchaseInvoice.receipt
        if inv is not None:
            return inv, 'purchase'
    except Exception:
        pass
    try:
        inv = doc.sales_invoices.order_by('-pk').first()   # FK معکوس از Invoice.delivery
    except Exception:
        inv = None
    return (inv, 'sales') if inv is not None else (None, None)


def _source_link(request, company, doc):
    """لینک «فاکتور مرجع» در صفحهٔ سند انبار: ``{'url', 'kind', 'number'}`` یا ``None``.

    همان قاعدهٔ «سند حسابداری متصل» (``_can_view_voucher``): بدون مجوز
    مشاهدهٔ ماژول تجاریِ مربوط لینکی ساخته نمی‌شود؛ وگرنه انبارداری که به
    خرید/فاروش دسترسی ندارد روی لینک ۴۰۳ می‌خورد و وجود سند تجاری هم فاش
    می‌شود. شمارهٔ سند عمداً جدا برمی‌گردد تا تمپلیت با فیلتر ``fa`` آن را
    چاپ کند (رقم فارسی، هم‌خانوادهٔ بقیهٔ پنل).
    """
    if company is None:
        return None
    inv, kind = source_invoice_of(doc)
    if inv is None:
        return None
    if kind == 'purchase':
        perm, name = 'purchase.view', 'trading:purchase_detail'
    else:
        perm, name = 'sales.view', 'trading:sales_detail'
    try:
        if not user_can(request.user, company, perm):
            return None
        return {'url': reverse(name, args=[inv.pk]), 'kind': kind,
                'number': inv.number}
    except Exception:
        return None
