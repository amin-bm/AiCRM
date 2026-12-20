# -*- coding: utf-8 -*-
"""تستِ خروجی Excel گزارش‌ها (منطبق با API واقعی ``services/xlsx.py``)."""
import io
from datetime import date
from decimal import Decimal

import uuid

import openpyxl
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role, Status
from ledger.models import AccountRole, MemberAccess
from ledger.services.vouchers import finalize_voucher
from ledger.tests import LedgerTestMixin

from .services import xlsx

User = get_user_model()


def sheet(name='تراز', headers=('کد', 'حساب', 'بدهکار'), rows=None, money=(2,)):
    return {'name': name, 'headers': list(headers),
            'rows': rows if rows is not None else [['1101', '=1+1', Decimal('1000')]],
            'money': money}


class PureTests(SimpleTestCase):
    def test_wants(self):
        rf = RequestFactory()
        self.assertTrue(xlsx.wants(rf.get('/r/?export=xlsx')))
        self.assertFalse(xlsx.wants(rf.get('/r/')))
        self.assertFalse(xlsx.wants(rf.get('/r/?export=pdf')))

    def test_sheet_title(self):
        self.assertEqual(xlsx.sheet_title('فروش/اجاره[۱۴۰۴]*'), 'فروشاجاره۱۴۰۴')
        self.assertEqual(xlsx.sheet_title('   '), 'گزارش')
        self.assertEqual(len(xlsx.sheet_title('ا' * 50)), 31)


class NumTests(SimpleTestCase):
    def test_num(self):
        self.assertEqual(xlsx._num(Decimal('1500')), 1500)
        self.assertIsInstance(xlsx._num(Decimal('250.50')), float)
        self.assertEqual(xlsx._num('1,500'), 1500)
        self.assertIsNone(xlsx._num(None))
        self.assertIsNone(xlsx._num(''))
        self.assertIsNone(xlsx._num('abc'))
        self.assertIsNone(xlsx._num(True))
        self.assertEqual(xlsx._text(None), '')


class WorkbookTests(SimpleTestCase):
    """فایل واقعی با openpyxl باز می‌شود — «بدون استثنا» به‌تنهایی کافی نیست."""
    def _bytes(self, spec):
        buf = io.BytesIO()
        xlsx.build([spec], title='تراز آزمایشی').save(buf)
        return buf.getvalue()

    def test_layout(self):
        ws = openpyxl.load_workbook(io.BytesIO(self._bytes(sheet()))).worksheets[0]
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws['A1'].value, 'تراز آزمایشی')
        self.assertIn('ساخته‌شده', ws['A2'].value)
        self.assertEqual([c.value for c in ws[4]], ['کد', 'حساب', 'بدهکار'])
        self.assertEqual(ws.freeze_panes, 'A5')

    def test_money_and_text(self):
        spec = sheet()
        spec['totals'] = [['جمع', '', Decimal('1000')]]
        ws = openpyxl.load_workbook(io.BytesIO(self._bytes(spec))).worksheets[0]
        self.assertEqual(ws['C5'].value, 1000)
        self.assertEqual(ws['C5'].number_format, xlsx.MONEY_FMT)
        self.assertEqual(ws['B5'].value, '=1+1')
        self.assertNotEqual(ws['B5'].data_type, 'f')
        self.assertEqual(ws['A6'].value, 'جمع')

    def test_flat_totals_row_is_normalized(self):
        """رگرسیونِ باگِ ``totals`` تخت.

        سازنده‌ها ``summary``/``totals`` را در دو شکل می‌نویسند (فهرستِ
        ردیف‌ها یا خودِ یک ردیف). شکل تخت با ``Decimal`` داخلش باید
        ``TypeError: 'int' object is not iterable`` بدهد و خروجیِ Excel
        تراز را ۵۰۰ می‌کرد؛ حالا هر دو شکل یک ردیف درست می‌سازند و
        پول در ستونِ خودش (و به‌صورت عدد) می‌نشیند.
        """
        spec = sheet()
        spec['totals'] = ['جمع کل', '', Decimal('1000')]          # تخت
        ws = openpyxl.load_workbook(io.BytesIO(self._bytes(spec))).worksheets[0]
        # چیدمان: ۱ عنوان، ۲ زمان ساخت، ۳ خالی، ۴ سرتیتر، ۵ داده، ۶ جمع.
        self.assertEqual(ws['A6'].value, 'جمع کل')
        self.assertEqual(ws['C6'].value, 1000)
        self.assertEqual(ws['C6'].number_format, xlsx.MONEY_FMT)
        self.assertEqual(ws.max_row, 6)          # یک ردیف، نه یک حرف در هر ستون

    def test_summary_and_totals_both_shapes(self):
        """``_rows_of`` برای ``summary`` هم همان نرمال‌سازی را می‌کند."""
        spec = sheet()
        spec['summary'] = ['ماندهٔ اول دوره', '', Decimal('500')]
        ws = openpyxl.load_workbook(io.BytesIO(self._bytes(spec))).worksheets[0]
        self.assertEqual(ws['A4'].value, 'ماندهٔ اول دوره')
        self.assertEqual(ws['C4'].value, 500)
        self.assertEqual([c.value for c in ws[6]], ['کد', 'حساب', 'بدهکار'])

    def test_trial_balance_sheets_flat_totals_end_to_end(self):
        """خودِ ``trial_balance_sheets`` با دادهٔ واقعی فایل می‌سازد.

        این تست دقیقاً همان مسیری است که در پروداکشن می‌ترکید (ترازِ
        پر‌داده + ``?export=xlsx``)؛ سازنده را جدا از ویو می‌سنجد تا
        رگرسیون دوباره بی‌صدا برنگردد.
        """
        ctx = {'tb': {'rows': [{'account': type('A', (), {'code': '1101', 'name': 'صندوق'})(),
                                'debit': Decimal('1000'), 'credit': Decimal('0'),
                                'balance': Decimal('1000'), 'balance_type': 'debtor'}],
                      'total_debit': Decimal('1000'), 'total_credit': Decimal('0'),
                      'balanced': True, 'foreign_account_lines': 0}}
        sheets = xlsx.trial_balance_sheets(ctx)
        self.assertTrue(sheets)
        ws = openpyxl.load_workbook(io.BytesIO(self._bytes(sheets[0]))).worksheets[0]
        # سطرهای summary چیدمان را پایین می‌برند، پس سطر جمع را می‌جوییم.
        total_row = next(r[0].row for r in ws.iter_rows(max_col=1)
                         if r[0].value == 'جمع کل')
        self.assertEqual(ws.cell(total_row - 1, 1).value, '1101')   # سطر داده
        self.assertEqual(ws.cell(total_row - 1, 3).value, 1000)
        self.assertEqual(ws.cell(total_row, 3).value, 1000)         # سطر جمع
        self.assertEqual(ws.cell(total_row, 4).value, 0)


