# -*- coding: utf-8 -*-
"""سرویس چک‌ها — صدور/وصول/برگشت/ابطال، هر مرحله سند حسابداری اتمی.

تفاوت چک با پرداخت نقدی: در لحظهٔ صدور پول جابه‌جا نمی‌شود؛ حساب
«اسناد دریافتنی/پرداختنی» جابه‌جا می‌شود و حساب بانک در لحظهٔ تسویه
(وصول/پاس) یا برگشت درگیر می‌شود.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone

from ..models import Cheque, LedgerSetting, Voucher
from .audit import log_event
from . import payments as _p

# توابع سند از همان ماژولی استفاده می‌شوند که payments از آن import می‌کند
# (نام ماژول از اینجا به ما ربطی ندارد؛ namespace خود payments کافی است).
create_voucher = _p.create_voucher
finalize_voucher = _p.finalize_voucher
reverse_voucher = _p.reverse_voucher
_active_fy = _p._active_fy
resolve_counterpart = _p.resolve_counterpart

ZERO = Decimal('0')


def _cheque_account(company, direction, explicit=None):
    """حساب اسناد چک (۱۲۰۲/۲۱۰۴) — از تنظیمات شرکت یا صریح."""
    acc = explicit
    if acc is None:
        setting = LedgerSetting.objects.filter(company=company).first()
        field = ('cheques_receiving_account' if direction == Cheque.Direction.RECEIVE
                 else 'cheques_payable_account')
        acc = getattr(setting, field, None) if setting else None
    if acc is None:
        label = 'دریافتنی' if direction == Cheque.Direction.RECEIVE else 'پرداختنی'
        raise ValidationError({'cash_account': f'حساب اسناد {label} چک در تنظیمات حسابداری شرکت تعیین نشده است.'})
    if acc.company_id != company.pk:
        raise ValidationError({'cash_account': 'حساب چک متعلق به شرکت دیگری است.'})
    return acc


def create_cheque(company, user, *, direction, party, amount, cheque_no, issue_date,
                  due_date, bank_name='', cash_account=None, description=''):
    """صدور چک + سند اتمی (draft+final در یک transaction).

    دریافت: بدهکار اسناد دریافتنی / بستانکار طرف حساب (شخص).
    پرداخت: بدهکار طرف حساب (شخص) / بستانکار اسناد پرداختنی.
    """
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError({'amount': 'مبلغ چک باید مثبت باشد.'})
    if direction not in {Cheque.Direction.RECEIVE, Cheque.Direction.PAY}:
        raise ValidationError({'direction': 'جهت چک نامعتبر است.'})
    issue_date = issue_date or timezone.localdate()
    if due_date is None:
        raise ValidationError({'due_date': 'سررسید چک الزامی است.'})
    if due_date < issue_date:
        raise ValidationError({'due_date': 'سررسید نمی‌تواند قبل از تاریخ صدور باشد.'})
    if party is None or party.company_id != company.pk:
        raise ValidationError({'party': 'شخص چک باید از همین شرکت باشد.'})
    counter = resolve_counterpart(company, party, None)
    recv = direction == Cheque.Direction.RECEIVE
    label = 'دریافت چک از' if recv else 'صدور چک به'
    who = party.name
    with transaction.atomic():
        fy = _active_fy(company, issue_date)
        cheque_account = _cheque_account(company, direction, cash_account)
        lines = ([{'account': cheque_account, 'debit': amount, 'credit': ZERO},
                  {'account': counter, 'debit': ZERO, 'credit': amount, 'party': party}]
                 if recv else
                 [{'account': counter, 'debit': amount, 'credit': ZERO, 'party': party},
                  {'account': cheque_account, 'debit': ZERO, 'credit': amount}])
        cheque = Cheque.objects.create(
            company=company, direction=direction, party=party,
            cheque_no=cheque_no or '', bank_name=bank_name, amount=amount,
            issue_date=issue_date, due_date=due_date, status=Cheque.Status.PENDING,
            cash_account=cheque_account,
            description=description or f'{label} {who}', created_by=user)
        vtype = Voucher.Type.RECEIPT if recv else Voucher.Type.PAYMENT
        voucher = create_voucher(company, user, fiscal_year=fy, date=issue_date,
                                 voucher_type=vtype,
                                 description=f'{label} {who} — چک {cheque_no} — {amount:,} ریال',
                                 lines=lines)
        voucher = finalize_voucher(voucher, user)
        cheque.number = (Cheque.objects.aggregate(m=Max('number'))['m'] or 0) + 1
        cheque.voucher = voucher
        cheque.save(update_fields=['number', 'voucher', 'updated_at'])
        log_event(company, user, 'cheque.create', cheque,
                  new={'direction': direction, 'amount': str(amount),
                       'due_date': str(due_date)})
        return cheque


def settle_cheque(cheque, user, *, date=None, cash_account=None):
    """وصول (چک دریافتنی) یا پاس‌شدن (چک پرداختنی) + سند تسویه."""
    if cheque.status != Cheque.Status.PENDING:
        raise ValidationError({'status': 'فقط چکِ در جریان قابل تسویه است.'})
    date = date or timezone.localdate()
    if cash_account is None or cash_account.company_id != cheque.company_id:
        raise ValidationError({'cash_account': 'حساب بانک/صندوق برای تسویه لازم است و باید از همین شرکت باشد.'})
    recv = cheque.direction == Cheque.Direction.RECEIVE
    with transaction.atomic():
        fy = _active_fy(cheque.company, date)
        if recv:
            lines = [{'account': cash_account, 'debit': cheque.amount, 'credit': ZERO},
                     {'account': cheque.cash_account, 'debit': ZERO, 'credit': cheque.amount}]
            new_status = Cheque.Status.COLLECTED
            desc = f'وصول چک {cheque.cheque_no}'
        else:
            lines = [{'account': cheque.cash_account, 'debit': cheque.amount, 'credit': ZERO},
                     {'account': cash_account, 'debit': ZERO, 'credit': cheque.amount}]
            new_status = Cheque.Status.PAID
            desc = f'پاس‌شدن چک {cheque.cheque_no}'
        voucher = create_voucher(cheque.company, user, fiscal_year=fy, date=date,
                                 voucher_type=Voucher.Type.RECEIPT if recv else Voucher.Type.PAYMENT,
                                 description=f'{desc} — {cheque.amount:,} ریال', lines=lines)
        voucher = finalize_voucher(voucher, user)
        cheque.status = new_status
        cheque.settle_voucher = voucher
        cheque.save(update_fields=['status', 'settle_voucher', 'updated_at'])
        log_event(cheque.company, user, 'cheque.settle', cheque,
                  new={'status': new_status})
        return cheque


def bounce_cheque(cheque, user, *, date=None, note=''):
    """برگشت چک — سند معکوس تسویه: طلب/بدهی به حساب شخص برمی‌گردد."""
    if cheque.status != Cheque.Status.PENDING:
        raise ValidationError({'status': 'فقط چکِ در جریان قابل برگشت خوردن است.'})
    date = date or timezone.localdate()
    recv = cheque.direction == Cheque.Direction.RECEIVE
    counter = resolve_counterpart(cheque.company, cheque.party, None)
    with transaction.atomic():
        fy = _active_fy(cheque.company, date)
        if recv:  # چک دریافتنی برگشت: اسناد دریافتنی ← طلب از شخص
            lines = [{'account': counter, 'debit': cheque.amount, 'credit': ZERO, 'party': cheque.party},
                     {'account': cheque.cash_account, 'debit': ZERO, 'credit': cheque.amount}]
            desc = f'برگشت چک {cheque.cheque_no}'
        else:  # چک پرداختی برگشت: اسناد پرداختنی ← احای بدهی به شخص
            lines = [{'account': cheque.cash_account, 'debit': cheque.amount, 'credit': ZERO},
                     {'account': counter, 'debit': ZERO, 'credit': cheque.amount, 'party': cheque.party}]
            desc = f'برگشت چک {cheque.cheque_no} (احای بدهی)'
        voucher = create_voucher(cheque.company, user, fiscal_year=fy, date=date,
                                 voucher_type=Voucher.Type.RECEIPT if recv else Voucher.Type.PAYMENT,
                                 description=f'{desc} — {cheque.amount:,} ریال', lines=lines)
        voucher = finalize_voucher(voucher, user)
        cheque.status = Cheque.Status.BOUNCED
        cheque.settle_voucher = voucher
        cheque.save(update_fields=['status', 'settle_voucher', 'updated_at'])
        log_event(cheque.company, user, 'cheque.bounce', cheque,
                  new={'note': note})
        return cheque


def cancel_cheque(cheque, user, *, date=None):
    """ابطال چکِ تسویه‌نشده — سند برعکس صدور."""
    if cheque.status != Cheque.Status.PENDING:
        raise ValidationError({'status': 'فقط چکِ تسویه‌نشده قابل ابطال است.'})
    with transaction.atomic():
        reverse_voucher(cheque.voucher, user, date=date or timezone.localdate(),
                        description=f'ابطال چک {cheque.cheque_no}')
        cheque.status = Cheque.Status.CANCELLED
        cheque.save(update_fields=['status', 'updated_at'])
        log_event(cheque.company, user, 'cheque.cancel', cheque)
        return cheque


def maturity_report(company, *, as_of=None, horizon_days=7):
    """گزارش سررسید: چک‌های معوق + سررسید تا پایان افق."""
    as_of = as_of or timezone.localdate()
    horizon = as_of + timedelta(days=horizon_days)
    qs = (Cheque.objects.filter(company=company, status=Cheque.Status.PENDING)
          .select_related('party'))
    overdue = list(qs.filter(due_date__lt=as_of).order_by('due_date'))
    due_soon = list(qs.filter(due_date__gte=as_of, due_date__lte=horizon).order_by('due_date'))

    def split(items, direction):
        got = [c for c in items if c.direction == direction]
        return sum((c.amount for c in got), Decimal('0')), len(got)

    out = {'as_of': as_of, 'horizon': horizon, 'overdue': overdue, 'due_soon': due_soon}
    # قالب‌ها هم مبلغ و هم تعداد هرbuckets را می‌خواهند (مسطح، با پیشوند کلید).
    for bucket, items in (('overdue', overdue), ('due_soon', due_soon)):
        for dname, direction in (('receive', Cheque.Direction.RECEIVE),
                                 ('pay', Cheque.Direction.PAY)):
            amount, count = split(items, direction)
            out[f'{bucket}_{dname}'] = amount
            out[f'{bucket}_{dname}_count'] = count
    return out


# --- ویجت داشبورد ---
DASHBOARD_HORIZON_DAYS = 14
DASHBOARD_MAX_ITEMS = 6


def dashboard_cheque_summary(company, *, as_of=None, horizon_days=DASHBOARD_HORIZON_DAYS,
                             limit=DASHBOARD_MAX_ITEMS):
    """خلاصهٔ سررسید چک برای ویجت داشبورد — کوئری سبک، بدون بارگذاری کامل.

    ``maturity_report`` برای صفحهٔ گزارش *کل* فهرست معوق‌ها را در حافظه
    می‌آورد؛ داشبورد فقط چند عدد و چند سطر می‌خواهد، پس اینجا:

    - جمع‌ها با یک ``aggregate`` گروه‌بندی‌شده روی ``direction`` برای هر سطل
      (۲ کوئری) درمی‌آید، نه چهار کوئری جدا؛
    - سطرهای نمایش فقط ``limit`` چکِ نزدیک‌سررسیدند (کوئری بریده، ``party``
      با ``select_related`` تا N+1 نزند).

    مرزبندی سطل‌ها عیناً مثل ``maturity_report`` است: *معوق* = سررسید قبل از
    ``as_of``؛ *پیش‌رو* = از ``as_of`` تا ``as_of + horizon_days`` (روز افق
    جزو خودِ افق است). فقط چک‌های ``PENDING`` — تسویه/برگشت/ابطال‌شده دیگر
    بدهی یا طلب زنده نیستند.

    ``items`` فهرست دیکشنری است نه خود چک، چون تمپلیت جنگو مقایسهٔ تاریخ بلد
    نیست؛ ``overdue``/``days`` از قبل حساب شده‌اند. ترتیب صعودی ``due_date``
    است: معوق‌ها اول و از قدیمی‌ترین.

    ⚠️ این تابع *گیت مجوز نمی‌زند*: لایهٔ فراخوان باید ``cheque.view`` را چک
    کرده باشد (مثل ``views_cheques._cheque_company``). اینجا فقط محاسبه است.
    """
    as_of = as_of or timezone.localdate()
    horizon = as_of + timedelta(days=horizon_days)
    base = Cheque.objects.filter(company=company, status=Cheque.Status.PENDING)
    out = {
        'as_of': as_of, 'horizon': horizon, 'horizon_days': horizon_days,
        'items': [], 'has_more': False,
        'overdue_count': 0, 'overdue_total': ZERO,
        'overdue_receive': ZERO, 'overdue_receive_count': 0,
        'overdue_pay': ZERO, 'overdue_pay_count': 0,
        'due_soon_count': 0, 'due_soon_total': ZERO,
        'due_soon_receive': ZERO, 'due_soon_receive_count': 0,
        'due_soon_pay': ZERO, 'due_soon_pay_count': 0,
    }
    for name, q in (('overdue', Q(due_date__lt=as_of)),
                    ('due_soon', Q(due_date__gte=as_of, due_date__lte=horizon))):
        rows = (base.filter(q).values('direction')
                .annotate(total=Sum('amount'), n=Count('id')))
        total = count = 0
        for row in rows:
            amount = row['total'] or ZERO
            out['%s_%s' % (name, row['direction'])] = amount
            out['%s_%s_count' % (name, row['direction'])] = row['n']
            total += amount
            count += row['n']
        out['%s_count' % name] = count
        out['%s_total' % name] = total
    near = list(base.filter(due_date__lte=horizon)
                .select_related('party').order_by('due_date')[:limit + 1])
    out['has_more'] = len(near) > limit
    for cheque in near[:limit]:
        days = (cheque.due_date - as_of).days
        out['items'].append({'cheque': cheque, 'overdue': days < 0,
                             'days': days, 'days_abs': abs(days)})
    return out
