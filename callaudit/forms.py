# -*- coding: utf-8 -*-
"""فرم‌های ورود فایل مکالمه: آپلود مستقیم یا برداشتن از پوشهٔ media/calls."""
from pathlib import Path

from django import forms
from django.conf import settings

from accounts.models import Role  # noqa: F401  (برای خوانایی)
from accounts.scoping import assignable_members, scoped_deals, scoped_tasks

from .models import CallSession

ALLOWED_AUDIO_EXT = {
    '.wav', '.mp3', '.m4a', '.ogg', '.opus', '.flac', '.webm', '.mp4', '.aac',
}


def audio_files_in_folder():
    """فایل‌های صوتی موجود در پوشهٔ media/calls که هنوز به مکالمه‌ای وصل نشده‌اند."""
    calls_dir = Path(settings.MEDIA_ROOT) / 'calls'
    if not calls_dir.is_dir():
        return []
    attached = set(
        CallSession.objects.filter(audio__startswith='calls/')
        .values_list('audio', flat=True)
    )
    out = []
    for p in sorted(calls_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in ALLOWED_AUDIO_EXT:
            rel = f'calls/{p.name}'
            if rel not in attached:
                out.append((rel, p.name, p.stat().st_size))
    return out


class _CallBaseForm(forms.Form):
    title = forms.CharField(
        label='عنوان مکالمه', max_length=160, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'مثلاً: تماس پیگیری با مشتری الف'}),
    )
    member = forms.ModelChoiceField(label='فروشنده', queryset=None, required=False)
    deal = forms.ModelChoiceField(
        label='کارتابل مرتبط', queryset=None, required=False,
    )
    task = forms.ModelChoiceField(label='وظیفه مرتبط', queryset=None, required=False)
    call_date = forms.DateTimeField(
        label='تاریخ مکالمه', required=False,
        widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}),
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'],
    )

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['member'].queryset = assignable_members(company)
        self.fields['deal'].queryset = scoped_deals(company)
        self.fields['task'].queryset = scoped_tasks(company)


class CallUploadForm(_CallBaseForm):
    audio = forms.FileField(label='فایل صوتی مکالمه')

    def clean_audio(self):
        f = self.cleaned_data['audio']
        ext = Path(f.name).suffix.lower()
        if ext not in ALLOWED_AUDIO_EXT:
            raise forms.ValidationError(
                'پسوند فایل پشتیبانی نمی‌شود. فرمت‌های مجاز: ' + ', '.join(sorted(ALLOWED_AUDIO_EXT))
            )
        if f.size > 500 * 1024 * 1024:
            raise forms.ValidationError('حجم فایل بیش از ۵۰۰ مگابایت است.')
        return f


class CallImportForm(_CallBaseForm):
    audio = forms.ChoiceField(label='فایل از پوشهٔ مکالمات')

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, company=company, **kwargs)
        choices = [(rel, name) for rel, name, _size in audio_files_in_folder()]
        self.fields['audio'].choices = choices
        if not choices:
            self.fields['audio'].help_text = (
                'پوشهٔ media/calls خالی است یا همهٔ فایل‌ها وارد شده‌اند.'
            )

    def clean_audio(self):
        rel = self.cleaned_data['audio']
        path = Path(settings.MEDIA_ROOT) / rel
        if not path.is_file():
            raise forms.ValidationError('فایل انتخاب‌شده در پوشه پیدا نشد.')
        return rel


class DealVoiceAuditForm(forms.Form):
    """«تطبیق ویس با کارتابل» — درخواست مدیر از بورد برای یک کارتابل مشخص.

    مدیر یا فایل صوتی را آپلود می‌کند یا یکی از فایل‌های منتظر در پوشهٔ
    media/calls را انتخاب می‌کند؛ دقیقاً یکی از دو لازم است.
    """
    title = forms.CharField(label='عنوان مکالمه', max_length=160, required=False)
    task = forms.ModelChoiceField(label='وظیفه مرتبط', queryset=None, required=False)
    audio = forms.FileField(label='آپلود فایل صوتی', required=False)
    folder_audio = forms.CharField(label='فایل از پوشهٔ مکالمات', required=False)

    def __init__(self, *args, company=None, deal=None, folder_files=None, **kwargs):
        super().__init__(*args, **kwargs)
        tasks = scoped_tasks(company)
        if deal is not None:
            tasks = tasks.filter(deal=deal)
        self.fields['task'].queryset = tasks
        # فهرست فایل‌های پوشه از بیرون تزریق می‌شود تا برای هر کارتابل
        # دوباره پیمایش پوشه و کوئری دیتابیس انجام نشود.
        self.folder_files = list(folder_files or [])

    def clean_audio(self):
        f = self.cleaned_data.get('audio')
        if not f:
            return f
        ext = Path(f.name).suffix.lower()
        if ext not in ALLOWED_AUDIO_EXT:
            raise forms.ValidationError(
                'پسوند فایل پشتیبانی نمی‌شود. فرمت‌های مجاز: ' + ', '.join(sorted(ALLOWED_AUDIO_EXT))
            )
        if f.size > 500 * 1024 * 1024:
            raise forms.ValidationError('حجم فایل بیش از ۵۰۰ مگابایت است.')
        return f

    def clean_folder_audio(self):
        rel = (self.cleaned_data.get('folder_audio') or '').strip()
        if not rel:
            return ''
        if rel not in {r for r, _n, _s in self.folder_files}:
            raise forms.ValidationError(
                'فایل انتخاب‌شده در پوشهٔ مکالمات نیست یا قبلاً وارد سیستم شده است.'
            )
        return rel

    def clean(self):
        cleaned = super().clean()
        if bool(cleaned.get('audio')) == bool(cleaned.get('folder_audio')):
            raise forms.ValidationError(
                'فایل صوتی را آپلود کنید یا از پوشهٔ مکالمات انتخاب نمایید؛ دقیقاً یکی از دو.'
            )
        return cleaned
