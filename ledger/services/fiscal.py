# -*- coding: utf-8 -*-
"""سرویس سال مالی: ایجاد، بستن/بازکردن دوره و سند اختتامیه/افتتاحیه.

منطق:
- بستن دوره: اول سند برگشتِ سندِ اختتامیهٔ قبلی (اگر وجود دارد) صادر می‌شود،
  سپس ماندهٔ حساب‌های موقت (درآمد/هزینه) به حساب «سود و زیان انباشته» منتقل
  و سند اختتامیهٔ FINAL صادر می‌شود. بعد از آن سند جدید در آن دوره ثبت نمی‌شود.
- سال جدید: با سند افتتاحیه (افتتاحیه = ماندهٔ دائمی‌ها از سال قبل) فعال می‌شود.
- همه‌چیز با قفل سطر روی FiscalYear تا بستن/ایافتتاح هم‌زمان ناسازگار نشود.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from ..models import (
    Account,
    FiscalYear,
    LedgerSetting,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)
from .audit import log_event

TEMP_TYPES = (Account.Type.INCOME, Account.Type.EXPENSE)
PERMANENT_TYPES = (Account.Type.ASSET, Account.Type.LIABILITY, Account.Type.EQUITY)


def _get_fy(company, fiscal_year):
    fy = FiscalYear.objects.select_for_update().get(pk=fiscal_year.pk if hasattr(fiscal_year, 'pk') else fiscal_year)
    if fy.company_id != company.id:
        raise ValidationError('سال مالی متعلق به شرکت دیگری است.')
    return fy


def create_fiscal_year(company, user, name, start_date, end_date, *, activate=True, ip=None):
    """ایجاد سال مالی. با ``activate=True`` سال‌های فعال دیگر غیرفعال می‌شوند.

    توجه: سال مالی جدید به‌تنهایی «باز» است؛ برای دریافت موجودی افتتاحیه از
    ``open_with_carryforward`` استفاده کنید.
    """
    with transaction.atomic():
        if end_date <= start_date:
            raise ValidationError({'end_date': 'تاریخ پایان باید بعد از تاریخ شروع باشد.'})
        if FiscalYear.objects.filter(company=company, name=name).exists():
            raise ValidationError({'name': 'سال مالی با این نام برای این شرکت وجود دارد.'})
        fy = FiscalYear.objects.create(company=company, name=name,
                                       start_date=start_date, end_date=end_date,
                                       is_active=False)
        if activate:
            FiscalYear.objects.filter(company=company, is_active=True).update(is_active=False)
            fy.is_active = True
            fy.save(update_fields=['is_active'])
        log_event(company, user, 'fiscal.create', fy, ip=ip,
                  new={'name': name, 'start': str(start_date), 'end': str(end_date), 'active': fy.is_active})
    return fy


def _merge_lines(lines):
    """قلم‌های هم‌حساب را در یک قلم «خالص» (نت) ادغام می‌کند.

    لازم است چون وقتی هم مانده درآمد و هم مانده هزینه وجود دارد، همان یک حساب
    (مثلاً سود و زیان انباشته) هم بدهکار می‌شود هم بستانکار؛ دو قلمِ جداگانه با
    کنترلِ «حساب تکراری» در validate_lines تداخل می‌کند.
    """
    merged, order = {}, []
    for line in lines:
        key = line['account'].id
        if key not in merged:
            merged[key] = {'account': line['account'], 'debit': Decimal('0'),
                           'credit': Decimal('0'), 'descriptions': [],
                           'party': line.get('party'), 'cost_center': line.get('cost_center')}
            order.append(key)
        entry = merged[key]
        entry['debit'] += line.get('debit') or Decimal('0')
        entry['credit'] += line.get('credit') or Decimal('0')
        if line.get('party') is not None and entry['party'] is None:
            entry['party'] = line['party']
        if line.get('cost_center') is not None and entry['cost_center'] is None:
            entry['cost_center'] = line['cost_center']
        if line.get('description'):
            entry['descriptions'].append(line['description'])
    result = []
    for key in order:
        entry = merged[key]
        net = entry['debit'] - entry['credit']
        if net == 0:
            continue
        result.append({
            'account': entry['account'],
            'party': entry['party'],
            'cost_center': entry['cost_center'],
            'debit': net if net > 0 else Decimal('0'),
            'credit': -net if net < 0 else Decimal('0'),
            'description': '؛ '.join(entry['descriptions']),
        })
    return result


def close_fiscal_year(company, user, fiscal_year, ip=None):
    """بستن دورهٔ مالی با صدور سند اختتامیه. اتمیک و قفل‌شده.

    مراحل:
    1. بازگشت سند اختتامیهٔ قبلی (اگر دوره قبلاً بسته و بعد باز شده بود).
    2. انتقال ماندهٔ حساب‌های موقت به حساب «سود و زیان انباشته».
    3. صدور سند اختتامیهٔ FINAL با شمارهٔ همان سال مالی.
    4. ``is_closed=True``.
    """
    with transaction.atomic():
        fy = _get_fy(company, fiscal_year)
        if fy.is_closed:
            raise ValidationError('این دوره قبلاً بسته شده است.')
        if fy.vouchers.filter(status=VoucherStatus.DRAFT).exists():
            raise ValidationError('قبل از بستن دوره، اسناد پیش‌نویس را نهایی یا حذف کنید.')

        settings = LedgerSetting.objects.filter(company=company).first()
        retained = settings.closing_account if settings else None
        if retained is None:
            raise ValidationError(
                'حساب «سود و زیان انباشته» در تنظیمات شرکت تعیین نشده است؛ '
                'اول تنظیمات شرکت را کامل کنید.'
            )

        # ۱) بازگشت سند اختتامیهٔ قبلی
        for old_closing in fy.vouchers.filter(voucher_type=VoucherType.CLOSING, status=VoucherStatus.FINAL):
            if old_closing.reversals.exists():
                continue
            _mirror_voucher(old_closing, user, date=fy.end_date, fy=fy,
                            description=f'برگشت اختتامیهٔ دورهٔ {fy.name}', ip=ip)

        # ۲) ماندهٔ موقت‌ها
        temp_rows = (
            VoucherLine.objects
            .filter(company_id=company.id, fiscal_year_id=fy.pk,
                    voucher__status=VoucherStatus.FINAL)
            .exclude(voucher__voucher_type=VoucherType.CLOSING)
            .exclude(voucher__reverses__voucher_type=VoucherType.CLOSING)
            .values('account_id', 'account__type')
            .annotate(debit=Sum('debit'), credit=Sum('credit'))
        )
        closing_lines = []
        for row in temp_rows:
            if row['account__type'] not in TEMP_TYPES:
                continue
            net_debit = row['debit'] - row['credit']
            if net_debit == 0:
                continue
            account = Account.objects.get(pk=row['account_id'])
            if net_debit > 0:  # حساب هزینه: بستانکار شدن حساب + بدهکار شدن سود و زیان
                closing_lines.append({'account': account, 'debit': Decimal('0'), 'credit': net_debit,
                                      'description': f'انتقال مانده {account.code} به سود و زیان'})
                closing_lines.append({'account': retained, 'debit': net_debit, 'credit': Decimal('0'),
                                      'description': f'بستن {account.name}'})
            else:  # حساب درآمد: بدهکار شدن حساب + بستانکار شدن سود و زیان
                closing_lines.append({'account': account, 'debit': -net_debit, 'credit': Decimal('0'),
                                      'description': f'انتقال مانده {account.code} به سود و زیان'})
                closing_lines.append({'account': retained, 'debit': Decimal('0'), 'credit': -net_debit,
                                      'description': f'بستن {account.name}'})

        # ۳) سند اختتامیه
        closing_voucher = None
        if closing_lines:
            from .vouchers import validate_lines
            cleaned = validate_lines(company, fy, _merge_lines(closing_lines))
            closing_voucher = Voucher.objects.create(
                company=company, fiscal_year=fy, date=fy.end_date,
                voucher_type=VoucherType.CLOSING, status=VoucherStatus.DRAFT,
                description=f'سند اختتامیهٔ دورهٔ مالی {fy.name}',
                created_by=user if getattr(user, 'is_authenticated', False) else None,
            )
            _write_lines_locked(closing_voucher, cleaned)
            total = sum((line['debit'] for line in cleaned), Decimal('0'))
            closing_voucher.total_debit = total
            closing_voucher.total_credit = sum((line['credit'] for line in cleaned), Decimal('0'))
            closing_voucher.status = VoucherStatus.FINAL
            closing_voucher.finalized_at = timezone.now()
            closing_voucher.finalized_by = user if getattr(user, 'is_authenticated', False) else None
            closing_voucher.number = _next_number(company.id, fy.pk)
            closing_voucher.save()

        # ۴) بستن
        fy.is_closed = True
        fy.closed_at = timezone.now()
        fy.closed_by = user if getattr(user, 'is_authenticated', False) else None
        fy.save()

        log_event(company, user, 'period.close', fy, ip=ip,
                  new={'closed_voucher': closing_voucher.number if closing_voucher else None})
    return fy


def reopen_fiscal_year(company, user, fiscal_year, ip=None):
    """بازکردن دورهٔ مالی (فقط با مجوز ``period.reopen``).

    سند اختتامیهٔ همان دوره «حذف» نمی‌شود؛ در بستنِ دوباره، سند برگشتِ آن
    به‌طور خودکار صادر می‌شود (سندهای نهایی هرگز حذف نمی‌شوند).
    """
    with transaction.atomic():
        fy = _get_fy(company, fiscal_year)
        if not fy.is_closed:
            raise ValidationError('این دوره باز است.')
        fy.is_closed = False
        fy.closed_at = None
        fy.closed_by = None
        fy.save(update_fields=['is_closed', 'closed_at', 'closed_by'])
        log_event(company, user, 'period.reopen', fy, ip=ip,
                  old={'closed': True}, new={'closed': False})
    return fy


def open_with_carryforward(company, user, name, start_date, end_date, *, ip=None):
    """سال مالی جدید + سند افتتاحیه با انتقال ماندهٔ حساب‌های دائمی از سال قبل.

    - سال قبلی باید بسته شده باشد (وگرنه ارقام قطعی نیستند).
    - فقط حساب‌های ASSET/LIABILITY/EQUITY منتقل می‌شوند.
    - سند افتتاحیه FINAL است و شمارهٔ سال جدید را می‌گیرد.
    """
    with transaction.atomic():
        previous = (
            FiscalYear.objects
            .filter(company=company, is_closed=True)
            .order_by('-end_date')
            .first()
        )
        if previous is None:
            raise ValidationError('سال مالی قبلیِ بسته‌شده‌ای وجود ندارد؛ سند افتتاحیه صادر نمی‌شود.')
        if end_date <= start_date:
            raise ValidationError({'end_date': 'تاریخ پایان باید بعد از تاریخ شروع باشد.'})

        fy = create_fiscal_year(company, user, name, start_date, end_date, activate=True, ip=None)

        carry_rows = (
            VoucherLine.objects
            .filter(company_id=company.id, fiscal_year_id=previous.pk,
                    voucher__status=VoucherStatus.FINAL)
            .values('account_id', 'account__type')
            .annotate(debit=Sum('debit'), credit=Sum('credit'))
        )
        opening_lines = []
        for row in carry_rows:
            if row['account__type'] not in PERMANENT_TYPES:
                continue
            net_debit = row['debit'] - row['credit']
            if net_debit == 0:
                continue
            account = Account.objects.get(pk=row['account_id'])
            if net_debit > 0:
                opening_lines.append({'account': account, 'debit': net_debit, 'credit': Decimal('0'),
                                      'description': f'مانده افتتاحیه {account.code}'})
            else:
                opening_lines.append({'account': account, 'debit': Decimal('0'), 'credit': -net_debit,
                                      'description': f'مانده افتتاحیه {account.code}'})

        opening_voucher = None
        if opening_lines:
            from .vouchers import validate_lines
            cleaned = validate_lines(company, fy, opening_lines)
            opening_voucher = Voucher.objects.create(
                company=company, fiscal_year=fy, date=fy.start_date,
                voucher_type=VoucherType.OPENING, status=VoucherStatus.DRAFT,
                description=f'سند افتتاحیهٔ دورهٔ مالی {fy.name}',
                created_by=user if getattr(user, 'is_authenticated', False) else None,
            )
            _write_lines_locked(opening_voucher, cleaned)
            total = sum((line['debit'] for line in cleaned), Decimal('0'))
            opening_voucher.total_debit = total
            opening_voucher.total_credit = sum((line['credit'] for line in cleaned), Decimal('0'))
            opening_voucher.status = VoucherStatus.FINAL
            opening_voucher.finalized_at = timezone.now()
            opening_voucher.finalized_by = user if getattr(user, 'is_authenticated', False) else None
            opening_voucher.number = _next_number(company.id, fy.pk)
            opening_voucher.save()

        log_event(company, user, 'fiscal.open_carryforward', fy, ip=ip,
                  new={'previous': previous.name,
                       'opening_voucher': opening_voucher.number if opening_voucher else None})
    return fy


def _mirror_voucher(source, user, *, date, fy, description, ip=None):
    """صدور سند آینه‌ای (برگشت) برای یک سند FINAL داخل همان سال مالی."""
    if source.reversals.exists():
        return None
    lines = list(source.lines.select_related('account'))
    mirrored = [
        {
            'account': line.account,
            'party': line.party,
            'cost_center': line.cost_center,
            'debit': line.credit,
            'credit': line.debit,
            'description': f'برگشت سند {source.number or source.pk} — {line.description}'.strip(),
        }
        for line in lines
    ]
    from .vouchers import validate_lines
    cleaned = validate_lines(source.company, fy, mirrored)
    reversal = Voucher.objects.create(
        company=source.company, fiscal_year=fy, date=date,
        voucher_type=VoucherType.REVERSAL, status=VoucherStatus.DRAFT,
        description=description, reverses=source,
        created_by=user if getattr(user, 'is_authenticated', False) else None,
    )
    _write_lines_locked(reversal, cleaned)
    reversal.total_debit = sum((line['debit'] for line in cleaned), Decimal('0'))
    reversal.total_credit = sum((line['credit'] for line in cleaned), Decimal('0'))
    reversal.status = VoucherStatus.FINAL
    reversal.finalized_at = timezone.now()
    reversal.finalized_by = user if getattr(user, 'is_authenticated', False) else None
    reversal.number = _next_number(source.company_id, fy.pk)
    reversal.save()
    log_event(source.company, user, 'voucher.reverse', reversal, ip=ip,
              old={'reversed_voucher': source.number or source.pk},
              new={'number': reversal.number})
    return reversal


def _write_lines_locked(voucher, cleaned_lines):
    """مثل ``vouchers._write_lines`` ولی بدون save روی والد (والد بعداً save می‌شود)."""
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


def _next_number(company_id, fiscal_year_id):
    """شمارهٔ بعدی سند در سال مالی (فراخواننده باید قفل سال مالی را در دست داشته باشد)."""
    last = (
        Voucher.objects
        .filter(company_id=company_id, fiscal_year_id=fiscal_year_id)
        .exclude(number=None)
        .aggregate(last=Max('number'))['last'] or 0
    )
    return last + 1
