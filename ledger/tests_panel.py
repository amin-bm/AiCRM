# -*- coding: utf-8 -*-
"""تست‌های «پنل مستقل حسابداری» (``ledger/views_panel.py``).

سه چیز اینجا سنجیده می‌شود:

۱. **دروازه** — «ورود به پنل حسابداری» واقعاً سمت سرور چک می‌شود، نه فقط در
   منو. کاربر بدون مجوز مالی، عضوِ مسدود و بی‌عضو هیچ‌کدام به داده نمی‌رسند.
۲. **قفل شرکت** — هیچ پارامتری در URL نمی‌تواند دادهٔ شرکت دیگر را نشان دهد؛
   ``?company=`` فقط برای سوپریوزر معنا دارد.
۳. **ورودی خراب کاربر** — نوع نامعتبر، تاریخ بد و ``?page=abc`` به‌جای ۵۰۰
   بی‌صدا نادیده گرفته می‌شوند.

چند تست، رگرسیونِ باگ‌های واقعی‌اند که حین ساخت پنل پیدا شد: شمارندهٔ چیپ‌ها
باید *قبل از* فیلتر نوع شمرده شود، فیلتر نقشِ شخص باید ``distinct`` بزند، و
«چکِ سررسید گذشته» باید با ``?today=`` قابل تست باشد.
"""
from datetime import date, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from ledger.models import (Account, AccountRole, AuditLog, Cheque, FiscalYear,
                           MemberAccess, Party, PartyRole)
from ledger.services.cheques import create_cheque
from ledger.services.vouchers import create_voucher, finalize_voucher
from ledger.views_panel import PAGE_SIZE, _panel_company

D = Decimal
User = get_user_model()
FY_START = date(2026, 3, 21)
FY_END = date(2027, 3, 20)


