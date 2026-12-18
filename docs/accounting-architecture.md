# معماری سامانه حسابداری و انبارداری (روی بستر AiCRM)

> نسخه: ۱.۰ — تاریخ: ۱۴۰۵/۰۹/۲۷ — وضعیت: در انتظار تأیید
> این سند معماری کامل را پیش از هر کدنویسی توصیف می‌کند و مبنای توافق برای توسعه است.

---

## ۰. خلاصه اجرایی

یک سامانه حسابداری دوطرفه (Double Entry)، چندشرکتی و چندکاربره، **داخل همان پروژه Django موجود (AiCRM)** ساخته می‌شود تا از زیرساخت آماده (احراز هویت، شرکت‌ها، عضویت، سوئیچر شرکت، تم راست‌چین، تقویم شمسی) بدون تکرار استفاده کند. چهار اپلیکیشن جدید اضافه می‌شود:

| اپ |职责 | مسیر URL |
|---|---|---|
| `ledger` | هسته حسابداری، اسناد، سرفصل، دوره مالی، اشخاص، خزانه‌داری، چک، نقش‌ها، تاریخچه | `/accounting/` |
| `inventory` | کالا، واحد، انبار، تراکنش انبار، بهای تمام‌شده | `/inventory/` |
| `trading` | پیش‌فاکتور/فاکتور/برگشت فروش و خرید، درخواست خرید | `/trading/` |
| `finreports` | تمام گزارش‌های مالی + داشبورد مدیریتی + خروجی‌ها | `/reports/` |

وابستگی‌ها فقط یک‌طرفه است: `trading → {ledger, inventory}`، `inventory → ledger`، `finreports → همه (فقط خواندن)`. هیچ اپلیکیشنی به CRM (deals/contacts/…) وابسته نمی‌شود؛ فقط **لینک اختیاری** از `Party` به `contacts.Contact` و `companies.Company` وجود دارد (ادغام آینده، بدون وابستگی اجباری).

---

## ۱. معماری کلی نرم‌افزار

### ۱.۱ لایه‌ها (Layered Architecture)

```
┌─────────────────────────────────────────────────────┐
│  Views (نازک)  — دریافت ورودی، فراخوان Service، رندر  │
├─────────────────────────────────────────────────────┤
│  Services (منطق کسب‌وکار) — تراکنش اتمیک، اعتبارسنجی │
│  voucher / fiscal / treasury / stock / documents ... │
├─────────────────────────────────────────────────────┤
│  Models + Manager/QuerySet — ساختار داده، محدودیت‌ها  │
├─────────────────────────────────────────────────────┤
│  PostgreSQL — FK، Unique، CHECK، Index، Transaction   │
└─────────────────────────────────────────────────────┘
```

- **هیچ منطق مالی در View نوشته نمی‌شود.** View فقط: استخراج `company` از `request.active_company`، فراخوانی یک تابع Service، نمایش خطا/موفقیت.
- همه عملیات‌های مالی در Service با `@transaction.atomic` اجرا می‌شوند.
- هر Service اولین آرگومان اجباری‌اش `company` است؛ **هرگز** شناسه شرکت از فرم/URL پذیرفته نمی‌شود (جلوگیری از.horizontal privilege escalation).

### ۱.۲ زیرساخت مشترکِ بازاستفاده‌شده از AiCRM

| قابلیت | منبع موجود | استفاده در سامانه حسابداری |
|---|---|---|
| کاربر/شرکت/عضویت | `accounts.CompanyMember` (role, status) | مبنای عضویت و نقش حسابداری |
| شرکت فعال | `accounts.middleware.ActiveCompanyMiddleware` → `request.active_company` | تک‌منبع هویت Tenancy در همه Viewها |
| دیده‌بان سوپرکاربر | `accounts/scoping.py` (bypass سوپرکاربر) | سوپرکاربر همه شرکت‌ها را می‌بیند؛ کاربران عادی فقط شرکت فعال |
| فیلد تاریخ شمسی | `core.jalali.JalaliDateField / JalaliDateInput` | همه فیلدهای تاریخ |
| تم و آیکون | `static/css/panel.css` + `{% svg_icon %}` | رابط کاربری یکسان با CRM/پنل |
| سوئیچر شرکت | context processor موجود + `switch_company` | سوییچ شرکت داخل منوی حسابداری |

