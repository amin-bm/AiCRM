# -*- coding: utf-8 -*-
"""سند حسابداریِ خودکار برای اسناد انبار (پلِ انبار ↔ حسابداری).

قواعد طلایی:
1. رسید انبار  → بدهکار: حساب موجودی کالا (۱۲۰۳) / بستانکار: حساب خرید (۲۱۰۱).
2. حواله انبار → بدهکار: بهای تمام‌شده (۵۱۰۱) / بستانکار: حساب موجودی کالا.
3. انتقال بین انبارها → بدون سند (فقط جابه‌جایی محل کالا، نه رویداد مالی).
4. ابطال سند انبار → سندِ برگشت (reverse) با همان تاریخِ ابطال.
5. قلم‌ها بر اساس «حساب» تجمیع می‌شوند؛ سند حسابداری حساب تکراری قبول نمی‌کند.
6. اگر ارزش کل صفر باشد (بهای واحد صفر) سند صادر نمی‌شود.
"""
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ledger.models import Account, Voucher, VoucherStatus

from ..models import StockCount, StockMovement, WarehouseDoc

ZERO = Decimal('0')
MONEY = Decimal('0.01')

CODE_INVENTORY = '1203'
CODE_COGS = '5101'
CODE_PAYABLE = '2101'

KIND_RECEIPT = 'receipt'
KIND_ISSUE = 'issue'


def _account(company, preferred, code, label):
    """حسابِ حسابدار: اول تنظیم/کالا، بعد حسابِ پیش‌فرضِ کدینگ شرکت."""
    if preferred is not None and preferred.company_id == company.id and preferred.is_postable:
        return preferred
    acc = Account.objects.filter(company=company, code=code, is_active=True).first()
    if acc is None:
        raise ValidationError({
            'account': f'حساب {label} (کد {code}) برای شرکت یافت نشد؛ '
                       f'حساب را در «تنظیمات حسابداری/انبار» مشخص کنید.'})
    return acc


def _money(value):
    return Decimal(str(value or ZERO)).quantize(MONEY)


def doc_movements(doc):
    """تراکنش‌های انباریِ متصل به این سند (GenericForeignKey، فیلتر شرکتی)."""
    from .documents import doc_movements as _q
    return list(_q(doc))


def count_movements(count):
    """تراکنش‌های اصلاحیِ یک شمارش موجودی (انبارگردانی)."""
    from .documents import count_movements as _q
    return list(_q(count))


def _link_movements(source, voucher, company):
    """تراکنش‌های یک سند انبار را به سند حسابداری‌اش گره می‌زند.

    چرا لازم است؟ «مغایرت‌گیری انبار با دفتر» (``finreports.stockrecon``) هر
    تراکنشی را که ``voucher`` نداشته باشد «بی‌سند» می‌شمارد؛ بدون این گره، سند
    صادرشده و نهایی هم در آن گزارش بی‌سند می‌ماند و ``unposted`` هرگز به صفر
    نمی‌رسید. فقط تراکنش‌های گره‌نخورده دست می‌خورند (``voucher__isnull``) و
    نوشتن روی تراکنش انبار فقط از دروازهٔ مجازش، ``link_voucher``، می‌گذرد.
    """
    ct = ContentType.objects.get_for_model(source)
    return (StockMovement.objects
            .filter(company=company, source_content_type=ct,
                    source_object_id=str(source.pk), voucher__isnull=True)
            .link_voucher(voucher))


def _accounts(doc, settings, product):
    kind = getattr(doc, 'kind', '')
    if kind == KIND_RECEIPT:
        debit = _account(doc.company, product.inventory_account or settings.inventory_account,
                         CODE_INVENTORY, 'موجودی کالا')
        credit = _account(doc.company, product.purchase_account or settings.purchase_account,
                          CODE_PAYABLE, 'خرید/پرداختنی')
    else:
        debit = _account(doc.company, product.cogs_account or settings.cogs_account,
                         CODE_COGS, 'بهای تمام‌شده کالای فروش‌رفته')
        credit = _account(doc.company, product.inventory_account or settings.inventory_account,
                          CODE_INVENTORY, 'موجودی کالا')
    return debit, credit


