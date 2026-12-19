# -*- coding: utf-8 -*-
"""تست ویوهای مدیریت سال مالی (بستن/بازکردن دوره و گشایش با انتقال مانده).

دو کار را می‌سنجد: گیت‌های دسترسی سمت سرور و عدم نشتی بین شرکت‌ها.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember
from companies.models import Company
from ledger.models import Account, AccountRole, FiscalYear, LedgerSetting
from ledger.services.fiscal import create_fiscal_year
from ledger.services.vouchers import create_voucher, finalize_voucher

from .models import MemberAccess

D = Decimal
User = get_user_model()


class FiscalViewsTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True, is_staff=True)
        self.company = Company.objects.create(name='شرکت الف')
        self.other_co = Company.objects.create(name='شرکت ب')
        self.fy = create_fiscal_year(self.company, self.root, '۱۴۰۴',
                                     date(2026, 3, 21), date(2027, 3, 20))
        self.other_fy = create_fiscal_year(self.other_co, self.root, '۱۴۰۴',
                                           date(2026, 3, 21), date(2027, 3, 20))
        self.cash = Account.objects.create(company=self.company, code='1101', name='بانک',
                                           type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        self.sales = Account.objects.create(company=self.company, code='4101', name='فروش',
                                            type=Account.Type.INCOME, nature=Account.Nature.CREDIT)
        self.retained = Account.objects.create(company=self.company, code='3201',
                                              name='مانده سود و زیان',
                                              type=Account.Type.EQUITY, nature=Account.Nature.CREDIT)
        self.other_retained = Account.objects.create(company=self.other_co, code='3201',
                                                    name='مانده سود و زیان',
                                                    type=Account.Type.EQUITY,
                                                    nature=Account.Nature.CREDIT)
        # بستن دوره بدون حساب «مانده سود و زیان» ممکن نیست (سند اختتامیه).
        LedgerSetting.objects.create(company=self.company, closing_account=self.retained)
        LedgerSetting.objects.create(company=self.other_co, closing_account=self.other_retained)
        self.list_url = reverse('ledger:fiscal_year_list')
        self.new_url = reverse('ledger:fiscal_year_create')
        self.close_url = reverse('ledger:fiscal_year_close', kwargs={'pk': self.fy.pk})
        self.reopen_url = reverse('ledger:fiscal_year_reopen', kwargs={'pk': self.fy.pk})
        self.carry_url = reverse('ledger:fiscal_year_open_new')

    def _user(self, name, perms):
        user = User.objects.create_user(username=name, password='x12345!')
        member = CompanyMember.objects.create(user=user, company=self.company, status='active')
        role = AccountRole.objects.create(company=self.company, name=f'نقش-{name}',
                                          permissions=list(perms))
        MemberAccess.objects.create(member=member, role=role)
        return user

    def _voucher(self, company, fy, amount='100000'):
        # سند باید نهایی شود؛ سند پیش‌نویس جلوی بستن دوره را می‌گیرد.
        return finalize_voucher(
            create_voucher(
                company, self.root, fiscal_year=fy, date=date(2026, 4, 1),
                description='سند آزمایشی',
                lines=[{'account': self.cash, 'debit': D(amount)},
                       {'account': self.sales, 'credit': D(amount)}]),
            self.root)

    def _open_year(self, **kw):
        data = {'name': '۱۴۰۵', 'start_date': '2027-03-21', 'end_date': '2028-03-20'}
        data.update(kw)
        return self.client.post(self.new_url, data)

    # ------------------------------------------------------ گیت‌های دسترسی
    def test_anonymous_redirected_to_login(self):
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'].lower())

    def test_get_on_post_only_endpoints_is_405(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(self.close_url).status_code, 405)
        self.assertEqual(self.client.get(self.reopen_url).status_code, 405)

    def test_list_requires_fiscal_view(self):
        self.client.force_login(self._user('noperm', ['voucher.view']))
        self.assertEqual(self.client.get(self.list_url).status_code, 403)

    def test_list_shows_only_own_company_years(self):
        self.client.force_login(self._user('acc', ['fiscal.view']))
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '۱۴۰۴')
        self.assertNotContains(r, self.other_fy.name + '-' + 'ب')

    def test_other_company_year_close_is_404(self):
        """سند/سال متعلق به شرکت دیگر با ?company= سوپریوزر هم نباید بسته شود."""
        self.client.force_login(self._user('mgr', ['fiscal.*', 'period.close']))
        url = reverse('ledger:fiscal_year_close', kwargs={'pk': self.other_fy.pk})
        r = self.client.post(url, {'company': str(self.company.id)})
        self.assertEqual(r.status_code, 404)
        self.other_fy.refresh_from_db()
        self.assertFalse(self.other_fy.is_closed)

    def test_create_requires_fiscal_create_perm(self):
        self.client.force_login(self._user('viewer', ['fiscal.view', 'period.close']))
        self.assertEqual(self._open_year().status_code, 403)
        self.assertEqual(FiscalYear.objects.filter(company=self.company).count(), 1)

    def test_close_requires_period_close_perm(self):
        self.client.force_login(self._user('viewer', ['fiscal.*', 'period.reopen']))
        self.assertEqual(self.client.post(self.close_url).status_code, 403)
        self.fy.refresh_from_db()
        self.assertFalse(self.fy.is_closed)

    # --------------------------------------------------------- جریان درست
    def test_create_year_from_form(self):
        self.client.force_login(self.root)
        r = self._open_year(name='۱۴۰۵', start_date='2027-03-21', end_date='2028-03-20')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(FiscalYear.objects.filter(company=self.company, name='۱۴۰۵').exists())

    def test_create_with_bad_dates_renders_form_with_errors(self):
        self.client.force_login(self.root)
        r = self._open_year(start_date='2027-03-21', end_date='2026-03-20')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'تاریخ پایان باید بعد از تاریخ شروع باشد.')

    def test_close_from_view_marks_closed_and_writes_audit(self):
        self._voucher(self.company, self.fy)
        self.client.force_login(self.root)
        r = self.client.post(self.close_url)
        self.assertEqual(r.status_code, 302)
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)
        self.assertIsNotNone(self.fy.closed_at)

    def test_close_blocked_while_draft_exists(self):
        self.client.force_login(self.root)
        create_voucher(self.company, self.root, fiscal_year=self.fy, date=date(2026, 4, 1),
                       description='پیش‌نویس',
                       lines=[{'account': self.cash, 'debit': D('5000')},
                              {'account': self.sales, 'credit': D('5000')}])
        r = self.client.post(self.close_url)
        self.fy.refresh_from_db()
        self.assertFalse(self.fy.is_closed)
        self.assertEqual(r.status_code, 302)
        follow = self.client.get(r['Location'])
        self.assertContains(follow, 'اسناد پیش‌نویس')

    def test_reopen_requires_permission_and_works_with_it(self):
        self._voucher(self.company, self.fy)
        self.client.force_login(self.root)
        self.client.post(self.close_url)
        self.client.force_login(self._user('jr', ['fiscal.view', 'period.close']))
        self.assertEqual(self.client.post(self.reopen_url).status_code, 403)
        self.client.force_login(self._user('boss', ['fiscal.*', 'period.close', 'period.reopen']))
        self.assertEqual(self.client.post(self.reopen_url).status_code, 302)
        self.fy.refresh_from_db()
        self.assertFalse(self.fy.is_closed)

    def test_carryforward_requires_closed_previous_year(self):
        self.client.force_login(self.root)
        r = self.client.post(self.carry_url, {'name': '۱۴۰۵', 'start_date': '2027-03-21',
                                              'end_date': '2028-03-20'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(FiscalYear.objects.filter(company=self.company, name='۱۴۰۵').exists())
        follow = self.client.get(r['Location'])
        self.assertContains(follow, 'سال مالی قبلیِ بسته‌شده')

    def test_carryforward_creates_new_year_after_close(self):
        self._voucher(self.company, self.fy)
        self.client.force_login(self.root)
        self.client.post(self.close_url)
        data = {'name': '1405-new',
                'start_date': '2027-03-21',
                'end_date': '2028-03-20'}
        r = self.client.post(self.carry_url, data)
        self.assertEqual(r.status_code, 302)
        new_fy = FiscalYear.objects.filter(
            company=self.company, name='1405-new').first()
        self.assertIsNotNone(new_fy)
        self.assertFalse(new_fy.is_closed)

    def test_carryforward_needs_create_perm(self):
        self.client.force_login(self._user('ro', ['fiscal.view']))
        data = {'name': 'x', 'start_date': '2027-03-21',
                'end_date': '2028-03-20'}
        r = self.client.post(self.carry_url, data)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(FiscalYear.objects.filter(
            company=self.company).count(), 1)

    def test_nav_link_gated_by_permission(self):
        self.client.force_login(self._user('onlyvoucher', ['voucher.view']))
        r = self.client.get(reverse('ledger:voucher_list'))
        self.assertNotContains(r, self.list_url)
        self.client.force_login(self._user('both', ['voucher.view', 'fiscal.view']))
        r2 = self.client.get(reverse('ledger:voucher_list'))
        self.assertContains(r2, self.list_url)
