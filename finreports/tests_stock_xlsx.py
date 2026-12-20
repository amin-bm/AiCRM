# -*- coding: utf-8 -*-
"""تستِ خروجی Excel دو گزارشِ انبار: «ارزش ریالی موجودی» و «مغایرت‌گیری».

سه ادعا اینجا ثابت می‌شود (همان سه چیزی که در خودِ گزارش‌ها خط قرمز است):

۱. کاربرِ بدون مجوز ``stock.value`` فایل می‌گیرد ولی *هیچ* سرستون پولی‌اش
   در فایل نیست — پنهان‌کاری با CSS نیست، ستون اصلاً ساخته نمی‌شود.
۲. با مجوز، ستون‌های پولی «عدد» اکسل‌اند (نه رشته) و ``number_format``
   پولی دارند؛ یعنی جمع‌پذیر و قابل محاسبه‌اند.
۳. گیتِ ``report.export`` پیش از هر تصمیمی دربارهٔ فیلتر جواب می‌دهد:
   کاربرِ بی‌مجوز ``403`` می‌گیرد، نه ``400`` و نه ``200``.

ستون‌ها با *نام* جسته می‌شوند نه با شماره؛ چیدمان تصمیمِ ``build`` است و
تستی که «سطر ۹ = داده» بنویسد با هر تغییرِ چیدمان می‌شکند در حالی که
فایل سالم است.
"""
import io
from decimal import Decimal
from types import SimpleNamespace as NS

import openpyxl
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import CompanyMember, Role
from companies.models import Company
from inventory.models import Product, StockBalance, Warehouse
from ledger.models import AccountRole, MemberAccess

from finreports.services import xlsx

User = get_user_model()

#: واژه‌هایی که هر سرستونِ پولی باید یکی‌شان را داشته باشد.
MONEY_WORDS = ('ارزش', 'ریال', 'مبلغ', 'اختلاف', 'ماندهٔ دفتر',
               'سند صادر نشده', 'بدون توضیح')


def _is_money_head(text):
    return any(w in str(text or '') for w in MONEY_WORDS)


def _headers(ws):
    """سرستون‌های اولین سطرِ سربرگِ هر برگه (نام‌ها، به ترتیب ستون)."""
    out = []
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
        names = [c.value for c in row if c.value not in (None, '')]
        if any(isinstance(v, str) and _is_money_head(v) for v in names) or \
           any(v == 'کد کالا' for v in names):
            out.append([(c.column, c.value) for c in row if c.value not in (None, '')])
            break
    return out[0] if out else []


def _money_cells(ws, heads):
    """همهٔ خانه‌های زیر ستون‌های پولی (سطرِ داده به پایین)."""
    cols = [col for col, name in heads if _is_money_head(name)]
    cells = []
    for col in cols:
        for cell in ws.iter_rows(min_col=col, max_col=col, min_row=1,
                                 max_row=ws.max_row):
            cells.extend(cell)
    return cells


def _text_of(wb):
    """همهٔ متنِ فایل در یک رشته (برای جست‌وجوی هشدارها و وضعیت‌ها)."""
    return ' '.join(str(c.value) for ws in wb.worksheets for r in ws.iter_rows()
                    for c in r if c.value)


def _money_cells_rendered(wb):
    """سلول‌هایی که *قالبِ پولی* دارند.

    این معیارِ قطعیِ «پول در فایل هست» است، نه گشتنِ متن میان همهٔ سلول‌ها:
    خودِ هشدارهای داخل فایل هم واژهٔ «ریال» دارند (مثلاً «ستون‌های ریالی
    نیامده‌اند») و جست‌وجوی متنی آن‌ها را به‌عنوان نشتی جا می‌زند. ``build``
    قالب پولی را فقط روی خانه‌های عددیِ ستون‌های ``money`` می‌گذارد.
    """
    return [c for ws in wb.worksheets for r in ws.iter_rows() for c in r
            if c.number_format == xlsx.MONEY_FMT]


def _assert_no_money(sheets):
    """«هیچ پولی» یعنی: نه سرستون پولی، نه ایندکس پولی، نه سلولِ پولی."""
    for spec in sheets:
        for head in spec.get('headers') or []:
            assert not _is_money_head(head), f'سرستون پولی {head!r} لو رفت'
        assert not spec.get('money'), 'ایندکس ستون پولی با وجود بی‌مجوز مانده'
    leaked = _money_cells_rendered(_workbook(sheets))
    assert not leaked, f'عددِ پولی در فایل است: {leaked[0].value!r}'


