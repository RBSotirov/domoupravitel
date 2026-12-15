from apps.accounts.models import OwnerAccount
from apps.registry.models import Occupancy

PREF_FIELD = {
    "announcement": "email_announcements",
    "issue": "email_issues",
    "statement": "email_statements",
}


def building_owner_accounts(building, on_date, *, pref: str):
    """Active, non-staff owner accounts with an email and the preference on."""
    owners = (
        Occupancy.objects.owners()
        .active_on(on_date)
        .filter(unit__entrance__building=building)
        .values("person_id")
    )
    return (
        OwnerAccount.objects.filter(
            person_id__in=owners,
            user__is_active=True,
            user__is_staff=False,
            user__is_superuser=False,
            **{PREF_FIELD[pref]: True},
        )
        .exclude(user__email="")
        .select_related("user", "person")
        .distinct()
        .order_by("pk")
    )


def still_wants(row) -> bool:
    """Re-check at send time: the user may have unsubscribed or changed the address."""
    user = row.user
    if user is None or not user.is_active:
        return False
    if user.email.casefold() != row.to_email.casefold():
        return False
    account = OwnerAccount.objects.filter(user=user).first()
    if account is None:
        return False
    return getattr(account, PREF_FIELD[row.kind])
