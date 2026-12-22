# -*- coding: utf-8 -*-
"""سرویس فروشِ انباردار — حلقهٔ اتصال «انبار ← حسابداری» در سمت فروش (M6).

فاکتور فروش، سند مالی و حوالهٔ خروجِ انبار در یک تراکنش اتمی ثبت می‌شوند تا
موجودی کالا و حساب مشتری هرگز از هم جدا نیفتند:

    بدهکار: حساب دریافتنی (AR، طرف حساب = مشتری) + مالیات و عوارض فروش
            + بهای تمام‌شدهٔ کالای فروش‌رفته (وقتی انبار تعیین شود)
    بستانکار: حساب فروش + مالیات خروجی + موجودی کالا (به بهای میانگین/FIFO)

اگر انباری تعیین نشود، مثل خرید، فقط سند مالی ساخته می‌شود؛ کالا از حساب خرید
شناسایی می‌شود و بهای تمام‌شده‌ای ثبت نمی‌گردد (کالا/خدمات غیرموجودی).

پرداخت (دریافت وجه) و ابطال هم از همین لایه انجام می‌شود: دریافت وجه، سند
دریافتِ خودکار می‌سازد و وضعیت فاکتور را partial/paid می‌کند؛ ابطال، حواله را
برمی‌گرداند (کالا به انبار) و سند را با سندِ برگشت معکوس می‌کند.
"""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from ledger.models import Payment, Voucher
from ledger.services.audit import log_event
from ledger.services.vouchers import create_voucher, finalize_voucher, reverse_voucher

from inventory.models import WarehouseDoc
from inventory.services.documents import create_doc, doc_movements

from .models import Invoice, InvoiceLine, ZERO
from ledger.services.company_settings import missing_accounts_error

from .services import _active_fy, _next_number, _settings, _validate_party

TWO_PLACES = Decimal('0.01')


# --------------------------------------------------------------------------- #
#  اعتبارسنجی
# --------------------------------------------------------------------------- #
def _dec(value, label):
    """مبلغ ورودی ← Decimal (پیام خطای فارسی)."""
    try:
        return Decimal(str(value if value not in (None, '') else 0))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError({'lines': f'{label} عدد معتبر نیست.'})


def _clean_lines(company, raw_lines, warehouse):
    """[کالا، شرح، مقدار، بهای واحد، تخفیف] → لیست دیکشنری تمیز.

    اگر انبار تعیین شده باشد کالا برای هر قلم الزامی است (حواله و بهای
    تمام‌شده از همان ساخته می‌شوند). کالای تکراری فقط هنگام ساخت حواله جمع
    می‌شود؛ قلم‌های فاکتور دست‌نخورده می‌مانند تا جمع‌ها دقیق بماند.
    """
    if not raw_lines:
        raise ValidationError({'lines': 'حداقل یک قلم کالا لازم است.'})
    cleaned = []
    for i, item in enumerate(raw_lines, 1):
        product = item.get('product')
        if product is not None:
            if product.company_id != company.id:
                raise ValidationError(
                    {'lines': f'کالای قلم {i} متعلق به شرکت دیگری است.'})
        desc = (item.get('description') or '').strip()
        if not desc and product is not None:
            desc = product.name
        if not desc:
            raise ValidationError({'lines': f'شرح قلم {i} خالی است.'})
        if warehouse is not None and product is None:
            raise ValidationError(
                {'lines': f'قلم {i}: در فروشِ انباردار انتخاب کالا الزامی است.'})
        qty = _dec(item.get('qty'), f'مقدار قلم {i}')
        price = _dec(item.get('unit_price'), f'بهای واحد قلم {i}')
        disc = _dec(item.get('discount', 0), f'تخفیف قلم {i}')
        if qty <= 0:
            raise ValidationError({'lines': f'مقدار قلم {i} باید مثبت باشد.'})
        if price < 0:
            raise ValidationError({'lines': f'بهای واحد قلم {i} منفی است.'})
        if disc < 0:
            raise ValidationError({'lines': f'تخفیف قلم {i} منفی است.'})
        if disc > qty * price:
            raise ValidationError(
                {'lines': f'تخفیف قلم {i} از مبلغ ردیف بیشتر است.'})
        cleaned.append({'product': product, 'description': desc, 'qty': qty,
                        'unit_price': price, 'discount': disc})
    return cleaned


