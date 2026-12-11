# -*- coding: utf-8 -*-
"""تست‌های معماری جدید: کد اختصاصیِ سطح-کاربر، عضویت چندشرکتی، سوییچ شرکت
و تفکیک داده با تنانت.

اجرا:  python manage.py test accounts -v 2
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import CODE_ALPHABET, CODE_LENGTH, CompanyMember, Role, Status
from accounts.scoping import (
    assignable_members, can_manage_deal, can_manage_member, can_manage_task,
    is_manager, scoped_deals, scoped_members, scoped_tasks, visible_deals,
)
from companies.models import Company
from deals.models import Deal
from tasks.models import Task

PASSWORD = 'Sup3r-Secret!2026'


def make_company(name, owner=None):
    return Company.objects.create(name=name, owner=owner)


def make_user(username, is_superuser=False):
    """کاربر + پروفایل + کد اختصاصی (سیگنال post_save این کار را می‌کند)."""
    return User.objects.create_user(username=username, password=PASSWORD,
                                    is_superuser=is_superuser)


def add_member(user, company, role=Role.EMPLOYEE, status=Status.ACTIVE):
    return CompanyMember.objects.create(user=user, company=company, role=role, status=status)


class RegistrationTests(TestCase):
    """ثبت‌نام بدون هیچ خبری از شرکت‌ها + کد اختصاصی سطح-کاربر."""

    def test_register_without_company_fields(self):
        resp = self.client.post(reverse('register'), {
            'username': 'ali.new', 'password1': PASSWORD, 'password2': PASSWORD,
            'first_name': 'علی', 'last_name': 'رضایی', 'phone': '09120000000',
        })
        self.assertRedirects(resp, reverse('pending'))
        user = User.objects.get(username='ali.new')
        profile = user.profile
        self.assertIsNotNone(profile.join_code)
        self.assertEqual(len(profile.join_code), CODE_LENGTH)
        self.assertEqual(profile.phone, '09120000000')
        # هیچ فیلد شرکت/نقشی در فرم ثبت‌نام وجود ندارد (حریم خصوصی شرکت‌ها)
        from accounts.forms import RegistrationForm
        form = RegistrationForm()
        for field in ('company', 'company_name', 'role', 'department', 'position'):
            self.assertNotIn(field, form.fields)
        # کاربر هنوز عضو هیچ شرکتی نیست
        self.assertFalse(CompanyMember.objects.filter(user=user).exists())

    def test_codes_unique_and_unambiguous(self):
        users = [make_user(f'u{i}') for i in range(6)]
        codes = [u.profile.join_code for u in users]
        self.assertEqual(len(codes), len(set(codes)), 'کد تکراری تولید شده')
        for code in codes:
            self.assertFalse(set(code) & set('OIL01'), f'کد مبهم: {code}')

    def test_superuser_gets_no_join_code(self):
        root = make_user('root', is_superuser=True)
        self.assertIsNone(root.profile.join_code)


class PendingAndCompanyCreationTests(TestCase):
    """صفحهٔ انتظار: کد اختصاصی + ساخت شرکت به‌جای «انتظار تأیید»."""

    def setUp(self):
        self.user = make_user('newbie')

    def test_pending_shows_code_and_company_form(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('pending'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['profile'].join_code, self.user.profile.join_code)

    def test_pending_redirects_superuser_to_panel(self):
        root = make_user('root', is_superuser=True)
        self.client.force_login(root)
        self.assertRedirects(self.client.get(reverse('pending')), reverse('panel:dashboard'))

    def test_pending_redirects_active_member_to_dashboard(self):
        add_member(self.user, make_company('شرکت آ'))
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('pending')), reverse('dashboard'))

    def test_create_company_from_pending(self):
        self.client.force_login(self.user)
        resp = self.client.post(reverse('create_company'), {
            'name': 'شرکت نو', 'industry': 'فناوری', 'city': 'تهران',
        })
        self.assertRedirects(resp, reverse('panel:dashboard'))
        company = Company.objects.get(name='شرکت نو')
        self.assertEqual(company.owner, self.user)
        membership = CompanyMember.objects.get(user=self.user, company=company)
        self.assertEqual(membership.role, Role.MANAGER)
        self.assertEqual(membership.status, Status.ACTIVE)
        self.assertEqual(self.client.session['active_company_id'], company.pk)

    def test_duplicate_company_name_rejected(self):
        make_company('تکراری')
        self.client.force_login(self.user)
        resp = self.client.post(reverse('create_company'), {'name': 'تکراری'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('name', resp.context['form'].errors)
        self.assertEqual(Company.objects.filter(name='تکراری').count(), 1)


class MiddlewareTests(TestCase):
    """میدل‌ور شرکت فعال: پیش‌فرض، مسدودسازی بی‌عضویت‌ها و سوپرکاربر."""

    def setUp(self):
        self.company_a = make_company('شرکت آ')
        self.company_b = make_company('شرکت ب')

    def test_memberless_user_blocked_to_pending(self):
        user = make_user('lost')
        self.client.force_login(user)
        resp = self.client.get(reverse('dashboard'))
        self.assertRedirects(resp, reverse('pending'), target_status_code=200)
        self.assertEqual(self.client.get(reverse('pending')).status_code, 200)
        self.assertEqual(self.client.get(reverse('create_company')).status_code, 200)

    def test_manager_defaults_to_managed_company(self):
        manager = make_user('boss')
        add_member(manager, self.company_b, role=Role.MANAGER)   # مدیر در ب
        add_member(manager, self.company_a, role=Role.EMPLOYEE)  # کارمند در آ
        self.client.force_login(manager)
        resp = self.client.get(reverse('dashboard'))
        self.assertEqual(resp.status_code, 200)
        # پیش‌فرض: شرکتی که کاربر در آن مدیر است
        self.assertEqual(resp.wsgi_request.active_company, self.company_b)
        self.assertTrue(resp.wsgi_request.active_membership.is_manager)

    def test_superuser_unrestricted(self):
        root = make_user('root', is_superuser=True)
        add_member(root, self.company_a)  # حتی با عضویت، سوپرکاربر محدود نمی‌شود
        self.client.force_login(root)
        resp = self.client.get(reverse('panel:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.wsgi_request.active_company)


class SwitchCompanyTests(TestCase):
    """سوییچ شرکت از منوی هدر: فقط عضویت‌های فعال + جلوی open redirect."""

    def setUp(self):
        self.company_a = make_company('شرکت آ')
        self.company_b = make_company('شرکت ب')
        self.user = make_user('multi')
        self.mem_a = add_member(self.user, self.company_a, role=Role.EMPLOYEE)
        self.mem_b = add_member(self.user, self.company_b, role=Role.MANAGER)

    def test_switch_between_active_memberships(self):
        self.client.force_login(self.user)
        self.client.get(reverse('dashboard'))  # میدل‌ور session را مقدار می‌دهد
        # پیش‌فرض = شرکتی که مدیرش است
        self.assertEqual(self.client.session['active_company_id'], self.company_b.pk)
        resp = self.client.post(reverse('switch_company', args=[self.company_a.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.session['active_company_id'], self.company_a.pk)
        membership = self.client.get(reverse('dashboard')).wsgi_request.active_membership
        self.assertEqual(membership.pk, self.mem_a.pk)

    def test_switch_persists_across_requests(self):
        self.client.force_login(self.user)
        self.client.post(reverse('switch_company', args=[self.company_a.pk]))
        for url in (reverse('dashboard'), reverse('deals:board')):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.wsgi_request.active_company, self.company_a)

    def test_cannot_switch_to_foreign_company(self):
        other = make_company('شرکت بیگانه')
        self.client.force_login(self.user)
        resp = self.client.post(reverse('switch_company', args=[other.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_cannot_switch_to_blocked_membership(self):
        self.mem_a.status = Status.BLOCKED
        self.mem_a.save(update_fields=['status'])
        self.client.force_login(self.user)
        resp = self.client.post(reverse('switch_company', args=[self.company_a.pk]))
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(self.client.session['active_company_id'], self.company_b.pk)

    def test_next_must_be_internal(self):
        self.client.force_login(self.user)
        resp = self.client.post(reverse('switch_company', args=[self.company_a.pk]),
                                {'next': '/panel/team/'})
        self.assertIn('/panel/team/', resp['Location'])
        resp = self.client.post(reverse('switch_company', args=[self.company_b.pk]),
                                {'next': '//evil.example.com'})
        self.assertIn(reverse('dashboard'), resp['Location'])

    def test_referer_fallback_with_query(self):
        """رگرسیون: urlsplit خروجی get_full_path ندارد — قبلاً ۵۰۰ می‌داد."""
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('switch_company', args=[self.company_a.pk]),
            HTTP_REFERER='http://testserver/panel/team/?page=2&q=%D8%AA%D8%B3%D8%AA',
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/panel/team/?page=2&q=%D8%AA%D8%B3%D8%AA', resp['Location'])

    def test_referer_external_is_ignored(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('switch_company', args=[self.company_a.pk]),
            HTTP_REFERER='http://evil.example.com/phish',
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('dashboard'), resp['Location'])

    def test_manager_stays_on_same_page_when_switching(self):
        """مدیرِ چند شرکت: سوییچ در هر صفحه‌ای → همان صفحه، فقط دیتا عوض می‌شود."""
        # user در آ کارمند و در ب مدیر است؛ از صفحهٔ تیم در ب، به آ سوییچ می‌کنیم
        self.client.force_login(self.user)
        team_url = reverse('panel:team')
        resp = self.client.post(
            reverse('switch_company', args=[self.company_a.pk]),
            {'next': team_url},
            HTTP_REFERER=f'http://testserver{team_url}',
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.session['active_company_id'], self.company_a.pk)
        self.assertIn(team_url, resp['Location'])


class RolePerCompanyTests(TestCase):
    """نقش «به‌ازای شرکت» است: در آ کارمند، در ب مدیر."""

    def setUp(self):
        self.company_a = make_company('شرکت آ')
        self.company_b = make_company('شرکت ب')
        self.user = make_user('hybrid')
        add_member(self.user, self.company_a, role=Role.EMPLOYEE)
        add_member(self.user, self.company_b, role=Role.MANAGER)

    def test_panel_access_depends_on_active_company(self):
        self.client.force_login(self.user)
        # پیش‌فرض فعال = ب (مدیر) → پنل باز است
        self.assertEqual(self.client.get(reverse('panel:dashboard')).status_code, 200)
        # سوییچ به آ (کارمند) → پنل به داشبورد ریدایرکت می‌شود
        self.client.post(reverse('switch_company', args=[self.company_a.pk]))
        resp = self.client.get(reverse('panel:dashboard'))
        self.assertRedirects(resp, reverse('dashboard'), target_status_code=200)

    def test_is_manager_per_company(self):
        self.assertFalse(is_manager(self.user, self.company_a))
        self.assertTrue(is_manager(self.user, self.company_b))
        self.assertTrue(is_manager(self.user))  # مدیرِ جایی هستم


class ScopingTests(TestCase):
    """تفکیک داده با تنانت + استخر مشترک + گاردهای دسترسی."""

    def setUp(self):
        self.company_a = make_company('شرکت آ')
        self.company_b = make_company('شرکت ب')
        self.manager_a = make_user('manager.a')
        add_member(self.manager_a, self.company_a, role=Role.MANAGER)
        self.manager_b = make_user('manager.b')
        add_member(self.manager_b, self.company_b, role=Role.MANAGER)
        self.emp_a = make_user('emp.a')
        self.mem_emp_a = add_member(self.emp_a, self.company_a)
        self.emp_both = make_user('emp.both')
        add_member(self.emp_both, self.company_a)
        add_member(self.emp_both, self.company_b)
        self.root = make_user('root', is_superuser=True)

        self.deal_a = Deal.objects.create(title='کارتابل آ', tenant=self.company_a,
                                          owner=self.emp_a, value=100)
        self.deal_b = Deal.objects.create(title='کارتابل ب', tenant=self.company_b,
                                          owner=self.emp_both, value=200)
        self.deal_shared = Deal.objects.create(title='استخر مشترک', value=50)
        self.task_a = Task.objects.create(title='وظیفه آ', tenant=self.company_a,
                                          assignee=self.emp_a)
        self.task_b = Task.objects.create(title='وظیفه ب', tenant=self.company_b,
                                          assignee=self.emp_both)
        self.task_shared = Task.objects.create(title='وظیفه مشترک')

    def test_scoped_deals_strict_isolation(self):
        # ایزولیشن سخت: ردیف بی‌تنانت (دادهٔ قدیمی) فقط سوپرکاربر می‌بیند،
        # نه در بستر شرکت آ و نه ب.
        mine = set(scoped_deals(self.company_a))
        self.assertIn(self.deal_a, mine)
        self.assertNotIn(self.deal_shared, mine)
        self.assertNotIn(self.deal_b, mine)
        self.assertEqual(set(scoped_deals(None)), {self.deal_a, self.deal_b, self.deal_shared})

    def test_scoped_tasks_same_logic(self):
        mine = set(scoped_tasks(self.company_a))
        self.assertIn(self.task_a, mine)
        self.assertNotIn(self.task_shared, mine)  # بی‌تنانت → فقط سوپرکاربر
        self.assertNotIn(self.task_b, mine)

    def test_scoped_members_per_company(self):
        names_a = {m.user.username for m in scoped_members(self.company_a)}
        self.assertEqual(names_a, {'manager.a', 'emp.a', 'emp.both'})
        self.assertEqual(scoped_members(None).count(), 5)

    def test_visible_deals_employee_scoped(self):
        mine = set(visible_deals(self.emp_a, self.company_a))
        self.assertIn(self.deal_a, mine)
        self.assertNotIn(self.deal_shared, mine)  # بی‌تنانت → فقط سوپرکاربر
        self.assertNotIn(self.deal_b, mine)

    def test_visible_deals_manager_sees_company(self):
        self.assertEqual(set(visible_deals(self.manager_a, self.company_a)),
                         set(scoped_deals(self.company_a)))

    def test_can_manage_deal(self):
        self.assertTrue(can_manage_deal(self.manager_a, self.deal_a, self.company_a))
        # تنانت دیگر → مدیر شرکت آ حق ندارد
        self.assertFalse(can_manage_deal(self.manager_a, self.deal_b, self.company_a))
        self.assertTrue(can_manage_deal(self.emp_a, self.deal_a, self.company_a))  # کارت خودش
        other = Deal.objects.create(title='کارت دیگری', tenant=self.company_a,
                                    owner=self.emp_both)
        self.assertFalse(can_manage_deal(self.emp_a, other, self.company_a))
        self.assertTrue(can_manage_deal(self.root, self.deal_b, None))

    def test_can_manage_task_same_rules(self):
        self.assertTrue(can_manage_task(self.manager_a, self.task_a, self.company_a))
        self.assertFalse(can_manage_task(self.manager_a, self.task_b, self.company_a))
        self.assertTrue(can_manage_task(self.emp_a, self.task_a, self.company_a))

    def test_can_manage_member(self):
        self.assertTrue(can_manage_member(self.manager_a, self.mem_emp_a, self.company_a))
        self.assertFalse(can_manage_member(self.manager_a, self.mem_emp_a, self.company_b))
        self.assertTrue(can_manage_member(self.root, self.mem_emp_a, None))
        mem_both_b = CompanyMember.objects.get(user=self.emp_both, company=self.company_b)
        self.assertFalse(can_manage_member(self.manager_a, mem_both_b, self.company_a))

    def test_assignable_members_scoped(self):
        ids_a = {u.username for u in assignable_members(self.company_a)}
        self.assertEqual(ids_a, {'manager.a', 'emp.a', 'emp.both'})
        ids_all = {u.username for u in assignable_members(None)}
        self.assertEqual(ids_all, {'manager.a', 'manager.b', 'emp.a', 'emp.both', 'root'})

    def test_blocked_member_not_assignable(self):
        self.mem_emp_a.status = Status.BLOCKED
        self.mem_emp_a.save(update_fields=['status'])
        ids_a = {u.username for u in assignable_members(self.company_a)}
        self.assertNotIn('emp.a', ids_a)


class LoginRedirectTests(TestCase):
    """ورود: مدیر → پنل، عضو فعال → داشبورد، بی‌عضویت → انتظار."""

    def test_redirect_by_role(self):
        from accounts.views import redirect_by_role
        root = make_user('root', is_superuser=True)
        self.assertEqual(redirect_by_role(root), 'panel:dashboard')

        manager = make_user('boss')
        add_member(manager, make_company('شرکت ب'), role=Role.MANAGER)
        self.assertEqual(redirect_by_role(manager), 'panel:dashboard')

        emp = make_user('worker')
        add_member(emp, make_company('شرکت ج'))
        self.assertEqual(redirect_by_role(emp), 'dashboard')

        alone = make_user('alone')
        self.assertEqual(redirect_by_role(alone), 'pending')

    def test_login_lands_manager_on_panel(self):
        manager = make_user('boss2')
        add_member(manager, make_company('شرکت د'), role=Role.MANAGER)
        self.client.login(username='boss2', password=PASSWORD)
        self.assertEqual(self.client.get(reverse('panel:dashboard')).status_code, 200)
