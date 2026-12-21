# -*- coding: utf-8 -*-
"""اسناد عملیاتی انبار (رسید/حواله) و شمارش موجودی — لایهٔ سرویس.

قواعد ثابت:
- سند پیش‌نویس هیچ اثر انباری ندارد؛ تراکنش‌های موجودی فقط هنگام «تأیید»
  نوشته می‌شوند (پس از این‌که انباردار دسترسی‌اش به انبار بررسی شد).
- ابطال = تراکنش‌های برعکس با همان مقدار؛ هیچ تراکنش انباری ویرایش/حذف نمی‌شود
  (همان فلسفهٔ «سند برعکس» در حسابداری).
- شمارهٔ سند هنگام تأیید اختصاص می‌یابد (یکتا در هر شرکت + نوع سند).
- منبع تراکنش‌ها با GenericForeignKey به همین سند گره می‌خورد تا از کارت سند
  بتوان «گردش کالا»ی آن را دید.
"""
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from ledger.services.audit import log_event

from ..access import ensure_warehouse_access, warehouse_ids
from ..models import (
    StockBalance, StockCount, StockCountLine, StockMovement, WarehouseDoc,
    WarehouseLine, WarehouseStaff, ZERO,
)

MONEY = Decimal('0.01')

# ترانهادهٔ نوع تراکنش برای هرkind سند
KIND_MOVEMENT = {
    WarehouseDoc.Kind.RECEIPT: StockMovement.Kind.RECEIPT_IN,
    WarehouseDoc.Kind.ISSUE: StockMovement.Kind.ISSUE_OUT,
}
# تراکنش برعکس (برای ابطال)
REVERSE_MOVEMENT = {
    StockMovement.Kind.RECEIPT_IN: StockMovement.Kind.ISSUE_OUT,
    StockMovement.Kind.ISSUE_OUT: StockMovement.Kind.RECEIPT_IN,
    StockMovement.Kind.ADJUST_IN: StockMovement.Kind.ADJUST_OUT,
    StockMovement.Kind.ADJUST_OUT: StockMovement.Kind.ADJUST_IN,
    StockMovement.Kind.TRANSFER_IN: StockMovement.Kind.TRANSFER_OUT,
    StockMovement.Kind.TRANSFER_OUT: StockMovement.Kind.TRANSFER_IN,
}


def _clean_lines(lines):
    """[q: مقدار > ۰، کالا، بهای واحد (اختیاری)، شرح] → لیست دیکشنری تمیز."""
    if not lines:
        raise ValidationError({'lines': 'حداقل یک قلم کالا لازم است.'})
    cleaned = []
    seen = set()
    for row in lines:
        product = row.get('product')
        if product is None:
            raise ValidationError({'lines': 'کالای هر قلم الزامی است.'})
        try:
            qty = Decimal(str(row.get('qty', 0)))
        except Exception:
            raise ValidationError({'lines': f'مقدار نامعتبر: {row.get("qty")}'})
        if qty <= 0:
            raise ValidationError({'lines': f'مقدار «{product.name}» باید مثبت باشد.'})
        unit_cost = row.get('unit_cost')
        unit_cost = None if unit_cost in (None, '') else Decimal(str(unit_cost))
        if unit_cost is not None and unit_cost < 0:
            raise ValidationError({'lines': f'بهای «{product.name}» منفی است.'})
        if product.pk in seen:
            raise ValidationError(
                {'lines': f'کالای «{product.name}» تکرار شده است؛ مقادیر را جمع کنید.'})
        seen.add(product.pk)
        cleaned.append({'product': product, 'qty': qty, 'unit_cost': unit_cost,
                        'description': (row.get('description') or '')[:200]})
    return cleaned


def _resolve_warehouses(company, lines):
    """همهٔ اقلام باید کالای همان شرکت و ردیابی‌شده باشند."""
    for row in lines:
        product = row['product']
        if product.company_id != company.id:
            raise ValidationError({'lines': f'کالای «{product.name}» مال شرکت دیگری است.'})
        if not product.is_tracked:
            raise ValidationError(
                {'lines': f'کالای «{product.name}» ردیابی موجودی ندارد.'})


