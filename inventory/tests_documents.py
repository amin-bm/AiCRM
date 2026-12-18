# -*- coding: utf-8 -*-
"""تست‌های لایهٔ اسناد انبار (رسید/حواله/شمارش) + محدودیت دسترسی انباردار."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from inventory.access import ensure_warehouse_access
from inventory.models import (StockBalance, StockCount, StockMovement,
                              Warehouse, WarehouseDoc, WarehouseStaff)

from .services.documents import (approve_doc, apply_count, cancel_count,
                                 cancel_doc, create_doc, count_movements,
                                 doc_movements, record_count, start_count)
from .services.stock import get_balance
from .tests import InventoryTestMixin

D = Decimal


def balance_of(company, product, warehouse):
    """ماندهٔ یک کالا در یک انبار (برای assertهای تست)."""
    return StockBalance.objects.get(company=company, product=product,
                                    warehouse=warehouse)


class QtyMixin:
    def setUp(self):
        super().setUp()
        # دسترسی پیش‌فرض کاربر تست به انبارهای شرکت (تست‌های دامنه‌ی دسترسی
        # در ``WarehouseScopeTest`` صریحاً تخصیص خود را می‌سازند).
        row, _ = WarehouseStaff.objects.get_or_create(company=self.company,
                                                     user=self.user)
        row.warehouses.add(*Warehouse.objects.filter(company=self.company))

    def _qty(self, product, warehouse):
        return get_balance(self.company, warehouse, product).qty


class WarehouseDocTest(QtyMixin, InventoryTestMixin, TestCase):
    def _lines(self, qty='10', cost=None):
        return [{'product': self.product, 'qty': qty, 'unit_cost': cost}]

    def test_receipt_draft_has_no_stock_effect(self):
        doc = create_doc(self.company, self.user,
                         kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                         lines=self._lines('7', '1000'))
        self.assertEqual(doc.status, WarehouseDoc.Status.DRAFT)
        self.assertIsNone(doc.number)
        self.assertEqual(self._qty(self.product, self.wh), 0)
        self.assertEqual(doc_movements(doc).count(), 0)

    def test_approve_writes_movements_and_links_source(self):
        doc = create_doc(self.company, self.user,
                         kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                         lines=self._lines('7', '1000'))
        approve_doc(doc, self.user)
        doc.refresh_from_db()
        self.assertEqual(doc.status, WarehouseDoc.Status.APPROVED)
        self.assertEqual(doc.number, 1)
        bal = balance_of(self.company, self.product, self.wh)
        self.assertEqual(bal.qty, 7)
        self.assertEqual(bal.avg_cost, D('1000'))
        mv = doc_movements(doc).first()
        self.assertEqual(mv.movement_type, StockMovement.Kind.RECEIPT_IN)
        self.assertEqual(mv.source, doc)

    def test_double_approve_blocked(self):
        doc = create_doc(self.company, self.user,
                         kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                         lines=self._lines('5'))
        approve_doc(doc, self.user)
        with self.assertRaises(ValidationError):
            approve_doc(doc, self.user)

    def test_issue_insufficient_stock_keeps_doc_draft(self):
        doc = create_doc(self.company, self.user,
                         kind=WarehouseDoc.Kind.ISSUE, warehouse=self.wh,
                         lines=self._lines('99'))
        with self.assertRaises(ValidationError):
            approve_doc(doc, self.user)
        doc.refresh_from_db()
        self.assertEqual(doc.status, WarehouseDoc.Status.DRAFT)
        self.assertIsNone(doc.number)

    def test_cancel_approved_receipt_reverses_stock(self):
        doc = create_doc(self.company, self.user,
                         kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                         lines=self._lines('4', '500'))
        approve_doc(doc, self.user)
        cancel_doc(doc, self.user)
        doc.refresh_from_db()
        self.assertEqual(doc.status, WarehouseDoc.Status.CANCELLED)
        self.assertEqual(self._qty(self.product, self.wh), 0)
        types = [m.movement_type for m in doc_movements(doc)]
        self.assertEqual(types, [StockMovement.Kind.RECEIPT_IN,
                                 StockMovement.Kind.ISSUE_OUT])

    def test_duplicate_product_line_rejected(self):
        with self.assertRaises(ValidationError):
            create_doc(self.company, self.user,
                       kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                       lines=self._lines('2') + self._lines('3'))

    def test_untracked_product_rejected(self):
        with self.assertRaises(ValidationError):
            create_doc(self.company, self.user,
                       kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                       lines=[{'product': self.service, 'qty': 1}])

    def test_other_company_warehouse_rejected(self):
        # انبار شرکت دیگر حتی اگر به کاربر تخصیص یافته باشد، «انبار متعلق به
        # این شرکت نیست» = PermissionDenied (پیش از هر نوشتن در دیتابیس).
        with self.assertRaises(PermissionDenied):
            create_doc(self.company, self.user,
                       kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.other_wh,
                       lines=self._lines('1'))


class WarehouseScopeTest(QtyMixin, InventoryTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.keep = get_user_model().objects.create_user(username='keeper', password='x12345!')

    def test_unassigned_keeper_has_no_access(self):
        with self.assertRaises(PermissionDenied):
            ensure_warehouse_access(self.keep, self.company, self.wh)

    def test_assigned_keeper_can_approve(self):
        row = WarehouseStaff.objects.create(company=self.company, user=self.keep)
        row.warehouses.add(self.wh)
        doc = create_doc(self.company, self.keep,
                         kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                         lines=self._lines('3'))
        approve_doc(doc, self.keep)
        self.assertEqual(self._qty(self.product, self.wh), 3)
        # انبار دیگر هنوز ممنوع است
        with self.assertRaises(PermissionDenied):
            ensure_warehouse_access(self.keep, self.company, self.wh2)

    def _lines(self, qty):
        return [{'product': self.product, 'qty': qty, 'unit_cost': '100'}]

    def test_issue_requires_assigned_warehouse(self):
        # حواله از انباری که به این انباردار تخصیص نیافته = ممنوع.
        row = WarehouseStaff.objects.create(company=self.company, user=self.keep)
        row.warehouses.add(self.wh)
        with self.assertRaises(PermissionDenied):
            create_doc(self.company, self.keep,
                       kind=WarehouseDoc.Kind.ISSUE, warehouse=self.wh2,
                       lines=self._lines('1'))
        # همان کاربر از انبار خودش می‌تواند سند بزند (بدون اثر روی انبار دیگر).
        doc = create_doc(self.company, self.keep,
                         kind=WarehouseDoc.Kind.ISSUE, warehouse=self.wh,
                         lines=self._lines('1'))
        self.assertEqual(doc.warehouse, self.wh)
        self.assertEqual(
            StockMovement.objects.filter(warehouse=self.wh2).count(), 0)

    def test_superuser_bypasses_scope(self):
        boss = get_user_model().objects.create_user(username='boss', is_superuser=True)
        ensure_warehouse_access(boss, self.company, self.wh2)


class StockCountFlowTest(QtyMixin, InventoryTestMixin, TestCase):
    def _receipt(self, qty, cost='200'):
        doc = create_doc(self.company, self.user,
                         kind=WarehouseDoc.Kind.RECEIPT, warehouse=self.wh,
                         lines=[{'product': self.product, 'qty': qty,
                                 'unit_cost': cost}])
        return approve_doc(doc, self.user)

    def test_count_with_shortage_creates_adjust_out(self):
        self._receipt('10')
        count = start_count(self.company, self.user, warehouse=self.wh)
        line = count.lines.get()
        self.assertEqual(line.system_qty, 10)
        record_count(line, self.user, '8')
        apply_count(count, self.user)
        self.assertEqual(self._qty(self.product, self.wh), 8)
        mv = count_movements(count).first()
        self.assertEqual(mv.movement_type, StockMovement.Kind.ADJUST_OUT)
        self.assertEqual(mv.qty, 2)
        count.refresh_from_db()
        self.assertEqual(count.status, StockCount.Status.APPROVED)

    def test_cancel_draft_count_has_no_stock_effect(self):
        self._receipt('4')
        count = start_count(self.company, self.user, warehouse=self.wh)
        cancel_count(count, self.user)
        count.refresh_from_db()
        self.assertEqual(count.status, StockCount.Status.CANCELLED)
        self.assertEqual(self._qty(self.product, self.wh), 4)

    def test_applied_count_cannot_be_cancelled(self):
        """شمارش اعمال‌شده قفل است؛ اصلاح با سند تعدیل انجام می‌شود."""
        self._receipt('10')
        count = start_count(self.company, self.user, warehouse=self.wh)
        record_count(count.lines.get(), self.user, '12')
        apply_count(count, self.user)
        self.assertEqual(self._qty(self.product, self.wh), 12)
        with self.assertRaises(ValidationError):
            cancel_count(count, self.user)
        count.refresh_from_db()
        self.assertEqual(count.status, StockCount.Status.APPROVED)
        self.assertEqual(self._qty(self.product, self.wh), 12)

    def test_apply_without_counted_qty_blocked(self):
        self._receipt('5')
        count = start_count(self.company, self.user, warehouse=self.wh)
        with self.assertRaises(ValidationError):
            apply_count(count, self.user)
