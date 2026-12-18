# -*- coding: utf-8 -*-
"""انبار و بهای تمام‌شده (فاز M2) — طبق معماری §۳.۲.

اصل حاکم: «حقیقت انبار» = ``StockMovement``؛ موجودی (``StockBalance``) فقط
نتیجهٔ جمع تراکنش‌هاست و لایه‌های FIFO (``FifoLayer``) مبنای بهای تمام‌شده در
روش FIFO. تراکنش انبار هرگز ویرایش/حذف نمی‌شود (اصلاح فقط با adjust).

توجه: در سند معماری، ``sales_return_out``/``purchase_return_in`` آمده بود که با
جهت جریان کالا در §۳.۴ (برگشت از فروش ← ورود انبار، برگشت از خرید ← خروج
انبار) ناسازگار است؛ اینجا جهت‌ها اصلاح شده‌اند: ``sales_return_in`` و
``purchase_return_out``.
"""
from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

from ledger.models import Account, Voucher

ZERO = Decimal('0.00')
QTY = {'max_digits': 18, 'decimal_places': 3}
MONEY = {'max_digits': 20, 'decimal_places': 2}
COST = {'max_digits': 20, 'decimal_places': 6}


class StockImmutableError(Exception):
    """تراکنش انبار حقیقت است؛ ویرایش/حذف ندارد (اصلاح فقط با adjust)."""


class StockMovementQuerySet(models.QuerySet):
    """QuerySet محافظ‌کار: هیچ update/delete روی تراکنش انبار مجاز نیست."""

    def update(self, *args, **kwargs):
        raise StockImmutableError(
            'تراکنش انبار غیرقابل ویرایش است؛ اصلاح فقط با تراکنش adjust انجام می‌شود.')

    def delete(self, *args, **kwargs):
        raise StockImmutableError(
            'تراکنش انبار غیرقابل حذف است؛ اصلاح فقط با تراکنش adjust انجام می‌شود.')

    def link_voucher(self, voucher):
        """تنها به‌روزرسانی مجاز تراکنش: گره‌زدن به سند حسابداری.

        از قید غیرقابل‌ویرایش‌بودن مستثنی است چون هیچ‌یک از حقایق انبار
        (``qty``/``unit_cost``/``value``/``date``) را تغییر نمی‌دهد؛ فقط
        ستون ``voucher`` را پر می‌کند — یعنی «این تراکنش کدام سندِ دفتر را
        تغذیه کرد». یک‌طرفه است و برگشت‌پذیر نیست: تراکنشی که سند دارد،
        سندش را از دست نمی‌دهد. بقیهٔ راه‌ها (``update``/``delete``) همچنان
        بسته‌اند؛ ``link_voucher`` تنها دروازهٔ نوشتن روی تراکنش انبار است.
        """
        return super().update(voucher=voucher)


class Unit(models.Model):
    """واحد سنجش کالا (عدد، کیلوگرم، …) به‌ازای هر شرکت."""

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='units')
    name = models.CharField('واحد', max_length=30)
    code = models.SlugField('کد', max_length=10)

    class Meta:
        verbose_name = 'واحد'
        verbose_name_plural = 'واحدها'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'],
                                    name='uniq_unit_company_code'),
        ]

    def __str__(self):
        return f'{self.name} ({self.code})'


class Warehouse(models.Model):
    """انبار؛ هر شرکت حداکثر یک انبار اصلی (UniquePartial)."""

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='warehouses')
    name = models.CharField('نام انبار', max_length=60)
    address = models.TextField('آدرس', blank=True)
    is_main = models.BooleanField('انبار اصلی', default=False)
    account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب خاص انبار', related_name='+')
    is_active = models.BooleanField('فعال', default=True)

    class Meta:
        verbose_name = 'انبار'
        verbose_name_plural = 'انبارها'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company'], condition=models.Q(is_main=True),
                                    name='uniq_main_warehouse_per_company'),
        ]

    def __str__(self):
        return self.name


