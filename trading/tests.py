# -*- coding: utf-8 -*-
"""تست‌های ماژول فروش (تریدینگ).

پوشش: محاسبهٔ جمع فاکتور، سند حسابداری صدور، تبدیل پیش‌فاکتور،
وصول جزئی/کامل، ابطال با اثر خالص صفر، و عایق‌بودن شرکتی.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from companies.models import Company
from ledger.models import Account, LedgerSetting, Party, Voucher
from ledger.services.fiscal import create_fiscal_year

from ledger.services.vouchers import trial_balance

from . import services
from .models import Invoice, Quote

D = Decimal
D1 = date(2026, 4, 1)  # داخل سال مالی ۱۴۰۴


class TradingTestMixin:
    """زیرساخت: شرکت با تنظیمات کامل حسابداری + مشتری و سال مالی."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='sales1', password='x12345!')
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')
        self.ar = self._acc('1201', 'حساب‌های دریافتنی', Account.Type.ASSET, Account.Nature.DEBIT)
        self.sales = self._acc('4101', 'فروش', Account.Type.INCOME, Account.Nature.CREDIT)
        self.vat = self._acc('2103', 'مالیات خروجی', Account.Type.LIABILITY, Account.Nature.CREDIT)
        self.bank = self._acc('1101', 'بانک', Account.Type.ASSET, Account.Nature.DEBIT)
        LedgerSetting.objects.create(company=self.company, ar_account=self.ar,
                                     sales_account=self.sales,
                                     vat_output_account=self.vat)
        self.fy = create_fiscal_year(self.company, self.user, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.other_fy = create_fiscal_year(self.other, self.user, '۱۴۰۴',
                                           date(2026, 3, 21), date(2027, 3, 20))
        self.customer = Party.objects.create(company=self.company, name='مشتری اول')

    def _acc(self, code, name, type_, nature):
        return Account.objects.create(company=self.company, code=code, name=name,
                                      type=type_, nature=nature)

    def lines(self, *triples):
        """(*[(شرح, مقدار, قیمت[, تخفیف]), ...]) -> لیست قلم خام"""
        out = []
        for row in triples:
            desc, qty, price = row[0], row[1], row[2]
            disc = row[3] if len(row) > 3 else 0
            out.append({'description': desc, 'qty': qty,
                        'unit_price': price, 'discount': disc})
        return out

    def account_balances(self):
        """{account_id: مانده خالص} از تراز آزمایشی تا پایان سال مالی."""
        return {row['account_id']: row['balance']
                for row in trial_balance(self.company, self.fy)}


class QuoteTests(TradingTestMixin, TestCase):
    """پیش‌فاکتور: جمع‌ها، قلم‌ها، شماره‌گذاری، اعتبارسنجی."""

    def test_totals_with_discount(self):
        q = services.create_quote(
            self.company, self.user, customer=self.customer, date=D1,
            lines=self.lines(('کالا الف', 2, D('1000'), D('500')),
                             ('کالا ب', 1, D('2000'))))
        self.assertEqual(q.subtotal, D('4000'))
        self.assertEqual(q.discount_total, D('500'))
        self.assertEqual(q.total, D('3500'))
        self.assertEqual(q.lines.count(), 2)
        self.assertEqual(q.lines.first().line_total, D('1500'))

    def test_sequential_number_per_company(self):
        q1 = services.create_quote(self.company, self.user, customer=self.customer,
                                   date=D1, lines=self.lines(('x', 1, 10)))
        q2 = services.create_quote(self.company, self.user, customer=self.customer,
                                   date=D1, lines=self.lines(('x', 1, 10)))
        self.assertEqual((q1.number, q2.number), (1, 2))

    def test_empty_lines_rejected(self):
        with self.assertRaises(ValidationError):
            services.create_quote(self.company, self.user, customer=self.customer,
                                  date=D1, lines=[])

    def test_discount_over_line_rejected(self):
        with self.assertRaises(ValidationError):
            services.create_quote(self.company, self.user, customer=self.customer,
                                  date=D1, lines=self.lines(('x', 1, 100, 150)))

    def test_other_company_customer_rejected(self):
        alien = Party.objects.create(company=self.other, name='مشتری شرکت دیگر')
        with self.assertRaises(ValidationError):
            services.create_quote(self.company, self.user, customer=alien,
                                  date=D1, lines=self.lines(('x', 1, 10)))

    def test_cancel_draft(self):
        q = services.create_quote(self.company, self.user, customer=self.customer,
                                  date=D1, lines=self.lines(('x', 1, 10)))
        services.cancel_quote(q, self.user)
        q.refresh_from_db()
        self.assertEqual(q.status, Quote.Status.CANCELLED)


class InvoiceIssueTests(TradingTestMixin, TestCase):
    """صدور فاکتور: سند قطعی نهایی، تراز بودن، مالیات، عایق شرکتی."""

    def test_voucher_linked_and_balanced(self):
        inv = services.issue_invoice(
            self.company, self.user, customer=self.customer, date=D1,
            lines=self.lines(('کالا', 3, D('1000'))))
        self.assertEqual(inv.status, Invoice.Status.ISSUED)
        self.assertEqual(inv.vat_total, D('0'))
        self.assertIsNotNone(inv.voucher)
        self.assertEqual(inv.voucher.voucher_type, Voucher.Type.SALES)
        # AR باید ۳۰۰۰ بدهکار شود
        bal = self.account_balances()
        self.assertEqual(bal.get(self.ar.pk), D('3000'))
        self.assertEqual(bal.get(self.sales.pk), D('-3000'))

    def test_vat_computed_and_posted(self):
        inv = services.issue_invoice(
            self.company, self.user, customer=self.customer, date=D1,
            lines=self.lines(('کالا', 1, D('10000'))), vat_rate=D('9'))
        self.assertEqual(inv.vat_total, D('900'))
        bal = self.account_balances()
        self.assertEqual(bal.get(self.ar.pk), D('10900'))
        self.assertEqual(bal.get(self.vat.pk), D('-900'))

    def test_missing_settings_rejected(self):
        LedgerSetting.objects.filter(company=self.company).delete()
        self.company = Company.objects.get(pk=self.company.pk)  # پاک‌سازی کش رابطه
        with self.assertRaises(ValidationError):
            services.issue_invoice(self.company, self.user, customer=self.customer,
                                   date=D1, lines=self.lines(('x', 1, 10)))

    def test_date_outside_fiscal_year_rejected(self):
        with self.assertRaises(ValidationError):
            services.issue_invoice(self.company, self.user, customer=self.customer,
                                   date=date(2025, 1, 1),
                                   lines=self.lines(('x', 1, 10)))

    def test_other_company_fy_rejected(self):
        with self.assertRaises(ValidationError):
            services.issue_invoice(self.company, self.user, customer=self.customer,
                                   date=D1, fiscal_year=self.other_fy,
                                   lines=self.lines(('x', 1, 10)))

    def test_cancel_reverses_to_zero(self):
        inv = services.issue_invoice(self.company, self.user, customer=self.customer,
                                     date=D1, lines=self.lines(('x', 1, D('2500'))))
        services.cancel_invoice(inv, self.user)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.CANCELLED)
        # اثر خالص صفر: مانده AR باید صفر شود (تراز می‌تواند None یا 0.00 برگرداند)
        self.assertEqual(self.account_balances().get(self.ar.pk) or D(0), D(0))


class ConvertQuoteTests(TradingTestMixin, TestCase):
    """تبدیل پیش‌فاکتور به فاکتور."""

    def test_convert_creates_invoice_and_marks_quote(self):
        q = services.create_quote(self.company, self.user, customer=self.customer,
                                  date=D1,
                                  lines=self.lines(('کالا', 2, D('500'), D('100'))))
        inv = services.convert_quote(q, self.user, vat_rate=D('9'))
        self.assertEqual(inv.quote, q)
        self.assertEqual(inv.total, D('900'))       # ۲×۵۰۰ − ۱۰۰
        self.assertEqual(inv.vat_total, D('81'))    # ۹٪ روی ۹۰۰
        self.assertEqual(inv.status, Invoice.Status.ISSUED)
        q.refresh_from_db()
        self.assertEqual(q.status, Quote.Status.CONVERTED)

    def test_double_convert_rejected(self):
        q = services.create_quote(self.company, self.user, customer=self.customer,
                                  date=D1, lines=self.lines(('x', 1, 10)))
        services.convert_quote(q, self.user)
        with self.assertRaises(ValidationError):
            services.convert_quote(q, self.user)


class PaymentTests(TradingTestMixin, TestCase):
    """وصول جزئی/کامل وجه."""

    def _issued(self):
        return services.issue_invoice(self.company, self.user, customer=self.customer,
                                      date=D1, lines=self.lines(('x', 1, D('1000'))))

    def test_partial_then_full_payment(self):
        inv = self._issued()
        services.record_payment(inv, self.user, D('400'), account=self.bank, date=D1)
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('400'))
        self.assertEqual(inv.status, Invoice.Status.PARTIAL)
        self.assertEqual(inv.balance, D('600'))
        services.record_payment(inv, self.user, D('600'), account=self.bank, date=D1)
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('1000'))
        self.assertEqual(inv.status, Invoice.Status.PAID)

    def test_overpayment_rejected(self):
        inv = self._issued()
        with self.assertRaises(ValidationError):
            services.record_payment(inv, self.user, D('1001'), account=self.bank, date=D1)

    def test_other_company_account_rejected(self):
        alien = Account.objects.create(
            company=self.other, code='1199', name='بانک دیگر',
            type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        inv = self._issued()
        with self.assertRaises(ValidationError):
            services.record_payment(inv, self.user, D('100'), account=alien, date=D1)

    def test_payment_posts_receipt_voucher(self):
        inv = self._issued()
        services.record_payment(inv, self.user, D('300'), account=self.bank, date=D1)
        bal = self.account_balances()
        self.assertEqual(bal.get(self.bank.pk), D('300'))
        self.assertEqual(bal.get(self.ar.pk), D('700'))  # ۱۰۰۰ صدور − ۳۰۰ وصول
