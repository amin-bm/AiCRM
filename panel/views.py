"""پنل مدیریت: عملکرد تیم، وظایف، کارتابل‌ها، امتیازدهی و تطبیق ویس."""
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.db.models import Avg, Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.decorators import manager_required
from accounts.forms import JoinCodeForm, MembershipUpdateForm
from accounts.models import CompanyMember, Role, Status, UserProfile, generate_join_code
from accounts.scoping import (
    assignable_members, can_manage_member, is_manager, scoped_deals, scoped_members,
    scoped_tasks,
)
from dashboard.views import cheque_widget
from deals.models import Deal, DealScore
from deals.stages import OPEN_STAGES, STAGE_COLORS
from tasks.models import Task, TaskComment

from callaudit import services as callaudit_services
from callaudit.forms import DealVoiceAuditForm, audio_files_in_folder
from callaudit.models import CallSession

from .forms import DealAssignForm, DealScoreForm, PanelTaskForm, TaskAssignForm, TaskCommentForm

FINAL = ('won', 'lost')


# ------------------------------------------------------------------ ابزارها


def _back(request, fallback):
    """بعد از POST به همان صفحه‌ای برگرد که کاربر از آن آمده (فقط مسیرهای داخلی)."""
    target = request.POST.get('next') or request.GET.get('next') or fallback
    if isinstance(target, str) and target.startswith('/') and not target.startswith('//'):
        return redirect(target)
    return redirect(fallback)


def _guard_member(request, member):
    """فقط مدیرِ شرکت جاری حق مدیریت عضویت‌های همان شرکت را دارد."""
    company = getattr(request, 'active_company', None)
    if not can_manage_member(request.user, member, company):
        messages.error(request, f'{member.display_name} عضو شرکت جاری نیست.')
        return False
    return True


def _guard_deal(request, deal):
    """کارتابلِ تنانت‌دارِ شرکت دیگر در شرکت جاری قابل مدیریت نیست."""
    company = getattr(request, 'active_company', None)
    if company is None:
        return True  # سوپرکاربر: بدون محدودیت
    if deal.tenant_id is not None and deal.tenant_id != company.pk:
        messages.error(request, 'این کارتابل متعلق به شرکت دیگری است.')
        return False
    return True


def _guard_task(request, task):
    """وظیفه‌ی تنانت‌دارِ شرکت دیگر در شرکت جاری قابل مدیریت نیست."""
    company = getattr(request, 'active_company', None)
    if company is None:
        return True  # سوپرکاربر: بدون محدودیت
    if task.tenant_id is not None and task.tenant_id != company.pk:
        messages.error(request, 'این وظیفه متعلق به شرکت دیگری است.')
        return False
    return True


def _member_stats(user, company=None):
    """آمار یک عضو تیم در بستر شرکت (company=None یعنی سوپرکاربر/کل داده).

    ایزولیشن سخت: فقط ردیف‌هایی که tenant آن‌ها دقیقاً «شرکت جاری» است شمرده
    می‌شوند؛ ردیف بی‌تنانت (دادهٔ قدیمی) فقط برای سوپرکاربر دیده می‌شود تا
    آمار یک شرکت با شرکت دیگر قاتی نشود.
    """
    today = timezone.localdate()
    deals = Deal.objects.filter(owner=user)
    tasks = Task.objects.filter(assignee=user)
    if company is not None:
        deals = deals.filter(tenant=company)
        tasks = tasks.filter(tenant=company)
    open_deals = deals.filter(stage__in=OPEN_STAGES)
    won = deals.filter(stage=Deal.Stage.WON)
    scored = deals.filter(final_score__isnull=False)

    avg = scored.aggregate(a=Avg('final_score'))['a']
    avg = Decimal(str(avg)).quantize(Decimal('0.1')) if avg is not None else None

    total_tasks = tasks.count()
    done_tasks = tasks.filter(done=True).count()
    overdue = sum(1 for t in tasks if not t.done and t.due_date and t.due_date < today)

    return {
        'deals_total': deals.count(),
        'open_count': open_deals.count(),
        'open_value': open_deals.aggregate(t=Sum('value'))['t'] or 0,
        'won_count': won.count(),
        'won_value': won.aggregate(t=Sum('value'))['t'] or 0,
        'lost_count': deals.filter(stage=Deal.Stage.LOST).count(),
        'scored_count': scored.count(),
        'avg_score': avg,
        'tasks_total': total_tasks,
        'tasks_done': done_tasks,
        'tasks_open': total_tasks - done_tasks,
        'tasks_overdue': overdue,
        'progress': round(done_tasks / total_tasks * 100) if total_tasks else 0,
    }


