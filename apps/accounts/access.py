from datetime import date
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.registry.models import Building, Occupancy, Unit


def owned_units(user, on_date: date | None = None) -> QuerySet[Unit]:
    """Units the user owns on ``on_date`` (today by default): the single permission point."""
    if not user.is_authenticated:
        return Unit.objects.none()
    on_date = on_date or timezone.localdate()
    owner_rows = (
        Occupancy.objects.owners()
        .active_on(on_date)
        .filter(person__owner_accounts__user=user)
        .values("unit_id")
    )
    return Unit.objects.filter(pk__in=owner_rows)


def owned_buildings(user, on_date: date | None = None) -> QuerySet[Building]:
    return Building.objects.filter(entrances__units__in=owned_units(user, on_date)).distinct()


def owner_unit_required(view):
    @wraps(view)
    def wrapper(request, *args, unit_id, **kwargs):
        units = owned_units(request.user).select_related("entrance__building")
        unit = get_object_or_404(units, pk=unit_id)
        return view(request, *args, unit=unit, **kwargs)

    return login_required(wrapper)


def owner_building_required(view):
    @wraps(view)
    def wrapper(request, *args, building_id, **kwargs):
        building = get_object_or_404(owned_buildings(request.user), pk=building_id)
        return view(request, *args, building=building, **kwargs)

    return login_required(wrapper)
