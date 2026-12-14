from django.contrib.auth import get_user_model

from apps.registry.models import Person

from .models import OwnerAccount

# Obviously fake credentials, created only by seed_demo under DEBUG.
DEMO_ACCOUNTS = (
    ("ivan@example.com", "demo-ivan", "Demo-Ivan-2026!"),
    ("maria@example.com", "demo-maria", "Demo-Maria-2026!"),
)


def seed_owner_accounts(write) -> list[tuple[str, str]]:
    User = get_user_model()
    created = []
    for email, username, password in DEMO_ACCOUNTS:
        person = Person.objects.filter(email=email).first()
        if person is None:
            write(f"Демо акаунт „{username}“ пропуснат: няма лице с имейл {email}.")
            continue
        user, _ = User.objects.get_or_create(username=username, defaults={"email": email})
        user.set_password(password)
        user.save(update_fields=["password"])
        OwnerAccount.objects.get_or_create(person=person, defaults={"user": user})
        created.append((username, password))
    return created