def _row_with(ws, text):
    """ردیفی که اولین خانه‌اش به ``text`` ختم می‌شود (برای یافتنِ جمع‌ها)."""
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and str(cell.value).strip().endswith(text):
                return [c.value for c in row]
    raise AssertionError(f'ردیفی با «{text}» در فایل نیست')


def _workbook(sheets):
    buf = io.BytesIO()
    xlsx.build(sheets, title='تست').save(buf)
    return openpyxl.load_workbook(io.BytesIO(buf.getvalue()))


class _FakeBalance:
    """``StockBalance`` را با همان فیلدهایی که سازنده می‌خواند بازسازی می‌کند."""

    def __init__(self, wh, code, name, sku, unit, qty, cost, value):
        self.warehouse = NS(name=wh)
        self.product = NS(code=code, name=name, sku=sku, unit=unit)
        self.qty = Decimal(qty)
        self.avg_cost = Decimal(cost)
        self.value = Decimal(value)


def _sv_ctx(show_value, empty=False):
    """کانتکستِ دست‌سازی‌شدهٔ ``stock_value`` — بدون دیتابیس."""
    if empty:
        sv = {'rows': [], 'by_product': [], 'by_warehouse': [], 'total_qty': Decimal('0'),
              'item_count': 0, 'product_count': 0, 'warehouse_count': 0,
              'empty': True, 'show_value': show_value}
        if show_value:
            sv['total_value'] = Decimal('0')
    else:
        rows = [_FakeBalance('انبار مرکزی', '1', 'کالا ۱', 'P1', 'عدد', '10', '1000', '10000'),
                _FakeBalance('انبار دوم', '2', 'کالا ۲', 'P2', 'کیلوگرم', '5', '200', '1000')]
        sv = {'rows': rows,
              'by_product': [{'product': NS(code='1', name='کالا ۱', sku='P1', unit='عدد'),
                              'unit': 'عدد', 'qty': Decimal('13'),
                              'value': Decimal('13000'), 'warehouses': 2}],
              'by_warehouse': [{'warehouse': NS(name='انبار مرکزی'), 'qty': Decimal('10'),
                                'value': Decimal('10000'), 'items': 1},
                               {'warehouse': NS(name='انبار دوم'), 'qty': Decimal('5'),
                                'value': Decimal('1000'), 'items': 1}],
              'total_qty': Decimal('15'), 'item_count': 2, 'product_count': 1,
              'warehouse_count': 2, 'empty': False, 'show_value': show_value}
        if show_value:
            sv['total_value'] = Decimal('14000')
    return {'warehouse': None, 'sv': sv, 'show_value': show_value}


class StockValueSheetTests(SimpleTestCase):
    def test_builds_three_sheets_and_opens(self):
        wb = _workbook(xlsx.stock_value_sheets(_sv_ctx(True)))
        self.assertEqual(len(wb.worksheets), 3)

    def test_money_columns_hidden_without_permission(self):
        """``show_value=False`` → هیچ سرستون و هیچ سلولِ پولی در فایل نیست."""
        _assert_no_money(xlsx.stock_value_sheets(_sv_ctx(False)))

    def test_money_columns_visible_and_numeric_with_permission(self):
        wb = _workbook(xlsx.stock_value_sheets(_sv_ctx(True)))
        ws = wb.worksheets[0]
        heads = _headers(ws)
        self.assertTrue([n for _, n in heads if _is_money_head(n)])
        money = [c for c in _money_cells(ws, heads) if isinstance(c.value, (int, float))]
        self.assertTrue(money, 'ستون پولی عدد نیست')
        self.assertTrue(all(c.number_format == xlsx.MONEY_FMT for c in money))

    def test_totals_row_present(self):
        wb = _workbook(xlsx.stock_value_sheets(_sv_ctx(True)))
        ws = wb.worksheets[0]
        row = _row_with(ws, 'جمع')
        self.assertTrue(any(isinstance(v, (int, float)) for v in row))

    def test_empty_stock_still_builds_with_warning(self):
        """«داده نیست» فایلِ بی‌توضیح نمی‌شود؛ هشدار داخل فایل است."""
        sheets = xlsx.stock_value_sheets(_sv_ctx(True, empty=True))
        self.assertTrue(sheets)
        wb = _workbook(sheets)
        text = ' '.join(str(c.value) for ws in wb.worksheets for r in ws.iter_rows()
                        for c in r if c.value)
        self.assertIn('موجودی', text)


