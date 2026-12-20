from django import template

register = template.Library()


@register.filter
def usd(value, mode="signed"):
    if mode == "absolute":
        value = abs(value)
    return f"{'−' if value < 0 else ''}${abs(value):,.2f}"
