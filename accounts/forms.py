# -*- coding: utf-8 -*-
"""فرم‌های حساب کاربری.

ثبت‌نام عمداً «بدون شرکت» است: هیچ نام/لیستی از شرکت‌ها اینجا وجود ندارد
(حریم خصوصی شرکت‌ها). هر کاربر کد اختصاصی می‌گیرد و مدیر شرکت با همان کد،
کاربر را به تیمش اضافه می‌کند (view ``team_add`` در پنل).
"""
import re

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from companies.models import Company

from .models import CompanyMember, Role


class RegistrationForm(UserCreationForm):
    """ثبت‌نام سادهٔ همه (مدیر/کارمند بعداً در شرکت مشخص می‌شود)."""

    email = forms.EmailField(required=False, label='ایمیل')
    phone = forms.CharField(max_length=20, required=False, label='شماره تماس')

    class Meta:
        model = User
        fields = ('username', 'first_name', 'last_name', 'email')
        labels = {
            'username': 'نام کاربری',
            'first_name': 'نام',
            'last_name': 'نام خانوادگی',
        }

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip()
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('این ایمیل قبلاً ثبت شده است.')
        return email

    def save(self, commit=True):
        user = super().save(commit=commit)
        profile = getattr(user, 'profile', None)
        if profile is not None:
            profile.phone = self.cleaned_data.get('phone', '')
            profile.save(update_fields=['phone', 'updated_at'])
        return user


class CompanyCreateForm(forms.ModelForm):
    """ساخت شرکت جدید توسط کاربر (از صفحهٔ انتظار یا پنل)."""

    class Meta:
        model = Company
        fields = ('name', 'industry', 'city')
        labels = {'name': 'نام شرکت', 'industry': 'صنعت', 'city': 'شهر'}

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if Company.objects.filter(name__iexact=name).exists():
            raise forms.ValidationError('شرکتی با این نام از قبل وجود دارد.')
        return name


class JoinCodeForm(forms.Form):
    """افزودن کاربر به شرکت جاری با «کد اختصاصی» او."""

    code = forms.CharField(max_length=12, label='کد اختصاصی کاربر')
    role = forms.ChoiceField(choices=Role.choices, initial=Role.EMPLOYEE, label='نقش در شرکت')

    def clean_code(self):
        # فاصله و خط تیره را تحمل می‌کند: «ABCD-EFGH» هم accepted است.
        return re.sub(r'[\s-]', '', self.cleaned_data['code']).upper()


class MembershipUpdateForm(forms.ModelForm):
    """ویرایش عضویت یک کاربر در شرکت جاری (نقش/وضعیت/واحد/سمت)."""

    class Meta:
        model = CompanyMember
        fields = ('role', 'status', 'department', 'position')
