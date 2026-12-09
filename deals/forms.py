from django import forms

from core.jalali import JalaliDateField
from .models import Deal


class DealForm(forms.ModelForm):
    """فرم کارتابل. فیلد «فروشنده مسئول» فقط برای مدیر نمایش داده می‌شود."""

    owner = forms.ModelChoiceField(
        label='فروشنده مسئول',
        required=False,
        queryset=None,  # در __init__ پر می‌شود
    )
    # ورودی شمسی: کاربر «۱۴۰۵/۰۹/۱۷» می‌بیند و می‌نویسد، دیتابیس میلادی می‌گیرد.
    expected_close = JalaliDateField(label='تاریخ بسته‌شدن مورد انتظار', required=False)

    class Meta:
        model = Deal
        fields = ['title', 'company', 'contact', 'value', 'stage', 'expected_close', 'notes']
        widgets = {
            'notes': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        from accounts.scoping import assignable_members, is_manager
        from companies.models import Company
        from contacts.models import Contact

        self.fields['company'].queryset = Company.objects.order_by('name')
        self.fields['company'].required = False
        self.fields['contact'].queryset = Contact.objects.order_by('first_name', 'last_name')
        self.fields['contact'].required = False

        if user is not None and is_manager(user):
            # مدیر می‌تواند کارتابل را به هر عضو تیم بسپارد.
            self.fields['owner'].queryset = assignable_members()
        else:
            # کارمند حق واگذاری ندارد؛ فیلد حذف می‌شود تا owner دست‌نخورده بماند.
            self.fields.pop('owner')
