# -*- coding: utf-8 -*-
"""تست ماژول فروش (M6) — حلقهٔ اتصال «انبار ← حسابداری».

پوشش: صدور فاکتور فروش ← سند نهایی + حوالهٔ خروج، بهای تمام‌شدهٔ کالای
فروش‌رفته، وصول جزئی/کامل، ابطال با برگشت کالا و سند، و عایق‌بودن شرکتی.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from companies.models import Company
from accounts.models import CompanyMember
from inventory.models import Product, Warehouse, WarehouseDoc, WarehouseStaff
from inventory.services.stock import get_balance
from ledger.models import Account, LedgerSetting, Party, Voucher
from ledger.services.fiscal import create_fiscal_year

from . import services_purchases as sp
from . import services_sales as ss
from .models import Invoice

D = Decimal
D1 = date(2026, 4, 1)  # داخل سال مالی ۱۴۰۴


class SaleTestMixin:
    """زیرساخت: شرکت با تنظیمات کامل + انبار، کالا، خرید اولیه و مشتری."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='seller1', password='x12345!')
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')
        self.bank = self._acc('1020', 'صندوق', Account.Type.ASSET, Account.Nature.DEBIT)
        self.ar = self._acc('1101', 'حساب‌های دریافتنی', Account.Type.ASSET, Account.Nature.DEBIT)
        self.sales = self._acc('5001', 'فروش', Account.Type.INCOME, Account.Nature.CREDIT)
        self.cogs = self._acc('5002', 'بهای تمام‌شدهٔ کالای فروش‌رفته',
                              Account.Type.EXPENSE, Account.Nature.DEBIT)
        self.goods = self._acc('1203', 'موجودی کالا', Account.Type.ASSET, Account.Nature.DEBIT)
        self.vat_out = self._acc('1205', 'مالیات خروجی', Account.Type.LIABILITY, Account.Nature.CREDIT)
        self.ap = self._acc('2101', 'حساب‌های پرداختنی', Account.Type.LIABILITY, Account.Nature.CREDIT)
        LedgerSetting.objects.create(
            company=self.company, ar_account=self.ar, sales_account=self.sales,
            cogs_account=self.cogs, inventory_account=self.goods,
            vat_output_account=self.vat_out, ap_account=self.ap,
            purchase_account=self.goods, vat_input_account=self.vat_out)
        self.fy = create_fiscal_year(self.company, self.user, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.customer = Party.objects.create(company=self.company, name='مشتری اول')
        self.supplier = Party.objects.create(company=self.company, name='فروشنده')
        self.wh = Warehouse.objects.create(company=self.company, name='انبار مرکزی', is_main=True)
        CompanyMember.objects.create(user=self.user, company=self.company, status='active')
        staff = WarehouseStaff.objects.create(user=self.user, company=self.company, is_active=True)
        staff.warehouses.set([self.wh])
        self.p1 = Product.objects.create(company=self.company, sku='P1', name='کالا الف',
                                         purchase_price=D('1000'))
        self.p2 = Product.objects.create(company=self.company, sku='P2', name='کالا ب',
                                         purchase_price=D('2000'))
        self.other_customer = Party.objects.create(company=self.other, name='مشتری پاراگراف')
        self.other_product = Product.objects.create(company=self.other, sku='X1', name='کالا پاراگراف')
        # موجودی اولیه: ۵ عدد از p1 و ۴ عدد از p2 با بهای ۱۰۰۰/۲۰۰۰
        self.stock()

    def _acc(self, code, name, type_, nature):
        return Account.objects.create(company=self.company, code=code, name=name,
                                      type=type_, nature=nature)

    def stock(self):
        sp.register_purchase(self.company, self.user, supplier=self.supplier, date=D1,
                             warehouse=self.wh,
                             lines=self.lines((self.p1, 5, D('1000')), (self.p2, 4, D('2000'))))

    def lines(self, *rows):
        """(*[(کالا, مقدار, قیمت[, تخفیف]), ...]) → لیست قلم خام"""
        out = []
        for row in rows:
            product, qty, price = row[0], row[1], row[2]
            out.append({'product': product, 'qty': qty, 'unit_price': price,
                        'discount': row[3] if len(row) > 3 else 0,
                        'description': product.name if product else 'خدمت'})
        return out

    def sell(self, **kw):
        kw.setdefault('date', D1)
        kw.setdefault('customer', self.customer)
        kw.setdefault('warehouse', self.wh)          # مسیر پیش‌فرض: فروشِ انباردار
        kw.setdefault('lines', self.lines((self.p1, 2, D('1500'))))
        return ss.issue_sale(self.company, self.user, **kw)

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


class IssueTests(SaleTestMixin, TestCase):
    """صدور فاکتور: جمع‌ها، سند نهایی، حوالهٔ خروج و بهای تمام‌شده."""

    def test_totals_with_discount_and_vat(self):
        inv = self.sell(lines=self.lines((self.p1, 3, D('2000'), D('1000'))),
                        vat_rate=D('9'))
        self.assertEqual(inv.total, D('5000'))
        self.assertEqual(inv.vat_total, D('450'))
        self.assertEqual(inv.paid_amount, D('0'))
        self.assertEqual(inv.balance, D('5450'))
        self.assertEqual(inv.status, Invoice.Status.ISSUED)
        self.assertIsNotNone(inv.number)

    def test_voucher_finalized_and_balanced(self):
        inv = self.sell(lines=self.lines((self.p1, 3, D('2000'), D('1000'))),
                        vat_rate=D('9'))
        # وضعیت را از دیتابیس بخوان: ``finalize_voucher`` روی یک نمونهٔ قفل‌شده کار می‌کند
        voucher = Voucher.objects.get(pk=inv.voucher_id)
        debit, credit, per = self.side(voucher)
        self.assertEqual(debit, credit)
        self.assertEqual(voucher.status, Voucher.Status.FINAL)
        self.assertEqual(per[self.ar.pk][0], D('5450'))       # دریافتنی: کل + مالیات
        self.assertEqual(per[self.sales.pk][1], D('5000'))    # فروش
        self.assertEqual(per[self.vat_out.pk][1], D('450'))   # مالیات خروجی

    def test_cogs_posted_from_stock_cost(self):
        """بهای فروش‌رفته از هزینهٔ میانگینِ موجودی ساخته می‌شود، نه از قیمت فروش."""
        inv = self.sell(lines=self.lines((self.p1, 2, D('1500'))))
        self.assertEqual(inv.cost_total, D('2000'))            # ۲ × بهای ۱۰۰۰
        self.assertEqual(inv.lines.get(product=self.p1).unit_cost, D('1000'))
        _, _, per = self.side(inv.voucher)
        self.assertEqual(per[self.cogs.pk][0], D('2000'))      # بده: بهای تمام‌شده
        self.assertEqual(per[self.goods.pk][1], D('2000'))     # بستانکار: موجودی کالا

    def test_delivery_approved_and_stock_reduced(self):
        inv = self.sell(lines=self.lines((self.p1, 2, D('1500')), (self.p2, 1, D('3000'))))
        doc = WarehouseDoc.objects.get(pk=inv.delivery_id)
        self.assertEqual(doc.kind, WarehouseDoc.Kind.ISSUE)
        self.assertEqual(doc.status, WarehouseDoc.Status.APPROVED)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('3'))
        self.assertEqual(get_balance(self.company, self.wh, self.p2).qty, D('3'))
        self.assertEqual(inv.cost_total, D('4000'))

    def test_duplicate_products_merged_in_delivery(self):
        inv = self.sell(lines=self.lines((self.p1, 1, D('1500')), (self.p1, 4, D('1600'))))
        self.assertEqual(inv.lines.count(), 2)
        doc = WarehouseDoc.objects.get(pk=inv.delivery_id)
        self.assertEqual(doc.lines.count(), 1)
        self.assertEqual(doc.lines.get().qty, D('5'))

    def test_without_warehouse_no_delivery_no_cogs(self):
        inv = self.sell(warehouse=None, lines=[{'description': 'خدمات پشتیبانی',
                                                'qty': 1, 'unit_price': D('500000')}])
        self.assertIsNone(inv.delivery)
        self.assertEqual(inv.cost_total, D('0'))
        _, _, per = self.side(inv.voucher)
        self.assertNotIn(self.cogs.pk, per)
        self.assertNotIn(self.goods.pk, per)
        self.assertEqual(per[self.sales.pk][1], D('500000'))

    def test_warehouse_requires_product(self):
        with self.assertRaises(ValidationError):
            self.sell(lines=[{'description': 'خدمات', 'qty': 1, 'unit_price': D('1000')}])
        self.assertEqual(Invoice.objects.count(), 0)

    def test_insufficient_stock_rolls_back_everything(self):
        with self.assertRaises(ValidationError):
            self.sell(lines=self.lines((self.p1, 99, D('1500'))))
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(WarehouseDoc.objects.count(), 1)   # فقط رسیدِ خرید اولیه
        self.assertEqual(Voucher.objects.count(), 1)        # فقط سندِ رسیدِ خرید
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('5'))

    def test_sequential_number_per_company(self):
        first = self.sell().number
        second = self.sell().number
        self.assertEqual((first, second), (1, 2))

    def test_closed_fiscal_year_rejected(self):
        with self.assertRaises(ValidationError):
            self.sell(date=date(2030, 1, 1))
        self.assertEqual(Invoice.objects.count(), 0)

    def test_foreign_customer_rejected(self):
        with self.assertRaises(ValidationError):
            self.sell(customer=self.other_customer)

    def test_foreign_product_rejected(self):
        with self.assertRaises(ValidationError):
            self.sell(lines=self.lines((self.other_product, 1, D('1000'))))

    def test_empty_lines_rejected(self):
        with self.assertRaises(ValidationError):
            self.sell(lines=[])

    def test_other_company_unaffected(self):
        self.sell()
        self.assertEqual(Invoice.objects.filter(company=self.other).count(), 0)
        self.assertEqual(Invoice.objects.filter(company=self.company).count(), 1)


class PaymentTests(SaleTestMixin, TestCase):
    """وصول: جزئی/کامل، سقفِ مبلغ و وضعیت فاکتور."""

    def test_partial_then_full_payment(self):
        inv = self.sell(lines=self.lines((self.p1, 2, D('1000'))), vat_rate=D('9'))
        total = inv.total + inv.vat_total
        ss.receive_payment(inv, self.user, D('1000'), account=self.bank)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.PARTIAL)
        self.assertEqual(inv.paid_amount, D('1000'))
        self.assertEqual(inv.balance, total - D('1000'))
        ss.receive_payment(inv, self.user, total - D('1000'), account=self.bank)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.PAID)
        self.assertEqual(inv.balance, D('0'))

    def test_balance_includes_vat(self):
        inv = self.sell(lines=self.lines((self.p1, 2, D('1000'))), vat_rate=D('9'))
        ss.receive_payment(inv, self.user, inv.total, account=self.bank)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.PARTIAL)
        self.assertEqual(inv.balance, inv.vat_total)

    def test_overpayment_rejected(self):
        inv = self.sell(lines=self.lines((self.p1, 2, D('1000'))))
        with self.assertRaises(ValidationError):
            ss.receive_payment(inv, self.user, inv.balance + D('1'), account=self.bank)

    def test_zero_or_negative_amount_rejected(self):
        inv = self.sell()
        for bad in (D('0'), D('-5')):
            with self.assertRaises(ValidationError):
                ss.receive_payment(inv, self.user, bad, account=self.bank)

    def test_receive_after_cancel_rejected(self):
        inv = self.sell()
        ss.cancel_sale(inv, self.user)
        inv.refresh_from_db()
        with self.assertRaises(ValidationError):
            ss.receive_payment(inv, self.user, D('100'), account=self.bank)


