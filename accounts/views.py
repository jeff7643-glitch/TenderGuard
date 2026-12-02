from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from .forms import IdentifierAuthenticationForm


class CitizenLoginView(LoginView):
    template_name = "registration/citizen_login.html"
    form_class = IdentifierAuthenticationForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return self.get_redirect_url() or reverse("home")


class CitizenLogoutView(LogoutView):
    next_page = "home"


@require_GET
def citizen_registration(request):
    return render(request, "registration/citizen_register.html")
