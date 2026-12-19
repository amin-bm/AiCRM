# -*- coding: utf-8 -*-
"""ویوهای چک — با گیت مجوزهای ``cheque.*``.

صدور/تسویه/برگشت/ابطال کار سرویس ``services/cheques.py`` است (هر مرحله
سند نهایی می‌زند)؛ این ویوها فقط گیت، اعتبارسنجی فرم، فیلتر و صفحه‌بندی
را انجام می‌دهند. فیلترها و ``?company=`` سوپریوزر در لینک‌های صفحه‌بندی
حفظ می‌شوند (همان الگوی ``_nav_qs`` خزانه).
"""
from datetime import date as date_cls
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from .models import Account, Cheque, Party
from .services.access import user_can
from .services.cheques import (
    bounce_cheque, cancel_cheque, create_cheque, maturity_report, settle_cheque)
from .services.payments import cash_accounts
from .views import _accounts, _fy_date, _nav_qs, _resolve_company, _service_errors

PERM_CHEQUE_VIEW = 'cheque.view'
PERM_CHEQUE_CREATE = 'cheque.create'
PERM_CHEQUE_EDIT = 'cheque.edit'

PAGE_SIZE = 50


def _cheque_company(request, user):
    """شرکت فعلی + گیت ``cheque.view`` (وگرنه ۴۰۳)."""
    company = _resolve_company(request, user)
    if company is None or not user_can(user, company, PERM_CHEQUE_VIEW):
        raise PermissionDenied
    return company


def _can(user, company, perm):
    return bool(company) and user_can(user, company, perm)


def _obj_or_none(model, company, raw):
    """«شناسه» را فقط در محدودهٔ همان شرکت می‌پذیرد (عدم نشتی بین شرکت‌ها)."""
    raw = (raw or '').strip()
    if not raw:
        return None
    try:
        return model.objects.filter(pk=int(raw), company=company).first()
    except (TypeError, ValueError):
        return None


def _parse_amount(raw):
    raw = (raw or '').replace(',', '').replace('٫', '.').strip()
    if not raw:
        raise ValidationError({'amount': 'مبلغ را وارد کنید.'})
    try:
        return Decimal(raw)
    except InvalidOperation:
        raise ValidationError({'amount': 'مبلغ نامعتبر است.'})


@login_required
@require_GET
def cheque_list(request):
    """فهرست چک‌ها + فیلترها + صفحه‌بندی + خلاصهٔ سررسید."""
    user = request.user
    company = _cheque_company(request, user)
    qs = Cheque.objects.filter(company=company).select_related(
        'voucher', 'settle_voucher', 'party', 'cash_account', 'created_by')

    direction = request.GET.get('direction') or ''
    status = request.GET.get('status') or ''
    q = (request.GET.get('q') or '').strip()
    if direction in dict(Cheque.Direction.choices):
        qs = qs.filter(direction=direction)
    if status in dict(Cheque.Status.choices):
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(cheque_no__icontains=q) | Q(bank_name__icontains=q)
                       | Q(description__icontains=q) | Q(party__name__icontains=q))

    paginator = Paginator(qs.order_by('-due_date', '-id'), PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'ledger/cheque_list.html', {
        'company': company,
        'page_obj': page_obj,
        'rows': page_obj.object_list,
        'page': page_obj.number,
        'last_page': paginator.num_pages,
        'total': paginator.count,
        'nav_qs': _nav_qs(request),
        'filters': {'direction': direction, 'status': status, 'q': q},
        'direction_choices': list(Cheque.Direction.choices),
        'status_choices': list(Cheque.Status.choices),
        'maturity': maturity_report(company),
        'can_create': _can(user, company, PERM_CHEQUE_CREATE),
    })


def _form_ctx(request, company, cheque=None):
    post = request.POST if cheque is None else None
    form = {
        'direction': (post.get('direction') if post else None)
        or (cheque.direction if cheque else Cheque.Direction.RECEIVE),
        'amount': (post.get('amount') if post else None)
        or (str(cheque.amount) if cheque else ''),
        'cheque_no': (post.get('cheque_no') if post else None)
        or (cheque.cheque_no if cheque else ''),
        'bank_name': (post.get('bank_name') if post else None)
        or (cheque.bank_name if cheque else ''),
        'issue_date': (post.get('issue_date') if post else None)
        or (cheque.issue_date.isoformat() if cheque else date_cls.today().isoformat()),
        'due_date': (post.get('due_date') if post else None)
        or (cheque.due_date.isoformat() if cheque else ''),
        'party': (post.get('party') if post else None)
        or (str(cheque.party_id) if cheque and cheque.party_id else ''),
        'description': (post.get('description') if post else None)
        or (cheque.description if cheque else ''),
    }
    return {
        'company': company,
        'form': form,
        'parties': Party.objects.filter(company=company).order_by('name'),
        'direction_choices': list(Cheque.Direction.choices),
    }


