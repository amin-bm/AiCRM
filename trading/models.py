# -*- coding: utf-8 -*-
"""اسناد تجاری (فاز M3) — نسخهٔ اول: پیش‌فاکتور و فاکتور فروش.

اصول:
- جمع‌ها فقط سمت سرکارور از قلم‌ها محاسبه و ذخیره می‌شوند (منبع واحد حقیقت: قلم‌ها).
- سند حسابداری فقط از طریق لایهٔ Service و در تراکنش اتمیک ساخته می‌شود.
- عایق‌بودن شرکتی: هر کوئری/سرویسی با ``company`` فیلتر می‌شود.
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from ledger.models import FiscalYear, Party, Voucher

ZERO = Decimal('0.00')
MONEY = {'max_digits': 20, 'decimal_places': 2}


class Document(models.Model):
    """پایهٔ مشترک پیش‌فاکتور/فاکتور: سربرگ + جمع‌ها (ضد تکرار کد)."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'پیش‌نویس'
        CONVERTED = 'converted', 'تبدیل‌شده'
        CANCELLED = 'cancelled', 'لغوشده'

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT,
        related_name='%(class)s_documents', verbose_name='شرکت')
    date = models.DateField('تاریخ')
    customer = models.ForeignKey(
        Party, on_delete=models.PROTECT, related_name='%(class)s_documents',
        verbose_name='مشتری')
    subtotal = models.DecimalField('جمع ناخالص', default=ZERO, **MONEY)
    discount_total = models.DecimalField('جمع تخفیف', default=ZERO, **MONEY)
    total = models.DecimalField('مبلغ قابل پرداخت', default=ZERO, **MONEY)
    description = models.TextField('توضیحات', blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='%(class)s_created', verbose_name='ایجادکننده')
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین ویرایش', auto_now=True)

    class Meta:
        abstract = True
        ordering = ['-date', '-id']

    def compute_totals(self, lines):
        """[(qty, price, line_discount), ...] → (subtotal, discount, total)"""
        subtotal = sum((q * p for q, p, _ in lines), ZERO)
        discount = sum((d for _, _, d in lines), ZERO)
        return subtotal, discount, subtotal - discount

    def __str__(self):
        return f'{self.get_status_display()} — {self.customer.name}'


class QuoteLine(models.Model):
    quote = models.ForeignKey('Quote', on_delete=models.CASCADE, related_name='lines')
    description = models.CharField('شرح کالا/خدمت', max_length=200)
    qty = models.DecimalField('مقدار', max_digits=14, decimal_places=3,
                              validators=[MinValueValidator(Decimal('0.001'))])
    unit_price = models.DecimalField('قیمت واحد', **MONEY,
                                     validators=[MinValueValidator(ZERO)])
    discount = models.DecimalField('تخفیف ردیف', default=ZERO, **MONEY,
                                   validators=[MinValueValidator(ZERO)])

    def __str__(self):
        return self.description

    @property
    def line_total(self):
        return self.qty * self.unit_price - self.discount


class Quote(Document):
    """پیش‌فاکتور — فاقد اثر حسابداری؛ با تبدیل، فاکتور فروش صادر می‌شود."""

    number = models.PositiveIntegerField('شماره', unique=True)
    status = models.CharField('وضعیت', max_length=10, choices=Document.Status.choices,
                              default=Document.Status.DRAFT, db_index=True)
    expiry_date = models.DateField('اعتبار تا', null=True, blank=True)

    class Meta(Document.Meta):
        verbose_name = 'پیش‌فاکتور'
        verbose_name_plural = 'پیش‌فاکتورها'

    @property
    def vat_total(self):
        return ZERO

    def copy_lines_to(self, invoice):
        for line in self.lines.all():
            invoice.lines.create(
                description=line.description, qty=line.qty,
                unit_price=line.unit_price, discount=line.discount)