def _member_rows(members, company=None):
    """ردیف آمار برای هر عضو (جدول عملکرد تیم در شرکت جاری)."""
    rows = []
    for member in members:
        row = {'profile': member}
        row.update(_member_stats(member.user, company))
        rows.append(row)
    rows.sort(key=lambda r: (-r['won_value'], -r['deals_total'], r['profile'].display_name))
    return rows


def _pipeline(deals):
    """تفکیکpipeline بر اساس مراحل، برای نوار پیشرفت داشبورد."""
    deals = list(deals)
    rows = []
    max_value = 1
    for key, label in Deal.Stage.choices:
        stage_deals = [d for d in deals if d.stage == key]
        total = sum(d.value for d in stage_deals)
        max_value = max(max_value, total)
        rows.append({
            'key': key, 'label': label, 'color': STAGE_COLORS[key],
            'count': len(stage_deals), 'value': total,
        })
    for row in rows:
        row['pct'] = round(row['value'] / max_value * 100)
    return rows


def _score_map(deals):
    """نگاشت deal_id → {stage: score} برای نمایش سریع امتیازها."""
    mapping = {}
    for score in DealScore.objects.filter(deal__in=list(deals)):
        mapping.setdefault(score.deal_id, {})[score.stage] = score.score
    return mapping


def _deal_columns(deals):
    columns = {}
    for key, label in Deal.Stage.choices:
        stage_deals = [d for d in deals if d.stage == key]
        columns[key] = {
            'label': label,
            'color': STAGE_COLORS[key],
            'deals': stage_deals,
            'total': sum(d.value for d in stage_deals),
        }
    return columns


# ------------------------------------------------------------------ داشبورد


@manager_required
def panel_dashboard(request):
    today = timezone.localdate()
    profiles = list(scoped_members(request.active_company))
    employees = [p for p in profiles if p.is_employee]
    pending = [p for p in employees if p.status == Status.PENDING]
    blocked = [p for p in employees if p.status == Status.BLOCKED]
    active = [p for p in employees if p.status == Status.ACTIVE]

    deals = scoped_deals(request.active_company).select_related('owner')
    total_deals = deals.count()
    open_value = deals.filter(stage__in=OPEN_STAGES).aggregate(t=Sum('value'))['t'] or 0
    won_count = deals.filter(stage=Deal.Stage.WON).count()
    won_value = deals.filter(stage=Deal.Stage.WON).aggregate(t=Sum('value'))['t'] or 0
    lost_count = deals.filter(stage=Deal.Stage.LOST).count()
    avg_final = deals.filter(final_score__isnull=False).aggregate(a=Avg('final_score'))['a']
    avg_final = Decimal(str(avg_final)).quantize(Decimal('0.1')) if avg_final is not None else None
    unscored = deals.filter(stage__in=FINAL, final_score__isnull=True).count()

    tasks = scoped_tasks(request.active_company).select_related('assignee')
    open_tasks = tasks.filter(done=False)
    tasks_open = open_tasks.count()
    tasks_done = tasks.filter(done=True).count()
    tasks_overdue = sum(1 for t in open_tasks if t.due_date and t.due_date < today)

    context = {
        'active_page': 'dashboard',
        'kpis': {
            'team_size': len(active),
            'pending': len(pending),
            'blocked': len(blocked),
            'total_deals': total_deals,
            'open_value': open_value,
            'won_value': won_value,
            'win_rate': round(won_count / total_deals * 100) if total_deals else 0,
            'avg_final': avg_final,
            'unscored': unscored,
            'tasks_open': tasks_open,
            'tasks_done': tasks_done,
            'tasks_overdue': tasks_overdue,
        },
        'rows': _member_rows(employees, request.active_company),
        'pipeline': _pipeline(deals),
        'pending_profiles': pending[:6],
        'recent_scores': (
            DealScore.objects.filter(deal__in=scoped_deals(request.active_company))
            .select_related('deal', 'scored_by')
            .order_by('-created_at')[:8]
        ),
        'recent_deals': deals.order_by('-created_at')[:8],
        'recent_tasks': tasks.order_by('-created_at')[:8],
        # سررسید چک: گیت داخل خود ``cheque_widget`` است — بدون شرکت معلوم یا
        # بدون ``cheque.view`` مقدار ``None`` می‌شود و کارت در تمپلیت پریده می‌شود.
        'cheque_widget': cheque_widget(request.user, request.active_company),
    }
    return render(request, 'panel/dashboard.html', context)


