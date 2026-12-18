# -*- coding: utf-8 -*-
"""روزنامهٔ کل — زنجیرهٔ رویدادهای مالی به ترتیب تاریخ.\n
دفتر معین «چراییِ ماندهٔ یک حساب» را نشان می‌دهد؛ روزنامه ترتیبِ *اتفاق‌ها*
را نشان می‌دهد: چه روزی چه سندی خورد، و هر سند بدهکار/بستانکارش چه بود.
قراردادهایی که این ماژول قفل می‌کند:

1. فقط اسناد ``FINAL`` وارد روزنامه می‌شوند؛ پیش‌نویس هیچ اثری ندارد.
2. همهٔ پرس‌وجوها با ``company`` قفل‌اند؛ دادهٔ شرکت دیگر برنمی‌گردد.
3. **معادلهٔ دوطرفه**: جمع بدهکار == جمع بستانکارِ *کل* دوره. این کنترل روی
   کل محدوده زده می‌شود، نه روی خروجیِ فیلترشده؛ یعنی فیلترِ «حساب» نمی‌تواند
   ترازبودن را پنهان یا جعل کند.
4. **تطابق با سرسند**: جمع اقلامِ اسناد چاپ‌شده باید با ``total_debit`` خودِ
   سرسند بخواند. اگر سرسند و اقلامش واگرا شده باشند، ``ties_to_vouchers``
   ``False`` می‌شود و صفحه باید صریحاً هشدار بدهد؛ گزارش بی‌صدا عددِ
   اشتباه چاپ نمی‌کند.
5. ``limit`` روی *تعداد سند* است نه قلم: برش وسط یک سند، بلوکِ ناقص و
   گمراه‌کننده چاپ می‌کرد.
6. ترتیب ``(تاریخ، شناسهٔ سند)`` صعودی و قلم‌ها به ترتیب ``pk``.
7. هیچ نوشتنی در دیتابیس انجام نمی‌شود.
"""
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce

from ledger.models import Voucher, VoucherLine, VoucherStatus

ZERO = Decimal('0.00')
POSTED = VoucherStatus.FINAL
DEFAULT_LIMIT = 400


def _sum(qs, field):
    row = qs.aggregate(v=Coalesce(Sum(field), ZERO))
    return row['v'] or ZERO


def _scope(company, fy=None, as_of=None):
    """اقلام ثبت‌شدهٔ همان شرکت (بدون فیلتر حساب)."""
    qs = VoucherLine.objects.filter(company=company, voucher__status=POSTED)
    if fy is not None:
        qs = qs.filter(fiscal_year=fy)
    if as_of is not None:
        qs = qs.filter(date__lte=as_of)
    return qs


def _vouchers(company, fy=None, as_of=None):
    qs = Voucher.objects.filter(company=company, status=POSTED)
    if fy is not None:
        qs = qs.filter(fiscal_year=fy)
    if as_of is not None:
        qs = qs.filter(date__lte=as_of)
    return qs


def journal(company, fy=None, account=None, as_of=None, limit=DEFAULT_LIMIT):
    """روزنامه: بلوک‌به‌بلوکِ اسناد ثبت‌شده + کنترل‌های صحت.

    خروجی یک dict است (نه queryset) چون سه عددِ کنترل باید کنارِ خودِ داده
    برگردند تا قالب نتواند آن‌ها را جا بیندازد.
    """
    out = {
        'rows': [], 'total_debit': ZERO, 'total_credit': ZERO,
        'shown_debit': ZERO, 'shown_credit': ZERO,
        'vouchers_count': 0, 'lines_count': 0, 'truncated': False,
        'balanced': True, 'ties_to_vouchers': True,
        'account_filtered': account is not None,
    }
    if company is None:
        return out

    scope = _scope(company, fy, as_of)
    out['total_debit'] = _sum(scope, 'debit')
    out['total_credit'] = _sum(scope, 'credit')
    out['balanced'] = out['total_debit'] == out['total_credit']

    vqs = _vouchers(company, fy, as_of)
    if account is not None:
        # سند وقتی در روزنامه می‌آید که لااقل یک قلمش حسابِ خواسته‌شده باشد.
        vqs = vqs.filter(lines__account=account).distinct()
    vids = list(vqs.order_by('date', 'pk').values_list('pk', flat=True))
    out['truncated'] = len(vids) > limit
    vids = vids[:max(1, int(limit or DEFAULT_LIMIT))]
    out['vouchers_count'] = len(vids)
    if not vids:
        return out

    # کنترل ۴: سرسند در برابر اقلامش
    headers = Voucher.objects.filter(pk__in=vids)
    lines_of = VoucherLine.objects.filter(voucher_id__in=vids, company=company)
    out['ties_to_vouchers'] = (
        _sum(headers, 'total_debit') == _sum(lines_of, 'debit') and
        _sum(headers, 'total_credit') == _sum(lines_of, 'credit'))

    grouped = {}
    rows_lines = (lines_of.select_related('account', 'party')
                  .order_by('voucher_id', 'pk'))
    if account is not None:
        rows_lines = rows_lines.filter(account=account)
    for ln in rows_lines:
        grouped.setdefault(ln.voucher_id, []).append(ln)

    vouchers = {v.pk: v for v in headers.select_related('fiscal_year')}
    for vid in vids:
        v = vouchers[vid]
        lns = grouped.get(vid, [])
        rows = [{
            'account': ln.account, 'party': ln.party,
            'description': ln.description,
            'debit': ln.debit, 'credit': ln.credit,
        } for ln in lns]
        out['shown_debit'] += sum((ln['debit'] for ln in rows), ZERO)
        out['shown_credit'] += sum((ln['credit'] for ln in rows), ZERO)
        out['rows'].append({
            'voucher': v,
            'date': v.date,
            'number': v.number,
            'type': v.voucher_type,
            'description': v.description,
            'lines': rows,
            'debit': sum((ln['debit'] for ln in rows), ZERO),
            'credit': sum((ln['credit'] for ln in rows), ZERO),
        })
        out['lines_count'] += len(rows)
    return out
