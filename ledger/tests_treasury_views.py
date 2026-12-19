# -*- coding: utf-8 -*-
"""تست ویوهای خزانه (دریافت/پرداخت) — گیت مجوز، ثبت/ابطال و عدم نشتی بین شرکت‌ها.

ثبت و ابطال کار سرویس ``services/payments.py`` است؛ این تست‌ها سمت ویو را
می‌سنجند: گیت ``treasury.*``، اعتبارسنجی فرم، فیلترها، ابطال با سندِ برعکس و
اینکه دادهٔ شرکتی به شرکت دیگر نشت نکند.

نکتهٔ تاریخ: ``cancel_payment`` تاریخ سندِ برگشت را از ``timezone.localdate``
می‌گیرد؛ با ``mock.patch`` روی «امروز» ثابت می‌گذاریم تا تست به تاریخ واقعیِ
اجرا وابسته نباشد (و سندِ برگشت داخل سال مالی فعال بیفتد).
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember
from companies.models import Company
from ledger.models import Account, AccountRole, Party, Payment, Voucher
from ledger.services.fiscal import create_fiscal_year
from ledger.services.payments import create_payment

from .models import MemberAccess

D = Decimal
User = get_user_model()
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)
TODAY = date(2026, 12, 19)  # داخل سال مالی ۱۴۰۴


class TreasuryViewsTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True, is_staff=True)
        self.company = Company.objects.create(name='شرکت الف')
        self.other_co = Company.objects.create(name='شرکت ب')
        create_fiscal_year(self.company, self.root, '۱۴۰۴', FY_START, FY_END)
        create_fiscal_year(self.other_co, self.root, '۱۴۰۴', FY_START, FY_END)
        # حساب‌های شرکت الف
        self.cash = Account.objects.create(company=self.company, code='10201', name='صندوق',
                                           type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        self.receivable = Account.objects.create(company=self.company, code='1102', name='حساب‌های دریافتنی',
                                                 type=Account.Type.ASSET, nature=Account.Nature.DEBIT,
                                                 party_linkable=True)
        self.payable = Account.objects.create(company=self.company, code='2102', name='حساب‌های پرداختنی',
                                              type=Account.Type.LIABILITY, nature=Account.Nature.CREDIT,
                                              party_linkable=True)
        self.expense = Account.objects.create(company=self.company, code='5101', name='هزینه‌ها',
                                              type=Account.Type.EXPENSE, nature=Account.Nature.DEBIT)
        # حساب‌های شرکت ب (برای تست عدم نشتی)
        self.other_cash = Account.objects.create(company=self.other_co, code='10201', name='صندوق',
                                                 type=Account.Type.ASSET, nature=Account.Nature.DEBIT)
        self.other_receivable = Account.objects.create(company=self.other_co, code='1102', name='حساب‌های دریافتنی',
                                                       type=Account.Type.ASSET, nature=Account.Nature.DEBIT,
                                                       party_linkable=True)
        self.customer = Party.objects.create(company=self.company, name='مشتری الف',
                                             default_account=self.receivable)
        self.supplier = Party.objects.create(company=self.company, name='فروشنده ب',
                                             default_account=self.payable)
        self.list_url = reverse('ledger:treasury_list')
        self.new_url = reverse('ledger:treasury_create')

    # --- ابزارها ---
    def detail_url(self, pk):
        return reverse('ledger:treasury_detail', kwargs={'pk': pk})

    def cancel_url(self, pk):
        return reverse('ledger:treasury_cancel', kwargs={'pk': pk})

    def _user(self, name, perms, company=None):
        company = company or self.company
        user = User.objects.create_user(username=name, password='x12345!')
        member = CompanyMember.objects.create(user=user, company=company, status='active')
        role = AccountRole.objects.create(company=company, name=f'نقش-{name}', permissions=list(perms))
        MemberAccess.objects.create(member=member, role=role)
        return user

    def _msgs(self, response):
        return [str(m.message) for m in get_messages(response.wsgi_request)]

    def _follow_msgs(self, response):
        return [str(m.message) for m in response.context['messages']]

    def _login(self, user):
        self.assertTrue(self.client.login(username=user.username, password='x12345!'))

    # --- گیت دسترسی ---
    def test_anonymous_redirected_to_login(self):
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/login/', r['Location'])

    def test_user_without_membership_blocked(self):
        """بی‌عضویت اول به «در انتظار پیوستن» می‌رود (میدل‌ور)، بعد از آن ۴۰۳."""
        User.objects.create_user(username='nobody', password='x12345!')
        self.client.login(username='nobody', password='x12345!')
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/pending', r['Location'])

    def test_member_without_perm_403(self):
        self._user('viewer', ['voucher.view'])
        self._login(User.objects.get(username='viewer'))
        self.assertEqual(self.client.get(self.list_url).status_code, 403)

    def test_view_only_member(self):
        self._user('acc1', ['treasury.view'])
        self._login(User.objects.get(username='acc1'))
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.context['can_create'])
        # فرم ثبت و ابطال نیاز به treasury.create/edit دارند
        self.assertEqual(self.client.get(self.new_url).status_code, 403)

    def test_wildcard_perm_can_open_form(self):
        self._user('treas', ['treasury.*'])
        self._login(User.objects.get(username='treas'))
        r = self.client.get(self.new_url)
        self.assertEqual(r.status_code, 200)
        self.assertIn(self.cash, r.context['cash_accounts'])

    # --- نمایش لیست ---
    def test_superuser_sees_own_company_list(self):
        self._login(self.root)
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['company'], self.company)
        self.assertTrue(r.context['can_create'])

    def test_superuser_company_param(self):
        self._login(self.root)
        r = self.client.get(self.list_url, {'company': self.other_co.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['company'], self.other_co)

    # --- ثبت ---
    def test_create_receive_post(self):
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '1500000', 'date': TODAY.isoformat(),
            'method': 'cash', 'cash_account': str(self.cash.pk),
            'party': str(self.customer.pk), 'description': 'تن.test'})
        p = Payment.objects.get()
        self.assertRedirects(r, self.detail_url(p.pk))
        self.assertEqual(p.direction, Payment.Direction.RECEIVE)
        self.assertEqual(p.status, Payment.Status.FINALIZED)
        self.assertIsNotNone(p.number)
        self.assertEqual(p.cash_account, self.cash)
        self.assertEqual(p.counterpart_account, self.receivable)
        v = p.voucher
        self.assertEqual(v.status, Voucher.Status.FINAL)
        self.assertEqual(v.voucher_type, Voucher.Type.RECEIPT)
        lines = list(v.lines.order_by('pk'))
        self.assertEqual(len(lines), 2)
        self.assertEqual((lines[0].account_id, int(lines[0].debit), int(lines[0].credit)),
                         (self.cash.pk, 1500000, 0))
        self.assertEqual((lines[1].account_id, int(lines[1].debit), int(lines[1].credit)),
                         (self.receivable.pk, 0, 1500000))
        self.assertEqual(lines[1].party_id, self.customer.pk)

    def test_create_pay_post_with_party(self):
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'pay', 'amount': '300000', 'date': TODAY.isoformat(),
            'method': 'bank', 'cash_account': str(self.cash.pk),
            'party': str(self.supplier.pk), 'description': ''})
        p = Payment.objects.get()
        self.assertRedirects(r, self.detail_url(p.pk))
        self.assertEqual(p.direction, Payment.Direction.PAY)
        self.assertEqual(p.counterpart_account, self.payable)
        lines = list(p.voucher.lines.order_by('pk'))
        self.assertEqual((lines[0].account_id, int(lines[0].debit), int(lines[0].credit)),
                         (self.payable.pk, 300000, 0))
        self.assertEqual((lines[1].account_id, int(lines[1].debit), int(lines[1].credit)),
                         (self.cash.pk, 0, 300000))
        self.assertEqual(p.voucher.voucher_type, Voucher.Type.PAYMENT)

    def test_create_pay_post_counterpart_only(self):
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'pay', 'amount': '50000', 'date': TODAY.isoformat(),
            'method': 'cash', 'cash_account': str(self.cash.pk),
            'counterpart_account': str(self.expense.pk), 'description': 'هزینه تن'})
        p = Payment.objects.get()
        self.assertRedirects(r, self.detail_url(p.pk))
        self.assertIsNone(p.party_id)
        lines = list(p.voucher.lines.order_by('pk'))
        self.assertEqual((lines[0].account_id, int(lines[0].debit)), (self.expense.pk, 50000))
        self.assertEqual((lines[1].account_id, int(lines[1].credit)), (self.cash.pk, 50000))

    def test_create_without_counterpart_stays_on_form(self):
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '1000', 'date': TODAY.isoformat(),
            'method': 'cash', 'cash_account': str(self.cash.pk),
            'party': '', 'counterpart_account': '', 'description': ''})
        self.assertEqual(r.status_code, 200)  # فرم دوباره باز می‌شود
        self.assertEqual(Payment.objects.count(), 0)
        self.assertIn('طرف‌حساب', ' '.join(self._msgs(r)))

    def test_create_bad_amount_stays_on_form(self):
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': 'abc', 'date': TODAY.isoformat(),
            'method': 'cash', 'cash_account': str(self.cash.pk),
            'party': str(self.customer.pk), 'description': ''})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Payment.objects.count(), 0)

    def test_create_negative_amount_stays_on_form(self):
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '-5000', 'date': TODAY.isoformat(),
            'method': 'cash', 'cash_account': str(self.cash.pk),
            'party': str(self.customer.pk), 'description': ''})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Payment.objects.count(), 0)

    def test_create_bad_direction_stays_on_form(self):
        self._login(self.root)
        r = self.client.post(self.new_url, {
            'direction': 'xxx', 'amount': '1000', 'date': TODAY.isoformat(),
            'method': 'cash', 'cash_account': str(self.cash.pk),
            'party': str(self.customer.pk), 'description': ''})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Payment.objects.count(), 0)

    def test_create_party_of_other_company_rejected(self):
        other_party = Party.objects.create(company=self.other_co, name='مشتری ب',
                                           default_account=self.other_receivable)
        self._user('treas', ['treasury.*'])
        self._login(User.objects.get(username='treas'))
        r = self.client.post(self.new_url, {
            'direction': 'receive', 'amount': '1000', 'date': TODAY.isoformat(),
            'method': 'cash', 'cash_account': str(self.cash.pk),
            'party': str(other_party.pk), 'description': ''})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Payment.objects.count(), 0)

    # --- جزئیات ---
    def test_detail_page(self):
        p = create_payment(self.company, self.root, direction='receive', amount=D('200000'),
                           cash_account=self.cash, party=self.customer, date=TODAY,
                           description='تن.detail')
        self._login(self.root)
        r = self.client.get(self.detail_url(p.pk))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['payment'], p)
        self.assertTrue(r.context['can_cancel'])
        self.assertEqual(len(r.context['lines']), 2)

    # --- ابطال ---
    def test_cancel_by_superuser(self):
        p = create_payment(self.company, self.root, direction='receive', amount=D('50000'),
                           cash_account=self.cash, party=self.customer, date=TODAY)
        self._login(self.root)
        with mock.patch('django.utils.timezone.localdate', return_value=TODAY):
            r = self.client.post(self.cancel_url(p.pk), follow=True)
        self.assertEqual(r.status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.status, Payment.Status.CANCELLED)
        self.assertEqual(Voucher.objects.filter(company=self.company).count(), 2)
        agg = Voucher.objects.filter(company=self.company).aggregate(
            d=Sum('lines__debit'), c=Sum('lines__credit'))
        self.assertEqual(agg['d'], agg['c'])
        rev = Voucher.objects.filter(company=self.company, voucher_type=Voucher.Type.REVERSAL).get()
        self.assertEqual(rev.status, Voucher.Status.FINAL)
        # آینه: بدهکار/بستانکار هر سطری جابه‌جا شده و حساب‌ها یکسان‌اند
        orig = {l.account_id: (int(l.debit), int(l.credit)) for l in p.voucher.lines.all()}
        for l in rev.lines.all():
            d, c = orig[l.account_id]
            self.assertEqual((int(l.debit), int(l.credit)), (c, d))

    def test_cancel_requires_edit_perm(self):
        p = create_payment(self.company, self.root, direction='receive', amount=D('10000'),
                           cash_account=self.cash, party=self.customer, date=TODAY)
        self._user('acc2', ['treasury.view'])
        self._login(User.objects.get(username='acc2'))
        with mock.patch('django.utils.timezone.localdate', return_value=TODAY):
            r = self.client.post(self.cancel_url(p.pk))
        self.assertEqual(r.status_code, 403)
        p.refresh_from_db()
        self.assertEqual(p.status, Payment.Status.FINALIZED)

    def test_cancel_without_voucher(self):
        p = Payment.objects.create(company=self.company, direction='receive', date=TODAY,
                                   cash_account=self.cash, counterpart_account=self.receivable,
                                   amount=D('1000'), status='draft')
        self._login(self.root)
        with mock.patch('django.utils.timezone.localdate', return_value=TODAY):
            r = self.client.post(self.cancel_url(p.pk), follow=True)
        self.assertEqual(r.status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.status, Payment.Status.DRAFT)  # دست‌نخورده
        self.assertIn('یافت نشد', ' '.join(self._follow_msgs(r)))

    def test_cancel_twice_rejected(self):
        p = create_payment(self.company, self.root, direction='receive', amount=D('90000'),
                           cash_account=self.cash, party=self.customer, date=TODAY)
        self._login(self.root)
        with mock.patch('django.utils.timezone.localdate', return_value=TODAY):
            self.client.post(self.cancel_url(p.pk))
            r = self.client.post(self.cancel_url(p.pk), follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Voucher.objects.filter(company=self.company).count(), 2)  # فقط یک برگشت
        p.refresh_from_db()
        self.assertEqual(p.status, Payment.Status.CANCELLED)

    # --- فیلترهای لیست ---
    def test_list_filters(self):
        p1 = create_payment(self.company, self.root, direction='receive', amount=D('50000'),
                            cash_account=self.cash, party=self.customer, date=TODAY,
                            description='یونیک-۱۲۳')
        p2 = create_payment(self.company, self.root, direction='pay', amount=D('70000'),
                            cash_account=self.cash, party=self.supplier, date=TODAY)
        self._login(self.root)
        r = self.client.get(self.list_url, {'direction': 'pay'})
        self.assertEqual([x.pk for x in r.context['rows']], [p2.pk])
        r = self.client.get(self.list_url, {'direction': 'receive'})
        self.assertEqual([x.pk for x in r.context['rows']], [p1.pk])
        r = self.client.get(self.list_url, {'q': 'یونیک'})
        self.assertEqual([x.pk for x in r.context['rows']], [p1.pk])
        with mock.patch('django.utils.timezone.localdate', return_value=TODAY):
            self.client.post(self.cancel_url(p1.pk))
        r = self.client.get(self.list_url, {'status': 'cancelled'})
        self.assertEqual([x.pk for x in r.context['rows']], [p1.pk])
        r = self.client.get(self.list_url, {'status': 'finalized'})
        self.assertEqual([x.pk for x in r.context['rows']], [p2.pk])

    # --- عدم نشتی بین شرکت‌ها ---
    def test_other_company_member_sees_own_company_only(self):
        p_a = create_payment(self.company, self.root, direction='receive', amount=D('50000'),
                             cash_account=self.cash, party=self.customer, date=TODAY)
        other_party = Party.objects.create(company=self.other_co, name='مشتری ب',
                                           default_account=self.other_receivable)
        p_b = create_payment(self.other_co, self.root, direction='receive', amount=D('70000'),
                             cash_account=self.other_cash, party=other_party, date=TODAY)
        self._user('accX', ['treasury.view'], company=self.other_co)
        self._login(User.objects.get(username='accX'))
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        ids = [x.pk for x in r.context['rows']]
        self.assertIn(p_b.pk, ids)
        self.assertNotIn(p_a.pk, ids)
        # جزئیات سند شرکت دیگر → ۴۰۴ (کوئری company-scoped است)
        self.assertEqual(self.client.get(self.detail_url(p_a.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url(p_b.pk)).status_code, 200)