### ۱.۳ اصول حاکم

1. **صحت محاسبه > سرعت توسعه** (حسب درخواست صریح کاربر).
2. هر رکورد عملیاتی ستون `company` دارد؛ همه Queryها سمت سرور با آن فیلتر می‌شوند.
3. اطلاعات مالی **حذف نمی‌شود**؛ فقط «بطلانی/اصلاحی» (FK از رکوردهای مالی به Account/Party/Product از نوع `PROTECT`).
4. هر تغییر مهم = یک ردیف `AuditLog`.
5. سادگی: بدون Django-Channels، بدون DRF (مگر نیاز آینده)، بدون microservice. فقط Django + PostgreSQL.

---

## ۲. ساختار اپلیکیشن‌های Django

```
AiCRM/
├── ledger/                      # هسته حسابداری و خزانه
│   ├── models.py                # FiscalYear, Account, Party, Voucher, VoucherLine,
│   │                            # CashBox, BankAccount, Receipt, Payment, BankTransfer,
│   │                            # Cheque, CostCenter, AccountRole, MemberAccess,
│   │                            # LedgerSetting, AuditLog
│   ├── services/
│   │   ├── vouchers.py          # create/update/finalize/reverse + شماره‌گذاری
│   │   ├── fiscal.py            # افتتاح/اختتام/بستن/بازکردن دوره + انتقال مانده
│   │   ├── treasury.py          # دریافت/پرداخت/انتقال/چک → اسناد خودکار
│   │   ├── chart.py             # درخت حساب‌ها + کدینگ پیش‌فرض (seed)
│   │   ├── parties.py           # مانده اشخاص
│   │   ├── access.py            # بررسی مجوزها (user_can / نقش‌ها)
│   │   └── audit.py             # ثبت AuditLog
│   ├── decorators.py            # @require_perm('voucher.create')
│   ├── mixins.py                # CompanyScopedViewMixin (فیلتر خودکار queryset)
│   ├── forms.py / views/        # viewها نازک
│   ├── management/commands/     # seed_default_chart, create_fiscal_year,
│   │                            # rebuild_stock_balances, backup_db
│   ├── data/default_chart.json  # الگوی کدینگ استاندارد ایران
│   └── tests/                   # تست هسته (مهم‌ترین بخش)
├── inventory/
│   ├── models.py                # Unit, Product, Warehouse, StockMovement,
│   │                            # StockBalance, FifoLayer, InventorySetting
│   ├── services/stock.py        # apply_movement (میانگین موزون/FIFO اتمیک)
│   └── tests/
├── trading/
│   ├── models.py                # TradingDocument(abstract) → ۷ سند تجاری + DocumentLine
│   ├── services/documents.py    # نهایی‌سازی → سند حسابداری + تراکنش انبار
│   └── tests/
├── finreports/
│   ├── services/                # توابع محاسبه گزارش‌ها (SQL تجمیعی)
│   ├── exports.py               # Excel (openpyxl) + چاپ HTML
│   ├── views/                   # روزنامه، کل، معین، تفصیلی، تراز، P&L، ...
│   └── templates/               # تمپلیت‌های گزارش + داشبورد
└── docs/accounting-architecture.md   (همین سند)
```

**قانون مهاجرت (Migration):** هر اپ مهاجرت‌های خود را مستقل دارد؛ `MemberAccess` به `accounts.CompanyMember` و لینک‌های CRM به مدل‌های موجود `FK` می‌سازد (بدون تغییر در مدل‌های CRM، فقط signal در `ledger/apps.py`).

---

## ۳. طراحی مدل‌های دیتابیس

همه مدل‌ها `company = FK(Company, on_delete=PROTECT, db_index=True)` دارند (جز مدل‌های سراسری). Decimal برای پول: `DecimalMaxDigitsVerifier(18, 2)`؛ تعداد: `(18, 3)`.

### ۳.۱ هسته حسابداری (`ledger`)

