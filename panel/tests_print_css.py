"""تست‌های CSS چاپ گزارش‌ها (``static/css/reports.css``).

این‌ها تست «رفتار» नहीं, تست «قرارداد» هستند: سه چیز که اگر بشکنند چاپ
خراب می‌شود ولی هیچ تست کارکردی متوجهش نمی‌شود.

۱) فایل واقعاً وجود دارد و staticfiles پیدایش می‌کند — ``base.html`` از قبل
   به ``css/reports.css`` لینک داده بود ولی فایلش ساخته نشده بود؛ یعنی روی
   هر صفحه یک ۴۰۴ می‌رفت و هیچ صفحه‌ای هم استایل چاپ نداشت.
۲) بیرون از ``@media print`` فقط قاعدهٔ ``.print-only`` بماند — تعهد این
   فایل این است که ظاهر نمای صفحه (screen) را یک پیکسل تغییر ندهد.
۳) همان قاعده‌هایی که باگ واقعی چاپ‌اند حذف نشده باشند (پنهان کردن
   ناوبری، باز کردن ``overflow`` جدول، تکرار سرستون).
"""
import re

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase

CSS_NAME = 'css/reports.css'
MEDIA_PRINT = '@media print'


def read_css():
    path = finders.find(CSS_NAME)
    assert path, f'{CSS_NAME} را staticfiles پیدا نکرد'
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def strip_comments(css):
    return re.sub(r'/\*.*?\*/', '', css, flags=re.S)


def split_media_print(css):
    """CSS را به (بیرون بلوک، داخل بلوک) تقسیم می‌کند؛ با شمارش آکولاد."""
    css = strip_comments(css)
    start = css.find(MEDIA_PRINT)
    assert start != -1, 'بلوک @media print وجود ندارد'
    open_at = css.find('{', start)
    depth = 0
    for i in range(open_at, len(css)):
        if css[i] == '{':
            depth += 1
        elif css[i] == '}':
            depth -= 1
            if depth == 0:
                return css[:start] + css[i + 1:], css[open_at + 1:i]
    raise AssertionError('بلوک @media print بسته نشده')


class ReportsCssFileTests(SimpleTestCase):
    def test_staticfiles_finds_the_file(self):
        self.assertTrue(finders.find(CSS_NAME))

    def test_both_bases_link_it(self):
        """هم قالب مدیریت و هم قالب پنل باید آن را لینک کنند."""
        from django.conf import settings
        import os
        for rel in (os.path.join('templates', 'base.html'),
                    os.path.join('templates', 'panel', 'base.html')):
            with open(os.path.join(settings.BASE_DIR, rel), encoding='utf-8') as fh:
                self.assertIn(CSS_NAME, fh.read(), rel)


class ReportsCssScopeTests(SimpleTestCase):
    def test_nothing_changes_on_screen(self):
        """بیرون از چاپ فقط .print-only مجاز است."""
        outside, _ = split_media_print(read_css())
        selectors = [s.strip() for s in re.findall(r'([^{}]+)\{', outside)]
        for sel in selectors:
            for part in sel.split(','):
                part = part.strip()
                if part:
                    self.assertEqual(part, '.print-only',
                                     f'قاعدهٔ screen اضافه شد: {part}')
        self.assertTrue(selectors, 'حداقل قاعدهٔ .print-only لازم است')


class ReportsPrintRulesTests(SimpleTestCase):
    def setUp(self):
        _, self.body = split_media_print(read_css())

    def test_chrome_is_hidden(self):
        """ناوبری/سایدبار/دکمه‌ها در چاپ نروند — وگرنه روی هر صفحه تکرار می‌شوند."""
        hidden = re.search(r'([^{}]+)\{\s*display:\s*none\s*!important;\s*\}', self.body)
        self.assertIsNotNone(hidden, 'قاعدهٔ display:none در چاپ نیست')
        for selector in ('.topbar', '.pl-side', '.report-actions', '.toast-stack'):
            self.assertIn(selector, hidden.group(1), f'{selector} در چاپ پنهان نمی‌شود')

    def test_table_is_not_clipped(self):
        """``.table-wrap`` با overflow اسکرول، ستون‌ها را در چاپ می‌بُرد."""
        self.assertRegex(self.body, r'\.table-wrap\s*\{[^}]*overflow:\s*visible\s*!important')
        self.assertRegex(self.body, r'\.table-wrap\s*\{[^}]*max-height:\s*none\s*!important')

    def test_table_header_repeats(self):
        """بدون table-header-group صفحه‌های بعدِ جدول بی‌سرستون چاپ می‌شوند."""
        self.assertRegex(self.body, r'thead\s*\{[^}]*display:\s*table-header-group\s*!important')

    def test_rows_do_not_split_across_pages(self):
        self.assertRegex(self.body, r'tr\s*\{[^}]*break-inside:\s*avoid')

    def test_numbers_do_not_wrap(self):
        self.assertRegex(self.body, r'\.num[^{]*\{[^}]*white-space:\s*nowrap\s*!important')

    def test_page_box_is_a4(self):
        self.assertRegex(strip_comments(read_css()), r'@page\s*\{[^}]*size:\s*A4')