def next_doc_number(company, kind):
    """شمارهٔ بعدی سند انبار (یکتا در شرکت + نوع سند؛ فقط هنگام تأیید)."""
    last = (WarehouseDoc.objects.filter(company=company, kind=kind)
            .aggregate(m=Max('number'))['m'] or 0)
    return last + 1


def doc_movements(doc):
    """تراکنش‌های انباریِ متعلق به یک سند (از طریق GenericForeignKey)."""
    ct = ContentType.objects.get_for_model(WarehouseDoc)
    return (StockMovement.objects
            .filter(source_content_type=ct, source_object_id=str(doc.pk))
            .select_related('product', 'warehouse').order_by('id'))


def count_movements(count):
    """تراکنش‌های اصلاحیِ یک شمارش موجودی."""
    ct = ContentType.objects.get_for_model(StockCount)
    return (StockMovement.objects
            .filter(source_content_type=ct, source_object_id=str(count.pk))
            .select_related('product', 'warehouse').order_by('id'))


def doc_qs(company):
    return WarehouseDoc.objects.filter(company=company).select_related(
        'warehouse', 'party').prefetch_related('lines__product__unit')


def create_doc(company, user, *, kind, warehouse, date=None, lines,
               party=None, ref='', note='', status=WarehouseDoc.Status.DRAFT,
               post_voucher=True):
    """ایجاد رسید/حوالهٔ انبار (پیش‌نویس یا مستقیماً تأییدشده).

    پیش‌نویس = صفر اثر انباری. اگر ``status=approved`` باشد همان لحظه
    تراکنش‌های موجودی ثبت و شمارهٔ سند اختصاص می‌یابد.

    ``post_voucher=False`` یعنی «سند حسابداریِ خودکار نساز» — برای رسیدِ
    فاکتور خرید: سند مالیِ خرید (موجودی/مالیات خرید ← پرداختنی) یک‌بار ساخته
    می‌شود و رسید انبار فقط انبار را تغذیه می‌کند (وگرنه دو بار شناسایی می‌شود).
    """
    from .stock import apply_movement  # import در محل: از چرخهٔ import پرهیز

    if kind not in KIND_MOVEMENT:
        raise ValidationError({'kind': 'نوع سند انبار نامعتبر است.'})
    ensure_warehouse_access(user, company, warehouse)
    date = date or timezone.localdate()
    lines = _clean_lines(lines)
    _resolve_warehouses(company, lines)

    with transaction.atomic():
        doc = WarehouseDoc.objects.create(
            company=company, kind=kind, date=date, warehouse=warehouse,
            party=party, ref=ref, note=note,
            status=WarehouseDoc.Status.DRAFT, created_by=user)
        WarehouseLine.objects.bulk_create([
            WarehouseLine(doc=doc, product=r['product'], qty=r['qty'],
                          unit_cost=(r['unit_cost'] or ZERO),
                          description=r['description']) for r in lines])
        if status == WarehouseDoc.Status.APPROVED:
            _approve(doc, user, date=date, post_voucher=post_voucher)
    log_event(company, user, f'inventory.doc_create.{kind}', doc,
              new={'warehouse': warehouse.name, 'lines': len(lines),
                   'status': doc.status})
    return doc


def update_doc(doc, user, *, date=None, warehouse=None, party=None, ref=None,
               note=None, lines=None):
    """ویرایش سند — فقط پیش‌نویس؛ اقلام کامل جایگزین می‌شوند."""
    if doc.status != WarehouseDoc.Status.DRAFT:
        raise ValidationError({'status': 'فقط سند پیش‌نویس قابل ویرایش است.'})
    ensure_warehouse_access(user, doc.company, warehouse or doc.warehouse)
    with transaction.atomic():
        if date is not None:
            doc.date = date
        if warehouse is not None:
            doc.warehouse = warehouse
        if party is not None:
            doc.party = party
        if ref is not None:
            doc.ref = ref[:60]
        if note is not None:
            doc.note = note
        doc.save()
        if lines is not None:
            cleaned = _clean_lines(lines)
            _resolve_warehouses(doc.company, cleaned)
            doc.lines.all().delete()
            WarehouseLine.objects.bulk_create([
                WarehouseLine(doc=doc, product=r['product'], qty=r['qty'],
                              unit_cost=(r['unit_cost'] or ZERO),
                              description=r['description']) for r in cleaned])
    log_event(doc.company, user, 'inventory.doc_update', doc)
    return doc


