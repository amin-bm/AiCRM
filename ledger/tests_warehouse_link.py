# -*- coding: utf-8 -*-
"""تست پل دوطرفه: سند حسابداری ↔ سند انبار.

قاعده: لینک به ``inventory:doc-detail`` در صفحهٔ سند فقط وقتی رندر می‌شود که
کاربر هم مجوز حسابداری (``PERM_VIEW``) و هم ``doc.view`` را داشته باشد و هم به
انبارِ آن سند دسترسی (``WarehouseStaff``) داشته باشد؛ در غیر این صورت شمارهٔ
سند انبار متنِ بی‌لینک است تا آدرس/وجود اسناد پنل انبارداری فاش نشود.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember
from companies.models import Company
from inventory.models import Warehouse, WarehouseDoc, WarehouseStaff
from ledger.models import Account, AccountRole, MemberAccess
from ledger.services.fiscal import create_fiscal_year
from ledger.services.vouchers import create_voucher
from ledger.views import PERM_VIEW

D = Decimal
MARK = '<div class="led-inv">'  # بلوک اسناد انبار (نه خودِ CSS)


class WarehouseLinkTest(TestCase):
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
        self.wh = Warehouse.objects.create(company=self.company, name='انبار مرکزی', is_main=True)
        self.other_wh = Warehouse.objects.create(company=self.other_co, name='انبار شرکت ب')

        self.voucher = self._voucher(self.company, self.fy)
        self.doc = WarehouseDoc.objects.create(
            company=self.company, kind=WarehouseDoc.Kind.RECEIPT, number=7,
            date=date(2026, 4, 1), warehouse=self.wh,
            status=WarehouseDoc.Status.APPROVED, voucher=self.voucher)
        self.url = reverse('ledger:voucher_detail', kwargs={'pk': self.voucher.pk})
        self.doc_url = reverse('inventory:doc-detail', kwargs={'pk': self.doc.pk})

    def _voucher(self, company, fy):
        return create_voucher(
            company, self.root, fiscal_year=fy, date=date(2026, 4, 1),
            description='سند آزمایشی',
            lines=[{'account': self.cash, 'debit': D('100000')},
                   {'account': self.sales, 'credit': D('100000')}])

    def _user(self, name, perms, warehouses=None):
        """کاربر واقعی با ``MemberAccess`` (نقش حسابداری) + در صورت نیاز انبار."""
        user = get_user_model().objects.create_user(username=name, password='x12345!')
        member = CompanyMember.objects.create(user=user, company=self.company, status='active')
        role = AccountRole.objects.create(company=self.company, name=f'نقش-{name}',
                                          permissions=list(perms))
        MemberAccess.objects.create(member=member, role=role)
        if warehouses is not None:
            row = WarehouseStaff.objects.create(user=user, company=self.company, is_active=True)
            row.warehouses.set(warehouses)
        return user

    def _get(self, user):
        self.client.force_login(user)
        return self.client.get(self.url)

    # ------------------------------------------------------- گیت‌های دسترسی
    def test_anonymous_redirected_to_login(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'].lower())

    def test_post_not_allowed(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_user_without_ledger_view_is_denied(self):
        user = self._user('wh_only', ['doc.view'], [self.wh])
        r = self._get(user)
        self.assertEqual(r.status_code, 403)

    # --------------------------------------------------------- حالت‌های لینک
    def test_superuser_sees_working_link(self):
        r = self._get(self.root)
        self.assertEqual(r.status_code, 200)
        self.assertIn(MARK, r.content.decode())
        self.assertContains(r, self.doc_url)
        self.assertContains(r, str(self.doc.number))

    def test_accountant_with_doc_view_and_warehouse_sees_link(self):
        user = self._user('both', [PERM_VIEW, 'doc.view'], [self.wh])
        r = self._get(user)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.doc_url)

    def test_no_doc_view_permission_means_no_link(self):
        user = self._user('acc_no_doc', [PERM_VIEW], [self.wh])
        r = self._get(user)
        self.assertEqual(r.status_code, 200)
        self.assertIn(MARK, r.content.decode())          # بلوک وجود دارد
        self.assertContains(r, str(self.doc.number))      # شماره به‌صورت متن
        self.assertNotContains(r, self.doc_url)           # ولی هیچ href نیست

    def test_no_warehouse_access_means_no_link(self):
        user = self._user('acc_no_wh', [PERM_VIEW, 'doc.view'], [])
        r = self._get(user)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, self.doc_url)

    def test_warehouse_access_to_other_warehouse_means_no_link(self):
        other_wh = Warehouse.objects.create(company=self.company, name='انبار دوم')
        user = self._user('acc_wrong_wh', [PERM_VIEW, 'doc.view'], [other_wh])
        r = self._get(user)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, self.doc_url)

    def test_manual_voucher_has_no_inventory_block(self):
        manual = self._voucher(self.company, self.fy)
        self.client.force_login(self.root)
        r = self.client.get(reverse('ledger:voucher_detail', kwargs={'pk': manual.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(MARK, r.content.decode())
        self.assertNotContains(r, self.doc_url)

    def test_doc_of_another_company_is_not_leaked(self):
        foreign = WarehouseDoc.objects.create(
            company=self.other_co, kind=WarehouseDoc.Kind.ISSUE, number=3,
            date=date(2026, 4, 2), warehouse=self.other_wh,
            status=WarehouseDoc.Status.APPROVED, voucher=self.voucher)
        r = self._get(self.root)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, reverse('inventory:doc-detail', kwargs={'pk': foreign.pk}))
        self.assertContains(r, self.doc_url)