class InvoiceLine(models.Model):
    invoice = models.ForeignKey('Invoice', on_delete=models.CASCADE, related_name='lines')
    description = models.CharField('شرح کالا/خدمت', max_length=200)
    qty = models.DecimalField('مقدار', max_digits=14, decimal_places=3,
                              validators=[MinValueValidator(Decimal('0.001'))])
    unit_price = models.DecimalField('قیمت واحد', **MONEY,
                                     validators=[MinValueValidator(ZERO)])
    discount = models.DecimalField('تخفیف ردیف', default=ZERO, **MONEY,
                                   validators=[MinValueValidator(ZERO)])
    # فروشِ انباردار: هر قلم به یک کالا گره می‌خورد تا حوالهٔ خروج و بهای تمام‌شده ساخته شود.
    product = models.ForeignKey(
        'inventory.Product', on_delete=models.PROTECT, null=True, blank=True,
        related_name='invoice_lines', verbose_name='کالا')
    unit_cost = models.DecimalField('بهای واحد (تمام‌شده)', default=ZERO, **MONEY)

    def __str__(self):
        return self.description

    @property
    def line_total(self):
        return self.qty * self.unit_price - self.discount


class Invoice(Document):
    """فاکتور فروش — با قطعی‌شدن، سند حسابداری نهایی می‌سازد."""

    # NOTE: Django اجازهٔ subclass از ``TextChoices`` نمی‌دهد؛ پس enum مستقل:
    class Status(models.TextChoices):
        DRAFT = 'draft', 'پیش‌نویس'
        ISSUED = 'issued', 'صادرشده'
        PARTIAL = 'partial', 'وصول جزئی'
        PAID = 'paid', 'وصول‌شده'
        CANCELLED = 'cancelled', 'لغوشده'

    number = models.PositiveIntegerField('شماره', null=True, blank=True, unique=True)
    fiscal_year = models.ForeignKey(
        FiscalYear, on_delete=models.PROTECT, related_name='sales_invoices',
        verbose_name='سال مالی')
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices,
                              default=Status.DRAFT, db_index=True)
    vat_rate = models.DecimalField('نرخ مالیات', max_digits=5, decimal_places=2,
                                   default=ZERO)
    vat_total = models.DecimalField('مالیات و عوارض', default=ZERO, **MONEY)
    paid_amount = models.DecimalField('وصول‌شده', default=ZERO, **MONEY)
    ar_account = models.ForeignKey(
        'ledger.Account', on_delete=models.PROTECT, null=True, blank=True,
        related_name='sales_invoices', verbose_name='حساب دریافتنی')
    quote = models.OneToOneField(
        'Quote', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='invoice', verbose_name='پیش‌فاکتور مبدأ')
    voucher = models.OneToOneField(
        Voucher, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sales_invoice', verbose_name='سند حسابداری')
    warehouse = models.ForeignKey(
        'inventory.Warehouse', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sales_invoices', verbose_name='انبار خروج کالا')
    delivery = models.ForeignKey(
        'inventory.WarehouseDoc', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sales_invoices', verbose_name='حوالهٔ خروج کالا')
    cogs_account = models.ForeignKey(
        'ledger.Account', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name='حساب بهای تمام‌شدهٔ کالای فروش‌رفته')
    cost_total = models.DecimalField('بهای تمام‌شدهٔ کل', default=ZERO, **MONEY)

    class Meta(Document.Meta):
        verbose_name = 'فاکتور فروش'
        verbose_name_plural = 'فاکتورهای فروش'

    @property
    def balance(self):
        """مانده قابل دریافت = مبلغ فاکتور + مالیات − دریافت‌شده.

        همان تعریف ``PurchaseInvoice``: سند فروش، ``total + vat_total`` را به
        حساب دریافتنی بدهکار می‌کند، پس سقف دریافت هم باید همین باشد.
        """
        return (self.total + self.vat_total) - self.paid_amount

    def __str__(self):
        return f'{self.number or "پیش‌نویس"} — {self.customer.name}'


# ------------------------------------------------------------------ خرید
MONEY = {'max_digits': 20, 'decimal_places': 2}


class PurchaseLine(models.Model):
    """قلم فاکتور خرید — ``product`` اختیاری است تا خرید کالا/خدمت آزاد باشد."""
    invoice = models.ForeignKey(
        'PurchaseInvoice', on_delete=models.CASCADE, related_name='lines')
    product = models.ForeignKey(
        'inventory.Product', on_delete=models.PROTECT, null=True, blank=True,
        related_name='purchase_lines', verbose_name='کالا')
    description = models.CharField('شرح', max_length=255)
    qty = models.DecimalField('مقدار', max_digits=18, decimal_places=3,
                              validators=[MinValueValidator(Decimal('0.001'))])
    unit_price = models.DecimalField('بهای واحد', default=ZERO, **MONEY)
    discount = models.DecimalField('تخفیف', default=ZERO, **MONEY)

    class Meta:
        verbose_name = 'قلم خرید'
        verbose_name_plural = 'اقلام خرید'

    @property
    def net(self):
        return (self.qty * self.unit_price - self.discount).quantize(Decimal('0.01'))

    def __str__(self):
        return self.description


class PurchaseInvoice(models.Model):
    """فاکتور خرید — با ثبت، سند «موجودی/خرید + مالیات خرید ← حساب پرداختنی».

    اگر ``warehouse`` و ``product`` قلم‌ها پر باشد، رسید انبار (تراکنش ورود)
    هم اتمically ساخته می‌شود تا «انبار» و «حساب» هرگز از هم جدا نیفتند.
    """
    class Status(models.TextChoices):
        DRAFT = 'draft', 'پیش‌نویس'
        REGISTERED = 'registered', 'ثبت‌شده'
        PARTIAL = 'partial', 'پرداخت جزئی'
        PAID = 'paid', 'پرداخت‌شده'
        CANCELLED = 'cancelled', 'لغوشده'

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT,
        related_name='purchase_documents', verbose_name='شرکت')
    number = models.PositiveIntegerField('شماره', null=True, blank=True)
    date = models.DateField('تاریخ')
    supplier = models.ForeignKey(
        Party, on_delete=models.PROTECT, related_name='purchase_invoices',
        verbose_name='فروشنده/تامین‌کننده')
    warehouse = models.ForeignKey(
        'inventory.Warehouse', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='purchase_invoices', verbose_name='انبار رسید')
    subtotal = models.DecimalField('جمع ناخالص', default=ZERO, **MONEY)
    discount_total = models.DecimalField('جمع تخفیف', default=ZERO, **MONEY)
    total = models.DecimalField('جمع خالص', default=ZERO, **MONEY)
    vat_rate = models.DecimalField('نرخ مالیات', max_digits=5, decimal_places=2,
                                   default=ZERO)
    vat_total = models.DecimalField('مالیات و عوارض', default=ZERO, **MONEY)
    paid_amount = models.DecimalField('پرداخت‌شده', default=ZERO, **MONEY)
    ap_account = models.ForeignKey(
        'ledger.Account', on_delete=models.PROTECT, null=True, blank=True,
        related_name='purchase_invoices', verbose_name='حساب پرداختنی')
    fiscal_year = models.ForeignKey(
        FiscalYear, on_delete=models.PROTECT, null=True, blank=True,
        related_name='purchase_invoices', verbose_name='سال مالی')
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices,
                              default=Status.DRAFT, db_index=True)
    voucher = models.OneToOneField(
        Voucher, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='purchase_invoice', verbose_name='سند حسابداری')
    receipt = models.OneToOneField(
        'inventory.WarehouseDoc', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='purchase_invoice', verbose_name='رسید انبار')
    description = models.TextField('توضیحات', blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='purchases_created', verbose_name='ایجادکننده')
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین ویرایش', auto_now=True)

    class Meta:
        verbose_name = 'فاکتور خرید'
        verbose_name_plural = 'فاکتورهای خرید'
        ordering = ['-date', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'number'],
                condition=models.Q(number__isnull=False),
                name='uniq_purchase_number_per_company'),
        ]
        indexes = [
            models.Index(fields=['company', 'date'], name='idx_pur_company_date'),
            models.Index(fields=['company', 'status'], name='idx_pur_company_status'),
        ]

    @property
    def balance(self):
        return (self.total + self.vat_total) - self.paid_amount

    def __str__(self):
        return f'{self.number or "پیش‌نویس"} — {self.supplier.name}'