| مدل | فیلدهای کلیدی | روابط/نکات |
|---|---|---|
| **FiscalYear** دوره مالی | `name`، `start_date`، `end_date`، `is_active`، `is_closed`، `closed_at/by`، `notes` | Unique جزئی: فقط **یک** سال فعال per شرکت. متد `contains(date)`، `is_open` |
| **Account** حساب | `code`، `name`، `type` (دارایی/بدهی/سرمایه/درآمد/هزینه)، `nature` (بدهکار/بستانکار پیش‌فرض)، `level` (۱..۴)، `is_postable`، `party_linkable`، `is_active` | `parent` self-FK (درخت). Unique `(company, code)`. حساب فقط اگر برگ باشد `is_postable=True` (خودکار در Service) |
| **Party** شخص | `name`، `national_id`، `economic_code`، `phone`، `address`، `bank_name/account_no/sheba`، `default_account` FK، `is_active` | `roles` M2M → PartyRole (مشتری/تأمین‌کننده/کارمند/شریک/سایر — یک شخص چند نقش). `crm_contact` و `crm_company` اختیاری (SET_NULL) برای ادغام با CRM. مانده = محاسبه از خطوط سند قطعی |
| **CostCenter** مرکز هزینه | `code`، `name`، `parent` self-FK | اتصال به خطوط سند |
| **Voucher** سند | `fiscal_year` FK، `number` (تا قطعی‌شدن NULL)، `date`، `voucher_type` (عمومی/افتتاحیه/اختتامیه/اصلاحی/فروش/خرید/دریافت/پرداخت/سایر)، `status` (draft/final)، `total_debit/total_credit`، `description` | Unique جزئی `(company, fiscal_year, number) where number NOT NULL`. `reverses`/`reversed_by` self-FK. `source` GenericFK اختیاری (به فاکتور/رسید). ترتیب: `-(date, number)` |
| **VoucherLine** ردیف سند | `account` FK، `party` FK null، `cost_center` FK null، `debit`، `credit`، `description` | **Denormalize**: `company`، `fiscal_year`، `date` روی ردیف (برای گزارش‌های تجمیعی سریع + فیلتر Tenancy بدون Join). CHECK: دقیقاً یک طرف > ۰ و طرف دیگر = ۰. Index: `(company, account)`، `(company, party)`، `(company, fiscal_year, date)` |
| **CashBox** صندوق | `name`، `account` FK (حساب نقد و نقدینگی)، `opening_balance`، `opening_date` | مانده = افتتاحیه + Σ قطعی‌ها (محاسبه‌شده، بدون فیلد کش‌شده) |
| **BankAccount** حساب بانکی | `name`، `bank_name`، `account_no`، `sheba`، `account` FK، `opening_balance`، `opening_date` | مثل صندوق |
| **Receipt** دریافت وجه | `date`، `amount`، `method` (نقدی/بانکی/چک)، `cash_box`/`bank_account`/`cheque` FK، `party`، `account` (طرف مقابل)، `invoice` GFK null، `status`، `voucher` FK null | قطعی‌شدن → سند: بدهکارِ بانک/صندوق/چک‌درجریان، بستانکارِ طرف مقابل |
| **Payment** پرداخت وجه | آینه Receipt | بدهکار طرف مقابل/هزینه، بستانکار بانک/صندوق |
| **BankTransfer** انتقال بانکی | `from_bank`، `to_bank`، `amount`، `date`، `voucher` FK | سند: بدهکار بانک مقصد، بستانکار بانک مبدأ |
| **Cheque** چک | `direction` (دریافتی/پرداختی)، `party`، `bank_name`، `cheque_no`، `amount`، `issue_date`، `due_date`، `status` (pending/collected/bounced/paid)، `account` FK (چک در جریان)، `receipt/payment` FK null، `voucher` FK | چرخه حیات در `treasury.py`: صدور → وصول/برگشت (یا پاس برای پرداختی)؛ هر مرحله سند دارد. گزارش سررسیدها |
| **AccountRole** نقش | `name`، `is_system`، `permissions` JSONField (لیست کدها)، `created_by` | Unique `(company, name)`. ۸ نقش سیستمی Seed می‌شود + نقش سفارشی |
| **MemberAccess** دسترسی عضو | `member` OneToOne → `accounts.CompanyMember`، `role` FK، `assigned_by/at` | تنها پل به accounts (بدون تغییر در آن اپ). عضو بدون MemberAccess = **بدون دسترسی** (به‌جز مدیر شرکت که خودکار نقش «مدیر شرکت» می‌گیرد — signal) |
| **LedgerSetting** تنظیمات | `currency_unit` (پیش‌فرض تومان)، `currency_symbol`، `vat_output_account`، `vat_input_account`، `ar_account` (حساب‌های دریافتنی)، `ap_account` (پرداختنی)، `inventory_account`، `cogs_account`، `sales_account`، `purchase_account` | OneToOne با Company. حساب‌های پیش‌فرض اسناد خودکار |
| **AuditLog** تاریخچه | `company` FK null (رویدادهای سراسری مثل ورود/خروج)، `user` FK null، `action` (create/update/delete/approve/reverse/status_change/login/logout/role_change/export/period_close/period_reopen)، `model_name`، `object_id`، `object_repr`، `old_data`/`new_data` JSON، `ip`، `created_at` | **فقط افزودنی**: هیچ مسیری در کد Update/Delete ندارد. ایندکس `(company, created_at)` |

