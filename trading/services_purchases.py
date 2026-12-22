# -*- coding: utf-8 -*-
"""سرویس خرید — حلقهٔ اتصال «انبار ← حسابداری» (M5).

هر خرید یک سند حسابداری finalize‌شده می‌سازد و در صورت تعیین انبار، رسید انبار
را هم اتمی ثبت می‌کند تا موجودی و حساب هرگز از هم جدا نیفتند:

    بدهکار: موجودی کالا (یا حساب خرید) + مالیات و عوارض خرید
    بستانکار: حساب پرداختنی (AP) — طرف حساب = تامین‌کننده

سپس پرداخت، تسویهٔpartial و ابطال هم از همین لایه انجام می‌شود.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F

from ledger.models import Party, Payment, Voucher
from ledger.services.audit import log_event
from ledger.services.vouchers import create_voucher, finalize_voucher, reverse_voucher

from inventory.models import WarehouseDoc
from inventory.services.documents import create_doc

from .models import PurchaseInvoice, PurchaseLine, ZERO
from ledger.services.company_settings import missing_accounts_error

from .services import (_active_fy, _next_number, _settings)


# --------------------------------------------------------------------------- #
#  اعتبارسنجی
# --------------------------------------------------------------------------- #
def _validate_supplier(company, supplier):
    if supplier is None or supplier.company_id != company.id:
        raise ValidationError({'supplier': 'تامین‌کننده متعلق به این شرکت نیست.'})


def _validate_lines(company, raw_lines, warehouse):
    """[{'product'?, 'description'?, 'qty', 'unit_price', 'discount'}] → لیست تمیز."""
    if not raw_lines:
        raise ValidationError({'lines': 'حداقل یک قلم لازم است.'})
    cleaned = []
    for i, item in enumerate(raw_lines, 1):
        product = item.get('product')
        if product is not None and product.company_id != company.id:
            raise ValidationError({'lines': f'کالای قلم {i} متعلق به شرکت دیگری است.'})
        desc = (item.get('description') or (product.name if product else '') or '').strip()
        if not desc:
            raise ValidationError({'lines': f'شرح قلم {i} خالی است.'})
        try:
            qty = Decimal(str(item.get('qty', 0)))
            price = Decimal(str(item.get('unit_price', 0)))
            disc = Decimal(str(item.get('discount', 0) or 0))
        except Exception:
            raise ValidationError({'lines': f'مقادیر قلم {i} عددی نیست.'})
        if qty <= 0:
            raise ValidationError({'lines': f'مقدار قلم {i} باید مثبت باشد.'})
        if price < 0 or disc < 0:
            raise ValidationError({'lines': f'قیمت/تخفیف قلم {i} نمی‌تواند منفی باشد.'})
        if disc > qty * price:
            raise ValidationError({'lines': f'تخفیف قلم {i} از مبلغ ردیف بیشتر است.'})
        if warehouse and product is None:
            raise ValidationError(
                {'lines': f'قلم {i} کالا ندارد؛ برای ثبت در انبار کالا الزامی است.'})
        cleaned.append({'product': product, 'description': desc[:200],
                        'qty': qty, 'unit_price': price, 'discount': disc})
    return cleaned


def _open_fy(company, date):
    """سال مالی فعال و بازِ تاریخ (برای سند جدید)."""
    from ledger.models import FiscalYear
    fy = _active_fy(company, date)
    if not fy.is_open:
        raise ValidationError({'date': f'سال مالی {fy.name} بسته است.'})
    return fy


def _accounts(company, supplier, warehouse, has_vat):
    """(AP، حساب کالا، مالیات ورودی) — فقط حساب‌هایی که *این* سند مصرف می‌کند.

    ``supplier.default_account`` اولویت دارد و بعد پیش‌فرضِ شرکت؛ گیتِ سراسریِ
    ``_settings`` قبلاً قبل از این خط رد می‌کرد و همین ترفند را کد مرده کرده بود.
    کم‌بودن‌ها یک‌جا جمع می‌شوند، نه یکی‌یکی.
    """
    settings = _settings(company)
    ap = supplier.default_account or settings.ap_account
    goods = settings.inventory_account if warehouse else settings.purchase_account
    vat = settings.vat_input_account if has_vat else None

    need = [('ap_account', ap),
            ('inventory_account' if warehouse else 'purchase_account', goods)]
    if has_vat:
        need.append(('vat_input_account', vat))
    missing = [name for name, acc in need if acc is None]
    if missing:
        raise missing_accounts_error(*missing)
    return ap, goods, vat


# --------------------------------------------------------------------------- #
#  ثبت خرید
# --------------------------------------------------------------------------- #
def register_purchase(company, user, *, supplier, date=None, lines, warehouse=None,
                      vat_rate=ZERO, fiscal_year=None, description='', note='',
                      post_receipt=True):
    """ثبت فاکتور خرید + سند حسابداری (+ رسید انبار در صورت تعیین انبار)."""
    _validate_supplier(company, supplier)
    if warehouse is not None and warehouse.company_id != company.id:
        raise ValidationError({'warehouse': 'انبار متعلق به این شرکت نیست.'})
    vat_rate = Decimal(str(vat_rate or 0))
    if vat_rate < 0:
        raise ValidationError({'vat_rate': 'نرخ مالیات نمی‌تواند منفی باشد.'})
    cleaned = _validate_lines(company, lines, warehouse)

    subtotal = sum((c['qty'] * c['unit_price'] for c in cleaned), ZERO)
    discount_total = sum((c['discount'] for c in cleaned), ZERO)
    total = subtotal - discount_total
    vat_total = (total * vat_rate / Decimal(100)).quantize(Decimal('0.01')) if vat_rate else ZERO
    ap_account, goods_account, vat_account = _accounts(
        company, supplier, warehouse, vat_total > 0)

    with transaction.atomic():
        fy = fiscal_year or _open_fy(company, date)
        number = _next_number(PurchaseInvoice, company)
        inv = PurchaseInvoice.objects.create(
            company=company, date=date or fy.start_date, supplier=supplier,
            warehouse=warehouse, subtotal=subtotal, discount_total=discount_total,
            total=total, vat_rate=vat_rate, vat_total=vat_total,
            ap_account=ap_account, fiscal_year=fy, number=number,
            status=PurchaseInvoice.Status.REGISTERED, description=description,
            created_by=user)
        PurchaseLine.objects.bulk_create([
            PurchaseLine(invoice=inv, product=c['product'], description=c['description'],
                         qty=c['qty'], unit_price=c['unit_price'], discount=c['discount'])
            for c in cleaned])

        voucher = create_voucher(
            company, user, fiscal_year=fy, date=inv.date,
            voucher_type=Voucher.Type.PURCHASE,
            description=f'فاکتور خرید {number} — {supplier.name}',
            lines=[{'account': goods_account, 'debit': total, 'credit': ZERO},
                   *([{'account': vat_account, 'debit': vat_total, 'credit': ZERO}]
                     if vat_total > 0 else []),
                   {'account': ap_account, 'debit': ZERO,
                    'credit': total + vat_total, 'party': supplier}])
        # شیءِ نهایی‌شده (با شماره) به فاکتور وصل شود، نه نسخهٔ پیش‌نویس
        inv.voucher = finalize_voucher(voucher, user)
        inv.save(update_fields=['voucher', 'updated_at'])
        log_event(company, user, 'trading.purchase_register', inv,
                  new={'number': number, 'voucher': voucher.pk,
                       'warehouse': warehouse.pk if warehouse else None})

        receipt = None
        if warehouse and post_receipt:
            receipt = create_doc(
                company, user, kind=WarehouseDoc.Kind.RECEIPT, warehouse=warehouse,
                date=inv.date,
                lines=[{'product': c['product'], 'qty': c['qty'],
                        'unit_cost': (c['qty'] * c['unit_price'] - c['discount']) / c['qty'],
                        'description': c['description']} for c in cleaned],
                party=supplier, ref=f'خرید#{number}', note=note or description,
                status=WarehouseDoc.Status.APPROVED, post_voucher=False)
            inv.receipt = receipt
            inv.save(update_fields=['receipt'])
    return inv


def receipt_of(invoice):
    """رسید انبارِ ساخته‌شده برای این فاکتور خرید (یا None)."""
    if invoice.receipt_id:
        return invoice.receipt
    if not invoice.number:
        return None
    return WarehouseDoc.objects.filter(
        company_id=invoice.company_id, kind=WarehouseDoc.Kind.RECEIPT,
        ref=f'خرید#{invoice.number}').first()


# --------------------------------------------------------------------------- #
#  پرداخت / تسویه
# --------------------------------------------------------------------------- #
def pay_purchase(invoice, user, amount, *, method=Payment.Method.CASH, account=None,
                 date=None, description=''):
    """پرداخت بخش یا کل فاکتور خرید + سند پرداخت."""
    from ledger.services.payments import create_payment

    if invoice.status not in (PurchaseInvoice.Status.REGISTERED,
                              PurchaseInvoice.Status.PARTIAL):
        raise ValidationError({'status': 'این فاکتور قابل پرداخت نیست.'})
    amount = Decimal(str(amount or 0))
    if amount <= 0:
        raise ValidationError({'amount': 'مبلغ پرداخت باید مثبت باشد.'})
    if amount > invoice.balance:
        raise ValidationError({'amount': 'مبلغ پرداخت از مانده فاکتور بیشتر است.'})

    counterpart = (invoice.ap_account or invoice.supplier.default_account
                   or _settings(invoice.company).ap_account)
    payment = create_payment(
        invoice.company, user, direction=Payment.Direction.PAY, amount=amount,
        cash_account=account, party=invoice.supplier, counterpart_account=counterpart,
        method=method, date=date or invoice.date,
        description=description or f'پرداخت فاکتور خرید {invoice.number}',
        voucher_type=Voucher.Type.PAYMENT)

    with transaction.atomic():
        PurchaseInvoice.objects.filter(pk=invoice.pk).update(
            paid_amount=F('paid_amount') + amount)
        invoice.refresh_from_db()
        new_status = (PurchaseInvoice.Status.PAID if invoice.balance <= 0
                      else PurchaseInvoice.Status.PARTIAL)
        if new_status != invoice.status:
            invoice.status = new_status
            invoice.save(update_fields=['status', 'updated_at'])
        log_event(invoice.company, user, 'trading.purchase_pay', invoice,
                  new={'amount': str(amount), 'payment': payment.pk,
                       'status': invoice.status})
    return payment


# --------------------------------------------------------------------------- #
#  ابطال
# --------------------------------------------------------------------------- #
def cancel_purchase(invoice, user, *, date=None, note=''):
    """ابطال خرید: برگشت رسید انبار + سند برگشتِ سند خرید (اتمی)."""
    if invoice.status == PurchaseInvoice.Status.CANCELLED:
        raise ValidationError({'status': 'این فاکتور قبلاً لغو شده است.'})
    if invoice.paid_amount > 0:
        raise ValidationError({'status': 'ابتدا پرداخت‌های این فاکتور را تسویه/بازگردانید.'})

    with transaction.atomic():
        receipt = receipt_of(invoice)
        if receipt is not None:
            from inventory.services.documents import cancel_doc
            cancel_doc(receipt, user, date=date, note=note)
        if invoice.voucher is not None and invoice.voucher.status == Voucher.Status.FINAL:
            reverse_voucher(invoice.voucher, user, date=date,
                            description=f'ابطال فاکتور خرید {invoice.number}')
        invoice.status = PurchaseInvoice.Status.CANCELLED
        invoice.save(update_fields=['status', 'updated_at'])
        log_event(invoice.company, user, 'trading.purchase_cancel', invoice,
                  new={'status': invoice.status, 'note': note})
    return invoice
