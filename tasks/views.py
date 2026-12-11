"""وظایف و کارهای تیمی — با سطح دسترسی و امکان واگذاری بین کارمندها."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.scoping import can_manage_task, is_manager, visible_deals, visible_tasks

from .forms import TaskForm
from .models import Task


def _group(tasks, today):
    """دسته‌بندی وظایف باز: عقب‌افتاده / امروز / آینده / بدون سررسید."""
    open_tasks = [t for t in tasks if not t.done]
    return {
        'overdue': [t for t in open_tasks if t.due_date and t.due_date < today],
        'today_tasks': [t for t in open_tasks if t.due_date == today],
        'upcoming': [t for t in open_tasks if t.due_date and t.due_date > today],
        'later': [t for t in open_tasks if t.due_date is None],
        'done': [t for t in tasks if t.done][:20],
    }


@login_required
def task_list(request):
    user = request.user
    allowed = visible_deals(user, request.active_company)
    tasks = list(
        visible_tasks(user, request.active_company).select_related('contact', 'deal', 'assignee', 'created_by')
    )
    context = _group(tasks, timezone.localdate())
    context.update(
        {
            'form': TaskForm(user=user, company=request.active_company, deal_queryset=allowed),
            'task_forms': [
                (t, TaskForm(instance=t, user=user, company=request.active_company, deal_queryset=allowed)) for t in tasks
            ],
            'manager': is_manager(user, request.active_company),
        }
    )
    return render(request, 'tasks/task_list.html', context)


@login_required
def task_create(request):
    user = request.user
    if request.method == 'POST':
        form = TaskForm(request.POST, user=user, company=request.active_company, deal_queryset=visible_deals(user, request.active_company))
        if form.is_valid():
            task = form.save(commit=False)
            task.created_by = user
            task.tenant = request.active_company  # تنانت = شرکت جاری
            if task.assignee_id is None:
                task.assignee = user
            task.save()
            messages.success(request, 'وظیفه جدید ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('tasks:list')


@login_required
def task_update(request, pk):
    user = request.user
    task = get_object_or_404(visible_tasks(user, request.active_company), pk=pk)
    if not can_manage_task(user, task, request.active_company):
        messages.error(request, 'فقط مدیر یا مسئول وظیفه می‌تواند آن را ویرایش کند.')
        return redirect('tasks:list')
    if request.method == 'POST':
        form = TaskForm(request.POST, instance=task, user=user, company=request.active_company, deal_queryset=visible_deals(user, request.active_company))
        if form.is_valid():
            form.save()
            messages.success(request, 'وظیفه به‌روزرسانی شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('tasks:list')


@login_required
def task_delete(request, pk):
    user = request.user
    task = get_object_or_404(visible_tasks(user, request.active_company), pk=pk)
    if not can_manage_task(user, task, request.active_company):
        messages.error(request, 'فقط مدیر یا مسئول وظیفه می‌تواند آن را حذف کند.')
        return redirect('tasks:list')
    if request.method == 'POST':
        task.delete()
        messages.success(request, 'وظیفه حذف شد.')
    return redirect('tasks:list')


@login_required
@require_POST
def task_toggle(request, pk):
    user = request.user
    task = get_object_or_404(visible_tasks(user, request.active_company), pk=pk)
    if not can_manage_task(user, task, request.active_company):
        return JsonResponse({'ok': False, 'error': 'permission'}, status=403)
    task.done = not task.done
    task.save(update_fields=['done'])
    return JsonResponse({'ok': True, 'done': task.done})
