from django.conf import settings
from django.db import models
from django.db.models import Sum


class Company(models.Model):
    """سازمان/شرکت در AiCRM.

    هر ردیف این جدول یک «شرکت» است و دو نقش دارد:

    ۱. **شرکتِ کاربر (تنانت):** تیم‌ها (مدیر و کارمندان) از طریق
       ``UserProfile.company`` به این جدول وصل می‌شوند؛ داده و کاربران هر شرکت
       از شرکت‌های دیگر جدا می‌مانند.
    ۲. **شرکتِ مشتری:** مخاطبان (Contact) و معامله‌ها (Deal) با FK به این جدول
       به شرکت مشتری وصل‌اند.

    ستون ``owner`` مدیر/صاحب شرکت را نگه می‌دارد: برای شرکتِ کاربر، مدیری که
    آن را ساخته؛ برای شرکت مشتری، کسی که مسئولیت آن را بر عهده دارد.
    """

    name = models.CharField('نام شرکت', max_length=120, db_index=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='مدیر مسئول شرکت',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='owned_companies',
        help_text='مدیر/صاحب شرکت؛ برای شرکت‌های ساخته‌شده در ثبت‌نام، همان مدیر ثبت‌نام‌کننده است.',
    )
    # شرکت مالک داده (تنانت): برای «شرکت‌های مشتری» یعنی کدام سازمان کاربر این
    # ردیف را ثبت کرده است. خودِ سازمان‌های کاربر (دارای عضو) tenant=NULL دارند
    # و در فهرست شرکت‌های مشتریِ هیچ‌کس ظاهر نمی‌شوند (حریم خصوصی).
    tenant = models.ForeignKey(
        'self',
        verbose_name='شرکت مالک (تنانت)',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='customer_companies',
        db_index=True,
        help_text='سازمانی که این شرکتِ مشتری را پیگیری می‌کند؛ خالی = فقط سوپرکاربر می‌بیند.',
    )
    industry = models.CharField('صنعت', max_length=80, blank=True)
    city = models.CharField('شهر', max_length=60, blank=True)
    phone = models.CharField('شماره تماس', max_length=25, blank=True)
    address = models.CharField('نشانی', max_length=255, blank=True)
    website = models.URLField('وب‌سایت', blank=True)
    description = models.TextField('توضیحات', blank=True)
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین تغییر', auto_now=True)

    class Meta:
        verbose_name = 'شرکت'
        verbose_name_plural = 'شرکت‌ها'
        ordering = ['name']
        indexes = [
            # جستجوی مدیران/کارمندان و گزارش‌گیری روی نام شرکت
            models.Index(fields=['name'], name='company_name_idx'),
            models.Index(fields=['city', 'industry'], name='company_city_industry_idx'),
        ]

    def __str__(self):
        return self.name

    @property
    def contacts_count(self):
        return self.contacts.count()

    @property
    def deals_value(self):
        return self.deals.aggregate(total=Sum('value'))['total'] or 0

    @property
    def members_count(self):
        """تعداد اعضای تیم (مدیر + کارمندان) این شرکت."""
        return self.members.count()

    @property
    def owner_name(self):
        return self.owner.get_full_name() or (self.owner.username if self.owner else '')