class GrantMixin:
    """دادن مجوزها به کاربر تست از راهی نقش واقیعی."""

    def _grant(self, perms):
        """کاربرِ «غیرسوپریوزر» با نقشِ حسابداریِ داده‌شده + عضویت فعال شرکت.

        بدون عضویت فعال، ``_resolve_company`` شرکت را پیدا نمی‌کند و صفحه با
        «شرکت انتخاب نشده» پاسخ می‌دهد — یعنی تستِ مجوز بی‌معنی می‌شود.
        """
        self.user.is_superuser = False
        self.user.save()
        member, _ = CompanyMember.objects.get_or_create(
            user=self.user, company=self.company,
            defaults={'role': Role.EMPLOYEE, 'status': Status.ACTIVE})
        member.role, member.status = Role.EMPLOYEE, Status.ACTIVE
        member.save(update_fields=['role', 'status'])
        role = AccountRole.objects.create(
            company=self.company, name=f'نقش تست {uuid.uuid4().hex[:8]}',
            permissions=list(perms))
        MemberAccess.objects.filter(member=member).delete()
        MemberAccess.objects.create(member=member, role=role)
        self.client.force_login(self.user)

class ExportViewTests(GrantMixin, LedgerTestMixin, TestCase):
    """مسیر کامل: فایل واقعی + نشکستن مسیر HTML + گیت مجوز."""

    def setUp(self):
        super().setUp()
        self.url = reverse('finreports:trial_balance')
        self._grant(['report.view', 'report.export'])

    def test_html_default(self):
        """بدون ``export`` همان صفحهٔ HTML — رفتار پیشین نباید عوض شود."""
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_unknown_export_ignored(self):
        """``export=pdf`` فایل نمی‌سازد؛ صفحه عادی می‌ماند (نه ۵۰۰ و نه ۴۰۴)."""
        r = self.client.get(self.url, {'export': 'pdf'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_xlsx_download(self):
        r = self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], xlsx.CONTENT_TYPE)
        self.assertIn("filename*=UTF-8''", r['Content-Disposition'])
        self.assertEqual(r['Cache-Control'], 'no-store')
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).worksheets[0]
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws['A1'].value, 'تراز آزمایشی')

    def test_button_only_with_perm(self):
        body = self.client.get(self.url).content.decode()
        self.assertIn('خروجی Excel', body)
        self.assertIn('export=xlsx', body)
        self._grant(['report.view'])
        self.assertNotIn('خروجی Excel', self.client.get(self.url).content.decode())

    def test_export_requires_perm(self):
        self._grant(['report.view'])          # دیدن بله، بیرون‌بردن نه
        r = self.client.get(self.url, {'export': 'xlsx'})
        self.assertEqual(r.status_code, 403)


