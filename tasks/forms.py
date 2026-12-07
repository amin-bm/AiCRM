from django import forms

from .models import Task


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ['title', 'due_date', 'priority', 'contact', 'deal']
        widgets = {'due_date': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from contacts.models import Contact
        from deals.models import Deal

        self.fields['contact'].queryset = Contact.objects.order_by('first_name', 'last_name')
        self.fields['contact'].required = False
        self.fields['deal'].queryset = Deal.objects.order_by('-created_at')
        self.fields['deal'].required = False
