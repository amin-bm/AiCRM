# -*- coding: utf-8 -*-
"""تست ماژول خرید (M5).

پوشش: ثبت فاکتور خرید ← سند حسابداری نهایی + رسید انبار، محاسبهٔ تخفیف و
مالیات، پرداخت جزئی/کامل، ابطال با برگشت موجودی و سند، و عایق‌بودن شرکتی.
"""
import io
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from companies.models import Company
from accounts.models import CompanyMember
from inventory.models import (Product, Warehouse, WarehouseDoc,
                             WarehouseStaff)
from inventory.services.stock import get_balance
from ledger.models import Account, FiscalYear, LedgerSetting, Party, Voucher
from ledger.services.fiscal import create_fiscal_year

from . import services_purchases as sp
from .models import PurchaseInvoice

D = Decimal
D1 = date(2026, 4, 1)  # داخل سال مالی ۱۴۰۴


class PurchaseTestMixin:
    """زیرساخت: شرکت با تنظیمات کامل + انبار، کالا، فروشنده و سال مالی."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='buyer1', password='x12345!')
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')
        self.bank = self._acc('1020', 'صندوق', Account.Type.ASSET, Account.Nature.DEBIT)
        self.ap = self._acc('2101', 'حساب‌های پرداختنی', Account.Type.LIABILITY, Account.Nature.CREDIT)
        self.inv_acc = self._acc('1203', 'موجودی کالا', Account.Type.ASSET, Account.Nature.DEBIT)
        self.purch = self._acc('5102', 'خرید', Account.Type.EXPENSE, Account.Nature.DEBIT)
        self.vat_in = self._acc('1204', 'مالیات خرید', Account.Type.ASSET, Account.Nature.DEBIT)
        LedgerSetting.objects.create(
            company=self.company, ar_account=self.bank, sales_account=self.purch,
            ap_account=self.ap, inventory_account=self.inv_acc,
            purchase_account=self.purch, vat_input_account=self.vat_in)
        self.fy = create_fiscal_year(self.company, self.user, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.supplier = Party.objects.create(company=self.company, name='فروشنده اول')
        self.wh = Warehouse.objects.create(company=self.company, name='انبار مرکزی', is_main=True)
        CompanyMember.objects.create(user=self.user, company=self.company, status='active')
        staff = WarehouseStaff.objects.create(user=self.user, company=self.company, is_active=True)
        staff.warehouses.set([self.wh])
        self.p1 = Product.objects.create(company=self.company, sku='P1', name='کالا الف',
                                         purchase_price=D('800'))
        self.p2 = Product.objects.create(company=self.company, sku='P2', name='کالا ب',
                                         purchase_price=D('1500'))
        self.other_product = Product.objects.create(company=self.other, sku='X1', name='کالا پاراگراف')
        self.other_supplier = Party.objects.create(company=self.other, name='فروشنده پاراگراف')

    def _acc(self, code, name, type_, nature):
        return Account.objects.create(company=self.company, code=code, name=name,
                                      type=type_, nature=nature)

    def lines(self, *rows):
        """(*[(کالا, مقدار, قیمت[, تخفیف]), ...]) → لیست قلم خام"""
        out = []
        for row in rows:
            product, qty, price = row[0], row[1], row[2]
            out.append({'product': product, 'qty': qty, 'unit_price': price,
                        'discount': row[3] if len(row) > 3 else 0,
                        'description': product.name})
        return out

    def register(self, **kw):
        kw.setdefault('date', D1)
        kw.setdefault('supplier', self.supplier)
        kw.setdefault('warehouse', self.wh)  # مسیر پیش‌فرض: خریدِ انباردار (سند + رسید)
        kw.setdefault('lines', self.lines((self.p1, 2, D('1000'))))
        return sp.register_purchase(self.company, self.user, **kw)

    def side(self, voucher):
        """(جمع بدهکار, جمع بستانکار, {account_id: (debit, credit)}) از سند."""
        debit = credit = D(0)
        per = {}
        for ln in voucher.lines.select_related('account').all():
            debit += ln.debit
            credit += ln.credit
            row = per.setdefault(ln.account_id, [D(0), D(0)])
            row[0] += ln.debit
            row[1] += ln.credit
        return debit, credit, per


class RegisterTests(PurchaseTestMixin, TestCase):
    """ثبت خرید: جمع‌ها، سند نهایی، رسید انبار و موجودی."""

    def test_totals_with_discount_and_vat(self):
        inv = self.register(lines=self.lines((self.p1, 2, D('1000'), D('500')),
                                             (self.p2, 1, D('2000'))),
                            vat_rate=D('9'))
        self.assertEqual(inv.subtotal, D('4000'))
        self.assertEqual(inv.discount_total, D('500'))
        self.assertEqual(inv.total, D('3500'))
        self.assertEqual(inv.vat_total, D('315.00'))
        self.assertEqual(inv.status, PurchaseInvoice.Status.REGISTERED)
        self.assertEqual(inv.number, 1)

    def test_voucher_finalized(self):
        inv = self.register(vat_rate=D('9'))
        self.assertIsNotNone(inv.voucher)
        inv.voucher.refresh_from_db()
        self.assertEqual(inv.voucher.status, Voucher.Status.FINAL)
        self.assertEqual(inv.voucher.voucher_type, Voucher.Type.PURCHASE)
        debit, credit, per = self.side(inv.voucher)
        self.assertEqual(debit, D('2180.00'))
        self.assertEqual(credit, D('2180.00'))
        self.assertEqual(per[self.inv_acc.id], [D('2000.00'), D(0)])
        self.assertEqual(per[self.vat_in.id], [D('180.00'), D(0)])
        self.assertEqual(per[self.ap.id], [D(0), D('2180.00')])

    def test_without_warehouse_uses_purchase_account_and_no_receipt(self):
        inv = self.register(warehouse=None)
        self.assertIsNone(inv.receipt)
        self.assertFalse(WarehouseDoc.objects.filter(company=self.company).exists())
        _, _, per = self.side(inv.voucher)
        self.assertEqual(per[self.purch.id], [D('2000.00'), D(0)])
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D(0))

    def test_receipt_approved_and_stock_increased(self):
        inv = self.register(warehouse=self.wh, lines=self.lines((self.p1, 5, D('900'))))
        rec = inv.receipt
        self.assertIsNotNone(rec)
        self.assertEqual(rec.kind, WarehouseDoc.Kind.RECEIPT)
        self.assertEqual(rec.status, WarehouseDoc.Status.APPROVED)
        self.assertEqual(rec.ref, f'خرید#{inv.number}')
        self.assertEqual(rec.party, self.supplier)
        self.assertEqual(sp.receipt_of(inv), rec)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('5'))

    def test_line_unit_cost_is_net_of_discount(self):
        inv = self.register(warehouse=self.wh,
                            lines=self.lines((self.p1, 2, D('1000'), D('400'))))
        self.assertEqual(inv.receipt.lines.first().unit_cost, D('800.00'))

    def test_sequential_number_per_company(self):
        a = self.register()
        b = self.register()
        self.assertEqual((a.number, b.number), (1, 2))

    def test_closed_or_missing_fiscal_year_rejected(self):
        FiscalYear.objects.filter(company=self.company).update(is_active=False)
        with self.assertRaises(ValidationError):
            self.register()

    def test_foreign_supplier_rejected(self):
        with self.assertRaises(ValidationError):
            self.register(supplier=self.other_supplier)

    def test_foreign_product_rejected(self):
        with self.assertRaises(ValidationError):
            self.register(lines=self.lines((self.other_product, 1, D('100'))))

    def test_empty_lines_rejected(self):
        with self.assertRaises(ValidationError):
            self.register(lines=[])


class PayTests(PurchaseTestMixin, TestCase):
    """پرداخت: جزئی → PARTIAL، کامل → PAID، و محافظ‌های مبلغ."""

    def test_partial_then_full_payment(self):
        inv = self.register(vat_rate=D('9'))  # ۲۰۰۰ + ۹٪ = ۲۱۸۰
        p1 = sp.pay_purchase(inv, self.user, D('1000'), account=self.bank)
        self.assertEqual(p1.direction, 'pay')
        self.assertEqual(p1.status, 'finalized')
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('1000'))
        self.assertEqual(inv.status, PurchaseInvoice.Status.PARTIAL)
        sp.pay_purchase(inv, self.user, inv.balance, account=self.bank)
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('2180.00'))
        self.assertEqual(inv.status, PurchaseInvoice.Status.PAID)
        self.assertEqual(inv.balance, D(0))

    def test_overpayment_rejected(self):
        inv = self.register()
        with self.assertRaises(ValidationError):
            sp.pay_purchase(inv, self.user, inv.balance + D('1'), account=self.bank)

    def test_zero_or_negative_amount_rejected(self):
        inv = self.register()
        with self.assertRaises(ValidationError):
            sp.pay_purchase(inv, self.user, D('0'), account=self.bank)

    def test_pay_twice_rejected_after_paid(self):
        inv = self.register(lines=self.lines((self.p1, 1, D('1000'))))
        sp.pay_purchase(inv, self.user, D('1000'), account=self.bank)
        inv.refresh_from_db()
        with self.assertRaises(ValidationError):
            sp.pay_purchase(inv, self.user, D('1'), account=self.bank)


class CancelTests(PurchaseTestMixin, TestCase):
    """ابطال: برگشت موجودی + سند برگشت، بدون تغییر سندهای قبلی."""

    def test_cancel_reverses_stock_and_books(self):
        inv = self.register(warehouse=self.wh, lines=self.lines((self.p1, 4, D('1000'))))
        kept = inv.voucher.pk
        sp.cancel_purchase(inv, self.user, note='لغو آزمایش')
        inv.refresh_from_db()
        self.assertEqual(inv.status, PurchaseInvoice.Status.CANCELLED)
        self.assertEqual(WarehouseDoc.objects.get(pk=inv.receipt_id).status,
                         WarehouseDoc.Status.CANCELLED)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('0'))
        self.assertEqual(Voucher.objects.get(pk=kept).status, Voucher.Status.FINAL)
        self.assertEqual(inv.voucher.pk, kept)

    def test_cancel_twice_rejected(self):
        inv = self.register(warehouse=self.wh)
        sp.cancel_purchase(inv, self.user)
        inv.refresh_from_db()
        with self.assertRaises(ValidationError):
            sp.cancel_purchase(inv, self.user)

    def test_cancel_blocked_when_paid(self):
        inv = self.register()
        sp.pay_purchase(inv, self.user, D('500'), account=self.bank)
        inv.refresh_from_db()
        with self.assertRaises(ValidationError):
            sp.cancel_purchase(inv, self.user)

    def test_pay_after_cancel_rejected(self):
        inv = self.register()
        sp.cancel_purchase(inv, self.user)
        inv.refresh_from_db()
        with self.assertRaises(ValidationError):
            sp.pay_purchase(inv, self.user, D('100'), account=self.bank)
