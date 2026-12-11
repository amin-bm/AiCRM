from django import forms

from core.jalali import JalaliDateField
from .models import Task


class TaskForm(forms.ModelForm):
    """فرم وظیفه. «مسئول انجام» فقط برای مدیر قابل انتخاب است."""

    assignee = forms.ModelChoiceField(
        label='مسئول انجام',
        required=False,
        queryset=None,  # در __init__ پر می‌شود
    )
    # ورودی شمسی: کاربر «۱۴۰۵/۰۹/۱۷» می‌بیند و می‌نویسد، دیتابیس میلادی می‌گیرد.
    due_date = JalaliDateField(label='سررسید', required=False)

    class Meta:
        model = Task
        fields = ['title', 'due_date', 'priority', 'contact', 'deal']

    def __init__(self, *args, user=None, company=None, deal_queryset=None, **kwargs):
        """deal_queryset: کارتابل‌هایی که کاربر مجاز به دیدنشان است."""
        self.user = user
        super().__init__(*args, **kwargs)
        from accounts.scoping import assignable_members, is_manager, scoped_choice_qs
        from contacts.models import Contact
        from deals.models import Deal

        # فقط مشتریان شرکت جاری قابل انتخاب‌اند (+ انتخاب‌شدهٔ همین رکورد هنگام ویرایش).
        self.fields['contact'].queryset = scoped_choice_qs(
            Contact.objects.all(), company, self.instance.contact_id
        ).order_by('first_name', 'last_name')
        self.fields['contact'].required = False

        deals = deal_queryset if deal_queryset is not None else Deal.objects.all()
        self.fields['deal'].queryset = deals.order_by('-created_at')
        self.fields['deal'].required = False

        if user is not None and is_manager(user, company):
            # فقط اعضای شرکت جاری قابل انتخاب‌اند.
            self.fields['assignee'].queryset = assignable_members(company)
        else:
            self.fields.pop('assignee')
