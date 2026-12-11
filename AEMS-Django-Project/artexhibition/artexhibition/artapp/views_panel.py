"""Admin-panel views for the artist-application / slot / payment / masters modules."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from . import services
from .forms import (ApplicationReviewForm, MasterArtistForm, MasterArtworkForm, OfferSlotForm,
                    PaymentForm, SlotPlanForm)
from .helpers import admin_required, form_errors_to_messages, paginate, staff_required
from .models import (Artist, ArtistApplication, ArtistSlot, MasterArtist, MasterArtwork, Payment, SlotPlan)

BADGE = {
    'pending': 'warning', 'info_needed': 'info', 'approved': 'success', 'rejected': 'danger',
    'offered': 'warning', 'active': 'success', 'expired': 'secondary', 'cancelled': 'dark',
}


def badge(status, label):
    return format_html('<span class="badge badge-{}">{}</span>', BADGE.get(status, 'secondary'), label)


def action(label, url, method='get', css='btn-primary', confirm=''):
    return {'label': label, 'url': url, 'method': method, 'css': css, 'confirm': confirm}


def render_list(request, title, headers, rows, page, add=None, tabs=None, note='', total=''):
    return render(request, 'panel/list.html', {
        'title': title, 'headers': headers, 'rows': rows, 'page': page, 'add': add,
        'tabs': tabs or [], 'note': note, 'total': total,
    })


def status_tabs(request, choices, base_url_name):
    current = request.GET.get('status', '')
    tabs = [{'label': 'All', 'url': reverse(base_url_name), 'active': current == ''}]
    for value, label in choices:
        tabs.append({'label': label, 'url': f'{reverse(base_url_name)}?status={value}', 'active': current == value})
    return tabs, current


# ==========================================================================
# Applications
# ==========================================================================
@staff_required
def applications_list(request):
    qs = ArtistApplication.objects.prefetch_related('samples')
    tabs, current = status_tabs(request, ArtistApplication.STATUS_CHOICES, 'applications_list')
    if current in dict(ArtistApplication.STATUS_CHOICES):
        qs = qs.filter(status=current)
    page = paginate(request, qs, 15)
    rows = [{
        'cells': [a.reference, a.full_name, a.email, a.city or '-', a.submitted_at.strftime('%d %b %Y'),
                  f'{a.checklist_progress}/4', a.samples.count(), badge(a.status, a.get_status_display())],
        'actions': [action('Review', reverse('application_detail', args=[a.pk]))],
    } for a in page]
    return render_list(request, 'Artist Applications',
                       ['Ref', 'Name', 'E-mail', 'City', 'Applied', 'Checks', 'Samples', 'Status'],
                       rows, page, tabs=tabs,
                       note='Applications arrive from the public "For Artists" page. Tick all four checks before approving.')


def _save_review(request, application):
    form = ApplicationReviewForm(request.POST, instance=application)
    if form.is_valid():
        form.save()
        return True
    form_errors_to_messages(request, form)
    return False


@staff_required
def application_detail(request, pk):
    application = get_object_or_404(ArtistApplication.objects.prefetch_related('samples'), pk=pk)

    if request.method == 'POST':
        act = request.POST.get('action', 'save')
        if not _save_review(request, application):
            return redirect('application_detail', pk=pk)
        application.refresh_from_db()
        try:
            if act == 'save':
                messages.success(request, 'Review saved.')
            elif not application.is_open and act in ('approve', 'reject', 'info'):
                messages.error(request, 'This application is already closed.')
            elif act == 'approve':
                services.approve_application(application, request.user)
                messages.success(request, 'Approved. The artist is now verified - you can offer a display slot below.')
            elif act == 'reject':
                services.reject_application(application, request.user)
                messages.success(request, 'Application rejected and the applicant was notified.')
            elif act == 'info':
                if not application.public_note.strip():
                    messages.error(request, 'Write a message for the applicant (the "Message to applicant" box) first.')
                else:
                    services.request_more_info(application, request.user)
                    messages.success(request, 'Asked the applicant for more information.')
        except ValidationError as exc:
            for m in exc.messages:
                messages.error(request, m)
        return redirect('application_detail', pk=pk)

    artist = application.artist
    context = {
        'application': application,
        'samples': application.samples.all(),
        'form': ApplicationReviewForm(instance=application),
        'offer_form': OfferSlotForm(),
        'artist': artist,
        'slots': artist.slots.select_related('plan') if artist else [],
        'plans': SlotPlan.objects.filter(is_active=True),
    }
    return render(request, 'panel/application_detail.html', context)


@admin_required
@require_POST
def application_offer(request, pk):
    application = get_object_or_404(ArtistApplication, pk=pk)
    if not application.artist_id:
        messages.error(request, 'Approve the application first.')
        return redirect('application_detail', pk=pk)
    form = OfferSlotForm(request.POST)
    if not form.is_valid():
        form_errors_to_messages(request, form)
        return redirect('application_detail', pk=pk)
    try:
        slot = services.offer_slot(application.artist, form.cleaned_data['plan'], request.user)
    except ValidationError as exc:
        for m in exc.messages:
            messages.error(request, m)
        return redirect('application_detail', pk=pk)
    messages.success(request, 'Slot offered. It goes live as soon as the payment is recorded.')
    return redirect('slot_detail', pk=slot.pk)


# ==========================================================================
# Slots + payments
# ==========================================================================
@staff_required
def slots_list(request):
    qs = ArtistSlot.objects.select_related('artist', 'plan')
    tabs, current = status_tabs(request, ArtistSlot.STATUS_CHOICES, 'slots_list')
    if current in dict(ArtistSlot.STATUS_CHOICES):
        qs = qs.filter(status=current)
    page = paginate(request, qs, 15)
    rows = []
    for s in page:
        period = f'{s.start_date:%d %b} - {s.end_date:%d %b %Y}' if s.start_date else '-'
        left = '-' if s.days_left is None else f'{s.days_left} d'
        rows.append({
            'cells': [s.artist.name, s.plan.name, f'Rs. {s.amount}', f'Rs. {s.amount_paid}',
                      badge(s.status, s.get_status_display()), period, left],
            'actions': [action('Open', reverse('slot_detail', args=[s.pk]))],
        })
    return render_list(request, 'Slots', ['Artist', 'Plan', 'Amount', 'Paid', 'Status', 'Period', 'Left'],
                       rows, page, tabs=tabs,
                       note='A slot goes Active only after the full payment is recorded. Expired slots hide the art automatically.')


@staff_required
def slot_detail(request, pk):
    slot = get_object_or_404(ArtistSlot.objects.select_related('artist', 'plan'), pk=pk)
    pay_link = None
    if slot.status == ArtistSlot.OFFERED:
        # shown so staff can copy/share the artist's online-payment link by hand (e.g. the e-mail bounced,
        # or they're testing locally with the console e-mail backend and don't want to dig through the terminal)
        from .payments import payment_link
        pay_link = payment_link(slot)
    context = {
        'slot': slot, 'payments': slot.payments.select_related('received_by'),
        'artworks': slot.artworks.all(),
        'pay_form': PaymentForm(slot=slot),
        'can_pay': slot.status in (ArtistSlot.OFFERED, ArtistSlot.ACTIVE) and slot.balance > 0,
        'pay_link': pay_link,
    }
    return render(request, 'panel/slot_detail.html', context)


@admin_required
@require_POST
def slot_pay(request, pk):
    slot = get_object_or_404(ArtistSlot, pk=pk)
    form = PaymentForm(request.POST, slot=slot)
    if not form.is_valid():
        form_errors_to_messages(request, form)
        return redirect('slot_detail', pk=pk)
    try:
        cd = form.cleaned_data
        services.record_payment(slot, cd['amount'], cd['method'], cd['reference'], request.user, cd['note'])
    except ValidationError as exc:
        for m in exc.messages:
            messages.error(request, m)
        return redirect('slot_detail', pk=pk)
    slot.refresh_from_db()
    if slot.status == ArtistSlot.ACTIVE:
        messages.success(request, f'Payment recorded - the slot is ACTIVE until {slot.end_date:%d %b %Y}.')
    else:
        messages.success(request, 'Payment recorded. Balance still due.')
    return redirect('slot_detail', pk=pk)


@admin_required
@require_POST
def slot_cancel(request, pk):
    slot = get_object_or_404(ArtistSlot, pk=pk)
    try:
        services.cancel_slot(slot)
        messages.success(request, 'Slot cancelled.')
    except ValidationError as exc:
        for m in exc.messages:
            messages.error(request, m)
    return redirect('slot_detail', pk=pk)


@staff_required
def payments_list(request):
    qs = Payment.objects.select_related('slot__artist', 'received_by')
    page = paginate(request, qs, 20)
    rows = [{
        'cells': [p.paid_on.strftime('%d %b %Y %H:%M'), p.slot.artist.name, f'Rs. {p.amount}',
                  p.get_method_display(), p.reference or '-', p.received_by.username if p.received_by else '-'],
        'actions': [action('Slot', reverse('slot_detail', args=[p.slot_id]))],
    } for p in page]
    total = qs.aggregate(t=Sum('amount'))['t'] or 0
    return render_list(request, 'Payments', ['Date', 'Artist', 'Amount', 'Method', 'Reference', 'Received by'],
                       rows, page, total=f'Total received: Rs. {total}')


# ==========================================================================
# Generic CRUD factory (slot plans, masters, master artworks)
# ==========================================================================
def build_crud(model, form_class, prefix, title, headers, cells, multipart=False, select_related=(), per_page=15):
    def list_view(request):
        qs = model.objects.all()
        if select_related:
            qs = qs.select_related(*select_related)
        page = paginate(request, qs, per_page)
        rows = [{
            'cells': cells(o),
            'actions': [
                action('Edit', reverse(f'{prefix}_edit', args=[o.pk]), css='btn-success'),
                action('Delete', reverse(f'{prefix}_delete', args=[o.pk]), 'post', 'btn-danger', 'Delete this record?'),
            ],
        } for o in page]
        return render_list(request, title, headers, rows, page, add=(reverse(f'{prefix}_add'), f'Add {model._meta.verbose_name}'))

    def _form_page(request, form, heading):
        return render(request, 'panel/form.html', {
            'form': form, 'title': heading, 'form_action': request.path, 'multipart': multipart,
            'hidden': {}, 'back_url': f'{prefix}_list', 'submit_label': 'Save', 'existing_images': [],
        })

    def add_view(request):
        form = form_class(request.POST or None, request.FILES or None)
        if request.method == 'POST':
            if form.is_valid():
                form.save()
                messages.success(request, 'Saved.')
                return redirect(f'{prefix}_list')
            form_errors_to_messages(request, form)
        return _form_page(request, form, f'Add {model._meta.verbose_name}')

    def edit_view(request, pk):
        obj = get_object_or_404(model, pk=pk)
        form = form_class(request.POST or None, request.FILES or None, instance=obj)
        if request.method == 'POST':
            if form.is_valid():
                form.save()
                messages.success(request, 'Saved.')
                return redirect(f'{prefix}_list')
            form_errors_to_messages(request, form)
        return _form_page(request, form, f'Edit {model._meta.verbose_name}')

    @require_POST
    def delete_view(request, pk):
        obj = get_object_or_404(model, pk=pk)
        try:
            obj.delete()
            messages.success(request, 'Deleted.')
        except ProtectedError:
            messages.error(request, 'This record is in use (it has slots or payments) so it cannot be deleted. '
                                    'You can switch it to inactive instead.')
        return redirect(f'{prefix}_list')

    wrap = admin_required
    return {
        'list': staff_required(list_view), 'add': wrap(add_view), 'edit': wrap(edit_view), 'delete': wrap(delete_view),
    }


plans_crud = build_crud(
    SlotPlan, SlotPlanForm, 'plan', 'Slot Plans',
    ['Name', 'Days', 'Price', 'Max artworks', 'Active'],
    lambda p: [p.name, p.days, f'Rs. {p.price}', p.max_artworks, 'Yes' if p.is_active else 'No'],
)
masters_crud = build_crud(
    MasterArtist, MasterArtistForm, 'master', 'Masters (classic artists)',
    ['Name', 'Life', 'Nationality', 'Works', 'Published'],
    lambda m: [m.name, m.lifespan, m.nationality or '-', m.works.count(), 'Yes' if m.is_published else 'No'],
)
masterworks_crud = build_crud(
    MasterArtwork, MasterArtworkForm, 'masterwork', 'Masters - Artworks',
    ['Title', 'Artist', 'Year', 'Image', 'Published'],
    lambda w: [w.title, w.master.name, w.year_text or '-', 'Yes' if w.image else 'No - upload one', 'Yes' if w.is_published else 'No'],
    multipart=True, select_related=('master',),
)

panel_urlpatterns = [
    path('panel/applications/', applications_list, name='applications_list'),
    path('panel/applications/<int:pk>/', application_detail, name='application_detail'),
    path('panel/applications/<int:pk>/offer/', application_offer, name='application_offer'),
    path('panel/slots/', slots_list, name='slots_list'),
    path('panel/slots/<int:pk>/', slot_detail, name='slot_detail'),
    path('panel/slots/<int:pk>/pay/', slot_pay, name='slot_pay'),
    path('panel/slots/<int:pk>/cancel/', slot_cancel, name='slot_cancel'),
    path('panel/payments/', payments_list, name='payments_list'),
]
for _prefix, _crud, _slug in (('plan', plans_crud, 'slot-plans'), ('master', masters_crud, 'masters'),
                              ('masterwork', masterworks_crud, 'master-artworks')):
    panel_urlpatterns += [
        path(f'panel/{_slug}/', _crud['list'], name=f'{_prefix}_list'),
        path(f'panel/{_slug}/add/', _crud['add'], name=f'{_prefix}_add'),
        path(f'panel/{_slug}/<int:pk>/edit/', _crud['edit'], name=f'{_prefix}_edit'),
        path(f'panel/{_slug}/<int:pk>/delete/', _crud['delete'], name=f'{_prefix}_delete'),
    ]