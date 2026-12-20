from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import render

from accounts.scoping import scoped_contacts, scoped_customer_companies, visible_deals, visible_tasks
from companies.models import Company
from contacts.models import Contact
from deals.models import Deal
from deals.stages import OPEN_STAGES, STAGE_COLORS
from tasks.models import Task

from ledger.services.access import user_can
from ledger.services.cheques import dashboard_cheque_summary

# ویجت چک: داشبورد صفحهٔ *همهٔ* کاربران است (فروش، پشتیبانی، …) نه فقط
# حسابداری؛ پس گیت مجوز اینجا پرسیده می‌شود و پیش‌فرض «نبین» است.
PERM_CHEQUE_VIEW = 'cheque.view'
CHEQUE_HORIZON_DAYS = 14


# نام عمومی است (بدون ``_``) چون علاوه بر داشبورد کاربری، داشبورد مدیریت هم از
# همین گیت استفاده می‌کند (``panel/views.py``) تا منطق مجوز یک‌جا بماند.
def cheque_widget(user, company):
    """خلاصهٔ سررسید چک برای ویجت داشبورد — یا ``None`` یعنی «نباید دیده شود».

    دو شرط، هر دو سمت سرور:

    1. ``company`` باید معلوم باشد. برای سوپرکاربر ``active_company=None`` است
       (یعنی «دادهٔ همهٔ شرکت‌ها») و جمع ریالیِ بی‌مرز در داشبورد معنای
       حسابداری ندارد — ویجت ساخته نمی‌شود، نه اینکه همه‌چیز جمع زده شود.
    2. کاربر باید *در همان شرکت* ``cheque.view`` داشته باشد.

    خروجی ``None`` است نه دیکشنری خالی: تمپلیت با ``{% if cheque_widget %}``
    کل کارت را می‌پراند و هیچ عدد/لینک/شناسه‌ای در HTML نمی‌آید.
    """
    if company is None or not user_can(user, company, PERM_CHEQUE_VIEW):
        return None
    return dashboard_cheque_summary(company, horizon_days=CHEQUE_HORIZON_DAYS)


@login_required
def dashboard(request):
    # داده بر اساس سطح دسترسی و شرکت کاربر محدود می‌شود (تفکیک تیم‌ها).
    company = request.active_company
    my_deals = visible_deals(request.user, company)
    open_deals = my_deals.filter(stage__in=OPEN_STAGES)
    open_value = open_deals.aggregate(total=Sum('value'))['total'] or 0
    won_value = my_deals.filter(stage=Deal.Stage.WON).aggregate(total=Sum('value'))['total'] or 0

    all_deals = list(my_deals)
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
            'contacts_count': scoped_contacts(company).count(),
            'companies_count': scoped_customer_companies(company).count(),
            'open_value': open_value,
            'won_value': won_value,
            'open_deals_count': open_deals.count(),
            'tasks_open': visible_tasks(request.user, request.active_company).filter(done=False).count(),
            'pipeline': pipeline,
            'recent_deals': my_deals.select_related('company', 'contact').order_by('-created_at')[:5],
            'upcoming_tasks': visible_tasks(request.user, request.active_company).filter(done=False).select_related('contact').order_by('due_date')[:6],
            'recent_contacts': scoped_contacts(company).select_related('company').order_by('-created_at')[:5],
            'cheque_widget': cheque_widget(request.user, company),
        },
    )
