from django.db import models

from companies.models import Company


class Contact(models.Model):
    first_name = models.CharField('نام', max_length=60)
    last_name = models.CharField('نام خانوادگی', max_length=60, blank=True)
    position = models.CharField('سمت شغلی', max_length=80, blank=True)
    email = models.EmailField('ایمیل', blank=True)
    phone = models.CharField('تلفن', max_length=25, blank=True)
    company = models.ForeignKey(
        Company,
        verbose_name='شرکت',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='contacts',
    )
    # شرکت مالک داده (تنانت): با «سوییچ شرکت» در هدر، فقط مشتریان همین
    # سازمان دیده و مدیریت می‌شوند. خالی = فقط سوپرکاربر می‌بیند.
    tenant = models.ForeignKey(
        Company,
        verbose_name='شرکت مالک (تنانت)',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='tenant_contacts',
        db_index=True,
        help_text='سازمانی که این مشتری را پیگیری می‌کند؛ خالی = فقط سوپرکاربر می‌بیند.',
    )
    notes = models.TextField('یادداشت', blank=True)
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)

    class Meta:
        verbose_name = 'مشتری'
        verbose_name_plural = 'مشتریان'
        ordering = ['-created_at']

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return f'{self.first_name} {self.last_name}'.strip()

    @property
    def initial(self):
        return (self.first_name[:1] or '؟').upper()