# ----------------------------------------------------------------- زیرساخت
class _PanelBase(TestCase):
    PANEL_URLS = ('ledger:panel_dashboard', 'ledger:panel_accounts',
                  'ledger:panel_parties', 'ledger:panel_audit')

    def setUp(self):
        self.root = User.objects.create_user(username='root', password='x12345!',
                                             is_superuser=True, is_staff=True)
        self.co = Company.objects.create(name='شرکت الف')
        self.other = Company.objects.create(name='شرکت ب')

        self.fy = FiscalYear.objects.create(company=self.co, name='۱۴۰۴',
                                            start_date=FY_START, end_date=FY_END,
                                            is_active=True)
        self.other_fy = FiscalYear.objects.create(company=self.other, name='۱۴۰۴',
                                                  start_date=FY_START,
                                                  end_date=FY_END, is_active=True)

        # کدینگ شرکت الف
        self.bank = self._account(self.co, '1102', 'بانک ملی', Account.Type.ASSET)
        self.cash = self._account(self.co, '1101', 'صندوق الف', Account.Type.ASSET)
        self.sales = self._account(self.co, '4101', 'فروش', Account.Type.INCOME,
                                   Account.Nature.CREDIT)
        self.expense = self._account(self.co, '5101', 'هزینه اداری',
                                     Account.Type.EXPENSE)
        self._account(self.co, '3101', 'سرمایه', Account.Type.EQUITY,
                      Account.Nature.CREDIT)
        self.inactive = self._account(self.co, '1109', 'حساب راکد',
                                      Account.Type.ASSET, is_active=False,
                                      is_postable=False)
        # شرکت ب: کد و نامِ مشابه، تا نشتی در تست دیده شود
        self._account(self.other, '1102', 'بانک ملی ب', Account.Type.ASSET)

        self.customer = self._party(self.co, 'مشتری الف', 'customer')
        self.supplier = self._party(self.co, 'فروشنده الف', 'supplier')
        self.other_party = self._party(self.other, 'مشتری ب', 'customer')

    # -- سازنده‌ها
    def _account(self, company, code, name, atype, nature=None, **kw):
        if nature is None:
            nature = (Account.Nature.CREDIT if atype in (Account.Type.INCOME,
                                                         Account.Type.EQUITY,
                                                         Account.Type.LIABILITY)
                      else Account.Nature.DEBIT)
        return Account.objects.create(company=company, code=code, name=name,
                                      type=atype, nature=nature, **kw)

    def _account_or_create(self, company, code, name, atype=None, nature=None):
        """حساب را بگیر یا بساز؛ فقط داخل سازنده‌ها.

        ``setUp`` عمداً فقط چهار حسابِ شرکتِ الف می‌سازد، چون شمارنده‌های
        تستِ کدینگ به آن‌ها قفل‌اند؛ حسابِ کمکیِ هلپر باید همین‌جا و به‌شکل
        lazy ساخته شود تا آن شمارنده‌ها نشکنند.
        """
        acc = Account.objects.filter(company=company, code=code).first()
        if acc is not None:
            return acc
        return self._account(company, code, name,
                             atype or Account.Type.ASSET, nature)

    def _set_created_at(self, log, when):
        """رکوردِ تاریخچه را به گذشته می‌برد.

        ``AuditLog`` فقط‌افزودنی است و ``objects.update()`` عمداً خطا می‌دهد؛
        پس تستِ بازهٔ تاریخ باید با SQL خام بنویسد، با همان قالبِ ذخیرهٔ
        دوجنگو در SQLite (UTC و ``YYYY-MM-DD HH:MM:SS.ffffff``).
        """
        stamp_dt = when if timezone.is_aware(when) else timezone.make_aware(when)
        stamp = stamp_dt.astimezone(dt_timezone.utc).strftime(
            '%Y-%m-%d %H:%M:%S.%f')
        with connection.cursor() as cur:
            cur.execute('UPDATE %s SET created_at = %%s WHERE id = %%s'
                        % AuditLog._meta.db_table, [stamp, log.pk])

    def _party(self, company, name, role_code, **kw):
        role, _ = PartyRole.objects.get_or_create(
            code=role_code,
            defaults={'name': dict(PartyRole.Code.choices)[role_code]})
        party = Party.objects.create(company=company, name=name, **kw)
        party.roles.add(role)
        return party

    def _member(self, name, company=None, *, role=Role.EMPLOYEE,
                perms=None, status=Status.ACTIVE):
        """کاربرِ عضوِ شرکت؛ با ``perms`` نقشِ مالی می‌گیرد، بدون آن هیچ دسترسی."""
        company = company or self.co
        user = User.objects.create_user(username=name, password='x12345!')
        member = CompanyMember.objects.create(user=user, company=company,
                                              role=role, status=status)
        if perms is not None:
            account_role = AccountRole.objects.create(company=company,
                                                      name=f'نقش-{name}',
                                                      permissions=list(perms))
            MemberAccess.objects.create(member=member, role=account_role)
        return user

    def _login(self, user):
        self.assertTrue(self.client.login(username=user.username, password='x12345!'))

    def _voucher(self, company, fy, amount='100000', debit=None, credit=None,
                 description='سند تست', finalize=True):
        # حساب‌ها باید از *همان شرکت* برداشته شوند: ``validate_lines`` حسابِ
        # شرکتِ دیگر را رد می‌کند و شرکتِ ب اصلاً کد ۴۱۰۱ را ندارد.
        debit = debit if debit is not None else self._account_or_create(
            company, '1102', 'بانک')
        credit = credit if credit is not None else self._account_or_create(
            company, '4101', 'فروش', Account.Type.INCOME, Account.Nature.CREDIT)
        voucher = create_voucher(
            company, self.root, fiscal_year=fy, date=date(2026, 4, 1),
            description=description,
            lines=[{'account': debit, 'debit': D(amount)},
                   {'account': credit, 'credit': D(amount)}])
        return finalize_voucher(voucher, self.root) if finalize else voucher

    def _cheque(self, company, due, direction=Cheque.Direction.RECEIVE, **kw):
        party = self.customer if company == self.co else self.other_party
        # ``resolve_counterpart`` حسابِ پیش‌فرضِ طرف را می‌خواهد و قلمِ نقدیِ
        # سندِ چک به ``cash_account`` نیاز دارد؛ هیچ‌کدام پیش‌فرضِ آماده ندارند.
        if party.default_account_id is None:
            party.default_account = self._account_or_create(
                company, '1299', 'حساب پیش‌فرض طرف')
            party.save(update_fields=['default_account'])
        kw.setdefault('cash_account',
                      self._account_or_create(company, '1298', 'اسناد چک'))
        kw.setdefault('cheque_no', f'C{Cheque.objects.count() + 1}')
        kw.setdefault('amount', D('5000000'))
        # ``create_cheque`` تاریخِ صدور را داخلِ سالِ مالیِ فعال می‌خواهد و
        # «۳۰ روز قبل از سررسید» می‌تواند بیرونِ سال بیفتد (سال از ۲۰۲۶/۳/۲۱
        # شروع می‌شود)؛ پس هرگز از ابتدای سال جلوتر نمی‌رویم.
        kw.setdefault('issue_date', max(FY_START, due - timedelta(days=30)))
        return create_cheque(company, self.root, direction=direction, party=party,
                             due_date=due, **kw)

    def _audit(self, company=None, user=None, action=AuditLog.Action.LOGIN,
               object_repr='رکورد نمونه', model_name='ledger.voucher'):
        return AuditLog.objects.create(
            company=company, user=user or self.root, action=action,
            model_name=model_name, object_repr=object_repr)

    # -- فراخوانی
    def get_panel(self, name, **params):
        return self.client.get(reverse(name), params or None)

    @staticmethod
    def rows(response):
        """ردیف‌های فهرستِ صفحه (``page_obj.object_list``)."""
        return list(response.context['page_obj'].object_list)


