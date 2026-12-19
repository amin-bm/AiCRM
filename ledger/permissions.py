# -*- coding: utf-8 -*-
"""کاتالوگ مجوزهای ماژول حسابداری + نقش‌های پیش‌فرض.

قواعد:
- کد مجوز: ``<ماژول>.<عمل>`` (مثل ``voucher.create``, ``period.close``).
- ``role.manage`` و ``setting.manage`` فقط برای مدیر شرکت (استثنا از قاعدهٔ «مدیر مالی همه‌چیز»).
- ``matches()`` الگو ``ماژول.*`` را پشتیبانی می‌کند؛ اعمال در سرویس‌ها و Viewها
  سمت سرور چک می‌شوند (هرگز فقط با پنهان‌کردن دکمه در UI).
"""
from .models import AccountRole

MODULES = [
    'voucher',      # اسناد حسابداری
    'account',      # کدینگ حساب‌ها
    'party',        # اشخاص (مشتری/فروشنده/کارمند...)
    'costcenter',   # مراکز هزینه
    'fiscal',       # سال مالی / باز و بستن دوره
    'report',       # گزارش‌ها
    'audit',        # تاریخچهٔ عملیات
    'role',         # نقش‌ها و دسترسی اعضا
    'setting',      # تنظیمات شرکت
    'treasury',     # دریافت و پرداخت (صندوق/بانک)
    'cheque',       # چک‌ها (دریافتنی/پرداختنی)
    'purchase',     # فاکتورهای خرید
    'sales',        # فاکتورهای فروش
]

ACTIONS = ['view', 'create', 'edit', 'delete', 'export']

SPECIAL_ACTIONS = [
    'period.close',     # بستن دورهٔ مالی
    'period.reopen',    # بازکردن دورهٔ مالی
    'report.financial', # دسترسی به گزارش‌های حساس مالی
    'audit.view',       # مشاهدهٔ تاریخچهٔ عملیات
    'stock.value',      # دیدن ارزش ریالی موجودی انبار
]


def has_accounting_access(user, company):
    """«ورود به پنل حسابداری»: سوپریوزر، مدیر شرکت، یا هر نقش مالی."""
    from .services.access import perms_of
    if user.is_superuser:
        return True
    member = getattr(company, '_member_cache', None)
    if member is None:
        from accounts.models import CompanyMember
        member = CompanyMember.objects.filter(
            user=user, company=company, status='active').first()
    if member is not None and member.is_manager:
        return True
    perms = perms_of(user, company)
    return any(p.startswith(('voucher.', 'party.', 'treasury.', 'cheque.',
                             'purchase.', 'sales.', 'report.', 'account.',
                             'fiscal.'))
               for p in perms)

MODULE_LABELS = {
    'voucher': 'اسناد حسابداری',
    'account': 'کدینگ حساب‌ها',
    'party': 'اشخاص',
    'costcenter': 'مراکز هزینه',
    'fiscal': 'سال مالی',
    'report': 'گزارش‌ها',
    'audit': 'تاریخچهٔ عملیات',
    'role': 'نقش‌ها و دسترسی‌ها',
    'setting': 'تنظیمات',
    'treasury': 'دریافت و پرداخت',
    'cheque': 'چک‌ها',
    'purchase': 'فاکتورهای خرید',
    'sales': 'فاکتورهای فروش',
}

ACTION_LABELS = {
    'view': 'مشاهده',
    'create': 'ایجاد',
    'edit': 'ویرایش',
    'delete': 'حذف',
    'export': 'خروجی',
}

SPECIAL_LABELS = {
    'period.close': 'بستن دورهٔ مالی',
    'period.reopen': 'بازکردن دورهٔ مالی',
    'report.financial': 'گزارش‌های مالی حساس',
    'audit.view': 'مشاهدهٔ تاریخچهٔ عملیات',
    'stock.value': 'ارزش ریالی موجودی انبار (ستون پولی گزارش‌ها)',
}


