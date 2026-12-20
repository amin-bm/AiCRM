# -*- coding: utf-8 -*-
"""گردش صندوق و بانک — تصویر نقدینگی واقعی شرکت از دل اسناد نهایی.

تراز آزمایشی می‌گوید حساب ۱۱۰۲ چقدر مانده دارد؛ این گزارش می‌گوید در یک
بازهٔ تاریخی **از کجا آمد و به کجا رفت** و ماندهٔ لحظه‌ای چه بوده است.
قراردادهایی که این ماژول قفل می‌کند:

1. فقط اسناد ``FINAL`` وارد می‌شوند؛ پیش‌نویس هیچ اثری روی مانده ندارد.
2. همهٔ پرس‌وجوها با ``company`` قفل‌اند؛ دادهٔ شرکت دیگر هرگز برنمی‌گردد.
3. **حساب نقد** فقط حسابِ *قابل ثبت* زیر ریشهٔ ``1101`` (صندوق) و ``1102``
   (بانک) است. حساب‌های هم‌خانوادهٔ Asset مثل ۱۲۰۲ (اسناد دریافتنی) یا ۱۱۰۳
   (موجودی نقد در راه) هرگز «نقد» شمرده نمی‌شوند؛ وگرنه «گردش نقد» عملاً
   کل دارایی جاری می‌شد و بی‌معنی.
4. **ماندهٔ اول دوره** از جمع *همهٔ* اسناد نهاییِ قبل از ``start`` زده می‌شود
   (نه فقط داخل سال مالی)، پس ماندهٔ اول دورهٔ جاری همیشه برابر ماندهٔ پایان
   دورهٔ قبل است.
5. ``equation_ok`` یک کنترل واقعی است: ماندهٔ پایان دوره یک بار از جمع SQL و
   یک بار از جمع تدریجی (running balance) ساخته می‌شود و باید یکی دربیایند.
6. ``overdrawn`` هشدار است، نه خطا: حساب بانکی که منفی می‌شود یعنی برداشت
   بیش از موجودی. گزارش باید صریح بگوید وگرنه عدد منفی بی‌توضیح می‌ماند.
7. هیچ نوشتنی در دیتابیس انجام نمی‌شود.
"""
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce

from ledger.models import Account, VoucherLine, VoucherStatus
from django.db.models import Q

ZERO = Decimal('0.00')

# نام وضعیتِ «نهایی‌شده» (محافظه‌کارا در برابر تغییر نام)
POSTED = VoucherStatus.FINAL

# ریشه‌های «نقد» در کدینگ استاندارد: ۱۱۰۱ صندوق، ۱۱۰۲ بانک
CASH_ROOTS = ('1101', '1102')


def cash_accounts(company):
    """حساب‌های نقد *قابل ثبتِ* همان شرکت (برای جدول و انتخاب‌گر گزارش)."""
    if company is None:
        return Account.objects.none()
    # ``code__startswith`` با تاپل پشتیبانی نمی‌شود (بی‌صدا هیچ ردیفی
    # برنمی‌گرداند)؛ پس هر ریشه صریح با OR بسته می‌شود.
    q = Q()
    for root in CASH_ROOTS:
        q |= Q(code__startswith=root)
    return (Account.objects
            .filter(company=company, is_active=True, is_postable=True)
            .filter(q)
            .order_by('code'))


def resolve_cash_account(company, raw):
    """``?account=`` را به حسابِ نقدِ همان شرکت تبدیل می‌کند.

    خروجی ``(account, error)``؛ ``error='account'`` یعنی رقم معتبر نیست، به
    شرکت دیگری تعلق دارد، یا حسابِ نقد نیست — نه اینکه بی‌صدا نادیده گرفته
    شود و گردشِ حسابِ اشتباه «گردش نقد» جا بزند.
    """
    if raw in (None, '', '0'):
        return None, None
    try:
        aid = int(raw)
    except (TypeError, ValueError):
        return None, 'account'
    acc = (cash_accounts(company).filter(pk=aid).first())
    if acc is None:
        return None, 'account'
    return acc, None


def _posted(company, account, *, start=None, end=None, before=None):
    """اقلام نهاییِ یک حساب در بازه؛ ``start``/``end`` مرزهای شامل‌اند و
    ``before`` یعنی «قطعاً قبل از این تاریخ» (برای ماندهٔ اول دوره)."""
    qs = (VoucherLine.objects
          .filter(company=company, account=account, voucher__status=POSTED)
          .select_related('voucher', 'party'))
    if start is not None:
        qs = qs.filter(date__gte=start)
    if end is not None:
        qs = qs.filter(date__lte=end)
    if before is not None:
        qs = qs.filter(date__lt=before)
    return qs


