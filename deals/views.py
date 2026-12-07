import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import DealForm
from .models import Deal
from .stages import STAGE_COLORS


@login_required
def deal_board(request):
    all_deals = list(Deal.objects.select_related('company', 'contact'))
    columns = {}
    for key, label in Deal.Stage.choices:
        stage_deals = [d for d in all_deals if d.stage == key]
        columns[key] = {
            'label': label,
            'color': STAGE_COLORS[key],
            'deals': stage_deals,
            'total': sum(d.value for d in stage_deals),
        }
    deal_forms = [(d, DealForm(instance=d)) for d in all_deals]
    return render(
        request,
        'deals/board.html',
        {'columns': columns, 'form': DealForm(), 'deal_forms': deal_forms},
    )


@login_required
def deal_create(request):
    if request.method == 'POST':
        form = DealForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, f'معامله «{form.instance.title}» ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('deals:board')


@login_required
def deal_update(request, pk):
    deal = get_object_or_404(Deal, pk=pk)
    if request.method == 'POST':
        form = DealForm(request.POST, instance=deal)
        if form.is_valid():
            form.save()
            messages.success(request, 'تغییرات معامله ذخیره شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('deals:board')


@login_required
def deal_delete(request, pk):
    deal = get_object_or_404(Deal, pk=pk)
    if request.method == 'POST':
        title = deal.title
        deal.delete()
        messages.success(request, f'معامله «{title}» حذف شد.')
    return redirect('deals:board')


@login_required
@require_POST
def deal_move(request, pk):
    """Move a deal card to another stage / position (used by the kanban board)."""
    deal = get_object_or_404(Deal, pk=pk)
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
    return JsonResponse({'ok': True})
