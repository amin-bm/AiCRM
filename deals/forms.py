from django import forms

from .models import Deal


class DealForm(forms.ModelForm):
    class Meta:
        model = Deal
        fields = ['title', 'company', 'contact', 'value', 'stage', 'expected_close', 'notes']
        widgets = {
            'expected_close': forms.DateInput(attrs={'type': 'date'}),
            'notes': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from companies.models import Company
        from contacts.models import Contact

        self.fields['company'].queryset = Company.objects.order_by('name')
        self.fields['company'].required = False
        self.fields['contact'].queryset = Contact.objects.order_by('first_name', 'last_name')
        self.fields['contact'].required = False