def all_codes():
    """همهٔ کدهای مجوز ممکن سیستم (برای پرکردن UI نقش‌ها)."""
    codes = [f'{m}.{a}' for m in MODULES for a in ACTIONS]
    return codes + list(SPECIAL_ACTIONS)


def code_label(code):
    """برچسب فارسی یک کد مجوز (برای نمایش در UI)."""
    if code in SPECIAL_LABELS:
        return SPECIAL_LABELS[code]
    module, _, action = code.partition('.')
    return f"{MODULE_LABELS.get(module, module)} — {ACTION_LABELS.get(action, action)}"


def matches(granted, required):
    """آیا مجوز ``required`` با مجموعهٔ ``granted`` پوشش داده می‌شود؟

    پشتیبانی از الگو ``ماژول.*`` (همهٔ عمل‌های یک ماژول) و ``*`` (همه‌چیز).
    """
    if '*' in granted or required in granted:
        return True
    module = required.split('.')[0]
    return f'{module}.*' in granted


def _finance_manager_permissions():
    """مدیر مالی: همه‌چیز منهای مدیریت نقش‌ها و تنظیمات."""
    perms = [f'{m}.*' for m in MODULES if m not in ('role', 'setting')]
    perms += ['period.close', 'report.financial', 'audit.view', 'stock.value']
    return sorted(set(perms))


def _senior_accountant_permissions():
    """حسابدار ارشد: همان مدیر مالی منهای ``period.reopen``.

    چون ``period.*`` شامل بازکردن دوره هم می‌شود، به‌جای الگو عمل‌های
    دوره را صریح و محدود می‌دهیم.
    """
    perms = []
    for m in MODULES:
        if m == 'period':
            perms += ['period.view', 'period.close']
        elif m in ('role', 'setting'):
            continue
        else:
            perms.append(f'{m}.*')
    perms += ['report.financial', 'audit.view', 'stock.value']
    return sorted(set(perms))


def _accountant_permissions():
    return sorted(set([
        'voucher.view', 'voucher.create', 'voucher.edit',
        'account.view', 'party.view', 'party.create',
        'costcenter.view', 'fiscal.view', 'report.view',
        'dashboard.view',
    ]))


# (نام نقش، مجوزها، توضیح)
SYSTEM_ROLES = [
    ('مدیر شرکت', ['*'], 'دسترسی کامل به همهٔ ماژول‌ها از جمله نقش‌ها و تنظیمات.'),
    ('مدیر مالی', _finance_manager_permissions(), 'کنترل کامل مالی؛ بدون دسترسی به نقش‌ها و تنظیمات.'),
    ('حسابدار ارشد', _senior_accountant_permissions(), 'همان مدیر مالی منهای بازکردن دورهٔ مالی.'),
    ('حسابدار', _accountant_permissions(), 'ثبت و ویرایش سند؛ بدون دسترسی به گزارش‌های حساس و تاریخچه.'),
    ('کاربر فروش', ['sales.*', 'party.view', 'voucher.view', 'report.view', 'dashboard.view'], 'مشاهدهٔ فروش و صدور سند فروش.'),
    ('کاربر خرید', ['purchase.*', 'party.view', 'voucher.view', 'report.view', 'dashboard.view'], 'مشاهدهٔ خرید و صدور سند خرید.'),
    ('خزانه‌دار', ['treasury.*', 'cheque.*', 'voucher.view', 'voucher.create', 'party.view', 'report.view', 'dashboard.view'], 'دریافت/پرداخت و چک و بانک.'),
    ('بیننده', [f'{m}.view' for m in MODULES], 'فقط مشاهدهٔ داده‌ها.'),
]


def seed_system_roles(company):
    """۸ نقش سیستمی را برای یک شرکت ایجاد می‌کند (بدون تغییر نقش‌های موجود)."""
    created = []
    for name, perms, _description in SYSTEM_ROLES:
        role, was_created = AccountRole.objects.get_or_create(
            company=company, name=name,
            defaults={'is_system': True, 'permissions': perms},
        )
        if was_created:
            created.append(role)
    return created
