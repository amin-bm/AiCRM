# -*- coding: utf-8 -*-
"""ویوهای خزانه (دریافت/پرداخت) — با گیت مجوزهای ``treasury.*``.

ثبت و ابطال، کار سرویس ``services/payments.py`` است (سند نهایی صادر/برعکس
می‌شود)؛ این ویوها فقط گیت، اعتبارسنجی فرم، فیلتر و صفحه‌بندی را انجام
می‌دهند. فیلترها و ``?company=`` سوپریوزر در لینک‌های صفحه‌بندی حفظ می‌شوند
(همان الگوی ``_nav_qs`` اسناد).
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

from .models import Account, Party, Payment
from .services.access import user_can
from .services.payments import cancel_payment, cash_accounts, create_payment
from .views import _accounts, _fy_date, _nav_qs, _resolve_company, _service_errors

PERM_TREASURY_VIEW = 'treasury.view'
PERM_TREASURY_CREATE = 'treasury.create'
PERM_TREASURY_EDIT = 'treasury.edit'

PAGE_SIZE = 50


def _treasury_company(request, user):
    """شرکت فعلی + گیت ``treasury.view`` (وگرنه ۴۰۳)."""
    company = _resolve_company(request, user)
    if company is None or not user_can(user, company, PERM_TREASURY_VIEW):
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
def treasury_list(request):
    """فهرست دریافت/پرداخت‌ها + فیلترها + صفحه‌بندی (با حفظ فیلترها)."""
    user = request.user
    company = _treasury_company(request, user)
    qs = Payment.objects.filter(company=company).select_related(
        'voucher', 'party', 'cash_account', 'counterpart_account')

    direction = request.GET.get('direction') or ''
    status = request.GET.get('status') or ''
    q = (request.GET.get('q') or '').strip()
    if direction in dict(Payment.Direction.choices):
        qs = qs.filter(direction=direction)
    if status in dict(Payment.Status.choices):
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(description__icontains=q))

    paginator = Paginator(qs.order_by('-date', '-id'), PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'ledger/treasury_list.html', {
        'company': company,
        'page_obj': page_obj,
        'rows': page_obj.object_list,
        'page': page_obj.number,
        'last_page': paginator.num_pages,
        'total': paginator.count,
        'nav_qs': _nav_qs(request),
        'filters': {'direction': direction, 'status': status, 'q': q},
        'direction_choices': list(Payment.Direction.choices),
        'status_choices': list(Payment.Status.choices),
        'can_create': _can(user, company, PERM_TREASURY_CREATE),
    })


def _form_ctx(request, user, company, payment=None):
    post = request.POST if payment is None else None
    form = {
        'direction': (post.get('direction') if post else None)
        or (payment.direction if payment else Payment.Direction.RECEIVE),
        'amount': (post.get('amount') if post else None)
        or (str(payment.amount) if payment else ''),
        'date': (post.get('date') if post else None)
        or (payment.date.isoformat() if payment else date_cls.today().isoformat()),
        'method': (post.get('method') if post else None)
        or (payment.method if payment else Payment.Method.CASH),
        'cash_account': (post.get('cash_account') if post else None)
        or (str(payment.cash_account_id) if payment and payment.cash_account_id else ''),
        'party': (post.get('party') if post else None)
        or (str(payment.party_id) if payment and payment.party_id else ''),
        'counterpart_account': (post.get('counterpart_account') if post else None)
        or (str(payment.counterpart_account_id) if payment and payment.counterpart_account_id else ''),
        'description': (post.get('description') if post else None)
        or (payment.description if payment else ''),
    }
    return {
        'company': company,
        'form': form,
        'cash_accounts': cash_accounts(company),
        'parties': Party.objects.filter(company=company).order_by('name'),
        'counterpart_accounts': _accounts(company),
        'direction_choices': list(Payment.Direction.choices),
        'method_choices': list(Payment.Method.choices),
    }


@login_required
def treasury_create(request):
    """فرم/ثبت دریافت یا پرداخت (سند رسید/سند پرداخت نهایی می‌زند)."""
    user = request.user
    company = _treasury_company(request, user)
    if not _can(user, company, PERM_TREASURY_CREATE):
        raise PermissionDenied
    ctx = _form_ctx(request, user, company)
    if request.POST:
        form = ctx['form']
        try:
            amount = _parse_amount(form['amount'])
            day = _fy_date(form['date'], 'date')
            party = _obj_or_none(Party, company, form['party'])
            cash = _obj_or_none(Account, company, form['cash_account'])
            counter = _obj_or_none(Account, company, form['counterpart_account'])
            if party is None and counter is None:
                raise ValidationError({'party': 'شخص یا حساب طرف‌حساب را انتخاب کنید.'})
            payment = create_payment(
                company, user, direction=form['direction'], amount=amount,
                date=day, method=form['method'], cash_account=cash,
                party=party, counterpart_account=counter,
                description=form['description'].strip())
        except ValidationError as exc:
            messages.error(request, ' '.join(_service_errors(exc)))
        else:
            messages.success(
                request,
                f"{payment.get_direction_display()} ثبت شد (شمارهٔ {payment.number}).")
            return redirect('ledger:treasury_detail', pk=payment.pk)
        ctx = _form_ctx(request, user, company)
    return render(request, 'ledger/treasury_form.html', ctx)


@login_required
@require_GET
def treasury_detail(request, pk):
    """جزئیات یک دریافت/پرداخت + سطربندی سندش + دکمهٔ ابطال."""
    user = request.user
    company = _treasury_company(request, user)
    payment = get_object_or_404(
        Payment.objects.select_related(
            'voucher', 'party', 'cash_account', 'counterpart_account', 'created_by'),
        pk=pk, company=company)
    return render(request, 'ledger/treasury_detail.html', {
        'company': company,
        'payment': payment,
        'lines': payment.voucher.lines.select_related('account').all()
        if payment.voucher_id else [],
        'can_cancel': (_can(user, company, PERM_TREASURY_EDIT)
                       and payment.status == Payment.Status.FINALIZED
                       and payment.voucher_id is not None),
    })


@login_required
@require_POST
def treasury_cancel(request, pk):
    """ابطال = سند برعکس (سرویس) + وضعیت ابطال‌شده."""
    user = request.user
    company = _treasury_company(request, user)
    if not _can(user, company, PERM_TREASURY_EDIT):
        raise PermissionDenied
    payment = get_object_or_404(Payment, pk=pk, company=company)
    if payment.voucher_id is None:
        messages.error(request, 'سند این دریافت/پرداخت یافت نشد؛ ابطال ممکن نیست.')
        return redirect('ledger:treasury_detail', pk=payment.pk)
    try:
        cancel_payment(payment, user)
    except ValidationError as exc:
        messages.error(request, ' '.join(_service_errors(exc)))
    else:
        messages.success(request, f"{payment.get_direction_display()} {payment.number} ابطال شد.")
    return redirect('ledger:treasury_detail', pk=payment.pk)
