"""کارتابل‌ها (معاملات) — با سطح دسترسی: مدیر همه، کارمند فقط خودش."""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.scoping import can_manage_deal, is_manager, visible_deals

from .forms import DealForm
from .models import Deal
from .stages import STAGE_COLORS


@login_required
def deal_board(request):
    user = request.user
    all_deals = list(
        visible_deals(user, request.active_company).select_related('company', 'contact', 'owner').prefetch_related('scores')
    )
    columns = {}
    for key, label in Deal.Stage.choices:
        stage_deals = [d for d in all_deals if d.stage == key]
        columns[key] = {
            'label': label,
            'color': STAGE_COLORS[key],
            'deals': stage_deals,
            'total': sum(d.value for d in stage_deals),
            'count': len(stage_deals),
        }
    deal_forms = [(d, DealForm(instance=d, user=user, company=request.active_company)) for d in all_deals]
    return render(
        request,
        'deals/board.html',
        {
            'columns': columns,
            'form': DealForm(user=user, company=request.active_company),
            'deal_forms': deal_forms,
            'manager': is_manager(user, request.active_company),
        },
    )


@login_required
def deal_create(request):
    user = request.user
    if request.method == 'POST':
        form = DealForm(request.POST, user=user, company=request.active_company)
        if form.is_valid():
            deal = form.save(commit=False)
            if deal.owner_id is None:
                # کارمند خودش مسئول کارتابلش است؛ اگر مدیر به کسی نسپارد، خودش.
                deal.owner = user
            deal.tenant = request.active_company  # تنانت = شرکت جاری
            deal.save()
            messages.success(request, f'کارتابل «{deal.title}» ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('deals:board')


@login_required
def deal_update(request, pk):
    user = request.user
    deal = get_object_or_404(visible_deals(user, request.active_company), pk=pk)
    if not can_manage_deal(user, deal, request.active_company):
        messages.error(request, 'فقط مدیر یا فروشندهٔ مسئول می‌تواند این کارتابل را ویرایش کند.')
        return redirect('deals:board')
    if request.method == 'POST':
        form = DealForm(request.POST, instance=deal, user=user, company=request.active_company)
        if form.is_valid():
            form.save()
            deal.refresh_from_db()
            deal.recalculate_final_score()
            messages.success(request, 'تغییرات کارتابل ذخیره شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('deals:board')


@login_required
def deal_delete(request, pk):
    user = request.user
    deal = get_object_or_404(visible_deals(user, request.active_company), pk=pk)
    if not can_manage_deal(user, deal, request.active_company):
        messages.error(request, 'فقط مدیر یا فروشندهٔ مسئول می‌تواند این کارتابل را حذف کند.')
        return redirect('deals:board')
    if request.method == 'POST':
        title = deal.title
        deal.delete()
        messages.success(request, f'کارتابل «{title}» حذف شد.')
    return redirect('deals:board')


@login_required
@require_POST
def deal_move(request, pk):
    """جابه‌جایی کارت بین ستون‌ها (drag & drop بورد) + بازمحاسبهٔ امتیاز نهایی."""
    user = request.user
    deal = get_object_or_404(visible_deals(user, request.active_company), pk=pk)
    if not can_manage_deal(user, deal, request.active_company):
        return JsonResponse({'ok': False, 'error': 'permission'}, status=403)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': 'bad payload'}, status=400)

    stage = payload.get('stage')
    if stage not in dict(Deal.Stage.choices):
        return JsonResponse({'ok': False, 'error': 'bad stage'}, status=400)
    try:
        index = int(payload.get('index', 0))
    except (TypeError, ValueError):
        index = 0

    with transaction.atomic():
        deal.stage = stage
        deal.save(update_fields=['stage'])
        siblings = list(
            Deal.objects.filter(stage=stage).exclude(pk=deal.pk).order_by('order', 'pk')
        )
        index = max(0, min(index, len(siblings)))
        siblings.insert(index, deal)
        for position, item in enumerate(siblings):
            if item.order != position:
                Deal.objects.filter(pk=item.pk).update(order=position)
        # اگر کارتابل به انتها رسید، کل فرایند به یک امتیاز خودکار خلاصه می‌شود.
        deal.recalculate_final_score()

    return JsonResponse({'ok': True, 'final_score': str(deal.final_score) if deal.final_score is not None else None})
