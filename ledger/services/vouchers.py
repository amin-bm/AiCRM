# -*- coding: utf-8 -*-
"""سرویس اسناد حسابداری: اعتبارسنجی دقیق + تراکنش‌های اتمیک.

قوانین طلایی این ماژول:
1. سند فقط با حداقل ۲ قلم و توازن کامل (جمع بدهکار = جمع بستانکار) نهایی می‌شود.
2. فقط سندِ «پیش‌نویس» قابل ویرایش/حذف است؛ سند نهایی هرگز تغییر نمی‌کند
   (برای اصلاح، سند برگشت یا سند اصلاحی صادر می‌شود).
3. شمارهٔ سند فقط هنگام نهایی‌شدن صادر می‌شود و با قفل سطر روی سال مالی،
   از تکرار/شکاف هم‌زمان جلوگیری می‌شود (UniqueCondition در دیتابیس هم آخرین خط دفاع است).
4. هر عملیات = یک تراکنش دیتابیس + یک رکورد AuditLog.
"""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from ..models import (
    Account,
    FiscalYear,
    Party,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)
from .audit import log_event

MAX_LINE_COUNT = 50


def _clean_amount(value, field_name='مبلغ'):
    """تبدیل به Decimal با حداکثر ۲ رقم اعشار؛ مثبت و معتبر."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError({field_name: 'مبلغ نامعتبر است.'})
    if amount != amount.quantize(Decimal('0.01')):
        raise ValidationError({field_name: 'مبلغ باید حداکثر ۲ رقم اعشار داشته باشد.'})
    if amount < 0:
        raise ValidationError({field_name: 'مبلغ نمی‌تواند منفی باشد.'})
    return amount


def _resolve_account(company, account):
    """حساب باید از همان شرکت و فعال و غیرگروه (postable) باشد."""
    if account is None:
        raise ValidationError({'account': 'حساب سند نمی‌تواند خالی باشد.'})
    if account.company_id != company.id:
        raise ValidationError({'account': 'حساب متعلق به شرکت دیگری است.'})
    if not account.is_active:
        raise ValidationError({'account': f'حساب «{account.name}» غیرفعال است.'})
    if not account.is_postable:
        raise ValidationError({'account': f'حساب «{account.name}» حساب گروه است و قابل ثبت نیست.'})
    return account


def _resolve_party(line_data, company):
    """شخص (اختیاری) باید از همان شرکت باشد."""
    party = line_data.get('party')
    if party is None:
        return None
    if party.company_id != company.id:
        raise ValidationError({'party': 'شخص متعلق به شرکت دیگری است.'})
    return party


def validate_lines(company, fiscal_year, lines):
    """اعتبارسنجی کامل لیست قلم‌ها قبل از ساخت سند.

    ورودی: list[dict] با کلیدهای account/party/cost_center/debit/credit/description.
    خروجی: list[dict] پاک‌سازی‌شده با Decimalها.
    """
    if not lines or len(lines) < 2:
        raise ValidationError('سند باید حداقل ۲ قلم داشته باشد (یکی بدهکار و یکی بستانکار).')
    if len(lines) > MAX_LINE_COUNT:
        raise ValidationError(f'حداکثر {MAX_LINE_COUNT} قلم برای هر سند مجاز است.')

    cleaned = []
    total_debit = Decimal('0')
    total_credit = Decimal('0')
    seen_accounts = set()

    for index, line in enumerate(lines, start=1):
        account = _resolve_account(company, line.get('account'))
        if account.id in seen_accounts:
            raise ValidationError(f'قلم {index}: حساب «{account.name}» تکراری است؛ برای تکرار همان حساب، مبالغ را جمع کنید.')
        seen_accounts.add(account.id)

        debit = _clean_amount(line.get('debit', 0), f'قلم {index} — بدهکار')
        credit = _clean_amount(line.get('credit', 0), f'قلم {index} — بستانکار')
        if (debit == 0) == (credit == 0):
            raise ValidationError(f'قلم {index}: دقیقاً یکی از بدهکار/بستانکار باید مثبت باشد.')

        cost_center = line.get('cost_center')
        if cost_center is not None and cost_center.company_id != company.id:
            raise ValidationError(f'قلم {index}: مرکز هزینه متعلق به شرکت دیگری است.')

        cleaned.append({
            'account': account,
            'party': _resolve_party(line, company),
            'cost_center': cost_center,
            'debit': debit,
            'credit': credit,
            'description': (line.get('description') or '').strip(),
        })
        total_debit += debit
        total_credit += credit

    if total_debit == 0 or total_debit != total_credit:
        raise ValidationError(
            f'سند متوازن نیست: جمع بدهکار {total_debit} ≠ جمع بستانکار {total_credit}.'
        )
    return cleaned


def create_voucher(company, user, *, fiscal_year, date, voucher_type=VoucherType.GENERAL,
                   description='', lines, ip=None):
    """ایجاد سندِ «پیش‌نویس» با اعتبارسنجی کامل. تراکنش اتمیک + AuditLog."""
    with transaction.atomic():
        fy = FiscalYear.objects.select_for_update().get(pk=fiscal_year.pk if hasattr(fiscal_year, 'pk') else fiscal_year)
        if fy.company_id != company.id:
            raise ValidationError({'fiscal_year': 'سال مالی متعلق به شرکت دیگری است.'})
        if not fy.contains(date):
            raise ValidationError({'date': f'تاریخ سند باید داخل سال مالی «{fy.name}» باشد.'})
        if not fy.is_open:
            raise ValidationError({'fiscal_year': f'دورهٔ مالی «{fy.name}» قابل ثبت سند نیست (بسته یا غیرفعال است).'})

        cleaned = validate_lines(company, fy, lines)
        voucher = Voucher.objects.create(
            company=company,
            fiscal_year=fy,
            date=date,
            voucher_type=voucher_type,
            status=VoucherStatus.DRAFT,
            description=description,
            created_by=user if getattr(user, 'is_authenticated', False) else None,
        )
        _write_lines(voucher, cleaned)
        log_event(company, user, 'voucher.create', voucher, ip=ip,
                  new={'number': None, 'date': str(date), 'type': voucher_type,
                       'total': str(voucher.total_debit), 'lines': len(cleaned)})
    return voucher


def update_voucher(voucher, user, *, date=None, description=None, lines=None, ip=None):
    """ویرایش سندِ «پیش‌نویس». اگر lines داده شود، قلم‌ها جایگزین می‌شوند."""
    with transaction.atomic():
        locked = Voucher.objects.select_for_update().get(pk=voucher.pk)
        if locked.status != VoucherStatus.DRAFT:
            raise ValidationError('فقط سند پیش‌نویس قابل ویرایش است؛ سند نهایی تغییر نمی‌کند.')
        fy = locked.fiscal_year
        if not fy.is_open:
            raise ValidationError('دورهٔ مالی این سند باز نیست.')

        old = {'date': str(locked.date), 'description': locked.description,
               'total': str(locked.total_debit), 'lines': locked.lines.count()}

        if date is not None:
            if not fy.contains(date):
                raise ValidationError({'date': f'تاریخ سند باید داخل سال مالی «{fy.name}» باشد.'})
            locked.date = date
        if description is not None:
            locked.description = description
        if lines is not None:
            cleaned = validate_lines(locked.company, fy, lines)
            locked.lines.all().delete()
            _write_lines(locked, cleaned)
        locked.save()

        log_event(locked.company, user, 'voucher.update', locked, ip=ip,
                  old=old, new={'date': str(locked.date), 'description': locked.description,
                                'total': str(locked.total_debit), 'lines': locked.lines.count()})
    return locked


def delete_voucher(voucher, user, ip=None):
    """حذف سندِ «پیش‌نویس» (قلم‌ها اول صریحاً حذف می‌شوند؛ FK قلم PROTECT است).
    سند نهایی هرگز حذف نمی‌شود."""
    with transaction.atomic():
        locked = Voucher.objects.select_for_update().get(pk=voucher.pk)
        if locked.status != VoucherStatus.DRAFT:
            raise ValidationError('فقط سند پیش‌نویس قابل حذف است.')
        snapshot = {'number': locked.number, 'date': str(locked.date),
                    'type': locked.voucher_type, 'total': str(locked.total_debit)}
        company = locked.company
        locked.lines.all().delete()
        locked.delete()
        log_event(company, user, 'voucher.delete', None, ip=ip, old=snapshot)


def finalize_voucher(voucher, user, ip=None):
    """نهایی‌کردن سند: کنترل‌های نهایی + صدور شماره + AuditLog. اتمیک.

    ترتیب قفل‌ها همیشه «سند ← سال مالی» است تا deadlock هم‌زمانی رخ ندهد.
    """
    with transaction.atomic():
        locked = Voucher.objects.select_for_update().get(pk=voucher.pk)
        if locked.status == VoucherStatus.FINAL:
            raise ValidationError('سند قبلاً نهایی شده است.')
        fy = FiscalYear.objects.select_for_update().get(pk=locked.fiscal_year_id)
        if fy.is_closed:
            raise ValidationError(f'دورهٔ مالی «{fy.name}» بسته شده است؛ برای اصلاح، سند برگشت صادر کنید.')

        lines = list(locked.lines.select_related('account'))
        if len(lines) < 2:
            raise ValidationError('سند بدون قلم یا با قلم کم قابل نهایی‌شدن نیست.')
        total_debit = sum((line.debit for line in lines), Decimal('0'))
        total_credit = sum((line.credit for line in lines), Decimal('0'))
        if total_debit == 0 or total_debit != total_credit:
            raise ValidationError('سند متوازن نیست و قابل نهایی‌شدن نیست.')

        last_number = (
            Voucher.objects
            .filter(company_id=locked.company_id, fiscal_year_id=fy.pk)
            .exclude(number=None)
            .aggregate(last=Max('number'))['last'] or 0
        )
        locked.number = last_number + 1
        locked.total_debit = total_debit
        locked.total_credit = total_credit
        locked.status = VoucherStatus.FINAL
        locked.finalized_at = timezone.now()
        locked.finalized_by = user if getattr(user, 'is_authenticated', False) else None
        locked.save()

        log_event(locked.company, user, 'voucher.finalize', locked, ip=ip,
                  new={'number': locked.number, 'total': str(total_debit)})
    return locked


def reverse_voucher(voucher, user, *, date=None, description=None, ip=None):
    """برگشت‌زدن سند نهایی با سندِ «برگشت» (آینهٔ بدهکار/بستانکار).

    سند اصلی دست‌نخورده می‌ماند (اصول حساب دوطرفه). سند برگشت همیشه FINAL
    است و شمارهٔ سال مالی «تاریخ سند برگشت» را یدک می‌کشد.
    """
    with transaction.atomic():
        original = Voucher.objects.select_for_update().get(pk=voucher.pk)
        if original.status != VoucherStatus.FINAL:
            raise ValidationError('فقط سند نهایی قابل برگشت‌زدن است.')
        if original.reversals.exists():
            raise ValidationError('این سند قبلاً برگشت خورده است.')

        target_date = date or timezone.localdate()
        target_fy = (
            FiscalYear.objects
            .select_for_update()
            .filter(company_id=original.company_id, is_active=True)
            .first()
        )
        if target_fy is None:
            raise ValidationError('سال مالی فعال برای شرکت وجود ندارد.')
        if not target_fy.contains(target_date):
            raise ValidationError({'date': 'تاریخ سند برگشت باید داخل سال مالی فعال باشد.'})
        if target_fy.is_closed:
            raise ValidationError(f'دورهٔ مالی «{target_fy.name}» بسته شده است.')

        original_lines = list(original.lines.select_related('account'))
        reversed_lines = [
            {
                'account': line.account,
                'party': line.party,
                'cost_center': line.cost_center,
                'debit': line.credit,
                'credit': line.debit,
                'description': f'برگشت سند {original.number or original.pk} — {line.description}'.strip(),
            }
            for line in original_lines
        ]
        cleaned = validate_lines(original.company, target_fy, reversed_lines)

        reversal = Voucher.objects.create(
            company=original.company,
            fiscal_year=target_fy,
            date=target_date,
            voucher_type=VoucherType.REVERSAL,
            status=VoucherStatus.FINAL,
            description=description or f'سند برگشت برای سند {original.number or original.pk}',
            reverses=original,
            created_by=user if getattr(user, 'is_authenticated', False) else None,
        )
        _write_lines(reversal, cleaned)
        reversal.total_debit = sum((line['debit'] for line in cleaned), Decimal('0'))
        reversal.total_credit = sum((line['credit'] for line in cleaned), Decimal('0'))
        last_number = (
            Voucher.objects
            .filter(company_id=reversal.company_id, fiscal_year_id=target_fy.pk)
            .exclude(number=None)
            .aggregate(last=Max('number'))['last'] or 0
        )
        reversal.number = last_number + 1
        reversal.finalized_at = timezone.now()
        reversal.finalized_by = user if getattr(user, 'is_authenticated', False) else None
        reversal.save()

        log_event(original.company, user, 'voucher.reverse', reversal, ip=ip,
                  old={'reversed_voucher': original.number or original.pk},
                  new={'number': reversal.number, 'total': str(reversal.total_debit)})
    return reversal


def _write_lines(voucher, cleaned_lines):
    """نوشتن قلم‌ها + محاسبهٔ جمع‌های سند (فیلدهای Denormalized)."""
    total_debit = Decimal('0')
    total_credit = Decimal('0')
    for line in cleaned_lines:
        VoucherLine.objects.create(
            voucher=voucher,
            company_id=voucher.company_id,
            fiscal_year_id=voucher.fiscal_year_id,
            date=voucher.date,
            account=line['account'],
            party=line['party'],
            cost_center=line['cost_center'],
            debit=line['debit'],
            credit=line['credit'],
            description=line['description'],
        )
        total_debit += line['debit']
        total_credit += line['credit']
    voucher.total_debit = total_debit
    voucher.total_credit = total_credit
    voucher.save(update_fields=['total_debit', 'total_credit'])


def trial_balance(company, fiscal_year, as_of_date=None):
    """تراز آزمایشی (Trial Balance) از قلم‌های FINAL.

    خروجی: list[dict] با account/code/name/debit/credit/balance برای هر حسابِ
    دارای مانده. برای گزارش‌های فاز M4 آماده است.
    """
    as_of = as_of_date or fiscal_year.end_date
    rows = (
        VoucherLine.objects
        .filter(company_id=company.id, fiscal_year_id=fiscal_year.pk,
                date__lte=as_of, voucher__status=VoucherStatus.FINAL)
        .values('account_id', 'account__code', 'account__name', 'account__type', 'account__nature')
        .annotate(debit=Sum('debit'), credit=Sum('credit'))
        .order_by('account__code')
    )
    result = []
    for row in rows:
        net = row['debit'] - row['credit']
        result.append({
            'account_id': row['account_id'],
            'code': row['account__code'],
            'name': row['account__name'],
            'type': row['account__type'],
            'nature': row['account__nature'],
            'debit': row['debit'],
            'credit': row['credit'],
            'balance': net,
        })
    return result
