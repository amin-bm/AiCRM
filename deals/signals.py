from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Deal, DealScore


@receiver([post_save, post_delete], sender=DealScore)
def refresh_deal_final_score(sender, instance, **kwargs):
    """با هر تغییر در امتیازها، امتیاز نهایی کارتابل خودکار بازمحاسبه شود."""
    instance.deal.recalculate_final_score()


@receiver(post_save, sender=Deal)
def refresh_score_on_stage_change(sender, instance, **kwargs):
    """وقتی کارتابل جابه‌جا شد (مثلاً به «موفق/ناموفق» رفت) امتیاز کل فرایند به‌روز شود.

    از ``update()`` استفاده می‌شود تا سیگنال دوباره اجرا نشود (بدون حلقه).
    """
    instance.recalculate_final_score()