class _FakeReconRow(dict):
    """ردیفِ مغایرت‌گیری — با همان شکلی که ``stockrecon._row`` می‌سازد.

    سرویس ردیف را *دیکشنری* می‌دهد و سازنده با ``row.get(...)`` می‌خواند؛
    آبجکتِ ساده این‌جا فایل را می‌شکست. ``__getattr__`` فقط برای خواندنِ
    ``row.account.code`` در تست‌هاست، نه در مسیرِ واقعی.
    """

    def __init__(self, code, name, stock, ledger, gap):
        super().__init__(account=NS(code=code, name=name), code=code, name=name,
                         stock_value=stock, ledger_balance=ledger, gap=gap,
                         unposted=Decimal('0'), unposted_count=0, movements=0,
                         unexplained=gap, unassigned=Decimal('0'),
                         balanced=gap == Decimal('0'), has_diff=gap != Decimal('0'))

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)


def _recon_ctx(show_value, gap=Decimal('0'), has_diff=False, unassigned=False):
    """کانتکستِ ساختگی، مطابقِ *قراردادِ واقعیِ* ``stockrecon.build``.

    ``balanced`` و ``has_diff`` داخلِ ``totals`` هستند (نه بیرونش)؛ اکسل هم
    هشدارِ بالای فایل و هم وضعیتِ سطرِ جمع را از همان‌جا می‌خواند. اگر در
    جای اشتباه بگذاریم، تست سبز می‌شود ولی هیچ‌کدام از این دو را نمی‌سنجد.
    """
    acc = [_FakeReconRow('1201', 'موجودی کالا', Decimal('1000'),
                         Decimal('1000') - gap, gap)]
    totals = {'stock': Decimal('1000'), 'ledger': Decimal('1000') - gap,
              'unposted': Decimal('0'), 'unposted_count': 0, 'movements': 0,
              'unknown_movement_types': 0,
              'gap': gap, 'unexplained': gap,
              'unassigned': Decimal('999') if unassigned else Decimal('0')}
    if not show_value:
        for k in list(totals):
            totals[k] = None
        for k in ('stock_value', 'ledger_balance', 'gap', 'unposted',
                  'unexplained', 'unassigned'):
            acc[0][k] = None
    # بدونِ پول، ادعای «توازن» بی‌معناست؛ فقط هشدارِ «مجوز ندارید» می‌آید.
    totals['balanced'] = bool(show_value) and not (has_diff or unassigned)
    totals['has_diff'] = not totals['balanced']
    recon = {'accounts': acc, 'totals': totals, 'by_product': [], 'warehouses': [],
             'money_visible': show_value,
             'settings': {'default_account': None, 'costing_method': ''},
             'generated_at': None}
    return {'recon': recon, 'show_value': show_value, 'include_empty': True}


class StockReconSheetTests(SimpleTestCase):
    def test_builds_and_opens(self):
        wb = _workbook(xlsx.stock_recon_sheets(_recon_ctx(True)))
        self.assertTrue(wb.worksheets)

    def test_money_hidden_without_permission(self):
        _assert_no_money(xlsx.stock_recon_sheets(_recon_ctx(False)))

    def test_gap_row_and_warning_when_diff(self):
        """اختلاف هم در *سطر* دیده می‌شود (وضعیت) و هم در *هشدارِ* بالای فایل."""
        sheets = xlsx.stock_recon_sheets(_recon_ctx(True, gap=Decimal('250'), has_diff=True))
        text = _text_of(_workbook(sheets))
        self.assertIn('دارای اختلاف', text)
        self.assertIn('برابر نیست', text)      # هشدارِ عدم‌توازن

    def test_balanced_recon_has_no_diff_word_as_warning(self):
        """هشدارِ عدم‌توازن وقتی همه‌چیز می‌خواند نباید بیاید (هشدارِ الکی = بی‌ارزش)."""
        text = _text_of(_workbook(xlsx.stock_recon_sheets(_recon_ctx(True))))
        self.assertIn('متوازن', text)
        self.assertNotIn('برابر نیست', text)


