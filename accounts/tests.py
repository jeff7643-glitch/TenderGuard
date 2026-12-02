from django.contrib.auth import authenticate, get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory, TestCase
from django.utils import timezone

from .models import UserManager

User = get_user_model()


class AccountIdentifierTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_email_and_phone_identifiers_are_normalized(self):
        self.assertEqual(
            UserManager.normalize_identifier("  Person@Example.com  "),
            ("person@example.com", "person@example.com", None),
        )
        self.assertEqual(
            UserManager.normalize_identifier("+254 712-345-678"),
            ("+254712345678", None, "+254712345678"),
        )
        with self.assertRaisesRegex(ValueError, "E.164"):
            UserManager.normalize_identifier("0712345678")

    def test_unverified_citizen_cannot_authenticate_until_contact_is_verified(self):
        user = User.objects.create_user(
            identifier="person@example.test",
            password="Correct-Horse-Battery-1",
        )
        request = RequestFactory().post("/citizens/login/")
        self.assertIsNone(authenticate(
            request,
            username="PERSON@EXAMPLE.TEST",
            password="Correct-Horse-Battery-1",
        ))

        user.contact_verified_at = timezone.now()
        user.is_active = True
        user.save(update_fields=("contact_verified_at", "is_active"))
        self.assertEqual(
            authenticate(
                request,
                username="PERSON@EXAMPLE.TEST",
                password="Correct-Horse-Battery-1",
            ),
            user,
        )

    def test_citizen_login_accepts_verified_phone_and_password(self):
        user = User.objects.create_user(
            identifier="+254712345678",
            password="Correct-Horse-Battery-1",
            contact_verified_at=timezone.now(),
            is_active=True,
        )
        client = Client()
        response = client.post(
            "/citizens/login/",
            {"username": "+254 712 345 678", "password": "Correct-Horse-Battery-1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")
        self.assertEqual(int(client.session["_auth_user_id"]), user.pk)

    def test_public_registration_is_not_collecting_contacts_until_verification_is_ready(self):
        client = Client()
        response = client.get("/citizens/register/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registration is paused")
        self.assertNotContains(response, 'name="email"')
        self.assertNotContains(response, 'name="phone_number"')
        self.assertEqual(client.post("/citizens/register/").status_code, 405)

    def test_citizen_account_cannot_be_activated_without_verified_contact(self):
        user = User(
            identifier="not-verified@example.test",
            email="not-verified@example.test",
            is_active=True,
        )
        with self.assertRaises(ValidationError):
            user.full_clean()
