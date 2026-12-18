# -*- coding: utf-8 -*-
"""گزارش‌های مالی (فقط خواندنی).

همهٔ داده‌ها از اسنادِ «نهایی‌شده» ساخته می‌شود؛ ترازنامه و صورت سود
و زیان از یک منبع مشتق می‌شوند، پس معادلهٔ حسابداری همیشه برقرار است.
هیچ نوشتنی در دیتابیس انجام نمی‌شود.
"""
from decimal import Decimal

from ledger.models import Account, FiscalYear, VoucherLine, VoucherStatus

ZERO = Decimal('0.00')

# نام وضعیتِ «نهایی‌شده» (محافظه‌کارا در برابر تغییر نام)
POSTED = VoucherStatus.FINAL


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


def _posted_lines(company, fy):
    """قلم‌های اسناد نهایی‌شدهٔ شرکت در سال مالی مشخص."""
    return (VoucherLine.objects
            .filter(voucher__company=company, voucher__fiscal_year=fy,
                    voucher__status=POSTED)
            .select_related('account', 'voucher'))


def _aggregate(company, fy, types=None):
    """جمع بدهکار/بستانکار به تفکیک حسابِ قلم‌های نهایی‌شده."""
    qs = _posted_lines(company, fy)
    agg = {}
    for ln in qs:
        d, c = agg.setdefault(ln.account_id, [ZERO, ZERO])
        agg[ln.account_id] = [d + (ln.debit or ZERO), c + (ln.credit or ZERO)]
    return agg


def get_trial_balance(company, fy):
    """تراز آزمایشی: ماندهٔ همهٔ حساب‌های فعال + کنترل توازن."""
    empty = {'fiscal_year': fy, 'rows': [], 'total_debit': ZERO,
             'total_credit': ZERO, 'balanced': True, 'empty': True}
    if fy is None:
        return empty
    agg = _aggregate(company, fy)
    rows, total_d, total_c = [], ZERO, ZERO
    for acc in Account.objects.filter(company=company, is_active=True).order_by('code'):
        d, c = agg.get(acc.pk, [ZERO, ZERO])
        net = d - c
        rows.append({'account': acc, 'debit': d, 'credit': c, 'balance': abs(net),
                     'balance_type': 'debtor' if net > 0 else ('creditor' if net < 0 else 'zero')})
        total_d += d
        total_c += c
    return {'fiscal_year': fy, 'rows': rows, 'total_debit': total_d,
            'total_credit': total_c, 'balanced': total_d == total_c, 'empty': False}


def profit_and_loss(company, fy):
    """صورت سود و زیان: حساب‌های درآمد/هزینه تا پایان سال مالی."""
    res = {'fiscal_year': fy, 'income_rows': [], 'expense_rows': [],
           'income_total': ZERO, 'expense_total': ZERO,
           'net_profit': ZERO, 'net_loss': ZERO, 'empty': fy is None}
    if fy is None:
        return res
    agg = _aggregate(company, fy)
    accounts = Account.objects.filter(
        company=company, is_active=True,
        type__in=[Account.Type.INCOME, Account.Type.EXPENSE]).order_by('type', 'code')
    for acc in accounts:
        d, c = agg.get(acc.pk, [ZERO, ZERO])
        row = {'account': acc, 'debit': d, 'credit': c}
        if acc.type == Account.Type.INCOME:
            row['amount'] = c - d
            res['income_rows'].append(row)
            res['income_total'] += row['amount']
        else:
            row['amount'] = d - c
            res['expense_rows'].append(row)
            res['expense_total'] += row['amount']
    net = res['income_total'] - res['expense_total']
    if net >= 0:
        res['net_profit'] = net
    else:
        res['net_loss'] = -net
    return res


def balance_sheet(company, fy):
    """ترازنامه: دارایی/بدهی/سرمایه + نتیجهٔ دورهٔ جاری + کنترل معادله."""
    res = {'fiscal_year': fy, 'assets_rows': [], 'liabilities_rows': [], 'equity_rows': [],
           'assets_total': ZERO, 'liabilities_total': ZERO, 'equity_total': ZERO,
           'current_period_result': ZERO, 'equation_ok': True, 'empty': fy is None}
    if fy is None:
        return res
    agg = _aggregate(company, fy)
    pnl = profit_and_loss(company, fy)
    res['current_period_result'] = pnl['net_profit'] - pnl['net_loss']
    accounts = Account.objects.filter(
        company=company, is_active=True,
        type__in=[Account.Type.ASSET, Account.Type.LIABILITY, Account.Type.EQUITY]).order_by('type', 'code')
    for acc in accounts:
        d, c = agg.get(acc.pk, [ZERO, ZERO])
        net = d - c
        row = {'account': acc, 'debit': d, 'credit': c}
        if acc.type == Account.Type.ASSET:
            row['amount'] = net
            res['assets_rows'].append(row)
            res['assets_total'] += net
        elif acc.type == Account.Type.LIABILITY:
            row['amount'] = -net
            res['liabilities_rows'].append(row)
            res['liabilities_total'] += -net
        else:
            row['amount'] = -net
            res['equity_rows'].append(row)
            res['equity_total'] += -net
    res['equity_total'] += res['current_period_result']
    res['equation_ok'] = res['assets_total'] == res['liabilities_total'] + res['equity_total']
    return res
