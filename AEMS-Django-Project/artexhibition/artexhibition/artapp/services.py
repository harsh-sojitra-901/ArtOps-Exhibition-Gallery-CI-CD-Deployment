"""
Business logic for the artist-application -> verification -> paid-slot flow.
Kept out of the views so it can be tested (and reused) on its own.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import (Artist, ArtistApplication, ArtistSlot, Artproducts, Payment)

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# e-mail (never allowed to break the main action)
# --------------------------------------------------------------------------
def notify(subject, body, to):
    recipients = [t for t in (to if isinstance(to, (list, tuple)) else [to]) if t]
    if not recipients:
        return False
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, recipients, fail_silently=False)
        return True
    except Exception:  # noqa: BLE001 - mail problems must not crash the request
        logger.exception('Could not send e-mail "%s" to %s', subject, recipients)
        return False


def notify_team(subject, body):
    return notify(subject, body, settings.TEAM_NOTIFY_EMAIL)


# --------------------------------------------------------------------------
# applications
# --------------------------------------------------------------------------
def detect_orientation(image_field):
    try:
        from PIL import Image
        image_field.open()
        with Image.open(image_field) as im:
            w, h = im.size
        image_field.seek(0)
        if abs(w - h) <= max(w, h) * 0.05:
            return 'Square'
        return 'Landscape' if w > h else 'Portrait'
    except Exception:  # noqa: BLE001
        return 'Landscape'


@transaction.atomic
def approve_application(application, user):
    """Create (or link) the Artist and turn the samples into artworks that wait for a slot."""
    if application.status == ArtistApplication.APPROVED:
        return application.artist
    if not application.checklist_complete:
        raise ValidationError('Tick all four verification checks before approving.')

    artist = Artist.objects.filter(email__iexact=application.email).first()
    if artist is None:
        if Artist.objects.filter(mobnum=application.mobnum).exists():
            raise ValidationError('Another artist already uses this mobile number. Resolve that first.')
        artist = Artist.objects.create(
            name=application.full_name,
            email=application.email.lower(),
            mobnum=application.mobnum,
            edudetails='',
            awarddetails=application.bio,
            city=application.city,
            portfolio_url=application.portfolio_url,
            images=application.photo if application.photo else '',
        )
    artist.is_verified = True
    artist.verified_at = timezone.now()
    artist.save(update_fields=['is_verified', 'verified_at', 'updated_at'])

    for sample in application.samples.all():
        if Artproducts.objects.filter(artist=artist, title=sample.title, source=Artproducts.SOURCE_ARTIST).exists():
            continue
        Artproducts.objects.create(
            title=sample.title,
            images=sample.image.name,
            dimension=sample.dimension or 'Not specified',
            orientation=detect_orientation(sample.image),
            size='Medium',
            artist=artist,
            sellingprice=sample.expected_price or Decimal('0'),
            description=sample.description or f'Artwork by {artist.name}.',
            source=Artproducts.SOURCE_ARTIST,
            status=Artproducts.STATUS_APPROVED,
        )

    application.artist = artist
    application.status = ArtistApplication.APPROVED
    application.reviewed_by = user
    application.reviewed_at = timezone.now()
    application.save()
    notify(
        'Your AEMS artist application is approved',
        f'Hi {application.full_name},\n\nGreat news - your application ({application.reference}) has been '
        f'verified and approved. Our team will contact you shortly with the available display slots.\n\n'
        f'{application.public_note}\n\n- AEMS team',
        application.email,
    )
    return artist


def reject_application(application, user, public_note=''):
    application.status = ArtistApplication.REJECTED
    application.reviewed_by = user
    application.reviewed_at = timezone.now()
    if public_note:
        application.public_note = public_note
    application.save()
    notify(
        'Update on your AEMS artist application',
        f'Hi {application.full_name},\n\nThank you for applying ({application.reference}). '
        f'Unfortunately we could not approve it at this time.\n\n{application.public_note}\n\n- AEMS team',
        application.email,
    )


def request_more_info(application, user, public_note=''):
    application.status = ArtistApplication.INFO_NEEDED
    application.reviewed_by = user
    application.reviewed_at = timezone.now()
    if public_note:
        application.public_note = public_note
    application.save()
    notify(
        'We need a little more information - AEMS',
        f'Hi {application.full_name},\n\nWe need more information for application {application.reference}:\n\n'
        f'{application.public_note}\n\nReply to this e-mail or check your status page.\n\n- AEMS team',
        application.email,
    )


# --------------------------------------------------------------------------
# slots
# --------------------------------------------------------------------------
def offer_slot(artist, plan, user=None):
    if not artist.is_verified:
        raise ValidationError('Only verified artists can be offered a slot.')
    if not plan.is_active:
        raise ValidationError('This plan is not active.')
    if ArtistSlot.objects.filter(artist=artist, status=ArtistSlot.OFFERED).exists():
        raise ValidationError('This artist already has an unpaid slot offer. Cancel it or record the payment first.')
    from .sales import artist_has_overdue_commission  # imported here: sales.py imports this module
    if artist_has_overdue_commission(artist):
        raise ValidationError('This artist has an overdue sales commission. Record the payment first.')
    slot = ArtistSlot.objects.create(
        artist=artist, plan=plan, days=plan.days, amount=plan.price,
        max_artworks=plan.max_artworks, commission_percent=plan.commission_percent, created_by=user,
    )
    from .payments import payment_link  # imported here to avoid a module-import cycle with payments.py
    notify(
        'Your AEMS display slot offer',
        f'Hi {artist.name},\n\nWe are happy to offer you the "{plan.name}" slot: your art stays online for '
        f'{plan.days} days (up to {plan.max_artworks} artworks) for Rs. {plan.price}.\n'
        f'If you sell an artwork through AEMS, a commission of {plan.commission_percent}% of the sale price applies.\n\n'
        f'Pay online here (test mode): {payment_link(slot)}\n'
        f'Your art goes live automatically as soon as the payment is received.\n\n- AEMS team',
        artist.email,
    )
    return slot


def attach_artworks_to_slot(slot):
    """Attach the artist's approved slot-listings (not already in a running slot) up to the plan limit."""
    now = timezone.now()
    already = slot.artworks.count()
    room = max(slot.max_artworks - already, 0)
    if room == 0:
        return 0
    eligible = (
        Artproducts.objects.filter(
            artist=slot.artist, source=Artproducts.SOURCE_ARTIST, status=Artproducts.STATUS_APPROVED,
        )
        .filter(Q(slot__isnull=True) | ~Q(slot__status=ArtistSlot.ACTIVE) | Q(slot__end_date__lt=now))
        .exclude(slot=slot)
        .order_by('creationdate', 'id')[:room]
    )
    ids = list(eligible.values_list('id', flat=True))
    Artproducts.objects.filter(id__in=ids).update(slot=slot)
    return len(ids)


