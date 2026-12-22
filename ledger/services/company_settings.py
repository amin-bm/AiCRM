# -*- coding: utf-8 -*-
"""تنظیمات حسابداری شرکت — «کدام حساب، پیش‌فرضِ کدام ماژول است».

چرا این اعتبارسنجی یک *سرویس* است و نه چند `if` داخل ویو: ``LedgerSetting``
دادهٔ تزئینی نیست. ``trading.services._settings`` و
``ledger.services.cheques._cheque_account`` و ``resolve_counterpart`` هر کدام
از همین ردیف حساب‌های پیش‌فرض را برمی‌دارند و *سند* می‌سازند. یک تنظیمِ اشتباه
ساعت‌ها بعد به‌شکل سندِ غلط (یا خطای بی‌توضیحِ «init_company_ledger را اجرا
کنید» برای کاربری که هیچ دسترسی ترمینالی ندارد) بیرون می‌زند. پس قانون اینجاست،
قبل از نوشتن، نه در تمپلیت.

قانون‌ها:

- حساب باید از **همان شرکت** باشد؛ وگرنه ``ValidationError`` (مثل بقیهٔ سرویس‌های
  مالی و مثل ``_cheque_account``). کدِ حساب‌ها بین شرکت‌ها تکرارشدنی است، پس
  pkِ اشتباه بی‌صدا از شرکتِ همکجار هم قابل انتخاب است.
- حساب باید ``is_active`` و ``is_postable`` باشد: حسابِ **گروهی** یا **راکد** نمی‌تواند
  مقصدِ قلمِ سند باشد، و «پیش‌فرضِ» غیرقابل‌ثبت یعنی خطای لحظهٔ صدور سند.
- خالی‌کردن یک فیلد مجاز است (پیش‌فرض برداشته می‌شود، ``None`` می‌شود).
- نامیدانی که در فرم نمی‌آیند دست‌نخورده می‌مانند (به‌روزرسانی جزئی مجاز است).
- واحد پول بعد از ``strip`` تهی نیست و حداکثر ``_MAX_UNIT`` کاراکتر است.
- **همهٔ** خطاها قبل از اولین نوشتن جمع می‌شوند: نصفه ذخیره شدنِ تنظیمات از رد
  شدنِ کلِ فرم بدتر است، چون ماژول‌های خرید/فروش با نیمه‌تنظیم‌شده سند می‌سازند.
"""
from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import Account, AuditLog, LedgerSetting
from .audit import log_event

#: فیلدهای حسابِ ``LedgerSetting`` با برچسبِ فارسی — «منبعِ حقیقت»ِ فرم، ویو و
#: تمپلیت. اگر ستونی به مدل اضافه شد، همین‌جا هم اضافه می‌شود.
ACCOUNT_FIELDS = (
    ('ar_account', 'حساب‌های دریافتنی'),
    ('ap_account', 'حساب‌های پرداختنی'),
    ('sales_account', 'حساب فروش'),
    ('purchase_account', 'حساب خرید'),
    ('cogs_account', 'بهای تمام‌شدهٔ کالای فروش‌رفته'),
    ('inventory_account', 'موجودی کالا و مواد اولیه'),
    ('vat_output_account', 'مالیات بر ارزش افزوده خروجی'),
    ('vat_input_account', 'مالیات بر ارزش افزوده ورودی'),
    ('closing_account', 'حساب سود و زیان انتخاب‌شده (اختتامیه)'),
    ('cheques_receiving_account', 'اسناد دریافتنی (چک)'),
    ('cheques_payable_account', 'اسناد پرداختنی (چک)'),
)

#: نامیدان‌های حساب، برای اینکه ویو لازم نباشد آن‌ها را بشمارد.
ACCOUNT_FIELD_NAMES = tuple(name for name, _ in ACCOUNT_FIELDS)

#: طولِ ستونِ ``currency_unit`` در مدل؛ فرم باید همان را نگهبانی کند وگرنه
#: ذخیره با ``DatabaseError`` می‌شکند (نه با پیامِ فارسی).
_MAX_UNIT = 20

#: راهنمای مشترکِ پیام‌ها. تنظیمات از این به بعد از *پنل* انجام می‌شود؛ پیامی
#: که کاربر عادی را به ``init_company_ledger`` — دستور ترمینالی که دسترسی
#: ندارد — ارجاع بدهد، بن‌بست است نه راهنما.
PANEL_SETTINGS_HINT = 'از صفحهٔ «تنظیمات حسابداری» پنل تعیین کنید.'

SETTINGS_ROW_HINT = ('تنظیمات حسابداری شرکت هنوز ساخته نشده است؛ ' + PANEL_SETTINGS_HINT
                     + ' حساب‌های پیش‌فرض را انتخاب کنید.')


def missing_row_error():
    """«ردیفِ تنظیمات اصلاً وجود ندارد» — با کلیدِ ``settings``.

    کلید دارد تا در ``message_dict`` بنشیند و فرم/تمپلیت بتواند نشان بدهد؛
    ``ValidationError`` با پیامِ آزاد، ``message_dict`` خالی می‌دهد و هر مصرف‌کننده
    مجبور می‌شود خودش بشکافد.
    """
    return ValidationError({'settings': SETTINGS_ROW_HINT})


