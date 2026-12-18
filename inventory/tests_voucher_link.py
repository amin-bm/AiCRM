# -*- coding: utf-8 -*-
"""تست‌های ستون «سند حسابداری» در پنل انبارداری.

هدف: پلِ انبار ↔ حسابداری در UI درست کار کند —
- کاربر دارای مجوز ``voucher.view`` شمارهٔ سند حسابداری را **لینک‌دار** می‌بیند
  (به ``ledger:voucher_detail``)؛
- انباردارِ بدون آن مجوز، شماره را می‌بیند ولی **هیچ href** مربوط به سند
  حسابداری در صفحه نیست (اطلاعات پنل مالی فاش نمی‌شود).
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from ledger.models import AccountRole, MemberAccess, VoucherStatus

from .models import Warehouse, WarehouseStaff
from .services import documents as docsvc
from .tests import InventoryTestMixin

from datetime import date

D1 = date(2026, 6, 1)  # داخل سال مالی تست (۱۴۰۴: ۲۰۲۶-۰۳-۲۱ تا ۲۰۲۷-۰۳-۲۰)
PERSIAN_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def fa(value):
    """همان خروجی فیلتر ``{% fa %}`` (رقم‌های فارسی)."""
    return str(value).translate(PERSIAN_DIGITS)


class VoucherLinkTestMixin(InventoryTestMixin):
    """کاربرانی با/بدون مجوز ``voucher.view`` + یک سند انبار تأییدشده."""

    def setUp(self):
        super().setUp()
        # ``self.user`` (از InventoryTestMixin) سازنده/تأییدکنندهٔ سند است؛
        # مثل tests_posting باید سطر ``WarehouseStaff`` داشته باشد وگرنه
        # ``ensure_warehouse_access`` جلوی ساخت سند را می‌گیرد.
        row, _ = WarehouseStaff.objects.get_or_create(company=self.company,
                                                      user=self.user)
        row.warehouses.add(*Warehouse.objects.filter(company=self.company))
        self.boss = self.user

    def make_user(self, username, permissions, warehouses=None):
        user = get_user_model().objects.create_user(username=username, password='Passw0rd!')
        membership = CompanyMember.objects.create(
            user=user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(
            company=self.company, name=f'نقش {username}', permissions=permissions)
        MemberAccess.objects.create(member=membership, role=role)
        row = WarehouseStaff.objects.create(user=user, company=self.company)
        whs = (list(Warehouse.objects.filter(company=self.company))
               if warehouses is None else list(warehouses))
        if whs:
            row.warehouses.add(*whs)
        return user

    def make_approved_doc(self, kind='receipt', qty='5'):
        doc = docsvc.create_doc(
            self.company, self.boss, kind=kind, warehouse=self.wh,
            date=D1, lines=[{'product': self.product, 'qty': qty, 'unit_cost': '1000'}],
        )
        docsvc.approve_doc(doc, self.boss, date=D1)
        doc.refresh_from_db()
        self.assertIsNotNone(doc.voucher)
        self.assertEqual(doc.voucher.status, VoucherStatus.FINAL)
        return doc


class DocListVoucherColumnTests(VoucherLinkTestMixin, TestCase):
    """ستون «سند حسابداری» در فهرست اسناد."""

    def test_with_permission_shows_link_to_voucher(self):
        doc = self.make_approved_doc()
        user = self.make_user('link-keeper', ['doc.view', 'voucher.view'])
        self.client.force_login(user)

        response = self.client.get(reverse('inventory:doc-list'))
        voucher_url = reverse('ledger:voucher_detail', args=[doc.voucher.pk])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, doc.number)
        self.assertContains(response, fa(doc.voucher.number))
        self.assertContains(response, f'href="{voucher_url}"')
        self.assertContains(response, 'مشاهدهٔ سند حسابداری')

    def test_without_permission_shows_number_but_no_link(self):
        doc = self.make_approved_doc()
        user = self.make_user('plain-keeper', ['doc.view'])
        self.client.force_login(user)

        response = self.client.get(reverse('inventory:doc-list'))
        content = response.content.decode()
        voucher_url = reverse('ledger:voucher_detail', args=[doc.voucher.pk])
        self.assertEqual(response.status_code, 200)
        # شمارهٔ سند دیده می‌شود...
        self.assertContains(response, fa(doc.voucher.number))
        # ...ولی هیچ لینکی به سند حسابداری وجود ندارد.
        self.assertNotIn(voucher_url, content)
        self.assertNotIn('ledger/vouchers/', content)
        self.assertContains(response, 'دسترسی مشاهده ندارید')

    def test_draft_doc_without_voucher_has_no_link(self):
        doc = docsvc.create_doc(
            self.company, self.boss, kind='issue', warehouse=self.wh, date=D1,
            lines=[{'product': self.product, 'qty': '2', 'unit_cost': '1000'}],
        )
        user = self.make_user('draft-keeper', ['doc.view', 'voucher.view'])
        self.client.force_login(user)

        response = self.client.get(reverse('inventory:doc-list'))
        content = response.content.decode()
        self.assertNotIn(reverse('ledger:voucher_detail', args=[1]), content)
        self.assertTrue(doc.voucher is None)


class DocDetailVoucherCardTests(VoucherLinkTestMixin, TestCase):
    """کارت «سند حسابداری متصل» در صفحهٔ جزئیات سند."""

    def test_with_permission_shows_card_and_link(self):
        doc = self.make_approved_doc()
        user = self.make_user('detail-keeper', ['doc.view', 'voucher.view'])
        self.client.force_login(user)

        response = self.client.get(reverse('inventory:doc-detail', args=[doc.pk]))
        voucher_url = reverse('ledger:voucher_detail', args=[doc.voucher.pk])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'سند حسابداری متصل')
        self.assertContains(response, fa(doc.voucher.number))
        self.assertContains(response, f'href="{voucher_url}"')

    def test_without_permission_card_has_no_link(self):
        doc = self.make_approved_doc()
        user = self.make_user('detail-plain', ['doc.view'])
        self.client.force_login(user)

        response = self.client.get(reverse('inventory:doc-detail', args=[doc.pk]))
        content = response.content.decode()
        voucher_url = reverse('ledger:voucher_detail', args=[doc.voucher.pk])
        self.assertEqual(response.status_code, 200)
        # کارت همچنان نشان می‌دهد سند متصل است...
        self.assertContains(response, 'سند حسابداری متصل')
        self.assertContains(response, fa(doc.voucher.number))
        # ...اما لینکی به پنل حسابداری ندارد.
        self.assertNotIn(voucher_url, content)