# ------------------------------------------------------------------ دروازه
class PanelGateTests(_PanelBase):
    def test_anonymous_redirected_to_login(self):
        for name in self.PANEL_URLS:
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 302, name)
            self.assertIn('/accounts/login/', r['Location'])

    def test_superuser_can_open_all_pages(self):
        self._login(self.root)
        for name in self.PANEL_URLS:
            self.assertEqual(self.get_panel(name).status_code, 200, name)

    def test_member_with_finance_perm_can_open_all_pages(self):
        self._login(self._member('accountant', perms=['voucher.view']))
        for name in self.PANEL_URLS:
            self.assertEqual(self.get_panel(name).status_code, 200, name)

    def test_company_manager_without_any_role_can_open(self):
        # مدیر شرکت خودش «ورود به پنل حسابداری» را دارد، حتی بدون تخصیص نقش.
        manager = self._member('manager', role=Role.MANAGER)
        self._login(manager)
        self.assertEqual(self.get_panel('ledger:panel_dashboard').status_code, 200)

    def test_member_without_permission_is_403(self):
        self._login(self._member('noperm', perms=[]))
        for name in self.PANEL_URLS:
            self.assertEqual(self.get_panel(name).status_code, 403, name)

    def test_member_with_only_crm_perms_is_403(self):
        self._login(self._member('crmonly', perms=['crm.lead.view', 'sale.order.view']))
        self.assertEqual(self.get_panel('ledger:panel_dashboard').status_code, 403)

    def test_member_without_assigned_role_is_403(self):
        self._login(self._member('norole'))  # عضو است ولی MemberAccess ندارد
        self.assertEqual(self.get_panel('ledger:panel_dashboard').status_code, 403)

    def test_blocked_member_never_reaches_panel(self):
        """عضوِ مسدود دو لایه دفاع دارد.

        لایهٔ اول میدل‌ور است: membership اکتیو ندارد پس به صفحهٔ انتظار می‌رود.
        لایهٔ دوم دروازهٔ خودِ پنل است؛ حتی اگر روزی میدل‌ور عوض شود،
        ``_panel_company`` باید مستقل از آن، PermissionDenied بدهد.
        """
        user = self._member('blocked', perms=['voucher.view'], status=Status.BLOCKED)
        self._login(user)
        r = self.get_panel('ledger:panel_dashboard')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/pending', r['Location'])

        request = RequestFactory().get('/ledger/panel/')
        request.user = user
        with self.assertRaises(PermissionDenied):
            _panel_company(request, user)

    def test_user_without_membership_goes_to_pending(self):
        # بی‌عضوی هم از لایهٔ میدل‌ور رد می‌شود؛ آنچه مهم است «نرسیدن به داده» است.
        self._login(User.objects.create_user(username='stranger', password='x12345!'))
        r = self.get_panel('ledger:panel_dashboard')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/pending', r['Location'])

    def test_gate_is_server_side_not_only_in_menu(self):
        """دروازه در ``_panel_company`` است، نه در منو؛ مستقیم صدا زده می‌شود."""
        noperm = self._member('noperm2', perms=[])
        request = RequestFactory().get('/ledger/panel/')
        request.user = noperm
        with self.assertRaises(PermissionDenied):
            _panel_company(request, noperm)

    def test_pages_are_read_only(self):
        # پنل فقط‌خواندنی است؛ نوشتن‌ها همان مسیرهای قدیمی ``views.py`` می‌مانند.
        self._login(self.root)
        for name in self.PANEL_URLS:
            # ``client.post`` خودش ``HttpResponse`` می‌دهد نه کدِ وضعیت؛
            # مقایسهٔ مستقیم با ``405`` همیشه رد می‌شود.
            self.assertEqual(self.client.post(reverse(name), {}).status_code,
                             405, name)


