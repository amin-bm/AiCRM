# -*- coding: utf-8 -*-
"""کدینگ حساب‌های پیش‌فرض (استاندارد ایران، ساده‌شده) برای Seed شرکت‌ها.

سلسه‌مراتبی است: کد والد با ``parent_code`` مشخص می‌شود و در Seed دو پاسه
ساخته می‌شود (والدها قبل از فرزند). ``nature`` ماهیت طبیعی حساب است:
- asset / expense → بدهکار (debit)
- liability / equity / income → بستانکار (credit)

حساب‌هایی که ``party_linkable=True`` هستند تفضیلی‌اند (دریافتنی/پرداختنی/فروش/خرید)
و در فازهای بعد به شخص (Party) گره می‌خورند.
"""
from .models import Account

# (code, name, type, nature, parent_code, party_linkable)
DEFAULT_CHART = [
    # ── ۱) دارایی‌ها ─────────────────────────────────────────────
    ('1', 'دارایی‌ها', Account.Type.ASSET, Account.Nature.DEBIT, None, False),
    ('11', 'دارایی‌های جاری', Account.Type.ASSET, Account.Nature.DEBIT, '1', False),
    ('1101', 'صندوق', Account.Type.ASSET, Account.Nature.DEBIT, '11', False),
    ('1102', 'بانک', Account.Type.ASSET, Account.Nature.DEBIT, '11', False),
    ('1201', 'دریافتنی‌ها (حساب‌های دریافتنی)', Account.Type.ASSET, Account.Nature.DEBIT, '11', True),
    ('1202', 'اسناد دریافتنی (چک‌های در جریان وصول)', Account.Type.ASSET, Account.Nature.DEBIT, '11', False),
    ('1204', 'مالیات و عوارض (مالیات ارزش افزوده خرید)', Account.Type.ASSET, Account.Nature.DEBIT, '11', False),
    ('1203', 'موجودی مواد و کالا', Account.Type.ASSET, Account.Nature.DEBIT, '11', True),
    ('1205', 'پیش‌پرداخت‌ها', Account.Type.ASSET, Account.Nature.DEBIT, '11', False),
    ('13', 'دارایی‌های غیرجاری', Account.Type.ASSET, Account.Nature.DEBIT, '1', False),
    ('1301', 'دارایی ثابت', Account.Type.ASSET, Account.Nature.DEBIT, '13', False),
    ('1302', 'استهلاک انباشته', Account.Type.ASSET, Account.Nature.CREDIT, '13', False),
    # ── ۲) بدهی‌ها ───────────────────────────────────────────────
    ('2', 'بدهی‌ها', Account.Type.LIABILITY, Account.Nature.CREDIT, None, False),
    ('21', 'بدهی‌های جاری', Account.Type.LIABILITY, Account.Nature.CREDIT, '2', False),
    ('2101', 'پرداختنی‌ها (حساب‌های پرداختنی)', Account.Type.LIABILITY, Account.Nature.CREDIT, '21', True),
    ('2104', 'اسناد پرداختنی (چک‌های در جریان پرداخت)', Account.Type.LIABILITY, Account.Nature.CREDIT, '21', False),
    ('2103', 'مالیات و عوارض (مالیات ارزش افزوده فروش)', Account.Type.LIABILITY, Account.Nature.CREDIT, '21', False),
    ('2102', 'پیش‌دریافت‌ها', Account.Type.LIABILITY, Account.Nature.CREDIT, '21', False),
    ('22', 'بدهی‌های غیرجاری', Account.Type.LIABILITY, Account.Nature.CREDIT, '2', False),
    # ── ۳) سرمایه ───────────────────────────────────────────────
    ('3', 'سرمایه', Account.Type.EQUITY, Account.Nature.CREDIT, None, False),
    ('31', 'سرمایه و اندوخته', Account.Type.EQUITY, Account.Nature.CREDIT, '3', False),
    ('3101', 'سرمایه اولیه', Account.Type.EQUITY, Account.Nature.CREDIT, '31', False),
    ('3901', 'سود و زیان انباشته (حساب اختتامیه)', Account.Type.EQUITY, Account.Nature.CREDIT, '31', False),
    # ── ۴) درآمدها ───────────────────────────────────────────────
    ('4', 'درآمدها', Account.Type.INCOME, Account.Nature.CREDIT, None, False),
    ('41', 'درآمد عملیاتی', Account.Type.INCOME, Account.Nature.CREDIT, '4', False),
    ('4101', 'فروش', Account.Type.INCOME, Account.Nature.CREDIT, '41', True),
    ('4102', 'مرجوعی از فروش', Account.Type.INCOME, Account.Nature.DEBIT, '41', True),
    ('42', 'درآمدهای غیرعملیاتی', Account.Type.INCOME, Account.Nature.CREDIT, '4', False),
    ('4201', 'سود سهام سرمایه‌گذاری', Account.Type.INCOME, Account.Nature.CREDIT, '42', False),
    # ── ۵) هزینه‌ها ──────────────────────────────────────────────
    ('5', 'هزینه‌ها', Account.Type.EXPENSE, Account.Nature.DEBIT, None, False),
    ('51', 'بهای تمام‌شده', Account.Type.EXPENSE, Account.Nature.DEBIT, '5', False),
    ('5101', 'بهای تمام‌شده کالای فروش‌رفته', Account.Type.EXPENSE, Account.Nature.DEBIT, '51', True),
    ('52', 'هزینه‌های عملیاتی', Account.Type.EXPENSE, Account.Nature.DEBIT, '5', False),
    ('5201', 'هزینه حقوق و دستمزد', Account.Type.EXPENSE, Account.Nature.DEBIT, '52', False),
    ('5202', 'هزینه اجاره', Account.Type.EXPENSE, Account.Nature.DEBIT, '52', False),
    ('5203', 'هزینه آب، برق، تلفن', Account.Type.EXPENSE, Account.Nature.DEBIT, '52', False),
    ('5204', 'هزینه ایاب و ذهاب', Account.Type.EXPENSE, Account.Nature.DEBIT, '52', False),
    ('53', 'هزینه‌های غیرعملیاتی', Account.Type.EXPENSE, Account.Nature.DEBIT, '5', False),
    ('5301', 'هزینه مالی و کارمزد بانک', Account.Type.EXPENSE, Account.Nature.DEBIT, '53', False),
]


def seed_chart(company):
    """ساخت کدینگ پیش‌فرض برای یک شرکت (دو پاسه: والد ← فرزند).

    اگر شرکت از قبل حساب دارد، بدون تغییر Nothing انجام می‌شود و
    ``(0, 'exists')`` برمی‌گرداند. خروجی: ``(created_count, status)``.
    """
    if company.accounts.exists():
        return 0, 'exists'

    created_by_code = {}
    # پاس اول: ریشه‌ها و والدین (parent_code خالی)
    pending = list(DEFAULT_CHART)
    while pending:
        remaining = []
        made = 0
        for code, name, atype, nature, parent_code, linkable in pending:
            if parent_code is not None and parent_code not in created_by_code:
                remaining.append((code, name, atype, nature, parent_code, linkable))
                continue
            account = Account.objects.create(
                company=company, code=code, name=name, type=atype, nature=nature,
                parent=created_by_code.get(parent_code),
                level=(1 if parent_code is None else created_by_code[parent_code].level + 1),
                party_linkable=linkable, is_postable=True,
            )
            created_by_code[code] = account
            made += 1
        if made == 0 and remaining:
            # حلقهٔ والدین ناقص — با خطا بیرون می‌رویم تا دادهٔ خراب ساخته نشود
            raise ValueError(f'کدینگ پیش‌فرض ناقص است؛ والد گم‌شده: {remaining[0][4]}')
        pending = remaining
    return len(created_by_code), 'seeded'