def _approve(doc, user, *, date=None, post_voucher=True):
    """تأیید سند: شماره + تراکنش‌های موجودی (هستهٔ اتمی؛ از create_doc صدا زده شود)."""
    from .stock import apply_movement

    if doc.status != WarehouseDoc.Status.DRAFT:
        raise ValidationError({'status': 'سند قبلاً تأیید یا لغو شده است.'})
    lines = list(doc.lines.select_related('product'))
    if not lines:
        raise ValidationError({'lines': 'سند بدون قلم قابل تأیید نیست.'})
    for line in lines:
        unit_cost = line.unit_cost or None
        if unit_cost is None and doc.kind == WarehouseDoc.Kind.RECEIPT:
            unit_cost = line.product.purchase_price or ZERO
        apply_movement(
            doc.company, user, warehouse=doc.warehouse, product=line.product,
            movement_type=KIND_MOVEMENT[doc.kind], qty=line.qty,
            unit_cost=unit_cost, date=date or doc.date, source=doc,
            note=doc.ref or doc.note[:200])
    doc.number = next_doc_number(doc.company, doc.kind)
    doc.status = WarehouseDoc.Status.APPROVED
    doc.approved_by = user
    doc.approved_at = timezone.now()
    doc.save(update_fields=['number', 'status', 'approved_by', 'approved_at',
                            'updated_at'])
    # اتصال دو ماژول: سند انبار ← سند حسابداری FINAL (خودکار)
    if post_voucher:
        from .posting import post_doc_voucher
        post_doc_voucher(doc, user, date=date or doc.date)


def approve_doc(doc, user, *, date=None, post_voucher=True):
    """تأیید سند انبار + ثبت تراکنش‌ها (اتمی) + ثبت در تاریخچه."""
    with transaction.atomic():
        _approve(doc, user, date=date, post_voucher=post_voucher)
    log_event(doc.company, user, f'inventory.doc_approve.{doc.kind}', doc,
              new={'number': doc.number, 'lines': doc.lines.count()})
    return doc


def cancel_doc(doc, user, *, date=None, note=''):
    """لغو سند انبار = برگشت تراکنش‌های موجودی + برگشت سند حسابداری (اتمی)."""
    from .posting import reverse_doc_voucher
    with transaction.atomic():
        result = _cancel_doc_inner(doc, user, date=date, note=note)
        reverse_doc_voucher(doc, user, date=date)
    return result


def _cancel_doc_inner(doc, user, *, date=None, note=''):
    """ابطال سند تأییدشده = تراکنش‌های برعکس (هیچ تراکنشی حذف نمی‌شود).

    موجودی دقیقاً به حالت پیش از سند برمی‌گردد؛ برای انبارهایی که بعد از سند
    خروج داشته‌اند، موجودی می‌تواند موقتاً منفی شود و با یک رسید اصلاح می‌شود
    (مثل حسابداری: هیچ سندی ویرایش نمی‌شود).
    """
    from .stock import apply_movement

    if doc.status != WarehouseDoc.Status.APPROVED:
        raise ValidationError({'status': 'فقط سند تأییدشده قابل ابطال است.'})
    date = date or timezone.localdate()
    original = list(doc_movements(doc))
    if not original:
        raise ValidationError({'status': 'تراکنشی برای این سند یافت نشد.'})
    with transaction.atomic():
        for mv in original:
            apply_movement(
                doc.company, user, warehouse=mv.warehouse, product=mv.product,
                movement_type=REVERSE_MOVEMENT[mv.movement_type], qty=mv.qty,
                unit_cost=mv.unit_cost, date=date, source=doc,
                note=note or f'ابطال سند {doc.number or doc.pk}')
        doc.status = WarehouseDoc.Status.CANCELLED
        doc.save(update_fields=['status', 'updated_at'])
    log_event(doc.company, user, f'inventory.doc_cancel.{doc.kind}', doc,
              new={'reversed': len(original), 'note': note})
    return doc


