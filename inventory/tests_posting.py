# -*- coding: utf-8 -*-
"""تست‌های سندِ خودکارِ حسابداری برای اسناد انبار (پلِ انبار ↔ حسابداری).

قراردادهایی که قفل می‌شوند:
1. تأیید رسید → سند FINAL متعادل (بدهکار: موجودی کالا / بستانکار: پرداختنی).
2. تأیید حواله → سند FINAL متعادل (بدهکار: بهای تمام‌شده / بستانکار: موجودی کالا).
3. انتقال بین انبارها → بدون سند (رویداد مالی نیست).
4. ابطال سند انبار → سند برگشت و قطع اتصال سند از انبار.
5. با ``auto_voucher=False`` هیچ سندی صادر نمی‌شود ولی موجودی جابه‌جا می‌شود.
6. کالای بدون بهای قیمت‌دار → سند صادر نمی‌شود (سندِ متعادلِ صفر معنا ندارد).
7. نبودِ حسابِ لازم → کل عملیات برگشت می‌خورد (نه سندِ نصفه، نه تراکنشِ انباری).
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger.models import Account, Voucher, VoucherStatus

from .models import (Product, StockBalance, StockMovement, Warehouse,
                     WarehouseDoc, WarehouseStaff)
from .services.documents import approve_doc, cancel_doc, create_doc
from .services.stock import get_settings, transfer_stock
from .tests import InventoryTestMixin

D = Decimal
D1 = date(2026, 6, 1)


class DocVoucherPostingTests(InventoryTestMixin, TestCase):
    """سندِ انبارِ تأییدشده باید سندِ حسابداریِ FINAL و متعادل داشته باشد."""

    def setUp(self):
        super().setUp()
        # دامنهٔ دسترسی: کاربر تست باید به انبارهای شرکت دسترسی داشته باشد،
        # وگرنه لایهٔ دسترسی انبارداری (ensure_warehouse_access) جلوی سند را
        # می‌گیرد و پلِ حسابداری هرگز اجرا نمی‌شود.
        row, _ = WarehouseStaff.objects.get_or_create(company=self.company,
                                                      user=self.user)
        row.warehouses.add(*Warehouse.objects.filter(company=self.company))

    def _doc(self, kind, qty=10, unit_cost=1000, warehouse=None, product=None):
        return create_doc(
            self.company, self.user, kind=kind,
            warehouse=warehouse or self.wh, date=D1, ref='تست',
            lines=[{'product': product or self.product, 'qty': qty,
                    'unit_cost': unit_cost}])

    def _codes(self, voucher):
        return [(ln.account.code, str(ln.debit), str(ln.credit))
                for ln in voucher.lines.select_related('account')]

    def test_receipt_posts_finalized_balanced_voucher(self):
        doc = approve_doc(self._doc(WarehouseDoc.Kind.RECEIPT), self.user, date=D1)

        self.assertIsNotNone(doc.voucher)
        v = doc.voucher
        self.assertEqual(v.status, VoucherStatus.FINAL)
        self.assertEqual(v.company_id, self.company.id)
        self.assertEqual(v.fiscal_year_id, self.fy.id)
        self.assertEqual(v.total_debit, D('10000'))
        self.assertEqual(v.total_debit, v.total_credit)
        self.assertGreater(v.number, 0)
        self.assertEqual(
            self._codes(v),
            [(self.inv_acc.code, '10000.00', '0.00'),
             (self.payable.code, '0.00', '10000.00')])

    def test_voucher_stays_company_scoped(self):
        doc = approve_doc(self._doc(WarehouseDoc.Kind.RECEIPT), self.user, date=D1)
        self.assertEqual(doc.voucher.company_id, self.company.id)
        self.assertEqual(
            Voucher.objects.filter(company=self.other).count(), 0)
        # سندِ شرکت دیگر هرگز به این سند انبار وصل نمی‌شود
        self.assertNotEqual(doc.voucher.company_id, self.other.id)

    def test_issue_posts_cogs_against_inventory(self):
        approve_doc(self._doc(WarehouseDoc.Kind.RECEIPT), self.user, date=D1)
        doc = approve_doc(self._doc(WarehouseDoc.Kind.ISSUE, qty=4), self.user,
                          date=D1)

        self.assertIsNotNone(doc.voucher)
        self.assertEqual(doc.voucher.status, VoucherStatus.FINAL)
        self.assertEqual(doc.voucher.total_debit, doc.voucher.total_credit)
        codes = [code for code, _, _ in self._codes(doc.voucher)]
        self.assertEqual(codes, [self.cogs.code, self.inv_acc.code])

    def test_transfer_posts_no_voucher(self):
        """انتقال بین انبارها رویداد مالی نیست: جابه‌جایی کالا، بدون سند."""
        approve_doc(self._doc(WarehouseDoc.Kind.RECEIPT, qty=10, unit_cost=1000),
                    self.user, date=D1)
        before = Voucher.objects.filter(company=self.company).count()

        transfer_stock(self.company, self.user, from_warehouse=self.wh,
                       to_warehouse=self.wh2, product=self.product, qty=D('2'),
                       date=D1)

        self.assertEqual(Voucher.objects.filter(company=self.company).count(), before)
        # کالا واقعاً جابه‌جا شده (ارزش کل شرکت ثابت مانده)
        self.assertEqual(StockBalance.objects.get(warehouse=self.wh,
                                                  product=self.product).qty, D('8'))
        self.assertEqual(StockBalance.objects.get(warehouse=self.wh2,
                                                  product=self.product).qty, D('2'))

    def test_cancel_reverses_and_unlinks_voucher(self):
        doc = approve_doc(self._doc(WarehouseDoc.Kind.RECEIPT), self.user, date=D1)
        self.assertEqual(Voucher.objects.filter(company=self.company).count(), 1)

        cancel_doc(doc, self.user, date=D1, note='لغو')

        self.assertIsNone(doc.voucher)  # سندِ انبار دیگر به سندِ باطل وصل نیست
        self.assertEqual(
            Voucher.objects.filter(company=self.company).count(), 2)
        # جمع کلِ بدهکار/بستانکارِ همهٔ اسناد شرکت همچنان متوازن می‌ماند
        totals = Voucher.objects.filter(company=self.company).aggregate(
            d=__import__('django.db.models', fromlist=['Sum']).Sum('total_debit'),
            c=__import__('django.db.models', fromlist=['Sum']).Sum('total_credit'))
        self.assertEqual(totals['d'], totals['c'])

    def test_auto_voucher_disabled_moves_stock_without_voucher(self):
        settings = get_settings(self.company)
        settings.auto_voucher = False
        settings.save(update_fields=['auto_voucher'])

        doc = approve_doc(self._doc(WarehouseDoc.Kind.RECEIPT), self.user, date=D1)

        self.assertIsNone(doc.voucher)
        self.assertEqual(StockMovement.objects.filter(source_object_id=str(doc.pk)).count(), 1)
        self.assertEqual(Voucher.objects.filter(company=self.company).count(), 0)

    def test_zero_value_doc_posts_nothing(self):
        doc = approve_doc(self._doc(WarehouseDoc.Kind.RECEIPT, unit_cost=0),
                          self.user, date=D1)
        self.assertIsNone(doc.voucher)
        self.assertEqual(StockMovement.objects.filter(
            source_object_id=str(doc.pk)).count(), 1)

    def test_missing_account_rolls_back_everything(self):
        Account.objects.filter(company=self.company).delete()
        doc = self._doc(WarehouseDoc.Kind.RECEIPT)

        with self.assertRaises(ValidationError):
            approve_doc(doc, self.user, date=D1)

        doc.refresh_from_db()
        self.assertEqual(doc.status, WarehouseDoc.Status.DRAFT)
        self.assertIsNone(doc.number)
        self.assertEqual(StockMovement.objects.filter(
            source_object_id=str(doc.pk)).count(), 0)
        self.assertEqual(Voucher.objects.filter(company=self.company).count(), 0)
