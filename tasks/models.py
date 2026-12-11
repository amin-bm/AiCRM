from django.conf import settings
from django.db import models

from companies.models import Company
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
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='مسئول انجام',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_tasks',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='سفارش‌دهنده',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_tasks',
    )
    # شرکت مالک وظیفه (تنانت): همان مکانیزم سوییچ شرکتِ هدر.
    tenant = models.ForeignKey(
        Company,
        verbose_name='شرکت مالک (تنانت)',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='tenant_tasks',
        db_index=True,
        help_text='شرکتی که این وظیفه متعلق به آن است؛ خالی بودن یعنی استخر مشترک.',
    )
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)

    class Meta:
        verbose_name = 'وظیفه'
        verbose_name_plural = 'وظایف'
        ordering = ['-done', 'due_date']

    def __str__(self):
        return self.title

    @property
    def is_overdue(self):
        from django.utils import timezone

        return bool(self.due_date and not self.done and self.due_date < timezone.localdate())


class TaskComment(models.Model):
    """نظر/یادداشت مدیر یا همکار روی یک وظیفه."""

    task = models.ForeignKey(
        Task, verbose_name='وظیفه', on_delete=models.CASCADE, related_name='comments'
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='نویسنده',
        on_delete=models.CASCADE,
        related_name='task_comments',
    )
    body = models.TextField('متن نظر')
    created_at = models.DateTimeField('تاریخ', auto_now_add=True)

    class Meta:
        verbose_name = 'نظر روی وظیفه'
        verbose_name_plural = 'نظرات وظایف'
        ordering = ['created_at']

    def __str__(self):
        return f'نظر {self.author} روی {self.task_id}'
