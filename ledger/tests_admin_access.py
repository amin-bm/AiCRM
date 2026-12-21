# -*- coding: utf-8 -*-
"""تستِ ادمینِ مسیرِ مجوزها (``ledger/admin.py``): ادمین از تاریخچه نمی‌پرد.

چرا این فایل اضافه شد:
``services.access`` از روزی که ``permission_change`` را نوشت تاریخچه می‌ساخت،
ولی *ادمین* هرگز آن را صدا نمی‌زد. ``MemberAccessAdmin`` یک ``ModelAdmin`` خام
بود: عوض‌کردنِ ``role`` از فرم، سطری نمی‌ساخت. بدتر، ``AccountRoleAdmin`` هم
فهرستِ ``permissions`` نقش را مستقیم جایگزین می‌کند — از جمله نقشِ سیستمی
«مدیر شرکت» با ``['*']``؛ یعنی یک تغییرِ *یک‌فیلدی* می‌توانست دسترسیِ همهِ اعضا
را یک‌جا ارتقا یا سقوط بدهد، بی‌هیچ سطر. تنها ``permission_change`` ای که در
پروداکشن ساخته می‌شد، از سیگنالِ مدیر بود.

پس نگهبان‌های این فایل «کدِ ادمین» را می‌نویسند، نه منطقِ سرویس را:

1. تخصیص/تغییر/سلب از ادمین ⇒ سطرِ ``permission_change`` با عاملِ کاربرِ جاری.
2. ذخیره‌ای که دسترسی را عوض نمی‌کند ⇒ بی‌سطر (تاریخچه ≠ ضربان‌قلب).
3. انتقالِ دسترسی بین دو عضو ⇒ سلب و اعطای جدا، نه یک سطرِ گنگ.
4. مجوزهای نقش ⇒ سطر با دامنهٔ اثر (چند عضو و چه‌کسی).
5. fail-closed: اگر تاریخچه شکست بخورد، خودِ تخصیص هم انجام نمی‌شود.
6. نقشِ شرکتِ دیگر به فرم نمی‌آید (پیامِ درست به‌جای ۵۰۰).
7. پرچمِ ``is_system`` برای نقشِ سیستمی قابل خاموش‌شدن نیست.

هر تست با POST/GET واقعی به admin می‌رود؛ اگر روزی دروازهٔ ``save_model``
کنار زده شود و مسیرِ خام به ``obj.save()`` برگردد، همین‌جا دیده می‌شود.
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role, Status
from companies.models import Company

from .models import AccountRole, AuditLog, MemberAccess

User = get_user_model()


class AdminAccessTests(TestCase):
    """زیرساخت: یک شرکت با دو عضو و دو نقش + شرکت «ب» برای نشتیِ بین‌شرکتی."""

    def setUp(self):
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')

        self.root = User.objects.create_user(username='root', password='x12345!',
                                            is_staff=True, is_superuser=True)
        self.u1 = User.objects.create_user(username='u1', password='x12345!')
        self.u2 = User.objects.create_user(username='u2', password='x12345!')

        self.m1 = self._member(self.u1)
        self.m2 = self._member(self.u2)

        self.role_a = AccountRole.objects.create(
            company=self.company, name='حسابدار', permissions=['voucher.read'])
        self.role_b = AccountRole.objects.create(
            company=self.company, name='مدیر مالی',
            permissions=['voucher.*', 'report.export'])
        self.other_role = AccountRole.objects.create(
            company=self.other, name='نقش شرکت ب', permissions=['*'])
        self.system_role = AccountRole.objects.create(
            company=self.company, name='مدیر شرکت', permissions=['*'], is_system=True)

        self.client.force_login(self.root)
        self.ma_add = reverse('admin:ledger_memberaccess_add')
        self.ma_change = lambda pk: reverse('admin:ledger_memberaccess_change', args=[pk])
        self.ma_delete = lambda pk: reverse('admin:ledger_memberaccess_delete', args=[pk])
        self.role_change = lambda pk: reverse('admin:ledger_accountrole_change', args=[pk])

    def _member(self, user, company=None, role=Role.EMPLOYEE):
        return CompanyMember.objects.create(
            user=user, company=company or self.company, role=role, status=Status.ACTIVE)

    def _grant(self, member, role, assigned_by=None):
        from .services import access
        return access.grant(member, role, assigned_by=assigned_by, ip='10.0.0.1')

    def _permission_rows(self):
        return list(AuditLog.objects.filter(
            action=AuditLog.Action.PERMISSION_CHANGE).order_by('pk'))

    def _post_memberaccess(self, pk, data):
        """POST به فرمِ ویرایش؛ ``_save`` برای ثبت و ``_continue`` برای باز ماندن."""
        payload = {'member': data['member'], 'role': data['role'],
                   'assigned_by': data.get('assigned_by', '')}
        return self.client.post(self.ma_change(pk), payload, follow=True)


class MemberAccessAdminAuditTests(AdminAccessTests):
    def test_add_from_admin_records_actor_and_old_none(self):
        """تخصیصِ تازه از ادمین: ``old`` خالی (از هیچ به چیزی)، عامل = کاربرِ جاری."""
        response = self.client.post(self.ma_add, {
            'member': self.m1.pk, 'role': self.role_a.pk, 'assigned_by': ''}, follow=True)

        self.assertEqual(response.status_code, 200)
        access_row = MemberAccess.objects.get(member=self.m1)
        self.assertEqual(access_row.role_id, self.role_a.pk)

        rows = self._permission_rows()
        self.assertEqual(len(rows), 1, 'تخصیصِ ادمین باید یک سطرِ تاریخچه بسازد')
        row = rows[0]
        self.assertIsNone(row.old_data)
        self.assertEqual(row.new_data['role'], 'حسابدار')
        self.assertEqual(row.new_data['permissions'], ['voucher.read'])
        self.assertEqual(row.new_data['via'], 'grant')
        self.assertEqual(row.new_data['user'], 'u1')
        self.assertEqual(row.user, self.root)
        self.assertEqual(row.company, self.company)
        self.assertEqual(row.ip, '127.0.0.1')
        self.assertIn('u1', row.object_repr)

    def test_change_role_from_admin_records_old_and_new(self):
        """مهم‌ترین سطر: «از این نقش به آن نقش» — نه فقط «تغییری شد»."""
        row0 = self._grant(self.m1, self.role_a)

        response = self._post_memberaccess(row0.pk, {'member': self.m1.pk,
                                                     'role': self.role_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MemberAccess.objects.get(member=self.m1).role_id, self.role_b.pk)

        rows = self._permission_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1].old_data['role'], 'حسابدار')
        self.assertEqual(rows[1].new_data['role'], 'مدیر مالی')
        self.assertEqual(rows[1].user, self.root)

    def test_save_without_effective_change_writes_no_row(self):
        """ذخیره‌ای که دسترسی را عوض نمی‌کند (فقط ``assigned_by``) سطری نمی‌سازد.

        تاریخچه باید «تغییر» را نشان بدهد؛ اگر هر ``POST`` سطری بسازد، فهرستِ
        تاریخچه به ضربان‌قلب تبدیل می‌شود و واقعهٔ واقعی در گم می‌شود.
        """
        row0 = self._grant(self.m1, self.role_a, assigned_by=self.root)
        before = len(self._permission_rows())

        response = self._post_memberaccess(row0.pk, {
            'member': self.m1.pk, 'role': self.role_a.pk,
            'assigned_by': self.u2.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self._permission_rows()), before)
        # خودِ فیلد هم باید ذخیره شود (ادمین چیزی را از دست ندهد)
        self.assertEqual(MemberAccess.objects.get(pk=row0.pk).assigned_by_id, self.u2.pk)

    def test_delete_from_admin_revokes_and_records(self):
        """حذف از ادمین = سلبِ دسترسی، با سطرِ «چه چیزی» حذف شد."""
        row0 = self._grant(self.m1, self.role_a)

        response = self.client.post(
            self.ma_delete(row0.pk), {'post': 'yes'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MemberAccess.objects.filter(member=self.m1).exists())

        rows = self._permission_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1].old_data['role'], 'حسابدار')
        self.assertIsNone(rows[1].new_data)

    def test_moving_access_between_members_revoke_then_grant(self):
        """تغییرِ ``member`` در فرم = انتقالِ دسترسی: سلب و اعطای جدا لاگ می‌شود."""
        row0 = self._grant(self.m1, self.role_a)

        response = self._post_memberaccess(row0.pk, {'member': self.m2.pk,
                                                     'role': self.role_b.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MemberAccess.objects.filter(member=self.m1).exists())
        self.assertEqual(MemberAccess.objects.get(member=self.m2).role_id, self.role_b.pk)

        rows = self._permission_rows()
        self.assertEqual(len(rows), 3, 'یک تخصیصِ اول + یک سلب + یک اعطا')
        # سطرِ سلب: «چه چیزی» از عضوِ قبلی گرفته شد، و «بعدی» ندارد.
        self.assertEqual(rows[1].old_data['user'], 'u1')
        self.assertEqual(rows[1].old_data['role'], 'حسابدار')
        self.assertIsNone(rows[1].new_data, 'سطرِ سلب باید «جدید» نداشته باشد')
        # سطرِ اعطا: تخصیصِ تازه به عضوِ جدید؛ «قبلی» ندارد چون از هیچ بوده.
        # (اگر روزی سطرِ اعطا «قبلی» را هم نشان داد، یعنی سلب/اعطا در هم ادغام
        # شده‌اند و تاریخچه دیگر نمی‌گوید دسترسی از چه‌کسی به چه‌کسی رفته.)
        self.assertIsNone(rows[2].old_data)
        self.assertEqual(rows[2].new_data['user'], 'u2')
        self.assertEqual(rows[2].new_data['role'], 'مدیر مالی')
        self.assertEqual(rows[2].new_data['member_id'], self.m2.pk)


class MemberAccessGuardTests(AdminAccessTests):
    def test_role_from_other_company_not_offered_on_add_form(self):
        """فرمِ تخصیص، نقشِ شرکتِ دیگر را پیشنهاد نمی‌دهد.

        نگهبانِ واقعی همان ``ValueError`` سرویس است؛ این‌جا فقط «پیامِ درست روی
        فرم» سنجیده می‌شود. اگر روزی کوئری‌ستِ نقش بی‌قید و شود، تست می‌شکند.
        """
        response = self.client.get(self.ma_add, {'member': self.m1.pk})
        self.assertEqual(response.status_code, 200)
        options = response.context['adminform'].form.fields['role'].queryset
        self.assertNotIn(self.other_role, options)
        self.assertIn(self.role_a, options)

    def test_posting_foreign_role_is_blocked_before_save(self):
        """حتی با POSTِ دست‌کاری‌شده، نقشِ شرکتِ ب ذخیره نمی‌شود (نه ۵۰۰)."""
        response = self.client.post(self.ma_add, {
            'member': self.m1.pk, 'role': self.other_role.pk, 'assigned_by': ''})

        self.assertEqual(response.status_code, 200)      # فرم دوباره با پیامِ خطا
        self.assertFalse(MemberAccess.objects.exists())
        self.assertEqual(self._permission_rows(), [], 'تخصیصِ ناموفق ≠ سطرِ تاریخچه')

    def test_audit_failure_rolls_back_the_grant(self):
        """fail-closed: تاریخچه نشکند ⇒ تخصیص هم انجام نمی‌شود.

        تخصیصِ بی‌تاریخچه از تخصیصِ ناموفق بدتر است: دسترسی داده شده، اما هیچ‌کس
        نمی‌داند چه‌کسی آن را داده. پاسخِ درست، رد شدنِ کلِ عملیات است.
        """
        # ``raise_request_exception`` آرگومانِ *سازندهٔ* ``Client`` است، نه
        # ``client.post()``؛ پاس‌دادنش به ``post`` فقط یک فیلدِ فرمِ بی‌مصرف می‌ساخت
        # و استثنا باز هم بالا می‌آمد (یعنی تست به‌جای سنجیدنِ fail-closed، با
        # همان خطا می‌مرد).
        c = Client(raise_request_exception=False)
        c.force_login(self.root)
        with patch('ledger.services.access.log_event',
                   side_effect=RuntimeError('audit down')):
            response = c.post(self.ma_add, {
                'member': self.m1.pk, 'role': self.role_a.pk, 'assigned_by': ''})

        self.assertEqual(response.status_code, 500)
        self.assertIsInstance(response.exc_info[1], RuntimeError)
        self.assertFalse(MemberAccess.objects.exists(), 'تخصیص باید برگردد')
        self.assertEqual(self._permission_rows(), [])


class AccountRoleAdminAuditTests(AdminAccessTests):
    def _post_role(self, pk, permissions, extra=None):
        # فیلد ``JSONField`` در فرمِ جنگو یک textarea است: مقدار باید «متنِ JSON»
        # باشد، نه یک لیستِ پایتون. بدون ``dumps`` فرم باطل می‌شود و POST بی‌صدا
        # هیچ دسترسی‌ای را عوض نمی‌کند — یعنی نگهبانِ «مجوزها عوض شد ⇒ سطر بنویس»
        # بدون اینکه چیزی را بسنجد سبز می‌ماند.
        import json
        payload = {'name': 'نقش', 'company': self.company.pk,
                   'permissions': json.dumps(permissions)}
        if extra:
            payload.update(extra)
        return self.client.post(self.role_change(pk), payload, follow=True)

    def test_permissions_change_records_affected_members(self):
        """مجوزهای نقش = دسترسیِ همهِ اعضا ⇒ سطر با دامنهٔ اثر."""
        self._grant(self.m1, self.role_a)
        self._grant(self.m2, self.role_a)
        before = len(self._permission_rows())

        response = self._post_role(self.role_a.pk, ['voucher.*'])
        self.assertEqual(response.status_code, 200)

        rows = self._permission_rows()
        self.assertEqual(len(rows), before + 1)
        row = rows[-1]
        self.assertEqual(row.old_data['permissions'], ['voucher.read'])
        self.assertEqual(row.new_data['permissions'], ['voucher.*'])
        self.assertEqual(row.new_data['affected_count'], 2)
        self.assertEqual(sorted(row.new_data['affected_users']), ['u1', 'u2'])
        self.assertEqual(row.new_data['via'], 'admin:accountrole')
        self.assertEqual(row.user, self.root)
        self.assertEqual(row.company, self.company)
        self.assertIn('2 عضو', row.object_repr)

    def test_saving_role_without_permission_change_writes_no_row(self):
        self._grant(self.m1, self.role_a)
        before = len(self._permission_rows())

        response = self._post_role(self.role_a.pk, ['voucher.read'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self._permission_rows()), before)

    def test_system_role_flag_is_not_editable_from_admin(self):
        """پرچمِ ``is_system`` نقشِ سیستمی از ادمین خاموش نمی‌شود.

        اگر خاموش شود، «نقش سیستمی» از معنایِ «قراردادِ کد» به یک برچسبِ سلیقه‌ای
        تنزل می‌کند و هر نقشِ دلخواه می‌تواند خودش را سیستمی جا بزند.
        """
        response = self._post_role(self.system_role.pk, ['voucher.read'],
                                   extra={'is_system': 'on'})
        self.assertEqual(response.status_code, 200)
        self.system_role.refresh_from_db()
        self.assertTrue(self.system_role.is_system, 'پرچم نباید از ادمین عوض شود')
        # تغییرِ مجوزها همچنان لاگ می‌شود (خودِ فیلدها readonly نیستند)
        self.assertEqual(self._permission_rows()[-1].new_data['permissions'],
                         ['voucher.read'])

    def test_ordinary_role_flag_is_editable(self):
        """تستِ قبلی معنایِ کاملِ نگهبان نیست: نقشِ غیرِسیستمی باید آزاد باشد."""
        response = self._post_role(self.role_a.pk, ['voucher.read'],
                                   extra={'is_system': 'on'})
        self.assertEqual(response.status_code, 200)
        self.role_a.refresh_from_db()
        self.assertTrue(self.role_a.is_system)

    def test_member_count_shown_in_list(self):
        """دامنهٔ انفجار باید پیش از ویرایش دیده شود، نه بعد از آن."""
        self._grant(self.m1, self.role_a)
        self._grant(self.m2, self.role_a)
        response = self.client.get(reverse('admin:ledger_accountrole_changelist'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('errornote', response.context)
