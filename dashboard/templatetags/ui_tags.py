import datetime as _dt

import jdatetime
from django import template
from django.utils import timezone
from django.utils.safestring import mark_safe

register = template.Library()

PERSIAN_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')

MONTHS = [
    'فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
    'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند',
]

# Indexed by datetime.weekday() (Monday=0 .. Sunday=6)
WEEKDAYS = ['دوشنبه', 'سه‌شنبه', 'چهارشنبه', 'پنجشنبه', 'جمعه', 'شنبه', 'یکشنبه']


def _fa(value):
    return str(value).translate(PERSIAN_DIGITS)


def _gregorian(value):
    """Normalize date/datetime (aware or naive) to a local date object."""
    if isinstance(value, _dt.datetime):
        return timezone.localdate(value)
    return value


@register.filter
def fa(value):
    """Convert Latin digits of a value to Persian digits."""
    return _fa(value)


@register.filter
def fa_amount(value):
    """Persian digits + «٬» thousands grouping: 1234567 -> ۱٬۲۳۴٬۵۶۷.

    None renders as «—» so tables/KPIs never show an empty cell.
    """
    if value is None:
        return '—'
    try:
        n = int(value)
    except (TypeError, ValueError):
        return value
    sign = '-' if n < 0 else ''
    return sign + _fa(f'{abs(n):,}'.replace(',', '٬'))


@register.filter
def toman(value):
    """Format an amount as Persian digits with a تومان suffix."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return value
    return _fa(f'{value:,}'.replace(',', '٬')) + ' تومان'


@register.filter
def toman_short(value):
    """Compact amount: میلیون / میلیارد تومان."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return value
    if value >= 1_000_000_000:
        return _fa(f'{value / 1e9:.1f}'.replace('.', '٫')) + ' میلیارد تومان'
    if value >= 1_000_000:
        text = f'{value / 1e6:.1f}'
        if text.endswith('.0'):
            text = text[:-2]
        return _fa(text.replace('.', '٫')) + ' میلیون تومان'
    return toman(value)


@register.simple_tag
def jalali_short(value):
    """e.g. ۱۶ آذر ۱۴۰۵"""
    if not value:
        return '—'
    j = jdatetime.date.fromgregorian(date=_gregorian(value))
    return _fa(f'{j.day} {MONTHS[j.month - 1]} {j.year}')


@register.simple_tag
def jalali_full(value):
    """e.g. دوشنبه، ۱۶ آذر ۱۴۰۵"""
    if not value:
        return '—'
    date = _gregorian(value)
    j = jdatetime.date.fromgregorian(date=date)
    return f'{WEEKDAYS[date.weekday()]}، ' + _fa(f'{j.day} {MONTHS[j.month - 1]} {j.year}')


@register.simple_tag
def jalali_today():
    return jalali_full(timezone.localdate())


#Expose the number/amount helpers as simple tags too (used as {% fa x %} in templates).
for _name in ('fa', 'toman', 'toman_short'):
    register.simple_tag(globals()[_name], name=_name)


