# -*- coding: utf-8 -*-
"""ماژول تحلیل مکالمات — مقایسهٔ فایل صوتی مکالمهٔ فروشنده با کارتابل/وظیفهٔ او.

نتیجه توسط «AI Worker» لوکال (callaudit/worker.py) ساخته می‌شود:
faster-whisper (گفتار→متن) + تفکیک گوینده + Qwen4 روی llama-server (تحلیل).
"""
from django.conf import settings
from django.db import models

from companies.models import Company
from deals.models import Deal
from tasks.models import Task


class CallSession(models.Model):
    """یک مکالمهٔ صوتی: فایل + کارتابل/وظیفهٔ مرتبط + نتیجهٔ تحلیل."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'در صف تحلیل'
        PROCESSING = 'processing', 'در حال تحلیل'
        DONE = 'done', 'تحلیل شد'
        ERROR = 'error', 'خطا'

    class Verdict(models.TextChoices):
        MATCH = 'match', 'تطابق دارد'
        PARTIAL = 'partial', 'تطابق نسبی'
        MISMATCH = 'mismatch', 'عدم تطابق'
        UNKNOWN = 'unknown', 'نامشخص'

    tenant = models.ForeignKey(
        Company, verbose_name='شرکت', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='call_sessions', db_index=True,
    )
    title = models.CharField('عنوان مکالمه', max_length=160, blank=True)
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='فروشنده', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='call_sessions',
    )
    deal = models.ForeignKey(
        Deal, verbose_name='کارتابل مرتبط', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='call_sessions',
    )
    task = models.ForeignKey(
        Task, verbose_name='وظیفه مرتبط', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='call_sessions',
    )
    call_date = models.DateTimeField('تاریخ مکالمه', null=True, blank=True)
    audio = models.FileField('فایل صوتی', upload_to='calls/')
    status = models.CharField(
        'وضعیت', max_length=12, choices=Status.choices,
        default=Status.PENDING, db_index=True,
    )
    transcript = models.TextField('متن پیاده‌سازی‌شده', blank=True)
    segments = models.JSONField('قطعه‌های مکالمه', default=list, blank=True)
    analysis = models.TextField('گزارش تحلیل', blank=True)
    analysis_data = models.JSONField('نتایج ساخت‌یافته', default=dict, blank=True)
    verdict = models.CharField(
        'حکم تطابق', max_length=10, choices=Verdict.choices,
        default=Verdict.UNKNOWN, db_index=True,
    )
    context_snapshot = models.JSONField(
        'وضعیت کارتابل/وظیفه هنگام صف', default=dict, blank=True,
    )
    pipeline_info = models.JSONField('اطلاعات خط لوله', default=dict, blank=True)
    error_message = models.TextField('پیام خطا', blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='ثبت‌کننده', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_call_sessions',
    )
    created_at = models.DateTimeField('زمان ثبت', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین به‌روزرسانی', auto_now=True)

    class Meta:
        verbose_name = 'مکالمه'
        verbose_name_plural = 'مکالمه‌ها'
        ordering = ['-created_at']

    def __str__(self):
        return self.title or self.audio.name or f'مکالمهٔ #{self.pk}'

    def reset_for_retry(self):
        """اجرای دوباره: برگشت به صف و پاک‌کردن پیام خطا."""
        self.status = self.Status.PENDING
        self.error_message = ''
        self.save(update_fields=['status', 'error_message', 'updated_at'])

    @property
    def score_display(self):
        """امتیاز ۰–۱۰۰ به‌صورت رشته برای نمایش (خالی اگر موجود نباشد)."""
        try:
            s = int((self.analysis_data or {}).get('score'))
        except (TypeError, ValueError):
            return ''
        return str(max(0, min(100, s)))