# ------------------------------------------------------------- قفل شرکت
class PanelIsolationTests(_PanelBase):
    def test_non_superuser_cannot_switch_company(self):
        """``?company=`` برای غیرسوپریوزر بی‌اثر است؛ وگرنه هر عضوی با یک
        کلیک به دفتر دیگری می‌رفت."""
        self._login(self._member('acc', perms=['voucher.view']))
        r = self.get_panel('ledger:panel_accounts', company=self.other.pk)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['company'], self.co)
        self.assertNotIn('بانک ملی ب', r.content.decode())

    def test_superuser_company_param_switches_company(self):
        self._login(self.root)
        r = self.get_panel('ledger:panel_accounts', company=self.other.pk)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['company'], self.other)
        self.assertIn('بانک ملی ب', r.content.decode())

    def test_superuser_bad_company_param_falls_back(self):
        self._login(self.root)
        for bad in ('abc', '', '99999', '-1'):
            r = self.get_panel('ledger:panel_dashboard', company=bad)
            self.assertEqual(r.status_code, 200, bad)
            self.assertEqual(r.context['company'], self.co, bad)

    def test_member_of_other_company_sees_only_their_own(self):
        self._login(self._member('b_acc', company=self.other, perms=['voucher.view']))
        r = self.get_panel('ledger:panel_accounts')
        self.assertEqual(r.context['company'], self.other)
        body = r.content.decode()
        self.assertIn('بانک ملی ب', body)
        self.assertNotIn('صندوق الف', body)   # حسابِ شرکت الف

    def test_role_filter_only_lists_roles_used_by_this_company(self):
        """``PartyRole`` سراسری است؛ چک‌باکس فیلتر نباید نقشِ شخصِ شرکت دیگر را
        پیشنهاد بدهد."""
        self._login(self.root)
        r = self.get_panel('ledger:panel_parties')
        # ترتیبِ ``roles`` به کدینگِ ویو بند است، نه به این تست؛ آنچه سنجیده
        # می‌شود این است که نقشِ شخصِ شرکتِ دیگر *اصلاً* پیشنهاد نشود.
        self.assertEqual(sorted(p.pk for p in r.context['roles']),
                         sorted([self.customer.roles.get().pk,
                                 self.supplier.roles.get().pk]))

    def test_role_filter_does_not_advertise_unused_roles(self):
        # «نماینده» را هیچ‌کس استفاده نمی‌کند؛ پس در فیلترِ این شرکت نمی‌آید.
        self._party(self.other, 'نماینده ب', PartyRole.Code.OTHER)
        self._login(self.root)
        r = self.get_panel('ledger:panel_parties')
        self.assertEqual(len(r.context['roles']), 2)

    def test_audit_page_excludes_other_company_and_global_events(self):
        mine = self._audit(company=self.co, object_repr='سند الف')
        theirs = self._audit(company=self.other, object_repr='سند ب')
        global_row = self._audit(company=None, object_repr='رخداد سراسری')
        self._login(self.root)
        body = self.get_panel('ledger:panel_audit').content.decode()
        self.assertIn('سند الف', body)
        self.assertNotIn('سند ب', body)
        self.assertNotIn('رخداد سراسری', body)

        shown = {row.pk for row in self.rows(self.get_panel('ledger:panel_audit'))}
        self.assertIn(mine.pk, shown)
        self.assertNotIn(theirs.pk, shown)
        self.assertNotIn(global_row.pk, shown)

    def test_cheque_and_voucher_of_other_company_are_invisible(self):
        self._voucher(self.other, self.other_fy, description='سند شرکت ب')
        self._cheque(self.other, date(2026, 5, 1))
        self._login(self.root)
        ctx = self.get_panel('ledger:panel_dashboard').context
        self.assertNotIn('سند شرکت ب', str(list(ctx['recent_vouchers'])))
        self.assertIsNone(ctx['cheques_receive'])