def _doc_lines(cleaned):
    """قلم‌های فاکتور ← سطرهاي حواله (کالای تکراری جمع می‌شود)."""
    agg = {}
    order = []
    for row in cleaned:
        key = row['product'].pk
        item = agg.get(key)
        if item is None:
            item = {'product': row['product'], 'qty': ZERO,
                    'description': row['description']}
            agg[key] = item
            order.append(item)
        item['qty'] += row['qty']
    return order


def _resolved_costs(doc):
    """بهای واقعیِ خروج هر کالا از حواله (خوانده‌شدن از تراکنش‌های موجودی).

    ``apply_movement`` بهای میانگین موزون/FIFO را روی *تراکنش* انبار می‌نویسد،
    نه روی سطر سند؛ پس برای بهای تمام‌شدهٔ کالای فروش‌رفته باید همان
    تراکنش‌ها خوانده شوند (``delivery.lines`` در حوالهٔ خروج بهای ندارد).
    خروجی: ``{product_id: {'qty', 'unit_cost', 'cost'}}`` که در آن ``cost``
    از ``unit_cost`` گردشده ساخته می‌شود تا جمع فاکتور با سطر‌ها یکی باشد.
    """
    out = {}
    for mv in doc_movements(doc):
        qty = abs(mv.qty)
        item = out.setdefault(mv.product_id, {'qty': ZERO, 'cost': ZERO})
        item['qty'] += qty
        item['cost'] += qty * mv.unit_cost
    for item in out.values():
        item['unit_cost'] = ((item['cost'] / item['qty']).quantize(TWO_PLACES)
                             if item['qty'] else ZERO)
        item['cost'] = (item['unit_cost'] * item['qty']).quantize(TWO_PLACES)
    return out


def _open_fy(company, date):
    """سال مالی فعال و بازِ تاریخ (برای سند جدید)."""
    fy = _active_fy(company, date)
    if not fy.is_open:
        raise ValidationError({'date': f'سال مالی {fy.name} بسته است.'})
    return fy


def _accounts(company, customer, warehouse, has_vat):
    """(AR، فروش، مالیات خروجی، موجودی کالا، بهای تمام‌شده)

    حساب‌های کم‌بودن **یک‌جا** جمع می‌شوند نه یکی‌یکی: کاربر باید یک‌بار و کامل
    بفهمد کدام فیلدهای تنظیمات را باید پر کند، نه اینکه هر بار یک خطای تازه
    بگیرد و برگردد. برچسب‌ها هم از ``ACCOUNT_FIELDS`` می‌آیند تا نامِ حساب در
    پیامِ خطا با نامِ همان فیلد در صفحهٔ تنظیمات یکی باشد.
    """
    settings = _settings(company)
    ar = customer.default_account or settings.ar_account
    vat = settings.vat_output_account if has_vat else None
    goods = settings.inventory_account if warehouse else None
    cogs = settings.cogs_account if warehouse else None

    need = [('ar_account', ar), ('sales_account', settings.sales_account)]
    if has_vat:
        need.append(('vat_output_account', vat))
    if warehouse:
        need += [('inventory_account', goods), ('cogs_account', cogs)]
    missing = [name for name, acc in need if acc is None]
    if missing:
        raise missing_accounts_error(*missing)
    return ar, settings.sales_account, vat, goods, cogs