def running_slot_for(artist):
    now = timezone.now()
    return ArtistSlot.objects.filter(
        artist=artist, status=ArtistSlot.ACTIVE, start_date__lte=now, end_date__gte=now
    ).order_by('-end_date').first()


def attach_to_running_slot(artist):
    """Call after adding an artist-listing: puts new art into the running slot if there is room."""
    slot = running_slot_for(artist)
    if slot:
        return attach_artworks_to_slot(slot)
    return 0


@transaction.atomic
def activate_slot(slot):
    if slot.status not in (ArtistSlot.OFFERED,):
        raise ValidationError('Only an offered slot can be activated.')
    now = timezone.now()
    slot.status = ArtistSlot.ACTIVE
    slot.start_date = now
    slot.end_date = now + timedelta(days=slot.days)
    slot.reminder_sent = False
    slot.save()
    count = attach_artworks_to_slot(slot)
    notify(
        'Your art is now live on AEMS',
        f'Hi {slot.artist.name},\n\nYour slot is active until {slot.end_date:%d %b %Y}. '
        f'{count} artwork(s) are now visible to visitors.\n\n- AEMS team',
        slot.artist.email,
    )
    return count


@transaction.atomic
def record_payment(slot, amount, method, reference='', user=None, note='', paid_on=None):
    locked = ArtistSlot.objects.select_for_update().get(pk=slot.pk)   # locked: an online and a manual payment can't both land at once
    if locked.status in (ArtistSlot.CANCELLED, ArtistSlot.EXPIRED):
        raise ValidationError('Cannot take payment for a cancelled or expired slot.')
    amount = Decimal(amount)
    if amount <= 0:
        raise ValidationError('Amount must be more than zero.')
    if amount > locked.balance:
        raise ValidationError(f'Amount is more than the balance due (Rs. {locked.balance}).')
    payment = Payment.objects.create(
        slot=locked, amount=amount, method=method, reference=reference, received_by=user,
        note=note, paid_on=paid_on or timezone.now(),
    )
    locked.refresh_from_db()
    if locked.status == ArtistSlot.OFFERED and locked.balance <= 0:
        activate_slot(locked)
    slot.refresh_from_db()   # keep the caller's original object in sync with what actually happened
    return payment


@transaction.atomic
def cancel_slot(slot):
    if slot.status in (ArtistSlot.CANCELLED, ArtistSlot.EXPIRED):
        raise ValidationError('This slot is already closed.')
    if slot.payments.exists() and slot.status == ArtistSlot.OFFERED:
        raise ValidationError('Payments were already recorded for this offer.')
    slot.status = ArtistSlot.CANCELLED
    slot.save()
    slot.artworks.update(slot=None)


@transaction.atomic
def expire_due_slots(now=None, reminder_days=3):
    """Mark finished slots as expired and e-mail artists whose slot ends soon. Safe to run repeatedly."""
    now = now or timezone.now()
    expired = list(ArtistSlot.objects.filter(status=ArtistSlot.ACTIVE, end_date__lt=now))
    for slot in expired:
        slot.status = ArtistSlot.EXPIRED
        slot.save(update_fields=['status'])
        notify(
            'Your AEMS display slot has ended',
            f'Hi {slot.artist.name},\n\nYour slot ended on {slot.end_date:%d %b %Y}, so your art is no longer '
            f'visible. Reply to renew it.\n\n- AEMS team',
            slot.artist.email,
        )
    soon = ArtistSlot.objects.filter(
        status=ArtistSlot.ACTIVE, reminder_sent=False, end_date__gte=now,
        end_date__lte=now + timedelta(days=reminder_days),
    )
    reminded = 0
    for slot in soon:
        notify(
            'Your AEMS slot ends soon',
            f'Hi {slot.artist.name},\n\nYour slot ends on {slot.end_date:%d %b %Y}. '
            f'Reply to this e-mail if you would like to renew.\n\n- AEMS team',
            slot.artist.email,
        )
        slot.reminder_sent = True
        slot.save(update_fields=['reminder_sent'])
        reminded += 1
    return len(expired), reminded
