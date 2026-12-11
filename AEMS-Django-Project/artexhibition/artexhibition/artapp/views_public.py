"""Public-facing views for the artist application flow and the Masters collection."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path

from . import services
from .forms import SAMPLE_SLOTS, ArtistApplicationForm, ApplicationStatusForm
from .helpers import form_errors_to_messages, rate_limited
from .models import ArtistApplication, MasterArtist, MasterArtwork, SlotPlan


def _sample_rows(form):
    rows = []
    for n in range(1, SAMPLE_SLOTS + 1):
        rows.append({'n': n, 'title': form[f'sample_title_{n}'], 'image': form[f'sample_image_{n}'],
                     'dimension': form[f'sample_dimension_{n}'], 'price': form[f'sample_price_{n}'],
                     'description': form[f'sample_description_{n}']})
    return rows


def apply_view(request):
    plans = SlotPlan.objects.filter(is_active=True)
    if request.method == 'POST':
        if rate_limited(request, 'apply', limit=3, window=3600):
            messages.error(request, 'Too many applications from your network. Please try again later.')
            form = ArtistApplicationForm(request.POST, request.FILES)
            return render(request, 'apply.html', {'plans': plans, 'form': form, 'sample_rows': _sample_rows(form)}, status=429)
        form = ArtistApplicationForm(request.POST, request.FILES)
        if form.is_valid():
            application = form.save()
            services.notify(
                'We received your AEMS artist application',
                f'Hi {application.full_name},\n\nThanks for applying. Your reference is {application.reference}. '
                f'Our team will verify your work and get back to you.\n\n- AEMS team',
                application.email,
            )
            services.notify_team(
                'New artist application',
                f'{application.full_name} ({application.email}) applied: {application.reference}.',
            )
            return redirect('apply_thanks', reference=application.reference)
        form_errors_to_messages(request, form)
    else:
        form = ArtistApplicationForm()
    return render(request, 'apply.html', {'plans': plans, 'form': form, 'sample_rows': _sample_rows(form)})


def apply_thanks(request, reference):
    application = get_object_or_404(ArtistApplication, reference=reference)
    return render(request, 'apply-thanks.html', {'reference': application.reference})


def apply_status(request):
    result = None
    form = ApplicationStatusForm(request.POST or None)
    if request.method == 'POST':
        if rate_limited(request, 'status', limit=15, window=3600):
            messages.error(request, 'Too many lookups. Please try again later.')
        elif form.is_valid():
            result = ArtistApplication.objects.filter(
                reference__iexact=form.cleaned_data['reference'].strip(),
                email__iexact=form.cleaned_data['email'].strip(),
            ).first()
            if result is None:
                messages.error(request, 'We could not find an application with that reference and e-mail.')
    return render(request, 'apply-status.html', {'form': form, 'result': result})


def masters_list(request):
    works = MasterArtwork.objects.filter(is_published=True, master__is_published=True).select_related('master')
    masters = MasterArtist.objects.filter(is_published=True, works__is_published=True).distinct()
    selected = request.GET.get('artist', '')
    if selected.isdigit():
        works = works.filter(master_id=int(selected))
    return render(request, 'masters-list.html', {'works': works, 'masters': masters, 'selected': selected})


def master_work(request, id):
    work = get_object_or_404(MasterArtwork.objects.select_related('master'), pk=id,
                             is_published=True, master__is_published=True)
    more = MasterArtwork.objects.filter(master=work.master, is_published=True).exclude(pk=work.pk)[:3]
    return render(request, 'master-work.html', {'work': work, 'more': more})


public_urlpatterns = [
    path('apply/', apply_view, name='apply'),
    path('apply/thanks/<str:reference>/', apply_thanks, name='apply_thanks'),
    path('apply/status/', apply_status, name='apply_status'),
    path('masters/', masters_list, name='masters_list'),
    path('masters/<int:id>/', master_work, name='master_work'),
]
