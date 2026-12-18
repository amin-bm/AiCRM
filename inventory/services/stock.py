# -*- coding: utf-8 -*-
"""لایهٔ سرویس موجودی — تمام تغییرات انبار اینجا، اتمیک و شرکت‌ای.

- هر تغییر موجودی = یک تراکنش ``StockMovement`` (حقیقتِ تغییرات، غیرقابل ویرایش).
- ``StockBalance`` نتیجهٔ تجمعی تراکنش‌هاست؛ برای هر (انبار، کالا) یک سطر و
  با ``select_for_update`` قفل می‌شود تا دو تراکنش همزمان، مانده را خراب نکنند.
- بهای خروج: میانگین موزون (پیش‌فرض) یا FIFO (لایه‌های ``FifoLayer``).
- انتقال = دو تراکنش جفت با ``transfer`` مشترک (خروج از مبدأ + ورود به مقصد).
- سند حسابداری (اختیاری): فقط از طریق لایهٔ Service و پس از اعتبارسنجی سند.
"""
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ledger.models import Account, FiscalYear, Voucher
from ledger.services.audit import log_event
from ledger.services.vouchers import create_voucher, finalize_voucher

from ..models import (
    FifoLayer, InventorySetting, StockBalance, StockMovement, StockTransfer, ZERO,
)

MONEY = Decimal('0.01')
COST = Decimal('0.000001')

# جهت تراکنش‌ها — «sales_return_out» در سند طراحی احتمالاً اشتباه تایپی
# بود (برگشت از فروش یعنی ورود کالا به انبار)؛ اینجا جهت‌ها درست‌اند.
INBOUND = frozenset({
    StockMovement.Kind.OPENING,
    StockMovement.Kind.PURCHASE_IN,
    StockMovement.Kind.SALES_RETURN_IN,
    StockMovement.Kind.TRANSFER_IN,
    StockMovement.Kind.ADJUST_IN,
    StockMovement.Kind.RECEIPT_IN,   # رسید انبار (لایهٔ اسناد عملیاتی)
})
OUTBOUND = frozenset({
    StockMovement.Kind.SALES_OUT,
    StockMovement.Kind.PURCHASE_RETURN_OUT,
    StockMovement.Kind.TRANSFER_OUT,
    StockMovement.Kind.ADJUST_OUT,
    StockMovement.Kind.ISSUE_OUT,    # حواله انبار (لایهٔ اسناد عملیاتی)
})


def is_inbound(movement_type):
    """آیا این نوع تراکنش، ورود کالا به انبار است؟"""
    if movement_type in INBOUND:
        return True
    if movement_type in OUTBOUND:
        return False
    raise ValidationError({'movement_type': f'نوع تراکنش ناشناخته: {movement_type}'})


def get_settings(company):
    """تنظیمات انبار شرکت (در صورت نبود، با پیش‌فرض‌ها ساخته می‌شود)."""
    setting, _ = InventorySetting.objects.get_or_create(company=company)
    return setting


def _resolve_warehouse(company, settings, warehouse):
    if warehouse is None:
        warehouse = settings.default_warehouse
        if warehouse is None:
            raise ValidationError(
                {'warehouse': 'انباری مشخص نشد و انبار پیش‌فرض شرکت تنظیم نشده است.'})
    if warehouse.company_id != company.id:
        raise ValidationError({'warehouse': 'انبار متعلق به شرکت دیگری است.'})
    if not warehouse.is_active:
        raise ValidationError({'warehouse': 'انبار غیرفعال است.'})
    return warehouse


def _resolve_product(company, product):
    if product.company_id != company.id:
        raise ValidationError({'product': 'کالا متعلق به شرکت دیگری است.'})
    if not product.track_stock:
        raise ValidationError(
            {'product': f'کالا «{product.name}» ردیابی موجودی ندارد.'})
    return product


def _active_fy(company, date):
    """سال مالی فعال و باز که تاریخ داخل آن است (دورهٔ بسته = ممنوع)."""
    fy = FiscalYear.objects.filter(company=company, is_active=True).first()
    if fy is None:
        raise ValidationError({'date': 'سال مالی فعالی برای این شرکت وجود ندارد.'})
    if not fy.contains(date):
        raise ValidationError(
            {'date': f'تاریخ باید داخل سال مالی «{fy.name}» باشد.'})
    if not fy.is_open:
        raise ValidationError(
            {'date': f'دورهٔ مالی «{fy.name}» بسته است؛ تراکنش انبار پذیرفته نمی‌شود.'})
    return fy