def post_doc_voucher(doc, user, *, date=None, ip=None):
    """سند حسابداریِ FINAL برای سند انبار می‌سازد و به انبار/تراکنش‌ها گره می‌زند."""
    from .stock import get_settings, _active_fy
    from ledger.services.vouchers import create_voucher, finalize_voucher

    settings = get_settings(doc.company)
    if not getattr(settings, 'auto_voucher', True):
        return None
    kind = getattr(doc, 'kind', '')
    if kind not in (KIND_RECEIPT, KIND_ISSUE) or doc.voucher_id:
        return None

    movements = doc_movements(doc)
    if not movements:
        return None
    debits, credits = {}, {}
    for mv in movements:
        amount = _money(mv.value)
        if amount <= 0:
            continue
        dr, cr = _accounts(doc, settings, mv.product)
        debits.setdefault(dr, ZERO)
        debits[dr] += amount
        credits.setdefault(cr, ZERO)
        credits[cr] += amount

    total = sum(debits.values(), ZERO)
    if total <= 0:
        return None
    overlap = set(debits) & set(credits)
    if overlap:
        raise ValidationError({
            'account': 'حساب بدهکار و بستانکارِ سند حسابداری یکی است؛ '
                       'تنظیمات حساب‌های کالا/انبار را اصلاح کنید.'})

    date = date or doc.date
    lines = ([{'account': a, 'debit': v, 'credit': ZERO} for a, v in debits.items()] +
             [{'account': a, 'credit': v, 'debit': ZERO,
               'party': doc.party if kind == KIND_RECEIPT else None}
              for a, v in credits.items()])

    with transaction.atomic():
        fy = _active_fy(doc.company, date)
        voucher = create_voucher(
            doc.company, user, fiscal_year=fy, date=date,
            voucher_type=Voucher.Type.GENERAL,
            description=f'{doc} — {doc.warehouse.name}' + (f' — {doc.ref}' if doc.ref else ''),
            lines=lines, ip=ip)
        voucher = finalize_voucher(voucher, user, ip=ip)
        doc.voucher = voucher
        doc.save(update_fields=['voucher'])
        _link_movements(doc, voucher, doc.company)
    return voucher


def reverse_doc_voucher(doc, user, *, date=None, ip=None):
    """سند برگشتِ سند حسابداریِ سند انبار (هنگام ابطال)."""
    from ledger.services.vouchers import reverse_voucher

    voucher = doc.voucher
    if voucher is None:
        return None
    if voucher.status != VoucherStatus.FINAL:
        return None
    new = reverse_voucher(voucher, user, date=date or voucher.date,
                          description=f'بازگشت سند {voucher.number} — ابطال {doc}', ip=ip)
    # تراکنش‌های برگشتی (که خودِ ابطال ساخته) هم به سندِ برگشت گره می‌خورند
    # تا در مغایرت‌گیری «بی‌سند» نمانند.
    _link_movements(doc, new, doc.company)
    doc.voucher = None
    doc.save(update_fields=['voucher'])
    return new


# ── انبارگردانی (شمارش موجودی) ──────────────────────────────────────

def _count_accounts(company, settings, product):
    """حساب‌های سند تعدیل موجودی: ``(موجودی کالا، بهای تمام‌شده)``.

    برای تعدیل، حساب اختصاصی نمی‌سازیم؛ اضافه/کسری انبار مستقیم روی «بهای
    تمام‌شدهٔ کالای فروش‌رفته» می‌نشیند تا ماندهٔ موجودی همیشه برابر جمع
    تراکنش‌ها بماند و مغایرت‌گیری انبار/دفتر نشکند.
    """
    inventory = _account(company, product.inventory_account
                         or settings.inventory_account,
                         CODE_INVENTORY, 'موجودی کالا')
    cogs = _account(company, product.cogs_account or settings.cogs_account,
                    CODE_COGS, 'بهای تمام‌شدهٔ کالای فروش‌رفته')
    return inventory, cogs


def post_count_voucher(count, user, *, date=None, ip=None):
    """سند FINAL تعدیل موجودی بابت انبارگردانی.

    اضافهٔ موجودی → بدهکار: موجودی کالا / بستانکار: بهای تمام‌شده
    کسری موجودی   → بدهکار: بهای تمام‌شده / بستانکار: موجودی کالا

    اگر خالص صفر باشد (جمع ریالی اضافه = جمع ریالی کسری) سندی صادر نمی‌شود،
    و با ``auto_voucher=False`` هم هیچ سدی ساخته نمی‌شود.
    """
    from .stock import get_settings, is_inbound, _active_fy
    from ledger.services.vouchers import create_voucher, finalize_voucher

    settings = get_settings(count.company)
    if not getattr(settings, 'auto_voucher', True):
        return None
    if count.voucher_id is not None:
        return None
    movements = count_movements(count)
    if not movements:
        return None

    balances = {}
    for mv in movements:
        amount = _money(mv.value)
        if amount <= 0:
            continue
        inventory, cogs = _count_accounts(count.company, settings, mv.product)
        sign = amount if is_inbound(mv.movement_type) else -amount
        balances[inventory] = balances.get(inventory, ZERO) + sign
        balances[cogs] = balances.get(cogs, ZERO) - sign

    lines = ([{'account': acc, 'debit': val, 'credit': ZERO}
              for acc, val in balances.items() if val > 0] +
             [{'account': acc, 'debit': ZERO, 'credit': -val}
              for acc, val in balances.items() if val < 0])
    if not lines:
        return None

    date = date or count.date or timezone.localdate()
    with transaction.atomic():
        fy = _active_fy(count.company, date)
        voucher = create_voucher(
            count.company, user, fiscal_year=fy, date=date,
            voucher_type=Voucher.Type.GENERAL,
            description=f'{count} — تعدیل موجودی',
            lines=lines, ip=ip)
        voucher = finalize_voucher(voucher, user, ip=ip)
        count.voucher = voucher
        count.save(update_fields=['voucher'])
        _link_movements(count, voucher, count.company)
    return voucher
