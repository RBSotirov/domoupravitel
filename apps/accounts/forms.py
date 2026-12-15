from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from apps.billing.models import Period

from .models import OwnerAccount


class LoginForm(AuthenticationForm):
    remember_me = forms.BooleanField(required=False, label="Запомни ме")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Потребителско име или имейл"


class AcceptInvitationForm(forms.Form):
    username = forms.CharField(
        label="Потребителско име",
        max_length=150,
        validators=[get_user_model().username_validator],
    )
    password1 = forms.CharField(
        label="Парола",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Повторете паролата",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, email: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.email = email
        if email and not self.is_bound:
            self.fields["username"].initial = email

    def clean_username(self):
        username = self.cleaned_data["username"]
        if get_user_model().objects.filter(username__iexact=username).exists():
            raise ValidationError("Потребителското име е заето.")
        return username

    def clean(self):
        cleaned = super().clean()
        password1, password2 = cleaned.get("password1"), cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Паролите не съвпадат.")
        elif password1 and password2:
            user = get_user_model()(username=cleaned.get("username", ""), email=self.email)
            try:
                password_validation.validate_password(password1, user=user)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned


class OTPTokenForm(forms.Form):
    token = forms.CharField(label="Код", max_length=16, strip=True)


class OwnerMonthForm(forms.Form):
    month = forms.CharField(
        label="Месец", widget=forms.TextInput(attrs={"type": "month"}), max_length=7
    )

    def __init__(self, *args, today, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today

    def clean_month(self):
        try:
            year, month = Period.parse(self.cleaned_data["month"])
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        if (year, month) > (self.today.year, self.today.month):
            raise ValidationError("Месецът още не е започнал.")
        return year, month


class ForgotPasswordForm(forms.Form):
    identifier = forms.CharField(label="Потребителско име или имейл", max_length=254)


class EmailChangeForm(forms.Form):
    email = forms.EmailField(label="Нов email")
    password = forms.CharField(
        label="Текуща парола",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise ValidationError("Грешна парола.")
        return password

    def clean_email(self):
        email = self.cleaned_data["email"]
        if email.casefold() == self.user.email.casefold():
            raise ValidationError("Това е текущият email.")
        return email


class NotificationPrefsForm(forms.ModelForm):
    class Meta:
        model = OwnerAccount
        fields = ("email_announcements", "email_issues", "email_statements")
