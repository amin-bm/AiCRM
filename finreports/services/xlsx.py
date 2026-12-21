# -*- coding: utf-8 -*-
"""خروجی Excel برای گزارش‌های مالی (``?export=xlsx``).

چرا xlsx و نه CSV: کاربرِ مالی فایل را در اکسل *جمع* می‌زند و فیلتر می‌کند.
CSV این دو را نمی‌دهد: عدد متن می‌شود (``SUM`` کار نمی‌کند) و راست‌چین/RTL
منتقل نمی‌شود. xlsx سه چیز اضافه می‌دهد: عددِ واقعی، ``rightToLeft`` و یک
سربرگ متادیتا (شرکت/سال مالی/زمان ساخت/هشدارها) تا فایلِ دانلودشده چند روز
بعد بی‌زمینه نماند و کسی عددِ بدونِ قید و شرط را به‌عنوان واقعیت نبیند.

قواعد:
- مجوز: ``report.export`` — نه ``report.view``. دیدنِ صفحه به‌تنهایی حقِ
  بیرون‌بردنِ داده از سیستم نیست؛ گیت *سمت سرور* چک می‌شود.
- هر سلولِ متنی صریحاً متن نوشته می‌شود (``set_explicit_value``) تا نامِ
  حسابی مثل ``=1+1`` یا ``@SUM(...)`` در اکسل به فرمول تبدیل و اجرا نشود
  (formula injection).
- ``Decimal`` → ``int``/``float``؛ فرمت ``#,##0.00`` نمایش را تضمین می‌کند.
- نام برگه به ۳۱ کاراکتر و کاراکترهای ممنوعِ اکسل (``[]:*?/\\``) کوتاه
  می‌شود، وگرنه اکسل فایل را «خراب» باز می‌کند.
- هر خروجی یک سطر ``AuditLog`` دارد (``_audit``). فایلِ دانلودشده دیگر
  برنمی‌گردد، پس «چه‌کسی چه گزارشی را با چه فیلتری بیرون برد» باید در جایی
  ثبت بماند؛ و اگر ثبت لاگ نشد، خروجی هم داده نمی‌شود.
"""
import io
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.utils import timezone
from core.utils import client_ip
from ledger.models import AuditLog
from ledger.services.audit import log_event
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ``SIDE_LABELS`` را از همان سرویس می‌خوانیم، نه از جدولِ تکراری: اگر این
# فایل جدولِ خودش را می‌ساخت، روزی که برچسبی عوض می‌شد صفحه و فایلِ اکسل
# یکی می‌شدند و یکی نمی‌ماند (کاربر همان فایل را به مدیر مالی می‌دهد).
from . import partyledger, cashbank

CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PERM_EXPORT = 'report.export'
MONEY_FMT = '#,##0.00'

_HEAD_FILL = PatternFill('solid', fgColor='1F3864')
_HEAD_FONT = Font(bold=True, color='FFFFFF')
_META_FONT = Font(color='555555', size=10)
_WARN_FONT = Font(bold=True, color='9C0006')
_TITLE_FONT = Font(bold=True, size=14)
_TOTAL_FONT = Font(bold=True)
_THIN = Side(style='thin', color='BFBFBF')
_BOX = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

_FORBIDDEN = '[]:*?/\\'


def wants(request):
    """آیا کاربر ``?export=xlsx`` خواسته است؟"""
    return (request.GET.get('export') or '') == 'xlsx'


def sheet_title(name):
    """نامِ بی‌خطرِ برگه: ≤۳۱ کاراکتر، بدون ``[]:*?/\\`` و بدون تکراریِ تهی."""
    out = ''.join(c for c in str(name) if c not in _FORBIDDEN).strip()
    return (out or 'گزارش')[:31]


def _unique_title(name, used):
    """نامِ *یکتایِ* برگه: ``sheet_title`` به‌تنهایی کافی نیست.

    ``sheet_title`` کاراکترهای ممنوع را برمی‌دارد و طول را به ۳۱ می‌رساند،
    ولی «یکتا» نیست؛ و دو برگه با یک نام فایل را در اکسل می‌شکند (پیام
    «فایل نیاز به تعمیر دارد»). این اتفاق تصادفی نیست: گزارشی که *به‌ازای
    هر حساب* یک برگه می‌سازد (نقد و بانک) دو حساب هم‌نام — یا دو نامی که
    بعد از برشِ ۳۱ کاراکتری به یک رشته می‌رسند — نام یکسان می‌گیرد. پس
    پسوند ``-2``، ``-3`` افزوده می‌شود و خودِ پسوند هم داخل سقف می‌ماند.

    ``used`` از بیرون می‌آید تا هر *فایل* شمارشِ خودش را داشته باشد.
    """
    base = sheet_title(name)
    out = base
    n = 2
    while out in used:
        suffix = f'-{n}'
        out = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(out)
    return out


