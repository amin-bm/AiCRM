# -*- coding: utf-8 -*-
"""کاربرها، کد اختصاصی و عضویت چندشرکتی.

مدل جدید: هر کاربر (کارمند یا مدیر) می‌تواند عضو **چند شرکت** باشد.
جدول ``CompanyMember`` رابطهٔ کاربر↔شرکت را با نقش و وضعیت **به‌ازای هر شرکت**
نگه می‌دارد؛ ``UserProfile`` فقط اطلاعات سطح-کاربر (کد اختصاصی و تلفن) دارد.
"""
import secrets

from django.conf import settings
from django.db import models

# حروف بدون ابهام (بدون 0/O و 1/I/L) تا کد پشت تلفن هم درست خوانده شود.
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 8


class Role(models.TextChoices):
    MANAGER = 'manager', 'مدیر / صاحب شرکت'
    EMPLOYEE = 'employee', 'کارمند / فروشنده'


class Status(models.TextChoices):
    PENDING = 'pending', 'در انتظار پیوستن به شرکت'
    ACTIVE = 'active', 'فعال'
    BLOCKED = 'blocked', 'دسترسی غیرفعال'


def generate_join_code(length=CODE_LENGTH):
    """یک کد اختصاصی رندوم و یکتا می‌سازد (سطح کاربر، نه سطح شرکت)."""
    while True:
        code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(length))
        if not UserProfile.objects.filter(join_code=code).exists():
            return code


class UserProfile(models.Model):
    """پروفایل سطح-کاربر: کد اختصاصی + راه‌های تماس.

    نقش/وضعیت/دپارتمان دیگر اینجا نیستند؛ آن‌ها به‌ازای هر شرکت در
    ``CompanyMember`` ذخیره می‌شوند (یک کاربر می‌تواند در ۳ شرکت فعال باشد).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name='کاربر',
        on_delete=models.CASCADE,
        related_name='profile',
    )
    # کد اختصاصی کاربر؛ مدیر هر شرکت با همین کد کاربر را به تیمش اضافه می‌کند.
    join_code = models.CharField('کد اختصاصی', max_length=CODE_LENGTH, unique=True, null=True, blank=True)
    phone = models.CharField('شماره تماس', max_length=20, blank=True)
    note = models.TextField('یادداشت', blank=True)
    created_at = models.DateTimeField('تاریخ ثبت‌نام', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین تغییر', auto_now=True)

    class Meta:
        verbose_name = 'پروفایل کاربر'
        verbose_name_plural = 'پروفایل‌های کاربران'
        ordering = ['-created_at']

    def __str__(self):
        return str(self.user)

    # ----- کمک‌تابع‌ها -----
    @property
    def display_name(self):
        return self.user.get_full_name() or self.user.username

    @property
    def initial(self):
        return (self.display_name or '?')[:1].upper()

    @property
    def formatted_code(self):
        if not self.join_code:
            return '—'
        return f'{self.join_code[:4]}-{self.join_code[4:]}'


class CompanyMember(models.Model):
    """عضویت یک کاربر در یک شرکت (نقش و وضعیت به‌ازای هر شرکت).

    - یک کاربر می‌تواند در چند شرکت عضو باشد (کارمندِ چند شرکت، یا مدیر چند شرکت).
    - مدیر هر شرکت فقط اعضای **همان شرکت** را می‌بیند/مدیریت می‌کند.
    - ``unique(user, company)`` از عضویت تکراری جلوگیری می‌کند.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='کاربر',
        on_delete=models.CASCADE,
        related_name='memberships',
    )
    company = models.ForeignKey(
        'companies.Company',
        verbose_name='شرکت',
        on_delete=models.CASCADE,
        related_name='members',
    )
    role = models.CharField('نقش', max_length=10, choices=Role.choices, default=Role.EMPLOYEE)
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices, default=Status.ACTIVE)
    department = models.CharField('واحد/دپارتمان', max_length=80, blank=True,
                                  help_text='برای تفکیک تیم داخل شرکت؛ مثلاً فروش، فنی، مالی.')
    position = models.CharField('سمت شغلی', max_length=80, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='افزوده‌شده توسط',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_memberships',
    )
    approved_at = models.DateTimeField('تاریخ پیوستن', null=True, blank=True)
    created_at = models.DateTimeField('تاریخ عضویت', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین تغییر', auto_now=True)

    class Meta:
        verbose_name = 'عضویت در شرکت'
        verbose_name_plural = 'عضویت‌های شرکت‌ها'
        ordering = ['company__name', 'user__username']
        constraints = [
            models.UniqueConstraint(fields=['user', 'company'], name='uniq_member_per_company'),
        ]
        indexes = [
            # کوئری‌های همیشگی: «اعضای شرکت X با نقش/وضعیت Y» و «شرکت‌های کاربر»
            models.Index(fields=['company', 'role'], name='member_company_role_idx'),
            models.Index(fields=['company', 'status'], name='member_company_status_idx'),
            models.Index(fields=['user', 'status'], name='member_user_status_idx'),
        ]

    def __str__(self):
        return f'{self.user} @ {self.company}'

    # ----- کمک‌تابع‌ها -----
    @property
    def is_manager(self):
        return self.role == Role.MANAGER

    @property
    def is_employee(self):
        return self.role == Role.EMPLOYEE

    @property
    def is_active(self):
        return self.status == Status.ACTIVE

    @property
    def display_name(self):
        return self.user.get_full_name() or self.user.username

    @property
    def initial(self):
        return (self.display_name or '?')[:1].upper()

    # ----- سازگاری با قالب‌ها: کد/شرکت از سطح کاربر -----
    @property
    def join_code(self):
        p = getattr(self.user, 'profile', None)
        return p.join_code if p else None

    @property
    def formatted_code(self):
        p = getattr(self.user, 'profile', None)
        return p.formatted_code if p else '—'

    @property
    def company_name(self):
        return self.company.name if self.company_id else '—'

    @property
    def is_active_member(self):
        return self.status == Status.ACTIVE

    @property
    def deal_count(self):
        """تعداد کل کارتابل‌های مالِ این کاربر (نمایشی در صفحهٔ تیم)."""
        from deals.models import Deal
        return Deal.objects.filter(owner=self.user_id).count()

    @property
    def task_count(self):
        from tasks.models import Task
        return Task.objects.filter(assignee=self.user_id).count()

    def approve(self, manager=None):
        from django.utils import timezone

        self.status = Status.ACTIVE
        self.approved_by = manager or self.approved_by
        self.approved_at = timezone.now()
        self.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at'])
