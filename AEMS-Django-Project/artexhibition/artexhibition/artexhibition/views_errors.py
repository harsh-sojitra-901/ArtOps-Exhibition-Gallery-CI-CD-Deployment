from django.shortcuts import render


def not_found(request, exception=None):
    return render(request, '404.html', status=404)


def forbidden(request, exception=None):
    return render(request, '403.html', status=403)


def server_error(request):
    # standalone template: must not depend on the database or context processors
    from django.http import HttpResponseServerError
    from django.template import loader
    return HttpResponseServerError(loader.get_template('500.html').render({}))
