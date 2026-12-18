# -*- coding: utf-8 -*-
"""ویوهای گزارش مالی — فقط خواندنی، با گیت دسترسی سمت سرور."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.views.decorators.http import require_GET

from accounts.models import CompanyMember
from companies.models import Company
from ledger.services.access import user_can

from .services import reports, stockrecon, stockval

PERM_VIEW = 'report.view'
PERM_FIN = 'report.financial'


def _resolve_company(request, user):
    """سوپریوزر با ?company= شرکت دلخواه می‌گیرد؛ بقیه عضو فعال‌شان."""
    if user.is_superuser:
        cid = request.GET.get('company')
        if cid:
            try:
                c = Company.objects.filter(pk=int(cid)).first()
                if c:
                    return c
            except (TypeError, ValueError):
                pass
        return Company.objects.order_by('pk').first()
    m = (CompanyMember.objects.filter(user=user, status='active')
         .select_related('company').order_by('pk').first())
    return m.company if m else None


def _context(request, user):
    company = _resolve_company(request, user)
    ctx = {
        'company': company,
        'can_financial': bool(company) and user_can(user, company, PERM_FIN),
        'fiscal_years': reports.company_fiscal_years(company),
    }
    ctx['fiscal_year'] = reports.resolve_fiscal_year(company, request.GET.get('fy'))
    return company, ctx


def _guard(user, company, template):
    if company is None:
        return render(request_global[0], template, {'no_company': True, 'company': None,
                                                    'fiscal_years': [], 'fiscal_year': None,
                                                    'can_financial': False})
    if not user_can(user, company, PERM_VIEW):
        raise PermissionDenied
    return None


request_global = [None]  # فقط برای مسیر خطای «شرکت ندارد»


@login_required
@require_GET
def hub(request):
    request_global[0] = request
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(user, company, 'finreports/hub.html')
    if err:
        return err
    return render(request, 'finreports/hub.html', ctx)


@login_required
@require_GET
def trial_balance(request):
    request_global[0] = request
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(user, company, 'finreports/trial_balance.html')
    if err:
        return err
    ctx['tb'] = reports.get_trial_balance(company, ctx['fiscal_year'])
    return render(request, 'finreports/trial_balance.html', ctx)


@login_required
@require_GET
def pnl(request):
    request_global[0] = request
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(user, company, 'finreports/pnl.html')
    if err:
        return err
    if not ctx['can_financial']:
        raise PermissionDenied
    ctx['pnl'] = reports.profit_and_loss(company, ctx['fiscal_year'])
    return render(request, 'finreports/pnl.html', ctx)


@login_required
@require_GET
def balance_sheet(request):
    request_global[0] = request
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(user, company, 'finreports/balance_sheet.html')
    if err:
        return err
    if not ctx['can_financial']:
        raise PermissionDenied
    ctx['bs'] = reports.balance_sheet(company, ctx['fiscal_year'])
    return render(request, 'finreports/balance_sheet.html', ctx)


@login_required
@require_GET
def stock_value(request):
    """ارزش ریالی موجودی انبار — گزارش مالی با ستون پولی مجوزدار.

    دروازه: ``report.view`` (همان بقیهٔ گزارش‌ها). رقم ریالی علاوه بر آن
    مجوز انبارداری ``stock.value`` می‌خواهد و اگر نباشد در سطح سرور ساخته
    نمی‌شود. این گزارش تصویر *لحظه‌ای* موجودی است و به سال مالی ربطی ندارد،
    برای همین نوار سال مالی نشان داده نمی‌شود.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(user, company, 'finreports/stock_value.html')
    if err:
        return err
    wh, wh_err = stockval.resolve_warehouse(company, request.GET.get('warehouse'))
    if wh_err:
        return render(request, 'finreports/stock_value.html',
                      dict(ctx, warehouse_error=True,
                           warehouses=stockval.warehouses(company)), status=400)
    ctx['warehouses'] = stockval.warehouses(company)
    ctx['warehouse'] = wh
    ctx['show_value'] = user_can(user, company, 'stock.value')
    ctx['can_movements'] = user_can(user, company, 'movement.view')
    ctx['sv'] = stockval.stock_value(company, warehouse=wh,
                                     show_value=ctx['show_value'])
    return render(request, 'finreports/stock_value.html', ctx)


@login_required
@require_GET
def stock_recon(request):
    """مغایرت‌گیری ماندهٔ انبار ↔ دفتر، به تفکیک حسابِ موجودی کالا.

    همان دروازهٔ ``report.view``؛ ستون‌های ریالی مثل گزارش ارزش موجودی
    مجوز ``stock.value`` می‌خواهند و اگر نباشد در سطح سرور خالی می‌شوند.
    ``?empty=0`` ردیف‌های بی‌مانده در هر دو طرف را حذف می‌کند.
    """
    user = request.user
    company, ctx = _context(request, user)
    err = _guard(user, company, 'finreports/stock_recon.html')
    if err:
        return err
    ctx['show_value'] = user_can(user, company, 'stock.value')
    ctx['can_movements'] = user_can(user, company, 'movement.view')
    ctx['include_empty'] = request.GET.get('empty') != '0'
    ctx['recon'] = stockrecon.reconcile(company,
                                       include_empty=ctx['include_empty'],
                                       show_value=ctx['show_value'])
    return render(request, 'finreports/stock_recon.html', ctx)
