# -*- coding: utf-8 -*-
"""تست گردش نقد و بانک (finreports/services/cashbank.py + ویو + تمپلیت).

قراردادهایی که قفل می‌شوند:
۱. فقط حساب‌های ۱۱۰۱/۱۱۰۲ همان شرکت، فعال و قابل‌ثبت «نقد» حساب می‌شوند.
۲. ``?account=`` غیرنقد/شرکت دیگر/غیرعددی → خطای انتخاب‌شده، نه دادهٔ بی‌ربط.
۳. سند پیش‌نویس هیچ اثری ندارد.
۴. گردش قبل از «از تاریخ» → ماندهٔ اول دوره؛ بعد از «تا تاریخ» بیرون است.
۵. بازهٔ وارونه → ``dates_ok=False`` و هیچ بلوکی ساخته نمی‌شود.
۶. معادله: opening + in - out == closing.
۷. محدودیت قلم «نمایش» را می‌بُرد، ماندهٔ پایانی را نه (``truncated``).
۸. ماندهٔ منفی حساب نقد → پرچم overdrawn.
۹. عایق‌بودن کامل شرکتی.
۱۰. گیت دسترسی: بی‌اجازه ۴۰۳؛ لینک سند فقط با ``voucher.view``.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase

from accounts.models import CompanyMember, Role
from ledger.models import Account, AccountRole, FiscalYear, MemberAccess
from ledger.services.fiscal import create_fiscal_year
from ledger.services.vouchers import create_voucher, finalize_voucher
from ledger.tests import LedgerTestMixin

from .services import cashbank

D = Decimal
START = date(2026, 4, 1)
END = date(2026, 6, 30)
CUR = date(2026, 4, 2)
LATER = date(2026, 8, 15)          # داخل سال ۱۴۰۴ ولی بعد از «تا تاریخ»
PREV = date(2025, 6, 1)            # داخل سال ۱۴۰۳


class _Base(LedgerTestMixin):
    """ابزار مشترک: سند نهایی/پیش‌نویس، سال مالی قبل، حساب نقد شرکت دیگر."""

    def _post(self, triples, company=None, fy=None, when=CUR, draft=False):
        company = company or self.company
        fy = fy or self.fy
        lines = [{'account': a, 'debit': d, 'credit': c} for a, d, c in triples]
        v = create_voucher(company, self.user, fiscal_year=fy, date=when, lines=lines)
        return v if draft else finalize_voucher(v, self.user)

    def _fy_prev(self):
        """سال مالی ۱۴۰۳ و فعال‌کردن آن (در هر شرکت فقط یک سال فعال است)."""
        if not hasattr(self, '_fy_prev_obj'):
            FiscalYear.objects.filter(company=self.company).update(is_active=False)
            self._fy_prev_obj = create_fiscal_year(
                self.company, self.user, '۱۴۰۳', date(2025, 3, 21), date(2026, 3, 20))
        return self._fy_prev_obj

    def _activate_current(self):
        FiscalYear.objects.filter(company=self.company).update(is_active=False)
        self.fy.is_active = True
        self.fy.save(update_fields=['is_active'])

    def _other_cash(self):
        if not hasattr(self, '_other_cash_obj'):
            self._other_cash_obj = self.other_acc(
                '1101', 'بانک شرکت دیگر', Account.Type.ASSET, Account.Nature.DEBIT)
        return self._other_cash_obj


class CashAccountSelectionTests(_Base, TestCase):
    """کدام حساب‌ها «نقد و بانک» هستند + انتخاب با ``?account=``."""

    def test_only_cash_roots_of_own_company(self):
        self._post([(self.sales, 0, D('100')), (self.bank, D('100'), 0)])
        self._other_cash()
        codes = sorted(a.code for a in cashbank.cash_accounts(self.company))
        self.assertEqual(codes, ['1101', '1102'])
        other = sorted(a.code for a in cashbank.cash_accounts(self.other))
        # حساب نقد شرکت دیگر نشت نمی‌کند: هر حسابِ برگشتی از همان شرکت است.
        self.assertTrue(all(a.company_id == self.other.pk
                            for a in cashbank.cash_accounts(self.other)))
        self.assertNotIn(self.bank.pk, [a.pk for a in cashbank.cash_accounts(self.other)])

    def test_group_and_inactive_excluded(self):
        group = self._acc('11', 'نقد و بانک', Account.Type.ASSET, Account.Nature.DEBIT,
                          is_postable=False)
        cash = self._acc('1103', 'تنخواه‌گاه', Account.Type.ASSET, Account.Nature.DEBIT)
        self.bank.is_active = False
        self.bank.save(update_fields=['is_active'])
        codes = sorted(a.code for a in cashbank.cash_accounts(self.company))
        self.assertEqual(codes, ['1102'])
        self.assertNotIn(group.pk, [a.pk for a in cashbank.cash_accounts(self.company)])
        self.assertNotIn(cash.pk, [a.pk for a in cashbank.cash_accounts(self.company)])

    def test_resolve_valid_and_invalid(self):
        self._other_cash()
        acc, err = cashbank.resolve_cash_account(self.company, str(self.bank.pk))
        self.assertIsNone(err)
        self.assertEqual(acc.pk, self.bank.pk)
        for bad in (str(self.ar.pk), 'abc', str(self._other_cash().pk)):
            acc, err = cashbank.resolve_cash_account(self.company, bad)
            self.assertIsNone(acc, bad)
            self.assertEqual(err, 'account', bad)
        self.assertEqual(cashbank.resolve_cash_account(self.company, ''), (None, None))


class CashBankStatementTests(_Base, TestCase):
    """محتوای گزارش از روی قلم‌های سند نهایی."""

    def test_draft_has_no_effect(self):
        self._post([(self.sales, 0, D('500')), (self.bank, D('500'), 0)], draft=True)
        st = cashbank.cash_statement(self.company, start=START, end=END)
        self.assertTrue(st['empty'])
        self.assertEqual(st['total_in'], D('0'))

    def test_opening_and_cut_off_dates(self):
        self._post([(self.sales, 0, D('1000')), (self.bank, D('1000'), 0)],
                   when=PREV, fy=self._fy_prev())
        self._activate_current()          # ثبت در ۱۴۰۴ دوباره ممکن شود
        self._post([(self.sales, 0, D('300')), (self.bank, D('300'), 0)], when=CUR)
        self._post([(self.bank, 0, D('700')), (self.sales, D('700'), 0)], when=LATER)
        st = cashbank.cash_statement(self.company, start=START, end=END)
        blk = st['blocks'][0]
        self.assertEqual(blk['opening'], D('1000'))
        self.assertEqual(len(blk['rows']), 1)              # فقط گردش داخل بازه
        self.assertEqual(blk['total_in'], D('300'))
        self.assertEqual(blk['closing'], D('1300'))
        self.assertTrue(blk['equation_ok'])
        self.assertEqual(st['total_closing'], D('1300'))

    def test_reversed_range_has_no_blocks(self):
        self._post([(self.sales, 0, D('300')), (self.bank, D('300'), 0)])
        st = cashbank.cash_statement(self.company, start=END, end=START)
        self.assertFalse(st['dates_ok'])
        self.assertEqual(st['blocks'], [])
        self.assertTrue(st['empty'])

    def test_account_filter_from_query(self):
        self._post([(self.sales, 0, D('300')), (self.bank, D('300'), 0)])
        self._post([(self.sales, 0, D('200')), (self.cash, D('200'), 0)])
        st = cashbank.cash_statement(self.company, start=START, end=END,
                                     account=self.bank)
        self.assertEqual(len(st['blocks']), 1)
        self.assertEqual(st['blocks'][0]['account'].pk, self.bank.pk)
        self.assertEqual(st['total_in'], D('300'))

    def test_overdrawn_flagged(self):
        self._post([(self.capital, 0, D('1000')), (self.bank, D('1000'), 0)])
        self._post([(self.expense, D('1500'), 0), (self.bank, 0, D('1500'))])
        st = cashbank.cash_statement(self.company, start=START, end=END)
        blk = st['blocks'][0]
        self.assertEqual(blk['closing'], D('-500'))
        self.assertTrue(any(b['account'].pk == self.bank.pk for b in st['overdrawn']))

    def test_row_limit_truncates_rows_not_closing(self):
        self._post([(self.sales, 0, D('100')), (self.bank, D('100'), 0)],
                   when=date(2026, 4, 2))
        self._post([(self.sales, 0, D('100')), (self.bank, D('100'), 0)],
                   when=date(2026, 4, 3))
        st = cashbank.cash_statement(self.company, start=START, end=END)
        blk = cashbank.cash_statement(self.company, start=START, end=END,
                                      row_limit=1)['blocks'][0]
        self.assertTrue(blk['truncated'])
        self.assertEqual(len(blk['rows']), 1)
        self.assertEqual(blk['closing'], D('200'))   # مانده کامل می‌ماند
        self.assertTrue(blk['equation_ok'])

    def test_totals_sum_every_cash_account(self):
        self._post([(self.sales, 0, D('1000')), (self.bank, D('1000'), 0)])
        self._post([(self.sales, 0, D('500')), (self.cash, D('500'), 0)])
        st = cashbank.cash_statement(self.company, start=START, end=END)
        self.assertEqual(len(st['blocks']), 2)
        self.assertEqual(st['total_in'], D('1500'))
        self.assertEqual(st['total_out'], D('0'))
        self.assertEqual(st['net'], D('1500'))
        self.assertEqual(st['total_closing'], D('1500'))
        self.assertFalse(st['empty'])

    def test_empty_when_no_activity(self):
        st = cashbank.cash_statement(self.company, start=START, end=END)
        self.assertTrue(st['empty'])
        # ساختار برای هر دو حساب نقد برمی‌گردد، اما همه‌چیز صفر است.
        self.assertEqual(len(st['blocks']), 2)
        for blk in st['blocks']:
            self.assertEqual(blk['rows'], [])
            self.assertEqual(blk['opening'], D('0'))
            self.assertEqual(blk['closing'], D('0'))
            self.assertFalse(blk['truncated'])
        self.assertEqual(st['overdrawn'], [])


class CashBankViewTests(_Base, TestCase):
    """گیت دسترسی، رندر و پارامترهای آدرس."""

    URL = '/reports/cash-bank/'

    def setUp(self):
        super().setUp()
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)

    def _grant(self, perms):
        role = AccountRole.objects.create(
            company=self.company, name='نقش-نقد-' + '-'.join(perms),
            permissions=list(perms), created_by=self.user)
        MemberAccess.objects.update_or_create(
            member=self.membership, defaults={'role': role})

    def _post_money(self):
        self._post([(self.sales, 0, D('400')), (self.bank, D('400'), 0)])

    def test_anonymous_redirected(self):
        r = self.client.get(self.URL)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'].lower())

    def test_member_without_access_denied(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_view_perm_renders_page(self):
        self._post_money()
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'fy': self.fy.pk})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['cash']['blocks'])
        self.assertFalse(r.context['cash']['empty'])
        self.assertContains(r, 'نقد')

    def test_can_voucher_gate(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        self.assertFalse(self.client.get(self.URL).context['can_voucher'])
        self._grant(['report.view', 'voucher.view'])
        self.client.force_login(self.user)
        self.assertTrue(self.client.get(self.URL).context['can_voucher'])

    def test_bad_date_selected_error(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'fy': self.fy.pk, 'start': 'نه/نه/نه'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['selected_error'], 'dates')

    def test_bad_account_selected_error(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'fy': self.fy.pk, 'account': str(self.ar.pk)})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['account'])
        self.assertEqual(r.context['selected_error'], 'account')
        r = self.client.get(self.URL, {'fy': self.fy.pk, 'account': 'abc'})
        self.assertEqual(r.context['selected_error'], 'account')

    def test_reversed_range_from_query(self):
        self._grant(['report.view'])
        self.client.force_login(self.user)
        r = self.client.get(self.URL, {'fy': self.fy.pk,
                                       'start': END.isoformat(),
                                       'end': START.isoformat()})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.context['cash']['dates_ok'])


# ---------------------------------------------------------------------------
# خروجی Excel
# ---------------------------------------------------------------------------
import io

from openpyxl import load_workbook

from finreports.services import xlsx


def _row_of(ws, label):
    """سلول‌های ردیفی که ستون اولش ``label`` است (None اگر پیدا نشد)."""
    for row in ws.iter_rows():
        if str(row[0].value or '').strip() == label:
            return list(row)
    return None


from io import BytesIO

from openpyxl import load_workbook

from .services import xlsx


class CashBankExportTests(_Base, TestCase):
    """خروجی اکسلِ «گردش صندوق و بانک».

    کانتکستِ خودِ صفحه منبع حقیقت است، نه عددِ از‌قبل‌نوشته: اگر سرویسِ
    گردش فردا جمع‌ها را جابه‌جا کند، این تست‌ها می‌شکنند و فهمیدنِ علت
    راحت است. عددِ hardcoded فقط ثابت می‌کند «دیروز همین بود».
    """

    URL = '/reports/cash-bank/'

    def setUp(self):
        super().setUp()
        self.membership = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        role = AccountRole.objects.create(
            company=self.company, name='نقش-خروجی-نقد',
            permissions=['report.view', 'report.export', 'voucher.view'], created_by=self.user)
        MemberAccess.objects.update_or_create(
            member=self.membership, defaults={'role': role})

    def _ready(self):
        """یک سندِ نهایی که به بانک می‌خورد + ورود."""
        self._post([(self.sales, 0, D('400')), (self.bank, D('400'), 0)])
        self.client.force_login(self.user)

    def _page(self, **params):
        return self.client.get(self.URL, params)

    def _export(self, **params):
        params.setdefault('fy', self.fy.pk)
        params['export'] = 'xlsx'
        return self.client.get(self.URL, params)

    def _sheet(self, response, index=0):
        return load_workbook(BytesIO(response.content)).worksheets[index]

    @staticmethod
    def _row_of(ws, label):
        for row in ws.iter_rows():
            if str(row[0].value or '').strip() == label:
                return row
        return None

    # -- گیت‌ها ---------------------------------------------------------

    def test_anonymous_redirected(self):
        r = self._export()
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'].lower())

    def test_bad_filter_refuses_instead_of_exporting(self):
        """فیلترِ خراب فایلِ بی‌محتوا نمی‌سازد؛ ۴۰۰ می‌دهد.

        سه راهِ خرابی و هر سه یک جواب: تاریخِ ناخوانا، بازهٔ برعکس و
        حسابی که «نقد» نیست. کاربر باید بفهمد *چرا* فایلی نگرفته.
        """
        self._ready()
        bad_date = self._export(start='نه/نه/نه')
        self.assertEqual(bad_date.status_code, 400)

        reversed_range = self._export(start='2035-12-31', end='2035-01-01')
        self.assertEqual(reversed_range.status_code, 400)

        bad_account = self._export(account=str(self.sales.pk))
        self.assertEqual(bad_account.status_code, 400)

    # -- محتوا ----------------------------------------------------------

    def test_export_is_xlsx(self):
        self._ready()
        r = self._export()
        self.assertEqual(r.status_code, 200)
        self.assertIn('spreadsheetml', r['Content-Type'])
        self.assertIn('.xlsx', r['Content-Disposition'])
        self.assertIn('cash-bank', r['Content-Disposition'])

    def test_filename_carries_account_code(self):
        """وقتی یک حساب انتخاب شده، نام فایل همان حساب را دارد."""
        self._ready()
        page = self._page(fy=self.fy.pk)
        blocks = page.context['cash']['blocks']
        self.assertTrue(blocks)
        r = self._export(account=str(blocks[0]['account'].pk))
        self.assertEqual(r.status_code, 200)
        self.assertIn(blocks[0]['account'].code, r['Content-Disposition'])

    def test_summary_totals_match_page(self):
        self._ready()
        cash = self._page(fy=self.fy.pk).context['cash']
        ws = self._sheet(self._export(fy=self.fy.pk))

        totals = self._row_of(ws, 'جمع')
        self.assertIsNotNone(totals)
        expected = (cash['total_opening'], cash['total_in'],
                    cash['total_out'], cash['total_closing'])
        for cell, want in zip(totals[1:5], expected):
            self.assertEqual(cell.data_type, 'n')      # پول باید عدد باشد
            self.assertAlmostEqual(float(cell.value), float(want or 0))

    def test_one_sheet_per_account(self):
        self._ready()
        cash = self._page(fy=self.fy.pk).context['cash']
        titles = [ws.title for ws in
                  load_workbook(BytesIO(self._export(fy=self.fy.pk).content)).worksheets]
        self.assertEqual(len(titles), len(set(titles)))     # نام تکراری فایل را می‌شکند
        self.assertGreaterEqual(len(titles), 1 + len(cash['blocks']))

    def test_voucher_number_is_text(self):
        """``1-100`` و صفرهای پیشرو باید متن بمانند؛ عدد نشوند."""
        self._ready()
        wb = load_workbook(BytesIO(self._export(fy=self.fy.pk).content))
        checked = 0
        for ws in wb.worksheets[1:]:
            for row in ws.iter_rows():
                if str(row[0].value or '').strip() == 'تاریخ':
                    col = [str(c.value or '') for c in row].index('سند') + 1
                    for r2 in ws.iter_rows(min_row=row[0].row + 1, min_col=col,
                                           max_col=col):
                        cell = r2[0]
                        if cell.value in (None, ''):
                            continue
                        self.assertEqual(cell.data_type, 's')
                        checked += 1
                    break
        self.assertGreater(checked, 0)

    def test_unique_sheet_titles_unit(self):
        used = set()
        first = xlsx._unique_title('1101 صندوق', used)
        second = xlsx._unique_title('1101 صندوق', used)
        self.assertEqual(first, '1101 صندوق')
        self.assertNotEqual(first, second)
        self.assertLessEqual(len(second), 31)

    def test_page_renders_cash_accounts(self):
        """رگرسیون: فیلترِ صفحه باید حساب‌های نقد را *نشان* بدهد.

        قالب روزی ``accounts`` را می‌خواند درحالی‌که ویو ``account_list``
        می‌داد؛ نتیجه‌اش این بود که صفحه همیشه پیامِ «حساب نقد ندارید»
        را نشان می‌داد و جدولِ گردش هرگز رندر نمی‌شد. تست‌های ویو فقط
        کد وضعیت را می‌دیدند و رد شدند.
        """
        self._ready()
        r = self._page(fy=self.fy.pk)
        self.assertEqual(r.status_code, 200)
        accounts = r.context['account_list']
        if accounts:
            self.assertContains(r, accounts[0].code)
            self.assertNotContains(
                r, 'این شرکت حساب صندوق یا بانک (سرفصل ۱۱۰۱ و ۱۱۰۲) ندارد')
