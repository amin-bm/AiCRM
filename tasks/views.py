from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import TaskForm
from .models import Task


@login_required
def task_list(request):
    today = timezone.localdate()
    tasks = Task.objects.select_related('contact', 'deal')
    open_tasks = [t for t in tasks if not t.done]
    context = {
        'overdue': [t for t in open_tasks if t.due_date and t.due_date < today],
        'today_tasks': [t for t in open_tasks if t.due_date == today],
        'upcoming': [t for t in open_tasks if t.due_date and t.due_date > today],
        'later': [t for t in open_tasks if t.due_date is None],
        'done': [t for t in tasks if t.done][:20],
        'form': TaskForm(),
        'task_forms': [(t, TaskForm(instance=t)) for t in tasks],
    }
    return render(request, 'tasks/task_list.html', context)


@login_required
def task_create(request):
    if request.method == 'POST':
        form = TaskForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'وظیفه جدید ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('tasks:list')


@login_required
def task_update(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if request.method == 'POST':
        form = TaskForm(request.POST, instance=task)
        if form.is_valid():
            form.save()
            messages.success(request, 'وظیفه به‌روزرسانی شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('tasks:list')


@login_required
def task_delete(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if request.method == 'POST':
        task.delete()
        messages.success(request, 'وظیفه حذف شد.')
    return redirect('tasks:list')


@login_required
@require_POST
def task_toggle(request, pk):
    task = get_object_or_404(Task, pk=pk)
    task.done = not task.done
    task.save(update_fields=['done'])
    return JsonResponse({'ok': True, 'done': task.done})