def _net(lines):
    """جمع خالص (بدهکار − بستانکار) روی اقلام ثبت‌شده."""
    if hasattr(lines, 'aggregate'):
        row = lines.aggregate(d=Coalesce(Sum('debit'), ZERO),
                              c=Coalesce(Sum('credit'), ZERO))
        return (row['d'] or ZERO) - (row['c'] or ZERO)
    debit = sum((ln.debit or ZERO) for ln in lines)
    credit = sum((ln.credit or ZERO) for ln in lines)
    return debit - credit


SIDE_LABELS = {'debtor': 'بدهکار', 'creditor': 'بستانکار', 'zero': 'صفر'}


def _side(value):
    """سمتِ مانده از علامتِ خالص (debtor/creditor/zero) — بدون دخالت ماهیت."""
    if value == 0:
        return 'zero'
    return 'debtor' if value > 0 else 'creditor'


def account_block(company, account, *, start=None, end=None, limit=None):
    """گردش یک حساب نقد: ماندهٔ اول دوره + قلم‌ها + ماندهٔ پایان دوره."""
    res = {'account': account, 'opening': ZERO, 'opening_side': 'zero',
           'rows': [], 'total_in': ZERO, 'total_out': ZERO, 'closing': ZERO,
           'closing_side': 'zero', 'equation_ok': True, 'overdrawn': False,
           'truncated': False}
    if account is None:
        return res

    res['opening'] = _net(_posted(company, account, before=start))
    res['opening_side'] = _side(res['opening'])

    lines = _posted(company, account, start=start, end=end)
    lines = sorted(lines, key=lambda ln: (ln.date, ln.voucher_id, ln.pk))
    # جمع‌ها و ماندهٔ پایان روی «همهٔ» قلم‌ها حساب می‌شوند؛ محدودیت فقط روی قلم‌های
    # نمایشی اثر می‌کند، وگرنه معادلهٔ مانده در گزارشِ بریده‌شده می‌شکند.
    total_in = total_out = ZERO
    for ln in lines:
        d, c = ln.debit or ZERO, ln.credit or ZERO
        total_in += d
        total_out += c

    shown = lines
    if limit is not None and len(lines) > limit:
        res['truncated'] = True
        shown = lines[:limit]

    running = res['opening']
    for ln in shown:
        d, c = ln.debit or ZERO, ln.credit or ZERO
        running += d - c
        res['rows'].append({'line': ln, 'voucher': ln.voucher, 'date': ln.date,
                            'party': ln.party, 'in': d, 'out': c,
                            'running': running, 'side': _side(running)})
    res['total_in'] = total_in
    res['total_out'] = total_out
    # کنترل: مسیر دوم (جمع SQL) باید با جمع قلم‌ها یکی دربیاید
    sql_net = _net(_posted(company, account, start=start, end=end))
    closing = res['opening'] + sql_net
    res['closing'] = closing
    res['closing_side'] = _side(closing)
    res['equation_ok'] = (closing == res['opening'] + total_in - total_out
                          and sql_net == total_in - total_out)
    res['overdrawn'] = closing < ZERO
    return res


def cash_statement(company, *, start=None, end=None, account=None, row_limit=400):
    """گردش کل حساب‌های نقد شرکت در بازهٔ ``start``..``end``.

    خروجی دیکشنری است (نه ORM) تا ویو/تمپلیت به کوئری چسبیده نباشند و تست‌ها
    بدون سرور هم قابل اجرا باشند. ``start``/``end`` ناهماهنگ (start > end)
    یعنی بازهٔ بی‌معنا: در این حالت ``dates_ok=False`` برمی‌گردد و هیچ بازه‌ای
    جعل نمی‌شود — ویو باید خطا را اعلام کند، نه اینکه عدد بی‌ربط نشان دهد.
    """
    res = {'start': start, 'end': end, 'dates_ok': True, 'account': account,
           'blocks': [], 'total_opening': ZERO, 'total_in': ZERO,
           'total_out': ZERO, 'total_closing': ZERO, 'net': ZERO,
           'empty': True, 'equation_ok': True, 'overdrawn': []}
    if company is None:
        return res
    if start is not None and end is not None and start > end:
        res['dates_ok'] = False
        return res

    qs = cash_accounts(company)
    if account is not None:
        qs = qs.filter(pk=account.pk)

    for acc in qs:
        block = account_block(company, acc, start=start, end=end,
                              limit=row_limit)
        res['blocks'].append(block)
        res['total_opening'] += block['opening']
        res['total_in'] += block['total_in']
        res['total_out'] += block['total_out']
        res['total_closing'] += block['closing']
        res['equation_ok'] = res['equation_ok'] and block['equation_ok']
        if block['overdrawn']:
            res['overdrawn'].append(block)

    res['net'] = res['total_in'] - res['total_out']
    res['empty'] = (not res['blocks']
                    or (res['total_opening'] == ZERO and res['net'] == ZERO))
    return res