# ------------------------------------------------------------------ تیم


@manager_required
def panel_team(request):
    profiles = scoped_members(request.active_company).select_related('user', 'company', 'approved_by')
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    if query:
        profiles = profiles.filter(
            Q(user__username__icontains=query)
            | Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(position__icontains=query)
            | Q(user__profile__join_code__icontains=query)
        )
    if status in dict(Status.choices):
        profiles = profiles.filter(status=status)

    profiles = list(profiles)
    stats = {p.user_id: _member_stats(p.user, request.active_company) for p in profiles}
    for p in profiles:
        # ستون‌های «کارتابل/وظایف» در جدول، آمارِ بسترِ شرکت جاری را نشان می‌دهند.
        p.stats = stats[p.user_id]
    return render(request, 'panel/team.html', {
        'active_page': 'team',
        'profiles': profiles,
        'stats': stats,
        'add_form': JoinCodeForm(),
        'edit_forms': [(p, MembershipUpdateForm(instance=p)) for p in profiles],
        'status_choices': Status.choices,
        'active_status': status,
        'query': query,
    })


@manager_required
@require_POST
def team_add(request):
    """مدیر کد عضویت را وارد می‌کند تا کارمند به تیم اضافه (تأیید) شود."""
    form = JoinCodeForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'کد عضویت معتبر نیست؛ کد ۸ رقمی کارمند را وارد کنید.')
        return redirect('panel:team')

    code = form.cleaned_data['code']
    company = request.active_company
    if company is None:
        # سوپرکاربر شرکت فعالی ندارد؛ افزودن عضو فقط در بستر یک شرکت معنا دارد.
        messages.error(request, 'برای افزودن عضو، باید در بستر یک شرکت باشید (شرکتی که مدیرش هستید).')
        return redirect('panel:team')
    profile = UserProfile.objects.select_related('user').filter(join_code=code).first()
    if profile is None:
        messages.error(request, 'این کد اختصاصی پیدا نشد؛ مطمئن شوید کاربر آن را درست خوانده باشد.')
    elif profile.user.is_superuser:
        messages.error(request, 'سوپرکاربر نیازی به عضویت در شرکت ندارد.')
    elif CompanyMember.objects.filter(user=profile.user, company=company).exists():
        messages.info(request, f'{profile.display_name} قبلاً به این شرکت اضافه شده است.')
    else:
        CompanyMember.objects.create(
            user=profile.user, company=company,
            role=form.cleaned_data['role'], status=Status.ACTIVE,
            approved_by=request.user, approved_at=timezone.now(),
        )
        messages.success(request, f'{profile.display_name} به شرکت «{company.name}» اضافه شد.')
    return redirect('panel:team')


@manager_required
@require_POST
def team_approve(request, pk):
    member = get_object_or_404(CompanyMember.objects.select_related('user', 'company'), pk=pk)
    if not _guard_member(request, member):
        return _back(request, 'panel:team')
    if member.is_manager:
        messages.error(request, 'نقش مدیر نیازی به تأیید ندارد.')
    elif member.status == Status.ACTIVE:
        messages.info(request, f'{member.display_name} قبلاً فعال شده است.')
    else:
        member.approve(request.user)
        messages.success(request, f'{member.display_name} فعال شد.')
    return _back(request, 'panel:team')


@manager_required
@require_POST
def team_status(request, pk):
    """غیرفعال/فعال کردن دسترسی یک کارمند."""
    member = get_object_or_404(CompanyMember.objects.select_related('user', 'company'), pk=pk)
    if not _guard_member(request, member):
        return _back(request, 'panel:team')
    if member.user_id == request.user.id:
        messages.error(request, 'نمی‌توانید دسترسی خودتان را غیرفعال کنید.')
        return _back(request, 'panel:team')
    if member.status == Status.ACTIVE:
        member.status = Status.BLOCKED
        messages.success(request, f'دسترسی {member.display_name} غیرفعال شد.')
    else:
        member.status = Status.ACTIVE
        member.approved_by = member.approved_by or request.user
        messages.success(request, f'دسترسی {member.display_name} فعال شد.')
    member.save(update_fields=['status', 'approved_by', 'updated_at'])
    return _back(request, 'panel:team')


@manager_required
@require_POST
def team_regen_code(request, pk):
    """صدور کد عضویت تازه برای کارمند (کد قبلی بی‌اعتبار می‌شود)."""
    member = get_object_or_404(CompanyMember.objects.select_related('user', 'company'), pk=pk)
    if not _guard_member(request, member):
        return _back(request, 'panel:team')
    profile = member.user.profile
    profile.join_code = generate_join_code()
    profile.save(update_fields=['join_code', 'updated_at'])
    messages.success(request, f'کد تازه {member.display_name}: {profile.formatted_code}')
    return _back(request, 'panel:team')


@manager_required
@require_POST
def team_edit(request, pk):
    member = get_object_or_404(CompanyMember.objects.select_related('user', 'company'), pk=pk)
    if not _guard_member(request, member):
        return _back(request, 'panel:team')
    form = MembershipUpdateForm(request.POST, instance=member)
    if form.is_valid():
        updated = form.save(commit=False)
        if updated.user_id == request.user.id and not is_manager(request.user):
            updated.role = Role.MANAGER
        updated.save()
        messages.success(request, f'اطلاعات {member.display_name} به‌روز شد.')
    else:
        messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return _back(request, 'panel:team')


@manager_required
def panel_employee(request, pk):
    """پرونده یک کارمند: کارتابل‌ها، وظایف، امتیازها و نظرهای مدیر."""
    member = get_object_or_404(
        CompanyMember.objects.select_related('user', 'company', 'approved_by'), pk=pk)
    if not _guard_member(request, member):
        return redirect('panel:team')
    company = member.company
    deals = (
        Deal.objects.filter(owner=member.user, tenant=company)
        .select_related('company', 'contact')
        .order_by('-created_at')
    )
    tasks = (
        Task.objects.filter(assignee=member.user, tenant=company)
        .select_related('contact', 'deal')
        .order_by('-done', 'due_date')
    )
    comments = (
        TaskComment.objects.filter(task__assignee=member.user, task__tenant=company)
        .select_related('task', 'author')
        .order_by('-created_at')[:20]
    )
    scores = (
        DealScore.objects.filter(deal__owner=member.user, deal__tenant=company)
        .select_related('deal', 'scored_by')
        .order_by('-created_at')[:20]
    )
    for task in tasks:
        task.assign_form = TaskAssignForm(initial={'assignee': task.assignee_id}, company=request.active_company)

    return render(request, 'panel/employee.html', {
        'active_page': 'team',
        'profile': member,
        'stats': _member_stats(member.user, company),
        'deals': deals,
        'tasks': tasks,
        'comments': comments,
        'scores': scores,
        'members': assignable_members(request.active_company),
        'priorities': list(Task.Priority.choices),
    })


# ------------------------------------------------------------------ کارتابل‌ها


@manager_required
def panel_board(request):
    """بورد کل کارتابل‌ها با فیلتر فروشنده + امتیاز، انتقال مسئولیت و تطبیق ویس."""
    owner_id = request.GET.get('owner') or ''
    company = request.active_company
    deals_qs = scoped_deals(company).select_related('company', 'contact', 'owner')
    if owner_id.isdigit():
        deals_qs = deals_qs.filter(owner_id=int(owner_id))
    deals = list(deals_qs)
    score_map = _score_map(deals)
    deal_ids = [d.pk for d in deals]

    # تطبیق ویس: وظایف هر کارتابل، آخرین مکالمهٔ هر کارتابل و فایل‌های منتظر پوشه
    folder_files = audio_files_in_folder()
    tasks_by_deal, latest_call, pending_calls = {}, {}, []
    if deal_ids:
        for task in scoped_tasks(company).filter(deal_id__in=deal_ids).order_by('-created_at'):
            tasks_by_deal.setdefault(task.deal_id, []).append(task)
        for call in CallSession.objects.filter(deal_id__in=deal_ids).order_by('-created_at')[:600]:
            latest_call.setdefault(call.deal_id, call)
            if call.status in (CallSession.Status.PENDING, CallSession.Status.PROCESSING):
                pending_calls.append(call.pk)
        pending_calls = pending_calls[:60]

    for deal in deals:
        deal.score_map = score_map.get(deal.pk, {})
        deal.score_form = DealScoreForm(deal=deal, prefix='score')
        deal.assign_form = DealAssignForm(initial={'owner': deal.owner_id}, company=company)
        deal.latest_call = latest_call.get(deal.pk)
        deal.audit_tasks = tasks_by_deal.get(deal.pk, [])

    return render(request, 'panel/board.html', {
        'active_page': 'board',
        'columns': _deal_columns(deals),
        'members': assignable_members(company),
        'selected_owner': owner_id,
        'total': len(deals),
        'total_value': sum(d.value for d in deals),
        'stages': list(Deal.Stage.choices),
        'folder_files': folder_files,
        'pending_calls': pending_calls,
    })