class SheetReaderMixin:
    """خواندنِ فایلِ ساخته‌شده از روی *محتوا*، نه از روی شمارهٔ سطر.

    چیدمان (چند سطر متادیتا، کجا سربرگ شروع می‌شود) تصمیمِ ``build`` است و
    ممکن است جابه‌جا شود؛ تستی که «سطر ۹ = داده» بنویسد با هر تغییرِ چیدمان
    می‌شکند در حالی که فایل سالم است. پس ستون‌ها را با نام و ردیف‌ها را با
    برچسب می‌جوییم. ``ws[عدد]`` در openpyxl *ردیف* می‌دهد نه ستون، پس ستون
    فقط با ``iter_rows`` خوانده می‌شود.
    """

    @staticmethod
    def _header_row(ws):
        for row in ws.iter_rows(min_col=1, max_col=1):
            if row[0].value == 'تاریخ':
                return row[0].row
        raise AssertionError('سربرگ «تاریخ» در فایل نیست')

    def _column(self, ws, name):
        head = self._header_row(ws)
        for cell in ws[head]:
            if cell.value == name:
                return cell.column
        raise AssertionError(f'ستون «{name}» نیست')

    def _column_cells(self, ws, col):
        return [row[0] for row in ws.iter_rows(min_col=col, max_col=col)]

    def _data_rows(self, ws, stop=('جمع',)):
        """ردیف‌های دادهٔ زیر سربرگ تا اولین سطر خالی یا سطرِ جمع.

        «تا سطر خالی» عمدی است: اگر روزنامه دوباره سطرِ سرِ سند را بین قلم‌ها
        بگذارد، دامنهٔ AutoFilter از همان سطر خالی تمام می‌شود و تعدادِ ردیف‌های
        این متد کمتر از تعداد قلم‌ها می‌شود — یعنی تست همین‌جا می‌شکند.
        """
        head = self._header_row(ws)
        out = []
        for row in ws.iter_rows(min_row=head + 1, max_col=1):
            value = row[0].value
            if value is None or str(value).startswith(stop):
                break
            out.append(row[0].row)
        return out

    def _row_cells(self, ws, row, col):
        return ws.cell(row, col)


