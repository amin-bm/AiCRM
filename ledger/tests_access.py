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
``grant``/``revoke`` و دکوریتور ``require_perm``؛ و در پایان **تاریخچهٔ مجوز**
(``permission_change``) — یعنی پاسخ‌پذیریِ «چه‌کسی مجوزِ چه‌کسی را عوض کرد».
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase

from accounts.models import CompanyMember, Role, Status
from companies.models import Company

from .models import AccountRole, AuditLog, MemberAccess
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


class PermissionAuditTrailTests(AccessTestCase):
    """«no audit ⇒ no grant» — همان قاعده‌ای که برای خروجی‌گیری Excel رفت.

    چرا این لایه مهم است: خروجی‌گیریِ حسابرس لاگ دارد (``report.export``)، ولی
    تا امروز *هیچ* سطرِ ``permission_change`` در کل پروژه نوشته نمی‌شد؛ یعنی
    ``AuditLog.Action.PERMISSION_CHANGE`` اکشنی بود که تعریف شده بود و هیچ‌جا
    استفاده نمی‌شد. نتیجه: می‌شد فهمید «چه‌کسی چه گزارشی بیرون برد»، ولی نه
    «چرا آن کاربر اصلاً مجوزِ خروجی‌گیری داشت» — و آن سؤالِ دومِ حسابرس است.
    بدتر: مسیرِ خودکارِ ``signal`` برای هر مدیرِ تازه ``*`` (همه‌چیز) می‌داد و
    بی‌صدا ثبت می‌شد.

    قاعدهٔ اینجا: تغییرِ مجوز یا با سطرِ تاریخچه‌اش commit می‌شود یا هیچ‌دو.
    """

    def _rows(self, member):
        return list(AuditLog.objects.filter(model_name='ledger.MemberAccess'))

    def test_grant_writes_permission_change_row(self):
        member = self._member()
        access.grant(member, self.role, assigned_by=self.boss)

        rows = self._rows(member)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.company, self.company)
        self.assertEqual(row.user, self.boss)                 # چه‌کسی تخصیص داد
        self.assertEqual(row.action, AuditLog.Action.PERMISSION_CHANGE)
        self.assertIsNone(row.old_data)                       # قبلاً هیچ دسترسی نبود
        self.assertEqual(row.new_data['role'], self.role.name)
        self.assertEqual(row.new_data['user'], self.user.username)
        self.assertEqual(row.new_data['permissions'], ['voucher.*'])
        self.assertEqual(row.new_data['via'], 'grant')
        self.assertEqual(row.object_id, str(MemberAccess.objects.get(member=member).pk))
        self.assertIn(self.user.username, row.object_repr)

    def test_regrant_records_what_was_replaced(self):
        """مهم‌ترین سطر: مجوز از «این» به «آن» عوض شد، نه فقط «تغییری شد»."""
        member = self._member()
        access.grant(member, self.role, assigned_by=self.boss)
        second = self._role('مدیر مالی', [access.ALL])
        access.grant(member, second, assigned_by=self.root)

        rows = self._rows(member)          # از تازه به کهنه
        self.assertEqual(len(rows), 2)
        # سطرِ دومین تخصیص: «چه چیزی جایگزین شد» + «چه چیزی جای گرفت».
        self.assertEqual(rows[0].old_data['role'], self.role.name)
        self.assertEqual(rows[0].old_data['permissions'], ['voucher.*'])
        self.assertEqual(rows[0].new_data['role'], second.name)
        self.assertEqual(rows[0].new_data['permissions'], [access.ALL])
        self.assertEqual(rows[0].user, self.root)
        # سطرِ نخستین تخصیص: چیزی برای جایگزینی نبود.
        self.assertIsNone(rows[1].old_data)
        self.assertEqual(rows[1].new_data['role'], self.role.name)

    def test_revoke_records_the_removed_role(self):
        member = self._member()
        access.grant(member, self.role, assigned_by=self.boss)
        access.revoke(member, assigned_by=self.root)

        self.assertFalse(MemberAccess.objects.filter(member=member).exists())
        rows = self._rows(member)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].old_data['role'], self.role.name)
        self.assertEqual(rows[0].old_data['permissions'], ['voucher.*'])
        self.assertIsNone(rows[0].new_data)
        self.assertEqual(rows[0].user, self.root)
        self.assertEqual(rows[1].old_data, None)              # سطرِ تخصیص

    def test_revoke_without_access_writes_nothing(self):
        """«کارِ انجام‌نشده سطرِ تاریخچه نمی‌سازد؛ وگرنه تاریخچه بی‌مصرف می‌شود.»"""
        self.assertEqual(access.revoke(self._member()), None)
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_manager_auto_grant_is_audited(self):
        """«مسیرِ سیگنال = اعطای پنهانِ ``*``؛ حالا سطر دارد.»"""
        member = self._member(role=Role.MANAGER)

        rows = self._rows(member)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.company, self.company)
        self.assertIsNone(row.user)               # کسی تخصیص نداده؛ خودکار بوده
        self.assertEqual(row.new_data['permissions'], [access.ALL])
        self.assertTrue(row.new_data['role_created'])
        self.assertTrue(row.new_data['via'].startswith('signal'))
        self.assertEqual(row.action, AuditLog.Action.PERMISSION_CHANGE)

    def test_signal_uses_membership_approver_as_actor(self):
        """«نزدیک‌ترین پاسخِ مسئول، نه دروغ‌گفتن»: تأییدکنندهٔ عضویت ثبت می‌شود."""
        member = CompanyMember.objects.create(user=self.user, company=self.company,
                                              role=Role.MANAGER, approved_by=self.boss)
        self.assertEqual(self._rows(member)[0].user, self.boss)

    def test_idempotent_recheck_writes_nothing_more(self):
        member = self._member(role=Role.MANAGER)
        before = AuditLog.objects.count()
        access.ensure_manager_access(member)
        self.assertEqual(AuditLog.objects.count(), before)

    def test_manual_role_change_then_recheck_is_silent(self):
        member = self._member(role=Role.MANAGER)
        acc = member.ledger_access
        acc.role = self.role
        acc.save(update_fields=['role'])
        before = AuditLog.objects.count()

        access.ensure_manager_access(member)

        self.assertEqual(AuditLog.objects.count(), before)   # چیزی عوض نشد
        acc.refresh_from_db()
        self.assertEqual(acc.role_id, self.role.pk)

    def test_audit_failure_rolls_back_the_grant(self):
        """«fail-closed»: اگر سطرِ تاریخچه نوشته نشود، مجوز هم داده نمی‌شود."""
        member = self._member()
        with patch('ledger.services.access.log_event',
                   side_effect=RuntimeError('audit down')):
            with self.assertRaises(RuntimeError):
                access.grant(member, self.role, assigned_by=self.boss)

        self.assertFalse(MemberAccess.objects.filter(member=member).exists())
        self.assertEqual(access.perms_of(self.user, self.company), [])

    def test_audit_failure_rolls_back_the_auto_grant(self):
        """«همان قاعده در مسیرِ سیگنال»: بی‌تاریخچه ⇒ بی‌دسترسی (جهتِ امن)."""
        with patch('ledger.services.access.log_event',
                   side_effect=RuntimeError('audit down')):
            with self.assertRaises(RuntimeError):
                self._member(role=Role.MANAGER)

        member = CompanyMember.objects.order_by('-pk').first()
        self.assertIsNotNone(member)
        self.assertFalse(MemberAccess.objects.filter(member=member).exists())
        self.assertEqual(access.perms_of(self.user, self.company), [])