### ۳.۲ انبار (`inventory`)

| مدل | فیلدهای کلیدی | روابط/نکات |
|---|---|---|
| **Unit** واحد | `name` (عدد/کیلوگرم/…)، `code` | Unique `(company, code)` |
| **Product** کالا/خدمت | `sku`، `name`، `unit` FK، `product_type` (goods/service)، `track_stock`، `sale_price`، `purchase_price`، `tax_percent`، `barcode`، `is_active` | Unique `(company, sku)`. حساب‌های انبار/بهای‌تمام‌شده/فروش/خرید اختیاری per کالا (وگرنه پیش‌فرض شرکت از InventorySetting) |
| **Warehouse** انبار | `name`، `address`، `is_main`، `account` FK null، `is_active` | Unique جزئی: حداکثر یک انبار اصلی per شرکت |
| **StockMovement** تراکنش انبار | `date`، `warehouse` FK، `product` FK، `movement_type` (opening/purchase_in/sales_out/purchase_return_in/sales_return_out/transfer_in/transfer_out/adjust_in/adjust_out)، `qty`، `unit_cost`، `value`، `qty_before/qty_after` (اسنپ‌شات)، `source` GFK null، `transfer_group` FK null (جفت انتقال)، `voucher` FK null، `created_by` | **غیرقابل ویرایش/حذف** (حقیقت انبار)؛ اصلاح فقط با adjust. ایندکس `(company, product, warehouse, date)` |
| **StockBalance** موجودی لحظه‌ای | `qty`، `avg_cost`، `value`، `updated_at` | Unique `(company, warehouse, product)`. با `SELECT … FOR UPDATE` در Service به‌روز می‌شود (جلوگیری ازRace condition) |
| **FifoLayer** لایه FIFO | `unit_cost`، `qty_original`، `qty_remaining`، `received_date`، `source` movement FK | فقط وقتی روش شرکت FIFO است پر می‌شود |
| **InventorySetting** | `costing_method` (weighted_average/fifo)، `allow_negative_stock` (پیش‌فرض False)، `default_warehouse` FK، حساب‌های پیش‌فرض | OneToOne با Company |

### ۳.۳ فروش و خرید (`trading`)

مدل انتزاعی `TradingDocument` (abstract) با فیلدهای مشترک:
`company`، `fiscal_year`، `date`، `party` FK (Party)، `status` (draft/final/cancelled)، `number` (Unique `(company, fiscal_year, kind)` — شماره per نوع سند)، `document_discount` (مبلغ)، `tax_percent`، `subtotal`، `discount_amount`، `tax_amount`، `grand_total`، `paid_amount`، `voucher` FK null، `created_by/at`، `finalized_by/at`، `notes`.