class AccountLedgerXlsxTests(GrantMixin, SheetReaderMixin, LedgerTestMixin, TestCase):
    """خروجی Excelِ دفتر معین: اعداد پولی، شمارهٔ سندِ *متنی*، و ردود صریح."""

    def setUp(self):
        super().setUp()
        self.url = reverse('finreports:account_ledger')
        self._grant(['report.view', 'report.export'])
        self.voucher = self.make_voucher(
            [(self.bank, Decimal('1000'), Decimal('0')),
             (self.sales, Decimal('0'), Decimal('1000'))],
            when=date(2026, 4, 10))
        self.voucher = finalize_voucher(self.voucher, self.user)

    def _sheet(self, **params):
        # ``?account=`` کلیدِ اصلی است نه کد؛ ``resolve_account`` عدد را به
        # ``pk`` می‌سپارد. پارامتر را مثل خودِ صفحه با pk می‌سازیم وگرنه ویو
        # حساب را «انتخاب‌نشده» می‌بیند و ۴۰۰ می‌دهد.
        params.setdefault('account', self.bank.pk)
        params.setdefault('fy', self.fy.pk)
        params['export'] = 'xlsx'
        r = self.client.get(self.url, params)
        self.assertEqual(r.status_code, 200)
        return openpyxl.load_workbook(io.BytesIO(r.content)).worksheets[0]

    def _totals_row(self, ws):
        """ردیفِ پایانی (ماندهٔ پایان دوره) مثل ``tfoot`` صفحه."""
        for row in ws.iter_rows(min_col=1, max_col=1):
            if row[0].value == 'ماندهٔ پایان دوره':
                return row[0].row
        raise AssertionError('ردیف «ماندهٔ پایان دوره» نیست')

    def test_download_and_sheet_title(self):
        ws = self._sheet()
        self.assertIn(self.bank.code, ws.title)        # «۱۱۰۱ — بانک»

    def test_header_order_matches_screen(self):
        ws = self._sheet()
        head = self._header_row(ws)
        got = [c.value for c in ws[head] if c.value]
        # همان سربرگ‌های ``account_ledger.html`` به همان ترتیب
        self.assertEqual(got[:7], ['تاریخ', 'سند', 'شرح', 'شخص', 'بدهکار',
                                   'بستانکار', 'ماندهٔ بعد از قلم'])
        # و یک ستون اضافه که فقط در اکسل معنا دارد: روی صفحه جهت مانده با
        # *رنگ* نشان داده می‌شود و رنگ به Excel نمی‌آید، پس متن‌اش می‌آید.
        self.assertEqual(got[7:], ['نوع مانده'])

    def test_voucher_number_is_text_not_number(self):
        """شمارهٔ سند نباید به عدد تبدیل شود: ``۰۰۱۲`` نمی‌شود ``12`` و
        ``B/1403/5`` هم اصلاً عدد نیست. ستونِ متنی، متنی می‌ماند."""
        ws = self._sheet()
        head, tot = self._header_row(ws), self._totals_row(ws)
        col = self._column(ws, 'سند')
        cells = [c for c in self._column_cells(ws, col) if head < c.row < tot]
        self.assertTrue(cells)
        self.assertEqual(str(self.voucher.number), str(cells[0].value))
        for c in cells:
            if c.value:
                self.assertNotEqual(c.data_type, 'n')

    def test_amounts_are_numeric_and_formatted(self):
        ws = self._sheet()
        col = self._column(ws, 'بدهکار')
        cells = [c for c in self._column_cells(ws, col)
                 if self._header_row(ws) < c.row < self._header_row(ws) + 3]
        got = [c.value for c in cells if isinstance(c.value, (int, float))
               and c.number_format == xlsx.MONEY_FMT]
        self.assertIn(1000, got)

    def test_opening_above_table_totals_below(self):
        """ماندهٔ اول دوره *بالای* جدول است و ماندهٔ پایان *زیر* آن — همان‌جا
        که در صفحه است. بودنِ ردیف اول *بیرونِ* محدودهٔ داده مهم است: هر سطر
        که چسبیده به قلم‌ها باشد، AutoFilter آن را «یک قلم» می‌شمارد."""
        ws = self._sheet()
        head = self._header_row(ws)
        labels = {r[0].row: r[0].value
                  for r in ws.iter_rows(min_col=1, max_col=1) if r[0].value}
        self.assertEqual(labels.get(1), 'گردش حساب')          # عنوان در A1
        self.assertIn('ماندهٔ اول دوره',
                      [v for r, v in labels.items() if r < head])
        self.assertEqual(labels[self._totals_row(ws)], 'ماندهٔ پایان دوره')
        self.assertGreater(self._totals_row(ws), head)

    def test_totals_row_sums(self):
        ws = self._sheet()
        row = self._totals_row(ws)
        self.assertEqual(ws.cell(row=row, column=self._column(ws, 'بدهکار')).value, 1000)
        self.assertEqual(ws.cell(row=row, column=self._column(ws, 'بستانکار')).value, 0)
        self.assertEqual(
            ws.cell(row=row, column=self._column(ws, 'ماندهٔ بعد از قلم')).value, 1000)

    def test_no_account_refused(self):
        """بدون حساب، فایل بی‌معنا نمی‌سازیم: ۴۰۰ با پیام."""
        r = self.client.get(self.url, {'export': 'xlsx', 'fy': self.fy.pk})
        self.assertEqual(r.status_code, 400)
        self.assertIn('حساب', r.content.decode('utf-8'))

    def test_bad_filter_refused(self):
        r = self.client.get(self.url, {'account': '999999', 'export': 'xlsx',
                                       'fy': self.fy.pk})
        self.assertEqual(r.status_code, 400)

    def test_export_requires_perm(self):
        self._grant(['report.view'])
        r = self.client.get(self.url, {'account': self.bank.pk,
                                       'export': 'xlsx', 'fy': self.fy.pk})
        self.assertEqual(r.status_code, 403)

    def test_button_only_with_account_and_perm(self):
        """دکمه فقط وقتی معنا دارد که حسابی انتخاب شده باشد."""
        self._grant(['report.view', 'report.export'])
        # بدون حسابِ انتخاب‌شده نه دکمه‌ای هست نه لینکی با ``export=xlsx``.
        body = self.client.get(self.url).content.decode()
        self.assertNotIn('خروجی Excel', body)
        self.assertNotIn('export=xlsx', body)
        body = self.client.get(self.url, {'account': self.bank.pk,
                                          'fy': self.fy.pk}).content.decode()
        self.assertIn('خروجی Excel', body)
        self.assertIn('export=xlsx', body)
        # لینکِ خروجی باید فیلترِ جاری را با خود ببرد، وگرنه فایلِ بی‌حساب می‌گیریم.
        self.assertIn(f'account={self.bank.pk}', body)
        self._grant(['report.view'])
        self.assertNotIn('خروجی Excel',
                         self.client.get(self.url, {'account': self.bank.pk}).content.decode())

    def test_missing_export_perm_is_403_regardless_of_filters(self):
        """گیت *جلوتر* از ردودِ فیلتر صدا زده می‌شود.

        اگر دیر صدا زده شود، کاربرِ بی‌مجوز با فیلترِ خراب ``400`` می‌گیرد و با
        فیلترِ درست ``403``؛ آن‌وقت پاسخ به دادهٔ درخواست وابسته می‌شود و وضعیتِ
        داخلی صفحه برای کسی که مجوزِ خروجی ندارد هم فاش می‌شود. هر سه حالت باید
        یک‌جور ``403`` باشد.
        """
        self._grant(['report.view'])   # دیدنِ صفحه آری، خروجی اکسل نه
        for extra in ({}, {'account': '999999'}, {'account': self.bank.pk}):
            params = dict(extra, export='xlsx', fy=self.fy.pk)
            r = self.client.get(self.url, params)
            self.assertEqual(r.status_code, 403,
                             msg=f'{params} → {r.status_code}')