# --------------------------------------------------------------------------- #
#  صدور فاکتور فروش
# --------------------------------------------------------------------------- #
def issue_sale(company, user, *, customer, lines, warehouse=None, vat_rate=ZERO,
               date=None, fiscal_year=None, description='', note=''):
    """صدور فاکتور فروش: سند مالی + حوالهٔ خروجِ انبار (اتمی).

    خروجی: فاکتور با ``voucher` و ``delivery`` پرشده و ``cost_total`` ثبت‌شده.
    اگر موجودی کفاف ندهد، کل عملیات برگشت می‌خورد (فاکتوری بدون حواله نمی‌ماند).
    """
    _validate_party(company, customer)
    cleaned = _clean_lines(company, lines, warehouse)
    vat_rate = _dec(vat_rate, 'نرخ مالیات')
    if vat_rate < 0:
        raise ValidationError({'vat_rate': 'نرخ مالیات منفی است.'})
    date = date or timezone.localdate()
    ar, sales, vat_out, goods, cogs = _accounts(company, customer,
                                                warehouse is not None,
                                                vat_rate > 0)

    with transaction.atomic():
        fy = fiscal_year or _open_fy(company, date)
        subtotal = sum((r['qty'] * r['unit_price'] for r in cleaned), ZERO)
        discount_total = sum((r['discount'] for r in cleaned), ZERO)
        total = subtotal - discount_total
        vat_total = (total * vat_rate / 100).quantize(TWO_PLACES)

        inv = Invoice.objects.create(
            company=company, date=date, customer=customer, fiscal_year=fy,
            subtotal=subtotal, discount_total=discount_total, total=total,
            description=description, created_by=user, status=Invoice.Status.ISSUED,
            vat_rate=vat_rate, vat_total=vat_total, warehouse=warehouse,
            ar_account=ar, cogs_account=cogs, number=_next_number(Invoice, company))
        for row in cleaned:
            inv.lines.create(description=row['description'], qty=row['qty'],
                             unit_price=row['unit_price'], discount=row['discount'],
                             product=row['product'])

        # --- حوالهٔ خروج: انبار فقط کالا را کم می‌کند؛ سند مالی یک‌بار است
        delivery = None
        cost_total = ZERO
        if warehouse is not None:
            delivery = create_doc(
                company, user, kind=WarehouseDoc.Kind.ISSUE, warehouse=warehouse,
                date=date, lines=_doc_lines(cleaned), party=customer,
                ref=f'فروش#{inv.number}', note=note,
                status=WarehouseDoc.Status.APPROVED, post_voucher=False)
            costs = _resolved_costs(delivery)
            cost_total = sum((c['cost'] for c in costs.values()),
                             ZERO).quantize(TWO_PLACES)
            for pid, info in costs.items():
                InvoiceLine.objects.filter(invoice=inv, product_id=pid).update(
                    unit_cost=info['unit_cost'])

        vlines = [{'account': ar, 'party': customer, 'debit': total + vat_total,
                   'credit': ZERO}]
        if total > 0:
            vlines.append({'account': sales, 'debit': ZERO, 'credit': total})
        if vat_total > 0:
            vlines.append({'account': vat_out, 'debit': ZERO, 'credit': vat_total})
        if cost_total > 0:
            vlines += [{'account': cogs, 'debit': cost_total, 'credit': ZERO},
                       {'account': goods, 'debit': ZERO, 'credit': cost_total}]
        voucher = create_voucher(company, user, fiscal_year=fy, date=date,
                                 voucher_type=Voucher.Type.SALES,
                                 description=f'فاکتور فروش {customer.name}',
                                 lines=vlines)
        inv.voucher = finalize_voucher(voucher, user)  # شیءِ نهایی‌شده با شماره

        inv.delivery = delivery
        inv.cost_total = cost_total
        inv.save(update_fields=['delivery', 'cost_total', 'voucher', 'updated_at'])
        log_event(company, user, 'trading.sale_issue', inv, new={
            'number': inv.number, 'total': str(total), 'cost_total': str(cost_total),
            'voucher': voucher.pk, 'delivery': delivery.pk if delivery else None,
            'warehouse': warehouse.pk if warehouse else None})
    return inv


