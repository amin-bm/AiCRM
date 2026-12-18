# -*- coding: utf-8 -*-
"""گزارش «ارزش ریالی موجودی» برای پنل حسابداری.

منبع حقیقت همان ``StockBalance`` است (ماندهٔ مشتق‌شده از ``StockMovement``)؛
این ماژول هیچ موجودی را دوباره محاسبه نمی‌کند، فقط روی مانده‌های ثبت‌شده
جمع می‌زند و به تفکیک کالا/انبار می‌نشاند.

دو قاعدهٔ دسترسی که عمداً از هم جدا هستند:

- دروازهٔ ورود به گزارش: مجوز حسابداری ``report.view`` (در View چک می‌شود).
- دیدن *ستون‌های ریالی*: مجوز انبارداری ``stock.value``. کاربر بدون آن
  مقادیر (تعداد/واحد) را می‌بیند ولی هیچ رقم ریالی هرگز در پاسخ سرور
  ساخته نمی‌شود؛ پنهان‌کاری با CSS انجام نمی‌شود.

«محدودهٔ انبار» (``WarehouseStaff``) عمداً اعمال نمی‌شود: آن قاعده متعلق به
پنل انبارداری است و حسابدار معمولاً سطر ``WarehouseStaff`` ندارد؛ اگر اینجا
اعمال می‌شد گزارش برای همهٔ حسابداران خالی می‌ماند. فیلتر ``warehouse``
همیشه روی شرکت فعلی اعتبارسنجی می‌شود (جلوگیری از نشتی بین‌شرکتی).
"""
from decimal import Decimal

from inventory.models import Warehouse
from inventory.services import stock as stocksvc

ZERO = Decimal('0')


def warehouses(company):
    """انبارهای فعال شرکت — برای فیلتر گزارش."""
    return Warehouse.objects.filter(company=company, is_active=True).order_by('name')


def resolve_warehouse(company, raw):
    """``?warehouse=`` را به انبارِ همان شرکت تبدیل می‌کند.

    خروجی ``(warehouse, error)``؛ ``error='warehouse'`` یعنی مقدار ارسالی
    رقم معتبر نیست یا به شرکت دیگری تعلق دارد (نه اینکه بی‌صدا نادیده
    گرفته شود و عددی که کاربر انتظار دارد را ندهد).
    """
    if raw in (None, '', '0'):
        return None, None
    try:
        wid = int(raw)
    except (TypeError, ValueError):
        return None, 'warehouse'
    wh = warehouses(company).filter(pk=wid).first()
    if wh is None:
        return None, 'warehouse'
    return wh, None


def stock_value(company, *, warehouse=None, show_value=True):
    """ارزش ریالی موجودی: ردیف‌ها + جمع کل + تفکیک کالا و انبار.

    ``show_value=False`` یعنی مجوز ``stock.value`` نیست؛ آنگاه فیلدهای
    ریالی از خروجی حذف می‌شوند (نه صفر می‌شوند، نه پنهان).
    """
    balances = list(stocksvc.stock_levels(company, warehouse=warehouse))
    balances.sort(key=lambda b: (b.warehouse.name, b.product.name))

    total_qty = ZERO
    total_value = ZERO
    by_product = {}
    by_warehouse = {}
    for b in balances:
        total_qty += b.qty
        total_value += b.value

        p = by_product.get(b.product_id)
        if p is None:
            p = by_product[b.product_id] = {
                'product': b.product, 'unit': b.product.unit,
                'qty': ZERO, 'value': ZERO, 'warehouses': 0,
            }
        p['qty'] += b.qty
        p['value'] += b.value
        p['warehouses'] += 1

        w = by_warehouse.get(b.warehouse_id)
        if w is None:
            w = by_warehouse[b.warehouse_id] = {
                'warehouse': b.warehouse, 'qty': ZERO, 'value': ZERO, 'items': 0,
            }
        w['qty'] += b.qty
        w['value'] += b.value
        w['items'] += 1

    out = {
        'rows': balances,
        'by_product': sorted(by_product.values(), key=lambda r: r['product'].name),
        'by_warehouse': sorted(by_warehouse.values(), key=lambda r: r['warehouse'].name),
        'total_qty': total_qty,
        'item_count': len(balances),
        'product_count': len(by_product),
        'warehouse_count': len(by_warehouse),
        'empty': not balances,
        'show_value': bool(show_value),
    }
    if show_value:
        out['total_value'] = total_value
    return out
