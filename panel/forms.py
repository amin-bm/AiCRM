"""فرم‌های پنل مدیریت."""
from django import forms

from accounts.scoping import assignable_members, scoped_choice_qs
from core.jalali import JalaliDateField
from deals.models import Deal, DealScore
from tasks.models import Task, TaskComment


class DealScoreForm(forms.ModelForm):
    """امتیاز مدیر به یک مرحله از کارتابل."""

    class Meta:
        model = DealScore
        fields = ('stage', 'score', 'note')
        widgets = {'note': forms.Textarea(attrs={'rows': 2, 'class': 'input'})}

    def __init__(self, *args, deal=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.deal = deal
        self.fields['stage'].widget.attrs.update({'class': 'input'})
        self.fields['score'].choices = [(i, f'{i} از ۱۰') for i in range(1, 11)]
        self.fields['score'].widget.attrs.update({'class': 'input'})
        if deal is not None:
            order = [key for key, _ in Deal.Stage.choices]
            current = order.index(deal.stage) if deal.stage in order else len(order) - 1
            allowed = [
                key for key in order[: current + 1]
                if key not in ('won', 'lost') or key == deal.stage
            ]
            labels = dict(Deal.Stage.choices)
            self.fields['stage'].choices = [(key, labels[key]) for key in allowed]
            if not self.instance.pk:
                self.fields['stage'].initial = deal.stage


class DealAssignForm(forms.Form):
    """انتقال مالکیت کارتابل به فروشنده دیگر (فقط اعضای همان شرکت)."""

    owner = forms.ModelChoiceField(
        queryset=None, label='فروشنده مسئول', required=False, empty_label='بدون مسئول (تیم)',
    )

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['owner'].queryset = assignable_members(company)
        self.fields['owner'].widget.attrs.update({'class': 'input'})


class TaskAssignForm(forms.Form):
    """انتقال وظیفه از یک کارمند به کارمند دیگر (فقط اعضای همان شرکت)."""

    assignee = forms.ModelChoiceField(
        queryset=None, label='مسئول انجام', required=False, empty_label='بدون مسئول',
    )

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assignee'].queryset = assignable_members(company)
        self.fields['assignee'].widget.attrs.update({'class': 'input'})


class TaskCommentForm(forms.ModelForm):
    """نظر مدیر روی یک وظیفه."""

    class Meta:
        model = TaskComment
        fields = ('body',)
        widgets = {
            'body': forms.Textarea(attrs={
                'rows': 3, 'class': 'input',
                'placeholder': 'نظر خود را درباره این وظیفه بنویسید…',
            })
        }


class PanelTaskForm(forms.ModelForm):
    """وظیفه‌ای که مدیر برای کارمندی ایجاد می‌کند."""

    # ورودی شمسی: مدیر «۱۴۰۵/۰۹/۱۷» می‌بیند و می‌نویسد، دیتابیس میلادی می‌گیرد.
    due_date = JalaliDateField(label='سررسید', required=False)

    class Meta:
        model = Task
        fields = ('title', 'due_date', 'priority', 'assignee', 'contact', 'deal')

    def __init__(self, *args, company=None, deal_queryset=None, **kwargs):
        """company: برای محدودکردن لیست اعضا به شرکت جاری.
        deal_queryset: کارتابل‌های مجازِ همان شرکت."""
        super().__init__(*args, **kwargs)
        from contacts.models import Contact

        self.fields['title'].widget.attrs.update({'class': 'input'})
        # فقط مشتریان شرکت جاری قابل انتخاب‌اند (+ انتخاب‌شدهٔ همین رکورد هنگام ویرایش).
        self.fields['contact'].queryset = scoped_choice_qs(
            Contact.objects.all(), company, self.instance.contact_id
        ).order_by('first_name', 'last_name')
        self.fields['priority'].widget.attrs.update({'class': 'input'})
        self.fields['assignee'].queryset = assignable_members(company)
        self.fields['assignee'].required = False
        self.fields['assignee'].widget.attrs.update({'class': 'input'})
        self.fields['contact'].required = False
        self.fields['contact'].widget.attrs.update({'class': 'input'})
        deals = deal_queryset if deal_queryset is not None else Deal.objects.all()
        self.fields['deal'].queryset = deals.order_by('-created_at')
        self.fields['deal'].required = False
        self.fields['deal'].widget.attrs.update({'class': 'input'})
