# attendance/templatetags/template_filters.py

from django import template

register = template.Library()

STATUS_BADGES = {
    'PRESENT': 'badge-success',
    'ABSENT': 'badge-danger',
    'LATE': 'badge-warning',
    'LEAVE': 'badge-info',
}


@register.filter
def present_count(records):
    return records.filter(status='PRESENT').count()


@register.filter
def absent_count(records):
    return records.filter(status='ABSENT').count()


@register.filter
def status_badge(status):
    """CSS class for an attendance status badge."""
    return STATUS_BADGES.get(status, 'badge-info')


@register.filter
def rate_class(rate):
    """Traffic-light class for an attendance percentage."""
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        return 'rate-low'
    if rate >= 85:
        return 'rate-high'
    if rate >= 70:
        return 'rate-mid'
    return 'rate-low'
