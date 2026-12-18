# -*- coding: utf-8 -*-
"""تنظیمات انبارداری: انبارها و دسترسی انبارداران (پنل مستقل انبار).

هر دو صفحه پشت مجوز هستند: ``warehouse.manage`` برای انبارها و
``staff.manage`` برای دسترسی‌ها. این تنها مسیری است که یک انباردار می‌تواند
از طریقش «انبار اول» را بسازد؛ بقیهٔ صفحات انبارداری بدون انبار قفل‌اند.
"""
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import CompanyMember
from ledger.models import Account

from .access import user_can
from .models import (
    StockBalance,
    Warehouse,
    WarehouseDoc,
    WarehouseStaff,
)
from .views import _company, _ctx

PERM_WAREHOUSE = 'warehouse.manage'
PERM_STAFF = 'staff.manage'


def _gate(request, perm):
    """شرکت + مجوز؛ در صورت نداشتن مجوز ۴۰۳ (هرگز فقط مخفی‌سازی در UI)."""
    company = _company(request)
    if company is None:
        raise PermissionDenied('شرکتی برای شما تعیین نشده است.')
    if not user_can(request.user, company, perm):
        raise PermissionDenied('شما مجوز مدیریت این بخش را ندارید.')
    return company


def _clean(value):
    return (value or '').strip()


# ----------------------------------------------------------------- انبارها
def warehouse_list(request):
    """فهرست انبارها + ساخت انبار جدید (یک صفحه، دو حالت GET/POST).

    فرمِ «افزودن» داخل همین صفحه به همین مسیر POST می‌کند؛ اگر GET و POST
    اینجا تفکیک نشود، POST بی‌صدا صفحه را دوباره رندر می‌کند و انباری
    ساخته نمی‌شود (باگِ بی‌صدایی که تست‌ها گرفتش).
    """
    if request.method == 'POST':
        return warehouse_create(request)
    company = _gate(request, PERM_WAREHOUSE)
    warehouses = Warehouse.objects.filter(company=company)
    stats = {
        row['warehouse_id']: row
        for row in StockBalance.objects.filter(company=company)
        .values('warehouse_id')
        .annotate(items=Count('id', distinct=True),
                  qty=Sum('qty'), value=Sum('value'))
    }
    rows = []
    for w in warehouses:
        s = stats.get(w.pk) or {}
        rows.append({
            'obj': w,
            'items': s.get('items') or 0,
            'qty': s.get('qty') or Decimal('0'),
            'value': s.get('value') or Decimal('0'),
            'staff_count': w.staff.filter(is_active=True).count(),
            'doc_count': WarehouseDoc.objects.filter(
                company=company, warehouse=w).exclude(
                status=WarehouseDoc.Status.DRAFT).count(),
            'draft_count': WarehouseDoc.objects.filter(
                company=company, warehouse=w, status=WarehouseDoc.Status.DRAFT).count(),
        })
    accounts = Account.objects.filter(company=company).order_by('code')
    ctx = _ctx(request, company, 'setup', page_title='انبارها',
               can_value=user_can(request.user, company, 'stock.value'))
    ctx.update(rows=rows, accounts=accounts, edit=None,
               can_staff=user_can(request.user, company, PERM_STAFF))
    return render(request, 'inventory/setup_warehouses.html', ctx)


@require_POST
def warehouse_create(request):
    """ساخت انبار؛ اولین انبار خودکار «اصلی» می‌شود (Constraint یک انبار اصلی)."""
    company = _gate(request, PERM_WAREHOUSE)
    name = _clean(request.POST.get('name'))
    if not name:
        messages.error(request, 'نام انبار الزامی است.')
        return redirect('inventory:setup-warehouses')
    if Warehouse.objects.filter(company=company, name=name).exists():
        messages.error(request, 'انباری با همین نام در این شرکت وجود دارد.')
        return redirect('inventory:setup-warehouses')
    with transaction.atomic():
        has_main = Warehouse.objects.filter(company=company, is_main=True).exists()
        want_main = request.POST.get('is_main') == 'on' or not has_main
        if want_main:
            # اول اصلیِ قبلی را بردارید، بعد بسازید: UniqueConstraint روی
            # (company, is_main=True) یعنی برعکسش IntegrityError می‌دهد.
            Warehouse.objects.filter(company=company, is_main=True).update(is_main=False)
        warehouse = Warehouse.objects.create(
            company=company, name=name,
            address=_clean(request.POST.get('address')),
            account=_account(request, company),
            is_active=request.POST.get('is_active', 'on') == 'on',
            is_main=want_main)
    messages.success(request, f'انبار «{warehouse.name}» ثبت شد.')
    return redirect('inventory:setup-warehouses')


def _account(request, company):
    pk = request.POST.get('account') or None
    if not pk:
        return None
    return Account.objects.filter(company=company, pk=pk).first()


