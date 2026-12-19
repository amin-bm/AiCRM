# گزارش پیشرفت — ماژول چک (`ledger`) : سرآغاز M1 کامل شد

تاریخ: ۱۴۰۴/۰۹/۲۸ (۲۰۲۶-۱۲-۱۹)

## ۱) چه چیزی اضافه شد

### مدل و کدینگ
- `ledger/models.py` → `Cheque`:
  - `direction` = `receive` (دریافتنی) / `pay` (پرداختنی)
  - `status` = `pending` / `collected` / `paid` / `bounced` / `cancelled`
  - `number` شمارهٔ سیستمی یکتا (زیر `transaction.atomic` + `select_for_update`)
  - `party`، `cheque_no`، `bank_name`، `amount`، `issue_date`، `due_date`
  - `cash_account` = حساب اسناد چک (۱۲۰۲ دریافتنی / ۲۱۰۴ پرداختنی)
  - `voucher` (OneToOne، سند صدور) و `settle_voucher` (سند تسویه/برگشت/ابطال)
- `ledger/chart.py` → کدهای `1202` اسناد دریافتنی و `2104` اسناد پرداختنی.
- `ledger/management/commands/init_company_ledger.py` → `_ensure_cheque_accounts`
  + نگاشت دو فیلد جدید روی `LedgerSetting`
  (`cheques_receiving_account` / `cheques_payable_account`).
- migration: `ledger/migrations/0004_...` (فقط دو فیلد تنظیمات).

### سرویس (`ledger/services/cheques.py`)
| تابع | کار | سند |
|---|---|---|
| `create_cheque` | صدور چک | دریافتنی: بدهکار ۱۲۰۲ / بستانکار شخص — پرداختنی: بدهکار شخص / بستانکار ۲۱۰۴ |
| `settle_cheque` | وصول (دریافتنی) یا پاس (پرداختنی) | انتقال از/به حساب اسناد چک به حساب نقد/بانک انتخابی |
| `bounce_cheque` | برگشت چک | برگشت به حساب شخص + ثبت در `settle_voucher` |
| `cancel_cheque` | ابطال | `reverse_voucher` روی سند صدور |
| `maturity_report` | سررسید: معوق + افق ۷ روزه، به تفکیک جهت | — |

همه اتمی (`transaction.atomic`) با `create_voucher` + `finalize_voucher` و `log_event`.
توابع سند از namespace `payments` گرفته می‌شوند تا نام ماژول مهم نباشد.

### مجوز و UI
- `ledger/permissions.py` → ماژول `cheque` با اکشن‌های `view` / `create` / `edit`
  (الگو: ماژول `treasury`).
- `ledger/views_cheques.py` → لیست (فیلتر وضعیت/جهت/شخص)، فرم صدور، جزئیات،
  POST تسویه/برگشت/ابطال، صفحهٔ سررسید — همه با `_resolve_company`، `_nav_qs`،
  `_accounts`، `_service_errors` و دکوراتورهای `require_GET`/`require_POST`.
- `ledger/urls.py` → `cheques/`، `cheques/new/`، `cheques/maturity/`،
  `cheques/<pk>/`، `.../settle/`، `.../bounce/`، `.../cancel/`.
- قالب‌ها: `cheque_list.html` / `cheque_form.html` / `cheque_detail.html` /
  `cheque_maturity.html` + آیتم منوی «چک‌ها» در `templates/base.html`
  با گیت `{% can_do 'cheque.view' %}`.
- `ledger/admin.py` → `ChequeAdmin` (فقط‌خواندنی؛ اسناد از پنل تغییر نمی‌کنند).

## ۲) دو باگی که حین کار پیدا و رفع شد

1. **تستِ «رد شخص شرکت دیگر» در واقع مسیر را اجرا نمی‌کرد.**
   `_resolve_company()` برای کاربر غیرسوپریوزر فیلد `company` پست‌شده را کلاً
   نادیده می‌گیرد و فقط عضویت فعال را برمی‌گرداند؛ پس آن تست به‌جای اعتبارسنجی،
   مسیر سالم را می‌رفت. حالا سه تست جدا و درست هست:
   `test_create_cross_company_party_rejected` (حل‌نشدن شخص شرکت ب در محدودهٔ
   شرکت الف + `Cheque.objects.count() == 0`)،
   `test_create_company_param_ignored_for_member`،
   `test_create_superuser_switches_company`.

2. **کادرهای سررسید در UI خالی رندر می‌شدند (drift بین سرویس و قالب).**
   `maturity_report()` دیکشنری *مسطح* برمی‌گرداند ولی
   `cheque_maturity.html` ساختار تودرتوی `report.receive.overdue.*` و
   `cheque_list.html` کلیدهای `maturity.receive.overdue_amount` را می‌خواست.
   Django متغیر ناشناخته را بی‌صدا خالی می‌کند، پس خطایی دیده نمی‌شد.
   - سرویس: افزودن شمارش‌های `overdue_receive_count` / `overdue_pay_count` /
     `due_soon_*` + `select_related('party')` (تغییر additive).
   - ویو: افزودن `today` به کانتکست (قالب `{% jalali_short today %}` می‌زد).
   - قالب‌ها: انتقال به کلیدهای واقعی + جدول‌های واقعی «سررسید گذشته» و «پیش‌رو».
   - دو تست رندر با `assertContains` روی خود اعداد اضافه شد تا این drift
     دیگر پنهان نماند.

## ۳) تست‌ها
`ledger/tests_cheques.py` — **۲۹ تست**: گیت (ناشناس/بدون مجوز/فقط‌نمایش/سوپریوزر)،
فیلترها، ایزولاسیون شرکتی، صدور (فرم بد/خوب)، نشتی بین‌شرکتی، تسویه (حساب نقد
الزامی، تسویهٔ دوباره مسدود، حساب نقد شرکت دیگر 404، جهت پرداخت)، برگشت،
ابطال، 405 روی URLهای عملیات، سررسید (شمارش‌ها، رندر، تفکیک جهت، حذف چک
تسویه‌شده، نشتی شرکتی).

نتیجه:
```
ledger/tests_cheques.py  → 29/29 OK
کل سوئیت ledger          → 127/127 OK
کل سوئیت پروژه           → 504 tests, OK  (283s)
manage.py check          → بدون مشکل
makemigrations --check   → بدون تغییر معوق
```

## ۴) قدم بعدی (پیشنهادی)
۱. **گزارش گردش صندوق و بانک** در `finreports` — آخرین قلم باز M1
   (طرح معماری §۱۰ و §۵.۲: «گزارش‌های بانک/صندوق» برای خزانه‌دار).
۲. لینک دوطرفهٔ چک ↔ سند حسابداری در صفحهٔ سند (الگوی `_inventory_link_ctx`).
۳. ویجت «چک‌های سررسید نزدیک» در داشبورد.
