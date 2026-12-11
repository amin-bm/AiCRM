# -*- coding: utf-8 -*-
"""مشتریان (مخاطبان) — کاملاً در بستر «شرکت فعال» (با سوییچ شرکت تغییر می‌کند)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from accounts.scoping import scoped_contacts

from .forms import ContactForm
from .models import Contact


@login_required
def contact_list(request):
    """فقط مشتریان شرکت جاری (+ سوپرکاربر: همه)."""
    q = request.GET.get('q', '').strip()
    contacts = scoped_contacts(request.active_company).select_related('company')
    if q:
        contacts = contacts.filter(
            Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone__icontains=q)
            | Q(company__name__icontains=q)
        )
    company = getattr(request, 'active_company', None)
    contact_forms = [(c, ContactForm(instance=c, company=company)) for c in contacts]
    return render(
        request,
        'contacts/contact_list.html',
        {'contacts': contacts, 'q': q, 'form': ContactForm(company=company),
         'contact_forms': contact_forms},
    )


@login_required
def contact_create(request):
    if request.method == 'POST':
        form = ContactForm(request.POST, company=getattr(request, 'active_company', None))
        if form.is_valid():
            contact = form.save(commit=False)
            # تنانت = شرکت فعال؛ سوپرکاربر بدون شرکت ← بی‌تنانت (فقط خودش می‌بیند).
            contact.tenant = getattr(request, 'active_company', None)
            contact.save()
            messages.success(request, f'مشتری «{contact.full_name}» ثبت شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('contacts:list')


def _scoped_contact_or_404(request, pk):
    """مشتریِ شرکت جاری؛ مشتریِ شرکت دیگر ← 404 (سوپرکاربر: همه)."""
    return get_object_or_404(scoped_contacts(request.active_company), pk=pk)


@login_required
def contact_update(request, pk):
    contact = _scoped_contact_or_404(request, pk)
    if request.method == 'POST':
        form = ContactForm(request.POST, instance=contact,
                           company=getattr(request, 'active_company', None))
        if form.is_valid():
            form.save()
            messages.success(request, 'تغییرات مشتری ذخیره شد.')
        else:
            messages.error(request, 'لطفاً خطاهای فرم را برطرف کنید.')
    return redirect('contacts:list')


@login_required
def contact_delete(request, pk):
    contact = _scoped_contact_or_404(request, pk)
    if request.method == 'POST':
        name = contact.full_name
        contact.delete()
        messages.success(request, f'مشتری «{name}» حذف شد.')
    return redirect('contacts:list')
