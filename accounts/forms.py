from django.contrib.auth.forms import AuthenticationForm


class IdentifierAuthenticationForm(AuthenticationForm):
    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        self.fields["username"].label = "Email or phone number"
        self.fields["username"].widget.attrs.update({
            "autocomplete": "username",
            "placeholder": "you@example.com or +254712345678",
        })
        self.fields["password"].widget.attrs.update({
            "autocomplete": "current-password",
        })
