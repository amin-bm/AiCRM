# -*- coding: utf-8 -*-
"""تست‌های پنل «تنظیمات» انبارداری: تعریف انبارها و تعیین انباردارها.

قواعدی که اینجا قفل می‌شوند:
- دسترسی به این صفحات با مجوز RBAC (warehouse.manage / staff.manage) است.
- مدیر شرکت باید حتی وقتی هنوز انباری ندارد صفحه را ببیند (وگرنه قفل می‌شود).
- نام انبار یکتاست؛ انبار دارِ تراکنش غیرفعال نمی‌شود؛ انبار شرکت دیگر رد می‌شود.
- هیچ‌کس دسترسی خودش را تغییر نمی‌دهد (جلوگیری از قفل‌شدن خودی).
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from ledger.models import AccountRole, MemberAccess

from .models import Warehouse, WarehouseStaff
from .tests import InventoryTestMixin


class SetupTests(InventoryTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='inv-boss', password='Passw0rd!')
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.MANAGER)
        self._give(['warehouse.manage', 'staff.manage'])
        self.client.force_login(self.user)
        # ساخت و فهرست روی یک مسیرند (GET=نمایش، POST=ساخت)؛ مثل قالب‌ها عمل کنید.
        self.wurl = reverse('inventory:setup-warehouses')
        self.surl = reverse('inventory:setup-staff')

    def _give(self, perms):
        """نقش RBAC را به عضویت بدهید.

        ``update_or_create`` است نه ``create``: سیگنال ``ledger_ensure_manager_access``
        برای عضوِ مدیر از قبل ``MemberAccess`` می‌سازد و رابطه یک‌به‌یک است.
        """
        role = AccountRole.objects.create(company=self.company, name='نقش تست',
                                          permissions=perms)
        MemberAccess.objects.update_or_create(member=self.membership,
                                             defaults={'role': role,
                                                       'assigned_by': self.user})

    def _staff_user(self, name):
        u = get_user_model().objects.create_user(username=name, password='Passw0rd!')
        CompanyMember.objects.create(user=u, company=self.company, role=Role.EMPLOYEE)
        return u

    # ---- دسترسی ------------------------------------------------------
    def test_pages_need_permission(self):
        """کاربر بدون مجوز RBAC باید ۴۰۳ بگیرد (نه صفحهٔ خالی، نه ۵۰۰)."""
        weak = self._staff_user('weak')
        self._give_to(weak, ['doc.view'])
        stranger = get_user_model().objects.create_user(username='stranger',
                                                        password='Passw0rd!')
        self.client.force_login(weak)
        for url in (self.wurl, self.surl):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.client.force_login(stranger)   # بدون عضویت در هیچ شرکت
        for url in (self.wurl, self.surl):
            r = self.client.get(url)
            # بی‌عضویت هرگز به ویو نمی‌رسد: ActiveCompanyMiddleware او را به
            # صفحهٔ «در انتظار» می‌فرستد (۳۰۲). ۴۰۳ مالِ عضوِ بی‌مجوز است.
            self.assertEqual(r.status_code, 302, url)
            self.assertIn('pending', r['Location'])

    def _give_to(self, user, perms):
        m = CompanyMember.objects.filter(user=user, company=self.company).first()
        role = AccountRole.objects.create(company=self.company, name='نقش ضعیف',
                                          permissions=perms)
        MemberAccess.objects.update_or_create(member=m,
                                             defaults={'role': role,
                                                       'assigned_by': self.user})

    def test_manager_without_warehouse_sees_page(self):
        """شرکتی که هنوز انباری ندارد: صفحه باید باز شود، نه صفحهٔ «انبار ندارید»."""
        Warehouse.objects.filter(company=self.company).delete()
        r = self.client.get(self.wurl)
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, 'inventory/setup_warehouses.html')
        self.assertNotContains(r, 'انباری برای شما تعریف نشده')

    # ---- انبارها -----------------------------------------------------
    def test_create_warehouse(self):
        r = self.client.post(self.wurl, {'name': 'انبار نو', 'address': 'تهران'},
                             follow=True)
        self.assertContains(r, 'انبار نو')
        self.assertTrue(Warehouse.objects.filter(company=self.company,
                                                 name='انبار نو').exists())

    def test_duplicate_name_rejected(self):
        r = self.client.post(self.wurl, {'name': self.wh.name}, follow=True)
        self.assertContains(r, 'همین نام')
        self.assertEqual(Warehouse.objects.filter(company=self.company).count(), 2)

    def test_first_warehouse_is_main(self):
        for w in Warehouse.objects.filter(company=self.company):
            w.is_main = False
        Warehouse.objects.filter(company=self.company).update(is_main=False)
        self.client.post(self.wurl, {'name': 'انبار اول'})
        self.assertTrue(Warehouse.objects.get(company=self.company,
                                              name='انبار اول').is_main)

    def test_edit_renames(self):
        r = self.client.post(reverse('inventory:warehouse-edit', args=[self.wh2.pk]),
                             {'name': 'انبار دوم (اصلاح‌شده)', 'is_active': 'on'},
                             follow=True)
        self.wh2.refresh_from_db()
        self.assertEqual(self.wh2.name, 'انبار دوم (اصلاح‌شده)')
        self.assertContains(r, 'به‌روزرسانی شد')

    def test_active_warehouse_with_history_cannot_be_disabled(self):
        self.inbound('3', '1000')
        r = self.client.post(reverse('inventory:warehouse-edit', args=[self.wh.pk]),
                             {'name': self.wh.name}, follow=True)
        self.wh.refresh_from_db()
        self.assertTrue(self.wh.is_active)
        self.assertContains(r, 'تراکنش')

    def test_edit_is_post_only(self):
        self.assertEqual(self.client.get(
            reverse('inventory:warehouse-edit', args=[self.wh.pk])).status_code, 405)

    # ---- انباردارها --------------------------------------------------
    def test_add_staff_with_warehouses(self):
        u = self._staff_user('keeper1')
        r = self.client.post(self.surl, {
            'user': u.pk,
            'warehouses': [self.wh.pk, self.wh2.pk],
            'is_active': 'on', 'is_main': 'on'}, follow=True)
        row = WarehouseStaff.objects.filter(company=self.company, user=u).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.warehouses.count(), 2)
        self.assertTrue(row.is_main)
        self.assertNotContains(r, 'خطا')

    def test_staff_without_warehouse_rejected(self):
        u = self._staff_user('keeper2')
        r = self.client.post(self.surl, {'user': u.pk}, follow=True)
        self.assertContains(r, 'حداقل یک انبار')
        self.assertFalse(WarehouseStaff.objects.filter(user=u).exists())

    def test_other_company_warehouse_ignored(self):
        """انبار شرکت دیگر حتی اگر در فرم بفرستید، ست نمی‌شود."""
        u = self._staff_user('keeper3')
        r = self.client.post(self.surl, {'user': u.pk,
                                         'warehouses': [self.other_wh.pk]},
                             follow=True)
        self.assertContains(r, 'حداقل یک انبار')
        self.assertFalse(WarehouseStaff.objects.filter(user=u).exists())

    def test_cannot_edit_own_access(self):
        row = WarehouseStaff.objects.create(user=self.user, company=self.company,
                                            is_main=True)
        row.warehouses.add(self.wh)
        r = self.client.post(reverse('inventory:staff-edit', args=[row.pk]),
                             {'user': self.user.pk,
                              'warehouses': [self.wh2.pk], 'is_active': 'on'},
                             follow=True)
        row.refresh_from_db()
        self.assertContains(r, 'خودتان')
        self.assertEqual(list(row.warehouses.all()), [self.wh])

    def test_staff_page_lists_rows_and_candidates(self):
        u = self._staff_user('keeper4')
        # کاندید‌ها همان لحظهٔ GET ساخته می‌شوند؛ پس کاربرِ «بدون دسترسی» را
        # قبل از باز کردن صفحه بسازید (وگرنه سطر تازه‌ای در فهرست نیست).
        pending = self._staff_user('keeper5')
        self.client.post(self.surl, {'user': u.pk, 'warehouses': [self.wh.pk],
                                     'is_active': 'on'})
        r = self.client.get(self.surl)
        self.assertContains(r, 'keeper4')      # سطر موجود
        self.assertContains(r, self.wh.name)   # انبارهای مجازش
        # ``candidates`` خودش عضویت (CompanyMember) است نه کاربر؛ پس با user_id مقایسه کنید.
        cand = [m.user_id for m in r.context['candidates']]
        self.assertNotIn(u.pk, cand, 'کسی که دسترسی دارد نباید دوباره پیشنهاد شود')
        self.assertIn(pending.pk, cand, 'عضو فعالِ بدون دسترسی باید پیشنهاد شود')
        self.assertEqual(len(cand), len(set(cand)), 'یک کاربر دو بار پیشنهاد نشود')
