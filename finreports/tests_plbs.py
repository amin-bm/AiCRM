# -*- coding: utf-8 -*-
"""تست صورت سود و زیان و ترازنامه با بازهٔ دلخواه (services + views).

مهم‌ترین تعهد این دو گزارش این است که با ورودیِ خراب یا نامعتبر، «عددِ بی‌ربط»
 produce نکنند؛ پس بیشترِ تست‌ها پایین همین فایل روی همان رفتار تمرکز دارند.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import CompanyMember, Role
from ledger.models import Account, AccountRole, MemberAccess
from ledger.services.vouchers import finalize_voucher
from ledger.tests import LedgerTestMixin

from .services import reports

D = Decimal
User = get_user_model()


class PnLRangeTests(LedgerTestMixin, TestCase):
    """صورت سود و زیان: بازه، بازهٔ نامعتبر و ساختارِ «بدون عدد»."""

    def _post(self, pairs, when=None):
        kw = {'when': when} if when else {}
        return finalize_voucher(self.make_voucher(pairs, fy=self.fy, **kw), self.user)

    def test_full_year_totals(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        res = reports.profit_and_loss(self.company, self.fy)
        self.assertTrue(res['dates_ok'])
        self.assertEqual(res['error'], 'ok')
        self.assertEqual(res['income_total'], D('1000'))
        self.assertEqual(res['expense_total'], D('0'))
        self.assertEqual(res['net'], D('1000'))
        self.assertEqual(res['net_profit'], D('1000'))
        self.assertEqual(res['net_loss'], D('0'))
        self.assertEqual(res['margin'], D('100'))
        self.assertTrue(res['equation_ok'])
        self.assertFalse(res['empty'])

    def test_range_limits_postings(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))],
                   when=date(2026, 4, 1))
        self._post([(self.bank, D('2000'), 0), (self.sales, 0, D('2000'))],
                   when=date(2026, 9, 1))
        full = reports.profit_and_loss(self.company, self.fy)
        part = reports.profit_and_loss(self.company, self.fy,
                                       start=date(2026, 8, 1), end=date(2026, 10, 1))
        self.assertEqual(full['income_total'], D('3000'))
        self.assertEqual(part['income_total'], D('2000'))
        self.assertEqual(part['start'], date(2026, 8, 1))
        self.assertEqual(part['end'], date(2026, 10, 1))

    def test_inverted_range_shows_nothing(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        res = reports.profit_and_loss(self.company, self.fy,
                                      start=date(2026, 12, 1), end=date(2026, 1, 1))
        self.assertFalse(res['dates_ok'])
        self.assertEqual(res['error'], 'inverted')
        self.assertEqual(res['income_total'], D('0'))
        self.assertEqual(res['expense_total'], D('0'))
        self.assertEqual(res['net'], D('0'))
        self.assertTrue(res['empty'])
        self.assertIsNone(res['margin'])

    def test_range_outside_fy_is_refused(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        res = reports.profit_and_loss(self.company, self.fy,
                                      start=date(2025, 1, 1), end=date(2025, 6, 1))
        self.assertFalse(res['dates_ok'])
        self.assertEqual(res['error'], 'out_of_fy')
        self.assertEqual(res['income_total'], D('0'))
        self.assertTrue(res['empty'])

    def test_shares_and_zero_omission(self):
        other = self._acc('4102', 'سایر درآمدها', Account.Type.INCOME,
                          Account.Nature.CREDIT)
        self._post([(self.bank, D('3000'), 0), (self.sales, 0, D('1000')),
                    (other, 0, D('2000'))])
        res = reports.profit_and_loss(self.company, self.fy)
        self.assertEqual(len(res['income_rows']), 2)
        self.assertEqual(res['omitted_zero'], 0)
        self.assertEqual(sum(r['share'] for r in res['income_rows']), D('100'))
        # حسابِ بدون گردش در صورت نمی‌آید
        self.assertEqual([r['account'].code for r in res['expense_rows']], [])

    def test_unavailable_keeps_same_shape(self):
        good = reports.profit_and_loss(self.company, self.fy)
        bad = reports.pnl_unavailable('dates')
        self.assertEqual(set(bad), set(good))
        self.assertFalse(bad['dates_ok'])
        self.assertEqual(bad['error'], 'dates')
        self.assertTrue(bad['empty'])


class BalanceSheetRangeTests(LedgerTestMixin, TestCase):
    """ترازنامه: معادله، ``as_of`` و ساختارِ «بدون عدد»."""

    def _post(self, pairs, when=None):
        kw = {'when': when} if when else {}
        return finalize_voucher(self.make_voucher(pairs, fy=self.fy, **kw), self.user)

    def test_equation_holds(self):
        self._post([(self.bank, D('5000'), 0), (self.capital, 0, D('5000'))])
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))],
                   when=date(2026, 9, 1))
        res = reports.balance_sheet(self.company, self.fy)
        self.assertTrue(res['dates_ok'])
        self.assertFalse(res['empty'])
        self.assertEqual(res['assets_total'], D('6000'))
        self.assertEqual(res['liabilities_total'], D('0'))
        self.assertEqual(res['equity_accounts_total'], D('5000'))
        self.assertEqual(res['retained_earnings'], D('1000'))
        self.assertEqual(res['current_period_result'], D('1000'))
        self.assertEqual(res['opening_result'], D('0'))
        self.assertEqual(res['equity_total'], D('6000'))
        self.assertTrue(res['equation_ok'])
        self.assertTrue(res['equity_roll_ok'])

    def test_as_of_within_fy(self):
        self._post([(self.bank, D('5000'), 0), (self.capital, 0, D('5000'))],
                   when=date(2026, 4, 1))
        self._post([(self.bank, D('7000'), 0), (self.capital, 0, D('7000'))],
                   when=date(2026, 11, 1))
        res = reports.balance_sheet(self.company, self.fy, as_of=date(2026, 6, 30))
        self.assertTrue(res['dates_ok'])
        self.assertEqual(res['as_of'], date(2026, 6, 30))
        self.assertEqual(res['assets_total'], D('5000'))
        self.assertEqual(res['assets_rows'][0]['opening'], D('0'))
        self.assertEqual(res['assets_rows'][0]['movement'], D('5000'))
        self.assertEqual(res['assets_rows'][0]['amount'], D('5000'))

    def test_as_of_before_fy_start_is_refused(self):
        self._post([(self.bank, D('5000'), 0), (self.capital, 0, D('5000'))])
        res = reports.balance_sheet(self.company, self.fy, as_of=date(2026, 3, 20))
        self.assertFalse(res['dates_ok'])
        self.assertEqual(res['error'], 'out_of_fy')
        self.assertEqual(res['assets_total'], D('0'))
        self.assertEqual(res['liabilities_total'], D('0'))
        self.assertEqual(res['equity_total'], D('0'))
        self.assertEqual(res['assets_rows'], [])
        self.assertTrue(res['empty'])

    def test_unavailable_keeps_same_shape(self):
        good = reports.balance_sheet(self.company, self.fy)
        bad = reports.bs_unavailable('dates')
        self.assertEqual(set(bad), set(good))
        self.assertFalse(bad['dates_ok'])
        self.assertEqual(bad['error'], 'dates')
        self.assertTrue(bad['empty'])


class PnLViewTests(LedgerTestMixin, TestCase):
    """رندر صورت سود و زیان با بازهٔ کاربر."""

    def setUp(self):
        super().setUp()
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(company=self.company, name='نقش-مالی',
                                          permissions=['report.view', 'report.financial'],
                                          created_by=self.user)
        MemberAccess.objects.create(member=self.membership, role=role)
        self.client.force_login(self.user)

    def test_default_full_year(self):
        finalize_voucher(self.make_voucher([(self.bank, D('1000'), 0),
                                            (self.sales, 0, D('1000'))], fy=self.fy),
                         self.user)
        r = self.client.get('/reports/pnl/')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('1000', body)
        self.assertIn('سود دوره', body)

    def test_filtered_range(self):
        finalize_voucher(self.make_voucher([(self.bank, D('1000'), 0),
                                            (self.sales, 0, D('1000'))],
                                           fy=self.fy, when=date(2026, 4, 1)), self.user)
        finalize_voucher(self.make_voucher([(self.bank, D('9000'), 0),
                                            (self.sales, 0, D('9000'))],
                                           fy=self.fy, when=date(2026, 10, 1)), self.user)
        r = self.client.get('/reports/pnl/?start=2026-09-01&end=2026-10-31')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('9000', body)
        self.assertNotIn('1000', body)          # سندِ خارج از بازه نباید بیاید
        self.assertIn('name="start"', body)

    def test_bad_date_shows_no_number(self):
        finalize_voucher(self.make_voucher([(self.bank, D('1000'), 0),
                                            (self.sales, 0, D('1000'))], fy=self.fy),
                         self.user)
        r = self.client.get('/reports/pnl/?start=not-a-date&end=2026-12-31')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('تاریخ نامعتبر', body)
        self.assertNotIn('سود دوره', body)
        self.assertNotIn('>1000<', body)

    def test_inverted_range_message(self):
        r = self.client.get('/reports/pnl/?start=2026-12-01&end=2026-04-01')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('وارونه', body)
        self.assertNotIn('سود دوره', body)


class BalanceSheetViewTests(LedgerTestMixin, TestCase):
    """رندر ترازنامه با ``as_of`` کاربر."""

    def setUp(self):
        super().setUp()
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(company=self.company, name='نقش-مالی-۲',
                                          permissions=['report.view', 'report.financial'],
                                          created_by=self.user)
        MemberAccess.objects.create(member=self.membership, role=role)
        self.client.force_login(self.user)
        finalize_voucher(self.make_voucher([(self.bank, D('5000'), 0),
                                            (self.capital, 0, D('5000'))],
                                           fy=self.fy, when=date(2026, 4, 1)), self.user)

    def test_default_end_of_fy(self):
        r = self.client.get('/reports/balance-sheet/')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('5000', body)
        self.assertIn('برقرار', body)
        self.assertIn('name="as_of"', body)

    def test_as_of_within_fy(self):
        r = self.client.get('/reports/balance-sheet/?as_of=2026-04-30')
        self.assertEqual(r.status_code, 200)
        self.assertIn('5000', r.content.decode())

    def test_as_of_out_of_fy_shows_nothing(self):
        r = self.client.get('/reports/balance-sheet/?as_of=2026-03-20')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('بیرون از مرزهای سال مالی', body)
        self.assertNotIn('>5000<', body)

    def test_bad_as_of_shows_nothing(self):
        r = self.client.get('/reports/balance-sheet/?as_of=abc')
        self.assertEqual(r.status_code, 200)
        self.assertIn('تاریخ خوانده نشد', r.content.decode())
