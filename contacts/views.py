from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from companies.models import Company

from .forms import ContactForm
from .models import Contact


@login_required
def contact_list(request):
    q = request.GET.get('q', '').strip()
    contacts = Contact.objects.select_related('company').all()
    if q:
        contacts = contacts.filter(
            Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone__icontains=q)
            | Q(company__name__icontains=q)
        )
    contact_forms = [(c, ContactForm(instance=c)) for c in contacts]
    return render(
        request,
        'contacts/contact_list.html',
        {'contacts': contacts, 'q': q, 'form': ContactForm(), 'contact_forms': contact_forms},
    )


@login_required
def contact_create(request):
    if request.method == 'POST':
        form = ContactForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, f'مشتری «{form.instance.full_name}» ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('contacts:list')


@login_required
def contact_update(request, pk):
    contact = get_object_or_404(Contact, pk=pk)
    if request.method == 'POST':
        form = ContactForm(request.POST, instance=contact)
        if form.is_valid():
            form.save()
            messages.success(request, 'تغییرات مشتری ذخیره شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('contacts:list')


@login_required
def contact_delete(request, pk):
    contact = get_object_or_404(Contact, pk=pk)
    if request.method == 'POST':
        name = contact.full_name
        contact.delete()
        messages.success(request, f'مشتری «{name}» حذف شد.')
    return redirect('contacts:list')
