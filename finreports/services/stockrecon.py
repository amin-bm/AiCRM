# -*- coding: utf-8 -*-
"""مغایرت‌گیری ماندهٔ انبار با دفتر — فاز M6.

یک سؤال، یک پاسخ: «آیا ارزش ریالی موجودی انبار (``StockBalance``) با ماندهٔ
حساب‌های موجودی‌کالا در دفتر (جمع قلم‌های سند FINAL) برابر است؟»

قراردادهای این ماژول:

1. فقط **خواندنی** است: سند نمی‌سازد، موجودی را تغییر نمی‌دهد، هیچ نوشتنی
   جز خودکارسازی ردیف ``InventorySetting`` (که بقیهٔ کدبیس هم می‌کند) ندارد.
   سندِ تسویهٔ مانده کارِ لایهٔ Service انبار است، نه گزارش‌ها.
2. وابستگی یک‌طرفه: ``finreports → inventory + ledger``. برگشتش ممنوع است
   چون ``inventory`` خودش به ``ledger`` وابسته است و چرخه می‌سازد.
3. قاعدهٔ انتساب حساب **دقیقاً** مثل ``inventory.services.posting._accounts`` است:
   ``product.inventory_account`` وگرنه ``InventorySetting.inventory_account``.
   ``Warehouse.account`` («حساب خاص انبار») فقط ردیف اطلاعاتی می‌گیرد و در
   انتساب موجودی نقش ندارد؛ چون سندِ خودکار انبار هرگز از آن استفاده نمی‌کند.

چراغ‌های راهنمای اختلاف (همه به ریال):

``gap``         = ارزش انبار − ماندهٔ دفتر
``unposted``    = اثر تراکنش‌هایی که هنوز سند حسابداری ندارند (``voucher=NULL``)
``unexplained`` = gap − unposted  ← بخشی که هیچ توضیح آماده‌ای ندارد و باید
                  ریشه‌یابی شود (قیمت متفاوت، سند دستی، سند برگشت‌خورده و …)
``unassigned``  = ارزش موجودی که به هیچ حسابی وصل نشده (تنظیم‌ها خالی است)

اگر ``unexplained`` صفر باشد، مغایرت «توضیح‌دار» است؛ یعنی انبار کالای ورودی/خروجی
داشته که سندش صادر نشده. اگر ``unexplained`` غیرصفر باشد، یعنی انبار و دفتر
دربارهٔ **قیمت** یا **اتفاقِ رویداد** با هم اختلاف نظر دارند.
"""
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.utils import timezone

from inventory.models import (InventorySetting, Product, StockBalance,
                              StockMovement, Warehouse)
from inventory.services.stock import get_settings, is_inbound
from ledger.models import Account, VoucherLine, VoucherStatus

ZERO = Decimal('0')

#: فیلدهای پولی که با مجوز ``stock.value`` پنهان می‌شوند.
MONEY_FIELDS = ('stock_value', 'ledger_balance', 'gap', 'unposted',
                'unexplained', 'value', 'qty_value')


def _num(value):
    """هر مقدار None یا خالی را صفرِ اعشاری می‌کند (جمع‌های پولی امن بمانند)."""
    if value is None or value == '':
        return ZERO
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return value


def _settings_account(settings):
    """حساب پیش‌فرضِ موجودی کالا از تنظیمات انبارداری."""
    return getattr(settings, 'inventory_account_id', None)


def _account_of(settings, product):
    """حسابِ موجودی یک کالا — همان قاعدهٔ ``posting._accounts``."""
    account_id = getattr(product, 'inventory_account_id', None)
    return account_id or _settings_account(settings)


def inventory_accounts(company):
    """حساب‌هایی که بایستی ارزش انبار را حمل کنند (به‌ترتیب کد).

    اجتماع سه منبع: حساب پیش‌فرض تنظیمات، حساب‌های خاص کالا، و «حساب خاص انبار».
    """
    settings = get_settings(company)
    ids = set()
    default_id = _settings_account(settings)
    if default_id:
        ids.add(default_id)
    ids.update(
        Product.objects.filter(company=company, inventory_account__isnull=False)
        .values_list('inventory_account_id', flat=True)
    )
    ids.update(
        Warehouse.objects.filter(company=company, account__isnull=False)
        .values_list('account_id', flat=True)
    )
    if not ids:
        return []
    return list(Account.objects.filter(company=company, pk__in=ids)
                .select_related('company').order_by('code'))