| سند تجاری | تفاوت‌ها |
|---|---|
| `Quotation` پیش‌فاکتور فروش | بدون سند مالی/انبار؛ `converted_to` FK → فاکتور |
| `SalesInvoice` فاکتور فروش | `warehouse` FK (الزامی هنگام قطعی)؛ قطعی → سند + خروج انبار + بهای تمام‌شده |
| `SalesReturn` برگشت از فروش | آینه فاکتور؛ ورود انبار + برگشت بهای تمام‌شده |
| `PurchaseRequest` درخواست خرید | سبک: party + اقلام + وضعیت (requested/approved/ordered)؛ `converted_to` |
| `PurchaseQuotation` پیش‌فاکتور خرید | مثل Quotation |
| `PurchaseInvoice` فاکتور خرید | قطعی → سند + ورود انبار (بهای‌گذاری) |
| `PurchaseReturn` برگشت از خرید | آینه فاکتور خرید |
| `PurchaseIncidentalCost` هزینه جانبی خرید | `invoice` FK، `amount`، `description`، `account` FK → در قطعی، سند جدا می‌خورد |
| `DocumentLine` ردیف | `document` GenericFK، `product` FK (PROTECT)، `qty`، `unit_price`، `line_discount`، `line_total` (محاسبه‌شده)، `warehouse` FK null، `description` |

**مانده بدهی/طلب:** `grand_total - paid_amount` (با فیلتر اسناد قطعی). پرداخت‌ها از ماژول خزانه با لینک GFK به فاکتور، `paid_amount` را افزایش می‌دهند (اتمیک).

### ۳.۴ ER کلی

```
Company ─┬─ FiscalYear ─── Voucher ─── VoucherLine ─── Account (درخت)
         │                                │    │            └── Party ── PartyRole
         │                                │    └── CostCenter
         ├─ CashBox / BankAccount / Cheque ─┘ (از طریق Receipt/Payment/Transfer)
         ├─ AccountRole ── MemberAccess ── accounts.CompanyMember ── User
         ├─ Unit ── Product ── StockMovement/StockBalance/FifoLayer ── Warehouse
         ├─ TradingDocument ── DocumentLine ── Product
         └─ AuditLog (همه رویدادها)
```

---

## ۴. طراحی سیستم حسابداری دوطرفه

### ۴.۱ قوانین اعتبارسنجی سند (در `services/vouchers.py` + CHECK در DB)

1. حداقل ۲ ردیف؛ در هر ردیف **دقیقاً یک طرف** بدهکار/بستانکار مثبت (CHECK در سطح DB).
2. `Σ بدهکار = Σ بستانکار` با مقایسه Decimal دقیق (نه float). سند نامتوازن هرگز `final` نمی‌شود.
3. حساب‌ها: هم‌شرکت، فعال، **برگ (postable)**، و از نوع سازگار با ماهیت سند (هشدار در صورت مغایرت).
4. `date` باید داخل `fiscal_year`ِ **باز** باشد (دوره بسته = ممنوع، مگر با مجوز `period.reopen`).
5. ردیف‌های دارای `party`، شخصِ هم‌شرکت باید باشند.

### ۴.۲ چرخه حیات سند

```
draft (موقت) ──finalize──► final (قطعی) ──reverse──► سند اصلاحی/برگشتی (final) + قفل دو طرفه
   │                          │
   └── edit/delete مجاز       └── edit/delete ممنوع (فقط از طریق Reverse)
```

- **شماره‌گذاری:** شماره هنگام `finalize` و داخل تراکنش با `SELECT … FOR UPDATE` روی `FiscalYear` اختصاص می‌یابد ( ترتیب + یکتایی بدون حفره همزمانی). قالب: `۱۴۰۵-۰۰۰۱۲۳` (نمایش شمسی، ذخیره صحیح).
- **سند برگشتی (Reverse):** یک سند final جدید با مبالغ آینه‌ای (جای بدهکار/بستانکار عوض) که `reverses` به سند اصلی و `reversed_by` بالعکس اشاره می‌کند. اثر خالص صفر است و تاریخچه دست‌نخورده می‌ماند.
- **بستن دوره:** `services/fiscal.py` → سند اختتامیه (بستن درآمد/هزینه به حساب «sylal/اکثریت» طبق کدینگ) → قفل اسناد → `is_closed=True` → افتتاحیه سال بعد با انتقال مانده‌ها (سند افتتاحیه در سال جدید از `AccountBalance`/تجمیع خطوط ساخته می‌شود).
- اتمیک‌بودن: هر finalize/reverse/period-close در `transaction.atomic` + `AuditLog`.