def _lock_balance(company, warehouse, product):
    """سطر مانده (با ساخت اولیه در صورت نبود) + قفل سطری برای همزمانی."""
    balance, _ = StockBalance.objects.get_or_create(
        company=company, warehouse=warehouse, product=product,
        defaults={'qty': ZERO, 'avg_cost': ZERO, 'value': ZERO})
    return StockBalance.objects.select_for_update().get(pk=balance.pk)


def get_balance(company, warehouse, product):
    """ماندهٔ لحظه‌ای؛ اگر سطری ساخته نشده، یک شیءِ بدون ذخیرهٔ صفر برمی‌گرداند."""
    try:
        return StockBalance.objects.get(
            company=company, warehouse=warehouse, product=product)
    except StockBalance.DoesNotExist:
        return StockBalance(company=company, warehouse=warehouse, product=product,
                            qty=ZERO, avg_cost=ZERO, value=ZERO)


def fifo_layers(company, warehouse, product, *, as_of=None):
    """لایه‌های FIFOِ باقی‌مانده (تنها در حالت FIFO معنی دارد)."""
    qs = FifoLayer.objects.filter(
        company=company, warehouse=warehouse, product=product,
        qty_remaining__gt=ZERO).order_by('received_date', 'id')
    if as_of is not None:
        qs = qs.filter(received_date__lte=as_of)
    return qs


def _fifo_in(unit_cost, qty, date, movement):
    """ثبت لایهٔ ورودی جدید در حالت FIFO."""
    return FifoLayer.objects.create(
        company=movement.company, warehouse=movement.warehouse,
        product=movement.product, movement=movement, unit_cost=unit_cost,
        qty_original=qty, qty_remaining=qty, received_date=date)


def _fifo_out(balance, qty, company):
    """مصرف لایه‌ها به ترتیب ورود؛ خروجی = (ارزش مصرف‌شده، مقدار پوشش‌داده‌شده)."""
    remaining = qty
    value = ZERO
    for layer in fifo_layers(company, balance.warehouse, balance.product):
        if remaining <= 0:
            break
        take = min(remaining, layer.qty_remaining)
        layer.qty_remaining -= take
        layer.save(update_fields=['qty_remaining'])
        value += take * layer.unit_cost
        remaining -= take
    return value.quantize(MONEY), qty - remaining


def _resolve_out_cost(company, settings, balance, product, qty, unit_cost):
    """بهای خروج: FIFO (لایه‌ها + میانگین برای کسری) یا میانگین موزون."""
    if unit_cost is not None:
        if unit_cost < 0:
            raise ValidationError({'unit_cost': 'بهای واحد نمی‌تواند منفی باشد.'})
        return (unit_cost * qty).quantize(MONEY)
    if settings.costing_method == InventorySetting.Costing.FIFO:
        layer_value, covered = _fifo_out(balance, qty, company)
        shortfall = qty - covered
        if shortfall > 0:
            # کسریِ لایه‌ها (کالای رایگان/قدیمی) با میانگین موزون ارزش‌گذاری شد
            return (layer_value + shortfall * balance.avg_cost).quantize(MONEY)
        return layer_value
    return (balance.avg_cost * qty).quantize(MONEY)


