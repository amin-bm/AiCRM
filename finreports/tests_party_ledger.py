# -*- coding: utf-8 -*-
"""تست‌های «مانده و معین اشخاص» (گزارشِ طرفِ شخص، نه طرفِ حساب).

عددها از سرویس ``partyledger`` و فایلِ اکسل از ``xlsx`` می‌آیند؛ تست باید
«همان عدد در صفحه و فایل» را ببیند، پس هیچ عددی داخل تست ساخته نمی‌شود.
"""
import io
from datetime import date
from decimal import Decimal

import openpyxl

from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from ledger.models import Account, AccountRole, MemberAccess, Party, PartyRole
from ledger.services.vouchers import create_voucher, finalize_voucher
from ledger.tests import LedgerTestMixin

from .services import partyledger as pl
from .services import xlsx

D = Decimal


class PartyLedgerServiceTests(LedgerTestMixin, TestCase):
    """گروهِ اشخاص، فیلتر ``side``/نقش و معینِ یک شخص."""

    def setUp(self):
        super().setUp()
        self.customer = Party.objects.create(company=self.company, name='مشتری الف')
        self.supplier = Party.objects.create(company=self.company, name='فروشنده ب')
        self.ar = self._acc('1202', 'دریافتنی اشخاص', Account.Type.ASSET,
                            Account.Nature.DEBIT, party_linkable=True)
        self.ap = self._acc('2102', 'پرداختنی اشخاص', Account.Type.LIABILITY,
                            Account.Nature.CREDIT, party_linkable=True)
        # ``code`` یکتاست و پیش‌فرضش تهی؛ دو نقشِ بی‌کد، دومی را می‌شکند.
        self.buyer = PartyRole.objects.create(name='مشتری',
                                              code=PartyRole.Code.CUSTOMER)
        self.seller = PartyRole.objects.create(name='فروشنده',
                                               code=PartyRole.Code.SUPPLIER)
        self.customer.roles.add(self.buyer)
        self.supplier.roles.add(self.seller)

    # ``LedgerTestMixin.lines`` فقط حساب/بدهکار/بستانکار می‌سازد؛ همین متد را
    # با ``party`` بازنویسی می‌کنیم تا ``make_voucher`` دست‌نخورده بماند.
    def lines(self, *quads):
        return [{'account': a, 'debit': d, 'credit': c, 'party': p}
                for a, d, c, p in quads]

    def post(self, quads, when=date(2026, 4, 10)):
        return finalize_voucher(self.make_voucher(quads, when=when), self.user)

    def test_groups_by_party_and_side_from_sign(self):
        self.post([(self.ar, D('100.00'), D('0.00'), self.customer),
                   (self.cash, D('0.00'), D('100.00'), None)])
        self.post([(self.ar, D('50.00'), D('0.00'), self.customer),
                   (self.cash, D('0.00'), D('50.00'), None)])
        # بدهکار/بستانکار از *علامتِ قلمِ دارای شخص* می‌آید، نه از نامِ حساب:
        # برای بستانکار باید قلمِ ``party`` بستانکار باشد.
        self.post([(self.ap, D('0.00'), D('80.00'), self.supplier),
                   (self.cash, D('80.00'), D('0.00'), None)])

        res = pl.party_balances(self.company, self.fy)
        by_name = {r['party'].name: r for r in res['rows']}
        self.assertEqual(set(by_name), {'مشتری الف', 'فروشنده ب'})
        # سمت از *علامتِ* مانده می‌آید نه از نقشِ شخص.
        self.assertEqual(by_name['مشتری الف']['closing'], D('150.00'))
        self.assertEqual(by_name['مشتری الف']['side'], 'debtor')
        self.assertEqual(by_name['مشتری الف']['side_label'], 'بدهکار')
        self.assertEqual(by_name['فروشنده ب']['closing'], D('-80.00'))
        self.assertEqual(by_name['فروشنده ب']['side'], 'creditor')
        self.assertEqual(res['total_closing'], D('70.00'))
        self.assertTrue(res['equation_ok'])
        self.assertEqual(res['count'], 2)

    def test_side_filter_keeps_only_that_side(self):
        self.post([(self.ar, D('100.00'), D('0.00'), self.customer),
                   (self.cash, D('0.00'), D('100.00'), None)])
        self.post([(self.ap, D('0.00'), D('80.00'), self.supplier),
                   (self.cash, D('80.00'), D('0.00'), None)])

        debtors = pl.party_balances(self.company, self.fy, side='debtor')
        self.assertEqual([r['party'].name for r in debtors['rows']], ['مشتری الف'])
        creditors = pl.party_balances(self.company, self.fy, side='creditor')
        self.assertEqual([r['party'].name for r in creditors['rows']], ['فروشنده ب'])
        # با فیلترِ سمت جمع‌ها فقط همان ردیف‌هاست و صفحه باید بگوید.
        self.assertTrue(any('فیلتر' in n for n in creditors['notes']))

    def test_role_filter(self):
        self.post([(self.ar, D('100.00'), D('0.00'), self.customer),
                   (self.cash, D('0.00'), D('100.00'), None)])
        self.post([(self.ap, D('0.00'), D('80.00'), self.supplier),
                   (self.cash, D('80.00'), D('0.00'), None)])

        res = pl.party_balances(self.company, self.fy, role=self.buyer.pk)
        self.assertEqual([r['party'].name for r in res['rows']], ['مشتری الف'])
        self.assertTrue(pl.party_balances(self.company, self.fy, role=999999)['empty'])

    def test_statement_runs_and_balances(self):
        self.post([(self.ar, D('100.00'), D('0.00'), self.customer),
                   (self.cash, D('0.00'), D('100.00'), None)])
        self.post([(self.ar, D('0.00'), D('30.00'), self.customer),
                   (self.cash, D('30.00'), D('0.00'), None)])

        st = pl.party_statement(self.company, self.fy, self.customer)
        self.assertEqual(len(st['rows']), 2)
        self.assertEqual(st['total_debit'], D('100.00'))
        self.assertEqual(st['total_credit'], D('30.00'))
        self.assertEqual(st['closing'], D('70.00'))
        self.assertEqual(st['closing_type'], 'debtor')
        self.assertEqual(st['closing_type_label'], 'بدهکار')
        # برچسبِ علامت *روی هر قلم* است نه روی کل برگه.
        self.assertEqual(st['rows'][-1]['sign_label'], 'بدهکار')
        self.assertTrue(st['equation_ok'])
        self.assertEqual(st['count'], 2)
        self.assertEqual([i['account'].code for i in st['by_account']], ['1202'])

    def test_statement_ignores_other_companies_party(self):
        foreign = Party.objects.create(company=self.other, name='مشتری الف (ب)')
        st = pl.party_statement(self.company, self.fy, foreign)
        self.assertTrue(st['empty'])
        self.assertEqual(st['rows'], [])

    def test_role_options_are_company_scoped(self):
        names = [r.name for r in pl.role_options(self.company)]
        self.assertEqual(sorted(names), ['فروشنده', 'مشتری'])


