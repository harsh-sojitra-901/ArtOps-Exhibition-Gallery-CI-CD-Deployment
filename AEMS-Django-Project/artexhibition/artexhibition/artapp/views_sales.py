"""
Enquiry conversation (artist + visitor, secret-link pages), buyer confirmation, the public Sold section
and the admin Sales / Commission pages.
"""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_http_methods

from . import sales
from .forms_sales import (BuyerResponseForm, CommissionPaidForm, MessageForm, ReportSaleForm,
                          ResolveSaleForm)
from .helpers import admin_required, form_errors_to_messages, paginate, rate_limited, staff_required
from .models import Artproducts, Enquiry, EnquiryMessage, Sale
from .views_panel import action, render_list, status_tabs

SALE_BADGE = {
    Sale.REPORTED: 'warning', Sale.CONFIRMED: 'info', Sale.DISPUTED: 'danger',
    Sale.COMMISSION_PAID: 'success', Sale.CANCELLED: 'secondary',
}


def _link_days():
    return int(getattr(settings, 'ENQUIRY_LINK_DAYS', 90))


def _flash(request, exc):
    for m in exc.messages:
        messages.error(request, m)


# ==========================================================================
# Visitor / artist pages (no login - the secret link is the key)
# ==========================================================================
def _enquiry_by_token(token, field):
    if not token or len(token) < 20:
        raise Http404
    enquiry = get_object_or_404(Enquiry.objects.select_related('prod_id__artist', 'prod_id__slot'), **{field: token})
    if enquiry.enquiry_date < timezone.now() - timedelta(days=_link_days()):
        raise Http404
    return enquiry


def _thread(request, token, role):
    field = 'access_token' if role == EnquiryMessage.ARTIST else 'buyer_token'
    enquiry = _enquiry_by_token(token, field)
    art = enquiry.prod_id

    if request.method == 'POST':
        if rate_limited(request, f'thread-{enquiry.pk}', limit=40, window=3600):
            messages.error(request, 'Too many actions in a short time. Please try again later.')
            return redirect(request.path)
        act = request.POST.get('action', 'message')
        try:
            if act == 'message':
                form = MessageForm(request.POST)
                if form.is_valid():
                    sales.post_message(enquiry, role, form.cleaned_data['body'])
                    messages.success(request, 'Message sent.')
                else:
                    form_errors_to_messages(request, form)
            elif role == EnquiryMessage.ARTIST and act == 'accept':
                sales.accept_enquiry(enquiry)
                messages.success(request, f'Accepted. The artwork is held for {sales.reserve_hours()} hours.')
            elif role == EnquiryMessage.ARTIST and act == 'decline':
                sales.decline_enquiry(enquiry)
                messages.success(request, 'Enquiry declined.')
            elif role == EnquiryMessage.ARTIST and act == 'sold':
                form = ReportSaleForm(request.POST)
                if form.is_valid():
                    sales.report_sale(enquiry, form.cleaned_data['price'])
                    messages.success(request, 'Sale reported. The buyer will be asked to confirm.')
                else:
                    form_errors_to_messages(request, form)
            else:
                raise Http404
        except ValidationError as exc:
            _flash(request, exc)
        return redirect(request.path)

    enquiry.refresh_from_db()
    sale = enquiry.sales.exclude(status=Sale.CANCELLED).first()
    show_contact = role == EnquiryMessage.ARTIST and (
        enquiry.artist_status == Enquiry.ARTIST_ACCEPTED or sale is not None)
    context = {
        'role': role,
        'enquiry': enquiry,
        'art': art,
        'thread': enquiry.messages.all(),
        'message_form': MessageForm(),
        'sale_form': ReportSaleForm(),
        'sale': sale,
        'show_contact': show_contact,
        'can_decide': role == EnquiryMessage.ARTIST and enquiry.artist_status == Enquiry.ARTIST_NEW
                      and art is not None and art.can_enquire,
        'can_report': role == EnquiryMessage.ARTIST and enquiry.artist_status == Enquiry.ARTIST_ACCEPTED
                      and sale is None,
        'commission_percent': sales.commission_percent_for(art) if art else None,
        'due_days': sales.commission_due_days(),
        'reserve_hours': sales.reserve_hours(),
    }
    return render(request, 'sales/thread.html', context)


@require_http_methods(['GET', 'POST'])
def artist_thread(request, token):
    return _thread(request, token, EnquiryMessage.ARTIST)


@require_http_methods(['GET', 'POST'])
def buyer_thread(request, token):
    return _thread(request, token, EnquiryMessage.BUYER)


@require_http_methods(['GET', 'POST'])
def sale_confirm(request, token):
    if not token or len(token) < 20:
        raise Http404
    sale = get_object_or_404(Sale.objects.select_related('art', 'artist'), buyer_token=token)
    if request.method == 'POST':
        if rate_limited(request, f'saleconfirm-{sale.pk}', limit=10, window=3600):
            messages.error(request, 'Too many attempts. Please try again later.')
            return redirect(request.path)
        form = BuyerResponseForm(request.POST)
        if form.is_valid():
            try:
                sales.buyer_respond(sale, form.cleaned_data['action'] == 'confirm', form.cleaned_data['note'])
                messages.success(request, 'Thank you - your answer was recorded.')
            except ValidationError as exc:
                _flash(request, exc)
        else:
            form_errors_to_messages(request, form)
        return redirect(request.path)
    sale.refresh_from_db()
    return render(request, 'sales/confirm.html', {'sale': sale, 'art': sale.art, 'form': BuyerResponseForm()})


def sold_list(request):
    qs = Artproducts.objects.sold().select_related('artist').order_by('-sold_at', '-id')
    return render(request, 'sold.html', {'artproducts': paginate(request, qs, 12), 'sold_count': qs.count()})


