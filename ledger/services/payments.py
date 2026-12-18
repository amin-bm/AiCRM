# -*- coding: utf-8 -*-
"""خزانه‌داری: دریافت و پرداخت مستقل (فاز M3).

قواعد:
- هر دریافت/پرداخت یک سند نهایی (FINAL) می‌سازد: دریافت = صندوق/بانک بدهکار ↔
  حساب متقابل بستانکار؛ پرداخت = حساب متقابل بدهکار ↔ صندوق/بانک بستانکار.
- حساب متقابل از ``party.default_account`` (حساب شخص) گرفته می‌شود؛ اگر شخص
  داشت، ``party`` روی قلم سند می‌نشیند تا «حساب اشخاص» درست کار کند.
- ابطال = سند برعکس (Reverse) + وضعیت ``cancelled``؛ هیچ سندی ویرایش نمی‌شود.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from ledger.models import Account, FiscalYear, Payment, Voucher
from ledger.services.audit import log_event
from ledger.services.vouchers import (
    create_voucher, finalize_voucher, reverse_voucher)

ZERO = Decimal('0')
MONEY = Decimal('1')
# پیشوند کد حساب‌های نقد و بانک در کدینگ رایج ایران (۱۰۱ تنخواه، ۱۰۲ صندوق، ۱۰۳ بانک)
CASH_PREFIXES = ('101', '102', '103', '10')


def _active_fy(company, date):
    fy = FiscalYear.objects.filter(company=company, is_active=True).first()
    if fy is None:
        raise ValidationError({'date': 'سال مالی فعالی وجود ندارد.'})
    if not fy.contains(date):
        raise ValidationError({'date': f'تاریخ باید داخل سال مالی «{fy.name}» باشد.'})
    if not fy.is_open:
        raise ValidationError({'date': f'دورهٔ مالی «{fy.name}» بسته است.'})
    return fy


def next_number():
    """شمارهٔ بعدی سند خزانه (یکتا در کل سیستم؛ ستون number یکتاست)."""
    return (Payment.objects.aggregate(m=Max('number'))['m'] or 0) + 1


def cash_accounts(company):
    """حساب‌های نقد و بانکِ قابل ثبت برای خزانه.

    توجه: ``code__startswith`` در دوجنگو تاپل/لیست نمی‌پذیرد و بی‌صدا صفر
    ردیف برمی‌گرداند؛ برای «شروع با یکی از این پیشوند‌ها» باید OR واقعی
    ساخت (با یک تاپل، خزانه همیشه «حساب یافت نشد» می‌داد).
    """
    prefix_q = Q()
    for pref in CASH_PREFIXES:
        prefix_q |= Q(code__startswith=pref)
    return Account.objects.filter(
        company=company, is_active=True, is_postable=True,
        type=Account.Type.ASSET
    ).filter(prefix_q).order_by('code')


def resolve_cash_account(company, method, account=None):
    if account is not None:
        if account.company_id != company.id or not account.is_active:
            raise ValidationError({'cash_account': 'حساب نقد/بانک نامعتبر است.'})
        return account
    pref = '102' if method == Payment.Method.CASH else '103'
    qs = cash_accounts(company)
    acc = qs.filter(code__startswith=pref).first() or qs.first()
    if acc is None:
        raise ValidationError(
            {'cash_account': 'حساب صندوق/بانک یافت نشد؛ در کدینگ حساب بسازید.'})
    return acc


def resolve_counterpart(company, party, account=None):
    if party is not None and party.company_id != company.id:
        raise ValidationError({'party': 'شخص متعلق به شرکت دیگری است.'})
    if account is not None and account.company_id != company.id:
        raise ValidationError({'counterpart_account': 'حساب متعلق به شرکت دیگری است.'})
    acc = account or (party.default_account if party else None)
    if acc is None:
        raise ValidationError(
            {'counterpart_account': 'حساب متقابل را انتخاب کنید یا برای شخص حساب پیش‌فرض بگذارید.'})
    return acc


def create_payment(company, user, *, direction, amount, cash_account=None,
                   party=None, counterpart_account=None, method=Payment.Method.CASH,
                   date=None, description='', voucher_type=None):
    """ثبت دریافت/پرداخت + سند نهایی (اتمی)."""
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError({'amount': 'مبلغ باید مثبت باشد.'})
    if direction not in {Payment.Direction.RECEIVE, Payment.Direction.PAY}:
        raise ValidationError({'direction': 'جهت نامعتبر است.'})
    date = date or timezone.localdate()
    cash = resolve_cash_account(company, method, cash_account)
    counter = resolve_counterpart(company, party, counterpart_account)
    vtype = voucher_type or (Voucher.Type.RECEIPT if direction == Payment.Direction.RECEIVE
                             else Voucher.Type.PAYMENT)
    label = 'دریافت از' if direction == Payment.Direction.RECEIVE else 'پرداخت به'
    who = party.name if party else counter.name
    lines = ([{'account': cash, 'debit': amount, 'credit': ZERO},
              {'account': counter, 'debit': ZERO, 'credit': amount, 'party': party}]
             if direction == Payment.Direction.RECEIVE else
             [{'account': counter, 'debit': amount, 'credit': ZERO, 'party': party},
              {'account': cash, 'debit': ZERO, 'credit': amount}])

    with transaction.atomic():
        fy = _active_fy(company, date)
        payment = Payment.objects.create(
            company=company, direction=direction, date=date, party=party,
            cash_account=cash, counterpart_account=counter, method=method,
            amount=amount, description=description or f'{label} {who}',
            status=Payment.Status.DRAFT, created_by=user)
        voucher = create_voucher(
            company, user, fiscal_year=fy, date=date, voucher_type=vtype,
            description=f'{label} {who} — {amount:,} ریال', lines=lines)
        voucher = finalize_voucher(voucher, user)  # شیءِ نهایی‌شده با شماره
        payment.number = next_number()
        payment.voucher = voucher
        payment.status = Payment.Status.FINALIZED
        payment.save(update_fields=['number', 'voucher', 'status', 'updated_at'])
        log_event(company, user, 'ledger.payment_create', payment,
                  new={'direction': direction, 'amount': str(amount)})
        return payment


def cancel_payment(payment, user, *, date=None):
    """ابطال = سند برعکس (اثر خالص صفر) + وضعیت ابطال‌شده."""
    if payment.status != Payment.Status.FINALIZED:
        raise ValidationError({'status': 'فقط سند نهایی قابل ابطال است.'})
    with transaction.atomic():
        reverse_voucher(payment.voucher, user, date=date,
                        description=f'ابطال {payment.get_direction_display()} {payment.number}')
        payment.status = Payment.Status.CANCELLED
        payment.save(update_fields=['status', 'updated_at'])
        log_event(payment.company, user, 'ledger.payment_cancel', payment)
        return payment


def create_receipt(company, user, **kw):
    return create_payment(company, user, direction=Payment.Direction.RECEIVE, **kw)


def create_disbursement(company, user, **kw):
    return create_payment(company, user, direction=Payment.Direction.PAY, **kw)
