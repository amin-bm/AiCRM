# -*- coding: utf-8 -*-
"""تست‌های HTTP پنل انبارداری (رندر صفحات + جداسازی دسترسی هر انباردار).

هدف: ثابت شود صفحه‌های پنل برای کاربر دسترسی‌دار کار می‌کنند و انبارداری که
فقط به بعضی انبارها دسترسی دارد، دادهٔ انبار دیگر را نمی‌بیند (سمت سرور).
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from ledger.models import AccountRole, MemberAccess

from .access import warehouse_ids
from .models import Warehouse, WarehouseStaff
from .tests import InventoryTestMixin

ALL = '*'


class PanelPageTests(InventoryTestMixin, TestCase):
    """صفحه‌های پنل انبارداری باید برای عضوِ دارای مجوز ۲۰۰ بدهند."""

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='panel-keeper', password='Passw0rd!')
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(company=self.company, name='انباردار', permissions=[ALL])
        MemberAccess.objects.create(member=self.membership, role=role)
        WarehouseStaff.objects.create(user=self.user, company=self.company)
        self.client.force_login(self.user)

    def _grant_all_warehouses(self):
        row = WarehouseStaff.objects.filter(user=self.user, company=self.company).first()
        # ``add()`` نمونه‌ها را می‌گیرد نه QuerySet را.
        row.warehouses.add(*Warehouse.objects.filter(company=self.company))

    def test_pages_render(self):
        self._grant_all_warehouses()
        urls = [
            reverse('inventory:dashboard'),
            reverse('inventory:doc-list'),
            reverse('inventory:stock'),
            reverse('inventory:movements'),
            reverse('inventory:count-list'),
            reverse('inventory:count-start'),
            reverse('inventory:transfer'),
            reverse('inventory:report'),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200, url)
        for kind in ('receipt', 'issue'):
            url = reverse('inventory:doc-create', args=[kind])
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_dashboard_shows_only_allowed_warehouses(self):
        row = WarehouseStaff.objects.filter(user=self.user, company=self.company).first()
        row.warehouses.add(self.wh)
        hidden = Warehouse.objects.create(company=self.company, name='انبار محرمانه')
        self.assertEqual(list(warehouse_ids(self.user, self.company)), [self.wh.pk])
        response = self.client.get(reverse('inventory:dashboard'))
        self.assertContains(response, self.wh.name)
        self.assertNotContains(response, hidden.name)
        self.assertNotContains(response, self.wh2.name)

    def test_stock_page_hides_other_warehouses(self):
        row = WarehouseStaff.objects.filter(user=self.user, company=self.company).first()
        row.warehouses.add(self.wh)
        response = self.client.get(reverse('inventory:stock'))
        self.assertContains(response, self.wh.name)
        self.assertNotContains(response, self.wh2.name)


class PanelScopeEnforcementTests(InventoryTestMixin, TestCase):
    """انبارداری که به انباری دسترسی ندارد، سند/مانی آن انبار را نمی‌بیند."""

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(username='panel-scope', password='Passw0rd!')
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(company=self.company, name='انباردار',
                                         permissions=['doc.view', 'stock.view'])
        MemberAccess.objects.create(member=self.membership, role=role)
        self.row = WarehouseStaff.objects.create(user=self.user, company=self.company)
        self.row.warehouses.add(self.wh)
        self.client.force_login(self.user)

    def test_doc_of_other_warehouse_hidden(self):
        from .services import documents as docsvc

        # سند انبار دوم را کاربر ویژه می‌سازد؛ سرویس خودش دسترسی را چک می‌کند
        # و انباردارِ محدود باید در View هم ۴۰۴/۴۰۳ بگیرد.
        boss = get_user_model().objects.create_superuser(
            'panel-boss', 'panel-boss@example.com', 'Passw0rd!x')
        doc = docsvc.create_doc(
            self.company, boss, kind='receipt', warehouse=self.wh2,
            lines=[{'product': self.product, 'qty': '5', 'unit_cost': '1000'}],
        )
        self.assertEqual(self.client.get(
            reverse('inventory:doc-detail', args=[doc.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('inventory:doc-list')).status_code, 200)
        self.assertNotContains(
            self.client.get(reverse('inventory:doc-list')), doc.number)

    def test_stock_list_only_allowed_warehouse(self):
        response = self.client.get(reverse('inventory:stock'))
        self.assertContains(response, self.wh.name)
        self.assertNotContains(response, self.wh2.name)
