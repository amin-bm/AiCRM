from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import render

from companies.models import Company
from contacts.models import Contact
from deals.models import Deal
from deals.stages import OPEN_STAGES, STAGE_COLORS
from tasks.models import Task


@login_required
def dashboard(request):
    open_deals = Deal.objects.filter(stage__in=OPEN_STAGES)
    open_value = open_deals.aggregate(total=Sum('value'))['total'] or 0
    won_value = Deal.objects.filter(stage=Deal.Stage.WON).aggregate(total=Sum('value'))['total'] or 0

    all_deals = list(Deal.objects.all())
    pipeline = []
    max_value = 1
    for key, label in Deal.Stage.choices:
        stage_deals = [d for d in all_deals if d.stage == key]
        total = sum(d.value for d in stage_deals)
        max_value = max(max_value, total)
        pipeline.append(
            {
                'key': key,
                'label': label,
                'color': STAGE_COLORS[key],
                'count': len(stage_deals),
                'value': total,
            }
        )
    for row in pipeline:
        row['pct'] = round(row['value'] / max_value * 100)

    return render(
        request,
        'dashboard/dashboard.html',
        {
            'contacts_count': Contact.objects.count(),
            'companies_count': Company.objects.count(),
            'open_value': open_value,
            'won_value': won_value,
            'open_deals_count': open_deals.count(),
            'tasks_open': Task.objects.filter(done=False).count(),
            'pipeline': pipeline,
            'recent_deals': Deal.objects.select_related('company', 'contact').order_by('-created_at')[:5],
            'upcoming_tasks': Task.objects.filter(done=False).select_related('contact').order_by('due_date')[:6],
            'recent_contacts': Contact.objects.select_related('company').order_by('-created_at')[:5],
        },
    )
