# -*- coding: utf-8 -*-
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from accounts.decorators import manager_required
from accounts.scoping import assignable_members, scoped_deals, scoped_tasks

from . import services
from .forms import CallImportForm, CallUploadForm
from .models import CallSession


@manager_required
def panel_calls(request):
    """فهرست مکالمه‌ها + وضعیت AI Worker."""
    company = getattr(request, 'active_company', None)
    qs = CallSession.objects.select_related('member', 'deal', 'task')
    if not request.user.is_superuser:
        qs = qs.filter(tenant=company)

    status = request.GET.get('status', '')
    if status in dict(CallSession.Status.choices):
        qs = qs.filter(status=status)
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(title__icontains=q) | qs.filter(member__first_name__icontains=q) \
            | qs.filter(member__last_name__icontains=q) | qs.filter(deal__title__icontains=q)

    base = CallSession.objects.all() if request.user.is_superuser else CallSession.objects.filter(tenant=company)
    counts = {
        'total': base.count(),
        'pending': base.filter(status=CallSession.Status.PENDING).count(),
        'processing': base.filter(status=CallSession.Status.PROCESSING).count(),
        'done': base.filter(status=CallSession.Status.DONE).count(),
        'error': base.filter(status=CallSession.Status.ERROR).count(),
    }

    page_obj = Paginator(qs, 20).get_page(request.GET.get('page'))
    return render(request, 'panel/calls.html', {
        'active_page': 'calls',
        'page_obj': page_obj,
        'counts': counts,
        'worker': services.worker_status(),
        'q': q,
        'status': status,
    })


@manager_required
def call_upload(request):
    """آپلود فایل صوتی تازه و اتصال به کارتابل/وظیفه."""
    company = getattr(request, 'active_company', None)
    form = CallUploadForm(request.POST, request.FILES, company=company)
    if request.method == 'POST' and form.is_valid():
        call = CallSession(
            tenant=company,
            title=form.cleaned_data['title'],
            member=form.cleaned_data['member'],
            deal=form.cleaned_data['deal'],
            task=form.cleaned_data['task'],
            call_date=form.cleaned_data['call_date'],
            audio=form.cleaned_data['audio'],
            status=CallSession.Status.PENDING,
            created_by=request.user,
        )
        call.save()
        services.refresh_snapshot(call)
        msg = 'مکالمه ثبت شد و در صف تحلیل قرار گرفت.'
        if getattr(settings, 'CALLAUDIT_AUTO_START_WORKER', True):
            ok, wmsg = services.spawn_worker()
            msg += f' {wmsg}' if ok else ''
        messages.success(request, msg)
        return redirect('callaudit:detail', pk=call.pk)
    return render(request, 'panel/call_form.html', {
        'active_page': 'calls',
        'form': form,
        'mode': 'upload',
    })


@manager_required
def call_import(request):
    """اتصال فایل‌های صوتیِ موجود در پوشهٔ media/calls به کارتابل/وظیفه."""
    company = getattr(request, 'active_company', None)
    form = CallImportForm(request.POST or None, company=company)
    if request.method == 'POST' and form.is_valid():
        rel = form.cleaned_data['audio']
        call = CallSession(
            tenant=company,
            title=form.cleaned_data['title'],
            member=form.cleaned_data['member'],
            deal=form.cleaned_data['deal'],
            task=form.cleaned_data['task'],
            call_date=form.cleaned_data['call_date'],
            status=CallSession.Status.PENDING,
            created_by=request.user,
        )
        call.audio.name = rel
        call.save()
        services.refresh_snapshot(call)
        msg = 'مکالمه از پوشه به سیستم اضافه شد و در صف تحلیل قرار گرفت.'
        if getattr(settings, 'CALLAUDIT_AUTO_START_WORKER', True):
            ok, wmsg = services.spawn_worker()
            msg += f' {wmsg}' if ok else ''
        messages.success(request, msg)
        return redirect('callaudit:detail', pk=call.pk)
    return render(request, 'panel/call_form.html', {
        'active_page': 'calls',
        'form': form,
        'mode': 'import',
    })


def _scoped_call(request, pk):
    call = get_object_or_404(CallSession.objects.select_related(
        'member', 'deal', 'task', 'tenant', 'created_by'), pk=pk)
    if not request.user.is_superuser:
        company = getattr(request, 'active_company', None)
        if call.tenant_id != getattr(company, 'pk', None):
            return None
    return call


def _seg_rows(call):
    """قطعه‌های JSON مکالمه → ردیف‌های آمادهٔ نمایش (زمان mm:ss خوانا)."""
    rows = []
    for s in call.segments or []:
        if not isinstance(s, dict):
            continue
        try:
            start = float(s.get('start', 0))
            end = float(s.get('end', 0))
        except (TypeError, ValueError):
            start = end = 0.0
        rows.append({
            'speaker': s.get('speaker') or 'گویندهٔ نامشخص',
            'time': f'{int(start) // 60:02d}:{int(start) % 60:02d} ← {int(end) // 60:02d}:{int(end) % 60:02d}',
            'text': s.get('text', ''),
        })
    return rows


@manager_required
def call_detail(request, pk):
    call = _scoped_call(request, pk)
    if call is None:
        messages.error(request, 'دسترسی غیرمجاز.')
        return redirect('callaudit:list')
    return render(request, 'panel/call_detail.html', {
        'active_page': 'calls',
        'call': call,
        'worker': services.worker_status(),
        'seg_rows': _seg_rows(call),
    })


@manager_required
def call_requeue(request, pk):
    call = _scoped_call(request, pk)
    if call is None:
        return redirect('callaudit:list')
    if request.method != 'POST':
        return redirect('callaudit:detail', pk=pk)
    services.refresh_snapshot(call)
    call.reset_for_retry()
    msg = 'مکالمه برای تحلیل دوباره به صف رفت.'
    if getattr(settings, 'CALLAUDIT_AUTO_START_WORKER', True):
        ok, wmsg = services.spawn_worker()
        msg += f' {wmsg}' if ok else ''
    messages.success(request, msg)
    return redirect('callaudit:detail', pk=pk)


@manager_required
def call_delete(request, pk):
    call = _scoped_call(request, pk)
    if call is None:
        return redirect('callaudit:list')
    if request.method != 'POST':
        return redirect('callaudit:detail', pk=pk)
    call.delete()  # فایل صوتی در پوشه باقی می‌ماند
    messages.success(request, 'رکورد مکالمه حذف شد (فایل صوتی در پوشه باقی ماند).')
    return redirect('callaudit:list')


@manager_required
def call_status(request, pk):
    """برای polling صفحهٔ جزئیات: فقط وضعیت را برمی‌گرداند."""
    call = _scoped_call(request, pk)
    if call is None:
        return JsonResponse({'error': 'not found'}, status=404)
    return JsonResponse({'status': call.status, 'verdict': call.verdict})


@manager_required
def call_worker_start(request):
    if request.method != 'POST':
        return redirect('callaudit:list')
    ok, msg = services.spawn_worker()
    (messages.success if ok else messages.info)(request, msg)
    return redirect(request.POST.get('next') or 'callaudit:list')
