from django import forms

from .models import Company


class CompanyForm(forms.ModelForm):
    class Meta:
        model = Company
        fields = ['name', 'industry', 'city', 'website', 'description']
        widgets = {'description': forms.Textarea(attrs={'rows': 3})}
