"""Permission checks for the sidebar and the dashboard.

Each check delegates to the admin that owns the page, or mirrors that page's own guard (the source
is named next to each mirror). `test_nav_matches_page_access` pins them against the real pages.
"""

from django.contrib import admin
from django.core.exceptions import PermissionDenied


def model_admin(model):
    """The admin registered for `model` at call time, or None."""
    return admin.site._registry.get(model)


def can_view(request, model) -> bool:
    registered = model_admin(model)
    return registered is not None and registered.has_view_permission(request)


def can_add(request, model) -> bool:
    registered = model_admin(model)
    return registered is not None and registered.has_add_permission(request)


def passes(model, guard: str, request) -> bool:
    """Run the registered admin's own page guard (it raises `PermissionDenied`)."""
    registered = model_admin(model)
    if registered is None:
        return False
    try:
        getattr(registered, guard)(request)
    except PermissionDenied:
        return False
    return True


def can_generate_charges(request) -> bool:
    # Mirrors PeriodAdmin.generate_view.
    return request.user.has_perms(("billing.add_charge", "billing.add_period"))


def can_send_statements(request) -> bool:
    # Mirrors NotificationsBuildingAdmin.statements_view.
    return request.user.has_perm("notifications.send_statements")


def can_import_units(request, building) -> bool:
    # Mirrors BuildingAdmin.import_units_view.
    from apps.registry.models import Building

    building_admin = model_admin(Building)
    return (
        building_admin is not None
        and building_admin.has_change_permission(request, building)
        and request.user.has_perms(
            ("registry.add_unit", "registry.change_unit", "registry.add_entrance")
        )
    )
