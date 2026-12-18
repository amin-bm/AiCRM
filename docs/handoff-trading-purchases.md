# ماژول خرید/فروش (`trading`) — طرح اجرایی و دستاوردهای فازی‌شده

تاریخ: ۱۴۰۴-۰۹-۲۷ (۲۰۲۶-۱۲-۱۸)

## ۱) وضعیت فعلی که در همین فاز راستی‌آزمایی شد (فایل‌محور)

| مورد | وضعیت |
|---|---|
| `trading/models.py` — `Quote/QuoteLine/Invoice/InvoiceLine/Payment/PurchaseInvoice/PurchaseLine` | موجود |
| `trading/services.py` — پیش‌فاکتور، صدور فاکتور فروش، دریافت، ابطال | پیاده + **تست‌شده** |
| `trading/tests.py` — ۲۲ تست (Quote/InvoiceIssue/ConvertQuote/Payment) | سبز |
| `PurchaseInvoice` / `PurchaseLine` | **مدل هست؛ سرویس/ویو/تست ندارد** |
| `trading/views.py` + `urls.py` + قالب‌ها | **ساخته نشده** (ماژول هنوز UI ندارد) |
| `inventory/services/documents.py` — `create_doc/approve_doc/cancel_doc/accessible_docs` | موجود |
| `inventory/services/posting.py` — `post_doc_voucher/reverse_doc_voucher` | موجود (پل سند انبار ↔ سند) |
| `ledger/services/payments.py` — `create_payment/create_receipt/create_disbursement` | موجود و قابل استفادهٔ مجدد |
| `ledger/services/vouchers.py` — `create_voucher/finalize_voucher/reverse_voucher/trial_balance` | موجود |
| کل مجموعه‌تست | **261 تست، OK** |

## ۲) مشکل طراحی که باید حل شود (مهم‌ترین یافتهٔ این فاز)

اگر «فاکتور خرید» هم سند حسابداری خودش را بسازد **و** «رسید انبار» هم با
`InventorySetting.auto_voucher=True` سند بسازد، موجودی کالا و پرداختنی
**دو بار** شناسایی می‌شود.

قاعدهٔ طراحی:
> برای هر خرید، **فقط یک سند نهایی** صادر می‌شود:
> بدهکار: موجودی کالا (+ مالیات بر ارزش افزودهٔ ورودی) / بستانکار: حساب پرداختنی (فروشنده).
> سند رسید انبار صرفاً تراکنش موجودی را ثبت می‌کند و به **همان سند** گره می‌خورد
> (`doc.voucher = purchase.voucher`)؛ یعنی سند انبار `auto_voucher` خودش را غیرفعال
> می‌کند تا دو سند ساخته نشود.

نکتهٔ ایمنی: چون `auto_voucher` تنظیم سراسری شرکت است، نباید موقتاً تغییر کند.
باید یک override صریح به `create_doc/_approve` اضافه شود
(مثلاً `create_doc(..., post_voucher=False)`) یا `post_doc_voucher` با پرچم
`doc.skip_auto_voucher` کوتاه شود. **این تنها تغییرِ لازم در ماژول `inventory` است.**

## ۳) امضاهای تأییدشده برای پیاده‌سازی فاز بعد

```python
inventory.services.documents.create_doc(
    company, user, *, kind, warehouse, date=None, lines,
    party=None, ref='', note='', status=WarehouseDoc.Status.DRAFT)
# lines: [{'product','qty','unit_cost','description'}]  → qty>0، کالای همان شرکت و is_tracked
inventory.services.documents.approve_doc(doc, user, *, date=None)
inventory.services.documents.cancel_doc(doc, user, *, date=None, note='')
inventory.services.documents.accessible_docs(user, company, kind=None)   # فیلتر WarehouseStaff
inventory.services.posting.post_doc_voucher(doc, user, *, date=None, ip=None)
inventory.services.posting.reverse_doc_voucher(doc, user, *, date=None, ip=None)

ledger.services.payments.create_payment(
    company, user, *, direction, amount, cash_account=None, party=None,
    counterpart_account=None, method='cash'|'bank', date=None, description='', voucher_type=None)
# direction=Payment.Direction.PAY + party=فروشنده ⇒ پرداخت به فروشنده (بدهکار AP)

ledger.services.vouchers.create_voucher(company, user, *, fiscal_year, date,
    voucher_type=Voucher.Type.GENERAL, description='', lines=[{'account','debit','credit','party'}])
ledger.services.vouchers.finalize_voucher(voucher, user, ip=None)
ledger.services.vouchers.reverse_voucher(voucher, user, *, date=None, description=None, ip=None)
```

`LedgerSetting` این حساب‌ها را دارد (همه قابل ارجاع‌اند):
`ar_account, ap_account, sales_account, purchase_account, cogs_account,
inventory_account, vat_output_account, vat_input_account, closing_account`

## ۴) کارهای فاز بعد، به ترتیب

1. `inventory`: پارامتر `post_voucher=True` به `create_doc/_approve` + ۲ تست
   (سند ساخته نشود؛ بعداً دستی گره بخورد).
2. `trading/services_purchases.py`:
   - `register_purchase(company, user, *, supplier, date, lines, warehouse=None, vat_rate=None, ref='', note='')`
     → `PurchaseInvoice(REGISTERED)` + سند FINAL + `WarehouseDoc(receipt, approved)` با `voucher` مشترک.
   - `pay_purchase(invoice, user, amount, account=None, method='bank', date=None)`
     → `create_payment(direction=PAY, party=supplier)` + به‌روزرسانی `paid`.
   - `cancel_purchase(invoice, user, *, date, note='')` → ابطال رسید انبار (برگشت موجودی) + سند برگشت.
3. `trading/tests_purchases.py` ≥ ۸ تست: تراز بودن سند، محاسبهٔ VAT، ردِ شرکت دیگر،
   ردِ سال مالی بسته، ردِ کالا غیرردیابی، جلوگیری از سند تکراری (auto_voucher)،
   پرداخت جزئی/کامل، ردِ پرداخت بیش از مانده، ابطال.
4. `trading/views.py` + `urls.py` + قالب‌ها (پنل خرید و پنل فروش) با دروازه‌های
   `require_GET` و `MemberAccess` و فیلتر `WarehouseStaff`.
5. پل دوطرفهٔ نمایشی: در فاکتور خرید، شمارهٔ سند انبار و در سند انبار، شمارهٔ فاکتور
   (از `ledger/views.py` که در فاز قبل ساخته شد، بلافاصله کار می‌کند).
