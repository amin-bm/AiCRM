from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import UserProfile


class RegistrationForm(UserCreationForm):
    """فرم ثبت‌نام با انتخاب جایگاه: مدیر یا کارمند."""

    first_name = forms.CharField(label='نام', max_length=60, required=False)
    last_name = forms.CharField(label='نام خانوادگی', max_length=60, required=False)
    email = forms.EmailField(label='ایمیل', required=False)
    role = forms.ChoiceField(
        label='جایگاه شما در شرکت',
        choices=UserProfile.Role.choices,
        widget=forms.RadioSelect(attrs={'class': 'role-radio'}),
    )
    position = forms.CharField(label='سمت شغلی', max_length=80, required=False)
    phone = forms.CharField(label='شماره تماس', max_length=20, required=False)

    class Meta:
        model = User
        fields = ('username', 'first_name', 'last_name', 'email', 'password1', 'password2')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['role'].initial = UserProfile.Role.EMPLOYEE
        self.fields['username'].help_text = 'فقط حروف انگلیسی، عدد و @./+-_'
        for name in ('username', 'first_name', 'last_name', 'email', 'position', 'phone'):
            self.fields[name].widget.attrs.update({'class': 'input'})
        self.fields['password1'].widget.attrs.update({'class': 'input', 'autocomplete': 'new-password'})
        self.fields['password2'].widget.attrs.update({'class': 'input', 'autocomplete': 'new-password'})

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        if email and User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('این ایمیل قبلاً ثبت شده است.')
        return email

    def clean_username(self):
        return self.cleaned_data['username'].strip().lower()

    def save(self, commit=True):
        user = super().save(commit=False)
        user.first_name = self.cleaned_data.get('first_name', '')
        user.last_name = self.cleaned_data.get('last_name', '')
        user.email = self.cleaned_data.get('email', '')
        if commit:
            user.save()
        return user


class JoinCodeForm(forms.Form):
    """مدیر کد عضویت کارمند را وارد می‌کند تا او را به تیم اضافه کند."""

    code = forms.CharField(
        label='کد عضویت کارمند',
        max_length=8,
        min_length=8,
        widget=forms.TextInput(attrs={'class': 'input code-input', 'placeholder': 'مثلاً K7QM2X4P', 'autocomplete': 'off'}),
    )

    def clean_code(self):
        code = self.cleaned_data['code'].strip().upper().replace(' ', '').replace('-', '')
        if not code:
            raise forms.ValidationError('کد عضویت را وارد کنید.')
        return code


class EmployeeUpdateForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ('position', 'phone', 'note', 'role', 'status')
        widgets = {'note': forms.Textarea(attrs={'rows': 3, 'class': 'input'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('position', 'phone'):
            self.fields[name].widget.attrs.update({'class': 'input'})