class PartyLedgerAccessTests(LedgerTestMixin, TestCase):
    """گیت صفحه، رندر و مسیرِ ``export``.

    عمداً از راه HTTP: آنچه باید تضمین شود «همان عددِ سرویس روی صفحه و در
    فایل» است و این فقط با رندر و دانلود سنجیده می‌شود.
    """

    URL = '/reports/party-ledger/'

    def setUp(self):
        super().setUp()
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        self.customer = Party.objects.create(company=self.company, name='مشتری الف')

    def _grant(self, perms):
        role = AccountRole.objects.create(
            company=self.company, name='نقش‌تست-' + perms[0],
            permissions=list(perms), created_by=self.user)
        MemberAccess.objects.create(member=self.membership, role=role)

    def _party_lines(self, party):
        # ``make_voucher``ِ mixin شخص نمی‌شناسد؛ قلم‌ها مستقیم ساخته می‌شوند.
        return [{'account': self.ar, 'debit': D('100.00'), 'credit': D('0.00'),
                 'party': party},
                {'account': self.cash, 'debit': D('0.00'), 'credit': D('100.00')}]

    def _post_party_sale(self):
        finalize_voucher(create_voucher(
            self.company, self.user, fiscal_year=self.fy,
            date=date(2026, 5, 12),
            lines=self._party_lines(self.customer)), self.user)

    def test_anonymous_redirected(self):
        r = self.client.get(self.URL)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r.url.lower())

    def test_member_without_access_denied(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_view_perm_renders_party_and_number(self):
        self._grant(['report.view'])
        self._post_party_sale()
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'party': self.customer.pk, 'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['party'].pk, self.customer.pk)
        self.assertContains(r, 'مشتری الف')
        # عدد خامِ Decimal مثل بقیهٔ گزارش‌ها، نه جداکنندهٔ هزارگان
        self.assertContains(r, '100.00')

    def test_foreign_party_is_rejected_not_silently_empty(self):
        self._grant(['report.view'])
        foreign = Party.objects.create(company=self.other, name='مشتری الف (ب)')
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'party': foreign.pk, 'fy': self.fy.pk})
        # شخصِ شرکت دیگر «خطای صریح» است، نه معینِ شخصِ دیگری
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['party'])
        self.assertEqual(r.context['selected_error'], 'party')

    def test_export_requires_permission(self):
        url = reverse('finreports:party_ledger') + '?export=xlsx&fy=%s' % self.fy.pk
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_export_xlsx_carries_same_numbers_as_page(self):
        self._grant(['report.view', 'report.export'])
        self._post_party_sale()
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'party': self.customer.pk, 'fy': self.fy.pk,
                                       'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], xlsx.CONTENT_TYPE)
        self.assertIn('party-ledger', r['Content-Disposition'])

        book = openpyxl.load_workbook(io.BytesIO(r.content))
        self.assertEqual(len(book.sheetnames), 2)
        values = [c.value for sh in book for row in sh.iter_rows() for c in row]
        # همان عددِ صفحه باید در فایل هم باشد
        self.assertIn('مشتری الف', values)
        self.assertTrue(any(isinstance(v, (int, float)) and float(v) == 100.0
                            for v in values))

    def test_hub_links_to_party_ledger(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get('/reports/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'party-ledger')