ICONS = {
    'sparkle': '<path d="M12 2l2.3 7.7L22 12l-7.7 2.3L12 22l-2.3-7.7L2 12l7.7-2.3L12 2z"/>',
    'home': '<path d="M3 9.5L12 3l9 6.5V20a1.5 1.5 0 0 1-1.5 1.5H15v-7h-6v7H4.5A1.5 1.5 0 0 1 3 20V9.5z"/>',
    'users': '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    'building': '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M9 21v-4h6v4"/><path d="M8 7h2M14 7h2M8 11h2M14 11h2"/>',
    'target': '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    'check-square': '<polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
    'check-circle': '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'search': '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/>',
    'x': '<path d="M18 6L6 18M6 6l12 12"/>',
    'mail': '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M22 6l-10 7L2 6"/>',
    'phone': '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.79 19.79 0 0 1 2.12 4.18 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.58 2.81.7A2 2 0 0 1 22 16.92z"/>',
    'trash': '<path d="M3 6h18"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>',
    'edit': '<path d="M17 3a2.83 2.83 0 0 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/>',
    'calendar': '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M16 2v4M8 2v4M3 9.5h18"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/>',
    'log-out': '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><path d="M21 12H9"/>',
    'chevron-down': '<polyline points="6 9 12 15 18 9"/>',
    'user': '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    'globe': '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a15 15 0 0 1 4 9 15 15 0 0 1-4 9 15 15 0 0 1-4-9 15 15 0 0 1 4-9z"/>',
    'map-pin': '<path d="M21 10c0 7-9 12-9 12s-9-5-9-12a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
    'zap': '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    'trending-up': '<polyline points="22 7 13.5 15.5 8.5 10.5 2 17"/><polyline points="16 7 22 7 22 13"/>',
    'flag': '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><path d="M4 22v-7"/>',
    'briefcase': '<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/>',
    'menu': '<path d="M3 6h18M3 12h18M3 18h18"/>',
    'box': '<path d="M21 8l-9-5-9 5 9 5 9-5z"/><path d="M3 8v8l9 5 9-5V8"/><path d="M12 13v8"/>',
    'file-text': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><path d="M9 13h6M9 17h6"/>',
    'credit-card': '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>',
    'book': '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
    'bar-chart': '<path d="M12 20V10M18 20V4M6 20v-4"/>',
    'percent': '<path d="M19 5L5 19"/><circle cx="6.5" cy="6.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/>',
    'wallet': '<path d="M20 12V8H6a2 2 0 0 1 0-4h12v4"/><path d="M4 6v12a2 2 0 0 0 2 2h14v-4"/><path d="M18 12a2 2 0 0 0 0 4h4v-4z"/>',
    'settings': '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
}


@register.simple_tag
def svg_icon(name, cls=''):
    paths = ICONS.get(name, '')
    if not paths:
        return ''
    return mark_safe(
        f'<svg class="ic {cls}" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{paths}</svg>'
    )


@register.simple_tag(takes_context=True)
def can_warehouse(context):
    """آیا کاربر به «پنل انبارداری» شرکت جاری دسترسی دارد؟

    دو دروازه **با هم**: مجوز ``doc.view`` (RBAC مشترک با حسابداری) و وجود
    سطر ``WarehouseStaff`` فعال (یعنی به‌عنوان انباردار تعیین شده باشد).
    این فقط برای منو است؛ ویوها دوباره سمت سرور چک می‌کنند.
    """
    request = context.get('request')
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    company = getattr(request, 'active_company', None)
    if company is None:
        return False
    from inventory.access import staff_row, user_can
    if staff_row(user, company) is None:
        return False
    return user_can(user, company, 'doc.view')


@register.simple_tag(takes_context=True)
def can_ledger_panel(context):
    """آیا کاربر «پنل مستقل حسابداری» این شرکت را می‌بیند؟

    همان دروازه‌ای که ویوهای حسابداری استفاده می‌کنند
    (``ledger.permissions.has_accounting_access``) تا منو و مقصد هرگز واگرا
    نشوند: اگر ورودی منو دیده شود، خودِ صفحه هم ۴۰۳ نمی‌دهد و برعکس.
    فقط برای UI است؛ ویو دوباره سمت سرور چک می‌کند.
    """
    request = context.get('request')
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    company = getattr(request, 'active_company', None)
    if company is None:
        return False
    from ledger.permissions import has_accounting_access
    return has_accounting_access(user, company)


@register.simple_tag(takes_context=True)
def can_do(context, code):
    """مجوز حسابداری را برای نمایش (ناوبری/دکمه) بررسی می‌کند.

    فقط برای UI است؛ ویوهای گزارش سمت سرور دوباره چک می‌کنند.
    """
    request = context.get('request')
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    company = getattr(request, 'active_company', None)
    if company is None:
        return False
    from ledger.services.access import user_can
    return user_can(user, company, code)


@register.simple_tag
def jalali_input(name, value=None, **attrs):
    """ورودی تاریخ شمسی: متن با ارقام فارسی + دکمهٔ تقویم (``jalali-date.js``).

    مقدار می‌تواند شمسی (``۱۴۰۵/۰۹/۱۷``)، ISO میلادی یا ``date`` باشد؛ ویجت
    همیشه شمسی نمایش می‌دهد. خروجی به‌شمسی برای سرور فرستاده می‌شود و
    ``parse_date_flex`` در ویوها آن را می‌پذیرد.
    نمونه: ``{% jalali_input "date" form_date required="required" %}``
    """
    from core.jalali import JalaliDateInput
    widget = JalaliDateInput()
    extra = {k: v for k, v in attrs.items() if v not in (None, '', False)}
    return widget.render(name, value if value is not None else '', extra)