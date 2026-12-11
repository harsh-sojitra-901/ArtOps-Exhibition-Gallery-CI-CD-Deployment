"""
Site views: public pages, login, dashboard and the classic admin CRUD.

Rules every view here follows (these were the root of most old bugs):
  * panel views are login-protected through settings.LOGIN_URL
  * anything that changes data is POST-only (+ CSRF token)
  * objects are looked up with get_object_or_404 (never a bare .get())
  * user input goes through a Form before it touches the database
"""
import logging
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db.models import Count, Q, ProtectedError, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from artapp.forms import (ArtistForm, ArtmediumForm, ArtproductForm, ArttypeForm, EnquiryForm,
                          PageForm, ProfileForm)
from artapp.helpers import admin_required, form_errors_to_messages, paginate, rate_limited
from artapp.models import (Artist, ArtistApplication, ArtistSlot, Artmedium, Artproducts, Arttype,
                           CustomUser, Enquiry, MasterArtwork, Page, Payment)
from artapp.services import attach_to_running_slot

logger = logging.getLogger(__name__)


# ==========================================================================
# PUBLIC SITE
# ==========================================================================
def Index(request):
    public = Artproducts.objects.public().select_related('artist')
    context = {
        'artproducts1': list(public[:12]),
        'works_count': public.count(),
        'artists_count': public.exclude(artist__isnull=True).values('artist').distinct().count(),
        'masters_preview': list(MasterArtwork.objects.filter(is_published=True, master__is_published=True)
                                .select_related('master')[:4]),
    }
    return render(request, 'index.html', context)


def ABOUTUS(request):
    return render(request, 'aboutus.html', {'page': Page.objects.first()})


def CONTACTUS(request):
    return render(request, 'contactus.html', {'page': Page.objects.first()})


def _filtered_products(request):
    """Search / filter / sort for the public catalogue."""
    qs = Artproducts.objects.public().select_related('artist', 'arttype', 'artmedium')
    params = request.GET

    q = params.get('q', '').strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(artist__name__icontains=q) | Q(description__icontains=q))
    if params.get('arttype', '').isdigit():
        qs = qs.filter(arttype_id=int(params['arttype']))
    if params.get('artmedium', '').isdigit():
        qs = qs.filter(artmedium_id=int(params['artmedium']))
    for key, lookup in (('min_price', 'sellingprice__gte'), ('max_price', 'sellingprice__lte')):
        raw = params.get(key, '').strip()
        if raw:
            try:
                qs = qs.filter(**{lookup: Decimal(raw)})
            except (InvalidOperation, ValueError):
                pass
    qs = qs.order_by({
        'price_low': 'sellingprice',
        'price_high': '-sellingprice',
        'title': 'title',
    }.get(params.get('sort'), '-creationdate'), '-id')
    return qs


def ARTPRODUCTLIST(request):
    artproducts = paginate(request, _filtered_products(request), 9)
    keep = request.GET.copy()
    keep.pop('page', None)
    context = {
        'artproducts': artproducts,
        'querystring': keep.urlencode(),
        'filters': request.GET,
        'all_arttypes': Arttype.objects.all(),
        'all_artmediums': Artmedium.objects.all(),
    }
    return render(request, 'artproducts-list.html', context)


def VIEW_SINGLEPRODUCTS(request, id):
    sinprod = get_object_or_404(Artproducts.objects.public().select_related('artist', 'artmedium'), pk=id)
    related = []
    if sinprod.artist_id:
        related = list(Artproducts.objects.public().filter(artist_id=sinprod.artist_id).exclude(pk=sinprod.pk)[:3])
    return render(request, 'single-artproduct-details.html', {'sinprod': sinprod, 'related': related})


def arttype_detail(request, id):
    arttype_id = get_object_or_404(Arttype, id=id)
    artproducts = Artproducts.objects.public().filter(arttype=arttype_id).select_related('artist', 'artmedium')
    return render(request, 'arttype_prodetail.html', {'arttype_id': arttype_id, 'artproducts': artproducts})


def ENQUIRY(request, id):
    sinprod = get_object_or_404(Artproducts.objects.public(), pk=id)
    return render(request, 'enquiry.html', {'sinprod': sinprod})