def _num(value):
    """``Decimal`` → ``int``/``float``؛ هر چیز غیرعددی → ``None``.

    پول باید *عدد* نوشته شود نه متن؛ ولی رشتهٔ خالی یا ``'-'`` (مثل
    «بدون عدد» در ستون پولیِ بی‌مجوز) نباید به صفر تبدیل شود — آن سلول
    خالی می‌ماند تا صفرِ واقعی از «داده نشده» جدا بماند.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (int, float)):
        return value
    try:
        d = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, AttributeError, TypeError, ValueError):
        return None
    return _num(d)


def _text(value):
    if value is None:
        return ''
    return value if isinstance(value, str) else str(value)


def _put_number(cell, num):
    """عددیِ *قطعاً* عددی: رشتهٔ «۱۲۳» هم در اکسل جمع می‌شود، نه متن."""
    cell.value = num
    cell.data_type = 'n'
    cell.number_format = MONEY_FMT


def _put_text(cell, text):
    """متنی که هرگز فرمول نمی‌شود.

    defense در سمت سرور: نام حساب یا شرح سند که با ``=``/``+``/``-``/``@``
    شروع شود، با ``data_type='s'`` در فایل به‌صورت رشته نوشته می‌شود و اکسل
    هنگام بازکردن فایل آن را اجرا نمی‌کند (formula injection). openpyxl با
    ``cell.value = ...`` نوع را خودش حدس می‌زند، پس نوع را *بعدش* ست می‌کنیم.
    """
    cell.value = text
    cell.data_type = 's'


def _width(value):
    return len(str(value)) if value is not None else 0


def _rows_of(spec, key):
    """``summary``/``totals`` را به «فهرستِ ردیف‌ها» نرمال می‌کند.

    دو شکل پذیرفته است: فهرستِ ردیف‌ها (``[[...], [...]]``) یا خودِ یک
    ردیف (``[...]``). شکل دوم یک باگ *خاموش* بود: ``trial_balance_sheets``
    ردیف تخت می‌فرستاد، ``build`` آن را فهرست ردیف‌ها می‌پنداشت و
    ``enumerate(line)`` یا روی رشته حروف را در ستون‌های جدا می‌نشاند یا
    روی ``Decimal`` با ``TypeError: 'int' object is not iterable`` می‌ترکید —
    یعنی خروجیِ Excel ترازِ پر‌داده با ۵۰۰ جواب می‌داد. با نرمال‌کردن در
    یک‌جا، هر دو شکلِ سازنده‌ها کار می‌کنند و سازندهٔ جدید هم نمی‌تواند
    همین را تکرار کند.
    """
    value = spec.get(key)
    if not value:
        return []
    first = value[0]
    if isinstance(first, (list, tuple)):
        return list(value)
    return [list(value)]


def build(sheets, company=None, title='', notes=()):
    """``sheets`` → ``Workbook``.

    هر برگه dict است با کلیدهای: ``name``, ``headers``, ``rows``
    (فهرستِ فهرست‌ها)، اختیاری ``money`` (ایندکس‌های ستون پولی)،
    ``summary`` (ردیف‌های *بالای* جدول، مثل «ماندهٔ اول دوره»)،
    ``totals`` (ردیف جمع، هم‌طول با ``headers``)، ``notes`` (هشدارها)
    و ``info`` (خطوط اطلاعاتی بی‌هشدار مثل سال مالی/شخص/تا تاریخ).

    چرا ``summary`` جدا از ``rows`` است: دفتر معین با «ماندهٔ اول دوره»
    شروع می‌شود و آن ردیف *قلمِ دوره نیست*؛ اگر در ``rows`` برود کاربر
    در اکسل فیلتر می‌زند و ماندهٔ اول را هم یک تراکنش می‌شمارد. جدا
    بودنش یعنی از جدول، فقط قلم‌های واقعی داده می‌شود.

    سربرگ هر برگه یک بلوک متادیتاست (شرکت، گزارش، زمان ساخت) که *قبل* از
    جدول نوشته می‌شود؛ ``freeze_panes`` روی ردیف بعد از هدر تنظیم می‌شود تا
    با اسکرول، سرتیترهای ستون‌ها گم نشوند.
    """
    wb = Workbook()
    stamp = timezone.localtime().strftime('%Y-%m-%d %H:%M')
    used = set()
    for i, spec in enumerate(sheets):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = _unique_title(spec.get('name') or title, used)
        ws.sheet_view.rightToLeft = True          # جهت راست‌به‌چپِ شیت
        headers = [_text(h) for h in spec.get('headers') or []]
        money = set(spec.get('money') or [])

        row = 1
        c = ws.cell(row=row, column=1, value=_text(title))
        c.font = _TITLE_FONT
        row += 1
        if company is not None:
            ws.cell(row=row, column=1, value=f'شرکت: {_text(company.name)}').font = _META_FONT
            row += 1
        ws.cell(row=row, column=1, value=f'ساخته‌شده: {stamp}').font = _META_FONT
        row += 1
        for note in list(notes) + list(spec.get('notes') or []):
            ws.cell(row=row, column=1, value=_text(note)).font = _WARN_FONT
            row += 1
        for line in spec.get('info') or []:
            ws.cell(row=row, column=1, value=_text(line)).font = _META_FONT
            row += 1
        row += 1                                   # یک ردیف خالی پیش از جدول

        # ``summary`` بین متادیتا و جدول: Bold و هم‌فرمت با ستون پولی.
        for line in _rows_of(spec, 'summary'):
            for col, value in enumerate(line, start=1):
                cell = ws.cell(row=row, column=col)
                num = _num(value) if (col - 1) in money else None
                if num is not None:
                    _put_number(cell, num)
                    cell.alignment = Alignment(horizontal='right')
                else:
                    _put_text(cell, _text(value))
                cell.font = _TOTAL_FONT
                cell.border = _BOX
            row += 1
        if spec.get('summary'):
            row += 1

        head_row = row
        for col, head in enumerate(headers, start=1):
            c = ws.cell(row=head_row, column=col)
            _put_text(c, head)
            c.fill, c.font, c.border = _HEAD_FILL, _HEAD_FONT, _BOX
            c.alignment = Alignment(horizontal='center', vertical='center')
        ws.freeze_panes = ws.cell(row=head_row + 1, column=1).coordinate

        for line in spec.get('rows') or []:
            row += 1
            for col, value in enumerate(line, start=1):
                cell = ws.cell(row=row, column=col)
                num = _num(value) if (col - 1) in money else None
                if num is not None:
                    _put_number(cell, num)
                    cell.alignment = Alignment(horizontal='right')
                else:
                    _put_text(cell, _text(value))
                cell.border = _BOX

        for line in _rows_of(spec, 'totals'):
            row += 1
            for col, value in enumerate(line, start=1):
                cell = ws.cell(row=row, column=col)
                num = _num(value) if (col - 1) in money else None
                if num is not None:
                    _put_number(cell, num)
                else:
                    _put_text(cell, _text(value))
                cell.font = _TOTAL_FONT
                cell.border = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

        for col in range(1, len(headers) + 1):
            letter = get_column_letter(col)
            wide = max([_width(headers[col - 1])] +
                       [_width(r[col - 1]) for r in (spec.get('rows') or []) if len(r) >= col] +
                       [_width(x[col - 1]) for x in _rows_of(spec, 'summary') if len(x) >= col] +
                       [_width(t[col - 1]) for t in _rows_of(spec, 'totals') if len(t) >= col])
            ws.column_dimensions[letter].width = min(max(wide + 2, 10), 46)
    return wb


def ensure(user, company):
    """گیتِ ``report.export`` — بدون مجوز ``PermissionDenied`` (یعنی ``403``).

    گیت دو جا صدا زده می‌شود و این عمدی است:

    ۱. اینجا در ``export``، تا هیچ مسیری به فایلِ اکسل نرسد بدون مجوز.
    ۲. در ویو، *قبل از* شاخه‌های ``refuse``. وگرنه پاسخِ کاربرِ بی‌مجوز با
       فیلترِ خراب ``400`` می‌شد ولی با فیلترِ درست ``403``؛ یعنی متنِ پاسخ
       به فیلترها بستگی داشت و وضعیتِ داخلی صفحه برای کسی که مجوز دیدن ندارد
       هم لو می‌رفت. پاسخِ غیرمجاز باید از دادهٔ درخواست *مستقل* باشد.
    """
    from ledger.services.access import user_can
    if not user_can(user, company, PERM_EXPORT):
        raise PermissionDenied


# سطرِ تاریخچه برای خروجی‌ها شیء ORM ندارد، پس برچسبِ ثابت می‌گیرد. کوتاه
# نگهش داشتیم: ``AuditLog.model_name`` سقفِ ۶۰ کاراکتر دارد و برشِ بی‌صدا
# از برچسبِ ناخوانا بدتر است.
AUDIT_LABEL = 'finreports.export'

# طولِ رشتهٔ فیلترها در لاگ. QUERY_STRING می‌تواند بلند باشد (مثلاً فهرست
# طولانی از account) ولی سطرِ تاریخچه برای «کدام گزارش با کدام قید» است، نه
# آرشیوِ کوئری؛ سقف ۲۰۰ یعنی سطر در ادمین خوانده می‌شود.
FILTERS_MAX = 200


def _audit(request, user, company, title, sheets, filename_base, size):
    """یک سطر ``AuditLog`` برای این خروجی.

    چرا *اجباری* (no audit ⇒ no export): فایلِ اکسل یک‌بار دانلود شود
    برنمی‌گردد و داده از مرزِ سیستم بیرون می‌رود؛ معماریِ پروژه هم export را
    در زمرهٔ «عملیات حساس با Audit」 آورده. اگر ثبت لاگ بشکند، لاگِ خورده‌
    شده را با ``try/except`` نادیده نمی‌گیریم: سطرِ بی‌لاگ یعنی کسی می‌تواند
    با دست‌کاریِ دیتابیس بی‌صدا خروجی بگیرد. هزینه‌اش این است که یک
    اشکالِ موقتِ دیتابیس خروجی را می‌بندد (۵۰۰) — برای دادهٔ مالی، این
    انتخابِ درستی است.

    چیزی که ثبت می‌شود: چه‌کسی، برای کدام شرکت، کدام گزارش، با چه فیلترهایی،
    چند برگه و چند بایت. *مقدارِ* پول ثبت نمی‌شود: تاریخچه جایِ دادهٔ مالی
    نیست و خودِ فیلترها هم تا ۲۰۰ کاراکتر بریده می‌شوند.
    """
    log_event(
        company, user, AuditLog.Action.EXPORT,
        ip=client_ip(request),
        label=AUDIT_LABEL,
        obj_repr=title,
        new={
            'report': str(filename_base),
            'title': _text(title)[:200],
            'filters': (request.META.get('QUERY_STRING') or '')[:FILTERS_MAX],
            # نامِ برگه‌ها، نه ردیف‌ها: برای حسابرس «آیا این فایل کلِ دفتر را
            # برد؟» مهم است، نه مبالغ.
            'sheets': [_text(spec.get('name') if isinstance(spec, dict) else spec)[:31]
                       for spec in list(sheets)[:20]],
            'bytes': int(size),
        },
    )


def export(request, user, company, title, sheets, filename_base, notes=()):
    """``HttpResponse`` یک فایل xlsx — با گیت ``report.export`` و لاگِ تاریخچه.

    گیت لایهٔ دفاعیِ دوم است؛ ویو پیش از این ``ensure`` را صدا زده. بدون مجوز
    ``403``.

    ترتیبِ سه قدم عمداً همین است: گیت ← ساختِ فایل ← لاگ. لاگ *آخرین* قدم
    است تا سطرِ تاریخچه هیچ‌وقت «فایلِ تحویل‌شده» را گزارش نکند وقتی فایل
    ساخته نشده؛ و چون قبل از ``return`` است، خطایش به کاربر می‌رسد و فایل
    بی‌لاگ بیرون نمی‌رود.
    """
    ensure(user, company)
    buf = io.BytesIO()
    build(sheets, company=company, title=title, notes=notes).save(buf)
    payload = buf.getvalue()
    _audit(request, user, company, title, sheets, filename_base, len(payload))
    resp = HttpResponse(payload, content_type=CONTENT_TYPE)
    slug = ''.join(ch if ch.isalnum() or ch in '-_.' else '-' for ch in str(filename_base))
    fa = quote(f'{title}.xlsx')
    resp['Content-Disposition'] = (f"attachment; filename=\"{slug or 'report'}.xlsx\"; "
                                   f"filename*=UTF-8''{fa}")
    resp['Cache-Control'] = 'no-store'            # دادهٔ مالی کش نمی‌شود
    return resp


def refuse(reason=''):
    """«خروجی ندارم» — عددِ بی‌ربط نمی‌سازیم.

    وقتی فیلترِ صفحه خراب است (``selected_error``) یا سال مالی انتخاب نشده،
    فایلِ خالی/بی‌ربط از یک پیغامِ صریح بدتر است: کاربر فکر می‌کند داده نیست.
    """
    return HttpResponse(f'خروجی Excel ممکن نیست: {reason}',
                        content_type='text/plain; charset=utf-8', status=400)


def _obj_name(obj):
    """نام یک شیء ORM یا رشتهٔ خام؛ ``None`` → ``''``.

    ``by_product``/``warehouses`` در دو سرویس شکل‌های متفاوتی دارند (برخی
    کلید ``product`` شیء است، بعضی نامِ خام)؛ این تابع هر دو را می‌پذیرد تا
    سازندهٔ برگه به شکل داخلی سرویس قفل نشود.
    """
    if obj is None:
        return ''
    if isinstance(obj, str):
        return obj
    return getattr(obj, 'name', '') or ''


def trial_balance_sheets(ctx):
    """برگه‌های تراز آزمایشی از کانتکستِ همان صفحه (فیلترها یکی‌اند).

    وقتی داده‌ای نیست هم یک برگه برمی‌گردانیم (با هشدار)، نه فهرست خالی:
    ``build`` با فهرست خالی یک شیتِ پیش‌فرضِ بی‌اسم می‌سازد و کاربر فایل
    بی‌محتوایی می‌گیرد که هیچ‌جا در اکسل توضیحی در آن نیست.
    """
    tb = ctx.get('tb') or {}
    fy = tb.get('fiscal_year')
    rows = []
    for r in tb.get('rows') or []:
        acct = r.get('account')
        rows.append([getattr(acct, 'code', ''), getattr(acct, 'name', ''),
                     r.get('debit'), r.get('credit'), r.get('balance'),
                     {'debtor': 'بدهکار', 'creditor': 'بستانکار'}.get(r.get('balance_type'), 'صفر')])
    totals = None
    if tb.get('rows'):
        totals = [['جمع کل', '', tb.get('total_debit'), tb.get('total_credit'), '',
                   'تراز است' if tb.get('balanced') else 'عدم توازن!']]
    notes = []
    if not rows:
        notes.append('هشدار: داده‌ای برای این فیلتر وجود ندارد (حسابِ بدون مانده در تراز نمی‌آید).')
    if not tb.get('balanced'):
        notes.append('هشدار: تراز بدهکار و بستانکار برابر نیست — فایل را قبل از استفاده بررسی کنید.')
    if fy is None:
        notes.append('هشدار: سال مالی انتخاب نشده؛ اعداد مربوط به همهٔ دوره‌هاست.')
    if tb.get('foreign_account_lines'):
        notes.append(f"هشدار: {tb['foreign_account_lines']} قلم به حسابِ متعلق به شرکت دیگری "
                     f'اشاره می‌کند ({tb.get("foreign_amount")}).')
    return [{'name': 'تراز آزمایشی',
             'headers': ['کد', 'حساب', 'بدهکار', 'بستانکار', 'مانده', 'نوع مانده'],
             'rows': rows, 'money': (2, 3, 4), 'totals': totals, 'notes': notes}]


def account_ledger_sheets(ctx):
    """برگهٔ «گردش حساب» از کانتکستِ همان صفحه.

    دو تصمیم که عمدی‌اند:

    1. **ماندهٔ اول دوره سطرِ جدول نیست**؛ در ``summary`` (بالای جدول) می‌نشیند.
       اگر جزو ``rows`` بود، فیلترِ اکسل آن را هم «یک قلم» می‌شمرد و جمعِ
       ستون‌ها را خراب می‌کرد — کاربر با AutoFilter دقیقاً همان چیزی را
       می‌گرفت که نمی‌خواست.
    2. **شمارهٔ سند متن است، نه عدد.** شمارهٔ سند شناسه است نه اندازه؛ عدد
       شدنش صفرهای پیشرو را می‌خورد (``0012`` ← ``12``) و ``1-100`` را هم به
       تاریخ تبدیل می‌کند. پس بیرون از ``money`` می‌ماند و ``_put_text``
       آن را متن نگه می‌دارد.
    """
    st = ctx.get('statement') or {}
    account = ctx.get('account')
    party = ctx.get('party')
    fy = ctx.get('fiscal_year')
    as_of = ctx.get('as_of')

    rows = []
    for r in st.get('rows') or []:
        line = r.get('line')
        voucher = r.get('voucher')
        rows.append([
            r.get('date'),
            getattr(voucher, 'number', None) or (voucher.pk if voucher else ''),
            getattr(line, 'description', '') or getattr(voucher, 'description', ''),
            getattr(r.get('party'), 'name', '') or '—',
            r.get('debit'), r.get('credit'), r.get('running'),
            {'debtor': 'بدهکار', 'creditor': 'بستانکار', 'zero': 'صفر'}.get(r.get('sign'), 'صفر'),
        ])

    summary = [['ماندهٔ اول دوره', '', '', '', '', '',
                st.get('opening'),
                {'debtor': 'بدهکار', 'creditor': 'بستانکار', 'zero': 'صفر'}.get(
                    st.get('opening_type'), 'صفر')]]
    totals = [['ماندهٔ پایان دوره', '', '', '', st.get('total_debit'), st.get('total_credit'),
               st.get('closing'),
               {'debtor': 'بدهکار', 'creditor': 'بستانکار', 'zero': 'صفر'}.get(
                   st.get('closing_type'), 'صفر')]]

    # خطوط اطلاعاتی (نه هشدار): چه چیزی export شده تا فایل بعداً بی‌توضیح
    # در یک پوشه گم نشود. با فونت متا، نه فونت قرمز هشدار.
    info = []
    if account is not None:
        info.append(f'حساب: {account.code} — {account.name}')
    if fy is not None:
        info.append(f'سال مالی: {fy.name} ({fy.start_date} تا {fy.end_date})')
    if party is not None:
        info.append(f'شخص: {party.name}')
    if as_of:
        info.append(f'تا تاریخ: {as_of}')

    notes = []
    if not st.get('equation_ok', True):
        notes.append('هشدار: ماندهٔ پایانی با گردش دوره نمی‌خواند — فایل را قبل از استفاده بررسی کنید.')
    if st.get('empty'):
        notes.append('هشدار: برای این حساب در این فیلتر گردش یا مانده‌ای ثبت نشده است.')
    if fy is None:
        notes.append('هشدار: سال مالی انتخاب نشده؛ گردش همهٔ دوره‌هاست.')

    name = f'{account.code} {account.name}' if account is not None else 'گردش حساب'
    return [{'name': name,
             'headers': ['تاریخ', 'سند', 'شرح', 'شخص', 'بدهکار', 'بستانکار', 'ماندهٔ بعد از قلم', 'نوع مانده'],
             'rows': rows, 'money': (4, 5, 6),
             'summary': summary, 'totals': totals, 'notes': notes, 'info': info}]


def journal_sheets(ctx):
    """برگهٔ «روزنامهٔ کل» از کانتکستِ همان صفحه.

    سه تصمیم که عمدی‌اند:

    ۱. **هر ردیفِ فایل یک *قلم* است، نه یک بلوک سند.** صفحه بلوک‌به‌بلوک چاپ
       می‌کند (سطرِ سر با شمارهٔ سند، بعد قلم‌ها)؛ آن ساختار برای چشمِ آدم
       خوب است ولی برای اکسل نیست: سطرِ خالیِ بین بلوک‌ها AutoFilter را
       می‌شکست (دامنه از اولین سطر خالی تمام می‌شود) و تکرارِ شمارهٔ سند در
       هر قلم یعنی گروه‌بندی روی ستون «سند» جواب می‌دهد. پس جدول تخت است.
    ۲. **شرحِ قلم کامل می‌آید، بریده نه.** صفحه ``truncatechars:60`` می‌زند
       که در ستون جا شود؛ فایل برای بایگانی است و بریدنِ شرح یعنی از دست
       دادنِ اطلاعات (در اکسل کاربر خودش ستون را باز می‌کند).
    ۳. **دو جمع، دو جا:** جمعِ *نمایش‌داده‌شده* (اقلامِ همین فیلتر) ردیفِ
       ``totals`` است و جمعِ *کلِ دوره* (بدون فیلتر حساب) یک خطِ ``info``.
       با فیلترِ حساب این دو از هم جدا می‌شوند و قاطی‌کردنشان در یک سطرِ
       جمع، عددی می‌ساخت که به هیچ فیلتری جواب نمی‌دهد.

    شمارهٔ سند متن است نه عدد — همان دلیلِ دفتر معین: شناسه است نه اندازه.
    """
    data = ctx.get('data') or {}
    account = ctx.get('account')
    fy = ctx.get('fiscal_year')
    as_of = ctx.get('as_of')

    rows = []
    for blk in data.get('rows') or []:
        number = blk.get('number')
        if not number and blk.get('voucher') is not None:
            number = blk['voucher'].pk
        for ln in blk.get('lines') or []:
            acct = ln.get('account')
            code = getattr(acct, 'code', '') or ''
            name = getattr(acct, 'name', '') or ''
            rows.append([blk.get('date'), _text(number),
                         f'{code} — {name}'.strip(),
                         getattr(ln.get('party'), 'name', '') or '—',
                         ln.get('description') or '',
                         ln.get('debit'), ln.get('credit')])

    totals = [['جمعِ اسنادِ نمایش‌داده‌شده', '', '', '', '',
               data.get('shown_debit'), data.get('shown_credit')],
              ['جمعِ کلِ دوره (همهٔ حساب‌ها)', '', '', '', '',
               data.get('total_debit'), data.get('total_credit')]]

    info = []
    if fy is not None:
        info.append(f'سال مالی: {fy.name} ({fy.start_date} تا {fy.end_date})')
    if account is not None:
        info.append(f'حساب: {account.code} — {account.name}')
    if as_of:
        info.append(f'تا تاریخ: {as_of}')
    info.append(f'{data.get("lines_count") or 0} قلم در {data.get("vouchers_count") or 0} سند')

    notes = []
    if not rows:
        notes.append('هشدار: برای این فیلتر سندِ ثبت‌شده‌ای وجود ندارد.')
    if data.get('account_filtered'):
        notes.append('هشدار: فیلترِ حساب فعال است؛ «جمعِ کلِ دوره» عمداً بدون '
                     'فیلتر است و با جمعِ جدول برابر نمی‌شود.')
    if data.get('truncated'):
        notes.append('هشدار: تعداد اسناد از سقفِ گزارش بیشتر بود؛ فایل فقط بخشی '
                     'از اسناد را دارد.')
    if not data.get('balanced', True):
        notes.append('هشدار: جمع بدهکار با جمع بستانکار نمی‌خواند.')
    if not data.get('ties_to_vouchers', True):
        notes.append('هشدار: اقلام با سرسند نمی‌خوانند — فایل را قبل از استفاده '
                     'بررسی کنید.')
    if fy is None:
        notes.append('هشدار: سال مالی انتخاب نشده؛ روزنامهٔ همهٔ دوره‌هاست.')

    name = f'روزنامه {account.code}' if account is not None else 'روزنامهٔ کل'
    return [{'name': name,
             'headers': ['تاریخ', 'سند', 'حساب', 'شخص', 'شرح', 'بدهکار', 'بستانکار'],
             'rows': rows, 'money': (5, 6), 'totals': totals,
             'notes': notes, 'info': info}]


def party_ledger_sheets(ctx):
    """دو برگهٔ «ماندهٔ اشخاص» از کانتکستِ همان صفحه (فیلترها یکی‌اند).

    برگهٔ اول یک *جدول تختِ* ماندهاست و برگهٔ دوم گردشِ همان شخصی که
    انتخاب شده. عمداً در یک فایل: کسی که می‌پرسد «چه کسی چقدر طلب دارد»
    معمولاً برای پاسخ همان سؤال گردش را هم می‌خواهد، و دو فایلِ جدا یعنی
    دو فایلِ بی‌ارتباط در ایمیل.

    سه تصمیم که باز هم تکرارِ تصمیم‌های دیگر است:

    1. **شمارهٔ سند متن است نه عدد** (صفرهای پیشرو و ``1-100``) و
       **ماندهٔ اول دوره در ``summary`` است نه ``rows``** تا AutoFilter آن
       را «یک قلم» نشمارد.
    2. **ستون «نقش» چندمقداری است و با «،» به متن تبدیل می‌شود.** اگر
       ``pk``ها نوشته می‌شد کاربر در اکسل چیزی می‌دید که معنای تجاری ندارد،
       و اگر چند ردیف برای یک شخص ساخته می‌شد جمعِ ستون مانده دو برابر
       واقعی می‌شد — همان اشتباهی که در ``party_balances`` با GROUP BY
       گرفتیم.
    3. **``قلم‌های سندِ حذف‌شده`` در ``info`` می‌آید، نه در جدول.** ردیفی که
       در فایل نیست باید جایی *قابل‌ردیابی* توضیح داده شود؛ وگرنه جمعِ فایل
       با دفتر نمی‌خواند و کسی نمی‌فهمد چرا.
    """
    bl = ctx.get('balances') or {}
    party = ctx.get('party')
    fy = ctx.get('fiscal_year')
    as_of = ctx.get('as_of')
    side = ctx.get('side') or 'all'
    role = ctx.get('role')

    def label(value):
        for k, v in partyledger.SIDE_LABELS.items():
            if k == value:
                return v
        return '—'

    rows = []
    for r in bl.get('rows') or []:
        pt = r.get('party')
        rows.append([
            getattr(pt, 'name', ''),
            getattr(pt, 'national_id', '') or '',
            '، '.join(sorted(r.get('roles') or [])) or '—',
            r.get('opening'), r.get('debit'), r.get('credit'),
            r.get('closing'), r.get('turnover'), label(r.get('side')),
        ])

    totals = [['جمع', '', '', bl.get('total_opening'), bl.get('total_debit'),
               bl.get('total_credit'), bl.get('total_closing'), bl.get('turnover'), '']]

    info = []
    if fy is not None:
        info.append(f'سال مالی: {fy.name} ({fy.start_date} تا {fy.end_date})')
    else:
        info.append('سال مالی: انتخاب نشده — گردش همهٔ دوره‌هاست.')
    if as_of:
        info.append(f'تا تاریخ: {as_of}')
    if role is not None:
        info.append(f'نقش: {role.name}')
    info.append(f'سمت: {label(side)}')
    info.append(f'{bl.get("count") or 0} شخص')
    if bl.get('dropped_lines'):
        info.append(f'قلم‌های سندِ حذف‌شده: {bl["dropped_lines"]} (از گردش بیرون‌اند)')

    sheets = [{'name': 'ماندهٔ اشخاص',
               'headers': ['شخص', 'کد ملی', 'نقش‌ها', 'ماندهٔ اول دوره', 'بدهکار', 'بستانکار',
                           'ماندهٔ پایان دوره', 'گردش دوره', 'سمت'],
               'rows': rows, 'money': (3, 4, 5, 6, 7), 'totals': totals,
               'notes': bl.get('notes') or [], 'info': info}]

    st = ctx.get('statement') or {}
    if party is not None:
        srows = []
        for r in st.get('rows') or []:
            voucher = r.get('voucher')
            line = r.get('line')
            acct = r.get('account')
            code = getattr(acct, 'code', '') or ''
            srows.append([
                r.get('date'),
                _text(getattr(voucher, 'number', None) or (voucher.pk if voucher else '')),
                getattr(line, 'description', '') or getattr(voucher, 'description', ''),
                f'{code} — {getattr(acct, "name", "")}'.strip(' —'),
                r.get('debit'), r.get('credit'), r.get('running'),
                {'debtor': 'بدهکار', 'creditor': 'بستانکار'}.get(r.get('sign'), 'صفر'),
            ])
        sheets.append({
            'name': f'معین {party.name}',
            'headers': ['تاریخ', 'سند', 'شرح', 'حساب', 'بدهکار', 'بستانکار',
                        'ماندهٔ بعد از قلم', 'نوع مانده'],
            'rows': srows, 'money': (4, 5, 6),
            'summary': [['ماندهٔ اول دوره', '', '', '', '', '', st.get('opening'),
                         {'debtor': 'بدهکار', 'creditor': 'بستانکار'}.get(
                             st.get('opening_type'), 'صفر')]],
            'totals': [['ماندهٔ پایان دوره', '', '', '', st.get('total_debit'),
                        st.get('total_credit'), st.get('closing'),
                        {'debtor': 'بدهکار', 'creditor': 'بستانکار'}.get(
                            st.get('closing_type'), 'صفر')]],
            'notes': ['هشدار: ماندهٔ پایانی با گردش دوره نمی‌خواند — فایل را بررسی کنید.'
                      ] if not st.get('equation_ok', True) else [],
            'info': [f'شخص: {party.name}',
                     f'{st.get("count") or 0} قلم',
                     f'ماندهٔ پایان دوره: {st.get("closing")} ({label(st.get("closing_type"))})'],
        })
    return sheets


def cash_bank_sheets(ctx):
    """«گردش صندوق و بانک» از کانتکستِ *همان* صفحه.

    برگهٔ اول یک جدول *تختِ* ماندهٔ همهٔ حساب‌های نقد/بانک است و برگه‌های
    بعد گردشِ همان حساب. سه تصمیمی که در دفتر معین و ماندهٔ اشخاص گرفته
    شد اینجا هم تکرار شده‌اند:

    1. **شمارهٔ سند متن است نه عدد** (``1-100`` و صفرهای پیشرو باید بمانند).
    2. **ماندهٔ اول دوره در ``summary`` است نه ``rows``** تا AutoFilter آن
       را یک «قلم» نشمارد.
    3. **کسری و بریده‌شدنِ قلم‌ها در ``notes`` می‌آیند** نه در جدول؛ جمعِ
       فایل باید با صفحه یکی باشد و اگر نیست توضیح داشته باشد.

    نامِ برگه از *کد* حساب ساخته می‌شود، نه فقط نامش: نام‌ها می‌توانند
    تکرار شوند و تکرارِ نامِ برگه فایل اکسل را می‌شکند (``build`` برای همین
    ``_unique_title`` دارد، ولی نامِ متمایز از کد خواندنی‌تر است).
    """
    cash = ctx.get('cash') or {}
    fy = ctx.get('fiscal_year')
    start = ctx.get('start')
    end = ctx.get('end')
    picked = ctx.get('account')

    def label(value):
        return cashbank.SIDE_LABELS.get(value, 'صفر')

    info = []
    if fy is not None:
        info.append(f'سال مالی: {fy.name} ({fy.start_date} تا {fy.end_date})')
    else:
        info.append('سال مالی: انتخاب نشده — گردش همهٔ دوره‌هاست.')
    if start or end:
        info.append(f'از تاریخ: {start or "آغاز"} — تا تاریخ: {end or "پایان"}')
    if picked is not None:
        info.append(f'حساب: {getattr(picked, "code", "")} — {getattr(picked, "name", "")}')

    notes = []
    blocks = cash.get('blocks') or []
    if not blocks:
        notes.append('در این بازه گردش یا مانده‌ای برای حساب‌های نقد و بانک ثبت نشده است.')
    if not cash.get('equation_ok', True):
        notes.append('هشدار: جمع ماندهٔ پایان با گردش دوره نمی‌خواند.')
    overdrawn = cash.get('overdrawn') or []
    if overdrawn:
        names = '، '.join(
            f'{getattr(b["account"], "code", "")} {getattr(b["account"], "name", "")}'
            for b in overdrawn)
        notes.append(f'هشدار: ماندهٔ پایان این حساب(-هایی) منفی (کسری) است — {names}')

    rows = []
    for b in blocks:
        acct = b['account']
        rows.append([
            f'{getattr(acct, "code", "")} — {getattr(acct, "name", "")}'.strip(' —'),
            b.get('opening'), b.get('total_in'), b.get('total_out'),
            b.get('closing'), label(b.get('closing_side')),
            'کسری' if b.get('overdrawn') else '—',
        ])
    totals = [['جمع', cash.get('total_opening'), cash.get('total_in'),
               cash.get('total_out'), cash.get('total_closing'), '', '']]

    sheets = [{'name': 'نقد و بانک',
               'headers': ['حساب', 'ماندهٔ اول دوره', 'ورود دوره', 'خروج دوره',
                           'ماندهٔ پایان دوره', 'نوع مانده', 'وضعیت'],
               'rows': rows, 'money': (1, 2, 3, 4), 'totals': totals,
               'notes': notes, 'info': info}]

    for b in blocks:
        acct = b['account']
        srows = []
        for r in b.get('rows') or []:
            voucher = r.get('voucher')
            line = r.get('line')
            srows.append([
                r.get('date'),
                _text(getattr(voucher, 'number', None) or (voucher.pk if voucher else '')),
                getattr(line, 'description', '') or getattr(voucher, 'description', ''),
                getattr(r.get('party'), 'name', '') or '—',
                r.get('in'), r.get('out'), r.get('running'), label(r.get('side')),
            ])
        bnotes = []
        if b.get('truncated'):
            shown = len(b.get('rows') or [])
            bnotes.append(f'هشدار: تعداد قلم‌ها زیاد است؛ فقط {shown} قلم اول آمده '
                          'و ماندهٔ پایان دوره کامل است.')
        if not b.get('equation_ok', True):
            bnotes.append('هشدار: ماندهٔ پایانی با گردش دوره نمی‌خواند.')
        sheets.append({
            'name': f'{getattr(acct, "code", "")} {getattr(acct, "name", "")}'.strip(),
            'headers': ['تاریخ', 'سند', 'شرح', 'شخص', 'ورود', 'خروج',
                        'ماندهٔ بعد از قلم', 'نوع مانده'],
            'rows': srows, 'money': (4, 5, 6),
            'summary': [['ماندهٔ اول دوره', '', '', '', '', '',
                         b.get('opening'), label(b.get('opening_side'))]],
            'totals': [['ماندهٔ پایان دوره', '', '', '', b.get('total_in'),
                        b.get('total_out'), b.get('closing'),
                        label(b.get('closing_side'))]],
            'notes': bnotes,
            'info': [f'{getattr(acct, "code", "")} — {getattr(acct, "name", "")}'.strip(' —'),
                     f'{b.get("count") or 0} قلم'],
        })
    return sheets


def _report_info(fiscal_year, extra=()):
    """خط‌های توضیحیِ مشترک همهٔ گزارش‌ها (بالای هر برگه).

    «سال مالی انتخاب نشده» باید در *فایل* هم دیده شود نه فقط در صفحه:
    کاربری که فایل را برای حسابرس می‌فرستد، بدون این خط عدد را به همهٔ
    دوره‌ها نسبت می‌دهد.
    """
    info = []
    if fiscal_year is not None:
        info.append(f'سال مالی: {fiscal_year.name} ({fiscal_year.start_date} تا {fiscal_year.end_date})')
    else:
        info.append('سال مالی: انتخاب نشده — گزارش همهٔ دوره‌هاست.')
    info.extend(extra)
    return info


def _pl_rows(rows):
    """ردیف‌های ``income_rows``/``expense_rows`` به شکل جدولِ برگه.

    هر سه ستون پولیِ سرویس می‌آید (بدهکار/بستانکار/مبلغ) تا فایل با صفحه
    یکی باشد؛ «سهم٪» پول نیست و به‌صورت متن نوشته می‌شود تا با قالبِ رقم
    و جداکنندهٔ هزارِ ستون‌های پولی اشتباه گرفته نشود.
    """
    out = []
    for r in rows or []:
        acct = r.get('account')
        share = r.get('share')
        out.append([getattr(acct, 'code', ''), getattr(acct, 'name', ''),
                    r.get('debit'), r.get('credit'), r.get('amount'),
                    f'{share}٪' if share is not None else ''])
    return out


def _common_notes(data, plural='این فیلتر'):
    """هشدارهایی که *همهٔ* برگه‌های یک گزارش باید ببینند."""
    notes = []
    if data.get('empty'):
        notes.append(f'هشدار: داده‌ای برای {plural} وجود ندارد.')
    if data.get('foreign_account_lines'):
        notes.append(f"هشدار: {data['foreign_account_lines']} قلم به حسابِ متعلق به شرکت دیگری "
                     f'اشاره می‌کند ({data.get("foreign_amount")}).')
    if data.get('omitted_zero'):
        notes.append(f'{data["omitted_zero"]} حساب بدون مانده در این گزارش نیامده است.')
    return notes


_PNL_HEADERS = ['کد', 'حساب', 'بدهکار', 'بستانکار', 'مبلغ', 'سهم از کل٪']
_PNL_MONEY = (2, 3, 4)


def pnl_sheets(ctx):
    """«صورت سود و زیان» از کانتکستِ *همان* صفحه.

    سه برگه: درآمد، هزینه و خلاصه. جدول‌ها یک سرِ هم ``rows`` خالی
    می‌دهند (نه استثنا)؛ صفحهٔHTML هم برای دادهٔ خالی رندر می‌شود و فایل
    باید همان کار را بکند — کاربر فقط هشدار «داده‌ای نیست» را می‌بیند.

    «سود/زیان خالص» یک *ردیف* در برگهٔ خلاصه است، نه ``totals``: ``build``
    ردیف‌های ``totals`` را زیر جدول و جدا از ``rows`` می‌گذارد و اینجا عدد
    باید با دو عدد دیگرِ برگه مقایسه خوانده شود.
    """
    pl = ctx.get('pnl') or {}
    fy = pl.get('fiscal_year')
    extra = []
    if ctx.get('start') or ctx.get('end'):
        extra.append(f'از تاریخ: {ctx.get("start") or "آغاز"} — تا تاریخ: {ctx.get("end") or "پایان"}')
    info = _report_info(fy, extra)

    notes = _common_notes(pl)
    if not pl.get('equation_ok', True):
        notes.append('هشدار: جمع درآمد − جمع هزینه با نتیجهٔ خالص نمی‌خواند.')

    sheets = [
        {'name': 'درآمد', 'headers': _PNL_HEADERS, 'money': _PNL_MONEY,
         'rows': _pl_rows(pl.get('income_rows')),
         'totals': [['جمع درآمد', '', '', '', pl.get('income_total'), '']],
         'notes': notes, 'info': info},
        {'name': 'هزینه', 'headers': _PNL_HEADERS, 'money': _PNL_MONEY,
         'rows': _pl_rows(pl.get('expense_rows')),
         'totals': [['جمع هزینه', '', '', '', pl.get('expense_total'), '']],
         'notes': notes, 'info': info},
    ]

    margin = pl.get('margin')
    sheets.append({
        'name': 'خلاصه', 'headers': ['عنوان', 'مبلغ', 'توضیح'], 'money': (1,),
        'rows': [['کل درآمد', pl.get('income_total'), ''],
                 ['کل هزینه', pl.get('expense_total'), ''],
                 ['سود (زیان) خالص', pl.get('net'), ''],
                 ['حاشیهٔ سود', None,
                  f'{margin}٪' if margin is not None else '— (درآمد صفر است)']],
        'totals': [['جمع بررسی شد', len(sheets[0]['rows']) + len(sheets[1]['rows']), '', '']],
        'notes': notes, 'info': info,
    })
    return sheets


def balance_sheet_sheets(ctx):
    """«ترازنامه» از کانتکستِ همان صفحه، به‌علاوهٔ برگهٔ کنترلِ سازگاری.

    برگهٔ دوم عمداً جداست: پرسشِ «این عدد از کجا آمد» (ماندهٔ اول دوره
    با نتیجهٔ دوره جمع می‌شود؟ با صورت سود و زیان می‌خواند؟) جوابِ
    جدولی دارد، نه یک جمعِ پایینِ ستون. ``all_balanced``/``equation_ok``/
    ``pl_matches_result`` سه *ادعای* متفاوت‌اند و اگر یکی‌شان falsehood
    شود کاربر باید در فایل ببیند کدام است.
    """
    bs = ctx.get('bs') or {}

    extra = [f'تا تاریخ: {bs["as_of"]}'] if bs.get('as_of') is not None else []
    info = _report_info(bs.get('fiscal_year'), extra)
    notes = _common_notes(bs)
    if not bs.get('equation_ok', True):
        notes.append('هشدار: دارایی با جمع بدهی و سرمایه برابر نیست — فایل را قبل از استفاده بررسی کنید.')

    headers = ['گروه', 'کد', 'حساب', 'مانده', 'ماندهٔ اول دوره', 'گردش دوره', 'وضعیت']
    rows = []
    for key, label in (('assets_rows', 'دارایی'), ('liabilities_rows', 'بدهی'),
                       ('equity_rows', 'سرمایه')):
        for r in bs.get(key) or []:
            acct = r.get('account')
            rows.append([label, getattr(acct, 'code', ''), getattr(acct, 'name', ''),
                         r.get('amount'), r.get('opening'), r.get('movement'),
                         'ماندهٔ غیرمعمول' if r.get('abnormal') else '—'])
    totals = [
        ['جمع دارایی', '', '', bs.get('assets_total'), '', '', ''],
        ['جمع بدهی', '', '', bs.get('liabilities_total'), '', '', ''],
        ['جمع سرمایه (با نتیجهٔ انباشته)', '', '', bs.get('equity_total'), '', '', ''],
        ['دارایی − (بدهی + سرمایه)', '', '', bs.get('delta'), '', '',
         'تراز است' if bs.get('equation_ok') else 'عدم توازن!'],
    ]

    matches = bs.get('pl_matches_result')
    verdict = {True: 'با صورت سود و زیان می‌خواند',
               False: 'با صورت سود و زیان نمی‌خواند'}.get(matches, 'بررسی نشد')
    check = {
        'name': 'کنترل و سازگاری', 'headers': ['مورد', 'مبلغ', 'وضعیت'], 'money': (1,),
        'rows': [['ماندهٔ اول دوره (نتیجهٔ انباشته)', bs.get('opening_result'), ''],
                 ['نتیجهٔ دورهٔ جاری', bs.get('current_period_result'), ''],
                 ['نتیجهٔ انباشته تا تاریخ گزارش', bs.get('retained_earnings'), ''],
                 ['تراز آزمایشی', None, 'متوازن است' if bs.get('all_balanced') else 'متوازن نیست'],
                 ['معادلهٔ ترازنامه', None,
                  'برقرار است' if bs.get('equation_ok') else 'برقرار نیست'],
                 ['سازگاری با صورت سود و زیان', None, verdict]],
        'notes': notes, 'info': info,
    }
    return [{'name': 'ترازنامه', 'headers': headers, 'rows': rows,
             'money': (3, 4, 5), 'totals': totals, 'notes': notes, 'info': info}, check]


def _stock_info(ctx, extra=()):
    """خطوط اطلاعاتی گزارش‌های موجودی — با تأکید بر «لحظه‌ای بودن».

    ``_report_info`` سال مالی می‌نویسد و این دو گزارش سال مالی ندارند؛ اگر
    همان استفاده شود کاربر عددِ موجودی را به یک دورهٔ مالی نسبت می‌دهد، در
    حالی که ``StockBalance`` تصویرِ *اکنون* است. یک خط اشتباه، کل فایل را
    بی‌اعتبار می‌کند.
    """
    info = ['گزارش لحظه‌ایِ ماندهٔ انبارهاست — به سال مالی و بازهٔ تاریخ ربطی ندارد.']
    wh = ctx.get('warehouse')
    info.append(f'انبار: {wh.name}' if wh is not None else 'انبار: همهٔ انبارها')
    if ctx.get('include_empty') is False:
        info.append('ردیف‌های بی‌مانده حذف شده‌اند (empty=0) — جمع فایل با صفحه نمی‌خواند.')
    info.extend(extra)
    return info


def stock_value_sheets(ctx):
    """ارزش ریالی موجودی: ریزِ انبار/کالا، به تفکیک کالا، به تفکیک انبار.

    ``show_value`` اگر نباشد ستون‌های ریالی *ساخته نمی‌شوند*، نه اینکه
    خالی/صفر پر می‌شوند. تفاوت مهم است: ``stockval.stock_value`` با
    ``show_value=False`` فقط ``total_value`` را نمی‌دهد، ولی خودِ
    ``StockBalance.value`` روی مدل محاسبه می‌شود و ``by_product`` هم
    ``value`` دارد؛ اگر این‌جا بی‌قید نوشته شوند، فایلِ اکسل از صفحه‌ای
    که کاربر دیده‌اش پنهان است، *بیشتر* فاش می‌کند.
    """
    sv = ctx.get('sv') or {}
    rows = sv.get('rows') or []
    show_value = bool(sv.get('show_value'))
    info = _stock_info(ctx)

    notes = []
    if not rows:
        notes.append('هشدار: موجودی‌ای برای این فیلتر وجود ندارد — فایل عمداً خالی است.')
    if not show_value:
        notes.append('هشدار: مجوز «دیدن ارزش ریالی موجودی» ندارید؛ ستون‌های ریالی در فایل نیامده‌اند.')

    detail_headers = ['انبار', 'کالا', 'واحد', 'مقدار']
    detail_rows = []
    for b in rows:
        product = getattr(b, 'product', None)
        warehouse = getattr(b, 'warehouse', None)
        row = [getattr(warehouse, 'name', ''), getattr(product, 'name', ''),
               getattr(product, 'unit', ''), getattr(b, 'qty', None)]
        if show_value:
            row += [getattr(b, 'avg_cost', None), getattr(b, 'value', None)]
        detail_rows.append(row)
    detail_money = (4, 5) if show_value else ()
    if show_value:
        detail_headers += ['میانگین بها', 'ارزش (ریال)']
    detail_totals = [['جمع', '', '', sv.get('total_qty')]]
    if show_value:
        detail_totals[0] += [None, sv.get('total_value')]

    product_headers = ['کالا', 'واحد', 'تعداد انبار', 'مقدار']
    product_rows = []
    for p in sv.get('by_product') or []:
        row = [p.get('product_name') or _obj_name(p.get('product')), p.get('unit'),
               p.get('warehouses'), p.get('qty')]
        if show_value:
            row += [p.get('value')]
        product_rows.append(row)
    product_money = (4,) if show_value else ()
    if show_value:
        product_headers += ['ارزش (ریال)']

    wh_headers = ['انبار', 'اقلام', 'مقدار']
    wh_rows = []
    for w in sv.get('by_warehouse') or []:
        row = [_obj_name(w.get('warehouse')), w.get('items'), w.get('qty')]
        if show_value:
            row += [w.get('value')]
        wh_rows.append(row)
    wh_money = (3,) if show_value else ()
    if show_value:
        wh_headers += ['ارزش (ریال)']

    return [
        {'name': 'مانده در هر انبار', 'headers': detail_headers, 'rows': detail_rows,
         'money': detail_money, 'totals': detail_totals, 'notes': notes, 'info': info},
        {'name': 'به تفکیک کالا', 'headers': product_headers, 'rows': product_rows,
         'money': product_money, 'totals': None, 'notes': notes, 'info': info},
        {'name': 'به تفکیک انبار', 'headers': wh_headers, 'rows': wh_rows,
         'money': wh_money, 'totals': None, 'notes': notes, 'info': info},
    ]


def stock_recon_sheets(ctx):
    """مغایرت‌گیری ماندهٔ انبار ↔ دفتر + دو برگهٔ علت‌یابی (کالا/انبار).

    برگه‌های علت‌یابی عمداً جدا هستند: ستون ``gap`` تنها می‌گوید «چقدر
    اختلاف هست» ولی سؤالِ واقعی «چرا» است، و جوابش دو تفکیک متفاوت است —
    به تفکیک کالا و به تفکیک انبار. اگر هر دو در یک برگه می‌آمدند کاربر
    مجبور بود دو جدول ناهم‌طول را کنار هم مقایسه کند.
    """
    recon = ctx.get('recon') or {}
    money = bool(recon.get('money_visible', True))
    totals = recon.get('totals') or {}
    settings = recon.get('settings') or {}

    info = _stock_info(ctx)
    if settings.get('inventory_account'):
        info.append(f'حساب موجودی: {_obj_name(settings.get("inventory_account"))}')
    if settings.get('costing_method'):
        info.append(f'روش بها: {settings["costing_method"]}')

    notes = []
    if not money:
        notes.append('هشدار: مجوز «دیدن ارزش ریالی موجودی» ندارید؛ ستون‌های ریالی در فایل نیامده‌اند.')
    if settings.get('default_account_configured') is False:
        notes.append('هشدار: حساب پیش‌فرضِ موجودی کالا تنظیم نشده — بخشی از موجودی به هیچ حسابی وصل نمی‌شود.')
    if totals.get('unassigned'):
        notes.append('هشدار: بخشی از موجودی به هیچ حسابِ موجودی وصل نیست (ردیف «بدون حسابِ موجودی»).')
    if totals.get('unknown_movement_types'):
        notes.append(f'هشدار: {totals["unknown_movement_types"]} تراکنش با نوع ناشناخته '
                     'در محاسبٔ «اثر بی‌سند» لحاظ نشده است.')
    if totals.get('has_diff'):
        notes.append('هشدار: ماندهٔ انبار با ماندهٔ دفتر برابر نیست؛ ستون «بی‌دلیل» '
                     'اختلافِ توضیح‌داده‌نشده است.')

    # ایندکس ستون‌های پولی را موقع ساختن می‌شماریم، نه با ثابت: اگر روزی
    # ستونی کم/اضافه شود، ``money`` جابه‌جا نمی‌شود و پول در ستون متنی
    # نوشته نمی‌شود (و برعکس).
    headers = ['کد', 'حساب']
    money_cols = []
    if money:
        headers += ['ماندهٔ انبار', 'ماندهٔ دفتر', 'اختلاف']
    headers += ['تراکنش', 'بی‌سند']
    if money:
        headers += ['بی‌دلیل']
    headers += ['وضعیت']

    def _acct_row(code, name, r):
        row = [code, name]
        if money:
            money_cols.extend([len(row), len(row) + 1, len(row) + 2])
            row += [r.get('stock_value'), r.get('ledger_balance'), r.get('gap')]
        row += [r.get('movements'), r.get('unposted_count')]
        if money:
            money_cols.append(len(row))
            row.append(r.get('unexplained'))
        row.append('متوازن' if r.get('balanced') else 'دارای اختلاف')
        return row

    rows = []
    for r in recon.get('accounts') or []:
        acct = r.get('account')
        rows.append(_acct_row(r.get('code') or '',
                              r.get('name') or _obj_name(acct) or 'بدون حسابِ موجودی', r))
    recon_totals = dict(totals)
    recon_totals.setdefault('balanced', not totals.get('has_diff'))
    totals_row = _acct_row('', 'جمع کل', recon_totals)

    if money:
        prod_headers = ['کالا', 'ارزش موجودی', 'اثر بی‌سند', 'تراکنش بی‌سند']
        prod_money = (1, 2)
        prod_rows = [[_obj_name(p.get('product')) or p.get('name') or '',
                      p.get('stock_value'), p.get('unposted'), p.get('unposted_count')]
                     for p in recon.get('by_product') or []]
    else:
        prod_headers = ['کالا', 'تراکنش بی‌سند']
        prod_money = ()
        prod_rows = [[_obj_name(p.get('product')) or p.get('name') or '',
                      p.get('unposted_count')] for p in recon.get('by_product') or []]

    wh_headers = ['انبار', 'مقدار']
    wh_money = ()
    if money:
        wh_headers += ['ارزش', 'اثر بی‌سند']
        wh_money = (2, 3)
    wh_headers += ['تراکنش بی‌سند']
    wh_rows = []
    for w in recon.get('warehouses') or []:
        row = [_obj_name(w.get('warehouse')), w.get('qty')]
        if money:
            row += [w.get('value'), w.get('unposted')]
        row.append(w.get('unposted_count'))
        wh_rows.append(row)

    return [
        {'name': 'مغایرت‌گیری حساب‌ها', 'headers': headers, 'rows': rows,
         'money': tuple(money_cols), 'totals': totals_row, 'notes': notes, 'info': info},
        {'name': 'علت‌یابی کالا', 'headers': prod_headers, 'rows': prod_rows,
         'money': prod_money, 'totals': None, 'notes': notes, 'info': info},
        {'name': 'علت‌یابی انبار', 'headers': wh_headers, 'rows': wh_rows,
         'money': wh_money, 'totals': None, 'notes': notes, 'info': info},
    ]
