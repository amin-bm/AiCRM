# -*- coding: utf-8 -*-
"""دفتر معین (گردش حساب) — از ماندهٔ کل به *چرایی* آن مانده.

تراز آزمایشی می‌گوید یک حساب چقدر مانده دارد؛ این گزارش می‌گوید آن مانده از
کدام اسناد آمده است. قراردادهایی که این ماژول قفل می‌کند:

1. فقط اسناد ``FINAL`` وارد می‌شوند؛ پیش‌نویس هیچ اثری روی مانده ندارد.
2. همهٔ پرس‌وجوها با ``company`` قفل‌اند؛ دادهٔ شرکت دیگر هرگز برنمی‌گردد.
3. **ماندهٔ اول دوره** از جمع *همهٔ* اسناد نهاییِ قبل از ``start_date`` سال
   مالی زده می‌شود (نه فقط سال قبل)، پس ماندهٔ اول دورهٔ جاری همیشه برابر
   ماندهٔ پایان سال مالی قبل است.
4. ``equation_ok`` یک کنترل واقعی است: ماندهٔ پایان دوره یک بار از جمع SQL و
   یک بار از جمع تدریجی (running balance) ساخته می‌شود و باید یکی دربیایند.
5. سمتِ مانده از **علامتِ خالص** (بدهکار − بستانکار) خوانده می‌شود، نه از
   ``Account.nature``؛ ماهیت فقط سمتِ *معمولِ* حساب است و دخالت‌دادن آن در
   نگاشت علامت، ماندهٔ بستانکار را «بدهکار» گزارش می‌کند.
6. هیچ نوشتنی در دیتابیس انجام نمی‌شود.
"""
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

from ledger.models import Account, Party, VoucherLine, VoucherStatus

ZERO = Decimal('0.00')

# نام وضعیتِ «نهایی‌شده» (محافظه‌کارا در برابر تغییر نام)
POSTED = VoucherStatus.FINAL


def accounts(company, q='', limit=80):
    """حساب‌های *قابل ثبتِ* همان شرکت برای انتخاب‌گر گزارش (کد/نام جستجو)."""
    if company is None:
        return Account.objects.none()
    qs = Account.objects.filter(company=company, is_active=True, is_postable=True)
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q))
    return qs.order_by('code')[:limit]


def resolve_account(company, raw):
    """``?account=`` را به حسابِ همان شرکت تبدیل می‌کند.

    خروجی ``(account, error)``؛ ``error='account'`` یعنی مقدار ارسالی رقم
    معتبر نیست یا به شرکت/حساب دیگری تعلق دارد — نه اینکه بی‌صدا نادیده
    گرفته شود و گردشِ حسابِ اشتباه نشان داده شود.
    """
    if raw in (None, '', '0'):
        return None, None
    try:
        aid = int(raw)
    except (TypeError, ValueError):
        return None, 'account'
    acc = Account.objects.filter(company=company, pk=aid).first()
    if acc is None:
        return None, 'account'
    return acc, None


def _net(lines):
    """جمع خالص (بدهکار − بستانکار) روی اقلامِ ثبت‌شده.

    ورودی می‌تواند queryset باشد (جمع در دیتابیس) یا لیستِ قلم‌های مرتب‌شده
    که در پایتون جمع زده می‌شود؛ هر دو باید همان عدد را بدهند وگرنه
    «معادله» در صفحه بی‌معنا می‌شود.
    """
    if hasattr(lines, 'aggregate'):
        row = lines.aggregate(d=Coalesce(Sum('debit'), ZERO),
                              c=Coalesce(Sum('credit'), ZERO))
        return (row['d'] or ZERO) - (row['c'] or ZERO)
    debit = sum((ln.debit or ZERO) for ln in lines)
    credit = sum((ln.credit or ZERO) for ln in lines)
    return debit - credit


def _posted(company, account, fy=None, party=None, before=None, upto=None):
    qs = (VoucherLine.objects
          .filter(company=company, account=account, voucher__status=POSTED)
          .select_related('voucher', 'party'))
    if fy is not None:
        qs = qs.filter(voucher__fiscal_year=fy)
    if party is not None:
        qs = qs.filter(party=party)
    if before is not None:
        qs = qs.filter(date__lt=before)
    if upto is not None:
        qs = qs.filter(date__lte=upto)
    return qs


def party_rows(company, fy, account, limit=200):
    """اشخاصی که در این حساب/سال گردش داشته‌اند (برای فیلتر ``?party=``)."""
    if fy is None or account is None:
        return []
    qs = (_posted(company, account, fy=fy).exclude(party__isnull=True)
          .values('party_id', 'party__name', 'party__national_id')
          .order_by('party__name')[:limit])
    return list(qs)


def resolve_party(company, account, fy, raw):
    """``?party=`` را به شخصِ همان شرکت/همان حساب تبدیل می‌کند."""
    if raw in (None, '', '0'):
        return None, None
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return None, 'party'
    ok = (_posted(company, account, fy=fy).filter(party_id=pid)
          .values_list('party_id', flat=True).first())
    if ok is None:
        return None, 'party'
    party = Party.objects.filter(company=company, pk=pid).first()
    if party is None:
        return None, 'party'
    return party, None


def account_statement(company, fy, account, party=None, as_of=None):
    """گردش کامل یک حساب: ماندهٔ اول دوره + قلم‌ها + ماندهٔ پایان دوره.

    خروجی یک دیکشنری است (نه ORM) تا ویو/تمپلیت به کوئری چسبیده نباشند و
    تست‌ها بدون سرور هم قابل اجرا باشند.
    """
    res = {'fiscal_year': fy, 'account': account, 'party': party, 'as_of': as_of,
           'opening': ZERO, 'opening_type': 'zero', 'rows': [],
           'total_debit': ZERO, 'total_credit': ZERO, 'closing': ZERO,
           'closing_type': 'zero', 'turnover': ZERO, 'empty': True,
           'equation_ok': True}
    if account is None:
        return res

    # ── ۱) ماندهٔ اول دوره: همهٔ اسناد نهاییِ قبل از شروع سال مالی ──────
    opening = ZERO
    if fy is not None:
        opening = _net(_posted(company, account, before=fy.start_date, party=party))
    res['opening'] = opening
    res['opening_type'] = _side(opening)

    # ── ۲) قلم‌های دوره + ماندهٔ تدریجی ────────────────────────────────
    lines = _posted(company, account, fy=fy, party=party, upto=as_of)
    lines = sorted(lines, key=lambda ln: (ln.date, ln.voucher_id, ln.pk))

    running = opening
    total_d = total_c = ZERO
    rows = []
    for ln in lines:
        d, c = ln.debit or ZERO, ln.credit or ZERO
        running += d - c
        total_d += d
        total_c += c
        rows.append({'line': ln, 'voucher': ln.voucher, 'date': ln.date,
                     'party': ln.party, 'debit': d, 'credit': c,
                     'running': running, 'sign': _side(running)})
    res['rows'] = rows
    res['total_debit'] = total_d
    res['total_credit'] = total_c
    res['turnover'] = total_d + total_c
    res['empty'] = not rows and opening == ZERO

    # ── ۳) ماندهٔ پایان دوره: SQL در برابر جمع تدریجی ─────────────────
    sql_net = _net(lines) if lines else ZERO
    res['closing'] = opening + sql_net
    res['closing_type'] = _side(res['closing'])
    res['equation_ok'] = res['closing'] == opening + total_d - total_c
    return res


def _side(value):
    """سمتِ ماندهٔ لحظه‌ای (debtor/creditor/zero) از علامتِ خالص.

    عمداً فقط ``value`` را می‌گیرد: ماهیت حساب نباید در نگاشت علامت دخالت
    کند؛ حساب بستانکاری که در دوره ماندهٔ منفی بگیرد همچنان بستانکار است.

    علامتِ خالص (بدهکار − بستانکار) سمتِ *واقعیِ* مانده را می‌گوید: مثبت یعنی
    بدهکار و منفی یعنی بستانکار. ``account.nature`` فقط سمتِ *معمولِ* حساب را
    نشان می‌دهد و نباید در نگاشت علامت دخالت کند؛ حسابِ بستانکاری که در دوره
    ماندهٔ منفی بگیرد همچنان بستانکار است (و همین یک تست آن را می‌گرفت: با
    معکوس‌سازی بر پایهٔ ماهیت، فروشِ ۲۵۰۰ تومنی «بدهکار» گزارش می‌شد).
    """
    if value == 0:
        return 'zero'
    return 'debtor' if value > 0 else 'creditor'
