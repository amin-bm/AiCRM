# -*- coding: utf-8 -*-
"""تستِ مسیرِ «شرکت ندارد» و دروازهٔ مشترک ویوهای گزارش.

قراردادهایی که قفل می‌شوند:
1. کاربرِ بدونِ شرکت، در *هیچ* گزارش‌ای ۵۰۰ نمی‌گیرد: صفحهٔ صریح
   ``no_company.html`` با توضیح رندر می‌شود، نه تمپلیتِ خالیِ خودِ گزارش.
2. ``_guard`` با ریکوئستِ *همان فراخوان* کار می‌کند؛ هیچ کشِ سراسریِ
   ریکوئست در ماژول ویو نیست (چند ترد هم‌زمان، ریکوئستِ کاربرِ دیگر را
   روی پاسخِ کاربرِ فعلی نشان می‌دهند).
3. ``report.view`` که نباشد ``403`` است، حتی اگر شرکت وجود داشته باشد.
"""
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from accounts.models import CompanyMember, Role
from companies.models import Company

from . import views

NOTICE = 'هنوز عضوی در هیچ شرکتی ندارید'

ALL_REPORTS = (
    ('/reports/', 'hub'),
    ('/reports/trial-balance/', 'trial_balance'),
    ('/reports/account-ledger/', 'account_ledger'),
    ('/reports/journal/', 'journal'),
    ('/reports/cash-bank/', 'cash_bank'),
    ('/reports/pnl/', 'pnl'),
    ('/reports/balance-sheet/', 'balance_sheet'),
    ('/reports/stock-value/', 'stock_value'),
    ('/reports/stock-recon/', 'stock_recon'),
)


class NoGlobalRequestCacheTests(TestCase):
    """ماژول ویو نباید ریکوئست را در سراسری نگه دارد."""

    def test_views_module_has_no_request_global(self):
        """رگرسیونِ کشِ سراسری.

        ``request_global`` روزی جای ``request`` را می‌گرفت: بین ریکوئست‌های
        هم‌زمان مشترک بود و ``stock_value``/``stock_recon`` اصلاً مقدارش
        نمی‌دادند (``render(None, ...)``). برگرداندنش یعنی برگرداندنِ باگ.
        """
        self.assertFalse(hasattr(views, 'request_global'),
                         'کشِ سراسریِ ریکوئست برگشته است')


class GuardRequestTests(TestCase):
    """``_guard`` ریکوئستِ خودش را رندر می‌کند، نه ریکوئستِ دیگری را.

    دو لایه:

    - واحد: ``views.render`` با بدلِ ضبط‌کننده عوض می‌شود تا ورودیِ واقعیِ
      ``_guard`` دیده شود؛ مستقل از این‌که ``render`` چه چیزی برمی‌گرداند
      (``HttpResponse`` یا ``TemplateResponse``) و مستقل از تست‌کلاینت.
    - سرتاسری: با خودِ تست‌کلاینت، دو کاربرِ بدونِ شرکت پشت سر هم؛ پاسخ هرکدام
      باید ریکوئستِ *خودش* را در کانتکست داشته باشد.
    """

    def setUp(self):
        self.factory = RequestFactory()

    def _user(self, name, superuser=False):
        u = get_user_model().objects.create_user(username=name, password='x12345!')
        u.is_superuser = superuser     # سوپریوزرِ بی‌کامپانی → صفحهٔ «شرکت ندارد»
        u.save()
        return u

    def test_guard_passes_callers_request_to_render(self):
        """``_guard`` ریکوئستِ همان فراخوان را به رندر می‌دهد."""
        seen = []
        real_render = views.render

        def fake_render(req, template_name, context=None, **kwargs):
            seen.append((req, template_name, context))
            return HttpResponse('stub')

        views.render = fake_render
        self.addCleanup(setattr, views, 'render', real_render)

        first = self.factory.get('/reports/journal/')
        first.user = self._user('guard_a')
        second = self.factory.get('/reports/pnl/')
        second.user = self._user('guard_b')

        # باید پاسخِ «صفحه» برگرداند، نه None (None یعنی مجوز هست و ادامه بده)
        self.assertIsNotNone(views._guard(first, first.user, None))
        self.assertIsNotNone(views._guard(second, second.user, None))

        self.assertEqual([r for r, _, _ in seen], [first, second],
                         'دروازه ریکوئستِ فراخوان‌کننده را نداده است')
        self.assertEqual([t for _, t, _ in seen],
                         ['finreports/no_company.html'] * 2)
        for _, _, ctx in seen:
            self.assertIsNone(ctx['company'])
            self.assertFalse(ctx['can_export'])
            self.assertFalse(ctx['can_financial'])

    def test_two_users_get_their_own_request(self):
        """رگرسیونِ سراسری: کاربرِ اول، پاسخِ کاربرِ دوم را نبیند."""
        u1 = self._user('guard_c', superuser=True)
        u2 = self._user('guard_d', superuser=True)
        self.client.force_login(u1)
        r1 = self.client.get('/reports/trial-balance/')
        self.client.force_login(u2)
        r2 = self.client.get('/reports/pnl/')

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r1.context['request'].user.username, 'guard_c')
        self.assertEqual(r2.context['request'].user.username, 'guard_d')


class NoCompanyPageTests(TestCase):
    """کاربرِ بدونِ شرکت در همهٔ گزارش‌ها صفحهٔ توضیحی می‌گیرد."""

    def setUp(self):
        user = get_user_model().objects.create_user(username='nocomp', password='x12345!')
        user.is_superuser = True      # سوپریوزر با ``?company=`` شرکتی پیدا نمی‌کند
        user.save()
        self.client.force_login(user)

    def test_every_report_renders_notice_page(self):
        for url, _name in ALL_REPORTS:
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200, url)
                self.assertTemplateUsed(r, 'finreports/no_company.html')
                self.assertContains(r, NOTICE)
                self.assertIsNone(r.context['company'])

    def test_notice_page_has_back_link_to_hub(self):
        r = self.client.get('/reports/stock-value/')
        self.assertContains(r, '/reports/')


class ViewGateTests(TestCase):
    """عضوِ شرکت‌دار ولی بدونِ ``report.view`` → ``403``، نه صفحهٔ خالی.

    دو دروازه دو رفتار متفاوت دارند و قاطی‌شدنشان خطرناک است: «شرکت ندارد»
    صفحهٔ توضیحی می‌دهد، «مجوز ندارد» ``403``. اگر ``_guard`` این دو را عوض
    کند، کاربرِ بی‌مجوز صفحهٔ «عضو نیستید» می‌بیند و فکر می‌کند اشتراکش
    فعال نیست.
    """

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='noperm', password='x12345!')
        self.company = Company.objects.create(name='شرکتِ تست')
        self.membership = CompanyMember.objects.create(user=self.user, company=self.company,
                                                      role=Role.EMPLOYEE)

    def test_every_report_denied_without_view_perm(self):
        self.client.force_login(self.user)
        for url, _name in ALL_REPORTS:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403, url)
