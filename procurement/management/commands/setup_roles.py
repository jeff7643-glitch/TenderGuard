from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError


ROLE_PERMISSIONS = {
    "Tender data importer": (
        "view_tender",
        "import_tender",
        "view_importbatch",
    ),
    "Tender publisher": (
        "view_tender",
        "change_tender",
        "publish_tender",
        "view_importbatch",
    ),
    "Citizen report reviewer": (
        "view_citizenreport",
        "change_citizenreport",
    ),
    "Audit viewer": (
        "view_tender",
        "view_importbatch",
        "view_auditevent",
    ),
}


class Command(BaseCommand):
    help = "Create or update TenderGuard staff groups with least-privilege permissions."

    def handle(self, *args, **options):
        for role_name, codenames in ROLE_PERMISSIONS.items():
            group, _created = Group.objects.get_or_create(name=role_name)
            permissions = Permission.objects.filter(
                content_type__app_label="procurement",
                codename__in=codenames,
            )
            found = set(permissions.values_list("codename", flat=True))
            missing = set(codenames) - found
            if missing:
                raise CommandError(
                    f"Permissions missing for {role_name}: {', '.join(sorted(missing))}. "
                    "Run migrations first."
                )
            group.permissions.set(permissions)
            self.stdout.write(f"Configured {role_name}.")
