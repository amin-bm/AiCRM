# -*- coding: utf-8 -*-
"""مدل‌های هستهٔ حسابداری (فاز M0).

موجودیت‌ها: دورهٔ مالی، کدینگ حساب‌ها، اشخاص (اشتراک/فروشنده)، مرکز هزینه،
سند حسابداری و قلم‌های آن، نقش/دسترسی حسابداری، تنظیمات شرکت و
تاریخچهٔ عملیات (Audit Log) که فقط افزودنی است.

قانون طلایی: هیچ سندی بدون توازن (جمع بدهکار = جمع بستانکار) نهایی نمی‌شود.
اعتبارسنجی اصلی در لایهٔ ``services`` انجام می‌شود؛ این مدل‌ها آخرین خط دفاعی‌اند
(CheckConstraint و UniqueCondition در سطح دیتابیس).
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class FiscalYear(models.Model):
    """سال مالی هر شرکت.

    - تنها «یک» سال مالی فعال به‌ازای هر شرکت (UniqueCondition روی is_active).
    - تا زمانی که ``is_closed`` نشود، سند جدید در آن ثبت/نهایی نمی‌شود.
    - قفل هم‌زمانی با ``select_for_update`` در لایهٔ Service قفل می‌شود.
    """

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='fiscal_years')
    name = models.CharField('نام سال مالی', max_length=40)
    start_date = models.DateField('تاریخ شروع')
    end_date = models.DateField('تاریخ پایان')
    is_active = models.BooleanField('سال مالی فعال', default=False, db_index=True)
    is_closed = models.BooleanField('دوره بسته شده', default=False)
    closed_at = models.DateTimeField('زمان بستن دوره', null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='بسته‌کننده',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    notes = models.TextField('یادداشت', blank=True)

    class Meta:
        verbose_name = 'سال مالی'
        verbose_name_plural = 'سال‌های مالی'
        ordering = ['-start_date']
        constraints = [
            models.UniqueConstraint(
                fields=['company'], name='uniq_active_fiscal_year',
                condition=models.Q(is_active=True)),
        ]

    def clean(self):
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({'end_date': 'تاریخ پایان باید بعد از تاریخ شروع باشد.'})

    def contains(self, d):
        """آیا تاریخ ``d`` داخل بازهٔ این سال مالی است؟"""
        return self.start_date <= d <= self.end_date

    @property
    def is_open(self):
        return self.is_active and not self.is_closed

    def __str__(self):
        return f'{self.name} — شرکت {self.company_id}'


class Account(models.Model):
    """کدینگ حساب‌ها (درخت سرفصل‌ها) به‌ازای هر شرکت.

    ``type`` طبقه‌بندی گزارش‌ساز (ترازنامه / سود و زیان) و ``nature`` ماهیت
    طبیعی حساب را نشان می‌دهد. حساب‌های «گروه» (سطوح والد) قابل ثبت‌نشوند
    هستند (``is_postable=False``).``party_linkable`` برای حساب‌های تفضیلی
    (دریافتنی/پرداختنی) است که با شخص گره می‌خورند.
    """

    class Type(models.TextChoices):
        ASSET = 'asset', 'دارایی'
        LIABILITY = 'liability', 'بدهی'
        EQUITY = 'equity', 'سرمایه'
        INCOME = 'income', 'درآمد'
        EXPENSE = 'expense', 'هزینه'

    class Nature(models.TextChoices):
        DEBIT = 'debit', 'بدهکار'
        CREDIT = 'credit', 'بستانکار'

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='accounts')
    code = models.CharField('کد حساب', max_length=20, db_index=True)
    name = models.CharField('نام حساب', max_length=120)
    type = models.CharField('نوع حساب', max_length=10, choices=Type.choices)
    nature = models.CharField('ماهیت حساب', max_length=6, choices=Nature.choices)
    level = models.PositiveSmallIntegerField('سطح درخت', default=1)
    parent = models.ForeignKey(
        'self', verbose_name='والد', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='children')
    is_postable = models.BooleanField('قابل ثبت', default=True)
    party_linkable = models.BooleanField(
        'متصل‌به‌شخص', default=False,
        help_text='حساب تفضیلیِ دریافتنی/پرداختنی که با شخص گره می‌خورد.')
    is_active = models.BooleanField('فعال', default=True)

    class Meta:
        verbose_name = 'حساب'
        verbose_name_plural = 'کدینگ حساب‌ها'
        ordering = ['code']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'], name='uniq_account_code'),
        ]

    def __str__(self):
        return f'{self.code} — {self.name}'


class PartyRole(models.Model):
    """نقشِ شخص در تعامل تجاری (مشتری/فروشنده/کارمند/…). تعریف سراسری است."""

    class Code(models.TextChoices):
        CUSTOMER = 'customer', 'مشتری'
        SUPPLIER = 'supplier', 'فروشنده'
        EMPLOYEE = 'employee', 'کارمند'
        PARTNER = 'partner', 'شریک'
        OTHER = 'other', 'سایر'

    name = models.CharField('نام نقش', max_length=60, unique=True)
    code = models.CharField('کد نقش', max_length=20, choices=Code.choices, unique=True)
    is_system = models.BooleanField('نقش سیستمی', default=False)

    class Meta:
        verbose_name = 'نقش شخص'
        verbose_name_plural = 'نقش‌های شخص'
        ordering = ['name']

    def __str__(self):
        return self.name


class Party(models.Model):
    """شخص حقیقی/حقوقیِ طرف حساب (مشتری، فروشنده، کارمند، شریک…).

    به‌ازای هر شرکت رکوردهای مستقل دارد. پیوند اختیاری به CRM از طریق
    ``crm_contact``/``crm_company`` برقرار است تا ماژول‌ها به هم وابسته نمانند.
    """

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='parties')
    name = models.CharField('نام', max_length=150, db_index=True)
    national_id = models.CharField('کد ملی/شناسهٔ ملی', max_length=20, null=True, blank=True, unique=True)
    economic_code = models.CharField('کد اقتصادی', max_length=20, blank=True)
    phone = models.CharField('تلفن', max_length=20, blank=True)
    address = models.TextField('نشانی', blank=True)
    bank_name = models.CharField('نام بانک', max_length=80, blank=True)
    account_no = models.CharField('شمارهٔ حساب', max_length=40, blank=True)
    sheba = models.CharField('شمارهٔ شبا', max_length=30, blank=True)
    default_account = models.ForeignKey(
        Account, verbose_name='حساب پیش‌فرض',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    roles = models.ManyToManyField(
        PartyRole, verbose_name='نقش‌ها', blank=True, related_name='parties')
    crm_contact = models.ForeignKey(
        'contacts.Contact', verbose_name='مخاطب CRM',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    crm_company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت CRM',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    is_active = models.BooleanField('فعال', default=True)

    class Meta:
        verbose_name = 'شخص'
        verbose_name_plural = 'اشخاص'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'name'], name='uniq_party_name_per_company'),
        ]

    def __str__(self):
        return self.name


class CostCenter(models.Model):
    """مرکز هزینه/ واحد سازمانی برای تفکیک هزینه و درآمد (درخت)."""

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='cost_centers')
    code = models.CharField('کد', max_length=20)
    name = models.CharField('نام', max_length=120)
    parent = models.ForeignKey(
        'self', verbose_name='والد', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='children')
    is_active = models.BooleanField('فعال', default=True)

    class Meta:
        verbose_name = 'مرکز هزینه'
        verbose_name_plural = 'مراکز هزینه'
        ordering = ['code']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'], name='uniq_cost_center_code'),
        ]

    def __str__(self):
        return f'{self.code} — {self.name}'


class Voucher(models.Model):
    """سند حسابداری: هدرِ سند + قلم‌ها (VoucherLine).

    - تا زمانی که ``status=DRAFT`` است، شماره ندارد و قابل ویرایش/حذف است.
    - با نهایی‌شدن، شمارهٔ سریالِ یکتا (به‌ترتیب داخل سال مالی) می‌گیرد و
      قفل می‌شود؛ ویرایش/حذفِ سند نهایی ممنوع است (فقط «سند برگشت»).``
    - ``reverses`` سندِ اصلی را نشان می‌دهد و ``reversals`` اسنادِ برگشت‌خورنده.
    - ``source_type``/``source_id`` پیوند اختیاری GFK به منبع در CRM/فروش/… است.
    """

    class Type(models.TextChoices):
        GENERAL = 'general', 'سند عمومی'
        OPENING = 'opening', 'افتتاحیه'
        CLOSING = 'closing', 'اختتامیه'
        ADJUST = 'adjust', 'اصلاحی'
        SALES = 'sales', 'فروش'
        PURCHASE = 'purchase', 'خرید'
        RECEIPT = 'receipt', 'دریافت'
        PAYMENT = 'payment', 'پرداخت'
        REVERSAL = 'reversal', 'برگشت'
        OTHER = 'other', 'سایر'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'پیش‌نویس'
        FINAL = 'final', 'نهایی'

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='vouchers')
    fiscal_year = models.ForeignKey(
        FiscalYear, verbose_name='سال مالی',
        on_delete=models.PROTECT, related_name='vouchers')
    number = models.IntegerField('شمارهٔ سند', null=True, blank=True, db_index=True)
    date = models.DateField('تاریخ سند', db_index=True)
    voucher_type = models.CharField('نوع سند', max_length=10, choices=Type.choices, default=Type.GENERAL)
    status = models.CharField('وضعیت', max_length=6, choices=Status.choices, default=Status.DRAFT, db_index=True)
    total_debit = models.DecimalField('جمع بدهکار', max_digits=18, decimal_places=2, default=Decimal('0'))
    total_credit = models.DecimalField('جمع بستانکار', max_digits=18, decimal_places=2, default=Decimal('0'))
    description = models.TextField('شرح', blank=True)
    reverses = models.ForeignKey(
        'self', verbose_name='این سند آن را برمی‌گرداند',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='reversals')
    source_type = models.ForeignKey(
        ContentType, verbose_name='منبع (نوع)',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    source_id = models.PositiveIntegerField('منبع (شناسه)', null=True, blank=True)
    source = GenericForeignKey('source_type', 'source_id')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='ایجادکننده',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='ledger_vouchers_created')
    finalized_at = models.DateTimeField('زمان نهایی‌شدن', null=True, blank=True)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='نهایی‌کننده',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='ledger_vouchers_finalized')

    class Meta:
        verbose_name = 'سند حسابداری'
        verbose_name_plural = 'اسناد حسابداری'
        ordering = ['-date', '-id']
        indexes = [
            models.Index(fields=['company', 'fiscal_year', 'date'], name='idx_voucher_company_year_date'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'fiscal_year', 'number'],
                name='uniq_voucher_number', condition=models.Q(number__isnull=False)),
        ]

    @property
    def is_reversed(self):
        return self.reversals.exists()

    def __str__(self):
        return f'سند {self.number or f"#{self.pk}"} ({self.get_voucher_type_display()})'


class VoucherLine(models.Model):
    """قلم سند: یک حساب، یک طرف بدهکار یا بستانکار.

    ``company``/``fiscal_year``/``date`` دِنرماله شده‌اند تا گزارش‌گیری و
    تراز آزمایشی بدون JOIN سنگین و سریع باشد. هر قلم دقیقاً یک طرف را
    پر می‌کند (CheckConstraint) و مبالغ نمی‌توانند منفی باشند.
    """

    voucher = models.ForeignKey(
        Voucher, verbose_name='سند', on_delete=models.PROTECT, related_name='lines')
    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='voucher_lines')
    fiscal_year = models.ForeignKey(
        FiscalYear, verbose_name='سال مالی',
        on_delete=models.PROTECT, related_name='voucher_lines')
    date = models.DateField('تاریخ', db_index=True)
    account = models.ForeignKey(
        Account, verbose_name='حساب', on_delete=models.PROTECT, related_name='voucher_lines')
    party = models.ForeignKey(
        Party, verbose_name='شخص',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='voucher_lines')
    cost_center = models.ForeignKey(
        CostCenter, verbose_name='مرکز هزینه',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='voucher_lines')
    debit = models.DecimalField('بدهکار', max_digits=18, decimal_places=2, default=Decimal('0'))
    credit = models.DecimalField('بستانکار', max_digits=18, decimal_places=2, default=Decimal('0'))
    description = models.CharField('شرح قلم', max_length=200, blank=True)

    class Meta:
        verbose_name = 'قلم سند'
        verbose_name_plural = 'اقلام سند'
        ordering = ['id']
        indexes = [
            models.Index(fields=['company', 'account'], name='idx_vline_company_account'),
            models.Index(fields=['company', 'party'], name='idx_vline_company_party'),
            models.Index(fields=['company', 'fiscal_year', 'date'], name='idx_vline_company_year_date'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(debit__gte=0) & models.Q(credit__gte=0),
                name='vline_non_negative'),
            models.CheckConstraint(
                condition=(models.Q(debit__gt=0) & models.Q(credit=0)) |
                          (models.Q(debit=0) & models.Q(credit__gt=0)),
                name='vline_one_side_only'),
        ]

    def __str__(self):
        return f'{self.account_id}: بدهکار={self.debit} / بستانکار={self.credit}'


class AccountRole(models.Model):
    """نقش حسابداریِ هر شرکت (مثل «مدیر مالی»، «حسابدار»).``

    ``permissions`` فهرست کدهای «ماژول.عمل» است؛ ``'*'`` یعنی همه‌چیز.
    """

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='account_roles')
    name = models.CharField('نام نقش', max_length=60)
    is_system = models.BooleanField('نقش سیستمی', default=False)
    permissions = models.JSONField('مجوزها', default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='ایجادکننده',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        verbose_name = 'نقش حسابداری'
        verbose_name_plural = 'نقش‌های حسابداری'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'name'], name='uniq_account_role_name'),
        ]

    def __str__(self):
        return f'{self.name} ({self.company_id})'


class MemberAccess(models.Model):
    """تخصیص «نقش حسابداری» به یک عضوِ شرکت.

    Fallback امن: عضوِ جدید اگر این رکورد را نداشته باشد، هیچ مجوزی ندارد.
    """

    member = models.OneToOneField(
        'accounts.CompanyMember', verbose_name='عضویت',
        on_delete=models.PROTECT, related_name='ledger_access')
    role = models.ForeignKey(
        AccountRole, verbose_name='نقش', on_delete=models.PROTECT, related_name='members')
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='تخصیص‌دهنده',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    assigned_at = models.DateTimeField('زمان تخصیص', auto_now_add=True)

    class Meta:
        verbose_name = 'دسترسی حسابداری'
        verbose_name_plural = 'دسترسی‌های حسابداری'

    def __str__(self):
        return f'{self.member_id} ← {self.role_id}'


class LedgerSetting(models.Model):
    """تنظیمات حسابداری هر شرکت (واحد پول + حساب‌های پیش‌فرضِ ماژول‌ها)."""

    company = models.OneToOneField(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='ledger_setting')
    currency_unit = models.CharField('واحد پول', max_length=20, default='تومان')
    ar_account = models.ForeignKey(
        Account, verbose_name='حساب حساب‌های دریافتنی',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    ap_account = models.ForeignKey(
        Account, verbose_name='حساب حساب‌های پرداختنی',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    sales_account = models.ForeignKey(
        Account, verbose_name='حساب فروش',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    purchase_account = models.ForeignKey(
        Account, verbose_name='حساب خرید',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    cogs_account = models.ForeignKey(
        Account, verbose_name='حساب بهای تمام‌شدهٔ کالای فروش‌رفته',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    inventory_account = models.ForeignKey(
        Account, verbose_name='حساب موجودی کالا',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    vat_output_account = models.ForeignKey(
        Account, verbose_name='حساب مالیات بر ارزش افزوده خروجی',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    vat_input_account = models.ForeignKey(
        Account, verbose_name='حساب مالیات بر ارزش افزوده ورودی',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    closing_account = models.ForeignKey(
        Account, verbose_name='حساب سود و زیان انتخاب‌شده (اختتامیه)',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    cheques_receiving_account = models.ForeignKey(
        Account, verbose_name='حساب اسناد دریافتنی (چک‌های در جریان وصول)',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    cheques_payable_account = models.ForeignKey(
        Account, verbose_name='حساب اسناد پرداختنی (چک‌های در جریان پرداخت)',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        verbose_name = 'تنظیمات حسابداری'
        verbose_name_plural = 'تنظیمات حسابداری'

    def __str__(self):
        return f'تنظیمات شرکت {self.company_id}'


class AuditLogImmutableError(Exception):
    """خطای تلاش برای ویرایش/حذف رکورد تاریخچهٔ عملیات."""


class AppendOnlyQuerySet(models.QuerySet):
    """QuerySetِ فقط‌افزودنی: update/delete روی تاریخچه ممنوع است."""

    def update(self, *args, **kwargs):
        raise AuditLogImmutableError('تاریخچهٔ عملیات قابل ویرایش نیست (Append-Only).')

    def delete(self):
        raise AuditLogImmutableError('تاریخچهٔ عملیات قابل حذف نیست (Append-Only).')


class AuditLog(models.Model):
    """تاریخچهٔ عملیات: هر رویداد با شرکت، کاربر، نوع عملیات، مقدار قبلی/جدید.

    فقط‌افزودنی است: ``objects.update()`` و ``objects.delete()`` خطا می‌دهند.
    ``company`` می‌تواند تهی باشد (رویدادهای سراسری مثل ورود/خروج).
    """

    class Action(models.TextChoices):
        """انواع رویدادِ تاریخچه — «منبعِ حقیقت» برای ``log_event``.

        قراردادِ نام‌ها: ``app.action`` برای رویدادهای ایستا و
        ``app.action.واریانت`` برای آن‌هایی که به نوعِ شیء بستگی دارند
        (پیشوندهایشان در ``DYNAMIC_ACTIONS`` است، نه اینجا).

        چرا این فهرست باید *کامل* باشد و نه نمونه‌ای: ``log_event`` هر اکشنِ
        اعلام‌نشده را رد می‌کند و ``AuditActionFilter`` در ادمین همین فهرست را
        فیلتر می‌دهد. تا دیروز enum ۱۴ اکشن داشت در حالی که کد ۳۹ خانواده
        می‌نوشت؛ نتیجه‌اش یک فیلترِ بی‌فایده بود: ۳۰ خانوادهٔ واقعی (چک،
        خرید/فروش، انبار، پرداخت مستقل) *اصلاً قابل فیلتر نبودند* و
        ``login``/``logout``/``login_failed`` هم هیچ‌وقت نوشته نمی‌شدند. یعنی
        سؤالِ حسابرس مثل «چه‌کسی چک را تسویه کرد» بی‌جواب می‌ماند. نگهبانش
        تست ``ledger/tests_audit_actions.py`` است که کل ریپو را پیمایش می‌کند.
        """

        # --- نشست کاربر (``company`` تهی است: رویداد سراسری است) ---
        LOGIN = 'login', 'ورود'
        LOGOUT = 'logout', 'خروج'
        LOGIN_FAILED = 'login_failed', 'ورود ناموفق'

        # --- سند حسابداری ---
        VOUCHER_CREATE = 'voucher.create', 'ایجاد سند'
        VOUCHER_UPDATE = 'voucher.update', 'ویرایش سند'
        VOUCHER_DELETE = 'voucher.delete', 'حذف سند'
        VOUCHER_FINALIZE = 'voucher.finalize', 'نهایی‌سازی سند'
        VOUCHER_REVERSE = 'voucher.reverse', 'برگشت سند'

        # --- سال مالی و دوره ---
        FISCAL_CREATE = 'fiscal.create', 'ایجاد سال مالی'
        FISCAL_OPEN_CARRYFORWARD = 'fiscal.open_carryforward', 'گشایش سال مالی با انتقال مانده'
        PERIOD_CLOSE = 'period.close', 'بستن دورهٔ مالی'
        PERIOD_REOPEN = 'period.reopen', 'بازگشایی دورهٔ مالی'

        # --- چک ---
        CHEQUE_CREATE = 'cheque.create', 'ثبت چک'
        CHEQUE_SETTLE = 'cheque.settle', 'تسویهٔ چک'
        CHEQUE_BOUNCE = 'cheque.bounce', 'برگشت چک'
        CHEQUE_CANCEL = 'cheque.cancel', 'ابطال چک'

        # --- پرداخت مستقل (بدون فاکتور) ---
        LEDGER_PAYMENT_CREATE = 'ledger.payment_create', 'ثبت پرداخت مستقل'
        LEDGER_PAYMENT_CANCEL = 'ledger.payment_cancel', 'ابطال پرداخت مستقل'

        # --- خرید و فروش ---
        TRADING_QUOTE_CREATE = 'trading.quote_create', 'ایجاد پیش‌فاکتور'
        TRADING_QUOTE_CANCEL = 'trading.quote_cancel', 'لغو پیش‌فاکتور'
        TRADING_QUOTE_CONVERT = 'trading.quote_convert', 'تبدیل پیش‌فاکتور به فاکتور'
        TRADING_SALE_ISSUE = 'trading.sale_issue', 'صدور فاکتور فروش'
        TRADING_SALE_CANCEL = 'trading.sale_cancel', 'لغو فاکتور فروش'
        TRADING_SALE_RECEIVE = 'trading.sale_receive', 'دریافت وجه فاکتور فروش'
        TRADING_INVOICE_ISSUE = 'trading.invoice_issue', 'صدور فاکتور'
        TRADING_INVOICE_CANCEL = 'trading.invoice_cancel', 'لغو فاکتور'
        TRADING_PAYMENT = 'trading.payment', 'دریافت/پرداخت فاکتور'
        TRADING_PURCHASE_REGISTER = 'trading.purchase_register', 'ثبت فاکتور خرید'
        TRADING_PURCHASE_PAY = 'trading.purchase_pay', 'پرداخت فاکتور خرید'
        TRADING_PURCHASE_CANCEL = 'trading.purchase_cancel', 'لغو فاکتور خرید'

        # --- انبار (ایستا؛ نوع‌دارها در ``DYNAMIC_ACTIONS``) ---
        INVENTORY_OPENING = 'inventory.opening', 'مانده اولیهٔ انبار'
        INVENTORY_TRANSFER = 'inventory.transfer', 'انتقال موجودی'
        INVENTORY_DOC_UPDATE = 'inventory.doc_update', 'ویرایش سند انبار'
        INVENTORY_COUNT_START = 'inventory.count_start', 'آغاز شمارش انبار'
        INVENTORY_COUNT_LINE_ADD = 'inventory.count_line_add', 'افزودن قلم به شمارش'
        INVENTORY_COUNT_RECORD = 'inventory.count_record', 'ثبت شمارش'
        INVENTORY_COUNT_APPLY = 'inventory.count_apply', 'اعمال شمارش'
        INVENTORY_COUNT_CANCEL = 'inventory.count_cancel', 'لغو شمارش'

        # --- مجوز و خروجی‌گیری ---
        PERMISSION_CHANGE = 'permission_change', 'تغییر مجوز'
        SETTING_UPDATE = 'setting.update', 'تغییر تنظیمات حسابداری'
        EXPORT = 'export', 'خروجی‌گیری'

    #: برچسب‌های یک‌بار-ساخته‌شده برای ``label_for`` (به‌جای ساختن در هر فراخوانی).
    _ACTION_LABELS = dict(Action.choices)

    #: پیشوندهای *پویا*: کدِ نهایی ``پیشوند.واریانت`` است.
    #
    #: چرا عضوِ ``Action`` نمی‌شوند: واریانتشان از enumِ مدلِ مقصد می‌آید
    #: (``WarehouseDoc.Kind`` و ``StockMovement.Kind``) و تکرارش در ``Action``
    #: یعنی روزی enum و کد از هم جدا می‌افتند — همان شکافی که ``login`` تا
    #: دیروز داشت (اعلام‌شده ولی هرگز نوشته‌شده). تستِ نگهبان کلیدها را با
    #: آن enumها مقایسه می‌کند.
    DYNAMIC_ACTIONS = {
        'inventory.doc_create': 'ایجاد سند انبار',
        'inventory.doc_approve': 'تأیید سند انبار',
        'inventory.doc_cancel': 'ابطال سند انبار',
        'inventory.movement': 'تراکنش موجودی',
    }

    _DOC_KIND_LABELS = {'receipt': 'رسید انبار', 'issue': 'حوالهٔ انبار'}

    #: واریانت‌های اعلام‌شده — برای فیلترِ ادمین و برچسبِ فارسی در فهرست.
    DYNAMIC_VARIANTS = {
        'inventory.doc_create': _DOC_KIND_LABELS,
        'inventory.doc_approve': _DOC_KIND_LABELS,
        'inventory.doc_cancel': _DOC_KIND_LABELS,
        'inventory.movement': {
            'opening': 'مانده اولیه',
            'purchase_in': 'ورود خرید',
            'sales_out': 'خروج فروش',
            'sales_return_in': 'ورود بابت برگشت از فروش',
            'purchase_return_out': 'خروج بابت برگشت از خرید',
            'transfer_in': 'ورود انتقال',
            'transfer_out': 'خروج انتقال',
            'adjust_in': 'اصلاح ++',
            'adjust_out': 'اصلاح --',
            'receipt_in': 'ورود رسید انبار',
            'issue_out': 'خروج حوالهٔ انبار',
        },
    }

    @classmethod
    def label_for(cls, action):
        """برچسبِ خوانا و فارسی برای یک کدِ اکشن، حتی اکشن‌های پویا.

        اگر اکشن اعلام نشده باشد (سطرِ قدیمی، یا تایپو) خودِ کد برمی‌گردد: در
        فهرستِ تاریخچه «کدِ ناشناس» بهتر از برچسبِ غلط است، چون آدمِ حسابرس
        همان کد را در جستجو می‌کاهد.
        """
        if action in cls._ACTION_LABELS:
            return cls._ACTION_LABELS[action]
        prefix, _, variant = str(action).rpartition('.')
        base = cls.DYNAMIC_ACTIONS.get(prefix)
        if base is None:
            return action
        label = cls.DYNAMIC_VARIANTS.get(prefix, {}).get(variant)
        return f'{base} — {label or variant}'

    @classmethod
    def filter_dynamic_codes(cls):
        """کدهای کاملی که *فقط* با ساختنِ زنده ساخته می‌شوند (پویا).

        برای تست: «فیلتر ادمین باید کل خانواده‌ها را ببیند» یعنی این مجموعه
        باید دقیقاً همان چیزی باشد که ``filter_choices`` بعد از ایستاها اضافه
        می‌کند. اگر کسی ``DYNAMIC_VARIANTS`` را نصفه‌کاره عوض کند، تست
        ``test_filter_choices_is_complete_and_unique`` می‌شکند.
        """
        return {f'{prefix}.{variant}'
                for prefix, variants in cls.DYNAMIC_VARIANTS.items()
                for variant in variants}

    @classmethod
    def filter_choices(cls):
        """``[(کد, برچسب)]`` برای فیلترِ ادمین: ایستاها، بعد پویاها با واریانت.

        این همان فهرستی است که ``list_filter=('action',)`` از ``choices`` فیلد
        می‌ساخت، به‌علاوهٔ واریانت‌های پویا؛ پس سایدبارِ «نوع عملیات» دیگر
        خانواده‌های واقعی را قایم نمی‌کند.
        """
        out = list(cls.Action.choices)
        for prefix, base in cls.DYNAMIC_ACTIONS.items():
            for variant, label in cls.DYNAMIC_VARIANTS.get(prefix, {}).items():
                out.append((f'{prefix}.{variant}', f'{base} — {label}'))
        return out

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='کاربر',
        on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs')
    action = models.CharField('نوع عملیات', max_length=40, choices=Action.choices, db_index=True)
    model_name = models.CharField('نام مدل', max_length=60, blank=True)
    object_id = models.CharField('شناسهٔ رکورد', max_length=40, blank=True)
    object_repr = models.CharField('توضیح رکورد', max_length=200, blank=True)
    old_data = models.JSONField('مقادیر قبلی', null=True, blank=True)
    new_data = models.JSONField('مقادیر جدید', null=True, blank=True)
    ip = models.GenericIPAddressField('IP', null=True, blank=True)
    created_at = models.DateTimeField('زمان', auto_now_add=True, db_index=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        verbose_name = 'تاریخچهٔ عملیات'
        verbose_name_plural = 'تاریخچهٔ عملیات'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'created_at'], name='idx_audit_company_date'),
        ]

    @property
    def action_label(self):
        """برچسب فارسی اکشن (با پوشش اکشن‌های پویا) — فقط برای قالب‌ها.

        چرا پراپرتی و نه ``get_action_display`` در قالب: دومی کدهای پویا
        (``inventory.movement.purchase_in``) را خام نشان می‌دهد و قالب هم نمی‌تواند
        متد کلاسی ``label_for`` را صدا بزند.
        """
        return self.label_for(self.action)

    @property
    def changes_count(self):
        """تعداد فیلدهایی که *واقعاً* مقدارشان عوض شده (برای نمایش در قالب).

        چرا این پراپرتی است و نه یک فیلد: ``AuditLog`` عمداً «فقط‌افزودنی» است و
        فیلد مشتق‌شدنیِ اضافه، یک منبع حقیقتِ دوم می‌سازد که می‌تواند با
        ``old_data``/``new_data`` واگرا شود. اینجا فقط از همان دو فیلد موجود
        خوانده می‌شود.

        دو نکتهٔ رفتاری:

        * فیلدهایی که مقدارشان *یکسان* مانده شمرده نمی‌شوند — «۳ تغییر» وقتی
          فقط یک فیلد فرق کرده، گمراه‌کننده است.
        * ``old_data`` یا ``new_data`` که dict نباشد (مثلاً None یا لیست) با
          ``isinstance`` کنار گذاشته می‌شود، تا روی JSON غیرمنتظره خطا ندهد.
        """
        old, new = self.old_data, self.new_data
        if not isinstance(old, dict) or not isinstance(new, dict):
            return 0
        return sum(1 for key in set(old) | set(new) if old.get(key) != new.get(key))

    def __str__(self):
        # ``get_action_display`` فقط کدهای *اعلام‌شده* را فارسی می‌کند و برای
        # اکشن‌های پویا (``inventory.movement.purchase_in``) خام برمی‌گرداند؛
        # ``label_for`` همان را با واریانت هم حل می‌کند.
        return f'{self.label_for(self.action)} — {self.model_name} {self.object_id}'


class Payment(models.Model):
    """دریافت/پرداخت مستقل (بدون فاکتور) — صندوق/بانک ↔ شخص یا حساب متقابل.

    هر پرداخت یک سند حسابداری FINALIZED دارد؛ ابطال = سند برعکس (Reverse).
    """
    class Direction(models.TextChoices):
        RECEIVE = 'receive', 'دریافت'
        PAY = 'pay', 'پرداخت'

    class Method(models.TextChoices):
        CASH = 'cash', 'صندوق'
        BANK = 'bank', 'بانک'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'پیش‌نویس'
        FINALIZED = 'finalized', 'نهایی'
        CANCELLED = 'cancelled', 'ابطال‌شده'

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, related_name='payments',
        verbose_name='شرکت', db_index=True)
    direction = models.CharField('جهت', max_length=10, choices=Direction.choices)
    number = models.IntegerField('شماره', null=True, blank=True, unique=True)
    date = models.DateField('تاریخ')
    party = models.ForeignKey(
        Party, on_delete=models.PROTECT, null=True, blank=True,
        related_name='payments', verbose_name='شخص')
    cash_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='cash_payments',
        verbose_name='حساب صندوق/بانک')
    counterpart_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='counterpart_payments',
        verbose_name='حساب متقابل (بدون شخص)')
    method = models.CharField('نحوه', max_length=10, choices=Method.choices,
                              default=Method.CASH)
    amount = models.DecimalField('مبلغ', max_digits=20, decimal_places=0,
                                 validators=[MinValueValidator(Decimal('1'))])
    description = models.TextField('شرح', blank=True)
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices,
                              default=Status.DRAFT, db_index=True)
    voucher = models.OneToOneField(
        Voucher, on_delete=models.PROTECT, null=True, blank=True,
        related_name='payment', verbose_name='سند')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='payments_created', verbose_name='ثبت‌کننده')
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین ویرایش', auto_now=True)

    class Meta:
        verbose_name = 'دریافت/پرداخت'
        verbose_name_plural = 'دریافت و پرداخت'
        ordering = ['-date', '-id']
        indexes = [
            models.Index(fields=['company', 'date'], name='idx_pay_company_date'),
            models.Index(fields=['company', 'status'], name='idx_pay_company_status'),
        ]

    def __str__(self):
        kind = self.get_direction_display()
        who = self.party.name if self.party_id else ''
        return f'{kind} {self.amount:,} — {who} {self.date}'


class Cheque(models.Model):
    """چک (دریافتنی/پرداختنی) — چرخهٔ عمر: صدور ← وصول/پاس یا برگشت.

    هر مرحله سند حسابداری اتمی می‌سازد (الگو: ``services/payments.py``):
    - صدور دریافتی: بد‌هکار «اسناد دریافتنی» / بله‌کار حساب شخص
    - وصول: بد‌هکار بانک / بله‌کار «اسناد دریافتنی»
    - برگشت دریافتی: بد‌هکار حساب شخص (احای طلب) / بله‌کار «اسناد دریافتنی»
    - صدور پرداختی: بد‌هکار حساب شخص / بله‌کار «اسناد پرداختنی»
    - پاس‌شدن: بد‌هکار «اسناد پرداختنی» / بله‌کار بانک
    - برگشت پرداختی: بد‌هکار «اسناد پرداختنی» / بله‌کار حساب شخص (احای بدهی)
    - ابطال (فقط در جریان): سند برعکسِ سند صدور
    """

    class Direction(models.TextChoices):
        RECEIVE = 'receive', 'دریافتی'
        PAY = 'pay', 'پرداختی'

    class Status(models.TextChoices):
        PENDING = 'pending', 'در جریان'
        COLLECTED = 'collected', 'وصول‌شده'
        PAID = 'paid', 'پاس‌شده'
        BOUNCED = 'bounced', 'برگشتی'
        CANCELLED = 'cancelled', 'ابطال‌شده'

    company = models.ForeignKey(
        'companies.Company', verbose_name='شرکت',
        on_delete=models.PROTECT, related_name='cheques')
    direction = models.CharField('جهت', max_length=10, choices=Direction.choices, db_index=True)
    number = models.PositiveIntegerField('شمارهٔ سیستمی', null=True, blank=True, unique=True)
    party = models.ForeignKey(Party, verbose_name='شخص', on_delete=models.PROTECT,
                              related_name='cheques')
    cheque_no = models.CharField('شمارهٔ چک', max_length=40)
    bank_name = models.CharField('بانک', max_length=80, blank=True)
    amount = models.DecimalField('مبلغ', max_digits=20, decimal_places=0)
    issue_date = models.DateField('تاریخ صدور')
    due_date = models.DateField('سررسید')
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices,
                              default=Status.PENDING, db_index=True)
    cash_account = models.ForeignKey(Account, verbose_name='حساب اسناد چک',
                                     on_delete=models.PROTECT, related_name='+')
    voucher = models.OneToOneField(Voucher, verbose_name='سند صدور', on_delete=models.PROTECT,
                                   null=True, blank=True, related_name='cheque')
    settle_voucher = models.ForeignKey(Voucher, verbose_name='سند تسویه/برگشت',
                                       on_delete=models.PROTECT, null=True, blank=True,
                                       related_name='cheque_settlements')
    description = models.TextField('توضیحات', blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name='ایجادکننده',
                                   on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='cheques_created')
    created_at = models.DateTimeField('تاریخ ایجاد', auto_now_add=True)
    updated_at = models.DateTimeField('تاریخ بروزرسانی', auto_now=True)

    class Meta:
        verbose_name = 'چک'
        verbose_name_plural = 'چک‌ها'
        ordering = ['-due_date', '-id']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'due_date']),
        ]

    def __str__(self):
        return (f'چک {self.get_direction_display()} {self.amount:,} — '
                f'{self.party.name} سررسید {self.due_date}')


def now():
    return timezone.now()


# ── نام‌های سطح‌ماژول برای enumهای تودرتو (راحتی import در سرویس‌ها) ──
VoucherType = Voucher.Type
VoucherStatus = Voucher.Status
AccountType = Account.Type
AccountNature = Account.Nature
