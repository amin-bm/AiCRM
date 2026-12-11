# -*- coding: utf-8 -*-
"""منطق تفکیک داده بین شرکت‌ها — همه در یک جا.

قاعدهٔ کلی: هر کوئری «در بستر شرکت فعال» پاسخ می‌دهد. شرکت فعال را میدل‌ور
روی ``request.active_company`` می‌گذارد (از سوییچر هدر/session می‌آید).

- سوپرکاربر: بدون محدودیت (همهٔ شرکت‌ها، شامل ردیف‌های بدون تنانت).
- isolation سخت: کاربر عادی فقط ردیف‌هایی را می‌بیند که ``tenant`` آن‌ها دقیقاً
  «شرکت فعال» است. ردیف بدون تنانت (دادهٔ قدیمی/سوپرکاربر) فقط سوپرکاربر می‌بیند.
- نقش/وضعیت «به‌ازای شرکت» است: یک کاربر می‌تواند در شرکت A مدیر و در B کارمند باشد.
"""
from django.contrib.auth.models import User
from django.db.models import Q

from .models import CompanyMember, Role, Status, UserProfile, generate_join_code


def get_user_profile(user):
    """پروفایل را تضمین می‌کند و در صورت نیاز کد اختصاصی می‌سازد."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return None
    profile, _ = UserProfile.objects.get_or_create(user=user)
    if not profile.join_code and not user.is_superuser:
        profile.join_code = generate_join_code()
        profile.save(update_fields=['join_code', 'updated_at'])
    return profile


def memberships(user):
    """همهٔ عضویت‌های کاربر در شرکت‌های مختلف."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return CompanyMember.objects.none()
    return user.memberships.select_related('company').all()


def active_memberships(user):
    if user is None or not getattr(user, 'is_authenticated', False):
        return CompanyMember.objects.none()
    return user.memberships.filter(status=Status.ACTIVE).select_related('company')


