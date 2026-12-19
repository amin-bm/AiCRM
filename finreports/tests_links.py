# -*- coding: utf-8 -*-
"""تستِ «حفظ پرس‌وجو» در لینک‌های بین گزارش‌ها.

چرا این فایل هست: کارت‌های هاب و لینک‌های بالای صفحه فقط ``fy`` را منتقل
می‌کردند و ``?company=`` سوپریوزر را از دست می‌دادند؛ یعنی با کلیک روی
«روزنامه» از هاب، بی‌صدا به اولین شرکت برمی‌گشتیم و رقم شرکت دیگری چاپ
می‌شد. قرارداد این تست‌ها:

1. ``build_href`` پرس‌وجوی جاری را کپی می‌کند و پارامترهای خواسته‌شده را جایگزین.
2. مقدار خالی/``None`` پارامتر را *حذف* می‌کند نه اینکه ``fy=`` بچسباند.
3. هیچ پارامتر اضافه‌ای از آدرس فعلی حذف نمی‌شود.
4. همهٔ کارت‌های هاب و لینک «بازگشت» شرکت انتخابی را نگه می‌دارند.
"""
from urllib.parse import parse_qsl, urlsplit

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse

from ledger.tests import LedgerTestMixin

from .templatetags.reports_links import build_href

REPORTS = ('trial_balance', 'journal', 'account_ledger', 'pnl', 'balance_sheet',
           'stock_value', 'stock_recon')


def _qs(href):
    """پرس‌وجوی یک href → دیکشنری (برای مقایسهٔ بدون حساسیت به ترتیب)."""
    return dict(parse_qsl(urlsplit(href).query))


class HrefHelperTests(TestCase):
    def test_keeps_unrelated_params(self):
        req = RequestFactory().get('/reports/?company=7&fy=3')
        self.assertEqual(_qs(build_href(req, 'finreports:journal')),
                         {'company': '7', 'fy': '3'})

    def test_overrides_named_param(self):
        req = RequestFactory().get('/reports/?company=7&fy=3')
        out = build_href(req, 'finreports:journal', fy='9')
        self.assertEqual(_qs(out), {'company': '7', 'fy': '9'})

    def test_none_and_empty_drop_param(self):
        req = RequestFactory().get('/reports/?company=7&fy=3')
        self.assertEqual(_qs(build_href(req, 'finreports:journal', fy=None)),
                         {'company': '7'})
        self.assertEqual(_qs(build_href(req, 'finreports:journal', fy='')),
                         {'company': '7'})

    def test_clean_request_has_no_question_mark(self):
        req = RequestFactory().get('/reports/')
        self.assertEqual(build_href(req, 'finreports:hub'), reverse('finreports:hub'))


class HubLinkTests(LedgerTestMixin, TestCase):
    """لینک‌های هاب باید شرکتِ انتخابی را حمل کنند."""

    HUB = '/reports/'

    def setUp(self):
        super().setUp()
        self.su = get_user_model().objects.create_superuser(
            username='root-links', password='x12345!', email='root@links.test')
        self.client.force_login(self.su)

    def _hub(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        return r

    def test_cards_keep_selected_company(self):
        r = self._hub(self.HUB + '?company=%d' % self.other.pk)
        self.assertEqual(r.context['company'].pk, self.other.pk)
        content = r.content.decode()
        for name in REPORTS:
            href = reverse('finreports:' + name)
            self.assertIn(href, content)
            # هر لینکی که آدرسش این گزارش است، باید company داشته باشد
            links = [l for l in _all_links(content) if l.startswith(href)]
            self.assertTrue(links, 'لینکی برای %s پیدا نشد' % name)
            for l in links:
                self.assertEqual(_qs(l).get('company'), str(self.other.pk),
                                 'کارت %s شرکت را حمل نمی‌کند' % name)

    def test_cards_without_company_param_stay_clean(self):
        r = self._hub(self.HUB)
        for name in REPORTS:
            href = reverse('finreports:' + name)
            for l in [l for l in _all_links(r.content.decode()) if l.startswith(href)]:
                self.assertNotIn('company', _qs(l), 'لینک %s باید تمیز بماند' % name)

    def test_journal_back_link_keeps_company(self):
        url = '/reports/journal/?company=%d' % self.other.pk
        r = self._hub(url)
        gl = reverse('finreports:account_ledger')
        links = [l for l in _all_links(r.content.decode()) if l.startswith(gl)]
        self.assertTrue(links)
        self.assertEqual(_qs(links[0]).get('company'), str(self.other.pk))

    def test_gl_back_link_keeps_company(self):
        url = '/reports/account-ledger/?company=%d' % self.other.pk
        r = self._hub(url)
        jb = reverse('finreports:journal')
        links = [l for l in _all_links(r.content.decode()) if l.startswith(jb)]
        self.assertTrue(links)
        self.assertEqual(_qs(links[0]).get('company'), str(self.other.pk))

    def test_fy_is_still_forwarded(self):
        r = self._hub(self.HUB + '?company=%d' % self.other.pk)
        fy = r.context['fiscal_year']
        href = reverse('finreports:trial_balance')
        links = [l for l in _all_links(r.content.decode()) if l.startswith(href)]
        self.assertEqual(_qs(links[0]).get('fy'), str(fy.pk))


def _all_links(html):
    """همهٔ hrefهای مطلق‌شدهٔ صفحه (بدون کاراکتر فرار HTML)."""
    import re
    out = []
    for m in re.finditer(r'href="([^"]+)"', html):
        out.append(m.group(1).replace('&amp;', '&'))
    return out
