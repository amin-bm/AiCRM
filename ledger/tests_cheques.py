# -*- coding: utf-8 -*-
"""تست ویوهای چک — گیت مجوز، صدور/وصول/برگشت/ابطال و گزارش سررسید.

منطق مالی (سند اتمی draft+final، سال مالی باز، سند برعکس در ابطال) کار
``services/cheques.py`` است؛ این تست‌ها سمت ویو را می‌سنجند: گیت ``cheque.*``،
اعتبارسنجی فرم، فیلترها، و اینکه دادهٔ شرکتی به شرکت دیگر نشت نکند.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember
from companies.models import Company
from ledger.models import (Account, AccountRole, Cheque, LedgerSetting, MemberAccess,
                           Party, Voucher)
from ledger.services.cheques import create_cheque
from ledger.services.fiscal import create_fiscal_year

D = Decimal
User = get_user_model()
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)
TODAY = date(2026, 12, 19)  # داخل سال مالی ۱۴۰۴


class ChequeViewsTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True, is_staff=True)
        self.company = Company.objects.create(name='شرکت الف')
        self.other_co = Company.objects.create(name='شرکت ب')
        create_fiscal_year(self.company, self.root, '۱۴۰۴', FY_START, FY_END)
        create_fiscal_year(self.other_co, self.root, '۱۴۰۴', FY_START, FY_END)
        self.receiving = Account.objects.create(company=self.company, code='1202', name='اسناد دریافتنی',
                                                type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        self.payable = Account.objects.create(company=self.company, code='2104', name='اسناد پرداختنی',
                                              type=Account.Type.LIABILITY, nature=Account.Nature.CREDIT)
        self.cash = Account.objects.create(company=self.company, code='10201', name='بانک',
                                           type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        self.receivable = Account.objects.create(company=self.company, code='1102', name='حساب‌های دریافتنی',
                                                 type=Account.Type.ASSET, nature=Account.Nature.DEBIT,
                                                 party_linkable=True)
        self.payable_acct = Account.objects.create(company=self.company, code='2102', name='حساب‌های پرداختنی',
                                                   type=Account.Type.LIABILITY, nature=Account.Nature.CREDIT,
                                                   party_linkable=True)
        LedgerSetting.objects.create(company=self.company, ar_account=self.receivable,
                                     ap_account=self.payable_acct,
                                     cheques_receiving_account=self.receiving,
                                     cheques_payable_account=self.payable)
        # شرکت ب حساب‌های اسناد خودش را دارد (تنظیمات حسابداری شرکت‌به‌شرکت است).
        LedgerSetting.objects.update(
            ar_account=self.receivable, ap_account=self.payable_acct,
            cheques_receiving_account=self.receiving,
            cheques_payable_account=self.payable,
            company=self.company)
        self.other_receivable = Account.objects.create(company=self.other_co, code='1102',
                                                      name='حساب‌های دریافتنی ب',
                                                      type=Account.Type.ASSET,
                                                      nature=Account.Nature.DEBIT,
                                                      party_linkable=True)
        self.other_payable = Account.objects.create(company=self.other_co, code='2104',
                                                    name='اسناد پرداختنی ب',
                                                    type=Account.Type.LIABILITY,
                                                    nature=Account.Nature.CREDIT)
        self.other_receiving = Account.objects.create(company=self.other_co, code='1202',
                                                      name='اسناد دریافتنی ب',
                                                      type=Account.Type.ASSET,
                                                      nature=Account.Nature.DEBIT)
        LedgerSetting.objects.create(company=self.other_co, ar_account=self.other_receivable,
                                     ap_account=self.other_payable,
                                     cheques_receiving_account=self.other_receiving,
                                     cheques_payable_account=self.other_payable)
        self.customer = Party.objects.create(company=self.company, name='مشتری الف',
                                             default_account=self.receivable)
        self.supplier = Party.objects.create(company=self.company, name='فروشنده ب',
                                             default_account=self.payable_acct)
        self.other_customer = Party.objects.create(company=self.other_co, name='مشتری پ',
                                                   default_account=self.other_receivable)
        self.list_url = reverse('ledger:cheque_list')
        self.new_url = reverse('ledger:cheque_create')
        self.maturity_url = reverse('ledger:cheque_maturity')

    # --- ابزارها ---
    def detail_url(self, pk):
        return reverse('ledger:cheque_detail', kwargs={'pk': pk})

    def settle_url(self, pk):
        return reverse('ledger:cheque_settle', kwargs={'pk': pk})

    def bounce_url(self, pk):
        return reverse('ledger:cheque_bounce', kwargs={'pk': pk})

    def cancel_url(self, pk):
        return reverse('ledger:cheque_cancel', kwargs={'pk': pk})

    def _user(self, name, perms, company=None):
        company = company or self.company
        user = User.objects.create_user(username=name, password='x12345!')
        member = CompanyMember.objects.create(user=user, company=company, status='active')
        role = AccountRole.objects.create(company=company, name=f'نقش-{name}', permissions=list(perms))
        MemberAccess.objects.create(member=member, role=role)
        return user

    def _msgs(self, response):
        """پیام‌های یک پاسخ redirect (با دنبال‌کردن)."""
        r = self.client.get(response['Location']) if response.status_code == 302 else response
        return [str(m.message) for m in r.context['messages']] if r.context else []

    def _login(self, user):
        self.assertTrue(self.client.login(username=user.username, password='x12345!'))

    def _mk_cheque(self, direction=Cheque.Direction.RECEIVE, company=None, **kw):
        company = company or self.company
        kw.setdefault('party', self.customer if company == self.company else self.other_customer)
        kw.setdefault('amount', D('5000000'))
        kw.setdefault('cheque_no', f'C{Cheque.objects.count() + 1}')
        kw.setdefault('issue_date', TODAY)
        kw.setdefault('due_date', TODAY)
        return create_cheque(company, self.root, direction=direction, **kw)

    # --- گیت دسترسی ---
    def test_anonymous_redirected_to_login(self):
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/login/', r['Location'])

    def test_member_without_perm_403(self):
        self._user('viewer', ['voucher.view'])
        self._login(User.objects.get(username='viewer'))
        self.assertEqual(self.client.get(self.list_url).status_code, 403)

    def test_view_only_member(self):
        self._user('acc1', ['cheque.view'])
        self._login(User.objects.get(username='acc1'))
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.context['can_create'])
        self.assertEqual(len(r.context['rows']), 0)
        self.assertEqual(self.client.get(self.new_url).status_code, 403)
        self.assertEqual(self.client.get(self.maturity_url).status_code, 200)

    def test_superuser_full_access(self):
        self._login(self.root)
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['can_create'])
        self.assertEqual(self.client.get(self.new_url).status_code, 200)
        self.assertEqual(self.client.get(self.maturity_url).status_code, 200)

    # --- فهرست و فیلترها ---
    def test_list_filters(self):
        self._login(self.root)
        self._mk_cheque(direction=Cheque.Direction.RECEIVE, cheque_no='R1')
        self._mk_cheque(direction=Cheque.Direction.PAY, party=self.supplier, cheque_no='P1')
        r = self.client.get(self.list_url + '?direction=receive')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['rows']), 1)
        self.assertEqual(r.context['rows'][0].cheque_no, 'R1')
        r = self.client.get(self.list_url + '?direction=pay')
        self.assertEqual(len(r.context['rows']), 1)
        r = self.client.get(self.list_url + '?q=1')
        self.assertEqual(len(r.context['rows']), 2)
        r = self.client.get(self.list_url + '?q=مشتری')
        self.assertEqual(len(r.context['rows']), 1)
        r = self.client.get(self.list_url + '?q=ناموجود')
        self.assertEqual(len(r.context['rows']), 0)
        # فیلتر وضعیت + خلاصهٔ سررسید بالای فهرست
        r = self.client.get(self.list_url + '?status=pending')
        self.assertEqual(len(r.context['rows']), 2)
        self.assertIn('as_of', r.context['maturity'])

    def test_company_isolation(self):
        """چک شرکت ب برای کاربر شرکت الف نشت نکند (۴۰۴)."""
        self._user('accA', ['cheque.view'], company=self.company)
        self._login(User.objects.get(username='accA'))
        ch_b = self._mk_cheque(company=self.other_co, cheque_no='B1')
        ch_a = self._mk_cheque(cheque_no='A1')
        self.assertEqual(self.client.get(self.detail_url(ch_a.pk)).status_code, 200)
        self.assertEqual(self.client.get(self.detail_url(ch_b.pk)).status_code, 404)
        chids = [c.pk for c in self.client.get(self.list_url).context['rows']]
        self.assertIn(ch_a.pk, chids)
        self.assertNotIn(ch_b.pk, chids)

    # --- صدور ---
    def test_create_get_and_post(self):
        self._user('acc1', ['cheque.view', 'cheque.create'])
        self._login(User.objects.get(username='acc1'))
        self.assertEqual(self.client.get(self.new_url).status_code, 200)
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '5000000', 'cheque_no': 'N1',
            'bank_name': 'ملی', 'issue_date': '2026-12-19', 'due_date': '2027-01-20',
            'party': str(self.customer.pk), 'description': 'بابت فروش',
            'company': str(self.company.pk),
        })
        self.assertEqual(r.status_code, 302)
        self.assertIn('/ledger/cheques/', r['Location'])
        ch = Cheque.objects.get(cheque_no='N1')
        self.assertEqual(ch.status, Cheque.Status.PENDING)
        self.assertEqual(ch.direction, Cheque.Direction.RECEIVE)
        self.assertEqual(ch.cash_account_id, self.receiving.pk)
        self.assertEqual(ch.party_id, self.customer.pk)
        self.assertEqual(ch.company_id, self.company.pk)
        # سند نهایی صدور ساخته شده (draft+final اتمی)
        self.assertIsNotNone(ch.voucher)
        self.assertEqual(ch.voucher.status, Voucher.Status.FINAL)
        self.assertEqual(ch.voucher.lines.count(), 2)
        self.assertTrue(any('ثبت شد' in m for m in self._msgs(r)))
        self.assertEqual(ch.number, Cheque.objects.count())  # شمارهٔ سیستمی شرکت

    def test_create_post_bad_form(self):
        self._user('acc1', ['cheque.view', 'cheque.create'])
        self._login(User.objects.get(username='acc1'))
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '0', 'cheque_no': 'N2',
            'issue_date': '2026-12-19', 'due_date': '2027-01-20',
            'party': str(self.customer.pk), 'company': str(self.company.pk),
        })
        self.assertEqual(r.status_code, 200)
        self.assertTrue(any('مثبت' in m for m in self._msgs(r)),
                        [str(m) for m in r.context.get('messages') or []])
        self.assertEqual(Cheque.objects.count(), 0)

    def test_create_cross_company_party_rejected(self):
        """شناسهٔ شخصِ شرکت دیگر دور زده نمی‌شود: اعتبارسنجی + هیچ چکی ساخته نمی‌شود."""
        self._user('acc1', ['cheque.view', 'cheque.create'], company=self.company)
        self._login(User.objects.get(username='acc1'))
        # شخصِ شرکت ب در محدودهٔ شرکت الف حل نمی‌شود → اعتبارسنجی، بدون ثبت.
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '100', 'cheque_no': 'X',
            'issue_date': '2026-12-19', 'due_date': '2027-01-20',
            'party': str(self.other_customer.pk), 'company': str(self.company.pk),
        })
        self.assertEqual(r.status_code, 200)
        self.assertTrue(any('انتخاب کنید' in m for m in self._msgs(r)), self._msgs(r))
        self.assertEqual(Cheque.objects.count(), 0)

    def test_create_company_param_ignored_for_member(self):
        """``?company=`` سوپریوزر است: برای عضو عادی نادیده گرفته می‌شود."""
        self._user('acc1', ['cheque.view', 'cheque.create'], company=self.company)
        self._login(User.objects.get(username='acc1'))
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '100', 'cheque_no': 'X',
            'issue_date': '2026-12-19', 'due_date': '2027-01-20',
            'party': str(self.customer.pk), 'company': str(self.other_co.pk),
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Cheque.objects.count(), 1)
        self.assertEqual(Cheque.objects.get().company_id, self.company.pk)

    def test_create_superuser_switches_company(self):
        """سوپریوزر با ``company=`` شرکت دیگر را می‌گیرد (و شخص باید از همان شرکت باشد)."""
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '100', 'cheque_no': 'B1',
            'issue_date': '2026-12-19', 'due_date': '2027-01-20',
            'party': str(self.customer.pk), 'company': str(self.other_co.pk),
        })
        self.assertEqual(r.status_code, 200)
        self.assertTrue(any('انتخاب کنید' in m for m in self._msgs(r)), self._msgs(r))
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '100', 'cheque_no': 'B2',
            'issue_date': '2026-12-19', 'due_date': '2027-01-20',
            'party': str(self.other_customer.pk), 'company': str(self.other_co.pk),
        })
        self.assertEqual(r.status_code, 302)
        ch = Cheque.objects.get()
        self.assertEqual(ch.company_id, self.other_co.pk)
        self.assertEqual(ch.party_id, self.other_customer.pk)

    def test_create_without_permission_403(self):
        """کسی که فقط ``cheque.view`` دارد نتواند چک ثبت کند (۴۰۳)."""
        self._user('acc2', ['cheque.view'], company=self.company)
        self._login(User.objects.get(username='acc2'))
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '100', 'cheque_no': 'X',
            'issue_date': '2026-12-19', 'due_date': '2027-01-20',
            'party': str(self.customer.pk), 'company': str(self.company.pk),
        })
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Cheque.objects.count(), 0)

    # --- وصول/پاس ---
    def test_settle(self):
        self._user('acc1', ['cheque.view', 'cheque.edit'])
        self._login(User.objects.get(username='acc1'))
        ch = self._mk_cheque()
        r = self.client.post(self.settle_url(ch.pk), {'date': '2026-12-19',
                                                      'cash_account': str(self.cash.pk),
                                                      'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.COLLECTED)
        self.assertIsNotNone(ch.settle_voucher)
        self.assertEqual(ch.settle_voucher.status, Voucher.Status.FINAL)
        self.assertEqual(ch.settle_voucher.voucher_type, Voucher.Type.RECEIPT)
        # تراز سند تسویه صفر است
        self.assertEqual(ch.settle_voucher.total_debit, ch.settle_voucher.total_credit)
        self.assertEqual(ch.settle_voucher.total_debit, ch.amount)

    def test_settle_requires_cash_account(self):
        self._login(self.root)
        ch = self._mk_cheque()
        r = self.client.post(self.settle_url(ch.pk), {'date': '2026-12-19',
                                                      'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(any('حساب بانک' in m for m in self._msgs(r)))
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.PENDING)
        self.assertIsNone(ch.settle_voucher)

    def test_settle_double_blocked(self):
        self._login(self.root)
        ch = self._mk_cheque()
        self.client.post(self.settle_url(ch.pk), {'date': '2026-12-19',
                                                  'cash_account': str(self.cash.pk),
                                                  'company': str(self.company.pk)})
        r = self.client.post(self.settle_url(ch.pk), {'date': '2026-12-20',
                                                      'cash_account': str(self.cash.pk),
                                                      'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        msgs = self._msgs(r)
        self.assertTrue(any('در جریان' in m for m in msgs), msgs)
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.COLLECTED)

    def test_settle_cross_company_cash_404(self):
        """حساب بانک شرکت دیگر برای تسویه پذیرفته نشود (۴۰۴ روی چک خودی،
        ولی حساب نشتی به‌عنوان None رد می‌شود)."""
        self._login(self.root)
        ch = self._mk_cheque()
        other_cash = Account.objects.create(company=self.other_co, code='10201', name='بانک ب',
                                            type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        r = self.client.post(self.settle_url(ch.pk), {'date': '2026-12-19',
                                                      'cash_account': str(other_cash.pk),
                                                      'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.PENDING)

    def test_settle_pay_direction(self):
        self._login(self.root)
        ch = self._mk_cheque(direction=Cheque.Direction.PAY, party=self.supplier)
        r = self.client.post(self.settle_url(ch.pk), {'date': '2026-12-19',
                                                      'cash_account': str(self.cash.pk),
                                                      'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.PAID)
        self.assertEqual(ch.settle_voucher.voucher_type, Voucher.Type.PAYMENT)

    # --- برگشت ---
    def test_bounce(self):
        self._login(self.root)
        ch = self._mk_cheque()
        r = self.client.post(self.bounce_url(ch.pk), {'date': '2026-12-19',
                                                      'note': 'کسری وجه',
                                                      'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.BOUNCED)
        self.assertEqual(ch.voucher.status, Voucher.Status.FINAL)
        self.assertIsNotNone(ch.settle_voucher)
        self.assertEqual(ch.settle_voucher.status, Voucher.Status.FINAL)
        self.assertEqual(ch.settle_voucher.voucher_type, Voucher.Type.RECEIPT)
        # سند برگشت طلب را به حساب شخص برمی‌گرداند (party روی یکی از سطرها)
        self.assertTrue(ch.settle_voucher.lines.filter(party=self.customer).exists())

    def test_bounce_wrong_status_blocked(self):
        self._login(self.root)
        ch = self._mk_cheque()
        self.client.post(self.cancel_url(ch.pk), {'company': str(self.company.pk)})
        r = self.client.post(self.bounce_url(ch.pk), {'date': '2026-12-19',
                                                      'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.CANCELLED)

    # --- ابطال ---
    def test_cancel(self):
        self._login(self.root)
        ch = self._mk_cheque()
        issue = ch.voucher
        r = self.client.post(self.cancel_url(ch.pk), {'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.CANCELLED)
        # سندِ ابطال (برعکسِ سندِ صدور) ساخته می‌شود
        rev = Voucher.objects.filter(reverses=issue).first()
        self.assertIsNotNone(rev)
        self.assertEqual(rev.status, Voucher.Status.FINAL)
        self.assertEqual(rev.reverses_id, issue.pk)
        self.assertEqual(issue.lines.count() + rev.lines.count(), 4)

    def test_cancel_wrong_status_blocked(self):
        self._login(self.root)
        ch = self._mk_cheque()
        self.client.post(self.settle_url(ch.pk), {'date': '2026-12-19',
                                                  'cash_account': str(self.cash.pk),
                                                  'company': str(self.company.pk)})
        r = self.client.post(self.cancel_url(ch.pk), {'company': str(self.company.pk)})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(any('تسویه‌نشده' in m for m in self._msgs(r)))
        ch.refresh_from_db()
        self.assertEqual(ch.status, Cheque.Status.COLLECTED)
        self.assertFalse(Voucher.objects.filter(reverses=ch.voucher).exists())

    def test_get_on_action_urls_405(self):
        self._login(self.root)
        ch = self._mk_cheque()
        for url in (self.settle_url(ch.pk), self.bounce_url(ch.pk), self.cancel_url(ch.pk)):
            self.assertEqual(self.client.get(url).status_code, 405)

    # --- سررسید ---
    def test_maturity_report_page(self):
        self._login(self.root)
        with mock.patch('ledger.services.cheques.timezone.localdate', return_value=TODAY):
            self._mk_cheque(cheque_no='OVD', issue_date=date(2026, 9, 1),
                            due_date=date(2026, 11, 1))    # معوق
            self._mk_cheque(cheque_no='SOON', due_date=date(2026, 12, 21))   # تا ۷ روز
            self._mk_cheque(cheque_no='LATER', due_date=date(2027, 3, 1))    # بیرون افق
            r = self.client.get(self.maturity_url)
        self.assertEqual(r.status_code, 200)
        report = r.context['report']
        self.assertEqual([c.cheque_no for c in report['overdue']], ['OVD'])
        self.assertEqual([c.cheque_no for c in report['due_soon']], ['SOON'])
        self.assertEqual(report['overdue_receive'], D('5000000'))
        self.assertEqual(report['due_soon_receive'], D('5000000'))
        self.assertEqual(report['overdue_pay'], D('0'))
        self.assertEqual(report['as_of'], TODAY)
        self.assertEqual(report['horizon'], TODAY + timedelta(days=7))

    def test_maturity_counts_in_context(self):
        self._login(self.root)
        with mock.patch('ledger.services.cheques.timezone.localdate', return_value=TODAY):
            self._mk_cheque(cheque_no='OVD', issue_date=date(2026, 9, 1),
                            due_date=date(2026, 11, 1))
            self._mk_cheque(cheque_no='SOON', due_date=date(2026, 12, 21))
            r = self.client.get(self.maturity_url)
        self.assertEqual(r.context['overdue_count'], 1)
        self.assertEqual(r.context['due_soon_count'], 1)

    def test_maturity_page_renders_numbers(self):
        """قالب سررسید واقعاً اعداد را نشان می‌دهد (نه متغیر خالی)."""
        self._login(self.root)
        with mock.patch('ledger.services.cheques.timezone.localdate', return_value=TODAY):
            self._mk_cheque(cheque_no='OVD', amount=5000000,
                            issue_date=date(2026, 9, 1), due_date=date(2026, 11, 1))
            self._mk_cheque(cheque_no='SOON', amount=7000000, due_date=date(2026, 12, 21))
            r = self.client.get(self.maturity_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '5000000')
        self.assertContains(r, '7000000')
        self.assertContains(r, 'OVD')
        self.assertContains(r, 'SOON')
        self.assertContains(r, self.customer.name)

    def test_list_page_shows_maturity_boxes(self):
        """کادرهای بالای فهرست چک هم عدد می‌دهند."""
        self._login(self.root)
        with mock.patch('ledger.services.cheques.timezone.localdate', return_value=TODAY):
            self._mk_cheque(cheque_no='OVD', amount=3000000,
                            issue_date=date(2026, 9, 1), due_date=date(2026, 11, 1))
            r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'سررسید معوق (دریافتنی)')
        self.assertContains(r, '3000000')

    def test_maturity_split_directions(self):
        """سررسیدها برحسب جهت جدا شماره می‌شوند."""
        self._login(self.root)
        with mock.patch('ledger.services.cheques.timezone.localdate', return_value=TODAY):
            self._mk_cheque(cheque_no='R', amount=100, due_date=date(2026, 12, 20))
            self._mk_cheque(cheque_no='P', direction=Cheque.Direction.PAY, party=self.supplier,
                            amount=250, due_date=date(2026, 12, 21))
            r = self.client.get(self.maturity_url)
        rep = r.context['report']
        self.assertEqual(rep['due_soon_receive'], D('100'))
        self.assertEqual(rep['due_soon_pay'], D('250'))

    def test_settled_cheque_not_in_maturity(self):
        self._login(self.root)
        with mock.patch('ledger.services.cheques.timezone.localdate', return_value=TODAY):
            ch = self._mk_cheque(cheque_no='OVD', issue_date=date(2026, 9, 1),
                                 due_date=date(2026, 11, 1))
            self.client.post(self.settle_url(ch.pk), {'date': '2026-12-19',
                                                      'cash_account': str(self.cash.pk),
                                                      'company': str(self.company.pk)})
            r = self.client.get(self.maturity_url)
        self.assertEqual(r.context['report']['overdue'], [])
        self.assertEqual(r.context['overdue_count'], 0)

    def test_maturity_cross_company_leak(self):
        """گزارش سررسید فقط چک‌های شرکت خود را نشان می‌دهد."""
        self._login(self.root)
        with mock.patch('ledger.services.cheques.timezone.localdate', return_value=TODAY):
            self._mk_cheque(cheque_no='MINE', due_date=date(2026, 12, 20))
            create_cheque(self.other_co, self.root, direction=Cheque.Direction.RECEIVE,
                          party=self.other_customer, amount=D('9'), cheque_no='THEIRS',
                          issue_date=TODAY, due_date=date(2026, 12, 20))
            r = self.client.get(self.maturity_url)
        nos = {c.cheque_no for c in r.context['report']['due_soon']}
        self.assertEqual(nos, {'MINE'})