def accessible_docs(user, company, kind=None):
    """اسناد انبار کاربر: فقط انبارهای خودش (مدیر/کاربر ویژه = همه)."""
    qs = doc_qs(company)
    ids = warehouse_ids(user, company)
    if ids is not None:
        if not ids:
            return qs.none()
        qs = qs.filter(warehouse_id__in=ids)
    if kind:
        qs = qs.filter(kind=kind)
    return qs


# ---------------------------------------------------------------------------
# شمارش موجودی (Stocktaking)
# ---------------------------------------------------------------------------

def start_count(company, user, *, warehouse, date=None, products=None, note=''):
    """آغاز شمارش: یک ``StockCount`` + سطر برای هر کالای دارای مانده.

    ``system_qty`` (=مانده سیستم) در همان لحظه در سطر ثبت (snapshot) می‌شود تا
    انباردار فقط «شمارش واقعی» را وارد کند و اختلاف بعداً محاسبه شود.
    """
    ensure_warehouse_access(user, company, warehouse)
    date = date or timezone.localdate()
    with transaction.atomic():
        count = StockCount.objects.create(
            company=company, warehouse=warehouse, date=date, note=note,
            status=StockCount.Status.DRAFT, created_by=user)
        if products is None:
            balances = (StockBalance.objects
                        .filter(company=company, warehouse=warehouse,
                                qty__gt=ZERO)
                        .select_related('product')
                        .order_by('product__sku', 'product__name'))
            products = [b.product for b in balances]
        lines = []
        for product in products:
            if product.company_id != company.id:
                raise ValidationError(
                    {'products': f'کالای «{product.name}» مال شرکت دیگری است.'})
            if not product.is_tracked:
                continue
            system_qty = _balance_of(company, warehouse, product).qty
            lines.append(StockCountLine(count=count, product=product,
                                        system_qty=system_qty))
        if not lines:
            count.delete()
            raise ValidationError(
                {'warehouse': 'کالایی برای شمارش وجود ندارد؛ کالاها را انتخاب کنید.'})
        StockCountLine.objects.bulk_create(lines)
    log_event(company, user, 'inventory.count_start', count,
              new={'warehouse': warehouse.name, 'lines': len(lines)})
    return count


def _balance_of(company, warehouse, product):
    return StockBalance.objects.filter(company=company, warehouse=warehouse,
                                       product=product).first()


def add_count_line(count, user, *, product):
    """افزودن سطر شمارش برای کالایی که در مانده‌ها نبوده (کمی=۰)."""
    if count.status != StockCount.Status.DRAFT:
        raise ValidationError({'status': 'شمارش بسته شده است.'})
    if count.lines.filter(product=product).exists():
        raise ValidationError({'product': 'این کالا در شمارش هست.'})
    line = StockCountLine.objects.create(
        count=count, product=product, system_qty=ZERO, counted_qty=None)
    log_event(count.company, user, 'inventory.count_line_add', count,
              new={'product': str(product)})
    return line


