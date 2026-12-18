# -*- coding: utf-8 -*-
"""تست روزنامهٔ کل.

قراردادهایی که قفل می‌شوند:
1. فقط سند ``FINAL`` در روزنامه می‌آید؛ پیش‌نویس اثری ندارد.
2. عایق‌بودن شرکتی: سند/حساب شرکت دیگر هرگز چاپ نمی‌شود.
3. ``balanced`` روی *کل* محدوده است، نه روی خروجیِ فیلترشده.
4. ``ties_to_vouchers`` واگراییِ سرسند از اقلامش را لو می‌دهد.
5. ``limit`` وسط سند را نمی‌بُرد؛ سند یا هست یا نیست.
6. فیلتر حساب فقط قلم‌های همان حساب را چاپ می‌کند ولی سند را نگه می‌دارد.
7. ترتیب ``(تاریخ، سند)`` و «تا تاریخ».
8. گیت دسترسی و لینک‌داربودن شمارهٔ سند.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import CompanyMember, Role
from ledger.models import Account, AccountRole, MemberAccess, Voucher, VoucherLine

from ledger.services.vouchers import create_voucher, finalize_voucher
from ledger.tests import LedgerTestMixin

from .services import journal as journal_mod

D = Decimal
D0 = Decimal('0')
CUR = date(2026, 4, 1)
LATER = date(2026, 8, 15)


class JournalServiceTests(LedgerTestMixin, TestCase):
    """محتوای روزنامه و کنترل‌های صحتش."""

    def _post(self, pairs=(), company=None, fy=None, when=CUR, number=None,
              draft=False):
        company = company or self.company
        fy = fy or self.fy
        lines = [{'account': a, 'debit': d, 'credit': c} for a, d, c in pairs]
        v = create_voucher(company, self.user, fiscal_year=fy, date=when, lines=lines)
        if number:
            Voucher.objects.filter(pk=v.pk).update(number=number)
        if draft:
            return v
        return finalize_voucher(v, self.user)

    def _post_two(self):
        a = self._post([(self.bank, D('1500'), D0), (self.sales, D0, D('1500'))],
                       when=CUR)
        b = self._post([(self.cash, D('200'), D0), (self.expense, D0, D('200'))],
                       when=LATER)
        return a, b

    def test_balanced_posted_vouchers_in_date_order(self):
        self._post_two()
        data = journal_mod.journal(self.company, fy=self.fy)
        self.assertEqual(data['vouchers_count'], 2)
        self.assertEqual(data['lines_count'], 4)
        self.assertEqual(data['total_debit'], D('1700'))
        self.assertEqual(data['total_credit'], D('1700'))
        self.assertTrue(data['balanced'])
        self.assertTrue(data['ties_to_vouchers'])
        self.assertFalse(data['truncated'])
        self.assertFalse(data['account_filtered'])
        self.assertEqual([b['voucher'].pk for b in data['rows']],
                         [b['voucher'].pk for b in
                          sorted(data['rows'], key=lambda r: (r['date'], r['voucher'].pk))])
        self.assertEqual(data['rows'][0]['date'], CUR)

    def test_draft_voucher_has_no_effect(self):
        self._post_two()
        self._post([(self.bank, D('9999'), D0), (self.sales, D0, D('9999'))], draft=True)
        data = journal_mod.journal(self.company, fy=self.fy)
        self.assertEqual(data['vouchers_count'], 2)
        self.assertEqual(data['total_debit'], D('1700'))

    def test_company_isolation(self):
        self._post_two()
        other_acc = self.other_acc('1109', 'بانک ب', Account.Type.ASSET,
                                   Account.Nature.DEBIT)
        other_acc2 = self.other_acc('4109', 'فروش ب', Account.Type.INCOME,
                                    Account.Nature.CREDIT)
        self._post([(other_acc, D('777'), D0), (other_acc2, D0, D('777'))],
                   company=self.other, fy=self.other_fy)
        data = journal_mod.journal(self.company, fy=self.fy)
        self.assertEqual(data['vouchers_count'], 2)
        self.assertEqual(data['total_debit'], D('1700'))
        self.assertNotIn('777', str([l['debit'] for b in data['rows'] for l in b['lines']]))

    def test_no_company_is_empty_not_crash(self):
        data = journal_mod.journal(None)
        self.assertEqual(data['rows'], [])
        self.assertEqual(data['total_debit'], D0)
        self.assertTrue(data['balanced'])

    def test_as_of_cutoff(self):
        self._post_two()
        data = journal_mod.journal(self.company, fy=self.fy, as_of=CUR)
        self.assertEqual(data['vouchers_count'], 1)
        self.assertEqual(data['total_debit'], D('1500'))
        self.assertEqual(data['total_credit'], D('1500'))

    def test_account_filter_keeps_voucher_but_only_its_lines(self):
        self._post_two()
        data = journal_mod.journal(self.company, fy=self.fy, account=self.bank)
        self.assertTrue(data['account_filtered'])
        self.assertEqual(data['vouchers_count'], 1)
        self.assertEqual(data['lines_count'], 1)
        self.assertEqual(data['rows'][0]['lines'][0]['account'], self.bank)
        # جمع کل دوره دست‌نخورده می‌ماند؛ فیلتر نمی‌تواند ترازبودن را پنهان کند
        self.assertEqual(data['total_debit'], D('1700'))
        self.assertEqual(data['total_credit'], D('1700'))
        self.assertTrue(data['balanced'])
        self.assertEqual(data['shown_debit'], D('1500'))

    def test_limit_cuts_whole_vouchers_not_lines(self):
        self._post([(self.bank, D('300'), D0), (self.sales, D0, D('300'))])
        self._post([(self.cash, D('100'), D0), (self.expense, D0, D('100'))])
        data = journal_mod.journal(self.company, fy=self.fy, limit=1)
        self.assertTrue(data['truncated'])
        self.assertEqual(data['vouchers_count'], 1)
        self.assertEqual(len(data['rows'][0]['lines']), 2)   # برش وسط سند نداریم
        self.assertEqual(data['total_debit'], D('400'))      # جمع کل دوره کامل است

    def test_header_divergence_is_flagged(self):
        """اقلام سند با total_debit خودش نمي‌خواند؛ بي‌صدا چاپ نمی‌کنیم."""
        v = self._post([(self.bank, D('500'), D0), (self.sales, D0, D('500'))])
        self.assertTrue(journal_mod.journal(self.company, fy=self.fy)['ties_to_vouchers'])
        Voucher.objects.filter(pk=v.pk).update(total_debit=D('99'))
        data = journal_mod.journal(self.company, fy=self.fy)
        self.assertFalse(data['ties_to_vouchers'])
        self.assertEqual(data['total_debit'], D('500'))  # جمع اقلام دست‌نخورده

    def test_header_divergence_on_credit_side_is_flagged(self):
        v = self._post([(self.bank, D('500'), D0), (self.sales, D0, D('500'))])
        Voucher.objects.filter(pk=v.pk).update(total_credit=D('5'))
        self.assertFalse(journal_mod.journal(self.company, fy=self.fy)['ties_to_vouchers'])

    def test_no_write_to_database(self):
        self._post([(self.bank, D('500'), D0), (self.sales, D0, D('500'))])
        before = Voucher.objects.count(), VoucherLine.objects.count()
        journal_mod.journal(self.company, fy=self.fy, account=self.bank, as_of=CUR)
        self.assertEqual(before, (Voucher.objects.count(), VoucherLine.objects.count()))


class JournalViewTests(LedgerTestMixin, TestCase):
    """گیت دسترسی، رندر و پارامترهای آدرس."""

    URL = '/reports/journal/'

    def setUp(self):
        super().setUp()
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)

    def _grant(self, perms):
        role = AccountRole.objects.create(
            company=self.company, name='نقش‌تست‌ژورنال-' + perms[0],
            permissions=list(perms), created_by=self.user)
        MemberAccess.objects.create(member=self.membership, role=role)

    def _post(self, pairs=None, when=CUR):
        pairs = pairs or ((self.bank, D('1500'), D0), (self.sales, D0, D('1500')))
        return finalize_voucher(
            create_voucher(self.company, self.user, fiscal_year=self.fy, date=when,
                           lines=[{'account': a, 'debit': d, 'credit': c}
                                  for a, d, c in pairs]),
            self.user)

    def test_anonymous_redirected(self):
        r = self.client.get(self.URL)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'].lower())

    def test_member_without_access_denied(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_view_perm_renders_empty_page(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.context['can_voucher'])
        self.assertEqual(r.context['data']['rows'], [])

    def test_numbers_reach_the_page(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        self._post()
        r = self.client.get(self.URL, {'fy': self.fy.pk})
        self.assertContains(r, '1500.00')
        self.assertTrue(r.context['data']['balanced'])
        self.assertTrue(r.context['data']['ties_to_vouchers'])

    def test_voucher_link_requires_voucher_permission(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        self.assertFalse(self.client.get(self.URL).context['can_voucher'])

        self.user.is_superuser = True
        self.user.save()
        self.assertTrue(self.client.get(self.URL).context['can_voucher'])

    def test_bad_account_param_is_reported_not_raised(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'account': 424242, 'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['selected_error'], 'account')
        self.assertIsNone(r.context['account'])

    def test_bad_as_of_param_is_reported_not_raised(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'as_of': 'not-a-date', 'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['selected_error'], 'as_of')
        self.assertIsNone(r.context['as_of'])

    def test_account_and_as_of_params_reach_the_service(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        self._post(when=CUR)
        self._post(when=LATER)
        r = self.client.get(self.URL, {'account': self.bank.pk,
                                       'as_of': CUR, 'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['account'].pk, self.bank.pk)
        self.assertEqual(r.context['as_of'], CUR)
        self.assertEqual(r.context['data']['vouchers_count'], 1)
        self.assertTrue(r.context['data']['account_filtered'])

    def test_hub_links_to_journal(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get('/reports/')
        self.assertContains(r, '/reports/journal/')

    def test_journal_keeps_company_param_of_superuser(self):
        self.user.is_superuser = True
        self.user.save()
        self.client.force_login(self.user)
        r = self.client.get('/reports/journal/', {'company': self.company.pk})
        self.assertEqual(r.context['company'].pk, self.company.pk)
        self.assertContains(r, 'روزنامهٔ کل')


class JournalNoCompanyTests(TestCase):
    """کاربر بدون شرکت فعال صفحه را بدون خطا می‌بیند."""

    def test_no_company_renders_notice(self):
        user = get_user_model().objects.create_user(username='noco2', password='x12345!')
        user.is_superuser = True
        user.save()
        self.client.force_login(user)
        r = self.client.get('/reports/journal/')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['company'])