def apply_movement(company, user, *, warehouse=None, product, movement_type,
                   qty, unit_cost=None, date=None, voucher=None, source=None,
                   transfer=None, note=''):
    """ثبت تراکنش انبار + به‌روزرسانی مانده (اتمی).

    - ``qty`` همیشه مثبت است؛ جهت از ``movement_type`` می‌آید.
    - ``unit_cost``: برای ورود = بهای واحد؛ برای خروج اگر ``None`` باشد از
      روش هزینه‌یابی شرکت (میانگین/FIFO) استخراج می‌شود.
    - ``source``: GenericForeignKey به سند بالادست (فاکتور/حواله و...).
    - در خروج، اگر موجودی کافی نباشد فقط با ``allow_negative_stock`` مجاز است.
    """
    settings = get_settings(company)
    date = date or timezone.localdate()
    qty = Decimal(str(qty))
    if qty <= 0:
        raise ValidationError({'qty': 'مقدار تراکنش باید مثبت باشد.'})
    inbound = is_inbound(movement_type)
    if unit_cost is None:
        unit_cost = ZERO if inbound else None  # خروجِ بدون بهاء → هزینه‌یابی خودکار
    else:
        unit_cost = Decimal(str(unit_cost))
        if unit_cost < 0:
            raise ValidationError({'unit_cost': 'بهای واحد نمی‌تواند منفی باشد.'})

    warehouse = _resolve_warehouse(company, settings, warehouse)
    product = _resolve_product(company, product)
    if voucher is not None and voucher.company_id != company.id:
        raise ValidationError({'voucher': 'سند متعلق به شرکت دیگری است.'})

    with transaction.atomic():
        fy = _active_fy(company, date)
        balance = _lock_balance(company, warehouse, product)
        qty_before = balance.qty
        if not inbound and qty > qty_before and not settings.allow_negative_stock:
            raise ValidationError(
                {'qty': f'موجودی «{product.name}» در انبار «{warehouse.name}» کافی نیست '
                        f'(موجود: {qty_before}، درخواست: {qty}).'})

        # ارزش‌گذاری و به‌روزرسانی مانده
        if inbound:
            movement_value = (qty * unit_cost).quantize(MONEY)
            if settings.costing_method == InventorySetting.Costing.FIFO:
                pass  # لایه بعد از ساخت تراکنش ثبت می‌شود (به source نیاز دارد)
            else:
                total = qty_before * balance.avg_cost + qty * unit_cost
                if qty_before + qty != 0:
                    balance.avg_cost = (total / (qty_before + qty)).quantize(COST)
            balance.qty = qty_before + qty
            balance.value = (balance.value + movement_value).quantize(MONEY)
        else:
            movement_value = _resolve_out_cost(company, settings, balance,
                                               product, qty, unit_cost)
            if unit_cost is None:
                unit_cost = (movement_value / qty).quantize(COST)  # ثبت بهای مؤثر
            if settings.costing_method != InventorySetting.Costing.FIFO:
                pass  # میانگین موزون در خروج تغییر نمی‌کند
            else:
                remaining = balance.qty - qty
                balance.avg_cost = (((balance.value - movement_value) / remaining
                                     ).quantize(COST)) if remaining else ZERO
            balance.qty = qty_before - qty
            balance.value = (balance.value - movement_value).quantize(MONEY)
        if balance.qty < 0:
            balance.value = ZERO
        balance.save(update_fields=['qty', 'avg_cost', 'value', 'updated_at'])

        # منبع تراکنش (سند انبار / شمارش) به‌صورت GenericForeignKey ثبت می‌شود
        # تا «گردش کالا»ی هر سند از کارت سند دیده شود.
        source_ct = ContentType.objects.get_for_model(source) if source else None
        movement = StockMovement.objects.create(
            company=company, warehouse=warehouse, product=product, date=date,
            movement_type=movement_type, qty=qty, unit_cost=unit_cost,
            value=movement_value, qty_before=qty_before,
            qty_after=balance.qty, voucher=voucher, transfer=transfer,
            source_content_type=source_ct,
            source_object_id=(str(source.pk) if source is not None else None),
            note=note, created_by=user)
        if inbound and settings.costing_method == InventorySetting.Costing.FIFO:
            _fifo_in(unit_cost, qty, date, movement)

    log_event(company, user, f'inventory.movement.{movement_type}', movement,
              new={'product': product.name, 'qty': str(qty),
                   'value': str(movement_value),
                   'balance_after': str(balance.qty)})
    return movement


