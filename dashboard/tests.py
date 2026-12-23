# -*- coding: utf-8 -*-
"""رگرسیون: منوی حسابداری هرگز نباید در منوی اصلی CRM دیده شود.

قاعدهٔ محصول: آیتم‌های حسابداری (گزارش‌های مالی، اسناد، سال مالی، خزانه،
چک‌ها) فقط و فقط از «پنل مستقل حسابداری» (``/ledger/panel/``) و از طریق
سایدبار «پنل مدیریت» باز می‌شوند. حتی اگر کاربر مجوزهای کامل حسابداری
داشته باشد، nav بالای CRM نباید این آیتم‌ها را نشان دهد.

اجرا:  python manage.py test dashboard -v 2
"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from ledger.models import AccountRole, MemberAccess

User = get_user_model()
PASSWORD = 'Sup3r-Secret!2026'

ACCOUNTING_LABELS = ('گزارش\u200cهای مالی', 'اسناد حسابداری', 'سال مالی',
                     'خزانه', 'چک\u200cها')
CORE_LABELS = ('داشبورد', 'مشتریان', 'شرکت\u200cها', 'معاملات', 'وظایف')


def nav_html_of(resp):
    """فقط بخش ``<nav>`` بالای صفحه — ویجت‌های داشبورد ممکن است کلمهٔ
    «چک» داشته باشند ولی آن‌ها منو نیستند."""
    html = resp.content.decode()
    assert '<nav class="nav-pills"' in html, 'منوی اصلی در صفحه پیدا نشد'
    start = html.index('<nav class="nav-pills"')
    end = html.index('</nav>', start)
    return html[start:end]


class AccountingNotInCrmNavTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='شرکت الف')

    def _login_member(self, username, perms=(), role=Role.EMPLOYEE):
        user = User.objects.create_user(username=username, password=PASSWORD)
        member = CompanyMember.objects.create(user=user, company=self.company,
                                              role=role, status=Status.ACTIVE)
        if perms:
            acct_role = AccountRole.objects.create(
                company=self.company, name='نقش تست', permissions=list(perms))
            MemberAccess.objects.create(member=member, role=acct_role)
        self.client.force_login(user)
        return user

    def test_plain_member_sees_only_crm_items(self):
        self._login_member('nav.plain')
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        nav = nav_html_of(resp)
        for label in CORE_LABELS:
            self.assertIn(label, nav)
        for label in ACCOUNTING_LABELS:
            self.assertNotIn(label, nav)

    def test_accounting_permissions_do_not_add_crm_pills(self):
        # دردِ اصلی کاربر: مجوز حسابداری نباید منوی CRM را پر کند.
        self._login_member('nav.acct', perms=('voucher.view', 'fiscal.view',
                                              'treasury.view', 'cheque.view',
                                              'report.view'))
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        nav = nav_html_of(resp)
        for label in ACCOUNTING_LABELS:
            self.assertNotIn(label, nav)

    def test_manager_sees_no_accounting_pills(self):
        self._login_member('nav.mgr', role=Role.MANAGER)
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        nav = nav_html_of(resp)
        for label in ACCOUNTING_LABELS:
            self.assertNotIn(label, nav)

    def test_accounting_panel_still_renders_via_its_own_url(self):
        # ورودیِ حسابداری همان آدرس مستقل پنل است، نه منوی CRM.
        self._login_member('nav.panel', role=Role.MANAGER)
        resp = self.client.get('/ledger/panel/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        for marker in ('داشبورد حسابداری', 'دفتر روزنامه', 'چک\u200cها'):
            self.assertIn(marker, html)
