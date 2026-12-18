# -*- coding: utf-8 -*-
"""تست‌های HTTP ویوهای خرید و فروش (اپ ``trading``).

هدف: ثابت شود لایهٔ ویو
۱) مجوز هر اکشن را **سمت سرور** چک می‌کند (مخفی‌بودن دکمه در HTML مجوز نیست)،
۲) دادهٔ شرکت دیگر را نمی‌نمایاند،
۳) انباردار فقط انبارهای خودش را می‌بیند و فقط روی آن‌ها ثبت می‌کند،
۴) ثبت/پرداخت/دریافت/ابطال از راه فرم همان اثر سرویس را دارد
   (سند مالی + سند انبار + موجودی)، و
۵) ورودی خراب/غیرمجاز به‌جای ثبت، برگردانده می‌شود.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember
from inventory.models import Warehouse
from inventory.services.stock import get_balance
from ledger.models import AccountRole, MemberAccess

from . import services_purchases as sp
from . import services_sales as ss
from .models import Invoice, PurchaseInvoice
from .tests_purchases import PurchaseTestMixin
from .tests_sales import SaleTestMixin

ALL = '*'
D = Decimal
D1 = date(2026, 4, 1)  # داخل سال مالی ۱۴۰۴


class ViewTestMixin:
    """کمک‌های مشترک: نقش‌دهی RBAC و لاگین با کاربر تست."""

    _role_seq = 0

    def grant(self, user, perms, name=None):
        """یک نقش با مجوزهای داده‌شده می‌سازد و به کاربر می‌دهد."""
        ViewTestMixin._role_seq += 1
        role = AccountRole.objects.create(
            company=self.company,
            name=name or f'نقش تست {ViewTestMixin._role_seq}',
            permissions=list(perms))
        member = CompanyMember.objects.get(user=user, company=self.company)
        access, _ = MemberAccess.objects.update_or_create(
            member=member, defaults={'role': role})
        access.role = role
        access.save()
        return role

    def login(self, user):
        self.client.force_login(user)

    def another_member(self, username='noaccess'):
        """عضوی که هیچ ``MemberAccess`` ندارد → هیچ مجوزی در شرکت."""
        user = get_user_model().objects.create_user(username=username, password='x12345!')
        CompanyMember.objects.create(user=user, company=self.company, status='active')
        return user


class PurchaseViewTests(PurchaseTestMixin, ViewTestMixin, TestCase):
    """ویوهای خرید برای کاربر دارای مجوز کامل."""

    def setUp(self):
        super().setUp()
        self.grant(self.user, [ALL])
        self.login(self.user)

    # --- ورودی فرم --------------------------------------------------------- #
    def form_data(self, **over):
        data = {
            'supplier': self.supplier.pk,
            'warehouse': self.wh.pk,
            'date': D1.isoformat(),
            'vat_rate': '0',
            'description': 'خرید از فرم',
            'note': 'یادداشت تست',
            'line_product': [str(self.p1.pk), str(self.p2.pk)],
            'line_qty': ['3', '2'],
            'line_price': ['1200', '900'],
            'line_discount': ['0', '100'],
            'line_description': ['', ''],
        }
        data.update(over)
        return data

    def second_warehouse(self):
        return Warehouse.objects.create(company=self.company, name='انبار دوم')

    # --- خواندن ------------------------------------------------------------- #
    def test_list_and_detail_render(self):
        inv = self.register()
        r = self.client.get(reverse('trading:purchase_list'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, str(inv.number))
        self.assertContains(r, self.supplier.name)

        r = self.client.get(reverse('trading:purchase_detail', args=[inv.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.supplier.name)
        # سند مالی و رسید انبار باید لینک شوند (کاربر مجوز voucher.view دارد)
        self.assertContains(r, str(inv.voucher.number))
        self.assertContains(
            r, reverse('ledger:voucher_detail', args=[inv.voucher_id]))
        self.assertIsNotNone(inv.receipt)
        self.assertContains(
            r, reverse('inventory:doc-detail', args=[inv.receipt_id]))

    def test_list_filters_status_supplier_and_search(self):
        keep = self.register()
        gone = self.register(supplier=self.supplier)
        sp.cancel_purchase(gone, self.user, note='لغو تست')
        url = reverse('trading:purchase_list')
        r = self.client.get(url, {'status': PurchaseInvoice.Status.CANCELLED})
        self.assertContains(r, str(gone.number))
        # شمارهٔ فاکتور یک عدد کوچک است و در هر صفحه‌ای تکرار می‌شود؛
        # پس «در فهرست نیست» را با آدرس ردیف سنجیده می‌شود، نه با رشتهٔ شماره.
        self.assertNotContains(
            r, reverse('trading:purchase_detail', args=[keep.pk]))
        r = self.client.get(url, {'supplier': self.supplier.pk})
        self.assertEqual(r.context['total'], 2)
        r = self.client.get(url, {'q': 'فروشنده اول'})
        self.assertEqual(r.context['total'], 2)
        r = self.client.get(url, {'q': 'چنین‌چیز exists ندارد'})
        self.assertEqual(r.context['total'], 0)
        r = self.client.get(url, {'from': '2026-04-02', 'to': '2026-04-30'})
        self.assertEqual(r.context['total'], 0)

    def test_detail_of_other_company_is_404(self):
        other = PurchaseInvoice.objects.create(
            company=self.other, date=D1, supplier=self.other_supplier,
            status=PurchaseInvoice.Status.REGISTERED)
        self.assertEqual(other.company_id, self.other.pk)
        r = self.client.get(reverse('trading:purchase_detail', args=[other.pk]))
        self.assertEqual(r.status_code, 404)
        r = self.client.get(reverse('trading:purchase_list'))
        self.assertNotContains(r, other.number)

    def test_form_lists_only_allowed_warehouses(self):
        hidden = self.second_warehouse()
        r = self.client.get(reverse('trading:purchase_create'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.wh.name)
        self.assertNotContains(r, hidden.name)
        self.assertContains(r, self.supplier.name)

    # --- نوشتن ------------------------------------------------------------- #
    def test_create_posts_invoice_voucher_and_receipt(self):
        r = self.client.post(reverse('trading:purchase_create'), self.form_data())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(PurchaseInvoice.objects.filter(company=self.company).count(), 1)
        inv = PurchaseInvoice.objects.get(company=self.company)
        self.assertEqual(inv.status, PurchaseInvoice.Status.REGISTERED)
        self.assertEqual(inv.total, D('5300'))  # 3*1200 + 2*900 - 100
        self.assertEqual(inv.balance, D('5300'))
        self.assertIsNotNone(inv.voucher)
        self.assertIsNotNone(inv.receipt)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('3'))
        self.assertEqual(get_balance(self.company, self.wh, self.p2).qty, D('2'))
        self.assertRedirects(r, reverse('trading:purchase_detail', args=[inv.pk]))

    def test_create_with_bad_input_creates_nothing(self):
        cases = {
            'بدون ردیف': {'line_product': [], 'line_qty': [], 'line_price': []},
            'مقدار صفر': {'line_qty': ['0']},
            'قیمت منفی': {'line_price': ['-5']},
            'فروشنده نامعتبر': {'supplier': ''},
            'کالای شرکت دیگر': {'line_product': [str(self.other_product.pk)]},
        }
        for label, over in cases.items():
            with self.subTest(case=label):
                r = self.client.post(reverse('trading:purchase_create'),
                                     self.form_data(**over))
                self.assertEqual(r.status_code, 302, label)
                self.assertEqual(r.url, reverse('trading:purchase_create'), label)
                self.assertEqual(
                    PurchaseInvoice.objects.filter(company=self.company).count(), 0, label)
                self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('0'))

    def test_pay_updates_paid_amount_status_and_balance(self):
        inv = self.register(lines=self.lines((self.p1, 2, D('1000'))))
        self.assertEqual(inv.total, D('2000'))
        url = reverse('trading:purchase_pay', args=[inv.pk])
        r = self.client.post(url, {'amount': '500', 'method': 'cash'})
        self.assertEqual(r.status_code, 302)
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('500'))
        self.assertEqual(inv.balance, D('1500'))
        self.assertEqual(inv.status, PurchaseInvoice.Status.PARTIAL)
        r = self.client.post(url, {'amount': '1500', 'method': 'bank'})
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('2000'))
        self.assertEqual(inv.balance, D('0'))
        self.assertEqual(inv.status, PurchaseInvoice.Status.PAID)

    def test_pay_more_than_balance_is_rejected(self):
        inv = self.register(lines=self.lines((self.p1, 2, D('1000'))))
        r = self.client.post(reverse('trading:purchase_pay', args=[inv.pk]),
                             {'amount': '9999'})
        self.assertEqual(r.status_code, 302)
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('0'))
        self.assertEqual(inv.status, PurchaseInvoice.Status.REGISTERED)

    def test_cancel_restores_stock_and_status(self):
        inv = self.register(lines=self.lines((self.p1, 2, D('1000'))))
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('2'))
        r = self.client.post(reverse('trading:purchase_cancel', args=[inv.pk]),
                            {'note': 'لغو از فرم'})
        self.assertEqual(r.status_code, 302)
        inv.refresh_from_db()
        self.assertEqual(inv.status, PurchaseInvoice.Status.CANCELLED)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('0'))
        self.assertEqual(PurchaseInvoice.objects.filter(company=self.company).count(), 1)


class PurchaseViewDeniedTests(PurchaseTestMixin, ViewTestMixin, TestCase):
    """کمتر از مجوز لازم → 403، و بدون نقش → هیچ دیدی."""

    def setUp(self):
        super().setUp()
        self.inv = self.register()
        self.grant(self.user, ['purchase.view'])
        self.login(self.user)

    def test_view_ok_write_denied(self):
        self.assertEqual(
            self.client.get(reverse('trading:purchase_list')).status_code, 200)
        self.assertEqual(
            self.client.get(reverse('trading:purchase_detail',
                                    args=[self.inv.pk])).status_code, 200)
        self.assertEqual(
            self.client.get(reverse('trading:purchase_create')).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('trading:purchase_create'),
                             {'supplier': self.supplier.pk}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('trading:purchase_pay', args=[self.inv.pk]),
                             {'amount': '10'}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('trading:purchase_cancel', args=[self.inv.pk]),
                             {}).status_code, 403)
        # هیچ اثری روی داده نمانده باشد
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.paid_amount, D('0'))
        self.assertEqual(self.inv.status, PurchaseInvoice.Status.REGISTERED)
        self.assertEqual(
            PurchaseInvoice.objects.filter(company=self.company).count(), 1)

    def test_member_without_role_gets_403(self):
        self.login(self.another_member())
        self.assertEqual(
            self.client.get(reverse('trading:purchase_list')).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('trading:purchase_detail',
                                    args=[self.inv.pk])).status_code, 403)

    def test_anonymous_is_redirected_to_login(self):
        self.client.logout()
        r = self.client.get(reverse('trading:purchase_list'))
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r.url)

    def test_warehouse_outside_scope_is_rejected(self):
        self.login(self.user)
        self.grant(self.user, [ALL], name='نقش همه‌مجوز')
        hidden = self.second_warehouse()
        r = self.client.post(reverse('trading:purchase_create'),
                            {'supplier': self.supplier.pk, 'warehouse': hidden.pk,
                             'line_product': [str(self.p1.pk)],
                             'line_qty': ['1'], 'line_price': ['10']})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(
            PurchaseInvoice.objects.filter(company=self.company).count(), 1)

    def second_warehouse(self):
        return Warehouse.objects.create(company=self.company, name='انبار دوم')


class SalesViewTests(SaleTestMixin, ViewTestMixin, TestCase):
    """ویوهای فروش برای کاربر دارای مجوز کامل."""

    def setUp(self):
        super().setUp()
        self.grant(self.user, [ALL])
        self.login(self.user)

    def form_data(self, **over):
        data = {
            'customer': self.customer.pk,
            'warehouse': self.wh.pk,
            'date': D1.isoformat(),
            'vat_rate': '0',
            'description': 'فروش از فرم',
            'note': '',
            'line_product': [str(self.p1.pk)],
            'line_qty': ['2'],
            'line_price': ['1500'],
            'line_discount': ['0'],
            'line_description': [''],
        }
        data.update(over)
        return data

    def test_list_and_detail_render(self):
        inv = self.sell()
        r = self.client.get(reverse('trading:sales_list'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, str(inv.number))
        self.assertContains(r, self.customer.name)
        r = self.client.get(reverse('trading:sales_detail', args=[inv.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, str(inv.total))
        self.assertContains(r, self.customer.name)
        self.assertContains(
            r, reverse('ledger:voucher_detail', args=[inv.voucher_id]))
        self.assertIsNotNone(inv.delivery)
        self.assertContains(
            r, reverse('inventory:doc-detail', args=[inv.delivery_id]))

    def test_list_filters_status_and_search(self):
        keep = self.sell(lines=self.lines((self.p2, 1, D('2500'))))
        gone = self.sell(lines=self.lines((self.p2, 1, D('2500'))))
        ss.cancel_sale(gone, self.user, note='لغو تست')
        url = reverse('trading:sales_list')
        r = self.client.get(url, {'status': Invoice.Status.CANCELLED})
        self.assertContains(r, str(gone.number))
        self.assertNotContains(
            r, reverse('trading:sales_detail', args=[keep.pk]))
        r = self.client.get(url, {'customer': self.customer.pk})
        self.assertEqual(r.context['total'], 2)

    def test_detail_of_other_company_is_404(self):
        other = Invoice.objects.create(
            company=self.other, date=D1, customer=self.other_customer,
            fiscal_year=self.fy, status=Invoice.Status.ISSUED)
        r = self.client.get(reverse('trading:sales_detail', args=[other.pk]))
        self.assertEqual(r.status_code, 404)

    def test_form_lists_only_allowed_warehouses(self):
        hidden = Warehouse.objects.create(company=self.company, name='انبار دوم')
        r = self.client.get(reverse('trading:sales_create'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.wh.name)
        self.assertNotContains(r, hidden.name)

    def test_create_posts_invoice_delivery_and_costs_stock(self):
        r = self.client.post(reverse('trading:sales_create'), self.form_data())
        self.assertEqual(r.status_code, 302)
        # خرید اولیه سند ``PurchaseInvoice`` است، نه ``Invoice`` → پایهٔ فروش صفر است.
        self.assertEqual(Invoice.objects.filter(company=self.company).count(), 1)
        inv = Invoice.objects.filter(company=self.company).order_by('-pk').first()
        self.assertEqual(inv.status, Invoice.Status.ISSUED)
        self.assertEqual(inv.total, D('3000'))
        self.assertEqual(inv.balance, D('3000'))
        self.assertEqual(inv.cost_total, D('2000'))  # ۲ × بهای ۱۰۰۰
        self.assertIsNotNone(inv.voucher)
        self.assertIsNotNone(inv.delivery)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('3'))
        self.assertRedirects(r, reverse('trading:sales_detail', args=[inv.pk]))

    def test_create_with_insufficient_stock_creates_nothing(self):
        r = self.client.post(reverse('trading:sales_create'),
                            self.form_data(**{'line_qty': ['999']}))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, reverse('trading:sales_create'))
        self.assertEqual(
            Invoice.objects.filter(company=self.company).count(), 0)  # هیچ فاکتوری ثبت نشد
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('5'))

    def test_receive_updates_paid_amount_status(self):
        inv = self.sell()
        url = reverse('trading:sales_receive', args=[inv.pk])
        self.assertEqual(
            self.client.post(url, {'amount': '1000'}).status_code, 302)
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('1000'))
        self.assertEqual(inv.balance, inv.total - D('1000'))
        self.assertEqual(inv.status, Invoice.Status.PARTIAL)
        self.client.post(url, {'amount': str(inv.total - D('1000'))})
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, inv.total)
        self.assertEqual(inv.balance, D('0'))
        self.assertEqual(inv.status, Invoice.Status.PAID)

    def test_receive_more_than_balance_is_rejected(self):
        inv = self.sell()
        self.client.post(reverse('trading:sales_receive', args=[inv.pk]),
                         {'amount': '99999'})
        inv.refresh_from_db()
        self.assertEqual(inv.paid_amount, D('0'))
        self.assertEqual(inv.status, Invoice.Status.ISSUED)

    def test_cancel_restores_stock(self):
        inv = self.sell()
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('3'))
        r = self.client.post(reverse('trading:sales_cancel', args=[inv.pk]),
                             {'note': 'لغو از فرم'})
        self.assertEqual(r.status_code, 302)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.CANCELLED)
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, D('5'))

    def test_warehouse_outside_scope_is_rejected(self):
        hidden = Warehouse.objects.create(company=self.company, name='انبار دوم')
        r = self.client.post(reverse('trading:sales_create'),
                            self.form_data(**{'warehouse': hidden.pk}))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(
            Invoice.objects.filter(company=self.company).count(), 0)


class SalesViewDeniedTests(SaleTestMixin, ViewTestMixin, TestCase):
    """فقط ``sales.view`` → دیدن بله، نوشتن نه."""

    def setUp(self):
        super().setUp()
        self.inv = self.sell()
        self.grant(self.user, ['sales.view'])
        self.login(self.user)

    def test_view_ok_write_denied(self):
        self.assertEqual(
            self.client.get(reverse('trading:sales_list')).status_code, 200)
        self.assertEqual(
            self.client.get(reverse('trading:sales_detail',
                                    args=[self.inv.pk])).status_code, 200)
        self.assertEqual(
            self.client.get(reverse('trading:sales_create')).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('trading:sales_receive', args=[self.inv.pk]),
                             {'amount': '10'}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('trading:sales_cancel', args=[self.inv.pk]),
                             {}).status_code, 403)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.paid_amount, D('0'))
        self.assertEqual(self.inv.status, Invoice.Status.ISSUED)

    def test_cancel_denied_does_not_touch_stock(self):
        before = get_balance(self.company, self.wh, self.p1).qty
        self.client.post(reverse('trading:sales_cancel', args=[self.inv.pk]))
        self.assertEqual(get_balance(self.company, self.wh, self.p1).qty, before)

    def test_member_without_role_gets_403(self):
        self.login(self.another_member(username='nosales'))
        self.assertEqual(
            self.client.get(reverse('trading:sales_list')).status_code, 403)
