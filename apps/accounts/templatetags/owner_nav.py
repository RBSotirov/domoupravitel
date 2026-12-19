from django import template

from apps.accounts.access import owned_buildings

register = template.Library()


@register.simple_tag
def owner_building_name(user) -> str:
    """Името на сградата в заглавната лента; празно, ако собственикът има повече от една."""
    if not getattr(user, "is_authenticated", False):
        return ""
    names = list(owned_buildings(user).values_list("name", flat=True)[:2])
    return names[0] if len(names) == 1 else ""