@manager_required
@require_POST
def deal_move(request, pk):
    """تغییر جایگاه کارتابل توسط مدیر — حتی از «ناموفق» به مراحل قبلی."""
    deal = get_object_or_404(Deal, pk=pk)
    if not _guard_deal(request, deal):
        return _back(request, 'panel:board')
    stage = request.POST.get('stage')
    if stage not in dict(Deal.Stage.choices):
        messages.error(request, 'مرحله انتخاب‌شده معتبر نیست.')
        return _back(request, 'panel:board')

    old_label = deal.get_stage_display()
    deal.stage = stage
    deal.save(update_fields=['stage'])
    deal.recalculate_final_score()
    messages.success(
        request,
        f'جایگاه «{deal.title}» از «{old_label}» به «{deal.get_stage_display()}» تغییر کرد.',
    )
    return _back(request, 'panel:board')


SCORE_PREFIX = 'score'


def _score_post(request):
    """دادهٔ امتیاز را با یا بدون پیشوند فرم می‌خواند.

    قالب‌ها فیلدها را با پیشوند ``score-`` رندر می‌کنند، اما بعضی فرم‌ها
    ممکن است بدون پیشوند ارسال شوند؛ هر دو حالت پشتیبانی می‌شود.
    """
    from django.http import QueryDict

    data = QueryDict('', mutable=True)
    for name in ('stage', 'score', 'note'):
        value = request.POST.get(f'{SCORE_PREFIX}-{name}')
        if value is None:
            value = request.POST.get(name)
        if value is not None:
            data[f'{SCORE_PREFIX}-{name}'] = value
    return data


@manager_required
@require_POST
def deal_score(request, pk):
    """ثبت/ویرایش امتیاز مدیر به یک مرحله از کارتابل."""
    deal = get_object_or_404(Deal, pk=pk)
    if not _guard_deal(request, deal):
        return _back(request, 'panel:board')
    payload = _score_post(request)
    stage = payload.get(f'{SCORE_PREFIX}-stage')
    if stage not in dict(Deal.Stage.choices):
        messages.error(request, 'مرحله نامعتبر است.')
        return _back(request, 'panel:board')

    existing = DealScore.objects.filter(deal=deal, stage=stage).first()
    form = DealScoreForm(
        payload,
        instance=existing,
        deal=deal,
        prefix=SCORE_PREFIX,
    )
    if form.is_valid():
        score = form.save(commit=False)
        score.deal = deal
        score.scored_by = request.user
        score.save()
        # اگر کارتابل تمام‌شده است، امتیاز نهایی با هر امتیاز تازه به‌روز می‌شود.
        deal.recalculate_final_score()
        messages.success(request, f'امتیاز مرحله «{score.get_stage_display()}» ثبت شد.')
    else:
        messages.error(request, 'امتیاز باید عددی بین ۱ تا ۱۰ باشد.')
    return _back(request, 'panel:board')


@manager_required
@require_POST
def score_delete(request, pk, score_pk):
    deal = get_object_or_404(Deal, pk=pk)
    if not _guard_deal(request, deal):
        return _back(request, 'panel:board')
    score = get_object_or_404(DealScore, pk=score_pk, deal_id=pk)
    label = score.get_stage_display()
    score.delete()
    # با حذف یک امتیاز، امتیاز نهایی کل فرایند باید بازمحاسبه شود.
    deal.recalculate_final_score()
    messages.success(request, f'امتیاز مرحله «{label}» حذف شد؛ امتیاز کل بازمحاسبه شد.')
    return _back(request, 'panel:board')