class Product(models.Model):
    """کالا/خدمت؛ فقط کالاهای ``track_stock`` تراکنش انبار می‌گیرند."""

    class Kind(models.TextChoices):
        GOODS = 'goods', 'کالا'
        SERVICE = 'service', 'خدمت'

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='products')
    sku = models.CharField('کد کالا', max_length=40)
    name = models.CharField('نام کالا', max_length=120)
    unit = models.ForeignKey(
        Unit, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='واحد', related_name='products')
    product_type = models.CharField('نوع', max_length=10, choices=Kind.choices,
                                    default=Kind.GOODS)
    track_stock = models.BooleanField('کنترل موجودی', default=True)
    sale_price = models.DecimalField('قیمت فروش', default=ZERO, **MONEY)
    purchase_price = models.DecimalField('قیمت خرید', default=ZERO, **MONEY)
    tax_percent = models.DecimalField('مالیات %', default=ZERO,
                                      max_digits=5, decimal_places=2)
    barcode = models.CharField('بارکد', max_length=40, blank=True)
    is_active = models.BooleanField('فعال', default=True)
    inventory_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب موجودی کالا', related_name='+')
    cogs_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب بهای تمام‌شده', related_name='+')
    sales_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب فروش', related_name='+')
    purchase_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب خرید', related_name='+')

    class Meta:
        verbose_name = 'کالا'
        verbose_name_plural = 'کالاها'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'sku'],
                                    name='uniq_product_company_sku'),
        ]

    def __str__(self):
        return f'{self.name} ({self.sku})'

    @property
    def is_tracked(self):
        return self.track_stock and self.product_type == self.Kind.GOODS


class InventorySetting(models.Model):
    """تنظیمات انبار هر شرکت: روش بهای تمام‌شده + حساب‌های پیش‌فرض."""

    class Costing(models.TextChoices):
        WEIGHTED_AVERAGE = 'weighted_average', 'میانگین موزون'
        FIFO = 'fifo', 'ورودی اول، خروجی اول'

    company = models.OneToOneField(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='inventory_setting')
    costing_method = models.CharField(
        'روش بهای تمام‌شده', max_length=20, choices=Costing.choices,
        default=Costing.WEIGHTED_AVERAGE)
    allow_negative_stock = models.BooleanField('اجازهٔ موجودی منفی', default=False)
    default_warehouse = models.ForeignKey(
        Warehouse, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='انبار پیش‌فرض', related_name='+')
    inventory_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب موجودی کالا', related_name='+')
    cogs_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب بهای تمام‌شده', related_name='+')
    sales_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب فروش', related_name='+')
    purchase_account = models.ForeignKey(
        Account, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='حساب خرید', related_name='+')

    auto_voucher = models.BooleanField(
        'ثبت خودکار سند حسابداری', default=True,
        help_text='هنگام تأیید رسید/حواله، سند حسابداری FINAL خودکار صادر و هنگام ابطال برگشت می‌خورد.')

    class Meta:
        verbose_name = 'تنظیمات انبار'
        verbose_name_plural = 'تنظیمات انبار'

    def __str__(self):
        return f'تنظیمات انبار شرکت {self.company_id}'


class StockTransfer(models.Model):
    """سربرگ جابه‌کایی انبار؛ دو تراکنش خروج+ورود به آن گره می‌خورند."""

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='stock_transfers')
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, verbose_name='کالا',
        related_name='stock_transfers')
    date = models.DateField('تاریخ')
    note = models.CharField('توضیح', max_length=200, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='stock_transfers_created', verbose_name='ایجادکننده')
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)

    class Meta:
        verbose_name = 'جابه‌کایی انبار'
        verbose_name_plural = 'جابه‌کایی انبارها'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'جابه‌کایی {self.product_id} — {self.date}'


