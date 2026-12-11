from django import forms

from .models import Company


class CompanyForm(forms.ModelForm):
    class Meta:
        model = Company
        fields = ['name', 'industry', 'city', 'phone', 'address', 'website', 'description']
        widgets = {'description': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('name', 'industry', 'city', 'phone', 'address', 'website'):
            self.fields[name].widget.attrs.update({'class': 'input'})
