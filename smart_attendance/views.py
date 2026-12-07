"""Friendly error pages that keep the site chrome (instead of Django's bare defaults)."""

from django.shortcuts import render


def permission_denied(request, exception=None):
    return render(request, 'errors/error.html', {
        'code': 403, 'title': 'Access denied',
        'message': 'You do not have permission to view this page.',
    }, status=403)


def page_not_found(request, exception=None):
    return render(request, 'errors/error.html', {
        'code': 404, 'title': 'Page not found',
        'message': "We couldn't find what you were looking for. It may have been moved or deleted.",
    }, status=404)


def server_error(request):
    return render(request, 'errors/error.html', {
        'code': 500, 'title': 'Something went wrong',
        'message': 'An unexpected error occurred. It has been logged - please try again.',
    }, status=500)