# ==========================================================================
# Admin panel
# ==========================================================================
def sale_badge(sale):
    return format_html('<span class="badge badge-{}">{}</span>', SALE_BADGE.get(sale.status, 'secondary'),
                       sale.get_status_display())


@staff_required
def sales_list(request):
    qs = Sale.objects.select_related('art', 'artist')
    tabs, current = status_tabs(request, Sale.STATUS_CHOICES, 'sales_list')
    if current in dict(Sale.STATUS_CHOICES):
        qs = qs.filter(status=current)
    page = paginate(request, qs, 15)
    rows = []
    for s in page:
        acts = []
        if s.status in (Sale.REPORTED, Sale.DISPUTED):
            acts.append(action('Resolve', reverse('sale_resolve', args=[s.pk]), css='btn-warning'))
        if s.status == Sale.CONFIRMED:
            acts.append(action('Commission received', reverse('sale_commission', args=[s.pk]), css='btn-success'))
        rows.append({
            'cells': [s.reference, s.art.title, s.artist.name, s.buyer_name or '-', f'Rs. {s.agreed_price}',
                      f'Rs. {s.commission_amount}', sale_badge(s), s.reported_at.strftime('%d %b %Y')],
            'actions': acts,
        })
    return render_list(
        request, 'Sales', ['Ref', 'Artwork', 'Artist', 'Buyer', 'Price', 'Commission', 'Status', 'Reported'],
        rows, page, tabs=tabs,
        note='Artists report sales; the buyer confirms from an e-mail link. Resolve a sale when the buyer '
             'does not answer or disputes it.')


@staff_required
def commissions_list(request):
    qs = Sale.objects.filter(status__in=[Sale.CONFIRMED, Sale.COMMISSION_PAID]).select_related('art', 'artist')
    page = paginate(request, qs, 20)
    rows = []
    for s in page:
        due = s.commission_due_on.strftime('%d %b %Y') if s.commission_due_on else '-'
        if s.is_overdue:
            due = format_html('<span class="text-danger">{} (overdue)</span>', due)
        acts = []
        if s.status == Sale.CONFIRMED:
            acts.append(action('Record payment', reverse('sale_commission', args=[s.pk]), css='btn-success'))
        rows.append({
            'cells': [s.reference, s.artist.name, s.art.title, f'Rs. {s.agreed_price}', f'{s.commission_percent}%',
                      f'Rs. {s.commission_amount}', due, sale_badge(s)],
            'actions': acts,
        })
    due_total = qs.filter(status=Sale.CONFIRMED).aggregate(t=Sum('commission_amount'))['t'] or Decimal('0')
    paid_total = qs.filter(status=Sale.COMMISSION_PAID).aggregate(t=Sum('commission_amount'))['t'] or Decimal('0')
    overdue = sum(1 for s in qs.filter(status=Sale.CONFIRMED) if s.is_overdue)
    return render_list(
        request, 'Commissions', ['Ref', 'Artist', 'Artwork', 'Price', 'Rate', 'Commission', 'Due by', 'Status'],
        rows, page,
        total=f'Still due: Rs. {due_total}  |  Received: Rs. {paid_total}  |  Overdue sales: {overdue}')


def _form_page(request, form, title):
    return render(request, 'panel/form.html', {
        'form': form, 'title': title, 'form_action': request.path, 'multipart': False,
        'hidden': {}, 'back_url': 'sales_list', 'submit_label': 'Save', 'existing_images': [],
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def sale_resolve(request, pk):
    sale = get_object_or_404(Sale.objects.select_related('art', 'artist'), pk=pk)
    form = ResolveSaleForm(request.POST or None, initial={'final_price': sale.agreed_price})
    if request.method == 'POST':
        if form.is_valid():
            cd = form.cleaned_data
            try:
                if cd['action'] == 'confirm':
                    sales.admin_confirm_sale(sale, request.user, cd['final_price'])
                    messages.success(request, 'Sale confirmed. The commission is now due.')
                else:
                    sales.admin_cancel_sale(sale, request.user)
                    messages.success(request, 'Sale cancelled. The artwork is available again.')
                return redirect('sales_list')
            except ValidationError as exc:
                _flash(request, exc)
        else:
            form_errors_to_messages(request, form)
    return _form_page(request, form, f'Resolve {sale.reference}: {sale.art.title} (Rs. {sale.agreed_price})')


@admin_required
@require_http_methods(['GET', 'POST'])
def sale_commission(request, pk):
    sale = get_object_or_404(Sale.objects.select_related('art', 'artist'), pk=pk)
    form = CommissionPaidForm(request.POST or None)
    if request.method == 'POST':
        if form.is_valid():
            try:
                sales.mark_commission_paid(sale, request.user, form.cleaned_data['reference'], form.cleaned_data['note'])
                messages.success(request, 'Commission recorded as received.')
                return redirect('commissions_list')
            except ValidationError as exc:
                _flash(request, exc)
        else:
            form_errors_to_messages(request, form)
    return _form_page(request, form, f'Commission Rs. {sale.commission_amount} from {sale.artist.name} ({sale.reference})')


sales_urlpatterns = [
    path('artist/enquiry/<str:token>/', artist_thread, name='artist_thread'),
    path('enquiry/chat/<str:token>/', buyer_thread, name='buyer_thread'),
    path('sale/confirm/<str:token>/', sale_confirm, name='sale_confirm'),
    path('sold/', sold_list, name='sold_list'),
    path('panel/sales/', sales_list, name='sales_list'),
    path('panel/sales/<int:pk>/resolve/', sale_resolve, name='sale_resolve'),
    path('panel/sales/<int:pk>/commission/', sale_commission, name='sale_commission'),
    path('panel/commissions/', commissions_list, name='commissions_list'),
]
