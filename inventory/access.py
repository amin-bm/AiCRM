# -*- coding: utf-8 -*-
"""لایهٔ دسترسی ماژول انبارداری: مجوزها + «محدودهٔ انبار» هر انباردار.

قواعد:
- منبع حقیقتِ «کدام انباردار به کدام انبار» جدول ``WarehouseStaff`` است.
- کاربر ویژه (پنل جنگو) = دسترسی به همهٔ انبارها/شرکت‌ها.
- مجوزهای عملیاتی (``doc.approve`` و…) از همان RBAC حسابداری
  (``AccountRole``/``MemberAccess`` در اپ ``ledger``) خوانده می‌شوند تا یک شرکت
  یک سیستم نقش داشته باشد؛ فقط «کاتالوگ» مجوزهای انبار اینجا تعریف می‌شود.
- هر View/Service باید سمت سرور با ``ensure_warehouse_access`` چک کند؛
  مخفی‌کردن منو در UI هرگز مجوز نیست.
"""
from functools import wraps

from django.core.exceptions import PermissionDenied

from .models import Warehouse, WarehouseStaff

# --- کاتالوگ مجوزهای انبارداری (کد مجوز: <ماژول>.<عمل>) ---------------------
MODULES = [
    'doc',        # رسید / حواله
    'transfer',   # انتقال بین انبارها
    'count',      # شمارش موجودی
    'movement',   # گردش کالا / تراکنش‌ها
    'stock',      # موجودی و ارزش ریالی
    'report',     # گزارش‌های انبار
    'warehouse',  # تعریف انبار و کالا
    'staff',      # انبارداران و سهم انبار هر انباردار
]

ACTIONS = ['view', 'create', 'edit', 'approve', 'cancel', 'delete', 'export']

SPECIAL_ACTIONS = [
    'doc.approve',      # تأیید رسید/حواله (ثبت موجودی)
    'doc.cancel',       # ابطال سند تأییدشده (تراکنش برعکس)
    'transfer.create',  # انتقال کالا
    'count.apply',      # تطبیق شمارش (تولید تعدیل)
    'stock.value',      # دیدن ارزش ریالی موجودی
    'warehouse.manage', # ساخت/ویرایش انبار
    'staff.manage',     # تعیین انباردارها
]

# نقش‌های پیش‌فرض انبارداری (یک شرکت می‌تواند چند انباردار داشته باشد)
DEFAULT_ROLES = [
    ('انباردار', [
        'doc.view', 'doc.create', 'transfer.view', 'transfer.create',
        'count.view', 'count.create', 'movement.view', 'stock.view',
        'report.view',
    ]),
    ('مسئول انبار', [
        'doc.view', 'doc.create', 'doc.edit', 'doc.approve', 'doc.cancel',
        'transfer.view', 'transfer.create', 'count.view', 'count.create',
        'count.apply', 'movement.view', 'stock.view', 'stock.value',
        'report.view', 'report.export',
    ]),
]


def staff_row(user, company):
    """سطر ``WarehouseStaff`` کاربر در یک شرکت؛ ``None`` = بدون دسترسی.

    ``WarehouseStaff`` یک سطر به‌ازای هر (کاربر، شرکت) دارد و انبارهای مجاز
    در M2M ``warehouses`` آن ذخیره می‌شوند (چند انبار برای هر انباردار).
    """
    if user.is_superuser:
        return None
    return (WarehouseStaff.objects
            .prefetch_related('warehouses')
            .filter(user=user, company=company, is_active=True)
            .first())


# نام قدیمی/سازگار: سطر دسترسی یا None
staff_of = staff_row


def warehouse_ids(user, company):
    """شناسهٔ انبارهای مجاز کاربر؛ ``None`` یعنی «همه» (کاربر ویژه).

    نبودِ سطر ``WarehouseStaff`` (یا ``is_active=False``) = لیست خالی =
    دسترسی به هیچ انباری در پنل انبارداری.
    """
    if user.is_superuser:
        return None
    row = staff_row(user, company)
    if row is None:
        return []
    return list(row.warehouses.values_list('id', flat=True))


def user_can_warehouse(user, company, warehouse):
    """بررسی نرم دسترسی (بدون پرتاب استثنا).

    کاربر ویژه همیشه ``True``؛ در غیر این صورت membership در
    ``WarehouseStaff`` بررسی می‌شود.
    """
    ids = warehouse_ids(user, company)
    if ids is None:
        return True
    return warehouse is not None and warehouse.id in ids


def default_role_permissions(name):
    """لیست مجوزهای یک نقش پیش‌فرض انبارداری («انباردار»/«مسئول انبار»)."""
    return list(dict(DEFAULT_ROLES).get(name, []))


def require_warehouse(*, warehouse_key='warehouse', company_key='company'):
    """Decorator: انبار را از kwargs/body می‌خواند و دسترسی را سمت سرور چک می‌کند.

    مخفی‌کردن منو در UI هرگز مجوز نیست؛ هر View باید همین‌جا (یا با
    ``ensure_warehouse_access``) چک شود.
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            company = kwargs.get(company_key)
            if company is None:
                raise PermissionDenied('شناسهٔ شرکت در پارامترهای view پیدا نشد.')
            warehouse = kwargs.get(warehouse_key)
            if warehouse is None or getattr(warehouse, 'pk', None) is None:
                wh_id = (kwargs.get('warehouse_id')
                         or request.POST.get('warehouse')
                         or request.GET.get('warehouse'))
                if not wh_id:
                    raise PermissionDenied('انبار مشخص نشده است.')
                warehouse = Warehouse.objects.filter(
                    id=wh_id, company_id=company.pk).first()
                if warehouse is None:
                    raise PermissionDenied('انبار یافت نشد.')
            ensure_warehouse_access(request.user, company, warehouse)
            kwargs[warehouse_key] = warehouse
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator


def accessible_warehouses(user, company):
    """Queryset انبارهایی که کاربر می‌بیند (کاربر ویژه = همهٔ انبارهای شرکت)."""
    qs = Warehouse.objects.filter(company=company, is_active=True)
    ids = warehouse_ids(user, company)
    if ids is None:
        return qs
    return qs.filter(id__in=ids)


def ensure_warehouse_access(user, company, warehouse):
    """مجوز دسترسی به یک انبار را تضمین می‌کند؛ در غیر این صورت 403."""
    if warehouse is None or warehouse.company_id != company.id:
        raise PermissionDenied('انبار متعلق به این شرکت نیست.')
    ids = warehouse_ids(user, company)
    if ids is not None and warehouse.id not in ids:
        raise PermissionDenied(
            f'شما به انبار «{warehouse.name}» دسترسی ندارید.')
    return warehouse


def user_can(user, company, perm):
    """آیا کاربر این مجوز انبار را در این شرکت دارد؟ (RBAC مشترک با حسابداری.)"""
    from ledger.services.access import user_can as ledger_can
    return ledger_can(user, company, perm)


def require_perm(perm):
    """Decorator: مجوز را روی ``company`` (از kwargs) چک می‌کند."""
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            company = kwargs.get('company') or kwargs.get('company_obj')
            if company is None:
                raise PermissionDenied('شناسهٔ شرکت در پارامترهای view پیدا نشد.')
            if not user_can(request.user, company, perm):
                raise PermissionDenied('شما مجوز این عملیات را ندارید.')
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator
