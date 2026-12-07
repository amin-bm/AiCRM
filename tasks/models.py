from django.db import models

from contacts.models import Contact
from deals.models import Deal


class Task(models.Model):
    class Priority(models.TextChoices):
        LOW = 'low', 'کم'
        MEDIUM = 'medium', 'متوسط'
        HIGH = 'high', 'زیاد'

    title = models.CharField('عنوان وظیفه', max_length=160)
    due_date = models.DateField('سررسید', null=True, blank=True)
    priority = models.CharField(
        'اولویت', max_length=10, choices=Priority.choices, default=Priority.MEDIUM
    )
    done = models.BooleanField('انجام شده', default=False)
    contact = models.ForeignKey(
        Contact,
        verbose_name='مرتبط با مشتری',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='tasks',
    )
    deal = models.ForeignKey(
        Deal,
        verbose_name='مرتبط با معامله',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='tasks',
    )
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)

    class Meta:
        verbose_name = 'وظیفه'
        verbose_name_plural = 'وظایف'
        ordering = ['-done', 'due_date']

    def __str__(self):
        return self.title