# ---------------------------------------------------------------- داشبورد
class PanelDashboardTests(_PanelBase):
    def test_counts(self):
        self._voucher(self.co, self.fy, description='سند نهایی')
        self._voucher(self.co, self.fy, description='سند پیش‌نویس', finalize=False)
        self._voucher(self.other, self.other_fy, description='سند شرکت ب')
        self._login(self.root)
        ctx = self.get_panel('ledger:panel_dashboard').context
        self.assertEqual(ctx['stat_final_vouchers'], 1)
        self.assertEqual(ctx['stat_draft_vouchers'], 1)
        self.assertEqual(ctx['stat_parties'], 2)
        # حساب راکد شمرده نمی‌شود (غیرفعال و غیرقابل‌ثبت)
        self.assertEqual(ctx['stat_accounts'], 5)
        self.assertEqual(ctx['fiscal_year'], self.fy)

    def test_cash_balance_is_none_without_cash_accounts(self):
        # «نداشتنِ حسابِ نقد» باید واقعاً ساخته شود: ``setUp`` ۱۱۰۱/۱۱۰۲ را
        # می‌سازد و آن‌ها نقدِ *قابل‌ثبت‌اند*، پس باید راکدشان کرد.
        Account.objects.filter(company=self.co,
                               code__in=['1101', '1102']).update(
            is_active=False, is_postable=False)
        self._login(self.root)
        ctx = self.get_panel('ledger:panel_dashboard').context
        self.assertIsNone(ctx['cash_balance'])
        self.assertIsNone(ctx['cheques_receive'])
        self.assertIsNone(ctx['cheques_pay'])

    def test_cash_balance_uses_only_final_vouchers(self):
        self._voucher(self.co, self.fy, amount='100000', debit=self.cash)
        self._voucher(self.co, self.fy, amount='999000', debit=self.cash,
                      finalize=False)   # پیش‌نویس نباید در مانده بنشیند
        self._login(self.root)
        self.assertEqual(self.get_panel('ledger:panel_dashboard')
                         .context['cash_balance'], D('100000'))

    def test_cash_balance_is_debit_minus_credit(self):
        self._voucher(self.co, self.fy, amount='100000', debit=self.cash)
        # بدهکارِ این سند باید *غیرنقد* باشد: بانک (۱۱۰۲) خودش حسابِ نقد است
        # و اگر بدهکار شود، خروجِ نقد از صندوق خنثی می‌شود (۱۰۰۰۰۰ نه ۷۰۰۰۰).
        self._voucher(self.co, self.fy, amount='30000', credit=self.cash,
                      debit=self.expense)
        self._login(self.root)
        self.assertEqual(self.get_panel('ledger:panel_dashboard')
                         .context['cash_balance'], D('70000'))

    def test_overdue_cheques_use_today_param(self):
        self._cheque(self.co, date(2026, 4, 1))     # گذشته
        self._cheque(self.co, date(2026, 4, 20))    # همان روزِ «امروزِ» تست
        self._cheque(self.co, date(2026, 6, 10))    # آینده
        self._login(self.root)
        ctx = self.get_panel('ledger:panel_dashboard', today='2026-04-20').context
        self.assertEqual(ctx['overdue_cheques'], 1)
        self.assertEqual(ctx['cheques_receive']['n'], 3)

    def test_bad_today_param_falls_back_to_today(self):
        # تاریخِ خراب نباید ۵۰۰ بسازد؛ فقط به «امروز» برمی‌گردد.
        self._cheque(self.co, date(2026, 4, 1))
        self._login(self.root)
        for bad in ('', 'not-a-date', '20/04/2026'):
            r = self.get_panel('ledger:panel_dashboard', today=bad)
            self.assertEqual(r.status_code, 200, bad)

    def test_pending_cheques_split_by_direction(self):
        self._cheque(self.co, date(2026, 4, 10), direction=Cheque.Direction.RECEIVE)
        self._cheque(self.co, date(2026, 5, 10), direction=Cheque.Direction.RECEIVE)
        self._cheque(self.co, date(2026, 6, 10), direction=Cheque.Direction.PAY)
        self._login(self.root)
        ctx = self.get_panel('ledger:panel_dashboard').context
        self.assertEqual(ctx['cheques_receive']['n'], 2)
        self.assertEqual(ctx['cheques_receive']['total'], D('10000000'))
        self.assertEqual(ctx['cheques_pay']['n'], 1)

    def test_upcoming_cheques_sorted_and_scoped(self):
        for i, due in enumerate([date(2026, 8, 1), date(2026, 7, 1),
                                 date(2026, 9, 1)]):
            self._cheque(self.co, due, cheque_no=f'U{i}')
        self._login(self.root)
        upcoming = list(self.get_panel('ledger:panel_dashboard')
                        .context['upcoming_cheques'])
        self.assertEqual([c.due_date for c in upcoming],
                         [date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1)])

    def test_recent_vouchers_newest_first_and_scoped(self):
        self._voucher(self.co, self.fy, description='اول')
        self._voucher(self.co, self.fy, description='دوم')
        self._login(self.root)
        recent = list(self.get_panel('ledger:panel_dashboard')
                      .context['recent_vouchers'])
        self.assertEqual([v.description for v in recent], ['دوم', 'اول'])

    def test_dashboard_without_active_fiscal_year(self):
        self.fy.is_active = False
        self.fy.save(update_fields=['is_active'])
        self._login(self.root)
        r = self.get_panel('ledger:panel_dashboard')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['fiscal_year'])

    def test_permission_flags_drive_links_not_data(self):
        self._login(self._member('acc', perms=['voucher.view']))
        ctx = self.get_panel('ledger:panel_dashboard').context
        self.assertTrue(ctx['can_vouchers'])
        self.assertFalse(ctx['can_report'])
        self.assertFalse(ctx['can_cheques'])