### ۴.۳ مانده‌ها و گزارش‌های تجمیعی

- v1: محاسبه **در جای کار** با Aggregate روی `VoucherLine` (که company/date/fiscal_year denormalized دارد → ایندکس‌ها سریع‌اند). برای داده حجیم، جدول کش `AccountBalance` در فاز M4 با دستور `rebuild_balances` اضافه می‌شود (طراحی آن آماده است ولی پیاده‌سازی زودهنگام انجام نمی‌شود — سادگی).

---

## ۵. طراحی سیستم کاربران و مجوزها

### ۵.۱ کاتالوگ مجوزها (در `ledger/permissions.py`)

کد مجوز = `ماژول.عمل`. ماژول‌ها: `chart, voucher, period, party, treasury, cheque, inventory, product, warehouse, sales, purchase, expense, report, dashboard, audit, role, setting`.
عملیات‌ها: `view, create, edit, delete, approve, export` + موارد ویژه: `period.close, period.reopen, report.financial, audit.view, role.manage, setting.manage`.

### ۵.۲ نقش‌های سیستمی (Seed per company)

| نقش | دسترسی خلاصه |
|---|---|
| مدیر شرکت | `*` (wildcard) |
| مدیر مالی | همه ماژول‌های مالی + approve + export، بدون `role.manage/setting.manage` |
| حسابدار ارشد | مثل مدیر مالی منهای `period.reopen` |
| حسابدار | view/create/edit اسناد و اشخاص و خزانه؛ بدون approve/delete؛ گزارش‌ها |
| مسئول فروش | `sales.*` + `product.view` + `party.*` + `inventory.view` + dashboard |
| مسئول خرید | `purchase.*` + `product.view` + `party.*` + `inventory.view` + dashboard |
| خزانه‌دار | `treasury.*` + `cheque.*` + `party.view` + `voucher.view` + گزارش‌های بانک/صندوق + export |
| کاربر مشاهده‌گر | همه `*.view` + dashboard |

### ۵.۳ اعمال دسترسی (Server-Side Only)

1. `services/access.py: user_can(user, company, perm) -> bool` — سوپرکاربر: بله؛ نقش `*`: بله؛ وگرنه بررسی کد در JSON نقش.
2. دکوراتور `@require_perm('voucher.create')` روی همه Viewهای بنویس/ویرایش/حذف/تأیید.
3. منوی سایدبار و دکمه‌ها از روی مجوزها فیلتر می‌شوند (فقط UX؛ امنیت واقعی در سرور است).
4. **Fallback امن:** عضو جدید بدون `MemberAccess` هیچ دسترسی حسابداری ندارد؛ `CompanyMember` با نقش MANAGER به‌صورت خودکار (signal) نقش «مدیر شرکت» می‌گیرد.
5. هر عملیات با هویت `request.user` ثبت می‌شود (AuditLog) — «حسابداران شرکت به اطلاعات مشترک دسترسی دارند اما همه‌چیز با هویت انجام‌دهنده».

---

## ۶. گردش عملیات مالی (Financial Flows)

همه اسناد خودکار در `ledger/services/` ساخته و به رکورد منبع لینک می‌شوند (`voucher` FK + GenericFK منبع):

| عملیات | بدهکار | بستانکار | اثر انبار |
|---|---|---|---|
| قطعی فاکتور فروش | مشتری (AR پیش‌فرض یا حساب انتخابی) | فروش + مالیات خروجی | خروج کالا + سند بهای تمام‌شده: بدهکار COGS / بستانکار موجودی |
| قطعی فاکتور خرید | موجودی + مالیات ورودی | تأمین‌کننده (AP) | ورود کالا با بهای‌گذاری |
| برگشت از فروش | برگشت از فروش | مشتری | ورود کالا + برگشت بهای تمام‌شده |
| برگشت از خرید | تأمین‌کننده | برگشت از خرید | خروج کالا |
| دریافت وجه | صندوق/بانک/چک‌درجریان | مشتری (یا حساب انتخابی) | — |
| پرداخت وجه | تأمین‌کننده/هزینه | صندوق/بانک | — |
| انتقال بانکی | بانک مقصد | بانک مبدأ | — |
| صدور چک دریافتی | چک در جریان | مشتری/فروش | — |
| وصول چک | بانک | چک در جریان | — |
| برگشت چک | مشتری (معکوس) | چک در جریان | — |
| هزینه جاری | سرفصل هزینه (+ مرکز هزینه) | صندوق/بانک/تأمین‌کننده | — |

