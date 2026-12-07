from django.db import models
from django.db.models import Sum


class Company(models.Model):
    name = models.CharField('نام شرکت', max_length=120)
    industry = models.CharField('صنعت', max_length=80, blank=True)
    city = models.CharField('شهر', max_length=60, blank=True)
    website = models.URLField('وب‌سایت', blank=True)
    description = models.TextField('توضیحات', blank=True)
    created_at = models.DateTimeField('تاریخ ثبت', auto_now_add=True)

    class Meta:
        verbose_name = 'شرکت'
        verbose_name_plural = 'شرکت‌ها'
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def contacts_count(self):
        return self.contacts.count()

    @property
    def deals_value(self):
        return self.deals.aggregate(total=Sum('value'))['total'] or 0