class StockMovement(models.Model):
    """حقیقت انبار: هر رخداد (مانده اولیه/خرید/فروش/برگشت/انتقال/اصلاح).

    ``qty`` همیشه مثبت است و جهت از ``movement_type`` خوانده می‌شود؛
    ``qty_before``/``qty_after`` عکس‌العملی (snapshot) از مانده قبل/بعدند.
    منبع سازنده (فاکتور/رسید/…) با GFK اختیاری وصل می‌شود.
    """

    class Kind(models.TextChoices):
        OPENING = 'opening', 'مانده اولیه'
        PURCHASE_IN = 'purchase_in', 'ورود خرید'
        SALES_OUT = 'sales_out', 'خروج فروش'
        SALES_RETURN_IN = 'sales_return_in', 'ورود بابت برگشت از فروش'
        PURCHASE_RETURN_OUT = 'purchase_return_out', 'خروج بابت برگشت از خرید'
        TRANSFER_IN = 'transfer_in', 'ورود انتقال'
        TRANSFER_OUT = 'transfer_out', 'خروج انتقال'
        ADJUST_IN = 'adjust_in', 'اصلاح ++'
        ADJUST_OUT = 'adjust_out', 'اصلاح --'
        RECEIPT_IN = 'receipt_in', 'ورود رسید انبار'
        ISSUE_OUT = 'issue_out', 'خروج حواله انبار'

    INBOUND = {Kind.OPENING, Kind.PURCHASE_IN, Kind.SALES_RETURN_IN,
               Kind.TRANSFER_IN, Kind.ADJUST_IN}

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='stock_movements')
    date = models.DateField('تاریخ')
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, verbose_name='انبار',
        related_name='movements')
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, verbose_name='کالا',
        related_name='movements')
    movement_type = models.CharField('نوع تراکنش', max_length=24,
                                     choices=Kind.choices)
    qty = models.DecimalField('مقدار', **QTY)
    unit_cost = models.DecimalField('بهای واحد', default=ZERO, **COST)
    value = models.DecimalField('ارزش تراکنش', default=ZERO, **MONEY)
    qty_before = models.DecimalField('مانده قبل', default=ZERO, **QTY)
    qty_after = models.DecimalField('مانده بعد', default=ZERO, **QTY)
    note = models.CharField('توضیح (دلیل اصلاح و…)', max_length=200, blank=True)
    voucher = models.ForeignKey(
        Voucher, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='سند حسابداری', related_name='+')
    source_content_type = models.ForeignKey(
        ContentType, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='نوع منبع', related_name='+')
    source_object_id = models.CharField('شناسهٔ منبع', max_length=64,
                                        null=True, blank=True)
    source = GenericForeignKey('source_content_type', 'source_object_id')
    transfer = models.ForeignKey(
        StockTransfer, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name='جابه‌کایی', related_name='movements')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='stock_movements_created', verbose_name='ثبت‌کننده')
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)

    objects = models.Manager.from_queryset(StockMovementQuerySet)()

    class Meta:
        verbose_name = 'تراکنش انبار'
        verbose_name_plural = 'تراکنش‌های انبار'
        ordering = ['-date', '-id']
        indexes = [
            models.Index(fields=['company', 'product', 'warehouse', 'date'],
                         name='stockmv_cpw_date_idx'),
            models.Index(fields=['company', 'warehouse'], name='stockmv_cw_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(qty__gt=0),
                                   name='stockmv_qty_positive'),
        ]

    def __str__(self):
        return f'{self.get_movement_type_display()} — {self.product_id}'

    @property
    def is_inbound(self):
        return self.movement_type in self.INBOUND


class StockBalance(models.Model):
    """ماندهٔ مشتق‌شده از تراکنش‌ها؛ منبع واحد حقیقت نیست (StockMovement است)."""

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='stock_balances')
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, verbose_name='انبار',
        related_name='balances')
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, verbose_name='کالا',
        related_name='balances')
    qty = models.DecimalField('مقدار موجودی', default=ZERO, **QTY)
    avg_cost = models.DecimalField('بهای میانگین', default=ZERO, **COST)
    value = models.DecimalField('ارزش موجودی', default=ZERO, **MONEY)
    updated_at = models.DateTimeField('آخرین به‌روزرسانی', auto_now=True)

    class Meta:
        verbose_name = 'ماندهٔ انبار'
        verbose_name_plural = 'مانده‌های انبار'
        ordering = ['warehouse__name', 'product__name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'warehouse', 'product'],
                                    name='uniq_balance_company_wh_product'),
        ]

    def __str__(self):
        return f'{self.product_id} @ {self.warehouse_id}: {self.qty}'