class StockXlsxViewTests(TestCase):
    """مسیر کامل: ویو + فایل واقعی + گیت مجوز."""

    def setUp(self):
        self.company = Company.objects.create(name='شرکت الف')
        self.user = User.objects.create_user(username='sv-xlsx', password='Passw0rd!')
        self.member = CompanyMember.objects.create(
            user=self.user, company=self.company, role=Role.EMPLOYEE)
        self.wh = Warehouse.objects.create(company=self.company, name='انبار مرکزی')
        self.p1 = Product.objects.create(company=self.company, name='کالا ۱', sku='P1')
        StockBalance.objects.create(
            company=self.company, warehouse=self.wh, product=self.p1,
            qty=Decimal('10'), avg_cost=Decimal('1000'), value=Decimal('10000'))
        self.client.force_login(self.user)

    def _grant(self, *perms):
        """مجوزهای نقشِ عضو را *دقیقاً* به ``perms`` می‌رساند.

        دو قید، پیاده‌سازی را تعیین می‌کنند:

        * ``MemberAccess`` برای هر عضو *یکی* است (OneToOne روی ``member``)، پس
          ساختنِ ردیفِ دوم ``IntegrityError`` می‌دهد؛
        * «نقشِ تازه بساز و ``MemberAccess`` را جابه‌جا کن» هم جواب نمی‌دهد:
          ``test_buttons_only_with_perm`` دو بار صدا زده می‌شود و اگر
          فراخوانی دوم نقش را عوض کند، ``report.view`` از دست می‌رود و
          خودِ صفحه ۴۰۳ می‌شود — یعنی تست به‌جای سنجیدنِ دکمه، به دروازهٔ
          صفحه نگاه می‌کرد. «جمع کردن» هم بد است: دورِ بعدِ حلقه،
          ``report.export`` از دورِ قبل باقی می‌ماند و دکمهٔ بی‌مجوز
          دیده می‌شود.

        پس: اولین صدا نقش می‌سازد، بعدی‌ها فقط ``permissions`` را جایگزین
        می‌کنند. نام نقش دست‌نخورده می‌ماند چون ``uniq_account_role_name``
        روی (شرکت، نام) است و تغییر نام، ریسکِ بی‌دلیلِ تصادم می‌آورد.
        """
        access = (MemberAccess.objects
                  .select_related('role')
                  .filter(member=self.member)
                  .first())
        if access is None:
            role = AccountRole.objects.create(
                company=self.company, name='نقش ' + '+'.join(perms),
                permissions=list(perms))
            MemberAccess.objects.create(member=self.member, role=role)
            return
        access.role.permissions = list(perms)
        access.role.save(update_fields=['permissions'])

    def _download(self, url):
        r = self.client.get(url, {'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])
        return openpyxl.load_workbook(io.BytesIO(r.content))

    def test_stock_value_download_with_both_perms(self):
        self._grant('report.view', 'report.export', 'stock.value')
        wb = self._download(reverse('finreports:stock_value'))
        text = ' '.join(str(c.value) for ws in wb.worksheets for r in ws.iter_rows()
                        for c in r if c.value)
        self.assertIn('کالا ۱', text)
        self.assertTrue(any(_is_money_head(c.value)
                            for ws in wb.worksheets for r in ws.iter_rows() for c in r))

    def test_stock_value_download_without_stock_value_has_no_money(self):
        """``report.export`` هست ولی ``stock.value`` نیست → فایل بدون پول.

        معیار، *قالبِ پولیِ* سلول‌هاست نه متنشان؛ متنِ هشدارِ داخل فایل
        خودش واژهٔ «ریال» دارد و جست‌وجوی متنی آن را نشتی جا می‌زند.
        """
        self._grant('report.view', 'report.export')
        wb = self._download(reverse('finreports:stock_value'))
        self.assertFalse(_money_cells_rendered(wb), 'عددِ پولی در فایل است')

    def test_stock_value_missing_export_perm_is_403(self):
        self._grant('report.view', 'stock.value')
        r = self.client.get(reverse('finreports:stock_value'), {'export': 'xlsx'})
        self.assertEqual(r.status_code, 403)

    def test_stock_recon_download_with_both_perms(self):
        self._grant('report.view', 'report.export', 'stock.value')
        wb = self._download(reverse('finreports:stock_recon'))
        self.assertTrue(wb.worksheets)

    def test_stock_recon_missing_export_perm_is_403(self):
        self._grant('report.view', 'stock.value')
        r = self.client.get(reverse('finreports:stock_recon'), {'export': 'xlsx'})
        self.assertEqual(r.status_code, 403)

    def test_buttons_only_with_perm(self):
        """دکمهٔ خروجی فقط با ``report.export``؛ صفحه با ``report.view``.

        هر دور، مجموعهٔ مجوز را از نو می‌دهد (نه «اضافه») تا ``report.export``
        دورِ قبلی روی این URL نشت نکند. ``status_code`` هم صریح چک می‌شود:
        بدون آن، ۴۰۳ به‌جای «دکمه نبود» به‌شکل شکستِ پیغامِ نامرتبط دیده می‌شد.
        """
        for url in (reverse('finreports:stock_value'), reverse('finreports:stock_recon')):
            self._grant('report.view')
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertNotIn('خروجی Excel', r.content.decode())

            self._grant('report.view', 'report.export')
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertIn('خروجی Excel', r.content.decode())