def missing_accounts_error(*names):
    """حساب‌های تنظیم‌نشده — یک خطا به‌ازای هر نامیدان، با برچسبِ فارسی.

    چرا کلیدِ نامیدان و نه یک پیام سراسری: تنها راه اینکه صفحهٔ صدور *همان*
    حسابی را هدف بگیرد که کم است و کاربر بداند کدام فیلد را باید در تنظیمات
    پر کند. پیام سراسری کاربر را به گشتن در یازده فیلد فرود می‌آورد.
    """
    labels = dict(ACCOUNT_FIELDS)
    return ValidationError({n: f'«{labels[n]}» تنظیم نشده است؛ {PANEL_SETTINGS_HINT}'
                            for n in names})


class UnknownSettingField(ValueError):
    """نامیدانی که در ``ACCOUNT_FIELDS`` نیست — خطای *برنامه* است، نه کاربر.

    ویو دیکشنری را از همین ثابت می‌سازد، پس ورودیِ کاربر نمی‌تواند نامیدانِ
    ناشناخته بیاورد؛ اگر جایی تایپو شد باید همان‌جا صدا کند، نه اینکه بی‌صدا
    نادیده گرفته شود و «ذخیره شد» بگوید.
    """


def get_setting(company):
    """ردیفِ تنظیمات شرکت یا ``None`` (هنوز ساخته نشده).

    عمداً یک ``SELECT`` مستقیم است و ``getattr(company, 'ledger_setting')`` نه:
    رابطهٔ یک‌به‌یکِ معکوس روی *نمونه* کش می‌شود (``_state.fields_cache``) و
    ``save_setting`` آن کش را پاک نمی‌کند.
    """
    if company is None:
        return None
    return LedgerSetting.objects.filter(company=company).first()


def _snapshot(setting):
    """وضعیتِ کامل برای ``old``/``new`` تاریخچه: کد + نام هر حساب.

    چرا *کامل* و نه فقط تغییر‌یافته‌ها: سؤالِ حسابرس «کِی و چه‌کسی حساب پیش‌فرضِ
    فروش را عوض کرد» است و مقایسهٔ دو اسنپ‌شات جوابش می‌دهد؛ diffِ جزئی باید
    سمت خواننده ساخته شود.
    """
    data = {'currency_unit': setting.currency_unit}
    for name, label in ACCOUNT_FIELDS:
        acc = getattr(setting, name, None)
        data[name] = f'{label}: {acc.code} — {acc.name}' if acc is not None else None
    return data


def _resolve_account(company, name, value, errors):
    """مقدارِ فرم را به ``Account`` (یا ``None``) می‌رساند؛ خطا را جمع می‌کند."""
    label = dict(ACCOUNT_FIELDS)[name]
    if value is None or str(value).strip() == '':
        return None
    try:
        pk = int(str(value).strip())
    except (TypeError, ValueError):
        errors[name] = f'«{label}»: مقدار انتخاب‌شده حسابِ معتبر نیست.'
        return None
    # فیلتر با ``company``: pkِ حسابِ شرکتِ دیگر پیدا نمی‌شود، پس پیام هم
    # «متعلق به این شرکت نیست» است — نه «یافت نشد» (که در را به Enumeration باز کند).
    acc = Account.objects.filter(company=company, pk=pk).first()
    if acc is None:
        errors[name] = f'«{label}»: حساب متعلق به این شرکت نیست.'
        return None
    if not acc.is_postable:
        errors[name] = (f'«{label}»: حساب «{acc.code} — {acc.name}» گروهی است '
                        f'و قابلِ ثبت‌شدن نیست.')
        return None
    if not acc.is_active:
        errors[name] = (f'«{label}»: حساب «{acc.code} — {acc.name}» غیرفعال است.')
        return None
    return acc


def save_setting(company, user, *, currency_unit=None, accounts=None):
    """تنظیمات شرکت را ایجاد/به‌روزرسانی می‌کند و یک سطر تاریخچه می‌نویسد.

    - ``currency_unit`` اگر ``None`` باشد دست‌نخورده می‌ماند (و در ایجادِ اول،
      پیش‌فرضِ مدل «تومان» می‌گیرد).
    - ``accounts`` فقط نامیدان‌های *present* را عوض می‌کند.
    - خطای اعتبارسنجی: ``ValidationError`` با کلیدِ نامیدانِ فیلد.
    """
    accounts = accounts or {}
    unknown = set(accounts) - set(ACCOUNT_FIELD_NAMES)
    if unknown:
        raise UnknownSettingField(
            f'نامیدانِ ناشناخته در تنظیمات حسابداری: {sorted(unknown)}')

    errors = {}
    resolved = {}
    for name in ACCOUNT_FIELD_NAMES:
        if name not in accounts:
            continue
        resolved[name] = _resolve_account(company, name, accounts[name], errors)

    if currency_unit is not None:
        unit = str(currency_unit).strip()
        if not unit:
            errors['currency_unit'] = 'واحد پول نمی‌تواند خالی باشد.'
        elif len(unit) > _MAX_UNIT:
            errors['currency_unit'] = f'واحد پول حداکثر {_MAX_UNIT} کاراکتر است.'

    if errors:
        raise ValidationError(errors)

    setting = get_setting(company)
    creating = setting is None
    old = None if creating else _snapshot(setting)
    if creating:
        setting = LedgerSetting(company=company)
    for name, acc in resolved.items():
        setattr(setting, name, acc)
    if currency_unit is not None:
        setting.currency_unit = str(currency_unit).strip()

    with transaction.atomic():
        setting.save()
        log_event(company, user, AuditLog.Action.SETTING_UPDATE, setting,
                  old=old, new=_snapshot(setting),
                  obj_repr=f'تنظیمات حسابداری شرکت {company.name}')
    return setting
