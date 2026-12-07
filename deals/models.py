from django.db import models

from companies.models import Company
from contacts.models import Contact


class Deal(models.Model):
    class Stage(models.TextChoices):
        LEAD = 'lead', 'سرنخ'
        CONTACTED = 'contacted', 'تماس اولیه'
        PROPOSAL = 'proposal', 'پیشنهاد قیمت'
        NEGOTIATION = 'negotiation', 'مذاکره'
        WON = 'won', 'موفق'
        LOST = 'lost', 'ناموفق'

    title = models.CharField('عنوان معامله', max_length=140)
    company = models.ForeignKey(
        Company,
        verbose_name='شرکت',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='deals',
    )
    contact = models.ForeignKey(
        Contact,
        verbose_name='مشتری مرتبط',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='deals',
    )
    value = models.PositiveIntegerField('مبلغ (تومان)', default=0)
    stage = models.CharField('مرحله', max_length=20, choices=Stage.choices, default=Stage.LEAD)
    expected_close = models.DateField('تاریخ بسته‌شدن مورد انتظار', null=True, blank=True)
    notes = models.TextField('یادداشت', blank=True)
    order = models.PositiveIntegerField('ترتیب در ستون', default=0)
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)

    class Meta:
        verbose_name = 'معامله'
        verbose_name_plural = 'معاملات'
        ordering = ['stage', 'order', '-created_at']

    def __str__(self):
        return self.title

    @property
    def is_open(self):
        return self.stage not in (self.Stage.WON, self.Stage.LOST)