def delivery_of(invoice):
    """حوالهٔ خروجِ متصل به فاکتور (از روی FK، در غیر این‌صورت شمارهٔ فاکتور)."""
    if invoice is None:
        return None
    if invoice.delivery_id is not None:
        return invoice.delivery
    return WarehouseDoc.objects.filter(
        company_id=invoice.company_id, ref=f'فروش#{invoice.number}').order_by('pk').first()


# --------------------------------------------------------------------------- #
#  دریافت وجه
# --------------------------------------------------------------------------- #
def receive_payment(invoice, user, amount, *, method=Payment.Method.CASH, account=None,
                    date=None, description=''):
    """دریافت بخش یا کل فاکتور فروش + سند دریافت (partial/paid)."""
    from ledger.services.payments import create_payment

    if invoice.status not in (Invoice.Status.ISSUED, Invoice.Status.PARTIAL):
        raise ValidationError({'status': 'این فاکتور قابل دریافت وجه نیست.'})
    amount = _dec(amount, 'مبلغ دریافت')
    if amount <= 0:
        raise ValidationError({'amount': 'مبلغ دریافت باید مثبت باشد.'})
    if amount > invoice.balance:
        raise ValidationError({'amount': 'مبلغ دریافت از مانده فاکتور بیشتر است.'})

    counterpart = (invoice.ar_account or invoice.customer.default_account
                   or _settings(invoice.company).ar_account)
    if counterpart is None:
        # قبلاً اینجا ``None`` می‌رفت و ``resolve_counterpart`` با پیامیgeneric
        # برمی‌گشت؛ حالا می‌دانیم منبعِ کم‌بودن کجاست.
        raise missing_accounts_error('ar_account')
    payment = create_payment(
        invoice.company, user, direction=Payment.Direction.RECEIVE, amount=amount,
        cash_account=account, party=invoice.customer, counterpart_account=counterpart,
        method=method, date=date or invoice.date,
        description=description or f'دریافت فاکتور فروش {invoice.number}',
        voucher_type=Voucher.Type.RECEIPT)

    with transaction.atomic():
        Invoice.objects.filter(pk=invoice.pk).update(
            paid_amount=F('paid_amount') + amount)
        invoice.refresh_from_db()
        new_status = (Invoice.Status.PAID if invoice.balance <= 0
                      else Invoice.Status.PARTIAL)
        if new_status != invoice.status:
            invoice.status = new_status
            invoice.save(update_fields=['status', 'updated_at'])
        log_event(invoice.company, user, 'trading.sale_receive', invoice,
                  new={'amount': str(amount), 'payment': payment.pk,
                       'status': invoice.status})
    return payment


# --------------------------------------------------------------------------- #
#  ابطال
# --------------------------------------------------------------------------- #
def cancel_sale(invoice, user, *, date=None, note=''):
    """ابطال فروش: برگشت کالا به انبار + سندِ برگشتِ سند فروش (اتمی)."""
    if invoice.status == Invoice.Status.CANCELLED:
        raise ValidationError({'status': 'این فاکتور قبلاً لغو شده است.'})
    if invoice.paid_amount > 0:
        raise ValidationError(
            {'status': 'ابتدا دریافت‌های این فاکتور را تسویه/بازگردانید.'})

    with transaction.atomic():
        delivery = delivery_of(invoice)
        if delivery is not None and delivery.status != WarehouseDoc.Status.CANCELLED:
            from inventory.services.documents import cancel_doc
            cancel_doc(delivery, user, date=date, note=note)
        if invoice.voucher_id is not None and invoice.voucher.status == Voucher.Status.FINAL:
            reverse_voucher(invoice.voucher, user, date=date,
                            description=f'ابطال فاکتور فروش {invoice.number}')
        invoice.status = Invoice.Status.CANCELLED
        invoice.save(update_fields=['status', 'updated_at'])
        log_event(invoice.company, user, 'trading.sale_cancel', invoice,
                  new={'status': invoice.status, 'note': note})
    return invoice
