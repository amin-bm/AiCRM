# -*- coding: utf-8 -*-
"""تست‌های لایهٔ دسترسی (``ledger.services.access``).

چرا این فایل اضافه شد: تا امروز *هیچ* تستی از این ماژول نبود. نتیجه‌اش این
بود که ``grant()`` با کوئریِ ``member__user``/``member__company`` نوشته و
کامیت شد — در آن مسیرِ traversal معتبر است، ولی ``update_or_create`` آن را به
عنوان *فیلدِ ساخت* نمی‌شناسد؛ پس در مسیرِ ایجاد سطر، ``MemberAccess`` با
``member=NULL`` ساخته و ``IntegrityError`` می‌داد (مسیرِ ویرایش بی‌خطا به نظر
می‌رسید — بدترین حالت). چون صدایش‌زنندهٔ زنده نداشت، اشکال بی‌صدا ماند.
هر تابعی که «دادهٔ مجوز» تولید می‌کند باید حداقل یک نگهبان داشته باشد.

پوشش: ``perms_of`` (سوپریوزر / بدون دسترسی / فعال / مسدود / نشتیِ بین‌شرکتی)،
``user_can`` و ``matches``، ``ensure_manager_access`` (سیگنال + idempotent)،
``grant``/``revoke`` و دکوریتور ``require_perm``.
"""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase

from accounts.models import CompanyMember, Role, Status
from companies.models import Company

from .models import AccountRole, MemberAccess
from .permissions import matches
from .services import access

User = get_user_model()


class AccessTestCase(TestCase):
    """زیرساخت: دو شرکت، چند کاربر و نقش‌های حسابداری در هر دو شرکت."""

    def setUp(self):
        self.company = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')

        self.user = User.objects.create_user(username='acc1', password='x12345!')
        self.boss = User.objects.create_user(username='boss', password='x12345!')
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True)

        self.role = self._role('حسابدار', ['voucher.*'])
        self.other_role = self._role('حسابدار شرکت ب', ['voucher.*', 'party.*'],
                                     company=self.other)

    def _role(self, name, perms, company=None):
        return AccountRole.objects.create(
            company=company or self.company, name=name, permissions=list(perms))

    def _member(self, user=None, company=None, role=Role.EMPLOYEE, status=Status.ACTIVE):
        return CompanyMember.objects.create(
            user=user or self.user, company=company or self.company,
            role=role, status=status)


class PermsOfTests(AccessTestCase):
    def test_superuser_has_everything(self):
        self.assertEqual(access.perms_of(self.root, self.company), [access.ALL])

    def test_member_without_access_has_no_perms(self):
        """fallback امن: عضویتِ بدون ``MemberAccess`` = هیچ مجوزی."""
        self._member()
        self.assertEqual(access.perms_of(self.user, self.company), [])

    def test_active_member_gets_role_permissions(self):
        access.grant(self._member(), self.role)
        self.assertEqual(access.perms_of(self.user, self.company), ['voucher.*'])

    def test_blocked_member_loses_permissions(self):
        """``status='blocked'`` حتی با ``MemberAccess`` موجود مجوز نمی‌دهد."""
        member = self._member()
        access.grant(member, self.role)
        member.status = Status.BLOCKED
        member.save(update_fields=['status'])
        self.assertEqual(access.perms_of(self.user, self.company), [])

    def test_access_does_not_cross_companies(self):
        """دسترسیِ شرکت «الف» در شرکت «ب» دیده نمی‌شود."""
        access.grant(self._member(), self.role)
        self.assertEqual(access.perms_of(self.user, self.other), [])

    def test_superuser_bypasses_membership(self):
        self.assertTrue(access.user_can(self.root, self.company, 'fiscal.view'))


class MatchesTests(AccessTestCase):
    def test_exact(self):
        self.assertTrue(matches(['voucher.create'], 'voucher.create'))
        self.assertFalse(matches(['voucher.create'], 'voucher.view'))

    def test_module_wildcard(self):
        self.assertTrue(matches(['report.*'], 'report.export'))
        self.assertFalse(matches(['report.*'], 'voucher.view'))

    def test_all_wildcard(self):
        self.assertTrue(matches([access.ALL], 'anything.at.all'))


class EnsureManagerAccessTests(AccessTestCase):
    def test_manager_member_gets_system_role_via_signal(self):
        member = self._member(role=Role.MANAGER)
        self.assertTrue(MemberAccess.objects.filter(member=member).exists())
        role = member.ledger_access.role
        self.assertTrue(role.is_system)
        self.assertEqual(role.permissions, [access.ALL])
        self.assertEqual(access.perms_of(self.user, self.company), [access.ALL])

    def test_employee_does_not_get_auto_access(self):
        member = self._member(role=Role.EMPLOYEE)
        self.assertFalse(MemberAccess.objects.filter(member=member).exists())

    def test_idempotent_no_duplicate_role_or_access(self):
        member = self._member(role=Role.MANAGER)
        first = member.ledger_access
        again = access.ensure_manager_access(member)
        self.assertEqual(first.pk, again.pk)
        # نقشِ سیستمی هم یکتا می‌ماند (setUp خودش یک نقشِ عادی ساخته است).
        self.assertEqual(
            AccountRole.objects.filter(company=self.company,
                                       name=access.MANAGER_ROLE_NAME).count(), 1)
        self.assertEqual(MemberAccess.objects.count(), 1)

    def test_does_not_override_manually_assigned_role(self):
        member = self._member(role=Role.MANAGER)
        acc = member.ledger_access
        acc.role = self.role                      # مدیر دستی به نقش دیگر برده شده
        acc.save(update_fields=['role'])

        access.ensure_manager_access(member)

        acc.refresh_from_db()
        self.assertEqual(acc.role_id, self.role.pk)