### ۶.۱ بهای تمام‌شده موجودی

- **میانگین موزون (پیش‌فرض):** `new_avg = (qty_before×avg + in_qty×in_cost) / (qty_before + in_qty)` — ذخیره در `StockBalance` با قفل سطری.
- **FIFO:** `FifoLayer`ها به ترتیب تاریخ؛ خروج = مصرف لایه‌ها؛ لایه صفرشده آرشیو می‌شود.
- `allow_negative_stock=False` (پیش‌فرض): خروج بدون موجودی → خطای کنترلی (جلوگیری از موجودی منفی ناسازگار).
- هر تراکنش انبار `qty_before/qty_after` را اسنپ‌شات می‌کند → قابل حسابرسی و بازتولید.

### ۶.۲ کنترل همزمانی

- شماره‌گذاری سند: `FOR UPDATE` روی FiscalYear.
- موجودی: `FOR UPDATE` روی StockBalance.
- `paid_amount` فاکتور: `F()` update اتمیک.
- Unique/Partial-Unique در DB به‌عنوان لایه دوم دفاع.

---

## ۷. امنیت

- احراز هویت موجود Django (LoginRequired) + `ActiveCompanyMiddleware`.
- **Tenancy:** فیلتر اجباری `company` در Mixin/Service + تست خودکار «عدم نشت بین شرکت‌ها» برای هر ماژول.
- CSRF Everywhere (فرم‌های Django)، XSS (خروجی خودکار template)، SQLi (ORM؛ گزارش‌ها با Aggregate نه Raw).
- AuditLog افزودنی (بدون مسیر حذف/ویرایش) + رویدادهای ورود/خروج از signalهای auth.
- محدودسازی عملیات حساس: reopen دوره، حذف، تغییر نقش، export — با مجوز ویژه + Audit.
- پشتیبان‌گیری: دستور `backup_db` (pg_dump با تاریخ) + مستندات بازیابی؛ بازیابی در سطح DB.
- نشست‌ها: Django sessions موجود + امکان لغو نشست مدیریت‌شده در فاز M5.

---

## ۸. رابط کاربری

- بازاستفاده از `static/css/panel.css` (همان توکن‌های رنگ/سایدبار/کارت CRM) + یک `static/css/ledger.css` کوچک برای اجزای اختصاصی (ویرایشگر ردیف سند، چیپ وضعیت).
- منوی کناری حسابداری: داشبورد | اسناد | سرفصل‌ها | دوره مالی | اشخاص | صندوق و بانک | چک‌ها | کالاها | انبارها | فروش | خرید | هزینه/درآمد | گزارش‌ها | دسترسی‌ها | تاریخچه.
- **ویرایشگر سند:** جدول ردیف‌های پویا (افزودن/حذف ردیف با JS)، جمع زنده بدهکار/بستانکار، هشدار نامتوازنی، دکمه‌های «ذخیره موقت / قطعی‌سازی».
- تاریخ شمسی با `JalaliDateInput` موجود + `jalali-date.js`؛ اعداد با جداکننده هزارگان و واحد پول از تنظیمات شرکت (فیلتر تمپلیت `fa_money` — در صورت نبود اضافه می‌شود).
- وضعیت اسناد با رنگ: موقت=خاکستری، قطعی=سبز، برگشتی=قرمز، چک در جریان=نارنجی، وصول=سبز، برگشتی=قرمز.
- جداول با جستجو/فیلتر/صفحه‌بندی سمت سرور (الگوی موجود panel.js) + جستجوی سریع سراسری (حساب/شخص/سند).
- چاپ: CSS پرینت بهینه (`@media print`) برای همه گزارش‌ها.

---

## ۹. برنامه تست (هر ماژول + تست‌ها)