@login_required
def cheque_create(request):
    """فرم/ثبت چک (سند اسناد دریافتنی/پرداختنی نهایی می‌زند)."""
    user = request.user
    company = _cheque_company(request, user)
    if not _can(user, company, PERM_CHEQUE_CREATE):
        raise PermissionDenied
    ctx = _form_ctx(request, company)
    if request.POST:
        form = ctx['form']
        try:
            amount = _parse_amount(form['amount'])
            issue = _fy_date(form['issue_date'], 'issue_date')
            due = _fy_date(form['due_date'], 'due_date')
            party = _obj_or_none(Party, company, form['party'])
            if party is None:
                raise ValidationError({'party': 'شخص چک را انتخاب کنید.'})
            cheque = create_cheque(
                company, user, direction=form['direction'], amount=amount,
                party=party, cheque_no=form['cheque_no'].strip(),
                bank_name=form['bank_name'].strip(),
                issue_date=issue, due_date=due,
                description=form['description'].strip())
        except ValidationError as exc:
            messages.error(request, ' '.join(_service_errors(exc)))
        else:
            messages.success(
                request,
                f"{cheque.get_direction_display()} چک ثبت شد (شمارهٔ {cheque.number}).")
            return redirect('ledger:cheque_detail', pk=cheque.pk)
        ctx = _form_ctx(request, company)
    return render(request, 'ledger/cheque_form.html', ctx)


@login_required
@require_GET
def cheque_detail(request, pk):
    """جزئیات یک چک + سند صدور/تسویه + دکمه‌های تسویه/برگشت/ابطال."""
    user = request.user
    company = _cheque_company(request, user)
    cheque = get_object_or_404(
        Cheque.objects.select_related(
            'voucher', 'settle_voucher', 'party', 'cash_account', 'created_by'),
        pk=pk, company=company)
    can_act = (_can(user, company, PERM_CHEQUE_EDIT)
               and cheque.status == Cheque.Status.PENDING)
    return render(request, 'ledger/cheque_detail.html', {
        'company': company,
        'cheque': cheque,
        'issue_lines': cheque.voucher.lines.select_related('account').all()
        if cheque.voucher_id else [],
        'settle_lines': cheque.settle_voucher.lines.select_related('account').all()
        if cheque.settle_voucher_id else [],
        'cash_accounts': cash_accounts(company),
        'can_act': can_act,
    })


@login_required
@require_POST
def cheque_settle(request, pk):
    """وصول/پاس چک در جریان + سند تسویه."""
    user = request.user
    company = _cheque_company(request, user)
    if not _can(user, company, PERM_CHEQUE_EDIT):
        raise PermissionDenied
    cheque = get_object_or_404(Cheque, pk=pk, company=company)
    try:
        day = _fy_date(request.POST.get('date'), 'date')
        cash = _obj_or_none(Account, company, request.POST.get('cash_account'))
        if cash is None:
            raise ValidationError({'cash_account': 'حساب بانک/صندوق تسویه را انتخاب کنید.'})
        settle_cheque(cheque, user, date=day, cash_account=cash)
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        verb = 'وصول شد' if cheque.direction == Cheque.Direction.RECEIVE else 'پاس شد'
        messages.success(request, f'چک {cheque.cheque_no} {verb}.')
    return redirect('ledger:cheque_detail', pk=cheque.pk)


@login_required
@require_POST
def cheque_bounce(request, pk):
    """برگشت چک + سند معکوس تسویه (احای مجدد طلب/بدهی به شخص)."""
    user = request.user
    company = _cheque_company(request, user)
    if not _can(user, company, PERM_CHEQUE_EDIT):
        raise PermissionDenied
    cheque = get_object_or_404(Cheque, pk=pk, company=company)
    try:
        day = _fy_date(request.POST.get('date'), 'date')
        bounce_cheque(cheque, user, date=day,
                      note=(request.POST.get('note') or '').strip())
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, f'چک {cheque.cheque_no} برگشت خورد.')
    return redirect('ledger:cheque_detail', pk=cheque.pk)


@login_required
@require_POST
def cheque_cancel(request, pk):
    """ابطال چکِ تسویه‌نشده — سند برعکس صدور."""
    user = request.user
    company = _cheque_company(request, user)
    if not _can(user, company, PERM_CHEQUE_EDIT):
        raise PermissionDenied
    cheque = get_object_or_404(Cheque, pk=pk, company=company)
    if cheque.voucher_id is None:
        messages.error(request, 'سند این چک یافت نشد؛ ابطال ممکن نیست.')
        return redirect('ledger:cheque_detail', pk=cheque.pk)
    try:
        cancel_cheque(cheque, user)
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, f'چک {cheque.cheque_no} ابطال شد.')
    return redirect('ledger:cheque_detail', pk=cheque.pk)


@login_required
@require_GET
def cheque_maturity(request):
    """گزارش سررسید: معوق + سررسید تا ۷ روز آینده (تفکیک جهت و مبلغ)."""
    user = request.user
    company = _cheque_company(request, user)
    try:
        days = int(request.GET.get('days') or 7)
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 90))
    report = maturity_report(company, horizon_days=days)
    return render(request, 'ledger/cheque_maturity.html', {
        'company': company,
        'report': report,
        'today': report['as_of'],
        'days': days,
        'overdue_count': len(report['overdue']),
        'due_soon_count': len(report['due_soon']),
    })
