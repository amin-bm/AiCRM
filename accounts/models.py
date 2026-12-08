"""کاربرها، نقش‌ها و کد عضویت کارمندان."""
import secrets

from django.conf import settings
from django.db import models

# حروف بدون ابهام (بدون 0/O و 1/I/L) تا کد عضویت پشت تلفن هم درست خوانده شود.
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 8


def generate_join_code(length=CODE_LENGTH):
    """یک کد عضویت رندوم و یکتا می‌سازد."""
    while True:
        code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(length))
        if not UserProfile.objects.filter(join_code=code).exists():
            return code


class UserProfile(models.Model):
    class Role(models.TextChoices):
        MANAGER = 'manager', 'مدیر / صاحب شرکت'
        EMPLOYEE = 'employee', 'کارمند / فروشنده'

    class Status(models.TextChoices):
        PENDING = 'pending', 'در انتظار تأیید مدیر'
        ACTIVE = 'active', 'فعال'
        BLOCKED = 'blocked', 'دسترسی غیرفعال'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name='کاربر',
        on_delete=models.CASCADE,
        related_name='profile',
    )
    role = models.CharField('نقش', max_length=10, choices=Role.choices, default=Role.EMPLOYEE)
    status = models.CharField('وضعیت', max_length=10, choices=Status.choices, default=Status.PENDING)
    join_code = models.CharField('کد عضویت', max_length=CODE_LENGTH, unique=True, null=True, blank=True)
    position = models.CharField('سمت شغلی', max_length=80, blank=True)
    phone = models.CharField('شماره تماس', max_length=20, blank=True)
    note = models.TextField('یادداشت مدیر', blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='تأییدکننده',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_employees',
    )
    approved_at = models.DateTimeField('تاریخ تأیید', null=True, blank=True)
    created_at = models.DateTimeField('تاریخ ثبت‌نام', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین تغییر', auto_now=True)

    class Meta:
        verbose_name = 'پروفایل کاربر'
        verbose_name_plural = 'پروفایل‌های کاربران'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} — {self.get_role_display()}'

    # ----- کمک‌تابع‌های پرکاربرد -----
    @property
    def is_manager(self):
        return self.role == self.Role.MANAGER

    @property
    def is_employee(self):
        return self.role == self.Role.EMPLOYEE

    @property
    def is_active_member(self):
        return self.status == self.Status.ACTIVE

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

    def sync_with_role(self):
        """کد عضویت و وضعیت را با نقش فعلی هم‌راستا می‌کند.

        مدیر کد عضویت ندارد و همیشه فعال است؛ کارمند باید کد یکتا داشته باشد.
        """
        changed = []
        if self.is_manager:
            if self.join_code:
                self.join_code = None
                changed.append('join_code')
            if self.status != self.Status.ACTIVE:
                self.status = self.Status.ACTIVE
                changed.append('status')
        elif not self.join_code:
            self.join_code = generate_join_code()
            changed.append('join_code')
        return changed

    def approve(self, manager=None):
        from django.utils import timezone

        self.status = self.Status.ACTIVE
        self.approved_by = manager
        self.approved_at = timezone.now()
        self.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at'])
