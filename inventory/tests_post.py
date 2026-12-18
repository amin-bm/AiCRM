# -*- coding: utf-8 -*-
"""تست‌های POST پنل انبارداری: هر مسیرِ تغییردهندهٔ داده باید بعد از انجام کار،
redirect سالم بدهد و صفحهٔ مقصد واقعاً رندر شود.

چرا این تست‌ها مهم‌اند؟ باگ «نامِ خط‌تیره به‌جای زیرخط» در ``redirect()`` فقط با
POST دیده می‌شود (GET هیچ‌وقت به redirect نمی‌رسد) و در عمل به ``NoReverseMatch``
منتهی می‌شد؛ یعنی اولین ذخیرهٔ واقعی سند کرش می‌کرد.``follow=True`` این کلاسِ باگ
را قفل می‌کند: اگر هر نامی اشتباه باشد، تست با ``NoReverseMatch`` قرمز می‌شود.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from ledger.models import AccountRole, MemberAccess

from .models import (StockBalance, StockCount, StockMovement, Warehouse,
                     WarehouseDoc, WarehouseStaff)
from .services import documents as docsvc
from .tests import InventoryTestMixin

ALL = '*'
D = Decimal


class PanelPostFlowTests(InventoryTestMixin, TestCase):
    """مسیرهای POST: create → approve/cancel/transfer و زنجیرهٔ شمارش."""

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='wh-post', password='Passw0rd!')
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(company=self.company, name='مسئول انبار',
                                         permissions=[ALL])
        MemberAccess.objects.create(member=self.membership, role=role)
        row = WarehouseStaff.objects.create(user=self.user, company=self.company, is_main=True)
        row.warehouses.add(*Warehouse.objects.filter(company=self.company))
        self.client.force_login(self.user)

    # ---- ابزارها -------------------------------------------------

    def _line(self, product=None, qty='5', cost='1000'):
        return {'product': product or self.product, 'qty': qty, 'unit_cost': cost}

    def _post(self, url, data=None, **kw):
        return self.client.post(url, data or {}, follow=True, **kw)

    def test_create_receipt_redirects_to_detail(self):
        """ذخیرهٔ رسید → redirect به ``doc-detail`` (نه NoReverseMatch)."""
        url = reverse('inventory:doc-create', args=['receipt'])
        response = self._post(url, {
            'warehouse': self.wh.pk,
            'product': [str(self.product.pk)],
            'qty': ['7'],
            'unit_cost': ['2500'],
            'ref': 'INV-9',
            'note': 'تست POST',
        })
        self.assertEqual(response.status_code, 200)
        doc = WarehouseDoc.objects.filter(company=self.company, kind='receipt').first()
        self.assertIsNotNone(doc, 'سند باید ساخته شود')
        self.assertEqual(doc.warehouse_id, self.wh.pk)
        self.assertEqual(doc.status, WarehouseDoc.Status.DRAFT)
        self.assertFalse(doc.number, 'شمارهٔ سند فقط هنگام تأیید داده می‌شود')
        self.assertEqual(self._last_url(response),
                         reverse('inventory:doc-detail', args=[doc.pk]))
        # پیش‌نویس موجودی را دست نمی‌زند.
        self.assertFalse(StockMovement.objects.filter(warehouse=self.wh).exists())
        self.assertEqual(self._qty(self.wh), D('0'))

    def test_create_receipt_without_lines_stays_on_form(self):
        url = reverse('inventory:doc-create', args=['receipt'])
        response = self._post(url, {'warehouse': self.wh.pk})
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'inventory/doc_form.html')
        self.assertFalse(WarehouseDoc.objects.filter(company=self.company).exists())

    def test_approve_receipt_applies_stock_and_redirects(self):
        doc = docsvc.create_doc(self.company, self.user, kind='receipt',
                                warehouse=self.wh, lines=[self._line(qty='4', cost='1000')])
        response = self._post(reverse('inventory:doc-approve', args=[doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._last_url(response),
                         reverse('inventory:doc-detail', args=[doc.pk]))
        doc.refresh_from_db()
        self.assertNotEqual(doc.status, WarehouseDoc.Status.DRAFT)
        self.assertTrue(doc.number, 'شمارهٔ سند باید هنگام تأیید صادر شود')
        self.assertEqual(self._qty(self.wh), D('4'))
        self.assertEqual(self.balance().value, D('4000.00'))
        self.assertContains(response, doc.number)

    def test_cancel_doc_reverses_stock(self):
        doc = docsvc.create_doc(self.company, self.user, kind='receipt',
                                warehouse=self.wh, lines=[self._line(qty='6', cost='500')])
        docsvc.approve_doc(doc, self.user)
        response = self._post(reverse('inventory:doc-cancel', args=[doc.pk]),
                              {'note': 'لغو در تست'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._last_url(response),
                         reverse('inventory:doc-detail', args=[doc.pk]))
        doc.refresh_from_db()
        self.assertNotEqual(doc.status, WarehouseDoc.Status.DRAFT)
        self.assertEqual(self._qty(self.wh), D('0'), 'ابطال باید اثر موجودی را برگرداند')

    def test_transfer_redirects_to_stock(self):
        doc = docsvc.create_doc(self.company, self.user, kind='receipt',
                                warehouse=self.wh, lines=[self._line(qty='10', cost='800')])
        docsvc.approve_doc(doc, self.user)
        response = self._post(reverse('inventory:transfer'), {
            'from_warehouse': self.wh.pk,
            'to_warehouse': self.wh2.pk,
            'product': str(self.product.pk),
            'qty': '3',
            'note': 'انتقال تستی',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._last_url(response), reverse('inventory:stock'))
        self.assertEqual(self._qty(self.wh), D('7'))
        self.assertEqual(self._qty(self.wh2), D('3'))

    def test_transfer_to_same_warehouse_rejected(self):
        response = self._post(reverse('inventory:transfer'), {
            'from_warehouse': self.wh.pk,
            'to_warehouse': self.wh.pk,
            'product': str(self.product.pk),
            'qty': '2',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'inventory/transfer_form.html')
        self.assertFalse(StockMovement.objects.filter(warehouse=self.wh2).exists())

    def test_count_flow_end_to_end(self):
        """شروع → افزودن قلم → ثبت عدد → اعمال: هر چهار POST باید redirect سالم بدهند."""
        doc = docsvc.create_doc(self.company, self.user, kind='receipt',
                                warehouse=self.wh, lines=[self._line(qty='10', cost='1000')])
        docsvc.approve_doc(doc, self.user)

        start = self._post(reverse('inventory:count-start'), {'warehouse': self.wh.pk})
        self.assertEqual(start.status_code, 200)
        count = StockCount.objects.filter(company=self.company, warehouse=self.wh).first()
        self.assertIsNotNone(count)
        self.assertEqual(self._last_url(start), reverse('inventory:count-detail', args=[count.pk]))

        detail = reverse('inventory:count-detail', args=[count.pk])
        added = self._post(reverse('inventory:count-add-line', args=[count.pk]),
                           {'product': str(self.product.pk)})
        self.assertEqual(added.status_code, 200)
        self.assertEqual(self._last_url(added), detail)

        line = count.lines.first()
        self.assertIsNotNone(line, 'قلم باید به شمارش اضافه شود')
        recorded = self._post(reverse('inventory:count-record', args=[line.pk]),
                              {'counted_qty': '8'})
        self.assertEqual(recorded.status_code, 200)
        self.assertEqual(self._last_url(recorded), detail)
        line.refresh_from_db()
        self.assertEqual(line.counted_qty, D('8'))

        applied = self._post(reverse('inventory:count-apply', args=[count.pk]))
        self.assertEqual(applied.status_code, 200)
        self.assertEqual(self._last_url(applied), detail)
        count.refresh_from_db()
        self.assertNotEqual(count.status, StockCount.Status.DRAFT, 'شمارش باید بسته شود')
        self.assertEqual(self._qty(self.wh), D('8'), 'کسری شمارش باید در انبار ثبت شود')

    def test_cancel_count_after_apply_is_rejected(self):
        doc = docsvc.create_doc(self.company, self.user, kind='receipt',
                                warehouse=self.wh, lines=[self._line(qty='5', cost='100')])
        docsvc.approve_doc(doc, self.user)
        count = docsvc.start_count(self.company, self.user, warehouse=self.wh)
        # ``start_count`` سطرها را از موجودی انبار خودش می‌سازد.
        line = count.lines.get(product=self.product)
        docsvc.record_count(line, self.user, D('5'))
        docsvc.apply_count(count, self.user)
        response = self._post(reverse('inventory:count-cancel', args=[count.pk]))
        self.assertEqual(response.status_code, 200)
        count.refresh_from_db()
        self.assertNotEqual(count.status, StockCount.Status.DRAFT,
                            'شمارشِ اعمال‌شده نباید با یک POST دوباره باز شود')

    def test_get_on_post_only_route_is_405(self):
        for name in ('inventory:doc-approve', 'inventory:doc-cancel',
                     'inventory:count-cancel'):
            url = reverse(name, args=[1])
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405, url)

    # ---- ابزارهای کمکی -------------------------------------------

    def _qty(self, warehouse, product=None):
        row = StockBalance.objects.filter(warehouse=warehouse,
                                         product=product or self.product).first()
        return row.qty if row else D('0')

    def _last_url(self, response):
        """آدرس نهایی بعد از تعقیب redirectها."""
        self.assertTrue(response.redirect_chain, 'پاسخ باید redirect داده باشد')
        return response.redirect_chain[-1][0]


class PanelPostPermissionTests(InventoryTestMixin, TestCase):
    """POST بدون مجوز باید ۴۰۳ بدهد و انبارِ نامجاز را رد کند."""

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(username='wh-limited',
                                                         password='Passw0rd!')
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(company=self.company, name='انباردار',
                                         permissions=['doc.view', 'doc.create'])
        MemberAccess.objects.create(member=self.membership, role=role)
        row = WarehouseStaff.objects.create(user=self.user, company=self.company)
        row.warehouses.add(self.wh)          # فقط انبار اصلی
        self.client.force_login(self.user)

    def test_doc_create_for_forbidden_warehouse_rejected(self):
        response = self._post(reverse('inventory:doc-create', args=['receipt']), {
            'warehouse': self.wh2.pk,
            'product': [str(self.product.pk)],
            'qty': ['5'],
        })
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'inventory/doc_form.html')
        self.assertFalse(WarehouseDoc.objects.filter(company=self.company).exists())
        self.assertFalse(StockMovement.objects.filter(warehouse=self.wh2).exists())

    def test_approve_without_permission_is_403(self):
        doc = docsvc.create_doc(self.company, self.user, kind='receipt',
                                warehouse=self.wh, lines=[self._line()])
        self.assertEqual(self.client.post(
            reverse('inventory:doc-approve', args=[doc.pk])).status_code, 403)
        doc.refresh_from_db()
        self.assertEqual(doc.status, WarehouseDoc.Status.DRAFT)
        self.assertEqual(self._qty(self.wh), D('0'))

    def test_transfer_without_permission_is_403(self):
        self.assertEqual(self.client.post(
            reverse('inventory:transfer'), {'qty': '1'}).status_code, 403)

    def test_count_apply_without_permission_is_403(self):
        doc = docsvc.create_doc(self.company, self.user, kind='receipt',
                                warehouse=self.wh, lines=[self._line()])
        docsvc.approve_doc(doc, self.user)
        count = docsvc.start_count(self.company, self.user, warehouse=self.wh)
        self.assertEqual(self.client.post(
            reverse('inventory:count-apply', args=[count.pk])).status_code, 403)

    def _post(self, url, data=None):
        return self.client.post(url, data or {}, follow=True)

    def _line(self, qty='5', cost='1000'):
        return {'product': self.product, 'qty': qty, 'unit_cost': cost}

    def _qty(self, warehouse):
        row = StockBalance.objects.filter(warehouse=warehouse,
                                         product=self.product).first()
        return row.qty if row else D('0')