@manager_required
@require_POST
def deal_assign(request, pk):
    """انتقال مالکیت کارتابل از یک فروشنده به فروشنده دیگر."""
    deal = get_object_or_404(Deal, pk=pk)
    if not _guard_deal(request, deal):
        return _back(request, 'panel:board')
    form = DealAssignForm(request.POST, company=request.active_company)
    if not form.is_valid():
        messages.error(request, 'فروشنده انتخاب‌شده معتبر نیست (باید عضو همین شرکت باشد).')
        return _back(request, 'panel:board')
    owner = form.cleaned_data['owner']
    old = deal.owner
    deal.owner = owner
    deal.save(update_fields=['owner'])
    if owner is None:
        messages.success(request, f'کارتابل «{deal.title}» بدون مسئول ماند.')
    elif old and old.pk != owner.pk:
        messages.success(request, f'کارتابل «{deal.title}» از {_who(old)} به {_who(owner)} منتقل شد.')
    else:
        messages.success(request, f'کارتابل «{deal.title}» به {_who(owner)} سپرده شد.'.replace('', ''))
    return _back(request, 'panel:board')


def _who(user):
    return user.get_full_name() or user.username


@manager_required
@require_POST
def deal_voice_audit(request, pk):
    """ثبت درخواست تطبیق ویس برای یک کارتابل، مستقیم از بورد مدیر.

    فایل صوتی (آپلود یا انتخاب از پوشهٔ media/calls) به همان کارتابل وصل و
    در صف تحلیل AI Worker قرار می‌گیرد؛ نتیجه روی کارتابل نمایش داده می‌شود.
    """
    deal = get_object_or_404(Deal, pk=pk)
    if not _guard_deal(request, deal):
        return _back(request, 'panel:board')
    company = getattr(request, 'active_company', None)
    form = DealVoiceAuditForm(
        request.POST, request.FILES, company=company, deal=deal,
        folder_files=audio_files_in_folder(),
    )
    if not form.is_valid():
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, f'تطبیق ویس «{deal.title}»: {err}')
        return _back(request, 'panel:board')

    call = CallSession(
        tenant=deal.tenant or company,
        title=form.cleaned_data.get('title') or f'تطبیق ویس — {deal.title}',
        member=deal.owner,
        deal=deal,
        task=form.cleaned_data.get('task'),
        status=CallSession.Status.PENDING,
        created_by=request.user,
    )
    upload = form.cleaned_data.get('audio')
    if upload:
        call.audio = upload
    else:
        call.audio.name = form.cleaned_data['folder_audio']
    call.save()
    callaudit_services.refresh_snapshot(call)

    msg = f'درخواست تطبیق ویس کارتابل «{deal.title}» ثبت شد و در صف تحلیل قرار گرفت.'
    if getattr(settings, 'CALLAUDIT_AUTO_START_WORKER', True):
        ok, wmsg = callaudit_services.spawn_worker()
        msg += f' {wmsg}' if ok else ''
    messages.success(request, msg)
    return _back(request, 'panel:board')


# ------------------------------------------------------------------ وظایف


@manager_required
def panel_tasks(request):
    """همه وظایف تیم با فیلتر کارمند، امکان نظر و انتقال."""
    assignee_id = request.GET.get('assignee') or ''
    state = request.GET.get('state') or ''
    tasks_qs = scoped_tasks(request.active_company).select_related('assignee', 'created_by', 'contact', 'deal')
    if assignee_id.isdigit():
        tasks_qs = tasks_qs.filter(assignee_id=int(assignee_id))
    if state == 'open':
        tasks_qs = tasks_qs.filter(done=False)
    elif state == 'done':
        tasks_qs = tasks_qs.filter(done=True)
    tasks = list(tasks_qs.order_by('-done', 'due_date'))

    today = timezone.localdate()
    groups = {'overdue': [], 'today': [], 'upcoming': [], 'later': [], 'done': []}
    for task in tasks:
        if task.done:
            groups['done'].append(task)
        elif task.due_date and task.due_date < today:
            groups['overdue'].append(task)
        elif task.due_date == today:
            groups['today'].append(task)
        elif task.due_date:
            groups['upcoming'].append(task)
        else:
            groups['later'].append(task)

    for task in tasks:
        task.comment_form = TaskCommentForm()
        task.assign_form = TaskAssignForm(initial={'assignee': task.assignee_id}, company=request.active_company)

    return render(request, 'panel/tasks.html', {
        'active_page': 'tasks',
        'groups': groups,
        'counts': {key: len(value) for key, value in groups.items()},
        'members': assignable_members(request.active_company),
        'selected_assignee': assignee_id,
        'state': state,
        'form': PanelTaskForm(company=request.active_company, deal_queryset=scoped_deals(request.active_company)),
        'priorities': list(Task.Priority.choices),
    })