class SheetSpecTests(SimpleTestCase):
    """سازنده‌های برگه: ساختار باید با سرتیترها بخواند و با صفحه یکی باشد.

    ``build`` سطر را به هر طولی که باشد جا می‌دهد؛ اگر ``rows`` و ``headers``
    از هم جدا بیفتند ستون‌ها جابه‌جا می‌نشینند و فایل بی‌صدا «غلولی» می‌شود
    (عدد در ستون متن، AutoFilter روی دامنهٔ اشتباه). این‌جا همان چیزی را
    قفل می‌کنیم که ``build`` نمی‌تواند: هم‌طول بودنِ ردیف‌ها، اعتبارِ
    ایندکس‌های ``money``، و یکی بودنِ سرتیترها با جدولِ HTML.
    """

    MONEY_HEADS = ('بدهکار', 'بستانکار')

    @staticmethod
    def _ledger_sheet():
        return xlsx.account_ledger_sheets({
            'account': None, 'party': None, 'as_of': None,
            'statement': {
                'rows': [{'date': date(2026, 4, 10), 'voucher': None, 'party': None,
                          'debit': Decimal('1000'), 'credit': Decimal('0'),
                          'running': Decimal('1000'), 'sign': 'debtor'}],
                'opening': Decimal('0'), 'opening_type': 'zero',
                'total_debit': Decimal('1000'), 'total_credit': Decimal('0'),
                'closing': Decimal('1000'), 'closing_type': 'debtor',
                'empty': False, 'equation_ok': True},
        })[0]

    @staticmethod
    def _journal_sheet():
        """روزنامه با یک سندِ دو‌قلمی: قلم‌ها *تخت* می‌آیند نه بلوک سند."""
        voucher = type('V', (), {'pk': 17})()
        return xlsx.journal_sheets({
            'account': None, 'as_of': None, 'fiscal_year': None,
            'data': {
                'rows': [{'date': date(2026, 4, 10), 'voucher': voucher, 'number': None,
                          'lines': [
                              {'account': type('A', (), {'code': '1101', 'name': 'بانک'})(),
                               'party': None, 'description': 'بابت فروش',
                               'debit': Decimal('1000'), 'credit': Decimal('0')},
                              {'account': type('A', (), {'code': '4101', 'name': 'فروش'})(),
                               'party': None, 'description': '—',
                               'debit': Decimal('0'), 'credit': Decimal('1000')}]}],
                'shown_debit': Decimal('1000'), 'shown_credit': Decimal('1000'),
                'total_debit': Decimal('1000'), 'total_credit': Decimal('1000'),
                'lines_count': 2, 'vouchers_count': 1,
                'account_filtered': False, 'truncated': False,
                'balanced': True, 'ties_to_vouchers': True},
        })[0]

    @staticmethod
    def _tb_sheet():
        return xlsx.trial_balance_sheets({
            'tb': {'rows': [{'account': type('A', (), {'code': '1101', 'name': 'صندوق'})(),
                             'debit': Decimal('1000'), 'credit': Decimal('0'),
                             'balance': Decimal('1000'), 'balance_type': 'debtor'}],
                   'total_debit': Decimal('1000'), 'total_credit': Decimal('0'),
                   'balanced': True, 'foreign_account_lines': 0}})[0]

    def _assert_wellformed(self, sheet):
        headers = sheet['headers']
        self.assertTrue(sheet['name'])
        self.assertLessEqual(len(sheet['name']), 31)
        self.assertTrue(headers)
        for key, lines in (('rows', sheet.get('rows')),
                           ('summary', xlsx._rows_of(sheet, 'summary')),
                           ('totals', xlsx._rows_of(sheet, 'totals'))):
            for line in lines or []:
                self.assertEqual(len(line), len(headers),
                                 msg=f'{key}: سطر با {len(line)} خانه هم‌طولِ '
                                     f'{len(headers)} سرتیتر نیست: {line!r}')
        for idx in sheet.get('money') or []:
            self.assertLess(idx, len(headers), msg=f'money[{idx}] بیرونِ جدول است')
            self.assertTrue(headers[idx] in self.MONEY_HEADS or 'مانده' in headers[idx],
                            msg=f'ستونِ پولی {idx} = {headers[idx]!r} پولی نیست')

    def test_sheet_specs_are_wellformed(self):
        for sheet in (self._ledger_sheet(), self._tb_sheet(), self._journal_sheet()):
            with self.subTest(sheet=sheet['name']):
                self._assert_wellformed(sheet)

    @staticmethod
    def _html_heads(template):
        import re
        from pathlib import Path
        from django.conf import settings
        path = Path(settings.BASE_DIR) / 'finreports' / 'templates' / 'finreports' / template
        return [t.strip() for t in re.findall(r'<th[^>]*>([^<]*)</th>',
                                              path.read_text(encoding='utf-8'))]

    def test_trial_balance_headers_match_html(self):
        """تراز: ستون‌های فایل عیناً همان ستون‌های جدول صفحه‌اند."""
        page = self._html_heads('trial_balance.html')
        self.assertEqual(self._tb_sheet()['headers'], page)

    def test_ledger_headers_match_html_plus_sign(self):
        """گردش حساب: هفت ستونِ اول عیناً جدول صفحه، و «نوع مانده» افزودهٔ مستند.

        در HTML علامتِ مانده با کلاس CSS (``class="num debtor"``) نشان داده
        می‌شود و اکسل CSS ندارد؛ پس ستونِ متنیِ «نوع مانده» تنها راهِ رساندنِ
        همان اطلاعات است. اگر صفحه ستونی کم/زیاد کند این تست می‌شکند و آدم را
        وادار می‌کند فایل را هم هماهنگ کند — نه این‌که بی‌صدا واگرا بمانند.
        """
        page = self._html_heads('account_ledger.html')
        headers = self._ledger_sheet()['headers']
        self.assertEqual(headers[:len(page)], page)
        self.assertEqual(headers[len(page):], ['نوع مانده'])

    def test_journal_headers_match_html(self):
        """روزنامه: هفت ستون، *بدون* ستون افزوده.

        برعکسِ دفتر معین اینجا جایی برای «نوع مانده» نیست (ردیف‌های روزنامه
        ``running`` ندارند)، پس فایل باید عیناً همان جدول صفحه باشد. اگر روزی
        صفحه ستونی اضافه کند، این تست می‌گوید فایل هم باید اضافه کند.
        """
        page = self._html_heads('journal.html')
        sheet = self._journal_sheet()
        self.assertEqual(sheet['headers'], page)
        # جدول تخت است: هر قلم یک ردیف، بدون سطرِ سر و بدون سطرِ خالیِ بین‌شان.
        self.assertEqual(len(sheet['rows']), 2)
        for line in sheet['rows']:
            self.assertEqual(line[1], '17')      # شمارهٔ سند متن است نه عدد


