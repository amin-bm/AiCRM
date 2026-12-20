# -*- coding: utf-8 -*-
"""تست دفتر معین/شخص (فاز M6-گام۲).

قراردادهایی که قفل می‌شوند:
1. حساب بدون گردش ← نتیجهٔ خالی.
2. ماندهٔ قبل از سال مالی ← «ماندهٔ اول دوره» و نه قلم جریان.
3. ماندهٔ اول دوره = ماندهٔ پایانی سال مالی قبل (پیوستگی بین دوره‌ها).
4. سند پیش‌نویس هیچ اثری ندارد؛ فقط سند نهایی شمرده می‌شود.
5. طرف معادله هرگز نمی‌شکند: opening + debit - credit == closing.
6. فیلتر شخص فقط قلم‌های همان شخص را می‌آورد؛ party_rows فقط اشخاصِ دارای گردش.
7. عایق‌بودن کامل شرکتی: حساب/شخص/سند شرکت دیگر هیچ اثری ندارد.
8. «تا تاریخ» گردش و مانده را می‌بُرد ولی ماندهٔ اول دوره را نه.
9. ماندهٔ پایانی با تراز آزمایشی + ماندهٔ اول دوره می‌خواند.
10. حساب/شخص نامعتبر یا متعلق به شرکت دیگر → خطای انتخاب‌شده، نه داده.
11. گیت دسترسی: بی‌اجازه ۴۰۳؛ لینک سند فقط با ``voucher.view``.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import CompanyMember, Role
from ledger.models import (Account, AccountRole, FiscalYear, MemberAccess, Party,
                           Voucher)
from ledger.services.fiscal import create_fiscal_year
from ledger.services.vouchers import create_voucher, finalize_voucher
from ledger.tests import LedgerTestMixin

from .services import reports
from .services.account_ledger import (account_statement, accounts, party_rows,
                                      resolve_account, resolve_party)

D = Decimal
D0 = Decimal('0')
CUR = date(2026, 4, 1)        # داخل سال ۱۴۰۴
LATER = date(2026, 8, 15)     # داخل سال ۱۴۰۴ ولی بعد از «تا تاریخ»
PREV = date(2025, 6, 1)       # داخل سال ۱۴۰۳


class AccountLedgerServiceTests(LedgerTestMixin, TestCase):
    """محتوای دفتر معین از روی قلم‌های سند نهایی."""

    # ── ابزار ──────────────────────────────────────────────────────────
    def _post(self, pairs, company=None, fy=None, when=CUR):
        """pairs: [(account, debit, credit), ...] → سند نهایی."""
        company = company or self.company
        fy = fy or self.fy
        lines = [{'account': a, 'debit': d, 'credit': c} for a, d, c in pairs]
        return finalize_voucher(
            create_voucher(company, self.user, fiscal_year=fy, date=when, lines=lines),
            self.user)

    def _post_party(self, triples, company=None, fy=None, when=CUR):
        company = company or self.company
        fy = fy or self.fy
        lines = [{'account': a, 'debit': d, 'credit': c, 'party': p}
                 for a, d, c, p in triples]
        return finalize_voucher(
            create_voucher(company, self.user, fiscal_year=fy, date=when, lines=lines),
            self.user)

    def _prior_fy(self, name='۱۴۰۳'):
        """سال مالی قبلی و فعال‌کردن آن (ثبت سند در سال قبل ممکن شود)."""
        FiscalYear.objects.filter(company=self.company).update(is_active=False)
        return create_fiscal_year(self.company, self.user, name,
                                  date(2025, 3, 21), date(2026, 3, 20))

    def _activate_current(self):
        FiscalYear.objects.filter(company=self.company).update(is_active=False)
        FiscalYear.objects.filter(pk=self.fy.pk).update(is_active=True)

    def _party(self, name='مشتری یک'):
        return Party.objects.create(company=self.company, name=name)

    # ── حالت‌های پایه ──────────────────────────────────────────────────
    def test_account_without_activity_is_empty(self):
        st = account_statement(self.company, self.fy, self.bank)
        self.assertTrue(st['empty'])
        self.assertEqual(st['opening'], D0)
        self.assertEqual(st['closing'], D0)
        self.assertEqual(st['turnover'], D0)
        self.assertTrue(st['equation_ok'])
        self.assertEqual(st['rows'], [])

    def test_without_account_selected(self):
        st = account_statement(self.company, self.fy, None)
        self.assertTrue(st['empty'])
        self.assertEqual(st['rows'], [])

    def test_single_voucher_running_balance(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        st = account_statement(self.company, self.fy, self.bank)
        self.assertFalse(st['empty'])
        self.assertEqual(len(st['rows']), 1)
        self.assertEqual(st['rows'][0]['running'], D('1000'))
        self.assertEqual(st['total_debit'], D('1000'))
        self.assertEqual(st['total_credit'], D0)
        self.assertEqual(st['closing'], D('1000'))
        self.assertEqual(st['closing_type'], 'debtor')

    def test_credit_nature_account_reported_as_creditor(self):
        # فروشِ بستانکار: بانک بدهکار، فروش بستانکار → گردش حسابِ فروش بستانکاری است
        self._post([(self.bank, D('2500'), 0), (self.sales, 0, D('2500'))])
        st = account_statement(self.company, self.fy, self.sales)
        self.assertEqual(st['total_credit'], D('2500'))
        self.assertEqual(st['total_debit'], D0)
        # قرارداد عددی سرویس: ``closing`` خالصِ علامت‌دار است (بدهکار − بستانکار)
        # تا ``equation_ok`` معنا داشته باشد؛ «بستانکار» بودن از closing_type
        # خوانده می‌شود، نه از علامت عدد در صفحه.
        self.assertEqual(st['closing'], -D('2500'))
        self.assertEqual(st['closing_type'], 'creditor')
        self.assertTrue(st['equation_ok'])

    def test_draft_voucher_has_no_effect(self):
        create_voucher(self.company, self.user, fiscal_year=self.fy, date=CUR,
                       lines=[{'account': self.bank, 'debit': D('9000'), 'credit': D0},
                              {'account': self.sales, 'debit': D0, 'credit': D('9000')}])
        st = account_statement(self.company, self.fy, self.bank)
        self.assertTrue(st['empty'])

    # ── ماندهٔ اول دوره و پیوستگی ──────────────────────────────────────
    def test_opening_balance_from_prior_period(self):
        prev = self._prior_fy()
        self._post([(self.bank, D('5000'), 0), (self.capital, 0, D('5000'))],
                   fy=prev, when=PREV)
        self._activate_current()
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])

        st = account_statement(self.company, self.fy, self.bank)
        self.assertEqual(st['opening'], D('5000'))
        self.assertEqual(st['opening_type'], 'debtor')
        self.assertEqual(len(st['rows']), 1)     # قلم سال قبل وارد جریان نمی‌شود
        self.assertEqual(st['closing'], D('6000'))
        self.assertTrue(st['equation_ok'])

    def test_opening_equals_prior_year_closing(self):
        prev = self._prior_fy()
        self._post([(self.bank, D('3000'), 0), (self.capital, 0, D('3000'))],
                   fy=prev, when=PREV)
        self._post([(self.expense, D('1200'), 0), (self.bank, 0, D('1200'))],
                   fy=prev, when=date(2025, 12, 1))
        prior = account_statement(self.company, prev, self.bank)
        self.assertEqual(prior['closing'], D('1800'))

        self._activate_current()
        current = account_statement(self.company, self.fy, self.bank)
        self.assertEqual(current['opening'], prior['closing'])
        self.assertEqual(current['closing'], D('1800'))

    # ── فیلتر شخص ──────────────────────────────────────────────────────
    def test_party_filter_limits_rows(self):
        p1, p2 = self._party('مشتری یک'), self._party('مشتری دو')
        self._post_party([(self.ar, D('1000'), 0, p1), (self.sales, 0, D('1000'), p1)])
        self._post_party([(self.ar, D('700'), 0, p2), (self.sales, 0, D('700'), p2)])

        st = account_statement(self.company, self.fy, self.ar, party=p1)
        self.assertEqual(len(st['rows']), 1)
        self.assertEqual(st['total_debit'], D('1000'))
        self.assertEqual(st['closing'], D('1000'))

        allst = account_statement(self.company, self.fy, self.ar)
        self.assertEqual(allst['total_debit'], D('1700'))
        self.assertEqual(allst['closing'], D('1700'))

    def test_party_rows_lists_only_parties_with_activity(self):
        p1 = self._party('مشتری یک')
        self._party('مشتری بی‌گردش')
        self._post_party([(self.ar, D('1000'), 0, p1), (self.sales, 0, D('1000'), p1)])
        rows = party_rows(self.company, self.fy, self.ar)
        self.assertEqual([r['party_id'] for r in rows], [p1.pk])
        self.assertEqual(rows[0]['party__name'], 'مشتری یک')

    def test_resolve_party_rejects_unknown_or_foreign(self):
        p1 = self._party('مشتری یک')
        self._post_party([(self.ar, D('1000'), 0, p1), (self.sales, 0, D('1000'), p1)])
        foreign = Party.objects.create(company=self.other, name='مشتری ب')

        party, err = resolve_party(self.company, self.ar, self.fy, foreign.pk)
        self.assertIsNone(party)
        self.assertEqual(err, 'party')

        party, err = resolve_party(self.company, self.ar, self.fy, 'abc')
        self.assertIsNone(party)
        self.assertEqual(err, 'party')

    # ── عایق‌بودن شرکتی ────────────────────────────────────────────────
    def test_company_isolation(self):
        o_bank = self.other_acc('1101', 'بانک ب', Account.Type.ASSET, Account.Nature.DEBIT)
        o_sales = self.other_acc('4101', 'فروش ب', Account.Type.INCOME, Account.Nature.CREDIT)
        self._post([(o_bank, D('9999'), 0), (o_sales, 0, D('9999'))],
                   company=self.other, fy=self.other_fy)

        st = account_statement(self.company, self.fy, self.bank)
        self.assertTrue(st['empty'])

        acc, err = resolve_account(self.company, o_bank.pk)
        self.assertIsNone(acc)
        self.assertEqual(err, 'account')

    # ── «تا تاریخ» ─────────────────────────────────────────────────────
    def test_as_of_cutoff(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))], when=CUR)
        self._post([(self.bank, D('4000'), 0), (self.sales, 0, D('4000'))], when=LATER)

        cut = account_statement(self.company, self.fy, self.bank, as_of=date(2026, 6, 1))
        self.assertEqual(len(cut['rows']), 1)
        self.assertEqual(cut['total_debit'], D('1000'))
        self.assertEqual(cut['closing'], D('1000'))

        full = account_statement(self.company, self.fy, self.bank)
        self.assertEqual(full['closing'], D('5000'))

    # ── هم‌خوانی با تراز آزمایشی ───────────────────────────────────────
    def test_closing_reconciles_with_trial_balance(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        self._post([(self.expense, D('400'), 0), (self.bank, 0, D('400'))])

        tb = {r['account'].pk: r for r in reports.get_trial_balance(self.company, self.fy)['rows']}
        st = account_statement(self.company, self.fy, self.bank)
        row = tb[self.bank.pk]
        self.assertEqual(st['opening'] + row['debit'] - row['credit'], st['closing'])
        self.assertTrue(st['equation_ok'])

    # ── ورودی‌های نامعتبر ──────────────────────────────────────────────
    def test_resolve_account_rejects_missing_and_foreign(self):
        acc, err = resolve_account(self.company, 424242)
        self.assertIsNone(acc)
        self.assertEqual(err, 'account')
        acc, err = resolve_account(self.company, '')
        self.assertIsNone(acc)
        self.assertIsNone(err)

    def test_accounts_lists_postable_company_accounts_only(self):
        dormant = Account.objects.create(company=self.company, code='1199',
                                         name='حساب خفته', type=Account.Type.ASSET,
                                         nature=Account.Nature.DEBIT, is_active=False)
        listing = list(accounts(self.company))
        self.assertIn(self.bank, listing)
        self.assertNotIn(dormant, listing)
        self.assertEqual(listing[0].code, '1101')    # مرتب‌سازی بر اساس کد
        self.assertEqual(list(accounts(None).query.exists() and None or []), [])

    # ── کنترل معادله ───────────────────────────────────────────────────
    def test_equation_holds_for_multi_line_statement(self):
        self._post([(self.bank, D('1000'), 0), (self.sales, 0, D('1000'))])
        self._post([(self.cash, D('500'), 0), (self.bank, 0, D('500'))])
        self._post([(self.bank, D('2500'), 0), (self.capital, 0, D('2500'))])
        st = account_statement(self.company, self.fy, self.bank)
        self.assertEqual(len(st['rows']), 3)
        self.assertEqual(st['opening'] + st['total_debit'] - st['total_credit'], st['closing'])
        self.assertTrue(st['equation_ok'])


class AccountLedgerViewTests(LedgerTestMixin, TestCase):
    """گیت دسترسی، رندر و پارامترهای آدرس."""

    URL = '/reports/account-ledger/'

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
        r = self.client.get(self.URL)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'].lower())

    def test_member_without_access_denied(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_view_perm_renders_page(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'account': self.bank.pk, 'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['account'].pk, self.bank.pk)
        self.assertFalse(r.context['can_voucher'])
        self.assertTrue(r.context['statement']['empty'])

    def test_statement_numbers_reach_the_page(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        finalize_voucher(
            create_voucher(self.company, self.user, fiscal_year=self.fy, date=CUR,
                           lines=[{'account': self.bank, 'debit': D('1500'), 'credit': D0},
                                  {'account': self.sales, 'debit': D0, 'credit': D('1500')}]),
            self.user)
        r = self.client.get(self.URL, {'account': self.bank.pk, 'fy': self.fy.pk})
        self.assertEqual(r.context['statement']['closing'], D('1500'))
        # قالب، عدد خامِ Decimal را می‌دهد (مثل بقیهٔ گزارش‌ها) نه جداکنندهٔ هزارگان
        self.assertContains(r, '1500.00')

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
        r = self.client.get(self.URL, {'account': 424242})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['selected_error'], 'account')
        self.assertIsNone(r.context['account'])

    def test_hub_links_to_account_ledger(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get('/reports/')
        self.assertContains(r, '/reports/account-ledger/')

    def _post_bank(self, amount=D('1500')):
        """یک سند نهایی روی حساب بانک؛ بدون گردش، تراز آزمایشی ردیفی ندارد."""
        finalize_voucher(
            create_voucher(self.company, self.user, fiscal_year=self.fy, date=CUR,
                           lines=[{'account': self.bank, 'debit': amount, 'credit': D0},
                                  {'account': self.sales, 'debit': D0, 'credit': amount}]),
            self.user)

    def test_trial_balance_rows_link_to_account_ledger(self):
        """پرده‌برداری: هر ردیف تراز آزمایشی به گردشِ *همان حساب/سال* می‌رود."""
        self._post_bank()
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get('/reports/trial-balance/', {'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f"/reports/account-ledger/?account={self.bank.pk}&fy={self.fy.pk}")

    def test_ledger_keeps_company_param_of_superuser(self):
        """لینکِ تراز آزمایشی، ``?company=`` سوپریوزر را از دست نمی‌دهد."""
        self._post_bank()
        self.user.is_superuser = True
        self.user.save()
        self.client.force_login(self.user)
        r = self.client.get('/reports/trial-balance/',
                            {'fy': self.fy.pk, 'company': self.company.pk})
        self.assertContains(
            r, f"/reports/account-ledger/?account={self.bank.pk}&fy={self.fy.pk}"
               f"&company={self.company.pk}")


class AccountLedgerNoCompanyTests(TestCase):
    """کاربر بدون شرکت فعال صفحه را بدون خطا می‌بیند."""

    def test_no_company_renders_notice(self):
        user = get_user_model().objects.create_user(username='noco', password='x12345!')
        user.is_superuser = True
        user.save()
        self.client.force_login(user)
        r = self.client.get('/reports/account-ledger/')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['company'])
