import functools

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator


def paginate(request, queryset, per_page=10):
    """Same behaviour as the old copy-pasted blocks, in one place."""
    paginator = Paginator(queryset, per_page)
    page = request.GET.get('page')
    try:
        return paginator.page(page)
    except PageNotAnInteger:
        return paginator.page(1)
    except EmptyPage:
        return paginator.page(paginator.num_pages)


def client_ip(request):
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', 'unknown')


def rate_limited(request, key, limit=5, window=3600):
    """True when this IP already used up `limit` hits for `key` within `window` seconds."""
    cache_key = f'rl:{key}:{client_ip(request)}'
    hits = cache.get(cache_key, 0)
    if hits >= limit:
        return True
    cache.set(cache_key, hits + 1, window)
    return False


def form_errors_to_messages(request, form):
    for field, errors in form.errors.items():
        label = form.fields[field].label if field in form.fields and form.fields[field].label else field
        for err in errors:
            messages.error(request, err if field == '__all__' else f'{label}: {err}')


def staff_required(view):
    """Any logged-in team member (admin or verification team)."""
    return login_required(view)


def admin_required(view):
    """Logged in AND role = Admin (or superuser). Verification-team users get a 403."""
    @functools.wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not (user.is_superuser or getattr(user, 'user_type', '1') == '1'):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper
