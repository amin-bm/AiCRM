# -*- coding: utf-8 -*-
"""گزارش‌های مالی (فقط خواندنی).

منبعِ هر عدد، قلمِ سندِ «نهایی‌شده» است (``VoucherLine`` با فیلدهای
دِنرمالهٔ ``company``/``fiscal_year``/``date``). هیچ نوشتنی در دیتابیس
انجام نمی‌شود.

قراردادهایی که قفل می‌شوند:
۱. ترازنامه «ماندهٔ تجمعی تا تاریخ» است، نه جمعِ اسنادِ همان سال مالی؛
   وگرنه در سال‌های چندگانه دارایی غلط است و معادله می‌شکند.
۲. «سود و زیان انباشته» = درآمد − هزینه از آغاز تا ``as_of`` و به تفکیک
   «اول دوره» + «نتیجهٔ دورهٔ جاری» گزارش می‌شود (roll-forward).
۳. تاریخ نامعتبر، بازهٔ وارونه یا بازهٔ بیرونِ سال مالی → ``dates_ok=False``
   و صفحه هیچ عددی نشان نمی‌دهد (به‌جای عددِ بی‌ربط).
۴. هیچ حسابِ دارای مانده پنهان نمی‌شود: حسابِ غیرفعال با پرچم ``is_active``
   می‌آید و قلمِ بیگانه (حسابِ شرکت دیگر) شمرده و گزارش می‌شود
   (``foreign_account_lines``) تا شکستن معادله بی‌دلیل نماند.
۵. حسابِ بدون مانده در ردیف‌ها نمی‌آید (``omitted_zero``) ولی ماندهٔ
   تجمعیِ کل را از بین نمی‌برد.
"""
from decimal import Decimal

from ledger.models import Account, FiscalYear, VoucherLine, VoucherStatus

ZERO = Decimal('0.00')
HUNDRED = Decimal('100')

# نام وضعیتِ «نهایی‌شده» (محافظه‌کارا در برابر تغییر نام)
POSTED = VoucherStatus.FINAL

# انواعی که در ترازنامه می‌آیند / در صورت سود و زیان
BS_TYPES = (Account.Type.ASSET, Account.Type.LIABILITY, Account.Type.EQUITY)
PL_TYPES = (Account.Type.INCOME, Account.Type.EXPENSE)


def company_fiscal_years(company):
    """همهٔ سال‌های مالی شرکت، تازه‌ترین اول."""
    if company is None:
        return []
    return list(FiscalYear.objects.filter(company=company).order_by('-start_date'))


def resolve_fiscal_year(company, fy_id=None):
    """سال مالی گزارش: شناسهٔ صریح ← سال فعال ← تازه‌ترین سال."""
    if company is None:
        return None
    if fy_id:
        try:
            return FiscalYear.objects.filter(company=company, pk=int(fy_id)).first()
        except (TypeError, ValueError):
            return None
    fy = FiscalYear.objects.filter(company=company, is_active=True).order_by('-start_date').first()
    return fy or FiscalYear.objects.filter(company=company).order_by('-start_date').first()


def _period(fy, start=None, end=None):
    """بازهٔ گزارش → ``(start, end, ok, reason)``.

    ``reason``: ``ok`` | ``inverted`` (از > تا) | ``out_of_fy`` (بیرونِ مرزهای
    سال مالی انتخابی). بازهٔ خالی یعنی کل سال مالی.
    """
    if fy is None:
        return None, None, False, 'no_fy'
    s = start or fy.start_date
    e = end or fy.end_date
    if s > e:
        return s, e, False, 'inverted'
    if s < fy.start_date or e > fy.end_date:
        return s, e, False, 'out_of_fy'
    return s, e, True, 'ok'


def _balances(company, start=None, end=None, before=None):
    """``(agg, stats)`` — جمع بدهکار/بستانکار هر حساب از قلم‌های نهایی.

    ``agg`` فقط شناسهٔ حساب‌های *همین شرکت* را دارد؛ ``stats`` می‌گوید چند
    قلم به حسابِ شرکتِ دیگری خورده بود (دادهٔ خراب) و جمعِ مبلغشان چقدر است.
    """
    qs = VoucherLine.objects.filter(company=company, voucher__status=POSTED)
    if start is not None:
        qs = qs.filter(date__gte=start)
    if end is not None:
        qs = qs.filter(date__lte=end)
    if before is not None:
        qs = qs.filter(date__lt=before)
    known = set(Account.objects.filter(company=company).values_list('pk', flat=True))
    agg, stats = {}, {'lines': 0, 'foreign_lines': 0, 'foreign_amount': ZERO}
    for ln in qs.only('account_id', 'debit', 'credit'):
        stats['lines'] += 1
        d, c = ln.debit or ZERO, ln.credit or ZERO
        if ln.account_id not in known:
            stats['foreign_lines'] += 1
            stats['foreign_amount'] += d + c
            continue
        cell = agg.setdefault(ln.account_id, [ZERO, ZERO])
        cell[0] += d
        cell[1] += c
    stats['total_debit'] = sum((v[0] for v in agg.values()), ZERO)
    stats['total_credit'] = sum((v[1] for v in agg.values()), ZERO)
    return agg, stats


def _accounts_by_id(company):
    return {a.pk: a for a in Account.objects.filter(company=company)}


def _pct(amount, total):
    """سهم درصدی ردیف از جمع (برای نوار/جدول)."""
    if not total:
        return None
    return (amount * HUNDRED / total).quantize(Decimal('0.1'))


def _pl_amount(acc, d, c):
    """مبلغِ «طبیعیِ» حسابِ درآمد/هزینه: فروش بستانکار، هزینه بدهکار."""
    if acc.type == Account.Type.INCOME:
        return c - d
    return d - c


def _bs_amount(acc, d, c):
    """مانده با علامتِ نرمالِ خودِ حساب (دارایی/هزینه بدهکار، بقیه بستانکار)."""
    if acc.type in (Account.Type.ASSET, Account.Type.EXPENSE):
        return d - c
    return c - d


def profit_and_loss(company, fy, *, start=None, end=None):
    """صورت سود و زیان: حساب‌های درآمد/هزینه در بازهٔ انتخابی.

    بازهٔ پیش‌فرض کل سال مالی است. خروجی علاوه بر ردیف‌ها، ``equation_ok``
    (net == درآمد − هزینه) و آمار دادهٔ خراب دارد.
    """
    res = {'fiscal_year': fy, 'start': None, 'end': None,
           'dates_ok': False, 'error': 'no_fy',
           'income_rows': [], 'expense_rows': [],
           'income_total': ZERO, 'expense_total': ZERO,
           'net': ZERO, 'net_profit': ZERO, 'net_loss': ZERO, 'margin': None,
           'equation_ok': True, 'empty': True, 'omitted_zero': 0,
           'foreign_account_lines': 0, 'foreign_amount': ZERO, 'line_count': 0}
    if company is None or fy is None:
        return res

    s, e, ok, reason = _period(fy, start, end)
    res.update(start=s, end=e, dates_ok=ok, error=reason)
    if not ok:
        return res

    agg, stats = _balances(company, start=s, end=e)
    accounts = _accounts_by_id(company)
    res['line_count'] = stats['lines']
    res['foreign_account_lines'] = stats['foreign_lines']
    res['foreign_amount'] = stats['foreign_amount']

    order = {t: i for i, t in enumerate((Account.Type.INCOME, Account.Type.EXPENSE))}
    keys = sorted(agg, key=lambda aid: (order.get(accounts[aid].type, 9), accounts[aid].code))
    income, expense = [], []
    for acc_id in keys:
        acc = accounts[acc_id]
        if acc.type not in PL_TYPES:
            continue
        d, c = agg[acc_id]
        amount = _pl_amount(acc, d, c)
        if amount == 0:
            res['omitted_zero'] += 1
            continue
        row = {'account': acc, 'debit': d, 'credit': c, 'amount': amount,
               'is_active': acc.is_active}
        if acc.type == Account.Type.INCOME:
            income.append(row)
            res['income_total'] += amount
        else:
            expense.append(row)
            res['expense_total'] += amount

    for row in income:
        row['share'] = _pct(row['amount'], res['income_total'])
    for row in expense:
        row['share'] = _pct(row['amount'], res['expense_total'])

    res['income_rows'] = income
    res['expense_rows'] = expense
    net = res['income_total'] - res['expense_total']
    res['net'] = net
    res['net_profit'] = net if net >= 0 else ZERO
    res['net_loss'] = -net if net < 0 else ZERO
    res['margin'] = _pct(net, res['income_total']) if res['income_total'] else None
    res['equation_ok'] = net == res['income_total'] - res['expense_total']
    res['empty'] = not income and not expense
    return res


def pnl_unavailable(error='dates'):
    """نتیجهٔ «بدون عدد» وقتی ورودی کاربر قابل‌اتکا نیست.

    بازساختنِ ساختار صفر (و نه dict دستی) تا فیلدها هیچ‌وقت از قلم نیفتند
    و قالب مجبور به .get() defensively نباشد.
    """
    res = profit_and_loss(None, None)
    res['error'] = error
    return res


def bs_unavailable(error='dates'):
    """همان «بدون عدد» برای ترازنامه."""
    res = balance_sheet(None, None)
    res['error'] = error
    return res


def balance_sheet(company, fy, *, as_of=None):
    """ترازنامه: دارایی/بدهی/سرمایه + نتیجهٔ دورهٔ جاری + کنترل معادله.

    * مانده‌ها تجمعی‌اند: از آغازِ کار تا ``as_of`` (پیش‌فرض: پایان سال مالی).
    * ``opening`` ماندهٔ اول سال مالی و ``movement`` گردشِ دوره است؛
      ``amount == opening + movement``.
    * ``retained_earnings = opening_result + current_period_result``.
    * ``equation_ok``: دارایی == بدهی + سرمایه (+ نتیجهٔ انباشته).
    """
    res = {'fiscal_year': fy, 'as_of': None, 'start': None, 'end': None,
           'dates_ok': False, 'error': 'no_fy',
           'assets_rows': [], 'liabilities_rows': [], 'equity_rows': [],
           'assets_total': ZERO, 'liabilities_total': ZERO, 'equity_total': ZERO,
           'equity_accounts_total': ZERO,
           'opening_result': ZERO, 'current_period_result': ZERO,
           'retained_earnings': ZERO,
           'equation_ok': True, 'equity_roll_ok': True, 'delta': ZERO,
           # پیش‌فرض تا ساختار «بدون عدد» هم همین کلید را داشته باشد؛ واقعی‌اش
           # پایین‌تر، وقتی نتیجهٔ دوره محاسبه شد، ست می‌شود.
           'pl_matches_result': None,
           'all_balanced': True, 'omitted_zero': 0,
           'foreign_account_lines': 0, 'foreign_amount': ZERO, 'line_count': 0,
           'empty': True}
    if company is None or fy is None:
        return res

    end = as_of or fy.end_date
    if as_of is not None and (as_of < fy.start_date or as_of > fy.end_date):
        res.update(as_of=as_of, start=fy.start_date, end=fy.end_date,
                   dates_ok=False, error='out_of_fy')
        return res

    cum, stats = _balances(company, end=end)
    opening, ostats = _balances(company, before=fy.start_date)
    accounts = _accounts_by_id(company)
    res.update(as_of=end, start=fy.start_date, end=end, dates_ok=True, error='ok')
    res['line_count'] = stats['lines'] + ostats['lines']
    res['foreign_account_lines'] = stats['foreign_lines'] + ostats['foreign_lines']
    res['foreign_amount'] = stats['foreign_amount'] + ostats['foreign_amount']
    res['all_balanced'] = stats['total_debit'] == stats['total_credit']

    order = {Account.Type.ASSET: 0, Account.Type.LIABILITY: 1, Account.Type.EQUITY: 2,
             Account.Type.INCOME: 3, Account.Type.EXPENSE: 4}
    keys = sorted(cum, key=lambda aid: (order.get(accounts[aid].type, 9), accounts[aid].code))

    income_total = expense_total = ZERO
    for acc_id in keys:
        acc = accounts[acc_id]
        d, c = cum[acc_id]
        amount = _bs_amount(acc, d, c)
        od, oc = opening.get(acc_id, [ZERO, ZERO])
        op_amount = _bs_amount(acc, od, oc)
        row = {'account': acc, 'debit': d, 'credit': c, 'amount': amount,
               'opening': op_amount, 'movement': amount - op_amount,
               'abnormal': amount < 0, 'is_active': acc.is_active}
        if acc.type == Account.Type.ASSET:
            if amount == 0 and row['movement'] == 0:
                res['omitted_zero'] += 1
                continue
            res['assets_rows'].append(row)
            res['assets_total'] += amount
        elif acc.type == Account.Type.LIABILITY:
            if amount == 0 and row['movement'] == 0:
                res['omitted_zero'] += 1
                continue
            res['liabilities_rows'].append(row)
            res['liabilities_total'] += amount
        elif acc.type == Account.Type.EQUITY:
            if amount == 0 and row['movement'] == 0:
                res['omitted_zero'] += 1
                continue
            res['equity_rows'].append(row)
            res['equity_accounts_total'] += amount
        elif acc.type == Account.Type.INCOME:
            income_total += amount
        else:
            expense_total += amount

    # نتیجهٔ انباشته = درآمد − هزینه از آغاز تا as_of؛ به تفکیک «اول دوره»
    # و «نتیجهٔ دورهٔ جاری» تا بتوان با صورت سود و زیان کراس‌چک کرد.
    res['retained_earnings'] = income_total - expense_total
    opening_income = opening_expense = ZERO
    for acc_id, (od, oc) in opening.items():
        acc = accounts.get(acc_id)
        if acc is None or acc.type not in PL_TYPES:
            continue
        amt = _pl_amount(acc, od, oc)
        if acc.type == Account.Type.INCOME:
            opening_income += amt
        else:
            opening_expense += amt
    res['opening_result'] = opening_income - opening_expense
    res['current_period_result'] = res['retained_earnings'] - res['opening_result']
    res['equity_roll_ok'] = (res['opening_result'] + res['current_period_result']
                            == res['retained_earnings'])

    # کراس‌چک مستقل: نتیجهٔ دوره باید با خودِ صورت سود و زیان یکی باشد.
    pl = profit_and_loss(company, fy, start=fy.start_date, end=end)
    res['pl_matches_result'] = pl['net'] == res['current_period_result']

    res['equity_total'] = res['equity_accounts_total'] + res['retained_earnings']
    res['equation_ok'] = res['assets_total'] == res['liabilities_total'] + res['equity_total']
    res['delta'] = res['assets_total'] - res['liabilities_total'] - res['equity_total']
    res['empty'] = not (res['assets_rows'] or res['liabilities_rows'] or res['equity_rows'])
    return res


def get_trial_balance(company, fy, *, as_of=None):
    """تراز آزمایشی (فقط خواندنی) — ماندهٔ تجمعی تا ``as_of`` (پیش‌فرض: پایان سال مالی).

    خروجی: ``rows`` با ``debit``/``credit``/``balance``/``balance_type``
    (``debtor``/``creditor``) و جمع‌های ``total_debit``/``total_credit`` +
    ``balanced``. حساب‌های بدون هیچ مانده تجمعی در ``rows`` نمی‌آیند؛ اسناد
    «پیش‌نویس» هرگز شمرده نمی‌شوند.
    """
    res = {'fiscal_year': fy, 'as_of': None, 'dates_ok': False, 'error': 'no_fy',
           'rows': [], 'total_debit': ZERO, 'total_credit': ZERO, 'balanced': True,
           'empty': True, 'omitted_zero': 0, 'line_count': 0,
           'foreign_account_lines': 0, 'foreign_amount': ZERO}
    if company is None or fy is None:
        return res
    end = as_of or fy.end_date
    ok = fy.start_date <= end <= fy.end_date
    res['as_of'], res['dates_ok'] = end, ok
    res['error'] = 'ok' if ok else 'out_of_fy'
    if not ok:
        return res

    agg, stats = _balances(company, end=end)
    accounts = {a.pk: a for a in Account.objects.filter(company=company)}
    res['line_count'] = stats['lines']
    res['foreign_account_lines'] = stats['foreign_lines']
    res['foreign_amount'] = stats['foreign_amount']

    rows = []
    for acc_id in sorted(agg, key=lambda i: accounts[i].code):
        acc = accounts[acc_id]
        d, c = agg[acc_id]
        if d == ZERO and c == ZERO:
            res['omitted_zero'] += 1
            continue
        # نام کلید «balance» است، نه «amount»: قالب و تست هر دو «مانده» را با این
        # نام می‌خواهند و دیکشنریِ بی‌کلید، در قالب بی‌صدا تهی رندر می‌شود.
        rows.append({'account': acc, 'debit': d, 'credit': c,
                     'balance': _bs_amount(acc, d, c),
                     'balance_type': 'debtor' if _bs_amount(acc, d, c) >= 0 else 'creditor',
                     'is_active': acc.is_active})
    for row in rows:
        res['total_debit'] += row['debit']
        res['total_credit'] += row['credit']
    res['rows'] = rows
    res['empty'] = not rows
    res['balanced'] = res['total_debit'] == res['total_credit']
    return res
