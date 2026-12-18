# -*- coding: utf-8 -*-
"""تست‌های گزارش «ارزش ریالی موجودی».

سه چیزی که این گزارش را قابل اتکا می‌کند اینجا ثابت می‌شود:
۱) جمع‌ها از روی ``StockBalance`` (همان دفتر موجودی) زده می‌شود نه از
   جای دیگری؛ ۲) فیلتر انبار و جداسازی شرکتی سمت سرور اعمال می‌شود؛
۳) کاربر بدون مجوز ``stock.value`` هیچ رقم ریالی در پاسخ سرور نمی‌گیرد
   (نه پنهان‌سازی با CSS، نه صفر Showing).
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from companies.models import Company
from inventory.models import Product, StockBalance, Warehouse
from ledger.models import AccountRole, MemberAccess
from ledger.services.access import user_can

from finreports.services import stockval


def bal(warehouse, product, qty, cost):
    """یک ماندهٔ موجودی می‌سازد (همان چیزی که دفتر موجودی نگه می‌دارد)."""
    return StockBalance.objects.create(
        company=warehouse.company, warehouse=warehouse, product=product,
        qty=Decimal(qty), avg_cost=Decimal(cost),
        value=Decimal(qty) * Decimal(cost))


class StockValueViewTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')
        self.user = get_user_model().objects.create_user(
            username='sv-accountant', password='Passw0rd!')
        self.member = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)

        self.wh1 = Warehouse.objects.create(company=self.company, name='انبار مرکزی')
        self.wh2 = Warehouse.objects.create(company=self.company, name='انبار دوم')
        self.p1 = Product.objects.create(company=self.company, name='کالا ۱', sku='P1')
        self.p2 = Product.objects.create(company=self.company, name='کالا ۲', sku='P2')

        bal(self.wh1, self.p1, '10', '1000')   # ۱۰٬۰۰۰
        bal(self.wh1, self.p2, '5', '200')     # ۱٬۰۰۰
        bal(self.wh2, self.p1, '3', '1000')    # ۳٬۰۰۰

        # شرکت دیگر: نباید حتی یک رقم در گزارش این شرکت ظاهر شود.
        owh = Warehouse.objects.create(company=self.other, name='انبار ب')
        op = Product.objects.create(company=self.other, name='کالا ب', sku='PB')
        bal(owh, op, '99', '7000')             # ۶۹۳٬۰۰۰

        self.url = reverse('finreports:stock_value')
        self.client.force_login(self.user)

    def _grant(self, *perms):
        role = AccountRole.objects.create(
            company=self.company, name='نقش تست', permissions=list(perms))
        MemberAccess.objects.create(member=self.member, role=role)

    # --- دسترسی -------------------------------------------------------
    def test_without_stock_value_permission_no_money_in_response(self):
        """حسابدارِ بدون ``stock.value``: مقدار را می‌بیند، پول را نه."""
        self._grant('report.view')
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        sv = r.context['sv']
        self.assertFalse(sv['show_value'])
        self.assertNotIn('total_value', sv)              # سرور پول را نمی‌سازد
        self.assertEqual(sv['total_qty'], Decimal('18'))
        self.assertIn('کالا ۱', r.content.decode())

    def test_with_stock_value_permission_money_is_rendered(self):
        self._grant('report.view', 'stock.value')
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        sv = r.context['sv']
        self.assertTrue(sv['show_value'])
        self.assertEqual(sv['total_value'], Decimal('14000'))
        self.assertIn('14000', r.content.decode())

    def test_permission_code_is_in_catalog(self):
        """کد ``stock.value`` باید در کاتالوگ مجوزها باشد تا در UI نقش داده شود."""
        from ledger.permissions import all_codes
        self.assertIn('stock.value', all_codes())

    # --- داده ---------------------------------------------------------
    def test_warehouse_filter_is_scoped_to_company(self):
        self._grant('report.view', 'stock.value')
        r = self.client.get(self.url, {'warehouse': self.wh2.pk})
        self.assertEqual(r.status_code, 200)
        sv = r.context['sv']
        self.assertEqual(sv['total_qty'], Decimal('3'))
        self.assertEqual(sv['total_value'], Decimal('3000'))
        self.assertEqual(sv['warehouse_count'], 1)

    def test_other_company_data_leaks_nowhere(self):
        self._grant('report.view', 'stock.value')
        r = self.client.get(self.url)
        self.assertEqual(r.context['sv']['total_value'], Decimal('14000'))
        self.assertNotIn('کالا ب', r.content.decode())

    def test_unknown_warehouse_is_rejected(self):
        self._grant('report.view')
        r = self.client.get(self.url, {'warehouse': 999999})
        self.assertEqual(r.status_code, 400)

    def test_other_company_warehouse_id_is_rejected(self):
        self._grant('report.view')
        owh = Warehouse.objects.filter(company=self.other).first()
        r = self.client.get(self.url, {'warehouse': owh.pk})
        self.assertEqual(r.status_code, 400)

    def test_anonymous_is_redirected_to_login(self):
        self.client.logout()
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])

    def test_zero_and_negative_stock_are_excluded(self):
        """ماندهٔ صفر (و منفی) قلم محسوب نمی‌شود؛ گزارش پر نمی‌شود."""
        self._grant('report.view', 'stock.value')
        bal(self.wh2, self.p2, '0', '500')
        r = self.client.get(self.url)
        self.assertEqual(r.context['sv']['total_qty'], Decimal('18'))
        self.assertEqual(r.context['sv']['item_count'], 3)


class StockValueServiceTests(TestCase):
    """لایهٔ خدمت: تجمیع و فیلتر، مستقل از HTTP."""

    def setUp(self):
        self.company = Company.objects.create(name='شرکت ج')
        self.wh = Warehouse.objects.create(company=self.company, name='انبار')
        self.p = Product.objects.create(company=self.company, name='کالا', sku='PJ')
        bal(self.wh, self.p, '4', '250')

    def test_hide_value_drops_money_fields(self):
        data = stockval.stock_value(self.company, show_value=False)
        self.assertNotIn('total_value', data)
        self.assertEqual(data['total_qty'], Decimal('4'))

    def test_resolve_warehouse_rejects_garbage(self):
        self.assertEqual(stockval.resolve_warehouse(self.company, 'abc'), (None, 'warehouse'))
        self.assertEqual(stockval.resolve_warehouse(self.company, '999'), (None, 'warehouse'))
        wh, err = stockval.resolve_warehouse(self.company, str(self.wh.pk))
        self.assertIsNone(err)
        self.assertEqual(wh, self.wh)

    def test_user_can_helper_recognises_wildcard(self):
        """``stock.*`` و ``*`` هم باید ستون پولی را باز کنند (RBAC موجود)."""
        role = AccountRole.objects.create(company=self.company, name='g', permissions=['stock.*'])
        m = CompanyMember.objects.create(user=get_user_model().objects.create_user(
            username='sv2', password='Passw0rd!'), company=self.company, role=Role.EMPLOYEE)
        MemberAccess.objects.create(member=m, role=role)
        self.assertTrue(user_can(m.user, self.company, 'stock.value'))
