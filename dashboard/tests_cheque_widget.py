# -*- coding: utf-8 -*-
"""ویجت «سررسید چک‌ها» در داشبورد — قرارداد امنیتی و مرز سطل‌ها."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CompanyMember
from companies.models import Company
from dashboard.views import _cheque_widget
from ledger.models import (Account, AccountRole, Cheque, LedgerSetting, MemberAccess, Party)
from ledger.services.cheques import (DASHBOARD_MAX_ITEMS, create_cheque,
                                     dashboard_cheque_summary)
from ledger.services.fiscal import create_fiscal_year

User = get_user_model()

PERM_CQ = 'cheque.view'
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)
AS_OF = date(2026, 12, 20)  # داخل سال مالی ۱۴۰۴


class ChequeWidgetTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True, is_staff=True)
        self.company = Company.objects.create(name='شرکت الف')
        self.other_co = Company.objects.create(name='شرکت ب')
        create_fiscal_year(self.company, self.root, '۱۴۰۴', FY_START, FY_END)
        create_fiscal_year(self.other_co, self.root, '۱۴۰۴', FY_START, FY_END)
        self.acct = self._ledger(self.company)
        self.other_acct = self._ledger(self.other_co)
        self.customer = Party.objects.create(company=self.company, name='مشتری الف',
                                             default_account=self.acct['ar'])
        self.other_party = Party.objects.create(company=self.other_co, name='مشتری پ',
                                                default_account=self.other_acct['ar'])

    # --- ابزارها ---
    def _ledger(self, company):
        """حساب‌های لازم + ``LedgerSetting`` یک شرکت."""
        tag = company.pk
        mk = lambda code, name, t, n, pl=False: Account.objects.create(
            company=company, code=code, name='%s%s' % (name, tag), type=t, nature=n,
            party_linkable=pl)
        ar = mk('1102', 'دریافتنی ', Account.Type.ASSET, Account.Nature.DEBIT, True)
        ap = mk('2102', 'پرداختنی ', Account.Type.LIABILITY, Account.Nature.CREDIT, True)
        rec = mk('1202', 'اسناد دریافتنی ', Account.Type.ASSET, Account.Nature.DEBIT)
        pay = mk('2104', 'اسناد پرداختنی ', Account.Type.LIABILITY, Account.Nature.CREDIT)
        LedgerSetting.objects.create(company=company, ar_account=ar, ap_account=ap,
                                     cheques_receiving_account=rec, cheques_payable_account=pay)
        return {'ar': ar, 'ap': ap, 'receiving': rec, 'payable': pay}

    def _user(self, name, perms):
        user = User.objects.create_user(username=name, password='x12345!')
        member = CompanyMember.objects.create(user=user, company=self.company, status='active')
        role = AccountRole.objects.create(company=self.company, name='نقش-' + name,
                                          permissions=list(perms))
        MemberAccess.objects.create(member=member, role=role)
        return user

    def _mk(self, company=None, due=None, status=Cheque.Status.PENDING,
            no=None, amount=Decimal('5000000'), direction=Cheque.Direction.RECEIVE):
        """چکِ مستقیم در دیتابیس (بدون سند) — فقط برای تست کوئری ویجت."""
        company = company or self.company
        mine = company is self.company
        return Cheque.objects.create(
            company=company, direction=direction,
            party=self.customer if mine else self.other_party,
            cash_account=self.acct['receiving'] if mine else self.other_acct['receiving'],
            cheque_no=no, issue_date=AS_OF - timedelta(days=10),
            due_date=due or AS_OF + timedelta(days=5), amount=amount, status=status)

    def _mk_live(self, company=None, **kw):
        """چک با سند حسابداری واقعی (مسیر ``create_cheque``)."""
        company = company or self.company
        mine = company is self.company
        kw.setdefault('party', self.customer if mine else self.other_party)
        kw.setdefault('direction', Cheque.Direction.RECEIVE)
        kw.setdefault('issue_date', AS_OF - timedelta(days=10))
        kw.setdefault('due_date', AS_OF + timedelta(days=5))
        kw.setdefault('amount', Decimal('5000000'))
        no = kw.pop('no', None)
        kw.setdefault('cheque_no', no or ('CHQ-%s%03d' % ('M' if mine else 'O',
                                                         Cheque.objects.filter(company=company).count() + 1)))
        return create_cheque(company, self.root, **kw)

    def _login(self, user):
        self.assertTrue(self.client.login(username=user.username, password='x12345!'))

    def _dashboard(self):
        r = self.client.get(reverse('dashboard'))
        self.assertEqual(r.status_code, 200, r.content.decode()[-1200:])
        return r

    # --- تست‌ها ---
    def test_without_perm_no_cheque_anywhere_in_page(self):
        """بدون ``cheque.view`` هیچ اثری از چک در HTML داشبورد نیست."""
        self._mk_live(no='CHQ-LEAK-9', amount=Decimal('7777777'))
        self._login(self._user('sales1', ['deal.view']))
        body = self._dashboard().content.decode()
        self.assertIsNone(self.client.get(reverse('dashboard')).context['cheque_widget'])
        self.assertNotIn('CHQ-LEAK-9', body)
        self.assertNotIn('سررسید چک', body)
        self.assertNotIn('7777777', body)

    def test_with_perm_widget_lists_cheque_and_links(self):
        """با مجوز، کارت ساخته می‌شود و سطرش به صفحهٔ چک لینک است."""
        cheque = self._mk_live(no='CHQ-VISIBLE-1')
        self._login(self._user('acc1', [PERM_CQ]))
        r = self._dashboard()
        widget = r.context['cheque_widget']
        self.assertIsNotNone(widget)
        self.assertEqual([it['cheque'] for it in widget['items']], [cheque])
        self.assertFalse(widget['items'][0]['overdue'])
        self.assertEqual(widget['due_soon_count'], 1)
        self.assertEqual(widget['overdue_count'], 0)
        body = r.content.decode()
        self.assertIn('CHQ-VISIBLE-1', body)
        self.assertIn('سررسید چک', body)
        self.assertIn(reverse('ledger:cheque_detail', kwargs={'pk': cheque.pk}), body)
        self.assertIn(reverse('ledger:cheque_maturity'), body)

    def test_other_company_cheque_never_leaks(self):
        """چک شرکت دیگر نه در آمار می‌آید نه در سطرهای ویجت."""
        self._mk_live(company=self.other_co, no='CHQ-OTHER-1', amount=Decimal('9999999'))
        self._mk_live(no='CHQ-MINE-1')
        self._login(self._user('acc1', [PERM_CQ]))
        widget = self._dashboard().context['cheque_widget']
        self.assertEqual([it['cheque'].cheque_no for it in widget['items']], ['CHQ-MINE-1'])
        self.assertEqual(widget['due_soon_total'], Decimal('5000000'))
        body = self._dashboard().content.decode()
        self.assertNotIn('CHQ-OTHER-1', body)
        self.assertNotIn('9999999', body)

    def test_bucket_boundaries(self):
        """معوق = قبل از امروز؛ پیش‌رو = امروز تا روز افق (هر دو سر داخل)."""
        self._mk(no='CHQ-OV', due=AS_OF - timedelta(days=1))
        self._mk(no='CHQ-T0', due=AS_OF)
        self._mk(no='CHQ-EDGE', due=AS_OF + timedelta(days=14))
        self._mk(no='CHQ-BEYOND', due=AS_OF + timedelta(days=15))
        out = dashboard_cheque_summary(self.company, as_of=AS_OF, horizon_days=14)
        self.assertEqual(out['overdue_count'], 1)
        self.assertEqual(out['overdue_total'], Decimal('5000000'))
        self.assertEqual(out['due_soon_count'], 2)
        self.assertEqual(out['due_soon_total'], Decimal('10000000'))
        self.assertEqual([it['cheque'].cheque_no for it in out['items']],
                         ['CHQ-OV', 'CHQ-T0', 'CHQ-EDGE'])
        self.assertEqual(out['items'][0]['days'], -1)
        self.assertEqual(out['items'][0]['days_abs'], 1)
        self.assertTrue(out['items'][0]['overdue'])
        self.assertEqual(out['items'][1]['days'], 0)
        self.assertEqual(out['horizon'], AS_OF + timedelta(days=14))

    def test_closed_cheques_are_not_live_exposure(self):
        """وصول‌شده/برگشتی/ابطال‌شده در هیچ سطلی حساب نمی‌شوند."""
        self._mk(no='CHQ-DONE', due=AS_OF - timedelta(days=2), status=Cheque.Status.COLLECTED)
        self._mk(no='CHQ-BOUNCE', due=AS_OF - timedelta(days=2), status=Cheque.Status.BOUNCED)
        self._mk(no='CHQ-CANCEL', due=AS_OF + timedelta(days=1), status=Cheque.Status.CANCELLED)
        out = dashboard_cheque_summary(self.company, as_of=AS_OF)
        self.assertEqual((out['overdue_count'], out['due_soon_count']), (0, 0))
        self.assertEqual(out['items'], [])
        self.assertEqual(out['overdue_total'], Decimal('0'))

    def test_items_capped_and_has_more_flagged(self):
        """بیش از سقف، فقط ``DASHBOARD_MAX_ITEMS`` سطر و ``has_more=True``."""
        for i in range(DASHBOARD_MAX_ITEMS + 3):
            self._mk(no='CHQ-N%02d' % i, due=AS_OF + timedelta(days=i + 1))
        out = dashboard_cheque_summary(self.company, as_of=AS_OF)
        self.assertEqual(len(out['items']), DASHBOARD_MAX_ITEMS)
        self.assertTrue(out['has_more'])
        self.assertEqual(out['items'][0]['cheque'].cheque_no, 'CHQ-N00')
        self.assertEqual(out['due_soon_count'], DASHBOARD_MAX_ITEMS + 3)

    def test_helper_without_company_returns_none(self):
        """``active_company=None`` (سوپرکاربر = «دادهٔ همهٔ شرکت‌ها») → بدون ویجت."""
        self._mk(no='CHQ-ALL')
        self.assertIsNone(_cheque_widget(self.root, None))
        self.assertIsNotNone(_cheque_widget(self.root, self.company))
