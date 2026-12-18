# -*- coding: utf-8 -*-
"""تست‌های فاز M2: انبار و بهای تمام‌شده.

پوشش: ریاضی میانگین موزون، مصرف لایه‌های FIFO، مسدودسازی موجودی منفی،
جفت‌شدن انتقال انبارها، سند مانده اولیه، بستن دوره، عایق‌بودن شرکتی،
غیرقابل‌ویرایش‌بودن تراکنش‌ها و یکدستی زنجیرهٔ snapshot.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from companies.models import Company
from ledger.models import Account, Party, Voucher, VoucherLine
from ledger.services.fiscal import create_fiscal_year

from .models import (FifoLayer, InventorySetting, Product, StockBalance,
                     StockImmutableError, StockMovement, StockTransfer, Unit,
                     Warehouse)
from .services.stock import (apply_movement, get_settings, record_opening,
                             stock_levels, transfer_stock)

D = Decimal
D1 = date(2026, 4, 1)   # داخل سال مالی ۱۴۰۴
D2 = date(2026, 4, 2)


class InventoryTestMixin:
    """زیرساخت: شرکت، انبارها، کالاها و سال مالی."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='wh1', password='x12345!')
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')
        self.inv_acc = self._acc(self.company, '1203', 'موجودی کالا',
                                 Account.Type.ASSET, Account.Nature.DEBIT)
        self.capital = self._acc(self.company, '3101', 'سرمایه اولیه',
                                 Account.Type.EQUITY, Account.Nature.CREDIT)
        self.payable = self._acc(self.company, '2101', 'پرداختنی‌ها',
                                 Account.Type.LIABILITY, Account.Nature.CREDIT)
        self.cogs = self._acc(self.company, '5101', 'بهای تمام‌شده فروش‌رفته',
                              Account.Type.EXPENSE, Account.Nature.DEBIT)
        self.fy = create_fiscal_year(self.company, self.user, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.unit = Unit.objects.create(company=self.company, name='عدد', code='pcs')
        self.wh = Warehouse.objects.create(company=self.company, name='انبار اصلی',
                                           is_main=True)
        self.wh2 = Warehouse.objects.create(company=self.company, name='انبار دوم')
        self.product = Product.objects.create(company=self.company, sku='P-1',
                                              name='کالا یک', unit=self.unit)
        self.service = Product.objects.create(company=self.company, sku='S-1',
                                              name='خدمت', product_type=Product.Kind.SERVICE,
                                              track_stock=False)
        self.other_wh = Warehouse.objects.create(company=self.other, name='انبار ب')
        self.other_product = Product.objects.create(company=self.other, sku='P-1',
                                                    name='کالای ب')
        self.other_fy = create_fiscal_year(self.other, self.user, '۱۴۰۴',
                                           date(2026, 3, 21), date(2027, 3, 20))

    def _acc(self, company, code, name, type_, nature):
        return Account.objects.create(company=company, code=code, name=name,
                                      type=type_, nature=nature)

    def inbound(self, qty, cost, **kw):
        return apply_movement(self.company, self.user, warehouse=self.wh,
                              product=self.product, movement_type='purchase_in',
                              qty=D(qty), unit_cost=D(cost), date=D1, **kw)

    def outbound(self, qty, **kw):
        return apply_movement(self.company, self.user, warehouse=self.wh,
                              product=self.product, movement_type='sales_out',
                              qty=D(qty), date=D1, **kw)

    def balance(self, warehouse=None, product=None):
        return StockBalance.objects.get(warehouse=warehouse or self.wh,
                                        product=product or self.product)

    def fifo_layers(self):
        return list(FifoLayer.objects.filter(company=self.company,
                                             warehouse=self.wh,
                                             product=self.product)
                    .order_by('received_date', 'id'))


class WeightedAverageTests(InventoryTestMixin, TestCase):
    """میانگین موزون: خریدها → فروش و زنجیرهٔ snapshot."""

    def test_average_and_snapshot_chain(self):
        m1 = self.inbound(10, 1000)
        m2 = self.inbound(10, 2000)
        m3 = self.outbound(5)
        b = self.balance()
        self.assertEqual(b.qty, D('15'))          # دو خرید منهای یک فروش ۵تایی
        self.assertEqual(b.avg_cost, D('1500.000000'))
        # فروش ۵ عدد به بهای میانگین
        self.assertEqual(m3.unit_cost, D('1500.000000'))
        self.assertEqual(m3.value, D('7500.00'))
        b.refresh_from_db()
        self.assertEqual(b.qty, D('15'))
        self.assertEqual(b.avg_cost, D('1500.000000'))
        self.assertEqual(b.value, D('22500.00'))
        # زنجیرهٔ عکس‌العملی: بعدِ هر تراکنش = قبلِ تراکنش بعد
        self.assertEqual([(m1.qty_before, m1.qty_after), (m2.qty_before, m2.qty_after),
                          (m3.qty_before, m3.qty_after)],
                         [(D('0'), D('10')), (D('10'), D('20')), (D('20'), D('15'))])

    def test_balance_matches_movement_sum(self):
        """ماندهٔ مشتق باید با جمع تراکنش‌ها یکی باشد (منبع حقیقت: movementها)."""
        self.inbound(10, 1000)
        self.inbound(10, 2000)
        self.outbound(5)
        mv = StockMovement.objects.filter(company=self.company)
        qty = sum(m.qty if m.is_inbound else -m.qty for m in mv)
        value = sum(m.value if m.is_inbound else -m.value for m in mv)
        b = self.balance()
        self.assertEqual(b.qty, qty)
        self.assertEqual(b.value, value)


class FifoTests(InventoryTestMixin, TestCase):
    """FIFO: مصرف لایه‌ها به ترتیب تاریخ دریافت."""

    def setUp(self):
        super().setUp()
        st = get_settings(self.company)
        st.costing_method = InventorySetting.Costing.FIFO
        st.save()

    def test_layer_consumption_order(self):
        self.inbound(10, 1000)   # لایهٔ ۱
        self.inbound(10, 2000)   # لایهٔ ۲
        m = self.outbound(15)
        # ۱۰×۱۰۰۰ + ۵×۲۰۰۰ = ۲۰۰۰۰
        self.assertEqual(m.value, D('20000.00'))
        layers = self.fifo_layers()
        self.assertEqual(layers[0].qty_remaining, D('0'))
        self.assertEqual(layers[1].qty_remaining, D('5'))
        self.assertEqual(self.balance().qty, D('5'))
        self.assertEqual(self.balance().value, D('10000.00'))

    def test_partial_layer_then_more_in(self):
        self.inbound(5, 100)
        self.outbound(2)
        self.inbound(5, 300)
        self.assertEqual([l.qty_remaining for l in self.fifo_layers()],
                         [D('3'), D('5')])
        m = self.outbound(4)
        # ۳×۱۰۰ + ۱×۳۰۰ = ۶۰۰
        self.assertEqual(m.value, D('600.00'))


class NegativeStockTests(InventoryTestMixin, TestCase):
    """موجودی منفی: پیش‌فرض ممنوع؛ با تنظیمات مجاز؛ خدمت بدون موجودی."""

    def test_out_without_stock_rejected(self):
        with self.assertRaises(ValidationError):
            self.outbound(3)

    def test_negative_allowed_by_setting(self):
        st = get_settings(self.company)
        st.allow_negative_stock = True
        st.save()
        m = self.outbound(3)
        self.assertEqual(m.qty_after, D('-3'))
        self.assertEqual(self.balance().qty, D('-3'))
        self.inbound(3, 500)
        self.assertEqual(self.balance().qty, D('0'))

    def test_untracked_service_rejected(self):
        with self.assertRaises(ValidationError):
            apply_movement(self.company, self.user, warehouse=self.wh,
                           product=self.service, movement_type='purchase_in',
                           qty=D('1'), unit_cost=D('10'), date=D1)


class TransferTests(InventoryTestMixin, TestCase):
    """انتقال بین انبارها: دو تراکنش + یک جابه‌کایی + جمع ارزش ثابت."""

    def test_transfer_pair(self):
        self.inbound(10, 500)
        transfer, out_mv, in_mv = transfer_stock(self.company, self.user,
                                       from_warehouse=self.wh, to_warehouse=self.wh2,
                                       product=self.product, qty=D('4'), date=D2)
        self.assertEqual((out_mv.movement_type, in_mv.movement_type),
                         ('transfer_out', 'transfer_in'))
        self.assertEqual(out_mv.transfer_id, in_mv.transfer_id)
        self.assertEqual(out_mv.value, D('2000.00'))
        self.assertEqual(in_mv.value, D('2000.00'))
        self.assertEqual(StockTransfer.objects.filter(company=self.company).count(), 1)
        self.assertEqual(self.balance().qty, D('6'))
        b2 = StockBalance.objects.get(warehouse=self.wh2, product=self.product)
        self.assertEqual((b2.qty, b2.value), (D('4'), D('2000.00')))

    def test_same_warehouse_rejected(self):
        self.inbound(5, 100)
        with self.assertRaises(ValidationError):
            transfer_stock(self.company, self.user, from_warehouse=self.wh,
                           to_warehouse=self.wh, product=self.product,
                           qty=D('1'), date=D2)

    def test_transfer_more_than_stock_rejected(self):
        self.inbound(2, 100)
        with self.assertRaises(ValidationError):
            transfer_stock(self.company, self.user, from_warehouse=self.wh,
                           to_warehouse=self.wh2, product=self.product,
                           qty=D('5'), date=D2)


class OpeningTests(InventoryTestMixin, TestCase):
    """مانده اولیه: تراکنش opening + سند نهایی ۱۲۰۳ بدهکار / ۳۱۰۱ بستانکار."""

    def test_opening_posts_voucher_and_balance(self):
        m = record_opening(self.company, self.user, warehouse=self.wh,
                           product=self.product, qty=D('5'), unit_cost=D('2000'),
                           date=D1)
        self.assertEqual(m.movement_type, 'opening')
        self.assertEqual(m.qty_after, D('5'))
        self.assertEqual(self.balance().value, D('10000.00'))
        v = m.voucher
        self.assertIsNotNone(v)
        self.assertEqual(v.status, 'final')
        lines = list(VoucherLine.objects.filter(voucher=v).order_by('id'))
        self.assertEqual(len(lines), 2)
        self.assertEqual((lines[0].account_id, lines[0].debit),
                         (self.inv_acc.id, D('10000.00')))
        self.assertEqual((lines[1].account_id, lines[1].credit),
                         (self.capital.id, D('10000.00')))

    def test_opening_needs_inventory_account(self):
        # mixin یک حساب ۱۲۰۳ می‌سازد؛ برای آزمونِ «یافت نشدن» حذفش می‌کنیم
        Account.objects.filter(company=self.company, code='1203').delete()
        with self.assertRaises(ValidationError):
            record_opening(self.company, self.user, warehouse=self.wh,
                           product=self.product, qty=D('5'), unit_cost=D('10'),
                           date=D1)


class PeriodTests(InventoryTestMixin, TestCase):
    """دورهٔ بسته: هیچ تراکنش انباری ثبت نمی‌شود."""

    def test_closed_period_blocks_movement(self):
        self.fy.is_closed = True   # ``is_open`` خودِ property است؛ فیلدِ واقعی is_closed
        self.fy.save()
        with self.assertRaises(ValidationError):
            self.inbound(1, 100)
        self.assertEqual(StockMovement.objects.filter(company=self.company).count(), 0)

    def test_date_outside_fiscal_year_rejected(self):
        with self.assertRaises(ValidationError):
            apply_movement(self.company, self.user, warehouse=self.wh,
                           product=self.product, movement_type='purchase_in',
                           qty=D('1'), unit_cost=D('100'), date=date(2025, 1, 1))


class TenancyTests(InventoryTestMixin, TestCase):
    """عایق‌بودن شرکتی: انبار/کالای شرکت دیگر رد می‌شود."""

    def test_other_company_warehouse_rejected(self):
        with self.assertRaises(ValidationError):
            apply_movement(self.company, self.user, warehouse=self.other_wh,
                           product=self.product, movement_type='purchase_in',
                           qty=D('1'), unit_cost=D('10'), date=D1)

    def test_other_company_product_rejected(self):
        with self.assertRaises(ValidationError):
            apply_movement(self.company, self.user, warehouse=self.wh,
                           product=self.other_product, movement_type='purchase_in',
                           qty=D('1'), unit_cost=D('10'), date=D1)

    def test_stock_levels_scoped_by_company(self):
        self.inbound(3, 100)
        rows = stock_levels(self.company)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].qty, D('3'))
        self.assertEqual(len(stock_levels(self.other)), 0)


class ImmutabilityTests(InventoryTestMixin, TestCase):
    """تراکنش انبار حقیقت است: ویرایش/حذف ممنوع (اصلاح فقط با adjust)."""

    def test_queryset_update_delete_blocked(self):
        m = self.inbound(5, 100)
        with self.assertRaises(StockImmutableError):
            StockMovement.objects.filter(pk=m.pk).update(qty=D('99'))
        with self.assertRaises(StockImmutableError):
            StockMovement.objects.filter(pk=m.pk).delete()
        m.refresh_from_db()
        self.assertEqual(m.qty, D('5'))

    def test_zero_qty_rejected(self):
        with self.assertRaises(ValidationError):
            self.inbound(0, 100)

    def test_duplicate_balance_row_blocked(self):
        self.inbound(1, 100)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                StockBalance.objects.create(company=self.company,
                                            warehouse=self.wh, product=self.product,
                                            qty=D('99'))