def transfer_stock(company, user, *, from_warehouse, to_warehouse, product,
                   qty, date=None, unit_cost=None, note=''):
    """انتقال بین دو انبار = دو تراکنش جفت با ``transfer`` مشترک.

    بهای انتقال از میانگین مبدأ (یا ``unit_cost`` صریح) گرفته می‌شود تا
    جمع ارزش انبارها تغییر نکند.
    """
    qty = Decimal(str(qty))
    if qty <= 0:
        raise ValidationError({'qty': 'مقدار انتقال باید مثبت باشد.'})
    if from_warehouse.pk == to_warehouse.pk:
        raise ValidationError({'to_warehouse': 'انبار مقصد با مبدأ یکی است.'})
    settings = get_settings(company)
    from_warehouse = _resolve_warehouse(company, settings, from_warehouse)
    to_warehouse = _resolve_warehouse(company, settings, to_warehouse)
    product = _resolve_product(company, product)

    with transaction.atomic():
        src = _lock_balance(company, from_warehouse, product)
        if unit_cost is None:
            if src.qty > 0:
                unit_cost = (src.value / src.qty).quantize(COST)
            else:
                unit_cost = src.avg_cost
        transfer = StockTransfer.objects.create(
            company=company, product=product, date=date or timezone.localdate(),
            created_by=user, note=note)
        out = apply_movement(
            company, user, warehouse=from_warehouse, product=product,
            movement_type=StockMovement.Kind.TRANSFER_OUT, qty=qty,
            unit_cost=unit_cost, date=transfer.date, transfer=transfer, note=note)
        inn = apply_movement(
            company, user, warehouse=to_warehouse, product=product,
            movement_type=StockMovement.Kind.TRANSFER_IN, qty=qty,
            unit_cost=unit_cost, date=transfer.date, transfer=transfer, note=note)
    log_event(company, user, 'inventory.transfer', transfer,
              new={'product': product.name, 'qty': str(qty)})
    return transfer, out, inn


def record_opening(company, user, *, product, qty, unit_cost, warehouse=None,
                   date=None, debit_account=None, credit_account=None, note=''):
    """ماندهٔ اولیه = تراکنش opening + سند قطعی‌شدهٔ حسابداری (اتمی).

    بدهکار: حساب موجودی کالا (کالا → تنظیمات → پیش‌فرض ۱۲۰۳)
    بستانکار: حساب تعیین‌شده یا «سرمایهٔ اولیه» (۳۱۰۱).
    """
    settings = get_settings(company)
    date = date or timezone.localdate()
    qty = Decimal(str(qty))
    unit_cost = Decimal(str(unit_cost))
    if qty <= 0 or unit_cost < 0:
        raise ValidationError({'qty': 'مقدار باید مثبت و بهای واحد منفی نباشد.'})
    product = _resolve_product(company, product)
    warehouse = _resolve_warehouse(company, settings, warehouse)

    debit = (debit_account or product.inventory_account
             or settings.inventory_account
             or Account.objects.filter(company=company, code='1203').first())
    if debit is None or debit.company_id != company.id:
        raise ValidationError(
            'حساب موجودی کالا یافت نشد؛ حساب را در تنظیمات انبار/کالا ست کنید.')
    credit = (credit_account
              or Account.objects.filter(company=company, code='3101').first())
    if credit is None or credit.company_id != company.id:
        raise ValidationError('حساب بستانکارِ ماندهٔ اولیه (۳۱۰۱) یافت نشد.')

    with transaction.atomic():
        fy = _active_fy(company, date)
        voucher = create_voucher(
            company, user, fiscal_year=fy, date=date,
            voucher_type=Voucher.Type.GENERAL,
            description=f'ماندهٔ اولیهٔ {product.name}',
            lines=[{'account': debit, 'debit': (qty * unit_cost).quantize(MONEY),
                    'credit': ZERO},
                   {'account': credit, 'debit': ZERO,
                    'credit': (qty * unit_cost).quantize(MONEY)}])
        voucher = finalize_voucher(voucher, user)  # شیءِ نهایی‌شده به تراکنش وصل شود
        movement = apply_movement(
            company, user, warehouse=warehouse, product=product,
            movement_type=StockMovement.Kind.OPENING, qty=qty,
            unit_cost=unit_cost, date=date, voucher=voucher, note=note)
    log_event(company, user, 'inventory.opening', movement,
              new={'voucher': voucher.pk, 'value': str(movement.value)})
    return movement


def stock_levels(company, *, warehouse=None):
    """مانده‌های موجود (qty ≠ 0) برای نمایش/گزارش‌ها — فیلتر شرکتی."""
    qs = StockBalance.objects.filter(company=company, qty__gt=ZERO).select_related(
        'warehouse', 'product', 'product__unit')
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    return qs.order_by('product__name', 'warehouse__name')
