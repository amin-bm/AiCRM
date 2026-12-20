# -*- coding: utf-8 -*-
"""تست‌های گزارش‌های مالی (finreports)."""
import re
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import CompanyMember, Role
from ledger.models import Account, AccountRole, MemberAccess
from ledger.services.access import user_can
from ledger.services.fiscal import create_fiscal_year
from ledger.services.vouchers import finalize_voucher
from ledger.tests import LedgerTestMixin

from .services import reports

D = Decimal
User = get_user_model()


class ReportServiceTests(LedgerTestMixin, TestCase):
    """محتوای گزارش‌ها از روی اسناد نهایی‌شده."""

    def _post(self, pairs, fy=None):
        return finalize_voucher(self.make_voucher(pairs, fy=fy), self.user)

    def test_trial_balance_balanced(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        data = reports.get_trial_balance(self.company, self.fy)
        self.assertFalse(data['empty'])
        self.assertTrue(data['balanced'])
        self.assertEqual(data['total_debit'], D('1000'))
        self.assertEqual(data['total_credit'], D('1000'))
        row = next(r for r in data['rows'] if r['account'] == self.bank)
        self.assertEqual(row['balance'], D('1000'))
        self.assertEqual(row['balance_type'], 'debtor')

    def test_draft_excluded(self):
        self.make_voucher([(self.bank, D('500'), 0), (self.sales, 0, D('500'))])
        data = reports.get_trial_balance(self.company, self.fy)
        self.assertEqual(data['total_debit'], D('0'))
        self.assertTrue(data['balanced'])

    def test_pnl_and_balance_sheet(self):
        self._post([(self.bank, D('1000'), 0), (self.capital, 0, D('1000'))])
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        self._post([(self.expense, D('400'), 0), (self.bank, 0, D('400'))])
        pnl = reports.profit_and_loss(self.company, self.fy)
        self.assertEqual(pnl['income_total'], D('1000'))
        self.assertEqual(pnl['expense_total'], D('400'))
        self.assertEqual(pnl['net_profit'], D('600'))
        self.assertEqual(pnl['net_loss'], D('0'))
        bs = reports.balance_sheet(self.company, self.fy)
        self.assertEqual(bs['assets_total'], D('1600'))
        self.assertEqual(bs['liabilities_total'], D('0'))
        self.assertEqual(bs['equity_total'], D('1600'))
        self.assertTrue(bs['equation_ok'])

    def test_company_isolation(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        data = reports.get_trial_balance(self.other, self.other_fy)
        self.assertEqual(data['total_debit'], D('0'))

    def test_none_fiscal_year(self):
        data = reports.get_trial_balance(self.company, None)
        self.assertTrue(data['empty'])
        pnl = reports.profit_and_loss(self.company, None)
        self.assertTrue(pnl['empty'])

    def test_resolve_fiscal_year(self):
        self.assertEqual(reports.resolve_fiscal_year(self.company), self.fy)
        self.assertEqual(reports.resolve_fiscal_year(self.company, str(self.fy.pk)), self.fy)
        self.assertIsNone(reports.resolve_fiscal_year(self.company, '999999'))
        self.assertIsNone(reports.resolve_fiscal_year(self.company, 'abc'))
        fy2 = create_fiscal_year(self.company, self.user, '۱۴۰۵',
                                 date(2027, 3, 21), date(2028, 3, 20))
        self.assertEqual(reports.resolve_fiscal_year(self.company, str(fy2.pk)), fy2)


class ReportViewTests(LedgerTestMixin, TestCase):
    """گیت‌های دسترسی و رندر صفحات گزارش."""

    def setUp(self):
        super().setUp()
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)

    def _grant(self, perms):
        role = AccountRole.objects.create(
            company=self.company, name='نقش‌تست-' + perms[0],
            permissions=list(perms), created_by=self.user)
        MemberAccess.objects.create(member=self.membership, role=role)

    def test_anonymous_redirected(self):
        r = self.client.get('/reports/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'].lower())

    def test_member_without_access_denied(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/reports/').status_code, 403)
        self.assertEqual(self.client.get('/reports/trial-balance/').status_code, 403)

    def test_superuser_allowed(self):
        self.user.is_superuser = True
        self.user.save()
        self.client.force_login(self.user)
        for url in ('/reports/', '/reports/trial-balance/',
                    '/reports/pnl/', '/reports/balance-sheet/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_view_perm_allows_hub_and_tb_only(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/reports/').status_code, 200)
        self.assertEqual(self.client.get('/reports/trial-balance/').status_code, 200)
        self.assertEqual(self.client.get('/reports/pnl/').status_code, 403)
        self.assertEqual(self.client.get('/reports/balance-sheet/').status_code, 403)

    def test_financial_perm_allows_all(self):
        self._grant(['report.view', 'report.financial'])
        self.client.force_login(self.user)
        for url in ('/reports/', '/reports/trial-balance/',
                    '/reports/pnl/', '/reports/balance-sheet/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_trial_balance_page_renders_balance_cells(self):
        """رگرسیون: ستون «مانده»ی تراز آزمایشی واقعاً عدد دارد.

        نام کلید ردیف یک‌بار ``amount`` شد درحالی‌که قالب ``balance`` را
        می‌خواست؛ دیکشنریِ بی‌کلید در قالب بی‌صدا تهی می‌دهد، پس ستون
        «مانده» خالی رندر می‌شد و هیچ تستی نمی‌شکست. این تست روی
        *خروجی رندرشده* نگاه می‌کند نه روی دیکشنری سرویس، تا همان اشتباه
        دوباره بی‌سروصدا نگذرد.
        """
        self._grant(['report.view'])
        finalize_voucher(
            self.make_voucher([(self.bank, D('1500'), D('0')),
                               (self.sales, D('0'), D('1500'))]), self.user)
        self.client.force_login(self.user)
        r = self.client.get('/reports/trial-balance/', {'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('1500', html)
        num_cells = re.findall(r'<td class="num">([^<]*)</td>', html)
        self.assertTrue(num_cells, 'هیچ سلول عددی رندر نشد')
        self.assertEqual([c for c in num_cells if not c.strip()], [],
                         'سلول عددی تهی رندر شد (کلید ستون با قالب نمی‌خواند)')

    def test_user_can_helper(self):
        self._grant(['report.view'])
        self.assertTrue(user_can(self.user, self.company, 'report.view'))
        self.assertFalse(user_can(self.user, self.company, 'report.financial'))
        self.assertFalse(user_can(self.user, self.other, 'report.view'))