# ------------------------------------------------------------- کدینگ
class PanelAccountsTests(_PanelBase):
    def test_search_by_code(self):
        self._login(self.root)
        r = self.get_panel('ledger:panel_accounts', q='110')
        self.assertEqual([a.code for a in self.rows(r)], ['1101', '1102', '1109'])

    def test_search_by_name(self):
        self._account(self.co, '1201', 'مشتری راشدی', Account.Type.ASSET)
        self._login(self.root)
        r = self.get_panel('ledger:panel_accounts', q='راشدی')
        self.assertEqual([a.name for a in self.rows(r)], ['مشتری راشدی'])
        self.assertEqual(r.context['q'], 'راشدی')

    def test_type_filter_keeps_full_chip_summary(self):
        """رگرسیون: چیپ‌ها باید *قبل از* فیلتر نوع شمرده شوند.

        کلیدِ چیپ و مقدارِ ``?type=`` هر دو *مقدار*ِ ``Account.Type`` هستند
        (``asset``)، نه نامِ ثابتِ آن (``ASSET``)؛ وگرنه مقدارِ فرستاده‌شده
        ناشناخته حساب می‌شود و بی‌صدا پاک می‌شود.
        """
        self._login(self.root)
        asset = Account.Type.ASSET
        r = self.get_panel('ledger:panel_accounts', type=asset)
        summary = {row['type']: row['n'] for row in r.context['summary']}
        self.assertEqual(summary[asset], 3)   # 1101، 1102، 1109
        self.assertEqual(summary[Account.Type.INCOME], 1)
        self.assertEqual(summary[Account.Type.EXPENSE], 1)
        self.assertEqual(summary[Account.Type.EQUITY], 1)
        self.assertEqual(r.context['total'], 6)
        self.assertEqual(r.context['type'], asset)
        self.assertEqual([a.code for a in self.rows(r)], ['1101', '1102', '1109'])

    def test_state_and_postable_filters(self):
        self._login(self.root)
        active = self.get_panel('ledger:panel_accounts', state='active')
        self.assertNotIn(self.inactive, self.rows(active))
        self.assertEqual(len(self.rows(active)), 5)

        postable = self.get_panel('ledger:panel_accounts', postable='1')
        self.assertEqual(len(self.rows(postable)), 5)
        self.assertTrue(postable.context['postable'])

        inactive = self.get_panel('ledger:panel_accounts', state='inactive')
        self.assertEqual([a.code for a in self.rows(inactive)], ['1109'])

    def test_invalid_type_ignored(self):
        self._login(self.root)
        r = self.get_panel('ledger:panel_accounts', type='NOT_A_TYPE')
        self.assertEqual(r.context['type'], '')
        self.assertEqual(len(self.rows(r)), 6)

    def test_long_query_is_truncated(self):
        self._login(self.root)
        r = self.get_panel('ledger:panel_accounts', q='x' * 500)
        self.assertEqual(r.status_code, 200)
        self.assertLessEqual(len(r.context['q']), 80)

    def test_garbage_page_numbers(self):
        for i in range(45):
            self._account(self.co, f'9{i:03d}', f'حساب {i}', Account.Type.ASSET)
        # صفحه‌بندی با ``PAGE_SIZE`` *خودِ ویو* سنجیده می‌شود، نه با عددِ
        # دستی: عددِ دستی با تغییر ``PAGE_SIZE`` بی‌صدا بی‌معنا می‌شود.
        total = Account.objects.filter(company=self.co).count()
        last = -(-total // PAGE_SIZE)                      # سقفِ صفحات (گرد به بالا)
        self._login(self.root)
        self.assertEqual(len(self.rows(self.get_panel('ledger:panel_accounts'))),
                         min(PAGE_SIZE, total))
        self.assertEqual(self.get_panel('ledger:panel_accounts', page='2')
                         .context['page_obj'].number, 2)
        self.assertEqual(self.get_panel('ledger:panel_accounts', page='99999')
                         .context['page_obj'].number, last)
        self.assertEqual(self.get_panel('ledger:panel_accounts', page='abc')
                         .context['page_obj'].number, 1)

    def test_summary_empty_when_search_matches_nothing(self):
        # رفتارِ مستند: وقتی هیچ حسابی تطابق ندارد، چیپ‌ها هم معنایی ندارند.
        self._login(self.root)
        r = self.get_panel('ledger:panel_accounts', q='زدزدزد')
        self.assertEqual(r.context['summary'], [])
        self.assertEqual(r.context['total'], 0)


# ---------------------------------------------------------------- اشخاص
class PanelPartiesTests(_PanelBase):
    def test_role_filter_does_not_duplicate_rows(self):
        """رگرسیون: ``roles`` یک M2M است؛ بدون ``distinct`` شخصِ دوردو‌نقشه
        دو بار در فهرست می‌آمد."""
        shared, _ = PartyRole.objects.get_or_create(code='agent',
                                                    defaults={'name': 'نماینده'})
        both = self._party(self.co, 'مشتری دو‌نقشه', 'customer')
        both.roles.add(shared)
        self._login(self.root)
        r = self.get_panel('ledger:panel_parties', role=shared.pk)
        self.assertEqual([p.pk for p in self.rows(r)], [both.pk])

    def test_role_filter_matches_any_of_roles(self):
        self._login(self.root)
        r = self.get_panel('ledger:panel_parties', role=self.customer.roles.get().pk)
        self.assertEqual([p.name for p in self.rows(r)], ['مشتری الف'])

    def test_role_filter_ignores_non_numeric_value(self):
        self._login(self.root)
        for bad in ('abc', '1;DROP', ''):
            r = self.get_panel('ledger:panel_parties', role=bad)
            self.assertEqual(r.status_code, 200, bad)
            self.assertEqual(len(self.rows(r)), 2, bad)

    def test_search_by_phone_and_national_id(self):
        self.customer.phone = '09120000000'
        self.customer.national_id = '0078887776'
        self.customer.save()
        self._login(self.root)
        self.assertEqual(len(self.rows(self.get_panel('ledger:panel_parties',
                                                      q='0912'))), 1)
        self.assertEqual(len(self.rows(self.get_panel('ledger:panel_parties',
                                                      q='0078'))), 1)
        self.assertEqual(len(self.rows(self.get_panel('ledger:panel_parties',
                                                      q='9999'))), 0)

    def test_state_filter(self):
        self.customer.is_active = False
        self.customer.save(update_fields=['is_active'])
        self._login(self.root)
        self.assertEqual([p.name for p in self.rows(
            self.get_panel('ledger:panel_parties', state='inactive'))],
            ['مشتری الف'])
        self.assertEqual(len(self.rows(
            self.get_panel('ledger:panel_parties', state='active'))), 1)


# --------------------------------------------------------------- تاریخچه
class PanelAuditTests(_PanelBase):
    def test_action_filter(self):
        mine = self._audit(company=self.co, action=AuditLog.Action.VOUCHER_CREATE)
        self._audit(company=self.co, action=AuditLog.Action.VOUCHER_UPDATE,
                    object_repr='ویرایش')
        self._login(self.root)
        r = self.get_panel('ledger:panel_audit', action=AuditLog.Action.VOUCHER_CREATE)
        self.assertEqual([row.pk for row in self.rows(r)], [mine.pk])
        self.assertEqual(r.context['action'], AuditLog.Action.VOUCHER_CREATE)

    def test_invalid_action_ignored(self):
        self._audit(company=self.co)
        self._audit(company=self.co, action=AuditLog.Action.VOUCHER_DELETE,
                    object_repr='حذف')
        self._login(self.root)
        r = self.get_panel('ledger:panel_audit', action='not-an-action')
        self.assertEqual(r.context['action'], '')
        self.assertEqual(len(self.rows(r)), 2)

    def test_dynamic_action_variant_is_selectable(self):
        """فیلتر باید ``filter_choices()`` را ببیند، نه فقط ``Action.choices``؛
        وگرنه خانواده‌های پویا بی‌صدا نادیده گرفته می‌شوند."""
        dynamic = [code for code, _ in AuditLog.filter_choices() if '.' in code]
        self.assertTrue(dynamic, 'حداقل یک رویداد پویا باید وجود داشته باشد')
        code = min(dynamic, key=len)
        self.assertLessEqual(len(code), AuditLog._meta.get_field('action').max_length)
        row = self._audit(company=self.co, action=code, object_repr='رخداد پویا')
        self._login(self.root)
        r = self.get_panel('ledger:panel_audit', action=code)
        self.assertEqual([x.pk for x in self.rows(r)], [row.pk])

    def test_date_range(self):
        # «امروز» با ساعتِ خودِ دیتابیس گرفته می‌شود، نه ``date.today()``:
        # دوجنگو ``created_at`` را UTC ذخیره می‌کند و ``__date`` هم بر پایهٔ
        # UTC می‌سنجد، پس تقویمِ محلی آنجا یکی نمی‌شود.
        today = timezone.now().date()
        inside = self._audit(company=self.co, object_repr='امروز')
        yesterday = self._audit(company=self.co, object_repr='دیروز')
        self._set_created_at(yesterday, timezone.now() - timedelta(days=1))
        self._login(self.root)
        r = self.get_panel('ledger:panel_audit', **{'from': today.isoformat(),
                                                    'to': today.isoformat()})
        self.assertEqual([row.pk for row in self.rows(r)], [inside.pk])

    def test_bad_dates_are_ignored(self):
        self._audit(company=self.co)
        self._login(self.root)
        for bad in ('not-a-date', '2026-04-01'):
            r = self.get_panel('ledger:panel_audit', **{'from': bad})
            self.assertEqual(r.status_code, 200, bad)
            self.assertEqual(len(self.rows(r)), 1, bad)

    def test_search_matches_user_and_object(self):
        acc = self._member('auditor', perms=['voucher.view'])
        self._audit(company=self.co, user=acc, object_repr='تنظیم نقش')
        self._audit(company=self.co, object_repr='صدور سند')
        self._login(self.root)
        by_user = self.rows(self.get_panel('ledger:panel_audit', q='auditor'))
        self.assertEqual(len(by_user), 1)
        self.assertEqual(by_user[0].object_repr, 'تنظیم نقش')
        by_text = self.rows(self.get_panel('ledger:panel_audit', q='صدور سند'))
        self.assertEqual(len(by_text), 1)

    def test_newest_first(self):
        old = self._audit(company=self.co, object_repr='قدیمی')
        new = self._audit(company=self.co, object_repr='جدید')
        self._set_created_at(old, new.created_at - timedelta(hours=1))
        self._login(self.root)
        self.assertEqual([row.pk for row in self.rows(self.get_panel('ledger:panel_audit'))],
                         [new.pk, old.pk])
