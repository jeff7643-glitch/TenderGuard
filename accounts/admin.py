from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import ReadOnlyPasswordHashField
from django.contrib.auth.password_validation import validate_password

from .models import User, UserManager


class UserCreationAdminForm(forms.ModelForm):
    password1 = forms.CharField(label="Password", widget=forms.PasswordInput)
    password2 = forms.CharField(label="Confirm password", widget=forms.PasswordInput)

    class Meta:
        model = User
        fields = ("identifier", "is_staff", "is_superuser", "is_active")

    def clean_identifier(self):
        try:
            identifier, _email, _phone_number = UserManager.normalize_identifier(
                self.cleaned_data["identifier"]
            )
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error
        return identifier

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "The passwords do not match.")
        if password1:
            validate_password(password1, self.instance)
        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=False)
        identifier, email, phone_number = UserManager.normalize_identifier(
            self.cleaned_data["identifier"]
        )
        user.identifier = identifier
        user.email = email
        user.phone_number = phone_number
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
            self.save_m2m()
        return user


class UserChangeAdminForm(forms.ModelForm):
    password = ReadOnlyPasswordHashField()

    class Meta:
        model = User
        fields = "__all__"

    def clean_password(self):
        return self.initial["password"]


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = UserChangeAdminForm
    add_form = UserCreationAdminForm
    list_display = ("identifier", "email", "phone_number", "is_staff", "is_active")
    list_filter = ("is_staff", "is_active", "is_superuser")
    search_fields = ("identifier", "email", "phone_number")
    ordering = ("identifier",)
    readonly_fields = (
        "email", "phone_number", "contact_verified_at", "last_login", "date_joined",
    )
    filter_horizontal = ("groups", "user_permissions")
    fieldsets = (
        (None, {"fields": ("identifier", "password")}),
        ("Contact verification", {
            "fields": ("email", "phone_number", "contact_verified_at"),
        }),
        ("Permissions", {
            "fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions"),
        }),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {
            "classes": ("wide",),
            "fields": ("identifier", "password1", "password2", "is_staff", "is_superuser", "is_active"),
        }),
    )

    def save_model(self, request, obj, form, change):
        if not obj.is_staff and obj.is_active and not obj.contact_verified_at:
            obj.is_active = False
            self.message_user(
                request,
                "A citizen account cannot be activated before its email or phone is verified.",
                level=messages.WARNING,
            )
        super().save_model(request, obj, form, change)
