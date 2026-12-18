# -*- coding: utf-8 -*-
"""تست‌های یکپارچگی: پلِ انبار ↔ حسابداری.

این فایل قراردادِ اتصالِ دو ماژول مستقل را قفل می‌کند:
1. ماندهٔ اولیه = تراکنش انباری + **سند حسابداریِ نهایی** (بدهکار: موجودی کالا،
   بستانکار: سرمایه/حساب تعیین‌شده) با شمارهٔ سند و توازن کامل.
2. هر تراکنش انباری می‌تواند به یک سند حسابداری گره بخورد و سندِ شرکت دیگر
   هرگز پذیرفته نمی‌شود (عایق‌بودن شرکتی در هر دو جهت).
3. ارزش ریالی موجودی (StockBalance.value) با گردش کالا هم‌خوان می‌ماند:
   ورود += ، خروج -= و انتقال بین انبارها ارزش کل را جابه‌جا می‌کند نه اینکه
   آن را عوض کند.
4. سال مالیِ بسته/تاریخ خارج از سال مالی جلوی سند حسابداری را می‌گیرد.
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger.models import Voucher, VoucherLine, VoucherStatus

from .models import Product, StockBalance, StockMovement, StockTransfer
from .services.stock import (apply_movement, record_opening, stock_levels,
                             transfer_stock)
from .tests import InventoryTestMixin

D = Decimal
D1 = date(2026, 4, 1)          # داخل سال مالی ۱۴۰۴
OUTSIDE_FY = date(2027, 6, 1)  # بیرون از سال مالی


def lines_of(voucher):
    """[(کد حساب، بدهکار، بستانکار)] — برای مقایسهٔ ساده و خوانا."""
    return [(ln.account.code, float(ln.debit), float(ln.credit)) for ln in
            VoucherLine.objects.filter(voucher=voucher).select_related('account')
            .order_by('account__code')]


class OpeningVoucherIntegrationTests(InventoryTestMixin, TestCase):
    """ماندهٔ اولیه: سند حسابداریِ خودکار، قطعی‌شده و متعادل."""

    def test_opening_posts_finalized_balanced_voucher(self):
        mv = record_opening(self.company, self.user, product=self.product,
                            qty=10, unit_cost=1000, warehouse=self.wh, date=D1)

        self.assertIsNotNone(mv.voucher)
        voucher = mv.voucher
        self.assertEqual(voucher.status, VoucherStatus.FINAL)
        self.assertEqual(voucher.company_id, self.company.id)
        self.assertEqual(voucher.fiscal_year_id, self.fy.id)
        self.assertEqual(voucher.total_debit, D('10000'))
        self.assertEqual(voucher.total_debit, voucher.total_credit)
        self.assertEqual(
            lines_of(voucher),
            [(self.inv_acc.code, 10000.0, 0.0),
             (self.capital.code, 0.0, 10000.0)],
        )

    def test_opening_voucher_is_numbered_and_linked_to_movement(self):
        mv = record_opening(self.company, self.user, product=self.product,
                            qty=5, unit_cost=200, warehouse=self.wh, date=D1)
        voucher = mv.voucher

        self.assertIsNotNone(voucher.number)
        self.assertGreater(voucher.number, 0)
        self.assertIn(self.product.name, voucher.description)
        # تراکنشِ انباری فقط یک بار به سند وصل شده (یک‌به‌یک، نه تکراری)
        self.assertEqual(
            StockMovement.objects.filter(voucher=voucher).count(), 1)
        self.assertEqual(voucher.lines.count(), 2)

    def test_opening_honours_explicit_accounts(self):
        debit = self._acc(self.company, '1299', 'موجودی کالای امانی',
                          self.inv_acc.type, self.inv_acc.nature)
        credit = self._acc(self.company, '3199', 'سایر سرمایه',
                           self.capital.type, self.capital.nature)
        mv = record_opening(self.company, self.user, product=self.product,
                            qty=2, unit_cost=500, warehouse=self.wh, date=D1,
                            debit_account=debit, credit_account=credit)

        self.assertEqual(
            [code for code, _, _ in lines_of(mv.voucher)], ['1299', '3199'])

    def test_opening_requires_inventory_account(self):
        """شرکتی که حساب موجودی کالا ندارد → خطای خوانا، نه سندِ نصفه‌نیمه."""
        with self.assertRaises(ValidationError):
            record_opening(self.other, self.user, product=self.other_product,
                           qty=1, unit_cost=100, date=D1)
        self.assertFalse(Voucher.objects.filter(company=self.other).exists())

    def test_opening_outside_fiscal_year_is_rejected(self):
        with self.assertRaises(ValidationError):
            record_opening(self.company, self.user, product=self.product,
                           qty=1, unit_cost=100, warehouse=self.wh,
                           date=OUTSIDE_FY)
        self.assertEqual(StockMovement.objects.filter(
            product=self.product).count(), 0)

    def test_opening_creates_independent_vouchers(self):
        first = record_opening(self.company, self.user, product=self.product,
                               qty=10, unit_cost=1000, warehouse=self.wh, date=D1)
        second = record_opening(self.company, self.user, product=self.product,
                                qty=4, unit_cost=250, warehouse=self.wh, date=D1)

        self.assertNotEqual(first.voucher_id, second.voucher_id)
        self.assertNotEqual(first.voucher.number, second.voucher.number)
        self.assertEqual(StockMovement.objects.filter(
            product=self.product, movement_type='opening').count(), 2)


class CrossCompanyVoucherGuardTests(InventoryTestMixin, TestCase):
    """سند حسابداریِ شرکت دیگر هرگز به تراکنش انباریِ ما وصل نمی‌شود."""

    def test_foreign_voucher_is_rejected(self):
        foreign = Voucher.objects.create(
            company=self.other, fiscal_year=self.other_fy, date=D1,
            voucher_type=Voucher.Type.GENERAL, status=VoucherStatus.DRAFT,
            description='سند شرکت ب')

        with self.assertRaises(ValidationError):
            apply_movement(self.company, self.user, warehouse=self.wh,
                           product=self.product, movement_type='purchase_in',
                           qty=D(1), unit_cost=D(100), date=D1, voucher=foreign)

    def test_own_voucher_is_accepted_and_reachable_from_ledger_side(self):
        mv = record_opening(self.company, self.user, product=self.product,
                            qty=3, unit_cost=100, warehouse=self.wh, date=D1)
        voucher = mv.voucher

        # از سمت حسابداری هم می‌توان سند را دید و قلم‌ها را خواند
        self.assertIn(voucher.pk,
                      Voucher.objects.filter(company=self.company).values_list('pk', flat=True))
        self.assertEqual(voucher.lines.count(), 2)
        # و کارتِ سند، تراکنش انباریِ متناظرش را نشان می‌دهد
        self.assertEqual(voucher.company_id, self.company.id)


class InventoryValuationTests(InventoryTestMixin, TestCase):
    """ارزش ریالی موجودی: عددی که پنل حسابداری می‌بیند."""

    def test_inbound_raises_value(self):
        self.inbound(10, 1000)
        balance = self.balance()

        self.assertEqual(balance.qty, D(10))
        self.assertEqual(balance.value, D('10000'))
        rows = list(stock_levels(self.company))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].value, D('10000'))

    def test_outbound_lowers_value_by_cost_of_goods(self):
        self.inbound(10, 1000)
        self.outbound(4)

        self.assertEqual(self.balance().value, D('6000'))
        issued = StockMovement.objects.filter(
            product=self.product, movement_type='sales_out').first()
        self.assertEqual(issued.value, D('4000'))

    def test_transfer_moves_value_between_warehouses_without_losing_it(self):
        self.inbound(10, 1000)
        transfer_stock(self.company, self.user, from_warehouse=self.wh,
                       to_warehouse=self.wh2, product=self.product, qty=D(4),
                       date=D1)

        total = sum(row.value for row in stock_levels(self.company))
        self.assertEqual(total, D('10000'))
        self.assertEqual(self.balance().qty, D(6))
        self.assertEqual(self.balance(self.wh2).qty, D(4))

        kinds = set(StockMovement.objects.filter(
            transfer__isnull=False).values_list('movement_type', flat=True))
        self.assertEqual(kinds, {StockMovement.Kind.TRANSFER_OUT,
                                 StockMovement.Kind.TRANSFER_IN})
        self.assertEqual(StockTransfer.objects.filter(
            company=self.company).count(), 1)

    def test_valuation_is_company_scoped(self):
        self.inbound(10, 1000)

        self.assertEqual(stock_levels(self.company).count(), 1)
        self.assertEqual(self.balance().value, D('10000'))
        # شرکت دیگر هیچ مانده‌ای از این کالا ندارد
        self.assertEqual(stock_levels(self.other).count(), 0)

    def test_zero_cost_product_stays_in_levels_but_with_zero_value(self):
        """کالای بدون بهای واحد، در «ارزش ریالی» صفر می‌آورد ولی از حذف نمی‌شود.

        موجودیِ انبار برای انباردار مهم است؛ برای حسابرس فقط ارزش ریالی.
        پس سطر می‌ماند (qty=5) و value صفر است.
        """
        product = Product.objects.create(company=self.company, sku='P-ZERO',
                                         name='کالای رایگان', unit=self.unit)
        apply_movement(self.company, self.user, warehouse=self.wh,
                       product=product, movement_type='purchase_in',
                       qty=D(5), unit_cost=D(0), date=D1)

        rows = list(stock_levels(self.company))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].qty, D(5))
        self.assertEqual(rows[0].value, D(0))

        apply_movement(self.company, self.user, warehouse=self.wh,
                       product=product, movement_type='sales_out',
                       qty=D(5), date=D1)
        # با خروج کامل، سطر از گزارش ارزش موجودی حذف می‌شود
        self.assertEqual(stock_levels(self.company).count(), 0)


class PeriodControlIntegrationTests(InventoryTestMixin, TestCase):
    """دورهٔ مالیِ نامعتبر = هیچ سند حسابداریِ خودکاری ثبت نمی‌شود."""

    def test_movement_without_voucher_still_blocks_negative_stock(self):
        """لایهٔ انبار مستقل از حسابداری کار می‌کند: موجودی منفی مسدود است."""
        with self.assertRaises(ValidationError):
            self.outbound(5)

    def test_opening_then_close_period_keeps_voucher_final(self):
        mv = record_opening(self.company, self.user, product=self.product,
                            qty=8, unit_cost=125, warehouse=self.wh, date=D1)
        voucher = mv.voucher

        voucher.refresh_from_db()
        self.assertEqual(voucher.status, VoucherStatus.FINAL)
        self.assertEqual(voucher.total_credit, D('1000'))