def is_manager(user, company=None):
    """آیا کاربر مدیر است؟

    با ``company``: مدیرِ همان شرکت (عضویت فعال با نقش manager).
    بدون آن: مدیرِ هر شرکتی که عضو است (برای نمایش لینک پنل).
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    qs = user.memberships.filter(status=Status.ACTIVE, role=Role.MANAGER)
    if company is not None:
        qs = qs.filter(company=company)
    return qs.exists()


# ----- لیست‌های پنل/داشبورد (در بستر شرکت) -----
def scoped_members(company):
    """اعضای تیم شرکت جاری؛ company=None یعنی همه (سوپرکاربر)."""
    qs = CompanyMember.objects.select_related('user', 'company', 'approved_by')
    if company is not None:
        qs = qs.filter(company=company)
    return qs


def scoped_deals(company):
    """کارتابل‌های شرکت جاری (isolation سخت؛ بی‌تنانت فقط برای سوپرکاربر)."""
    from deals.models import Deal

    qs = Deal.objects.all()
    if company is None:
        return qs
    return qs.filter(tenant=company)


def scoped_tasks(company):
    """وظایف شرکت جاری (isolation سخت)."""
    from tasks.models import Task

    qs = Task.objects.all()
    if company is None:
        return qs
    return qs.filter(tenant=company)


def scoped_contacts(company):
    """مشتریان (Contact) شرکت جاری."""
    from contacts.models import Contact

    qs = Contact.objects.all()
    if company is None:
        return qs
    return qs.filter(tenant=company)


def scoped_customer_companies(company):
    """«شرکت‌های مشتری» شرکت جاری.

    خودِ سازمان‌های کاربر (دارای عضویت) در این فهرست نمی‌آیند: آن‌ها tenant=NULL
    دارند و فقط سوپرکاربر همهٔ ردیف‌ها را می‌بیند (حریم خصوصی سازمان‌ها).
    """
    from companies.models import Company

    qs = Company.objects.all()
    if company is None:
        return qs
    return qs.filter(tenant=company)


def scoped_choice_qs(qs, company, instance_id=None):
    """Queryset فیلدهای کشویی فرم‌ها: ردیف‌های شرکت جاری.

    هنگام ویرایش، ردیفِ انتخاب‌شدهِ فعلی همان رکورد هم نگه داشته می‌شود تا
    validation فرمِ موجودِ قدیمی (مثلاً شرکتِ خودِ سازمان) رد نشود.
    """
    if company is None:
        return qs
    if instance_id is not None:
        return qs.filter(Q(pk=instance_id) | Q(tenant=company))
    return qs.filter(tenant=company)


def assignable_members(company=None):
    """کاربرانی که می‌توان کارتابل/وظیفه را به آن‌ها سپرد (اعضای فعال شرکت)."""
    qs = CompanyMember.objects.filter(status=Status.ACTIVE)
    if company is not None:
        qs = qs.filter(company=company)
    user_ids = list(qs.values_list('user_id', flat=True))
    users = User.objects.filter(id__in=user_ids, is_active=True)
    if company is None:
        # بدون بستر شرکت (سوپرکاربر): همهٔ اعضا + سوپرکاربران
        users = User.objects.filter(Q(id__in=user_ids) | Q(is_superuser=True), is_active=True)
    return users.distinct().order_by('first_name', 'username')


# ----- دید کارمند -----
def visible_deals(user, company=None):
    """کارتابل‌هایی که کاربر در بستر شرکت جاری می‌بیند.

    مدیر: همهٔ کارتابل‌های شرکت جاری. کارمند: کارتابل‌های شرکت جاری که به خودش
    سپرده شده‌اند یا «بدون مسئول» (استخر داخلی همان شرکت).
    """
    from deals.models import Deal

    if user is None or not getattr(user, 'is_authenticated', False):
        return Deal.objects.none()
    if user.is_superuser:
        return Deal.objects.all()
    if is_manager(user, company):
        return scoped_deals(company)
    qs = Deal.objects.all()
    mine = Q(owner=user) | Q(owner__isnull=True)
    if company is not None:
        return qs.filter(tenant=company).filter(mine).distinct()
    return qs.filter(mine).distinct()


def visible_tasks(user, company=None):
    """وظایف قابل دید کاربر در بستر شرکت جاری (همان قاعدهٔ visible_deals)."""
    from tasks.models import Task

    if user is None or not getattr(user, 'is_authenticated', False):
        return Task.objects.none()
    if user.is_superuser:
        return Task.objects.all()
    if is_manager(user, company):
        return scoped_tasks(company)
    qs = Task.objects.all()
    mine = Q(assignee=user) | Q(assignee__isnull=True)
    if company is not None:
        return qs.filter(tenant=company).filter(mine).distinct()
    return qs.filter(mine).distinct()


# ----- گاردهای دسترسی -----
def can_manage_member(user, member, company=None):
    """حق مدیریت یک عضویت: سوپرکاربر، یا مدیرِ فعالِ همان شرکت."""
    if user is None or not getattr(user, 'is_authenticated', False) or member is None:
        return False
    if user.is_superuser:
        return True
    if company is not None and member.company_id != company.pk:
        return False
    return user.memberships.filter(
        company=member.company_id, status=Status.ACTIVE, role=Role.MANAGER).exists()


def can_manage_deal(user, deal, company=None):
    """حق ویرایش/انتقال کارتابل: مدیر همان شرکت یا فروشندهٔ خودش.

    کاربر عادی فقط ردیف‌هایی را مدیریت می‌کند که tenant آن‌ها دقیقاً شرکت جاری
    است (ردیف بی‌تنانت → فقط سوپرکاربر).
    """
    if user is None or not getattr(user, 'is_authenticated', False) or deal is None:
        return False
    if user.is_superuser:
        return True
    if company is not None and deal.tenant_id != company.pk:
        return False
    if is_manager(user, company):
        return True
    return deal.owner_id in (None, user.pk)


def can_manage_task(user, task, company=None):
    """حق ویرایش/انتقال وظیفه: مدیر همان شرکت یا مسئول خودش (isolation سخت)."""
    if user is None or not getattr(user, 'is_authenticated', False) or task is None:
        return False
    if user.is_superuser:
        return True
    if company is not None and task.tenant_id != company.pk:
        return False
    if is_manager(user, company):
        return True
    return task.assignee_id in (None, user.pk)
