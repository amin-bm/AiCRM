from django import forms

from .models import Contact


class ContactForm(forms.ModelForm):
    class Meta:
        model = Contact
        fields = ['first_name', 'last_name', 'position', 'company', 'email', 'phone', 'notes']
        widgets = {'notes': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from companies.models import Company

        self.fields['company'].queryset = Company.objects.order_by('name')
        self.fields['company'].required = False
