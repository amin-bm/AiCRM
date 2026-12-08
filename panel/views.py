"""پنل مدیریت: عملکرد تیم، وظایف، کارتابل‌ها و امتیازدهی."""
from decimal import Decimal

from django.contrib import messages
from django.db.models import Avg, Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.decorators import manager_required
from accounts.forms import EmployeeUpdateForm, JoinCodeForm
from accounts.models import UserProfile, generate_join_code
from accounts.scoping import assignable_members, is_manager
from deals.models import Deal, DealScore
from deals.stages import OPEN_STAGES, STAGE_COLORS
from tasks.models import Task, TaskComment

from .forms import DealAssignForm, DealScoreForm, PanelTaskForm, TaskAssignForm, TaskCommentForm

FINAL = ('won', 'lost')


# ------------------------------------------------------------------ ابزارها


def _back(request, fallback):
    """بعد از POST به همان صفحه‌ای برگرد که کاربر از آن آمده (فقط مسیرهای داخلی)."""
    target = request.POST.get('next') or request.GET.get('next') or fallback
    if isinstance(target, str) and target.startswith('/') and not target.startswith('//'):
        return redirect(target)
    return redirect(fallback)


def _member_stats(user):
    """آمار یک عضو تیم: معاملات، ارزش، امتیاز و پیشرفت وظایف."""
    today = timezone.localdate()
    deals = Deal.objects.filter(owner=user)
    tasks = Task.objects.filter(assignee=user)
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


def _member_rows(profiles):
    """ردیف آمار برای هر کارمند (برای جدول عملکرد تیم)."""
    rows = []
    for profile in profiles:
        row = {'profile': profile}
        row.update(_member_stats(profile.user))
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
    profiles = list(UserProfile.objects.select_related('user').all())
    employees = [p for p in profiles if p.is_employee]
    pending = [p for p in employees if p.status == UserProfile.Status.PENDING]
    blocked = [p for p in employees if p.status == UserProfile.Status.BLOCKED]
    active = [p for p in employees if p.status == UserProfile.Status.ACTIVE]

    deals = Deal.objects.select_related('owner')
    total_deals = deals.count()
    open_value = deals.filter(stage__in=OPEN_STAGES).aggregate(t=Sum('value'))['t'] or 0
    won_count = deals.filter(stage=Deal.Stage.WON).count()
    won_value = deals.filter(stage=Deal.Stage.WON).aggregate(t=Sum('value'))['t'] or 0
    lost_count = deals.filter(stage=Deal.Stage.LOST).count()
    avg_final = deals.filter(final_score__isnull=False).aggregate(a=Avg('final_score'))['a']
    avg_final = Decimal(str(avg_final)).quantize(Decimal('0.1')) if avg_final is not None else None
    unscored = deals.filter(stage__in=FINAL, final_score__isnull=True).count()

    tasks = Task.objects.select_related('assignee')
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
        'rows': _member_rows(employees),
        'pipeline': _pipeline(deals),
        'pending_profiles': pending[:6],
        'recent_scores': (
            DealScore.objects.select_related('deal', 'scored_by')
            .order_by('-created_at')[:8]
        ),
        'recent_deals': deals.order_by('-created_at')[:8],
        'recent_tasks': tasks.order_by('-created_at')[:8],
    }
    return render(request, 'panel/dashboard.html', context)


# ------------------------------------------------------------------ تیم