def record_count(line, user, counted_qty):
    """ثبت/اصلاح «مقدار شمارش‌شده» یک سطر (فقط تا زمانی‌که شمارش باز است)."""
    if line.count.status != StockCount.Status.DRAFT:
        raise ValidationError({'status': 'شمارش بسته شده است.'})
    if counted_qty is None or counted_qty == '':
        line.counted_qty = None
    else:
        try:
            counted_qty = Decimal(str(counted_qty))
        except Exception:
            raise ValidationError({'qty': 'مقدار شمارش نامعتبر است.'})
        if counted_qty < 0:
            raise ValidationError({'qty': 'مقدار شمارش منفی نیست.'})
    line.counted_qty = counted_qty
    line.counted_by = user
    line.counted_at = timezone.now()
    line.save(update_fields=['counted_qty', 'counted_by', 'counted_at'])
    # ``new=`` و نه ``extra=``: پارامترِ ``extra`` در ``log_event`` هرگز در
    # بدنه استفاده نمی‌شد — داده بی‌صدا دور ریخته می‌شد و سطرِ تاریخچهٔ
    # «شمارش ثبت شد» نمی‌گفت *چه* شمارش شده. با حذفِ آن پارامترِ مرده، این
    # صدا زدن باید واقعاً داده ببرد.
    log_event(line.count.company, user, 'inventory.count_record', line.count,
              new={'line': line.pk, 'qty': str(counted_qty)})
    return line


def apply_count(count, user, *, date=None, note=''):
    """تطبیق: برای هر اختلاف، تراکنش تعدیل (ADJUST_IN/ADJUST_OUT) ثبت می‌شود.

    فقط سطرهای دارای ``counted_qty`` وارد محاسبه می‌شوند؛ اختلاف =
    شمارش‌شده − مانده سیستم. بهای تعدیل = بهای میانگین فعلی (یا بهای خرید).
    """
    from .stock import apply_movement

    if count.status == StockCount.Status.APPROVED:
        raise ValidationError({'status': 'شمارش قبلاً اعمال شده است.'})
    date = date or timezone.localdate()
    rows = (count.lines.select_related('product')
            .filter(counted_qty__isnull=False))
    if not rows.exists():
        raise ValidationError(
            {'counted_qty': 'هیچ سطری شمارش نشده است؛ ابتدا مقدار شمارش را ثبت کنید.'})
    diffs = []
    with transaction.atomic():
        for line in rows:
            diff = (line.counted_qty or ZERO) - line.system_qty
            if diff == 0:
                continue
            balance = _balance_of(count.company, count.warehouse, line.product)
            unit_cost = (balance.avg_cost if balance and balance.avg_cost else ZERO)
            unit_cost = unit_cost or line.product.purchase_price or ZERO
            mv = apply_movement(
                count.company, user, warehouse=count.warehouse,
                product=line.product,
                movement_type=(StockMovement.Kind.ADJUST_IN if diff > 0
                               else StockMovement.Kind.ADJUST_OUT),
                qty=abs(diff), unit_cost=unit_cost, date=date, source=count,
                note=note or f'تعدیل شمارش #{count.pk}')
            diffs.append({'product': str(line.product), 'qty': str(diff),
                          'movement': mv.pk})
        count.status = StockCount.Status.APPROVED
        count.approved_by = user
        count.approved_at = timezone.now()
        count.save(update_fields=['status', 'approved_by', 'approved_at',
                                  'updated_at'])
    log_event(count.company, user, 'inventory.count_apply', count,
              new={'adjustments': len(diffs)})
    from .posting import post_count_voucher
    post_count_voucher(count, user, date=date)
    return diffs


def cancel_count(count, user, *, note=''):
    """بازگشایی شمارشی که هنوز تطبیق داده نشده (بدون اثر انباری)."""
    if count.status == StockCount.Status.APPROVED:
        raise ValidationError(
            {'status': 'شمارش اعمال شده است؛ برای اصلاح، سند تعدیل بزنید.'})
    count.status = StockCount.Status.CANCELLED
    count.save(update_fields=['status', 'updated_at'])
    log_event(count.company, user, 'inventory.count_cancel', count, new={'note': note})
    return count


# ---------------------------------------------------------------------------
# Snapshot موجودی (برای گزارش‌ها و بستن دوره)


# گزارش «ارزش ریالی موجودی» همان StockBalance است؛ Snapshot
# جداگانه‌ای در این فاز تعریف نشده تا مدل/مهاجرت بی‌مورد ساخته نشود.