class FifoLayer(models.Model):
    """لایهٔ FIFO: هر مقدار ورودی با بهای خودش؛ مصرف به‌ترتیت تاریخ دریافت."""

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, verbose_name='شرکت',
        related_name='fifo_layers')
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, verbose_name='انبار',
        related_name='fifo_layers')
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, verbose_name='کالا',
        related_name='fifo_layers')
    movement = models.ForeignKey(
        StockMovement, on_delete=models.PROTECT, verbose_name='تراکنش ورودی',
        related_name='fifo_layers')
    unit_cost = models.DecimalField('بهای واحد', **COST)
    qty_original = models.DecimalField('مقدار اولیه', **QTY)
    qty_remaining = models.DecimalField('مقدار باقی‌مانده', **QTY)
    received_date = models.DateField('تاریخ دریافت')

    class Meta:
        verbose_name = 'لایهٔ FIFO'
        verbose_name_plural = 'لایه‌های FIFO'
        ordering = ['received_date', 'id']
        indexes = [
            models.Index(fields=['company', 'warehouse', 'product', 'received_date'],
                         name='fifo_cwp_date_idx'),
        ]

    def __str__(self):
        return f'{self.product_id}@{self.warehouse_id} {self.qty_remaining}×{self.unit_cost}'


# ------------------------------------------------- دسترسی انبارداران
class WarehouseStaff(models.Model):
    """اتصال کاربر به انبارهای مجازش (چند انبار، چند انباردار).

    نبودِ سطر برای کاربر = دسترسی هیچ انباری در پنل انبارداری.
    ``is_main`` یعنی «مسئول انبار» (تأیید نهایی اسناد و شمارش).
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='warehouse_access', verbose_name='کاربر')
    company = models.ForeignKey(
        'companies.Company', on_delete=models.CASCADE,
        related_name='warehouse_staff', verbose_name='شرکت')
    warehouses = models.ManyToManyField(
        Warehouse, related_name='staff', verbose_name='انبارهای مجاز')
    is_main = models.BooleanField('مسئول انبار', default=False)
    is_active = models.BooleanField('فعال', default=True)
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)

    class Meta:
        verbose_name = 'دسترسی انبار'
        verbose_name_plural = 'دسترسی انبارداران'
        constraints = [
            models.UniqueConstraint(fields=['user', 'company'],
                                    name='uniq_warehouse_staff_per_company'),
        ]

    def __str__(self):
        return f'{self.user} — {self.company}'

    def can(self, warehouse):
        return bool(warehouse_id := self.warehouses_id) and \
            warehouse_id in set(self.warehouses.values_list('pk', flat=True))


# --------------------------------------------------------- اسناد انبار
class WarehouseDoc(models.Model):
    """رسید انبار / حوالهٔ انبار — سند عملیاتی انبار با قلم‌های کالا."""
    class Kind(models.TextChoices):
        RECEIPT = 'receipt', 'رسید انبار'
        ISSUE = 'issue', 'حوالهٔ انبار'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'پیش‌نویس'
        APPROVED = 'approved', 'تأییدشده'
        CANCELLED = 'cancelled', 'لغوشده'

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT,
        related_name='warehouse_docs', verbose_name='شرکت')
    kind = models.CharField('نوع سند', max_length=10, choices=Kind.choices,
                            db_index=True)
    number = models.PositiveIntegerField('شماره', null=True, blank=True)
    date = models.DateField('تاریخ')
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name='docs',
        verbose_name='انبار')
    party = models.ForeignKey(
        'ledger.Party', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='warehouse_docs', verbose_name='طرف حساب (اختیاری)')
    ref = models.CharField('شمارهٔ سند مرجع', max_length=60, blank=True,
                           help_text='شمارهٔ فاکتور/حوالهٔ بالادست')
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices,
                              default=Status.DRAFT, db_index=True)
    note = models.TextField('توضیحات', blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='warehouse_docs_created', verbose_name='ایجادکننده')
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='warehouse_docs_approved', verbose_name='تأییدکننده')
    approved_at = models.DateTimeField('زمان تأیید', null=True, blank=True)
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین ویرایش', auto_now=True)

    voucher = models.ForeignKey(
        'ledger.Voucher', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='سند حسابداری', related_name='+',
        help_text='سند FINALِ ساخته‌شده هنگام تأیید این سند انبار (خودکار).')

    class Meta:
        verbose_name = 'سند انبار'
        verbose_name_plural = 'اسناد انبار'
        ordering = ['-date', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'kind', 'number'],
                condition=models.Q(number__isnull=False),
                name='uniq_warehouse_doc_number'),
        ]
        indexes = [
            models.Index(fields=['company', 'kind', 'status'],
                         name='idx_whdoc_kind_status'),
            models.Index(fields=['company', 'date'], name='idx_whdoc_date'),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} {self.number or "پیش‌نویس"} — {self.warehouse.name}'

    @property
    def total_qty(self):
        """مقدار کل اقلام سند (برای نمایش در پنل انبارداری)."""
        return sum((line.qty for line in self.lines.all()), ZERO)

    @property
    def total_value(self):
        """ارزش ریالی سند بر مبنای بهای واحد قلم‌ها."""
        return sum((line.qty * line.unit_cost for line in self.lines.all()), ZERO)


class WarehouseLine(models.Model):
    doc = models.ForeignKey(WarehouseDoc, on_delete=models.CASCADE,
                            related_name='lines')
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='warehouse_lines',
        verbose_name='کالا')
    qty = models.DecimalField('مقدار', **QTY)
    unit_cost = models.DecimalField('بهای واحد', default=ZERO, **COST)
    description = models.CharField('شرح', max_length=200, blank=True)

    class Meta:
        verbose_name = 'قلم سند انبار'
        verbose_name_plural = 'اقلام سند انبار'

    def __str__(self):
        return f'{self.product.name} × {self.qty}'


# --------------------------------------------------------- شمارش موجودی
class StockCount(models.Model):
    """شمارش فیزیکی انبار — مغایرت‌ها با تراکنش اصلاح (adjust_in/out) بسته می‌شوند."""
    class Status(models.TextChoices):
        DRAFT = 'draft', 'در حال شمارش'
        COUNTED = 'counted', 'شمارش ثبت شد'
        APPROVED = 'approved', 'تأیید و اعمال شد'
        CANCELLED = 'cancelled', 'لغوشده'

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT,
        related_name='stock_counts', verbose_name='شرکت')
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name='stock_counts',
        verbose_name='انبار')
    date = models.DateField('تاریخ')
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices,
                              default=Status.DRAFT, db_index=True)
    note = models.TextField('توضیحات', blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='counts_created', verbose_name='آغازکننده')
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='counts_approved', verbose_name='تأییدکننده')
    approved_at = models.DateTimeField('زمان تأیید', null=True, blank=True)
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین ویرایش', auto_now=True)

    voucher = models.ForeignKey(
        'ledger.Voucher', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='سند حسابداری', related_name='+')

    class Meta:
        verbose_name = 'شمارش موجودی'
        verbose_name_plural = 'شمارش موجودی'
        ordering = ['-date', '-id']

    def __str__(self):
        return f'شمارش {self.warehouse.name} — {self.date}'

    @property
    def diff_total(self):
        return sum((l.diff for l in self.lines.select_related('product')), ZERO)


class StockCountLine(models.Model):
    count = models.ForeignKey(StockCount, on_delete=models.CASCADE,
                              related_name='lines')
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='count_lines',
        verbose_name='کالا')
    system_qty = models.DecimalField('مانده سیستم', default=ZERO, **QTY)
    counted_qty = models.DecimalField('شمارش‌شده', null=True, blank=True, **QTY)
    counted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name='count_lines', verbose_name='شمارش‌کننده')
    counted_at = models.DateTimeField('زمان شمارش', null=True, blank=True)

    class Meta:
        verbose_name = 'قلم شمارش'
        verbose_name_plural = 'اقلام شمارش'
        constraints = [
            models.UniqueConstraint(fields=['count', 'product'],
                                    name='uniq_count_line_product'),
        ]

    @property
    def diff(self):
        if self.counted_qty is None:
            return ZERO
        return self.counted_qty - self.system_qty

    def __str__(self):
        return f'{self.product.name}: {self.counted_qty} / {self.system_qty}'
