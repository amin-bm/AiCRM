from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models

from companies.models import Company
from contacts.models import Contact

# مراحلی که معامله در آن‌ها «تمام» شده محسوب می‌شود.
FINAL_STAGES = ['won', 'lost']
SCORE_SCALE = 10  # امتیاز هر مرحله از ۱ تا ۱۰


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
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='فروشنده مسئول',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='owned_deals',
    )
    # شرکت مالک داده (تنانت): با «سوییچ شرکت» در هدر، فقط کارتابل‌های همین
    # شرکت (به‌علاوهٔ استخر مشترکِ بدون تنانت) دیده و پیش برده می‌شوند.
    tenant = models.ForeignKey(
        Company,
        verbose_name='شرکت مالک (تنانت)',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='tenant_deals',
        db_index=True,
        help_text='شرکتی که این کارتابل متعلق به آن است؛ خالی بودن یعنی استخر مشترک.',
    )
    value = models.PositiveIntegerField('مبلغ (تومان)', default=0)
    stage = models.CharField('مرحله', max_length=20, choices=Stage.choices, default=Stage.LEAD)
    expected_close = models.DateField('تاریخ بسته‌شدن مورد انتظار', null=True, blank=True)
    notes = models.TextField('یادداشت', blank=True)
    order = models.PositiveIntegerField('ترتیب در ستون', default=0)
    final_score = models.DecimalField(
        'امتیاز نهایی فرایند', max_digits=4, decimal_places=1, null=True, blank=True,
        help_text='به‌صورت خودکار از میانگین امتیازهای مراحل محاسبه می‌شود.',
    )
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)

    class Meta:
        verbose_name = 'معامله'
        verbose_name_plural = 'معاملات'
        ordering = ['stage', 'order', '-created_at']

    def __str__(self):
        return self.title

    # ----- امتیازدهی -----
    @property
    def is_final(self):
        return self.stage in FINAL_STAGES

    @property
    def scored_stages(self):
        """امتیازهای ثبت‌شده به ترتیب مراحل معامله."""
        order = {key: i for i, (key, _label) in enumerate(self.Stage.choices)}
        return sorted(self.scores.all(), key=lambda s: order.get(s.stage, 99))

    @property
    def process_score(self):
        """میانگین امتیازهای ثبت‌شده تا این لحظه (بدون در نظر گرفتن پایان یافتن فرایند)."""
        scores = [s.score for s in self.scores.all()]
        if not scores:
            return None
        return Decimal(sum(scores)).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)

    @property
    def score_progress(self):
        """درصد مراحل امتیاز‌داده‌شده از کل مراحل طی‌شده."""
        return len(self.scores.all())

    def recalculate_final_score(self, save=True):
        """وقتی کارتابل به انتها می‌رسد، کل فرایند به یک امتیاز خودکار خلاصه می‌شود."""
        if not self.is_final:
            if save and self.final_score is not None:
                self.final_score = None
                Deal.objects.filter(pk=self.pk).update(final_score=None)
            return None

        scores = list(self.scores.values_list('score', flat=True))
        if not scores:
            value = None
        else:
            value = (Decimal(sum(scores)) / Decimal(len(scores))).quantize(
                Decimal('0.1'), rounding=ROUND_HALF_UP
            )
        self.final_score = value
        if save:
            Deal.objects.filter(pk=self.pk).update(final_score=value)
        return value


class DealScore(models.Model):
    """امتیاز مدیر به یک کارتابل در یک مرحله از فرایند."""

    deal = models.ForeignKey(Deal, verbose_name='کارتابل', on_delete=models.CASCADE, related_name='scores')
    stage = models.CharField('مرحله', max_length=20, choices=Deal.Stage.choices)
    score = models.PositiveSmallIntegerField('امتیاز (۱ تا ۱۰)')
    note = models.TextField('یادداشت مدیر', blank=True)
    scored_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='امتیازدهنده',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='given_scores',
    )
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)
    updated_at = models.DateTimeField('آخرین تغییر', auto_now=True)

    class Meta:
        verbose_name = 'امتیاز مرحله'
        verbose_name_plural = 'امتیازهای مراحل'
        ordering = ['deal', 'stage']
        constraints = [
            models.UniqueConstraint(fields=['deal', 'stage'], name='unique_score_per_stage'),
        ]
        indexes = [models.Index(fields=['deal', 'stage'])]

    def __str__(self):
        return f'{self.deal.title} — {self.get_stage_display()}: {self.score}'

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.score is not None and not 1 <= self.score <= SCORE_SCALE:
            raise ValidationError({'score': f'امتیاز باید بین ۱ تا {SCORE_SCALE} باشد.'})
