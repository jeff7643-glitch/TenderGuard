import re

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import models
from django.utils import timezone


PHONE_FORMAT = re.compile(r"^\+[1-9]\d{7,14}$")
PHONE_SEPARATORS = re.compile(r"[\s().-]")


class UserManager(BaseUserManager):
    use_in_migrations = True

    @classmethod
    def normalize_identifier(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Enter an email address or an E.164 phone number.")
        candidate = value.strip()
        if "@" in candidate:
            candidate = cls.normalize_email(candidate).casefold()
            try:
                validate_email(candidate)
            except ValidationError as error:
                raise ValueError("Enter a valid email address.") from error
            return candidate, candidate, None

        phone_number = PHONE_SEPARATORS.sub("", candidate)
        if not PHONE_FORMAT.fullmatch(phone_number):
            raise ValueError("Phone number must use international E.164 format, such as +254712345678.")
        return phone_number, None, phone_number

    def create_user(self, identifier, password=None, **extra_fields):
        normalized, email, phone_number = self.normalize_identifier(identifier)
        supplied_email = extra_fields.pop("email", None)
        supplied_phone = extra_fields.pop("phone_number", None)
        if supplied_email and supplied_email.casefold() != email:
            raise ValueError("Email must match the account identifier.")
        if supplied_phone and supplied_phone != phone_number:
            raise ValueError("Phone number must match the account identifier.")

        user = self.model(
            identifier=normalized,
            email=email,
            phone_number=phone_number,
            **extra_fields,
        )
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.full_clean()
        user.save(using=self._db)
        return user

    def create_superuser(self, identifier, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superusers must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superusers must have is_superuser=True.")
        return self.create_user(identifier, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    identifier = models.CharField(max_length=254, unique=True)
    email = models.EmailField(max_length=254, unique=True, null=True, blank=True)
    phone_number = models.CharField(max_length=16, unique=True, null=True, blank=True)
    contact_verified_at = models.DateTimeField(null=True, blank=True)
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "identifier"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        ordering = ["identifier"]

    def clean(self):
        super().clean()
        try:
            normalized, email, phone_number = UserManager.normalize_identifier(self.identifier)
        except ValueError as error:
            raise ValidationError({"identifier": str(error)}) from error
        self.identifier = normalized
        self.email = email
        self.phone_number = phone_number
        if self.is_active and not self.is_staff and not self.contact_verified_at:
            raise ValidationError({
                "is_active": "Citizen accounts cannot be activated before contact verification."
            })

    def get_username(self):
        return self.identifier

    def __str__(self):
        return self.identifier