class JournalXlsxTests(GrantMixin, SheetReaderMixin, LedgerTestMixin, TestCase):
    """خروجی Excelِ روزنامهٔ کل: مسیر HTML، دانلود واقعی، و گیتِ *جلوتر از* فیلتر.

    تستِ آخر مهم است: ``xlsx.ensure`` باید *قبل از* بررسیِ پارامترهای خراب
    اجرا شود. اگر برعکس باشد، کاربرِ بی‌مجوز با ``?account=999`` پاسخ ``400``
    می‌گیرد — یعنی هم وضعیتِ داخلی صفحه فاش می‌شود و هم «۴۰۰» به او می‌گوید
    داده هست ولی آدرس بد است. پاسخ باید برای هر فیلتری یک‌جور ``403`` باشد.
    """

    def setUp(self):
        super().setUp()
        self.url = reverse('finreports:journal')
        self._grant(['report.view', 'report.export'])
        self.voucher = finalize_voucher(
            self.make_voucher([(self.bank, Decimal('1000'), Decimal('0')),
                               (self.sales, Decimal('0'), Decimal('1000'))],
                              when=date(2026, 4, 10)),
            self.user)

    def _sheet(self, **params):
        params.setdefault('fy', self.fy.pk)
        params['export'] = 'xlsx'
        r = self.client.get(self.url, params)
        self.assertEqual(r.status_code, 200)
        return openpyxl.load_workbook(io.BytesIO(r.content)).worksheets[0]

    def test_html_default(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_download_and_sheet_title(self):
        r = self.client.get(self.url, {'fy': self.fy.pk, 'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], xlsx.CONTENT_TYPE)
        self.assertEqual(r['Cache-Control'], 'no-store')
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        ws = wb.worksheets[0]
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws['A1'].value, 'روزنامهٔ کل')
        self.assertEqual(ws.title, 'روزنامهٔ کل')

    def test_one_row_per_line_and_groupable_voucher(self):
        """قلم‌ها تخت: دو قلم = دو ردیف، و شمارهٔ سند در هر دو تکرار شده.

        سطرِ سر/سطرِ خالیِ بین بلوک‌ها دامنهٔ AutoFilter را از اولین سطر خالی
        تمام می‌کرد؛ آن‌وقت گروه‌بندی روی ستون «سند» نصف اسناد را جا می‌انداخت.
        """
        ws = self._sheet()
        rows = self._data_rows(ws)
        self.assertEqual(len(rows), 2)
        numbers = [ws.cell(r, self._column(ws, 'سند')).value for r in rows]
        # ستون «سند» شمارهٔ *سند* است (``Voucher.number``) نه ``pk``؛ اگر روزی
        # سند شماره نداشته باشد سرویس به ``pk`` برمی‌گردد تا سلول خالی نماند.
        self.assertEqual(numbers, [str(self.voucher.number)] * 2)
        self.assertTrue(all(ws.cell(r, self._column(ws, 'سند')).data_type == 's'
                            for r in rows))

    def test_two_totals_rows(self):
        """جمعِ نمایش‌داده‌شده و جمعِ کلِ دوره دو ردیف‌اند، نه یکی.

        با فیلترِ حساب این دو از هم جدا می‌شوند؛ یکی‌کردنشان عددی می‌ساخت که
        به هیچ فیلتری جواب نمی‌دهد.
        """
        ws = self._sheet()
        labels = [row[0].value for row in ws.iter_rows(min_col=1, max_col=1)]
        self.assertIn('جمعِ اسنادِ نمایش‌داده‌شده', labels)
        self.assertIn('جمعِ کلِ دوره (همهٔ حساب‌ها)', labels)

    def test_button_only_with_perm(self):
        body = self.client.get(self.url).content.decode()
        self.assertIn('خروجی Excel', body)
        self._grant(['report.view'])
        self.assertNotIn('خروجی Excel', self.client.get(self.url).content.decode())

    def test_missing_export_perm_is_403_regardless_of_filters(self):
        """بی‌مجوز → ``403`` برای *هر* فیلتری؛ نه ``400`` و نه ``500``.

        چهار حالت: بی‌فیلتر، حسابِ نامعتبر، سالِ مالیِ نامعتبر، و تاریخِ خراب.
        همه باید یک پاسخ بدهند وگرنه گیت بعد از پارس‌کردنِ ورودی اجرا شده است.
        """
        self._grant(['report.view'])
        cases = (
            {},
            {'account': '999999'},
            {'fy': '999999'},
            {'as_of': 'نه-تاریخ-است'},
            {'account': '999999', 'fy': '999999', 'as_of': 'نه-تاریخ-است'},
        )
        for params in cases:
            with self.subTest(**params):
                r = self.client.get(self.url, dict(params, export='xlsx'))
                self.assertEqual(r.status_code, 403)

    def test_bad_filter_with_perm_is_400(self):
        """با مجوز، فیلترِ خراب ``400`` می‌دهد نه فایلِ بی‌ربط (``refuse``)."""
        r = self.client.get(self.url, {'account': '999999', 'export': 'xlsx'})
        self.assertEqual(r.status_code, 400)


class PlBsXlsxTests(GrantMixin, SheetReaderMixin, LedgerTestMixin, TestCase):
    """خروجی Excelِ صورت سود و زیان و ترازنامه.

    چیزی که اینجا مهم است «فایل ساخته شد» نیست؛ سه چیز دیگر است:

    * ستون‌های پولی باید *عدد* باشند (وگرنه جمع‌کردن در اکسل کار نمی‌کند) و
      ستون «سهم» باید متن بماند — درصد را اگر عدد بگذاری کاربر با قالبِ پولی
      «۷۰۰,۰۰۰ ٪» می‌بیند.
    * ردیف‌های «کنترل» (جمع، تراز، کراس‌چک) نباید *داده* شمرده شوند؛ دامنهٔ
      ``AutoFilter`` که ``build`` روی جدول می‌گذارد باید فقط قلم‌ها را بگیرد.
    * گیتِ مجوز باید *قبل از* پارسِ فیلتر اجرا شود (دقیقاً مثل روزنامه):
      کاربرِ بی‌مجوز با ``?start=abc`` باید ``403`` بگیرد نه ``400``.
    """

    def setUp(self):
        super().setUp()
        self.pl_url = reverse('finreports:pnl')
        self.bs_url = reverse('finreports:balance_sheet')
        # ``report.financial`` هم لازم است: خودِ صفحهٔ سود و زیان و ترازنامه
        # بی‌آن ۴۰۳ می‌دهند، پس تستِ «دکمه» بدون آن معنایی ندارد.
        self._grant(['report.view', 'report.financial', 'report.export'])
        finalize_voucher(
            self.make_voucher([(self.bank, Decimal('1000'), Decimal('0')),
                               (self.sales, Decimal('0'), Decimal('1000'))]),
            self.user)
        finalize_voucher(
            self.make_voucher([(self.expense, Decimal('300'), Decimal('0')),
                               (self.bank, Decimal('0'), Decimal('300'))],
                              when=date(2026, 5, 1)),
            self.user)

    # خواندن برچسب‌محور (نه شمارهٔ سطر) — همان منطق ``SheetReaderMixin``
    @staticmethod
    def _header(ws, first='کد'):
        for row in ws.iter_rows(min_col=1, max_col=1):
            if row[0].value == first:
                return row[0].row
        raise AssertionError(f'سربرگ «{first}» در فایل نیست')

    def _column(self, ws, name, first='کد'):
        head = self._header(ws, first)
        for cell in ws[head]:
            if cell.value == name:
                return cell.column
        raise AssertionError(f'ستون «{name}» نیست')

    def _values(self, ws, name, first='کد'):
        """مقدارهای یک ستون، از سطر زیر سربرگ تا اولین سطر خالی."""
        col = self._column(ws, name, first)
        head = self._header(ws, first)
        out = []
        for row in ws.iter_rows(min_row=head + 1, min_col=col, max_col=col):
            if row[0].value is None:
                break
            out.append(row[0].value)
        return out

    def _labels(self, ws, first='کد'):
        """همهٔ سطرهای ستون اول زیر سربرگ (جمع و ردیف‌های کنترل هم هست)."""
        head = self._header(ws, first)
        return [row[0].value for row in ws.iter_rows(min_row=head, min_col=1, max_col=1)
                if row[0].value is not None]

    def _cell(self, ws, label, name, first='کد'):
        """سلولِ سطرِ «label» در ستونِ «name» — خواندن برچسب‌محور."""
        col = self._column(ws, name, first)
        head = self._header(ws, first)
        for row in ws.iter_rows(min_row=head + 1, min_col=1, max_col=col):
            if row[0].value == label:
                return ws.cell(row=row[0].row, column=col).value
        raise AssertionError(f'سطر «{label}» در فایل نیست')

    def _workbook(self, url, **params):
        params['export'] = 'xlsx'
        r = self.client.get(url, params)
        self.assertEqual(r.status_code, 200)
        return openpyxl.load_workbook(io.BytesIO(r.content))

    # ---- صورت سود و زیان ------------------------------------------------
    def test_pnl_sheets(self):
        wb = self._workbook(self.pl_url)
        self.assertEqual(wb.sheetnames, ['درآمد', 'هزینه', 'خلاصه'])
        ws = wb['درآمد']
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws['A1'].value, 'صورت سود و زیان')

    def test_pnl_money_is_number_and_share_is_text(self):
        ws = self._workbook(self.pl_url)['درآمد']
        amounts = self._values(ws, 'مبلغ')
        shares = self._values(ws, 'سهم از کل٪')
        self.assertEqual(amounts[0], 1000)          # سطرِ داده، نه سطرِ جمع
        self.assertTrue(all(isinstance(v, (int, float)) for v in amounts))
        self.assertTrue(all(isinstance(v, str) and v.endswith('٪') for v in shares))

    def test_pnl_totals_and_net(self):
        wb = self._workbook(self.pl_url)
        income = wb['درآمد']
        self.assertIn('جمع درآمد', self._labels(income))
        self.assertEqual(self._values(income, 'مبلغ')[-1], 1000)
        summary = wb['خلاصه']
        self.assertIn('سود (زیان) خالص', self._labels(summary, 'عنوان'))
        self.assertEqual(self._cell(summary, 'سود (زیان) خالص', 'مبلغ', 'عنوان'), 700)
        self.assertEqual(self._cell(summary, 'کل درآمد', 'مبلغ', 'عنوان'), 1000)
        self.assertEqual(self._cell(summary, 'کل هزینه', 'مبلغ', 'عنوان'), 300)

    # ---- ترازنامه -------------------------------------------------------
    def test_bs_sheets(self):
        wb = self._workbook(self.bs_url)
        self.assertEqual(wb.sheetnames, ['ترازنامه', 'کنترل و سازگاری'])
        self.assertEqual(wb['ترازنامه']['A1'].value, 'ترازنامه')

    def test_bs_money_columns_are_numbers(self):
        ws = self._workbook(self.bs_url)['ترازنامه']
        head = self._header(ws, 'گروه')
        for name in ('مانده', 'ماندهٔ اول دوره', 'گردش دوره'):
            col = self._column(ws, name, 'گروه')
            values = [cell.value for row in ws.iter_rows(min_row=head + 1, min_col=col,
                                                        max_col=col)
                      for cell in row if isinstance(cell.value, (int, float))]
            self.assertTrue(values, f'ستون «{name}» هیچ عددی ندارد')

    def test_bs_totals_and_equation_are_rows(self):
        ws = self._workbook(self.bs_url)['ترازنامه']
        labels = self._labels(ws, 'گروه')
        for label in ('جمع دارایی', 'جمع بدهی', 'جمع سرمایه (با نتیجهٔ انباشته)'):
            self.assertIn(label, labels)
        check = self._workbook(self.bs_url)['کنترل و سازگاری']
        check_labels = self._labels(check, 'مورد')
        for label in ('تراز آزمایشی', 'معادلهٔ ترازنامه', 'سازگاری با صورت سود و زیان'):
            self.assertIn(label, check_labels)

    def test_button_only_with_perm(self):
        for url in (self.pl_url, self.bs_url):
            body = self.client.get(url).content.decode()
            self.assertIn('خروجی Excel', body)
            self.assertIn('export=xlsx', body)
        self._grant(['report.view', 'report.financial'])
        for url in (self.pl_url, self.bs_url):
            self.assertNotIn('خروجی Excel', self.client.get(url).content.decode())

    def test_missing_export_perm_is_403_regardless_of_filters(self):
        """بی‌مجوز → ``403`` برای هر فیلتری؛ نه ``400`` و نه ``500``."""
        # ``report.financial`` می‌ماند تا گیتِ *خروجی* سنجیده شود، نه گیتِ
        # «دیدنِ صفحهٔ مالی» — آن یکی بی‌این مجوز خودبه‌خود ۴۰۳ می‌دهد و
        # تست، بی‌آنکه چیزی ثابت شود، سبز می‌شود.
        self._grant(['report.view', 'report.financial'])
        for url, bad in ((self.pl_url, {'start': 'نه-تاریخ-است'}),
                         (self.bs_url, {'as_of': 'نه-تاریخ-است'})):
            for params in ({}, bad, dict(bad, fy='999999')):
                with self.subTest(url=url, **params):
                    r = self.client.get(url, dict(params, export='xlsx'))
                    self.assertEqual(r.status_code, 403)

    def test_bad_filter_with_perm_is_refused(self):
        """با مجوز ولی فیلتر خراب: فایلِ «با عددِ بی‌ربط» ساخته نمی‌شود."""
        r = self.client.get(self.pl_url, {'start': 'نه-تاریخ-است', 'export': 'xlsx'})
        self.assertEqual(r.status_code, 400)
        r = self.client.get(self.bs_url, {'as_of': 'نه-تاریخ-است', 'export': 'xlsx'})
        self.assertEqual(r.status_code, 400)

    def test_html_default_unchanged(self):
        for url in (self.pl_url, self.bs_url):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertNotIn('attachment', r.get('Content-Disposition', ''))
