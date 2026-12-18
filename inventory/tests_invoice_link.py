# -*- coding: utf-8 -*-
"""تست‌های پل نمایشی انبار ↔ خرید/فاروش (کارت «فاکتور مرجع» در سند انبار).

هدف، دو چیز است:
- کاربری که مجوز ماژول تجاریِ مربوط را دارد، از سند انبار به سند خرید/فروش
  لینک می‌شود و **همان لینک واقعاً باز می‌شود** (لینک تله نیست)؛
- انبارداری که فقط ``doc.view`` دارد هیچ لینکی به پنل خرید/فاروش نمی‌بیند
  (نه فاش‌شدن وجود سند تجاری، نه ۴۰۳ خوردن روی لینک).
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from ledger.models import AccountRole, MemberAccess

from .models import Warehouse, WarehouseStaff
from .services import documents as docsvc
from .views import source_invoice_of
from trading.tests_sales import SaleTestMixin

import trading.services_purchases as sp

D = Decimal
D1 = date(2026, 4, 1)  # داخل سال مالی تست (۱۴۰۴: ۲۰۲۶-۰۳-۲۱ تا ۲۰۲۷-۰۳-۲۰)
PERSIAN_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def fa(value):
    """همان خروجی فیلتر ``{% fa %}`` (رقم‌های فارسی)."""
    return str(value).translate(PERSIAN_DIGITS)


class InvoiceLinkTestMixin(SaleTestMixin):
    """زیرساخت trading + کاربری با مجوزهای دلخواه (و دسترسی همهٔ انبارها)."""

    def make_user(self, username, permissions):
        user = get_user_model().objects.create_user(username=username, password='Passw0rd!')
        membership = CompanyMember.objects.create(
            user=user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(
            company=self.company, name=f'نقش {username}', permissions=permissions)
        MemberAccess.objects.create(member=membership, role=role)
        row = WarehouseStaff.objects.create(user=user, company=self.company, is_active=True)
        row.warehouses.set(list(Warehouse.objects.filter(company=self.company)))
        return user


class PurchaseSourceLinkTests(InvoiceLinkTestMixin, TestCase):
    """رسید انبارِ ساخته‌شده از فاکتور خرید."""

    def _purchase(self):
        inv = sp.register_purchase(self.company, self.user, supplier=self.supplier,
                                   date=D1, warehouse=self.wh,
                                   lines=self.lines((self.p1, 3, D('1200'))))
        self.assertIsNotNone(inv.receipt, 'خریدِ انباردار باید رسید بسازد.')
        return inv, inv.receipt

    def test_with_permission_shows_link_and_target_opens(self):
        inv, doc = self._purchase()
        user = self.make_user('inv-keeper', ['doc.view', 'purchase.view'])
        self.client.force_login(user)
        url = reverse('trading:purchase_detail', args=[inv.pk])

        response = self.client.get(reverse('inventory:doc-detail', args=[doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'فاکتور مرجع')
        self.assertContains(response, f'href="{url}"')
        self.assertContains(response, f'خرید#{fa(inv.number)}')
        # لینک تله نیست: همان کاربر صفحهٔ مقصد را هم می‌بیند.
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_without_permission_shows_no_link(self):
        inv, doc = self._purchase()
        user = self.make_user('inv-plain', ['doc.view'])
        self.client.force_login(user)
        url = reverse('trading:purchase_detail', args=[inv.pk])

        response = self.client.get(reverse('inventory:doc-detail', args=[doc.pk]))
        content = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(url, content)
        self.assertNotIn('فاکتور مرجع', content)
        # صفحهٔ سند برای همین کاربر باید ۴۰۳ بدهد؛ پس «نبودن لینک» معنا دارد.
        self.assertNotIn('purchases/%s/' % inv.pk, content)


class SalesSourceLinkTests(InvoiceLinkTestMixin, TestCase):
    """حوالهٔ خروجِ ساخته‌شده از فاکتور فروش."""

    def test_with_permission_shows_link_and_target_opens(self):
        inv = self.sell()
        self.assertIsNotNone(inv.delivery, 'فروشِ انباردار باید حواله بسازد.')
        user = self.make_user('sal-keeper', ['doc.view', 'sales.view'])
        self.client.force_login(user)
        url = reverse('trading:sales_detail', args=[inv.pk])

        response = self.client.get(reverse('inventory:doc-detail', args=[inv.delivery.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'فاکتور مرجع')
        self.assertContains(response, f'href="{url}"')
        self.assertContains(response, f'فاروش#{fa(inv.number)}')
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_without_permission_shows_no_link(self):
        inv = self.sell()
        user = self.make_user('sal-plain', ['doc.view'])
        self.client.force_login(user)
        url = reverse('trading:sales_detail', args=[inv.pk])

        response = self.client.get(reverse('inventory:doc-detail', args=[inv.delivery.pk]))
        content = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(url, content)
        self.assertNotIn('فاکتور مرجع', content)


class NoSourceDocTests(InvoiceLinkTestMixin, TestCase):
    """سندی که مبدأ تجاری ندارد (سند دستی انبار)."""

    def test_plain_doc_has_no_source_card(self):
        doc = docsvc.create_doc(
            self.company, self.user, kind='issue', warehouse=self.wh, date=D1,
            lines=[{'product': self.p1, 'qty': '2', 'unit_cost': '1000'}],
        )
        self.assertEqual(source_invoice_of(doc), (None, None))

        user = self.make_user('plain-doc', ['doc.view', 'purchase.view', 'sales.view'])
        self.client.force_login(user)
        response = self.client.get(reverse('inventory:doc-detail', args=[doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('فاکتور مرجع', response.content.decode())


class SourceInvoiceOfTests(InvoiceLinkTestMixin, TestCase):
    """خودِ هلپر: تشخیص نوع مبدأ از رابطهٔ معکوس مدل."""

    def test_receipt_maps_to_purchase(self):
        inv = sp.register_purchase(self.company, self.user, supplier=self.supplier,
                                   date=D1, warehouse=self.wh,
                                   lines=self.lines((self.p1, 2, D('900'))))
        self.assertEqual(source_invoice_of(inv.receipt), (inv, 'purchase'))

    def test_delivery_maps_to_sales(self):
        inv = self.sell()
        self.assertEqual(source_invoice_of(inv.delivery), (inv, 'sales'))
