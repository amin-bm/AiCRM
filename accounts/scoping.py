"""سطح دسترسی: چه کسی چه چیزی می‌بیند و چه کاری می‌تواند بکند."""
from django.db.models import Q


def get_user_profile(user):
    """پروفایل کاربر را برمی‌گرداند و در صورت نبود می‌سازد (برای کاربران قدیمی)."""
    from .models import UserProfile, generate_join_code

    if user is None or not getattr(user, 'is_authenticated', False):
        return None
    profile, _ = UserProfile.objects.get_or_create(user=user)
    if profile.is_employee and not profile.join_code:
        profile.join_code = generate_join_code()
        profile.save(update_fields=['join_code', 'updated_at'])
    return profile


def is_manager(user):
    """مدیر = superuser یا کسی که نقشش «مدیر / صاحب شرکت» است."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'profile', None)
    if profile is None:
        profile = get_user_profile(user)
    return bool(profile and profile.is_manager)


def assignable_members():
    """کسانی که می‌توانند مسئول معامله یا وظیفه شوند: مدیران + کارمندای فعال."""
    from django.contrib.auth.models import User

    from .models import UserProfile

    manager_ids = list(
        UserProfile.objects.filter(role=UserProfile.Role.MANAGER).values_list('user_id', flat=True)
    )
    manager_ids += list(User.objects.filter(is_superuser=True).values_list('id', flat=True))
    employee_ids = list(
        UserProfile.objects.filter(
            role=UserProfile.Role.EMPLOYEE, status=UserProfile.Status.ACTIVE
        ).values_list('user_id', flat=True)
    )
    allowed = sorted(set(manager_ids) | set(employee_ids))
    return User.objects.filter(id__in=allowed, is_active=True).order_by('first_name', 'username')


def visible_deals(user):
    """مدیر همه کارتابل‌ها را می‌بیند؛ کارمند فقط کارتابل‌های خودش و بدون مسئول."""
    from deals.models import Deal

    qs = Deal.objects.all()
    if is_manager(user):
        return qs
    return qs.filter(Q(owner=user) | Q(owner__isnull=True))


def visible_tasks(user):
    """مدیر همه وظایف را می‌بیند؛ کارمند فقط وظایف خودش و بدون مسئول."""
    from tasks.models import Task

    qs = Task.objects.all()
    if is_manager(user):
        return qs
    return qs.filter(Q(assignee=user) | Q(assignee__isnull=True))


def can_manage_deal(user, deal):
    """کارمند فقط روی کارتابل خودش (یا بدون مسئول) حق تغییر دارد؛ مدیر همیشه."""
    return is_manager(user) or deal.owner_id in (None, getattr(user, 'id', None))


def can_manage_task(user, task):
    return is_manager(user) or task.assignee_id in (None, getattr(user, 'id', None))
