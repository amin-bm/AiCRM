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

    def __init__(self, *args, user=None, company=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        from accounts.scoping import assignable_members, is_manager, scoped_choice_qs
        from companies.models import Company
        from contacts.models import Contact

        # فقط شرکت‌های مشتری/مشتریانِ شرکت جاری قابل انتخاب‌اند
        # (به‌علاوهٔ ردیفِ انتخاب‌شدهٔ همین رکورد، هنگام ویرایش دادهٔ قدیمی).
        self.fields['company'].queryset = scoped_choice_qs(
            Company.objects.all(), company, self.instance.company_id
        ).order_by('name')
        self.fields['company'].required = False
        self.fields['contact'].queryset = scoped_choice_qs(
            Contact.objects.all(), company, self.instance.contact_id
        ).order_by('first_name', 'last_name')
        self.fields['contact'].required = False

        if user is not None and is_manager(user, company):
            # مدیر می‌تواند کارتابل را به هر عضوِ شرکت جاری بسپارد.
            self.fields['owner'].queryset = assignable_members(company)
        else:
            # کارمند حق واگذاری ندارد؛ فیلد حذف می‌شود تا owner دست‌نخورده بماند.
            self.fields.pop('owner')
