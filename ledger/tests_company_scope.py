# -*- coding: utf-8 -*-
"""«شرکت فعالِ حسابداری» باید همان «شرکت فعالِ پلتفرم» باشد.

باگی که این فایل قفلش می‌کند
---------------------------
ماژول حسابداری پیش از این سوییچر شرکت را نمی‌دید و شرکت را از «اولین عضویتِ
فعال بر اساس ``pk``» حل می‌کرد. نتیجه‌اش این بود که کاربری که در CRM از شرکت
«الف» به «ب» سوییچ کرده بود، در ``/panel/accounting/`` بی‌هیچ خطایی *دفاتر
«الف»* را می‌دید. عددِ اشتباهِ شرکتِ دیگر از خطا خطرناک‌تر است، پس قاعده
سمت سرور قفل شده (``ledger.views._resolve_company``) و این فایل دو لایه را
می‌سنجد:

۱. قاعدهٔ حل شرکت — شرکتِ فعالِ سشن به شرطیکه عضویتش فعال باشد.
۲. خودِ سوییچر در هدرِ پنل حسابداری — رندر می‌شود و عوض‌کردنش واقعاً دفاتر را
   عوض می‌کند، نه فقط منو را.
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from ledger.models import Account, AccountRole, FiscalYear, MemberAccess
from ledger.views import _resolve_company

User = get_user_model()
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)


# ----------------------------------------------------------------- زیرساخت
class _ScopeBase(TestCase):
    """دو شرکت با کدینگ هم‌کد، و کاربری که عضو *هر دو* است."""

    def setUp(self):
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True, is_staff=True)
        self.co_a = Company.objects.create(name='شرکت الف')
        self.co_b = Company.objects.create(name='شرکت ب')
        for co in (self.co_a, self.co_b):
            FiscalYear.objects.create(company=co, name='۱۴۰۴',
                                      start_date=FY_START, end_date=FY_END,
                                      is_active=True)
        # کد یکسان و نام متمایز: نشتی دادهٔ شرکت دیگر باید در تست دیده شود.
        self._account(self.co_a, '1102', 'بانک الف')
        self._account(self.co_b, '1102', 'بانک ب')
        self._account(self.co_a, '4101', 'فروش الف', Account.Type.INCOME)
        self._account(self.co_b, '4101', 'فروش ب', Account.Type.INCOME)

        # عضو «الف» مدیر است (بدون نیاز به نقش مالی) و «ب» کارمند با مجوز.
        self.member_a = self._member('dual', self.co_a, role=Role.MANAGER)
        self.member_b = CompanyMember.objects.create(
            user=self.member_a.user, company=self.co_b,
            role=Role.EMPLOYEE, status=Status.ACTIVE)
        self._grant(self.member_b, ['voucher.view', 'account.view'])

    # -- سازنده‌ها
    def _account(self, company, code, name, atype=Account.Type.ASSET):
        nature = (Account.Nature.CREDIT if atype in (Account.Type.INCOME,
                                                     Account.Type.EQUITY,
                                                     Account.Type.LIABILITY)
                  else Account.Nature.DEBIT)
        return Account.objects.create(company=company, code=code, name=name,
                                      type=atype, nature=nature)

    def _member(self, username, company, role=Role.EMPLOYEE, status=Status.ACTIVE):
        user = User.objects.create_user(username=username, password='x12345!')
        return CompanyMember.objects.create(user=user, company=company,
                                            role=role, status=status)

    def _grant(self, member, perms):
        role, _ = AccountRole.objects.get_or_create(
            company=member.company, name=f'نقش تست {member.company_id}',
            defaults={'permissions': list(perms)})
        return MemberAccess.objects.create(member=member, role=role)

    def _login(self, user):
        self.client.login(username=user.username, password='x12345!')

    # -- ابزار سوییچر
    @staticmethod
    def _form_for(body, company):
        """تگ ``<form>``ِ سوییچرِ یک شرکت (برای سنجیدن ``is-active``)."""
        needle = f'switch-company/{company.pk}/'
        i = body.index(needle)
        return body[body.rfind('<form', 0, i):body.index('</form>', i)]


class ResolveCompanyTests(_ScopeBase):
    """قاعدهٔ ``_resolve_company`` — سمت سرور، بدون مرورگر."""

    def _req(self, **attrs):
        req = RequestFactory().get('/panel/accounting/')
        for k, v in attrs.items():
            setattr(req, k, v)
        return req

    def test_member_sees_the_company_the_switcher_chose(self):
        req = self._req(user=self.member_a.user, active_company=self.co_b)
        self.assertEqual(_resolve_company(req, req.user), self.co_b)

    def test_active_company_outside_memberships_is_ignored(self):
        """سشنِ دست‌کاری‌شده نباید کاربر را به دفتر شرکت دیگر ببرد."""
        only_a = self._member('only_a', self.co_a)
        req = self._req(user=only_a.user, active_company=self.co_b)
        self.assertEqual(_resolve_company(req, req.user), self.co_a)

    def test_blocked_membership_does_not_rescue_a_stale_session(self):
        member = self._member('blocked', self.co_b, status=Status.BLOCKED)
        req = self._req(user=member.user, active_company=self.co_b)
        self.assertIsNone(_resolve_company(req, req.user))

    def test_without_active_company_falls_back_to_first_membership(self):
        """وقتی میدل‌ور شرکت فعال نگذاشته (مثلاً در تست/اسکریپت)."""
        req = self._req(user=self.member_a.user)
        self.assertEqual(_resolve_company(req, req.user), self.co_a)

    def test_superuser_company_param_wins_and_session_is_ignored(self):
        """سوییچر برای سوپرکاربر رندر نمی‌شود؛ ``?company=`` راهِ اوست."""
        req = RequestFactory().get('/panel/accounting/', {'company': self.co_b.pk})
        req.user = self.root
        req.active_company = self.co_b          # سشنِ کهنه
        self.assertEqual(_resolve_company(req, req.user), self.co_b)

        plain = self._req(user=self.root, active_company=self.co_b)
        self.assertEqual(_resolve_company(plain, self.root), self.co_a)


class PanelSwitcherTests(_ScopeBase):
    """سوییچرِ هدرِ پنل حسابداری باید واقعاً دفاتر را عوض کند."""

    def test_switcher_lists_every_membership_and_marks_the_active_one(self):
        self._login(self.member_a.user)
        body = self.client.get(reverse('ledger:panel_dashboard')).content.decode()
        self.assertIn('شرکت الف', body)
        self.assertIn('شرکت ب', body)
        self.assertIn('is-active', self._form_for(body, self.co_a))
        self.assertNotIn('is-active', self._form_for(body, self.co_b))

    def test_single_company_member_cannot_switch_to_the_other(self):
        only_a = self._member('only_a', self.co_a)
        self._grant(only_a, ['voucher.view'])
        self._login(only_a.user)
        body = self.client.get(reverse('ledger:panel_dashboard')).content.decode()
        self.assertIn(f'switch-company/{self.co_a.pk}/', body)
        self.assertNotIn(f'switch-company/{self.co_b.pk}/', body)

    def test_switching_changes_the_ledger_not_only_the_menu(self):
        self._login(self.member_a.user)
        r = self.client.post(reverse('switch_company', args=[self.co_b.pk]),
                             {'next': reverse('ledger:panel_accounts')})
        self.assertRedirects(r, reverse('ledger:panel_accounts'),
                             fetch_redirect_response=False)

        ctx = self.client.get(reverse('ledger:panel_dashboard')).context
        self.assertEqual(ctx['company'], self.co_b)

        body = self.client.get(reverse('ledger:panel_accounts')).content.decode()
        self.assertIn('بانک ب', body)
        self.assertNotIn('بانک الف', body)

    def test_switch_keeps_query_and_page(self):
        self._login(self.member_a.user)
        target = f"{reverse('ledger:panel_parties')}?q=%D9%85%D8%B4%D8%AA%D8%B1"
        r = self.client.post(reverse('switch_company', args=[self.co_b.pk]),
                             {'next': target})
        self.assertRedirects(r, target, fetch_redirect_response=False)

    def test_session_company_without_membership_falls_back(self):
        """حتی اگر کسی سشن را دست‌کاری کند، دفترِ شرکتِ دیگر باز نمی‌شود."""
        only_a = self._member('only_a', self.co_a)
        # بدون نقش مالی هیچ‌وقت به داشبورد راه پیدا نمی‌کند؛ grant لازم است تا
        # خودِ تست به «انتخاب شرکت» برسد و نه به دیوارِ دسترسی.
        self._grant(only_a, ['voucher.view'])
        self._login(only_a.user)
        session = self.client.session
        session['active_company_id'] = self.co_b.pk
        session.save()

        ctx = self.client.get(reverse('ledger:panel_dashboard')).context
        self.assertEqual(ctx['company'], self.co_a)

    def test_superuser_has_no_switcher(self):
        self._login(self.root)
        body = self.client.get(reverse('ledger:panel_dashboard')).content.decode()
        self.assertNotIn('switch-company/', body)