@require_POST
def warehouse_edit(request, pk):
    """ویرایش انبار: نام، نشانی، حساب موجودی، اصلی/فعال بودن.

    قوانین ایمنی: نام تکراری ممنوع؛ «انبار اصلی» نمی‌تواند غیرفعال شود؛
    انباری که تراکنش دارد قابل غیرفعال‌سازی نیست (تاریخچه نباید گم شود).
    """
    company = _gate(request, PERM_WAREHOUSE)
    warehouse = get_object_or_404(Warehouse.objects.filter(company=company), pk=pk)
    name = _clean(request.POST.get('name')) or warehouse.name
    if Warehouse.objects.filter(company=company, name=name).exclude(pk=warehouse.pk).exists():
        messages.error(request, 'انباری با همین نام در این شرکت وجود دارد.')
        return redirect('inventory:setup-warehouses')
    active = request.POST.get('is_active') == 'on'
    has_move = StockBalance.objects.filter(company=company, warehouse=warehouse).exists()
    if not active and warehouse.is_main and has_move:
        messages.error(request,
                       'انبار اصلی را نمی‌توان غیرفعال کرد؛ ابتدا انبار اصلی دیگری تعیین کنید.')
        return redirect('inventory:setup-warehouses')
    if not active and has_move:
        messages.error(request,
                       'این انبار تراکنش/مانده دارد و قابل غیرفعال‌سازی نیست؛ '
                       'می‌توانید انبار جدید بسازید و موجودی را منتقل کنید.')
        return redirect('inventory:setup-warehouses')
    warehouse.name = name
    warehouse.address = _clean(request.POST.get('address'))
    warehouse.account = _account(request, company) or warehouse.account
    warehouse.is_active = active
    warehouse.is_main = request.POST.get('is_main') == 'on'
    if warehouse.is_main:
        # اول بقیه را «غیراصلی» کنید؛ وگرنه موقع save() با Constraint
        # (company, is_main=True) IntegrityError می‌گیرید (۵۰۰ بی‌صدا).
        with transaction.atomic():
            Warehouse.objects.filter(company=company, is_main=True).exclude(
                pk=warehouse.pk).update(is_main=False)
            warehouse.save()
        messages.success(request, 'انبار به‌روزرسانی شد و «اصلی» تعیین گردید.')
    else:
        warehouse.save()
        messages.success(request, 'انبار به‌روزرسانی شد.')
    return redirect('inventory:setup-warehouses')


# ------------------------------------------------------- دسترسی انبارداران
def staff_list(request):
    """چه کسی به کدام انبارها دسترسی دارد + افزودن دسترسی تازه.

    مثل انبارها: یک مسیر، دو حالت. POST = ثبت دسترسی تازه (staff_create).
    """
    if request.method == 'POST':
        return staff_create(request)
    company = _gate(request, PERM_STAFF)
    warehouses = Warehouse.objects.filter(company=company).order_by('name')
    taken = set(WarehouseStaff.objects.filter(company=company)
                .values_list('user_id', flat=True))
    candidates = (
        CompanyMember.objects.filter(company=company, status='active')
        .exclude(user_id__in=taken).select_related('user').order_by('user__username')
    )
    rows = (
        WarehouseStaff.objects.filter(company=company)
        .select_related('user').prefetch_related('warehouses').order_by('user__username')
    )
    ctx = _ctx(request, company, 'setup', page_title='دسترسی انبارداران')
    ctx.update(rows=rows, candidates=candidates, warehouses_all=warehouses,
               can_warehouse=user_can(request.user, company, PERM_WAREHOUSE))
    return render(request, 'inventory/setup_staff.html', ctx)


@require_POST
def staff_create(request):
    """دادن دسترسی انبارداری به یک عضوِ فعالِ شرکت (چند انبار، حداکثر یک مسئول)."""
    company = _gate(request, PERM_STAFF)
    member = CompanyMember.objects.filter(
        company=company, status='active', user__pk=request.POST.get('user') or 0
    ).select_related('user').first()
    if member is None:
        messages.error(request, 'کاربر انتخاب‌شده عضو فعال این شرکت نیست.')
        return redirect('inventory:setup-staff')
    if WarehouseStaff.objects.filter(company=company, user=member.user).exists():
        messages.error(request, 'برای این کاربر دسترسی ثبت شده است.')
        return redirect('inventory:setup-staff')
    picked = _picked_warehouses(request, company)
    if not picked:
        messages.error(request, 'حداقل یک انبار را انتخاب کنید.')
        return redirect('inventory:setup-staff')
    is_main = request.POST.get('is_main') == 'on'
    with transaction.atomic():
        row = WarehouseStaff.objects.create(
            user=member.user, company=company, is_main=is_main,
            is_active=request.POST.get('is_active', 'on') == 'on')
        row.warehouses.set(picked)
    messages.success(request, f'دسترسی {member.user.get_username()} ثبت شد.')
    return redirect('inventory:setup-staff')


def _picked_warehouses(request, company):
    """انبارهای انتخاب‌شده، فقط از انبارهای همان شرکت (بند بین‌شرکتی بسته است)."""
    allowed = set(Warehouse.objects.filter(company=company).values_list('pk', flat=True))
    pks = [int(p) for p in request.POST.getlist('warehouses') if p and p.isdigit()]
    return list(Warehouse.objects.filter(company=company, pk__in=set(pks)))


@require_POST
def staff_edit(request, pk):
    """تغییر انبارهای مجاز / مسئولیت / فعال‌بودن یک دسترسی.

    جلوی قفل‌شدن خودی گرفته می‌شود: کاربر نمی‌تواند دسترسی خودش را
    حذف یا غیرفعال کند (وگرنه تا پشتیبانی فنی بی‌پنل می‌ماند).
    """
    company = _gate(request, PERM_STAFF)
    row = get_object_or_404(WarehouseStaff.objects.filter(company=company), pk=pk)
    if row.user_id == request.user.pk:
        messages.error(request,
                       'دسترسی خودتان را تغییر ندهید؛ از یک مدیر دیگر بخواهید '
                       'یا دسترسی جدید بسازید.')
        return redirect('inventory:setup-staff')
    picked = _picked_warehouses(request, company)
    if not picked:
        messages.error(request, 'حداقل یک انبار را انتخاب کنید.')
        return redirect('inventory:setup-staff')
    active = request.POST.get('is_active') == 'on'
    row.warehouses.set(picked)
    row.is_main = request.POST.get('is_main') == 'on'
    row.is_active = active
    row.save()
    messages.success(request, f'دسترسی {row.user.get_username()} به‌روزرسانی شد.')
    return redirect('inventory:setup-staff')