class GrantTests(AccessTestCase):
    def test_grant_creates_access(self):
        """رگرسیون: مسیرِ *ایجاد* (کجای نسخهٔ پیشین ``IntegrityError`` می‌داد).

        اینجا سطرِ ``MemberAccess`` هنوز نیست؛ یعنی همان حالتی که نسخهٔ پیشین
        ``member=NULL`` می‌ساخت و با خطای دیتابیس می‌مرد.
        """
        member = self._member()
        result = access.grant(member, self.role)
        self.assertEqual(result.member_id, member.pk)
        self.assertEqual(result.role_id, self.role.pk)
        self.assertEqual(access.perms_of(self.user, self.company), ['voucher.*'])

    def test_grant_updates_instead_of_duplicating(self):
        member = self._member()
        first = access.grant(member, self.role)
        second = access.grant(member, self._role('مدیر مالی', [access.ALL]))
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(MemberAccess.objects.count(), 1)
        self.assertEqual(access.perms_of(self.user, self.company), [access.ALL])

    def test_assigned_by_set_when_given(self):
        acc = access.grant(self._member(), self.role, assigned_by=self.boss)
        self.assertEqual(acc.assigned_by_id, self.boss.pk)

    def test_assigned_by_preserved_on_regrant_without_it(self):
        """تخصیصِ دوباره بدونِ ``assigned_by``، تخصیص‌دهندهٔ اولیه را پاک نکند."""
        member = self._member()
        access.grant(member, self.role, assigned_by=self.boss)
        acc = access.grant(member, self._role('مدیر مالی', [access.ALL]))
        self.assertEqual(acc.assigned_by_id, self.boss.pk)

    def test_cross_company_role_rejected(self):
        """نقشِ شرکت «ب» روی عضویتِ شرکت «الف» = نشتیِ دسترسی؛ باید رد شود."""
        member = self._member()
        with self.assertRaises(ValueError):
            access.grant(member, self.other_role)
        self.assertFalse(MemberAccess.objects.filter(member=member).exists())

    def test_grant_in_other_company_does_not_leak_back(self):
        access.grant(self._member(company=self.other), self.other_role)
        self.assertFalse(access.user_can(self.user, self.company, 'voucher.view'))
        self.assertTrue(access.user_can(self.user, self.other, 'party.view'))


class RevokeTests(AccessTestCase):
    def test_revoke_removes_access(self):
        member = self._member()
        access.grant(member, self.role)
        access.revoke(member)          # همان عضویت؛ نه عضویتِ دوباره
        self.assertEqual(MemberAccess.objects.count(), 0)
        self.assertEqual(access.perms_of(self.user, self.company), [])

    def test_revoke_without_access_is_noop(self):
        access.revoke(self._member())          # استثنا نخورد
        self.assertEqual(MemberAccess.objects.count(), 0)


class RequirePermTests(AccessTestCase):
    """دکوریتور باید واقعاً ۴۰۳ بدهد، نه فقط «نامِ مجوز» را از URL بردارد."""

    def setUp(self):
        super().setUp()
        self.factory = RequestFactory()

    @staticmethod
    def _view(perm):
        @access.require_perm(perm)
        def view(request, *args, **kwargs):
            return 'ok'
        return view

    def _request(self, user):
        request = self.factory.get('/')
        request.user = user
        return request

    def test_denied_without_access(self):
        self._member()                     # عضوِ بدون MemberAccess
        with self.assertRaises(PermissionDenied):
            self._view('voucher.create')(self._request(self.user), company=self.company)

    def test_allowed_with_access(self):
        access.grant(self._member(), self.role)
        self.assertEqual(
            self._view('voucher.create')(self._request(self.user), company=self.company),
            'ok')

    def test_denied_when_company_not_resolved(self):
        """شرکتِ Resolve نشده = ۴۰۳، نه «شاید مجاز باشد»."""
        access.grant(self._member(), self.role)
        with self.assertRaises(PermissionDenied):
            self._view('voucher.create')(self._request(self.user))

    def test_denied_in_other_company(self):
        access.grant(self._member(company=self.other), self.other_role)
        with self.assertRaises(PermissionDenied):
            self._view('voucher.create')(self._request(self.user), company=self.company)