def _blank(value):
    """پنهان‌سازی پول برای کاربری که مجوز دیدن مبلغ (``stock.value``) ندارد."""
    return None


def _apply_money_blanking(result):
    for row in result['accounts'] + result['by_product'] + result['warehouses']:
        for field in MONEY_FIELDS:
            if field in row:
                row[field] = _blank(row[field])
    for key, value in list(result['totals'].items()):
        if key in ('stock', 'ledger', 'gap', 'unposted', 'unexplained',
                   'unassigned'):
            result['totals'][key] = _blank(value)
    result['money_visible'] = False
    return result


def reconcile(company, *, include_empty=True, show_value=True):
    """ماندهٔ انبار ↔ ماندهٔ دفتر، به تفکیک حسابِ موجودی کالا.

    خروجی: dict با ``accounts`` (ردیف به‌ازای هر حساب)، ``totals``، ``by_product``
    و ``warehouses`` (جدول علّت‌یابی) و ``generated_at``.

    - ``include_empty=False`` ردیف‌های بی‌مانده در هر دو طرف را حذف می‌کند.
    - ``show_value=False`` همهٔ مبالغ را ``None`` می‌کند (بدون مجوز ``stock.value``).
    """
    settings = get_settings(company)
    accounts = inventory_accounts(company)

    # ── ۱) سمت انبار: ارزش موجودی به تفکیک حسابِ انتساب‌یافته ──────────
    stock = defaultdict(lambda: ZERO)      # account_id (یا None) → ارزش
    wh_stock = {}                          # warehouse_id → dict
    prod_stock = {}                        # product_id → Decimal
    prod_name = {}

    for balance in (StockBalance.objects
                    .filter(company=company)  # ماندهٔ صفر هم می‌آید؛ بی‌ضرر است
                    .select_related('product', 'warehouse')):
        account_id = _account_of(settings, balance.product)
        value = _num(balance.value)
        qty = _num(balance.qty)
        stock[account_id] += value
        prod_stock[balance.product_id] = prod_stock.get(balance.product_id, ZERO) + value
        prod_name[balance.product_id] = balance.product.name
        row = wh_stock.setdefault(
            balance.warehouse_id,
            {'warehouse': balance.warehouse, 'qty': ZERO, 'value': ZERO,
             'unposted_count': 0, 'unposted': ZERO, 'unexplained': ZERO})
        row['qty'] += qty
        row['value'] += value

    # ── ۲) تراکنش‌های بی‌سند: علّتِ اصلیِ اختلاف ────────────────────────
    unposted = defaultdict(lambda: {'count': 0, 'effect': ZERO})
    prod_unposted = defaultdict(lambda: {'count': 0, 'effect': ZERO, 'name': ''})
    unknown_types = 0

    for movement in (StockMovement.objects
                     .filter(company=company, voucher__isnull=True)
                     .select_related('product', 'warehouse')):
        try:
            inbound = is_inbound(movement.movement_type)
        except ValidationError:
            # نوع ناشناخته نباید کل گزارش را بیندازد؛ شمارش می‌شود و رد می‌شود.
            unknown_types += 1
            continue
        effect = _num(movement.value) if inbound else -_num(movement.value)
        account_id = _account_of(settings, movement.product)
        unposted[account_id]['count'] += 1
        unposted[account_id]['effect'] += effect
        prod_unposted[movement.product_id]['count'] += 1
        prod_unposted[movement.product_id]['effect'] += effect
        prod_unposted[movement.product_id]['name'] = movement.product.name
        wh_row = wh_stock.setdefault(
            movement.warehouse_id,
            {'warehouse': movement.warehouse, 'qty': ZERO, 'value': ZERO,
             'unposted_count': 0, 'unposted': ZERO, 'unexplained': ZERO})
        wh_row['unposted_count'] += 1
        wh_row['unposted'] += effect

    # ── ۲‌ب) شمارش کل تراکنش‌های هر حساب (سنددار + بی‌سند) ─────────────
    # برای اینکه کاربر بداند «چند تراکنش» کل این حساب بوده و چند تای آن سند دارد.
    prod_account = dict(
        Product.objects.filter(company=company)
        .values_list('pk', 'inventory_account_id'))
    movements = defaultdict(int)
    default_id = _settings_account(settings)
    for row in (StockMovement.objects.filter(company=company)
                .values('product_id').annotate(n=Count('id'))):
        account_id = prod_account.get(row['product_id']) or default_id
        movements[account_id] += row['n']

    # ── ۳) سمت دفتر: ماندهٔ قلم‌های FINAL روی همان حساب‌ها ──────────────
    account_ids = [account.pk for account in accounts]
    ledger = defaultdict(lambda: ZERO)
    if account_ids:
        for row in (VoucherLine.objects
                    .filter(company_id=company.pk,
                            voucher__status=VoucherStatus.FINAL,
                            account_id__in=account_ids)
                    .values('account_id')
                    .annotate(debit=Sum('debit'), credit=Sum('credit'))):
            ledger[row['account_id']] = _num(row['debit']) - _num(row['credit'])

    # ── ۴) ساختن ردیف‌ها ───────────────────────────────────────────────
    rows = []
    for account in accounts:
        stock_value = stock.get(account.pk, ZERO)
        ledger_balance = ledger.get(account.pk, ZERO)
        effect = unposted.get(account.pk, {'count': 0, 'effect': ZERO})
        rows.append(_row(account=account, stock_value=stock_value,
                         ledger_balance=ledger_balance,
                         unposted_count=effect['count'], unposted=effect['effect'],
                         movements=movements.get(account.pk, 0)))

    # ارزش موجودیِ بی‌حساب: نه ردیف است نه حساب، ولی پنهان نمی‌شود.
    unassigned = stock.get(None, ZERO)
    if unassigned:
        rows.append(_row(account=None, stock_value=unassigned,
                         ledger_balance=ZERO,
                         unposted_count=unposted.get(None, {}).get('count', 0),
                         unposted=unposted.get(None, {}).get('effect', ZERO),
                         movements=movements.get(None, 0)))

    if not include_empty:
        rows = [row for row in rows
                if row['stock_value'] or row['ledger_balance'] or row['has_diff']]

    totals = {
        'stock': sum((row['stock_value'] for row in rows), ZERO),
        'ledger': sum((row['ledger_balance'] for row in rows), ZERO),
        'unposted': sum((row['unposted'] for row in rows), ZERO),
        'unassigned': unassigned,
        'unposted_count': sum(row['unposted_count'] for row in rows),
        'movements': sum(row['movements'] for row in rows),
        'unknown_movement_types': unknown_types,
    }
    totals['gap'] = totals['stock'] - totals['ledger']
    totals['unexplained'] = totals['gap'] - totals['unposted']
    totals['balanced'] = (totals['gap'] == ZERO and not unassigned)
    totals['has_diff'] = not totals['balanced']

    # ── ۵) جدول‌های علّت‌یابی ───────────────────────────────────────────
    by_product = []
    for product_id, info in prod_unposted.items():
        by_product.append({
            'product_id': product_id,
            'name': prod_name.get(product_id, info['name']),
            'stock_value': prod_stock.get(product_id, ZERO),
            'unposted': info['effect'],
            'unposted_count': info['count'],
        })
    by_product.sort(key=lambda item: abs(item['unposted']), reverse=True)

    warehouses = []
    for row in wh_stock.values():
        row['unexplained'] = row['unposted']  # سمت دفتر تفکیک انباری ندارد
        warehouses.append(row)
    warehouses.sort(key=lambda item: item['unexplained'], reverse=True)

    result = {
        'accounts': rows,
        'totals': totals,
        'by_product': by_product,
        'warehouses': warehouses,
        'settings': {
            'inventory_account': getattr(settings, 'inventory_account', None),
            'costing_method': getattr(settings, 'costing_method', ''),
            'default_account_configured': bool(_settings_account(settings)),
        },
        'money_visible': bool(show_value),
        'generated_at': timezone.now(),
    }
    if not show_value:
        return _apply_money_blanking(result)
    return result


def _row(*, account, stock_value, ledger_balance, unposted_count, unposted,
         movements=0):
    """یک ردیف از جدول اصلی مغایرت‌گیری."""
    gap = stock_value - ledger_balance
    return {
        'account': account,
        'code': account.code if account else '',
        'name': account.name if account else 'بدون حسابِ موجودی',
        'stock_value': stock_value,
        'ledger_balance': ledger_balance,
        'gap': gap,
        'unposted': unposted,
        'unposted_count': unposted_count,
        'movements': movements,
        'unexplained': gap - unposted,
        'balanced': gap == ZERO,
        'has_diff': gap != ZERO,
    }
