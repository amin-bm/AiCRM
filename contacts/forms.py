from django import forms

from .models import Contact


class ContactForm(forms.ModelForm):
    class Meta:
        model = Contact
        fields = ['first_name', 'last_name', 'position', 'company', 'email', 'phone', 'notes']
        widgets = {'notes': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, company=None, **kwargs):
        """company: شرکت فعال؛ فقط شرکت‌های مشتری همان سازمان قابل انتخاب‌اند."""
        super().__init__(*args, **kwargs)
        from accounts.scoping import scoped_choice_qs
        from companies.models import Company

        # + انتخاب‌شدهٔ همین رکورد هنگام ویرایش (حتی اگر بیرون لیست باشد)
        self.fields['company'].queryset = scoped_choice_qs(
            Company.objects.all(), company, self.instance.company_id
        ).order_by('name')
        self.fields['company'].required = False