@require_http_methods(['GET', 'POST'])
def ENQUIRY_DETAILS(request):
    if request.method != 'POST':
        return redirect('art_product_list')

    sinprod = get_object_or_404(Artproducts.objects.public(), pk=request.POST.get('prod_id') or 0)
    if rate_limited(request, 'enquiry', limit=5, window=3600):
        messages.error(request, 'Too many enquiries from your network. Please try again in an hour.')
        return render(request, 'enquiry.html', {'sinprod': sinprod, 'posted': request.POST}, status=429)

    form = EnquiryForm(request.POST)
    if not form.is_valid():
        form_errors_to_messages(request, form)
        return render(request, 'enquiry.html', {'sinprod': sinprod, 'posted': request.POST, 'errors': form.errors})

    enquiry = Enquiry.objects.create(prod_id=sinprod, **{k: v for k, v in form.cleaned_data.items() if k != 'website'})
    return redirect('thank_you', enquirynumber=enquiry.enquirynumber)


def THANKYOU(request, enquirynumber):
    enquiry = get_object_or_404(Enquiry, enquirynumber=enquirynumber)
    return render(request, 'thankyou.html', {'enquirynumber': enquiry.enquirynumber})


# ==========================================================================
# LOGIN / LOGOUT / PROFILE
# ==========================================================================
def LOGIN(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    return render(request, 'login.html', {'next': request.GET.get('next', '')})


@require_POST
def doLogin(request):
    username = request.POST.get('username', '').strip()
    password = request.POST.get('password', '')
    user = authenticate(request, username=username, password=password)
    if user is None or not user.is_active:
        messages.error(request, 'Username or password is not valid')
        return redirect('login')

    login(request, user)
    target = request.POST.get('next', '')
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect('dashboard')


@require_http_methods(['GET', 'POST'])
def doLogout(request):
    logout(request)
    return redirect('login')


@login_required
def DASHBOARD(request):
    now = timezone.now()
    slots = ArtistSlot.objects.select_related('artist', 'plan')
    revenue = Payment.objects.aggregate(t=Sum('amount'))['t'] or Decimal('0')
    context = {
        'artist_count': Artist.objects.count(),
        'type_count': Arttype.objects.count(),
        'med_count': Artmedium.objects.count(),
        'artprod_count': Artproducts.objects.count(),
        'unreadenq_count': Enquiry.objects.filter(status=Enquiry.STATUS_NEW).count(),
        'readenq_count': Enquiry.objects.filter(status=Enquiry.STATUS_ANSWERED).count(),
        'pending_app_count': ArtistApplication.objects.filter(
            status__in=[ArtistApplication.PENDING, ArtistApplication.INFO_NEEDED]).count(),
        'active_slot_count': slots.filter(status=ArtistSlot.ACTIVE, end_date__gte=now).count(),
        'offered_slot_count': slots.filter(status=ArtistSlot.OFFERED).count(),
        'revenue': revenue,
        'expiring_slots': slots.filter(status=ArtistSlot.ACTIVE, end_date__gte=now,
                                       end_date__lte=now + timedelta(days=14)).order_by('end_date')[:8],
        'recent_enquiries': Enquiry.objects.select_related('prod_id')[:5],
    }
    return render(request, 'dashboard.html', context)


@login_required
def ADMIN_PROFILE(request):
    return render(request, 'profile.html', {'user': request.user})


@login_required
@require_POST
def ADMIN_PROFILE_UPDATE(request):
    form = ProfileForm(request.POST, request.FILES, instance=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, 'Your profile has been updated successfully')
    else:
        form_errors_to_messages(request, form)
    return redirect('admin_profile')


@login_required
@require_http_methods(['GET', 'POST'])
def CHANGE_PASSWORD(request):
    if request.method == 'POST':
        current = request.POST.get('cpwd', '')
        new = request.POST.get('npwd', '')
        confirm = request.POST.get('cnpwd')
        user = request.user
        if not user.check_password(current):
            messages.error(request, 'Current password is wrong')
            return redirect('change_password')
        if confirm is not None and confirm != new:
            messages.error(request, 'New password and confirmation do not match')
            return redirect('change_password')
        try:
            validate_password(new, user)
        except ValidationError as exc:
            for err in exc.messages:
                messages.error(request, err)
            return redirect('change_password')
        user.set_password(new)
        user.save()
        update_session_auth_hash(request, user)  # keeps the user logged in
        messages.success(request, 'Password changed successfully')
        return redirect('change_password')
    return render(request, 'change-password.html')


# ==========================================================================
# ARTISTS
# ==========================================================================
@login_required
@require_http_methods(['GET', 'POST'])
def ADD_ARTIST(request):
    if request.method == 'POST':
        form = ArtistForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            messages.success(request, 'Artist details have been created successfully')
            return redirect('add_artist')
        form_errors_to_messages(request, form)
    return render(request, 'add-artist.html')


@login_required
def MANAGE_ARTIST(request):
    return render(request, 'manage-artist.html', {'artists': paginate(request, Artist.objects.all(), 10)})


def _protected_delete(request, obj, redirect_name, what):
    try:
        obj.delete()
        messages.success(request, 'Record deleted successfully')
    except ProtectedError:
        messages.error(request, f'This {what} is still used by other records (artworks or slots). '
                                'Remove or reassign those first.')
    return redirect(redirect_name)


@admin_required
@require_POST
def DELETE_ARTIST(request, id):
    return _protected_delete(request, get_object_or_404(Artist, id=id), 'manage_artist', 'artist')


@login_required
def VIEW_ARTIST(request, id):
    return render(request, 'update_artist.html', {'artist_data': get_object_or_404(Artist, id=id)})


@login_required
@require_POST
def EDIT_ARTIST(request):
    artist = get_object_or_404(Artist, id=request.POST.get('artist_id') or 0)
    form = ArtistForm(request.POST, request.FILES, instance=artist)
    if form.is_valid():
        form.save()
        messages.success(request, 'Artist details have been updated successfully')
        return redirect('manage_artist')
    form_errors_to_messages(request, form)
    return redirect('view_artist', id=artist.id)


# ==========================================================================
# ART TYPE / ART MEDIUM
# ==========================================================================
@login_required
@require_http_methods(['GET', 'POST'])
def ADD_ARTTYPE(request):
    if request.method == 'POST':
        form = ArttypeForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Art type has been created successfully')
            return redirect('add_arttype')
        form_errors_to_messages(request, form)
    return render(request, 'add-arttype.html')


@login_required
@require_http_methods(['GET', 'POST'])
def ADD_ARTMEDIUM(request):
    if request.method == 'POST':
        form = ArtmediumForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Art medium has been created successfully')
            return redirect('add_artmedium')
        form_errors_to_messages(request, form)
    return render(request, 'add-artmedium.html')


@login_required
def MANAGE_ARTTYPE(request):
    return render(request, 'manage-arttype.html', {'arttype': paginate(request, Arttype.objects.all(), 10)})


@login_required
def MANAGE_ARTMEDIUM(request):
    return render(request, 'manage-artmedium.html', {'medium': paginate(request, Artmedium.objects.all(), 10)})


@admin_required
@require_POST
def DELETE_ARTTYPE(request, id):
    return _protected_delete(request, get_object_or_404(Arttype, id=id), 'manage_arttype', 'art type')


@admin_required
@require_POST
def DELETE_ARTMEDIUM(request, id):
    return _protected_delete(request, get_object_or_404(Artmedium, id=id), 'manage_artmedium', 'art medium')


# ==========================================================================
# ART PRODUCTS
# ==========================================================================
def _product_form_page(request, form, title, action, product=None):
    return render(request, 'panel/form.html', {
        'form': form, 'title': title, 'form_action': action, 'multipart': True,
        'hidden': {'pro_id': product.pk} if product else {},
        'back_url': 'manage_artproduct', 'submit_label': 'Save' if product else 'Add artwork',
        'existing_images': product.gallery_images if product else [],
    })


@login_required
@require_http_methods(['GET', 'POST'])
def add_artproduct(request):
    from django.urls import reverse
    form = ArtproductForm(request.POST or None, request.FILES or None)
    if request.method == 'POST':
        if form.is_valid():
            product = form.save()
            if product.source == Artproducts.SOURCE_ARTIST and product.artist_id:
                attach_to_running_slot(product.artist)
            messages.success(request, 'Art product has been created successfully')
            return redirect('add_artproduct')
        form_errors_to_messages(request, form)
    return _product_form_page(request, form, 'Add Art Product', reverse('add_artproduct'))


@login_required
def MANAGE_ARTPRODUCTS(request):
    qs = Artproducts.objects.select_related('artist', 'slot')
    return render(request, 'manage-artproducts.html', {'products': paginate(request, qs, 10)})


@admin_required
@require_POST
def DELETE_ARTPRODUCT(request, id):
    return _protected_delete(request, get_object_or_404(Artproducts, id=id), 'manage_artproduct', 'artwork')


@login_required
def VIEW_ARTPRODUCTS(request, id):
    from django.urls import reverse
    product = get_object_or_404(Artproducts, id=id)
    form = ArtproductForm(instance=product)
    return _product_form_page(request, form, f'Edit: {product.title}', reverse('edit_artproduct'), product)


@login_required
def VIEW_PRODUCTS(request, prod_id):
    return VIEW_ARTPRODUCTS(request, prod_id)


@login_required
@require_POST
def EDIT_ARTPRODUCTS(request):
    from django.urls import reverse
    product = get_object_or_404(Artproducts, id=request.POST.get('pro_id') or 0)
    form = ArtproductForm(request.POST, request.FILES, instance=product)
    if form.is_valid():
        product = form.save()
        if product.source == Artproducts.SOURCE_ARTIST and product.artist_id:
            attach_to_running_slot(product.artist)
        messages.success(request, 'Data has been updated successfully')
        return redirect('manage_artproduct')
    form_errors_to_messages(request, form)
    return _product_form_page(request, form, f'Edit: {product.title}', reverse('edit_artproduct'), product)


# ==========================================================================
# WEBSITE PAGES
# ==========================================================================
@admin_required
@require_http_methods(['GET', 'POST'])
def WEBSITE_UPDATE(request):
    if not Page.objects.exists():
        Page.objects.create(pagetitle='AEMS', address='', aboutus='', email='info@example.com')
    if request.method == 'POST':
        page = get_object_or_404(Page, id=request.POST.get('web_id') or 0)
        form = PageForm(request.POST, instance=page)
        if form.is_valid():
            form.save()
            messages.success(request, 'Page has been updated successfully')
        else:
            form_errors_to_messages(request, form)
        return redirect('website_update')
    return render(request, 'website.html', {'pages': Page.objects.all()})


# ==========================================================================
# ENQUIRIES (admin side)
# ==========================================================================
@login_required
def TOTALENQUIRY(request):
    qs = Enquiry.objects.select_related('prod_id')
    return render(request, 'total_enquiry.html', {'tot_enq': paginate(request, qs, 10)})


@login_required
def UNANSWERED_ENQUIRY(request):
    qs = Enquiry.objects.filter(status=Enquiry.STATUS_NEW).select_related('prod_id')
    return render(request, 'unanswered-enquiry.html', {'unanswered_enq': paginate(request, qs, 10)})


@login_required
def ANSWERED_ENQUIRY(request):
    qs = Enquiry.objects.filter(status=Enquiry.STATUS_ANSWERED).select_related('prod_id')
    return render(request, 'answered-enquiry.html', {'answered_enq': paginate(request, qs, 10)})


@login_required
def VIEW_ENQUIRY(request, id):
    enquiry = get_object_or_404(Enquiry.objects.select_related('prod_id'), id=id)
    return render(request, 'view-enquiry-details.html', {'view_enq': [enquiry]})


@login_required
@require_POST
def UPDATE_ENQUIRY_REMARK(request):
    enquiry = get_object_or_404(Enquiry, id=request.POST.get('enq_id') or 0)
    remark = request.POST.get('remark', '').strip()
    if not remark:
        messages.error(request, 'Please write a remark')
        return redirect('view-enquiry', id=enquiry.id)
    enquiry.remark = remark
    enquiry.status = Enquiry.STATUS_ANSWERED
    enquiry.remark_date = timezone.now()
    enquiry.save()
    messages.success(request, 'Status updated successfully')
    return redirect('totalenquiry')


@login_required
def SEARCH_ENQUIRY(request):
    query = request.GET.get('query', '').strip()
    if not query:
        return render(request, 'search-enquiry.html', {})
    found = Enquiry.objects.filter(
        Q(enquirynumber__icontains=query) | Q(mobnum__icontains=query) | Q(fullname__icontains=query)
    ).select_related('prod_id')
    return render(request, 'search-enquiry.html', {'searchenq': found, 'query': query})
