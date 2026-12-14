from django import template
from django.template.defaultfilters import floatformat

register = template.Library()


@register.filter
def eur(value) -> str:
    return f"{floatformat(value, 2)} €"
