# -*- coding: utf-8 -*-
"""پل دوطرفهٔ چک ↔ سند در صفحهٔ سند حسابداری.

سمت چک→سند از قبل در ``cheque_detail.html`` بود (دکمهٔ «مشاهدهٔ سند صدور»)؛
اینجا سمت دیگر بسته می‌شود: صفحهٔ سند، چک‌های متصلش را نشان می‌دهد.
قراردادهایی که این تست‌ها قفل می‌کنند:

1. بدون ``cheque.view`` هیچ چکی در صفحهٔ سند نیست — نه لینک، نه شماره، نه مبلغ
   (``cheque_links`` باید خالی باشد، نه بی‌لینک).
2. چکِ تسویه‌شده با نقش ``settle`` روی *سند تسویه* دیده می‌شود، نه فقط سند صدور.
3. چکِ شرکت دیگر هرگز نمایش داده نمی‌شود (کوئری با ``company`` قفل است).
4. چکِ بدون سندِ متصل، صفحهٔ سند را نمی‌شکند (حالت پیش‌فرض: لیست خالی).
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember
from companies.models import Company
from ledger.models import (Account, AccountRole, Cheque, LedgerSetting, MemberAccess,
                           Party)
from ledger.services.cheques import create_cheque, settle_cheque
from ledger.services.fiscal import create_fiscal_year

D = Decimal
User = get_user_model()
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)
TODAY = date(2026, 12, 19)  # داخل سال مالی ۱۴۰۴

PERM_V = 'voucher.view'
PERM_CQ = 'cheque.view'


class VoucherChequeLinkTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True, is_staff=True)
        self.company = Company.objects.create(name='شرکت الف')
        self.other_co = Company.objects.create(name='شرکت ب')
        create_fiscal_year(self.company, self.root, '۱۴۰۴', FY_START, FY_END)
        create_fiscal_year(self.other_co, self.root, '۱۴۰۴', FY_START, FY_END)
        self.receivable = Account.objects.create(
            company=self.company, code='1102', name='حساب‌های دریافتنی',
            type=Account.Type.ASSET, nature=Account.Nature.DEBIT, party_linkable=True)
        self.payable_acct = Account.objects.create(
            company=self.company, code='2102', name='حساب‌های پرداختنی',
            type=Account.Type.LIABILITY, nature=Account.Nature.CREDIT, party_linkable=True)
        self.receiving = Account.objects.create(
            company=self.company, code='1202', name='اسناد دریافتنی',
            type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        self.payable = Account.objects.create(
            company=self.company, code='2104', name='اسناد پرداختنی',
            type=Account.Type.LIABILITY, nature=Account.Nature.CREDIT)
        self.cash = Account.objects.create(
            company=self.company, code='10201', name='بانک',
            type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        LedgerSetting.objects.create(
            company=self.company, ar_account=self.receivable, ap_account=self.payable_acct,
            cheques_receiving_account=self.receiving, cheques_payable_account=self.payable)

        other_receivable = Account.objects.create(
            company=self.other_co, code='1102', name='حساب‌های دریافتنی ب',
            type=Account.Type.ASSET, nature=Account.Nature.DEBIT, party_linkable=True)
        other_payable = Account.objects.create(
            company=self.other_co, code='2104', name='اسناد پرداختنی ب',
            type=Account.Type.LIABILITY, nature=Account.Nature.CREDIT)
        other_receiving = Account.objects.create(
            company=self.other_co, code='1202', name='اسناد دریافتنی ب',
            type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        LedgerSetting.objects.create(
            company=self.other_co, ar_account=other_receivable, ap_account=other_payable,
            cheques_receiving_account=other_receiving, cheques_payable_account=other_payable)

        self.customer = Party.objects.create(company=self.company, name='مشتری الف',
                                             default_account=self.receivable)
        self.supplier = Party.objects.create(company=self.company, name='فروشنده ب',
                                             default_account=self.payable_acct)
        self.other_customer = Party.objects.create(company=self.other_co, name='مشتری پ',
                                                   default_account=other_receivable)

    # --- ابزارها ---
    def _user(self, name, perms):
        user = User.objects.create_user(username=name, password='x12345!')
        member = CompanyMember.objects.create(user=user, company=self.company, status='active')
        role = AccountRole.objects.create(company=self.company, name=f'نقش-{name}',
                                         permissions=list(perms))
        MemberAccess.objects.create(member=member, role=role)
        return user

    def _login(self, user):
        self.assertTrue(self.client.login(username=user.username, password='x12345!'))

    def _mk_cheque(self, direction=Cheque.Direction.RECEIVE, company=None, **kw):
        company = company or self.company
        kw.setdefault('party', self.customer if company is self.company else self.other_customer)
        kw.setdefault('amount', D('5000000'))
        kw.setdefault('cheque_no', f'C{Cheque.objects.filter(company=company).count() + 1}')
        kw.setdefault('issue_date', TODAY)
        kw.setdefault('due_date', TODAY + timedelta(days=30))
        return create_cheque(company, self.root, direction=direction, **kw)

    def _voucher_url(self, voucher):
        return reverse('ledger:voucher_detail', kwargs={'pk': voucher.pk})

    def _get(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, r.content.decode()[-1200:])
        return r

    # --- تست‌ها ---
    def test_issue_cheque_linked_from_its_voucher(self):
        """سند صدور، چکِ خود را با لینک به صفحهٔ چک نشان می‌دهد."""
        cheque = self._mk_cheque()
        user = self._user('acc1', [PERM_V, PERM_CQ])
        self._login(user)
        r = self._get(self._voucher_url(cheque.voucher))
        self.assertEqual(list(r.context['cheque_links'][0].values()),
                         [cheque, 'issue'])
        body = r.content.decode()
        self.assertIn(cheque.cheque_no, body)
        self.assertIn(reverse('ledger:cheque_detail', kwargs={'pk': cheque.pk}), body)
        self.assertIn('چک(های) متصل', body)

    def test_payable_cheque_also_linked(self):
        """چک پرداختنی (سند تسویه‌اش روی حساب پرداختنی) هم پل دارد."""
        cheque = self._mk_cheque(direction=Cheque.Direction.PAY, party=self.supplier)
        self._login(self._user('acc1', [PERM_V, PERM_CQ]))
        r = self._get(self._voucher_url(cheque.voucher))
        self.assertEqual(len(r.context['cheque_links']), 1)
        self.assertEqual(r.context['cheque_links'][0]['cheque'], cheque)

    def test_settled_cheque_links_from_settlement_voucher_too(self):
        """چک تسویه‌شده روی *سند تسویه* هم با نقش settle دیده می‌شود."""
        cheque = self._mk_cheque()
        settle_cheque(cheque, self.root, date=TODAY, cash_account=self.cash)
        self.assertIsNotNone(cheque.settle_voucher)
        self._login(self._user('acc1', [PERM_V, PERM_CQ]))
        r = self._get(self._voucher_url(cheque.settle_voucher))
        links = r.context['cheque_links']
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]['cheque'], cheque)
        self.assertEqual(links[0]['role'], 'settle')
        self.assertIn(cheque.cheque_no, r.content.decode())

    def test_without_cheque_perm_nothing_leaks(self):
        """بدون ``cheque.view`` هیچ *پنل چکی* رندر نمی‌شود.

        دقت: خودِ سند ممکن است شمارهٔ چک را در «شرح» داشته باشد (سرویس چک
        می‌نویسد «… چک CHQ-… — مبلغ …») و آن دادهٔ *سند* است نه چک؛ هرکس
        ``voucher.view`` دارد حق دیدنش را دارد. پس نشتی‌سنجی روی پنل و لینک
        چک انجام می‌شود، نه روی رشتهٔ شرح سند.
        """
        cheque = self._mk_cheque()
        user = self._user('acc2', [PERM_V])
        self._login(user)
        r = self._get(self._voucher_url(cheque.voucher))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['cheque_links'], [])
        body = r.content.decode()
        self.assertNotIn('چک(های) متصل', body)
        self.assertNotIn(reverse('ledger:cheque_detail', kwargs={'pk': cheque.pk}), body)
        # صفحهٔ خود سند باید سالم بماند.
        self.assertIn(str(cheque.voucher.number), body)

    def test_other_company_cheque_not_linked(self):
        """چکِ شرکت دیگر روی سند شرکت الف نشان داده نمی‌شود."""
        mine = self._mk_cheque()
        theirs = self._mk_cheque(company=self.other_co,
                                 cheque_no='B999', party=self.other_customer)
        self._login(self.root)  # سوپریوزر: کوئری هم باید company-قفل بماند
        r = self._get(self._voucher_url(mine.voucher))
        self.assertEqual([c['cheque'] for c in r.context['cheque_links']], [mine])
        body = r.content.decode()
        self.assertIn(mine.cheque_no, body)
        self.assertNotIn(theirs.cheque_no, body)

    def test_cheque_without_voucher_is_safe(self):
        """چکی که سندش حذف/خالی باشد صفحهٔ سند را نمی‌شکند."""
        cheque = self._mk_cheque()
        voucher_id = cheque.voucher_id
        Cheque.objects.filter(pk=cheque.pk).update(voucher=None)
        self._login(self._user('acc1', [PERM_V, PERM_CQ]))
        # سندِ چک هنوز وجود دارد (PROTECT روی حذف سند نیست ولی سند مستقل است)
        from ledger.models import Voucher
        voucher = Voucher.objects.get(pk=voucher_id)
        r = self._get(self._voucher_url(voucher))
        self.assertEqual(r.context['cheque_links'], [])

    def test_reverse_direction_from_cheque_page(self):
        """سمت چک→سند دست‌نخورده: لینک «مشاهدهٔ سند صدور» همان سند است."""
        cheque = self._mk_cheque()
        self._login(self._user('acc1', [PERM_V, PERM_CQ]))
        r = self._get(reverse('ledger:cheque_detail', kwargs={'pk': cheque.pk}))
        self.assertIn(reverse('ledger:voucher_detail', kwargs={'pk': cheque.voucher_id}),
                      r.content.decode())