| ماژول | تست‌های کلیدی |
|---|---|
| M0 هسته | توازن سند؛ رد نامتوازن؛ برگ‌نبودن حساب؛ قفل سند قطعی؛ Reverse (اثر خالص صفر + لینک دوطرفه)؛ یکتایی/ترتیب شماره under همزمانی؛ باز/بسته بودن دوره؛ **عدم نشت بین دو شرکت** (queryset + view)؛ Matrix مجوزها؛ ثبت AuditLog؛ افتتاح/اختتام دوره |
| M1 خزانه | صحت سند دریافت/پرداخت/انتقال؛ چرخه چک (pending→collected/bounced/paid) و مانده‌ها؛ مانده شخص = Σ خطوط قطعی؛ گزارش گردش بانک |
| M2 انبار | ریاضی میانگین موزون (خریدهای پله‌ای)؛ ترتیب مصرف FIFO؛ ممنوعیت خروج منفی؛ جفت‌شدن transfer؛ موجودی اولیه + سند آن؛ همزمانی دو تراکنش |
| M3 فروش/خرید | جمع فاکتور (تخفیف/مالیات)؛ لینک سند+انبار در قطعی؛ `paid_amount` با پرداخت جزئی؛ برگشت‌ها؛ تبدیل پیش‌فاکتور→فاکتور |
| M4 گزارش‌ها | تراز آزمایشی جمعاً صفر؛ معادله ترازنامه (دارایی=بدهی+سرمایه+سود سال)؛ P&L = درآمد−هزینه؛ روزنامه = Σ اسناد؛ Excel ( smoke ) |

---

## ۱۰. فازهای توسعه (پس از تأیید معماری)

| فاز | محتوا | خروجی |
|---|---|---|
| **M0** | مدل‌های `ledger` (هسته)، مجوزها، نقش‌ها، AuditLog، Seed کدینگ، FiscalYear، Voucher + ویرایشگر سند UI | هسته قابل استفاده + تست‌های کامل |
| **M1** | اشخاص، صندوق/بانک، دریافت/پرداخت، انتقال، چک + UI | خزانه‌داری کامل |
| **M2** | `inventory`: کالا/انبار/تراکنش/بهای‌گذاری (میانگین+FIFO) + UI | انبار مستقل |
| **M3** | `trading`: هر ۷ سند تجاری + گردش به سند/انبار + UI | چرخه فروش/خرید |
| **M4** | `finreports`: ۱۴ گزارش + داشبورد (Chart.js) + Excel/چاپ | گزارش‌دهی کامل |
| **M5** | ادغام نهایی: منوی پنل، لینک CRM، `backup_db`، بازبینی امنیت/پرفورمنس، مستندات کاربر | نسخه ۱.۰ |

هر فاز: کد + تست + `docs/module-XX.md` (مستندات ماژول) به‌صورت جدا تحویل می‌شود.

---

## ۱۱. وابستگی‌ها

- موجود: `Django==6.1.4`، `jdatetime==6.1.1`، `psycopg[binary]`
- **اضافه‌شونده:** `openpyxl` (خروجی Excel). PDF فعلاً از مسیر چاپ مرورگر؛ در صورت نیاز `weasyprint` در فاز M4.
- فرانت: بدون build step — HTML/CSS/JS خالص + Chart.js (CDN) برای نمودار داشبورد.

---

## ۱۲. تصمیمات باز (نیازمند تأیید شما)

1. **یکپارچگی:** ساخت در همان پروژه AiCRM (پیشنهاد ما) به‌جای پروژه جدا؟
2. **واحد پول پیش‌فرض:** تومان (قابل تغییر per شرکت در تنظیمات)؟
3. **کدینگ پیش‌فرض:** Seed الگوی استاندارد ایرانی (۱ نقد/۲ موجودی/۳ طلب‌ها/…/درآمد/هزینه) هنگام اولین ورود شرکت؟
4. **openpyxl** برای Excel تأیید است؟
5. **دسترسی پیش‌فرض کارمندان CRM:** تا تعیین نقش، بدون دسترسی حسابداری (امن‌تری)؟
6. **مسیرها:** `/accounting/`، `/inventory/`، `/trading/`، `/reports/` و آیتم «حسابداری و انبار» در منوی کناری — مناسب است؟
