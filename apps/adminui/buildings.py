"""The building the admin home and the building-specific sidebar links work on."""

from django.urls import reverse

from apps.registry.models import Building

SESSION_KEY = "adminui_building_id"


def all_buildings() -> list[Building]:
    return list(Building.objects.order_by("name", "pk"))


def _requested(request, buildings: list[Building]) -> Building | None:
    """The building named by `?building=<pk>` on the admin home; None if absent or invalid."""
    if request.path != reverse("admin:index"):
        return None
    raw = request.GET.get("building", "")
    if raw.isascii() and raw.isdigit() and len(raw) <= 18:
        for building in buildings:
            if building.pk == int(raw):
                return building
    return None


def current_building(request, buildings: list[Building] | None = None) -> Building | None:
    """The building of this request: a valid `?building=` on the home, else the remembered one if
    it still exists, else the first. Never writes, so the sidebar and the dashboard agree."""
    if buildings is None:
        buildings = all_buildings()
    if not buildings:
        return None
    requested = _requested(request, buildings)
    if requested:
        return requested
    stored = request.session.get(SESSION_KEY)
    for building in buildings:
        if building.pk == stored:
            return building
    return buildings[0]


def select_building(request) -> tuple[Building | None, list[Building]]:
    """Remember the building named by `?building=<pk>`; anything invalid changes nothing."""
    buildings = all_buildings()
    requested = _requested(request, buildings)
    if requested:
        request.session[SESSION_KEY] = requested.pk
    return current_building(request, buildings), buildings
