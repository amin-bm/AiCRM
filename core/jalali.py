"""تقویم شمسی برای فرم‌ها.

دیتابیس تاریخ‌ها را میلادی (``DateField``) نگه می‌دارد، اما کاربر تاریخ را
شمسی وارد یا انتخاب می‌کند. این ماژول لایهٔ ترجمهٔ دوطرفه را فراهم می‌کند:

* ``JalaliDateField`` — ورودی شمسی را به ``datetime.date`` میلادی تبدیل می‌کند.
* ``JalaliDateInput`` — تاریخ را با ارقام فارسی (نمونهٔ ``۱۴۰۵/۰۹/۱۷``) نشان
  می‌دهد و یک دکمه برای باز کردن تقویم کنار آن می‌گذارد؛ خودِ تقویم توسط
  ``static/js/jalali-date.js`` ساخته می‌شود.
"""
from __future__ import annotations

import re
from datetime import date as _date, datetime as _datetime

import jdatetime
from django import forms
from django.core.exceptions import ValidationError
from django.utils.html import format_html
from django.utils.safestring import mark_safe

FA_DIGITS = '۰۱۲۳۴۵۶۷۸۹'
AR_DIGITS = '٠١٢٣٤٥٦٧٨٩'
LATIN_DIGITS = '0123456789'

# ارقام فارسی و عربی → لاتین (برای تجزیهٔ ورودی کاربر)
_DIGIT_MAP = {ord(c): LATIN_DIGITS[i % 10] for i, c in enumerate(FA_DIGITS + AR_DIGITS)}

_DATE_RE = re.compile(r'^\s*(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*$')

INVALID = 'تاریخ نامعتبر است. نمونهٔ درست: ۱۴۰۵/۰۹/۱۷'


def to_latin_digits(text) -> str:
    """«۱۴۰۵/۰۹» یا «۱۴۰۵/۰۹» → «1405/09»."""
    return str(text).translate(_DIGIT_MAP)


def to_fa_digits(text) -> str:
    """ارقام لاتین را به فارسی تبدیل می‌کند؛ بقیهٔ نویسه‌ها دست‌نخورده می‌مانند."""
    return ''.join(FA_DIGITS[int(c)] if c.isascii() and c.isdigit() else c for c in str(text))


def parse_jalali(value):
    """«۱۴۰۵/۰۹/۱۷» یا «1405-9-17» → ``(1405, 9, 17)``.

    در صورت نامعتبر بودن، ``ValidationError`` با پیام فارسی برمی‌گرداند.
    """
    if value is None:
        raise ValidationError('تاریخ را وارد کنید.')
    match = _DATE_RE.match(to_latin_digits(str(value)))
    if not match:
        raise ValidationError(INVALID)
    year, month, day = (int(part) for part in match.groups())
    try:
        jdatetime.date(year, month, day)
    except (ValueError, OverflowError) as exc:
        raise ValidationError(INVALID) from exc
    return year, month, day


def jalali_to_date(year: int, month: int, day: int) -> _date:
    """تاریخ شمسی → ``datetime.date`` میلادی (همان چیزی که در دیتابیس می‌نشیند)."""
    return jdatetime.date(year, month, day).togregorian()


def format_jalali(value) -> str:
    """``datetime.date`` میلادی → «۱۴۰۵/۰۹/۱۷» با ارقام فارسی."""
    if isinstance(value, _datetime):
        value = value.date()
    jalali = jdatetime.date.fromgregorian(date=value)
    return to_fa_digits(f'{jalali.year:04d}/{jalali.month:02d}/{jalali.day:02d}')


CalendarIcon = mark_safe(
    '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" '
    'stroke-width="1.8" stroke-linecap="round" aria-hidden="true">'
    '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4M16 3v4M3 10h18"/>'
    '</svg>'
)


class JalaliDateInput(forms.TextInput):
    """ورودی متن با منظرٔ شمسی + دکمهٔ باز کردن تقویم."""

    def __init__(self, attrs=None):
        defaults = {
            'class': 'input jdp-input',
            'autocomplete': 'off',
            'placeholder': '۱۴۰۰/۰۱/۰۱',
            'inputmode': 'numeric',
            'aria-label': 'تاریخ شمسی',
        }
        defaults.update(attrs or {})
        super().__init__(defaults)

    def _display(self, value):
        """هر مقدارِ دریافتی را به رشتهٔ شمسی با ارقام فارسی تبدیل می‌کند."""
        if value is None or value == '':
            return ''
        if isinstance(value, (_date, _datetime)):
            return format_jalali(value)
        parsed = parse_date_flex(value)  # شمسی (ارقام فارسی/لاتین با / یا .) یا ISO میلادی
        if parsed is not None:
            return format_jalali(parsed)
        return str(value)

    def render(self, name, value, attrs=None, renderer=None):
        merged = dict(self.attrs)
        merged.update(attrs or {})
        merged['type'] = 'text'
        control = super().render(name, self._display(value), merged, renderer)
        return format_html(
            '<span class="jdp" data-jdp>'
            '{}'
            '<button type="button" class="jdp-toggle" aria-label="نمایش تقویم شمسی">{}</button>'
            '</span>',
            control,
            CalendarIcon,
        )


class JalaliDateField(forms.Field):
    """فیلدی که مقدار شمسی می‌گیرد و ``datetime.date`` میلادی تحویل می‌دهد."""

    widget = JalaliDateInput
    default_error_messages = {'invalid': INVALID}

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, _datetime):
            return value.date()
        if isinstance(value, _date):
            return value
        year, month, day = parse_jalali(value)
        return jalali_to_date(year, month, day)

    def prepare_value(self, value):
        """مقدار اولیهٔ مدل (میلادی) را برای نمایش شمسی آماده می‌کند."""
        if value in self.empty_values:
            return ''
        return format_jalali(value)

    def has_changed(self, initial, data):
        try:
            return self.to_python(data) != self.to_python(initial)
        except ValidationError:
            return True


def parse_date_flex(raw):
    """یک فیلد تاریخ که ممکن است شمسی یا میلادی باشد ← ``datetime.date`` یا ``None``.

    - ارقام فارسی/عربی، یا جداکنندهٔ ``/`` و ``.`` ⇒ تقویم جلیلی.
    - ارقام لاتین با ``-`` ⇒ ISO میلادی (``YYYY-MM-DD``)؛ سازگاری کامل با داده‌ها و
      فرم‌های موجود که هنوز رشتهٔ میلادی می‌فرستند.
    - خالی یا نامعتبر ⇒ ``None`` (تصمیم خطا با ویو است، نه این تابع).
    """
    if raw is None:
        return None
    if isinstance(raw, _datetime):
        return raw.date()
    if isinstance(raw, _date):
        return raw
    s = str(raw).strip()
    if not s:
        return None
    # ارقام فارسی/عربی یا جداکنندهٔ «/» و «.» ⇒ شمسی؛ در غیر این صورت ISO میلادی.
    if any(c in FA_DIGITS + AR_DIGITS for c in s) or '/' in s or '.' in s:
        try:
            year, month, day = parse_jalali(s)
            return jalali_to_date(year, month, day)
        except ValidationError:
            return None
    try:
        parts = s.split('-')
        if len(parts) == 3:
            return _date(*(int(p.strip()) for p in parts))
    except (ValueError, TypeError):
        return None
    return None