@manager_required
def panel_task_create(request):
    if request.method == 'POST':
        form = PanelTaskForm(request.POST, deal_queryset=scoped_deals(request.active_company))
        if form.is_valid():
            task = form.save(commit=False)
            task.created_by = request.user
            task.tenant = getattr(request, 'active_company', None)
            task.save()
            messages.success(request, f'وظیفه «{task.title}» برای {task.assignee or "تیم"} ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return _back(request, 'panel:tasks')


@manager_required
@require_POST
def task_assign(request, pk):
    """انتقال وظیفه از یک کارمند به کارمند دیگر."""
    task = get_object_or_404(Task.objects.select_related('assignee'), pk=pk)
    if not _guard_task(request, task):
        return _back(request, 'panel:tasks')
    form = TaskAssignForm(request.POST, company=request.active_company)
    if not form.is_valid():
        messages.error(request, 'کارمند انتخاب‌شده معتبر نیست (باید عضو همین شرکت باشد).')
        return _back(request, 'panel:tasks')
    assignee = form.cleaned_data['assignee']
    old = task.assignee
    task.assignee = assignee
    task.save(update_fields=['assignee'])
    if assignee is None:
        messages.success(request, f'وظیفه «{task.title}» بدون مسئول ماند.')
    elif old and old.pk != assignee.pk:
        messages.success(request, f'وظیفه «{task.title}» از {_who(old)} به {_who(assignee)} منتقل شد.')
    else:
        messages.success(request, f'وظیفه «{task.title}» به {_who(assignee)} سپرده شد.'.replace('', ''))
    return _back(request, 'panel:tasks')


@manager_required
@require_POST
def task_comment(request, pk):
    """ثبت نظر مدیر روی یک وظیفه."""
    task = get_object_or_404(Task, pk=pk)
    if not _guard_task(request, task):
        return _back(request, 'panel:tasks')
    form = TaskCommentForm(request.POST)
    if form.is_valid():
        comment = form.save(commit=False)
        comment.task = task
        comment.author = request.user
        comment.save()
        messages.success(request, 'نظر شما روی وظیفه ثبت شد.')
    else:
        messages.error(request, 'متن نظر خالی است.')
    return _back(request, 'panel:tasks')


# ------------------------------------------------------------------ امتیازها


@manager_required
def panel_scores(request):
    """جدول امتیازها: روند هر کارتابل و امتیاز نهایی خودکار."""
    owner_id = request.GET.get('owner') or ''
    state = request.GET.get('state') or ''
    deals_qs = scoped_deals(request.active_company).select_related('owner', 'company').prefetch_related('scores')
    if owner_id.isdigit():
        deals_qs = deals_qs.filter(owner_id=int(owner_id))
    if state == 'scored':
        deals_qs = deals_qs.filter(final_score__isnull=False)
    elif state == 'unscored':
        deals_qs = deals_qs.filter(stage__in=FINAL, final_score__isnull=True)
    elif state == 'final':
        deals_qs = deals_qs.filter(stage__in=FINAL)

    deals = list(deals_qs.order_by('-created_at'))
    ranked = []
    for member in assignable_members(request.active_company):
        stats = _member_stats(member, request.active_company)
        if stats['scored_count']:
            ranked.append({'user': member, **stats})
    ranked.sort(key=lambda r: (-(r['avg_score'] or 0), -r['won_count']))

    for deal in deals:
        deal.score_form = DealScoreForm(deal=deal, prefix='score')

    return render(request, 'panel/scores.html', {
        'active_page': 'scores',
        'deals': deals,
        'ranking': ranked,
        'members': assignable_members(request.active_company),
        'selected_owner': owner_id,
        'state': state,
        'stages': list(Deal.Stage.choices),
        'unscored_count': sum(1 for d in deals if d.is_final and d.final_score is None),
    })
