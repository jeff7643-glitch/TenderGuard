from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .models import UserManager


class EmailOrPhoneBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        user_model = get_user_model()
        identifier = username or kwargs.get("identifier")
        if not identifier or not password:
            return None
        try:
            normalized, _email, _phone_number = UserManager.normalize_identifier(identifier)
        except ValueError:
            user_model().set_password(password)
            return None
        try:
            user = user_model._default_manager.get(identifier=normalized)
        except user_model.DoesNotExist:
            user_model().set_password(password)
            return None
        if (
            user.check_password(password)
            and self.user_can_authenticate(user)
            and (user.is_staff or user.contact_verified_at is not None)
        ):
            return user
        return None
