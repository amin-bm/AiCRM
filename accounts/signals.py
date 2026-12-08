from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import UserProfile
from .models import generate_join_code


@receiver(post_save, sender=User)
def ensure_profile(sender, instance, created, **kwargs):
    """برای هر کاربر یک پروفایل می‌سازد و در صورت نیاز کد عضویت می‌دهد."""
    profile, _ = UserProfile.objects.get_or_create(user=instance)
    changed = False

    # مدیرکل (superuser) همیشه مدیر و فعال است.
    if instance.is_superuser and not profile.is_manager:
        profile.role = UserProfile.Role.MANAGER
        profile.status = UserProfile.Status.ACTIVE
        changed = True

    if created:
        if profile.is_manager:
            # مدیر کد عضویت نمی‌خواهد؛ خودش صاحب تیم است.
            if profile.join_code:
                profile.join_code = None
                changed = True
            if profile.status != UserProfile.Status.ACTIVE:
                profile.status = UserProfile.Status.ACTIVE
                changed = True
        elif not profile.join_code:
            profile.join_code = generate_join_code()
            changed = True

    if changed:
        profile.save()
