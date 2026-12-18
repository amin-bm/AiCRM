# -*- coding: utf-8 -*-
"""تست‌های ناوبری: شرط نمایش «پنل انبارداری» در منوی اصلی.

قاعده (``dashboard.templatetags.ui_tags.can_warehouse``): دو دروازه با هم —
مجوز ``doc.view`` از RBAC مشترک حسابداری **و** وجود سطر فعال
``WarehouseStaff`` برای کاربر در شرکت فعال.

اجرا:  python manage.py test dashboard -v 2
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from inventory.models import Warehouse, WarehouseStaff
from ledger.models import AccountRole, MemberAccess

User = get_user_model()
PASSWORD = 'Sup3r-Secret!2026'


def make_company(name):
    return Company.objects.create(name=name)


def make_user(username, is_superuser=False):
    return User.objects.create_user(username=username, password=PASSWORD,
                                    is_superuser=is_superuser)


def add_member(user, company, role=Role.EMPLOYEE, status=Status.ACTIVE):
    return CompanyMember.objects.create(user=user, company=company, role=role,
                                        status=status)


def grant_perm(member, perms, name='نقش تست'):
    """نقش حسابداری با مجوزهای داده‌شده + اتصال آن به عضویت."""
    role = AccountRole.objects.create(company=member.company, name=name,
                                      permissions=list(perms))
    return MemberAccess.objects.create(member=member, role=role)


class WarehouseNavTests(TestCase):
    """pill «پنل انبارداری» فقط با باز شدن هر دو دروازه نمایش داده می‌شود."""

    def setUp(self):
        self.company = make_company('شرکت الف')
        Warehouse.objects.create(company=self.company, name='انبار اصلی',
                                 is_main=True)

    def _member(self, username, perms, staff=True):
        user = make_user(username)
        member = add_member(user, self.company)
        if perms:
            grant_perm(member, perms)
        if staff:
            WarehouseStaff.objects.create(user=user, company=self.company)
        self.client.force_login(user)
        return user

    def test_superuser_sees_warehouse_nav(self):
        user = make_user('root.nav', is_superuser=True)
        self.client.force_login(user)
        resp = self.client.get(reverse('dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse('inventory:dashboard'))
        self.assertContains(resp, 'پنل انبارداری')

    def test_warehouse_staff_with_perm_sees_nav(self):
        self._member('wh.ok', ['doc.view'])
        resp = self.client.get(reverse('dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse('inventory:dashboard'))

    def test_without_doc_view_no_nav(self):
        # سطر WarehouseStaff هست ولی مجوز doc.view ندارد → منو پنهان.
        self._member('wh.noperm', ['movement.view'])
        resp = self.client.get(reverse('dashboard'))
        self.assertNotContains(resp, reverse('inventory:dashboard'))
        self.assertNotContains(resp, 'nav-pill-warehouse')

    def test_without_staff_row_no_nav(self):
        # مجوز دارد ولی انباردار تعیین نشده → منو پنهان.
        self._member('wh.nostaff', ['doc.view'], staff=False)
        resp = self.client.get(reverse('dashboard'))
        self.assertNotContains(resp, reverse('inventory:dashboard'))
        self.assertNotContains(resp, 'nav-pill-warehouse')

    def test_without_any_access_no_nav(self):
        self._member('wh.none', [], staff=False)
        resp = self.client.get(reverse('dashboard'))
        self.assertNotContains(resp, 'nav-pill-warehouse')

    def test_inactive_staff_row_no_nav(self):
        user = self._member('wh.off', ['doc.view'])
        WarehouseStaff.objects.filter(user=user, company=self.company) \
                            .update(is_active=False)
        resp = self.client.get(reverse('dashboard'))
        self.assertNotContains(resp, 'nav-pill-warehouse')

    def test_pending_member_redirected(self):
        """بدون شرکت فعال، middleware به صفحهٔ «در انتظار» می‌فرستد."""
        other = make_company('شرکت ب')
        user = make_user('wh.pending')
        add_member(user, other, status=Status.PENDING)
        self.client.force_login(user)
        resp = self.client.get(reverse('dashboard'))
        self.assertRedirects(resp, reverse('pending'))