@manager_required
def panel_team(request):
    profiles = UserProfile.objects.select_related('user', 'approved_by').all()
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    if query:
        profiles = profiles.filter(
            Q(user__username__icontains=query)
            | Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(position__icontains=query)
            | Q(join_code__icontains=query)
        )
    if status in dict(UserProfile.Status.choices):
        profiles = profiles.filter(status=status)

    profiles = list(profiles)
    stats = {p.user_id: _member_stats(p.user) for p in profiles}
    return render(request, 'panel/team.html', {
        'active_page': 'team',
        'profiles': profiles,
        'stats': stats,
        'add_form': JoinCodeForm(),
        'edit_forms': [(p, EmployeeUpdateForm(instance=p)) for p in profiles],
        'status_choices': UserProfile.Status.choices,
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
    profile = (
        UserProfile.objects.select_related('user')
        .filter(join_code=code, role=UserProfile.Role.EMPLOYEE)
        .first()
    )
    if profile is None:
        messages.error(request, 'این کد عضویت پیدا نشد. مطمئن شوید کارمند آن را درست خوانده باشد.')
    elif profile.status == UserProfile.Status.ACTIVE:
        messages.info(request, f'{profile.display_name} قبلاً به تیم اضافه شده است.')
    else:
        profile.approve(request.user)
        messages.success(request, f'{profile.display_name} به تیم اضافه و تأیید شد.')
    return redirect('panel:team')


@manager_required
@require_POST
def team_approve(request, pk):
    profile = get_object_or_404(UserProfile.objects.select_related('user'), pk=pk)
    if profile.is_manager:
        messages.error(request, 'نقش مدیر نیازی به تأیید ندارد.')
    elif profile.status == UserProfile.Status.ACTIVE:
        messages.info(request, f'{profile.display_name} قبلاً تأیید شده است.')
    else:
        profile.approve(request.user)
        messages.success(request, f'{profile.display_name} تأیید شد.')
    return _back(request, 'panel:team')


@manager_required
@require_POST
def team_status(request, pk):
    """غیرفعال/فعال کردن دسترسی یک کارمند."""
    profile = get_object_or_404(UserProfile.objects.select_related('user'), pk=pk)
    if profile.user_id == request.user.id:
        messages.error(request, 'نمی‌توانید دسترسی خودتان را غیرفعال کنید.')
        return _back(request, 'panel:team')
    if profile.status == UserProfile.Status.ACTIVE:
        profile.status = UserProfile.Status.BLOCKED
        messages.success(request, f'دسترسی {profile.display_name} غیرفعال شد.')
    else:
        profile.status = UserProfile.Status.ACTIVE
        profile.approved_by = profile.approved_by or request.user
        messages.success(request, f'دسترسی {profile.display_name} فعال شد.')
    profile.save(update_fields=['status', 'approved_by', 'updated_at'])
    return _back(request, 'panel:team')


@manager_required
@require_POST
def team_regen_code(request, pk):
    """صدور کد عضویت تازه برای کارمند (کد قبلی بی‌اعتبار می‌شود)."""
    profile = get_object_or_404(UserProfile.objects.select_related('user'), pk=pk)
    if profile.is_manager:
        messages.error(request, 'مدیر کد عضویت ندارد.')
        return _back(request, 'panel:team')
    profile.join_code = generate_join_code()
    profile.save(update_fields=['join_code', 'updated_at'])
    messages.success(request, f'کد تازه {profile.display_name}: {profile.formatted_code}')
    return _back(request, 'panel:team')


@manager_required
@require_POST
def team_edit(request, pk):
    profile = get_object_or_404(UserProfile.objects.select_related('user'), pk=pk)
    form = EmployeeUpdateForm(request.POST, instance=profile)
    if form.is_valid():
        updated = form.save(commit=False)
        if updated.user_id == request.user.id and not is_manager(request.user):
            updated.role = UserProfile.Role.MANAGER
        updated.save()
        messages.success(request, f'اطلاعات {profile.display_name} به‌روز شد.')
    else:
        messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return _back(request, 'panel:team')


@manager_required
def panel_employee(request, pk):
    """پرونده یک کارمند: کارتابل‌ها، وظایف، امتیازها و نظرهای مدیر."""
    profile = get_object_or_404(UserProfile.objects.select_related('user', 'approved_by'), pk=pk)
    deals = (
        Deal.objects.filter(owner=profile.user)
        .select_related('company', 'contact')
        .order_by('-created_at')
    )
    tasks = (
        Task.objects.filter(assignee=profile.user)
        .select_related('contact', 'deal')
        .order_by('-done', 'due_date')
    )
    comments = (
        TaskComment.objects.filter(task__assignee=profile.user)
        .select_related('task', 'author')
        .order_by('-created_at')[:20]
    )
    scores = (
        DealScore.objects.filter(deal__owner=profile.user)
        .select_related('deal', 'scored_by')
        .order_by('-created_at')[:20]
    )
    for task in tasks:
        task.assign_form = TaskAssignForm(initial={'assignee': task.assignee_id})

    return render(request, 'panel/employee.html', {
        'active_page': 'team',
        'profile': profile,
        'stats': _member_stats(profile.user),
        'deals': deals,
        'tasks': tasks,
        'comments': comments,
        'scores': scores,
        'members': assignable_members(),
        'priorities': list(Task.Priority.choices),
    })


# ------------------------------------------------------------------ کارتابل‌ها


@manager_required
def panel_board(request):
    """بورد کل کارتابل‌ها با فیلتر فروشنده + امکان امتیاز و انتقال مسئولیت."""
    owner_id = request.GET.get('owner') or ''
    deals_qs = Deal.objects.select_related('company', 'contact', 'owner')
    if owner_id.isdigit():
        deals_qs = deals_qs.filter(owner_id=int(owner_id))
    deals = list(deals_qs)
    score_map = _score_map(deals)
    for deal in deals:
        deal.score_map = score_map.get(deal.pk, {})

    for deal in deals:
        deal.score_form = DealScoreForm(deal=deal, prefix='score')
        deal.assign_form = DealAssignForm(initial={'owner': deal.owner_id})

    return render(request, 'panel/board.html', {
        'active_page': 'board',
        'columns': _deal_columns(deals),
        'members': assignable_members(),
        'selected_owner': owner_id,
        'total': len(deals),
        'total_value': sum(d.value for d in deals),
        'stages': list(Deal.Stage.choices),
    })


@manager_required
@require_POST
def deal_move(request, pk):
    """تغییر جایگاه کارتابل توسط مدیر — حتی از «ناموفق» به مراحل قبلی."""
    deal = get_object_or_404(Deal, pk=pk)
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
    form = DealAssignForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'فروشنده انتخاب‌شده معتبر نیست.')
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


# ------------------------------------------------------------------ وظایف


@manager_required
def panel_tasks(request):
    """همه وظایف تیم با فیلتر کارمند، امکان نظر و انتقال."""
    assignee_id = request.GET.get('assignee') or ''
    state = request.GET.get('state') or ''
    tasks_qs = Task.objects.select_related('assignee', 'created_by', 'contact', 'deal')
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
        task.assign_form = TaskAssignForm(initial={'assignee': task.assignee_id})

    return render(request, 'panel/tasks.html', {
        'active_page': 'tasks',
        'groups': groups,
        'counts': {key: len(value) for key, value in groups.items()},
        'members': assignable_members(),
        'selected_assignee': assignee_id,
        'state': state,
        'form': PanelTaskForm(),
        'priorities': list(Task.Priority.choices),
    })


@manager_required
def panel_task_create(request):
    if request.method == 'POST':
        form = PanelTaskForm(request.POST)
        if form.is_valid():
            task = form.save(commit=False)
            task.created_by = request.user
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
    form = TaskAssignForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'کارمند انتخاب‌شده معتبر نیست.')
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
    deals_qs = Deal.objects.select_related('owner', 'company').prefetch_related('scores')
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
    for member in assignable_members():
        stats = _member_stats(member)
        if stats['scored_count']:
            ranked.append({'user': member, **stats})
    ranked.sort(key=lambda r: (-(r['avg_score'] or 0), -r['won_count']))

    for deal in deals:
        deal.score_form = DealScoreForm(deal=deal, prefix='score')

    return render(request, 'panel/scores.html', {
        'active_page': 'scores',
        'deals': deals,
        'ranking': ranked,
        'members': assignable_members(),
        'selected_owner': owner_id,
        'state': state,
        'stages': list(Deal.Stage.choices),
        'unscored_count': sum(1 for d in deals if d.is_final and d.final_score is None),
    })