class CancelTests(SaleTestMixin, TestCase):
    """ابطال: برگشت کالا به انبار + سندِ برگشت، بدون دست‌کاری سندهای قبلی."""

    def test_cancel_reverses_stock_and_books(self):
        inv = self.sell(lines=self.lines((self.p1, 2, D('1500'))))
        kept = inv.voucher.pk
        ss.cancel_sale(inv, self.user, note='لغو آزمایش')
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.CANCELLED)
        self.assertEqual(WarehouseDoc.objects.get(pk=inv.delivery_id).status,
                         WarehouseDoc.Status.CANCELLED)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('5'))
        self.assertEqual(Voucher.objects.get(pk=kept).status, Voucher.Status.FINAL)

    def test_cancel_without_warehouse_ok(self):
        inv = self.sell(warehouse=None,
                        lines=[{'description': 'خدمات', 'qty': 1, 'unit_price': D('100')}])
        ss.cancel_sale(inv, self.user)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.CANCELLED)

    def test_cancel_twice_rejected(self):
        inv = self.sell()
        ss.cancel_sale(inv, self.user)
        with self.assertRaises(ValidationError):
            ss.cancel_sale(inv, self.user)

    def test_cancel_blocked_when_paid(self):
        inv = self.sell()
        ss.receive_payment(inv, self.user, D('500'), account=self.bank)
        inv.refresh_from_db()
        with self.assertRaises(ValidationError):
            ss.cancel_sale(inv, self.user)


class DeliveryLookupTests(SaleTestMixin, TestCase):
    def test_delivery_of(self):
        inv = self.sell()
        self.assertEqual(ss.delivery_of(inv), inv.delivery)
        self.assertIsNone(ss.delivery_of(None))
        other = self.sell()
        self.assertEqual(ss.delivery_of(other).company_id, self.company.pk)
