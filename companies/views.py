from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from .forms import CompanyForm
from .models import Company


@login_required
def company_list(request):
    q = request.GET.get('q', '').strip()
    companies = Company.objects.all()
    if q:
        companies = companies.filter(
            Q(name__icontains=q) | Q(industry__icontains=q) | Q(city__icontains=q)
        )
    company_forms = [(c, CompanyForm(instance=c)) for c in companies]
    return render(
        request,
        'companies/company_list.html',
        {'companies': companies, 'q': q, 'form': CompanyForm(), 'company_forms': company_forms},
    )


@login_required
def company_create(request):
    if request.method == 'POST':
        form = CompanyForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, f'شرکت «{form.instance.name}» با موفقیت ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('companies:list')


@login_required
def company_update(request, pk):
    company = get_object_or_404(Company, pk=pk)
    if request.method == 'POST':
        form = CompanyForm(request.POST, instance=company)
        if form.is_valid():
            form.save()
            messages.success(request, 'تغییرات شرکت ذخیره شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('companies:list')


@login_required
def company_delete(request, pk):
    company = get_object_or_404(Company, pk=pk)
    if request.method == 'POST':
        name = company.name
        company.delete()
        messages.success(request, f'شرکت «{name}» حذف شد.')
    return redirect('companies:list')
