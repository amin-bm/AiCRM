# -*- coding: utf-8 -*-
"""لایهٔ سرویس اسناد تجاری — تمام عملیات مالی اینجا و در تراکنش اتمیک.

گردش فاکتور فروش (طبق معماری §۶):
  قطعی فاکتور → سند: بدهکار مشتری (AR) / بستانکار فروش + مالیات خروجی
 وصول وجه    → سند دریافت: بدهکار صندوق/بانک / بستانکار مشتری (AR)
  ابطال       → Reverse سند قطعی‌شده (اثر خالص صفر) + وضعیت cancelled
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Max

from ledger.models import FiscalYear, Party, Voucher, Account
from ledger.services.audit import log_event
from ledger.services.company_settings import (get_setting, missing_accounts_error,
                                              missing_row_error)
from ledger.services.vouchers import create_voucher, finalize_voucher, reverse_voucher

from .models import Invoice, Quote, ZERO

ISSUABLE = {Invoice.Status.DRAFT}


def _validate_lines(company, raw_lines):
    """اعتبارسنجی قلم‌ها و برگرداندن [(description, qty, price, discount), ...]"""
    if not raw_lines:
        raise ValidationError({'lines': 'حداقل یک قلم لازم است.'})
    cleaned = []
    for i, item in enumerate(raw_lines, 1):
        desc = (item.get('description') or '').strip()
        if not desc:
            raise ValidationError({'lines': f'شرح قلم {i} خالی است.'})
        qty = Decimal(str(item.get('qty', 0)))
        price = Decimal(str(item.get('unit_price', 0)))
        disc = Decimal(str(item.get('discount', 0) or 0))
        if qty <= 0:
            raise ValidationError({'lines': f'مقدار قلم {i} باید مثبت باشد.'})
        if price < 0 or disc < 0:
            raise ValidationError({'lines': f'قیمت/تخفیف قلم {i} نمی‌تواند منفی باشد.'})
        if disc > qty * price:
            raise ValidationError({'lines': f'تخفیف قلم {i} از مبلغ ردیف بیشتر است.'})
        cleaned.append((desc, qty, price, disc))
    return cleaned


def _validate_party(company, customer):
    if customer.company_id != company.id:
        raise ValidationError({'customer': 'مشتری متعلق به شرکت دیگری است.'})


def _next_number(model, company):
    """شمارهٔ بعدی به‌ازای هر شرکت (با قفل سطری روی سطر شرکت برای همزمانی)."""
    from companies.models import Company
    with transaction.atomic():
        Company.objects.select_for_update().get(pk=company.pk)
        last = model.objects.filter(company=company).aggregate(m=Max('number'))['m'] or 0
        return last + 1


def _active_fy(company, date):
    fy = FiscalYear.objects.filter(company=company, is_active=True).first()
    if fy is None:
        raise ValidationError({'fiscal_year': 'سال مالی فعالی برای این شرکت وجود ندارد.'})
    if not fy.contains(date):
        raise ValidationError({'date': f'تاریخ باید داخل سال مالی «{fy.name}» باشد.'})
    return fy


def _settings(company):
    """ردیفِ تنظیماتِ حسابداری شرکت — همیشه *تازه* از دیتابیس.

    دو تصمیمِ عمدی اینجاست و هر دو باگِ واقعی بودند:

    - ``get_setting`` مستقیم می‌پرسد، نه ``getattr(company, 'ledger_setting')``.
      رابطهٔ یک‌به‌یکِ معکوس روی *نمونه* کش می‌شود و ``save_setting`` آن کش را
      پاک نمی‌کند؛ نمونهٔ قدیمیِ ``company`` بعد از تنظیم‌شدنِ حساب‌ها ردیفِ
      کهنه را می‌دید و سند با حسابِ *قدیمی* نوشته می‌شد.
    - این‌جا هیچ حسابِ خاصی را الزامی نمی‌کند. قبلاً «کامل بودنِ تنظیمات» یعنی
      ``ar`` + ``sales`` برای **همهٔ** عملیات — حتی خرید که به هیچ‌کدام نیازی
      ندارد. شرکتی که فقط حساب‌های سمت خرید را تنظیم کرده بود، با همان پیام
      «تنظیمات حسابداری شرکت کامل نیست» از ثبت خرید هم محروم می‌شد، و ترفند
      ``supplier.default_account`` در ``_accounts`` هرگز اجرا نمی‌شد (کد مرده:
      گِیت قبل از آن رد می‌شود). همچنین پیام به ``init_company_ledger`` ارجاع
      می‌داد — دستور ترمینالی که کاربر عادی به آن دسترسی ندارد.

      الزام هر حساب حالا در ``_accounts`` همان مسیر و فقط برای حساب‌هایی است
      که واقعاً در سندش مصرف می‌شوند.
    """
    setting = get_setting(company)
    if setting is None:
        raise missing_row_error()
    return setting


# ---------------------------------------------------------------- پیش‌فاکتور
def create_quote(company, user, *, customer, date, lines, expiry_date=None,
                 description=''):
    _validate_party(company, customer)
    cleaned = _validate_lines(company, lines)
    with transaction.atomic():
        doc = DocumentFactory.prepare(Quote, company=company, date=date,
                                      customer=customer, cleaned=cleaned,
                                      description=description)
        doc.expiry_date = expiry_date
        doc.created_by = user
        doc.number = _next_number(Quote, company)
        doc.save()
        _write_lines(Quote, doc, cleaned)
        log_event(company, user, 'trading.quote_create', doc,
                  new={'number': doc.number, 'total': str(doc.total)})
        return doc


def cancel_quote(quote, user):
    if quote.status != Quote.Status.DRAFT:
        raise ValidationError({'status': 'فقط پیش‌فاکتور پیش‌نویس قابل لغو است.'})
    with transaction.atomic():
        quote.status = Quote.Status.CANCELLED
        quote.save(update_fields=['status', 'updated_at'])
        log_event(quote.company, user, 'trading.quote_cancel', quote)


# ------------------------------------------------------------------ فاکتور
def issue_invoice(company, user, *, customer, date, lines, vat_rate=ZERO,
                   fiscal_year=None, description=''):
    """ایجاد فاکتور + سند حسابداری نهایی (اتمی): AR بدهکار / فروش+مالیات بستانکار."""
    _validate_party(company, customer)
    cleaned = _validate_lines(company, lines)
    settings = _settings(company)
    vat_rate = Decimal(str(vat_rate or 0))
    if vat_rate < 0:
        raise ValidationError({'vat_rate': 'نرخ مالیات نمی‌تواند منفی باشد.'})
    ar_account = customer.default_account or settings.ar_account

    with transaction.atomic():
        fy = fiscal_year or _active_fy(company, date)
        inv = DocumentFactory.prepare(Invoice, company=company, date=date,
                                      customer=customer, cleaned=cleaned,
                                      description=description)
        inv.fiscal_year = fy
        inv.vat_rate = vat_rate
        inv.ar_account = ar_account
        inv.created_by = user
        inv.status = Invoice.Status.DRAFT
        inv.vat_total = (inv.total * vat_rate / Decimal(100)).quantize(Decimal('0.01'))
        # حساب‌های لازمِ *این* سند، قبل از اولین نوشتن — همه با هم جمع می‌شوند.
        need = [('ar_account', ar_account), ('sales_account', settings.sales_account)]
        if inv.vat_total > 0:
            need.append(('vat_output_account', settings.vat_output_account))
        missing = [name for name, acc in need if acc is None]
        if missing:
            raise missing_accounts_error(*missing)
        inv.save()
        _write_lines(Invoice, inv, cleaned)

        voucher = create_voucher(
            company, user, fiscal_year=fy, date=date,
            voucher_type=Voucher.Type.SALES,
            description=f'فاکتور فروش {inv.customer.name}',
            lines=[
                {'account': ar_account, 'party': customer,
                 'debit': inv.total + inv.vat_total, 'credit': ZERO},
                {'account': settings.sales_account,
                 'debit': ZERO, 'credit': inv.total},
                *([{'account': settings.vat_output_account, 'debit': ZERO,
                    'credit': inv.vat_total}] if inv.vat_total > 0 else []),
            ])
        inv.voucher = finalize_voucher(voucher, user)  # شیءِ نهایی‌شده با شماره
        inv.number = _next_number(Invoice, company)
        inv.status = Invoice.Status.ISSUED
        inv.save(update_fields=['voucher', 'number', 'status', 'updated_at'])
        log_event(company, user, 'trading.invoice_issue', inv,
                  new={'number': inv.number, 'voucher': voucher.pk})
        return inv


def convert_quote(quote, user, *, vat_rate=ZERO, fiscal_year=None):
    """تبدیل پیش‌فاکتور → فاکتور صادرشده (اتمی و یک‌بارمصرف)."""
    if quote.status != Quote.Status.DRAFT:
        raise ValidationError({'status': 'پیش‌فاکتور قابل تبدیل نیست.'})
    with transaction.atomic():
        inv = issue_invoice(
            quote.company, user, customer=quote.customer,
            date=quote.date, description=quote.description,
            vat_rate=vat_rate, fiscal_year=fiscal_year,
            lines=[{'description': l.description, 'qty': l.qty,
                    'unit_price': l.unit_price, 'discount': l.discount}
                   for l in quote.lines.all()])
        inv.quote = quote
        inv.save(update_fields=['quote', 'updated_at'])
        quote.status = Quote.Status.CONVERTED
        quote.save(update_fields=['status', 'updated_at'])
        log_event(quote.company, user, 'trading.quote_convert', quote,
                  new={'invoice': inv.pk})
        return inv


def record_payment(invoice, user, amount, *, account, date=None, description=''):
    """دریافت وجه از مشتری: سند دریافت + به‌روزرسانی اتمیک paid_amount."""
    if invoice.status not in {Invoice.Status.ISSUED, Invoice.Status.PARTIAL}:
        raise ValidationError({'status': 'این فاکتور قابل دریافت وجه نیست.'})
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError({'amount': 'مبلغ باید مثبت باشد.'})
    if account.company_id != invoice.company_id:
        raise ValidationError({'account': 'حساب متعلق به شرکت دیگری است.'})

    with transaction.atomic():
        locked = Invoice.objects.select_for_update().get(pk=invoice.pk)
        if amount > locked.balance:
            raise ValidationError({'amount': 'مبلغ از مانده فاکتور بیشتر است.'})
        create_and_finalize(
            locked.company, user, locked.fiscal_year, date or locked.date,
            f'دریافت از {locked.customer.name} — فاکتور {locked.number}',
            [{'account': account, 'debit': amount, 'credit': ZERO},
             {'account': locked.ar_account, 'party': locked.customer,
              'debit': ZERO, 'credit': amount}])
        Invoice.objects.filter(pk=locked.pk).update(
            paid_amount=F('paid_amount') + amount,
            status=Invoice.Status.PAID if amount == locked.balance
            else Invoice.Status.PARTIAL)
        invoice.refresh_from_db()
        log_event(invoice.company, user, 'trading.payment', invoice,
                  new={'amount': str(amount)})
        return invoice


def cancel_invoice(invoice, user, *, date=None):
    """ابطال فاکتور صادرشده = Reverse سند (اثر خالص صفر) + وضعیت cancelled."""
    if invoice.status not in {Invoice.Status.ISSUED, Invoice.Status.PARTIAL,
                              Invoice.Status.PAID}:
        raise ValidationError({'status': 'این فاکتور قابل ابطال نیست.'})
    with transaction.atomic():
        reverse_voucher(invoice.voucher, user, date=date,
                        description=f'ابطال فاکتور {invoice.number}')
        invoice.status = Invoice.Status.CANCELLED
        invoice.save(update_fields=['status', 'updated_at'])
        log_event(invoice.company, user, 'trading.invoice_cancel', invoice)


# ------------------------------------------------------------------- helpers
class DocumentFactory:
    @staticmethod
    def prepare(model, *, company, date, customer, cleaned, description):
        subtotal, discount, total = model(company=company).compute_totals(
            [(q, p, d) for _, q, p, d in cleaned])
        doc = model(company=company, date=date, customer=customer,
                    subtotal=subtotal, discount_total=discount, total=total,
                    description=description)
        return doc


def _write_lines(model, doc, cleaned):
    line_model = doc.lines.model
    # bulk_create ستون FK را پر نمی‌کند؛ برای سادگی از related manager استفاده می‌کنیم
    fk_name = 'quote' if model is Quote else 'invoice'
    doc.lines.bulk_create([
        line_model(description=d, qty=q, unit_price=p, discount=dis,
                   **{fk_name: doc})
        for d, q, p, dis in cleaned])


def create_and_finalize(company, user, fy, date, description, lines):
    """ساخت سند پیش‌نویس + قطعی در یک تراکنش (برای اسناد تجاری کوچک)."""
    v = create_voucher(company, user, fiscal_year=fy, date=date,
                       voucher_type=Voucher.Type.RECEIPT,
                       description=description, lines=lines)
    return finalize_voucher(v, user)
